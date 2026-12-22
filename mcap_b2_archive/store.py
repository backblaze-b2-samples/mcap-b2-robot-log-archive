"""B2 access through boto3: key layout, multipart upload, ranged reads, presigned links, cleanup."""

import hashlib
import io
import re
import sys
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Callable, Optional

from botocore.exceptions import BotoCoreError, ClientError

from .errors import ConfigError, NotFoundError, StorageError

MIN_PART = 5 * 1024 * 1024  # B2 minimum size of every part except the last
DEFAULT_PART = 8 * 1024 * 1024
DEFAULT_WORKERS = 4  # parts of one multipart upload sent at the same time
MAX_WORKERS = 16
FETCH_ATTEMPTS = 4  # tries per ranged read before giving up
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MAX_PRESIGN_SECONDS = 7 * 24 * 3600


def check_name(kind: str, value: str) -> str:
    """Robot and session names become key segments: no slashes, no traversal, bounded length."""
    if not _NAME.match(value) or ".." in value:
        raise ConfigError(f"invalid {kind} name {value!r}: use letters, digits, '.', '_' and '-' (max 64)")
    if kind == "robot" and value == "index":
        raise ConfigError("the robot name 'index' is reserved for the Parquet index")
    return value


def topic_file_name(topic: str) -> str:
    """Stable, collision-free file name for a topic's re-chunked recording."""
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", topic.strip("/")) or "topic"
    return f"{safe[:80]}-{hashlib.sha1(topic.encode()).hexdigest()[:8]}.mcap"


def key_prefix(key: str) -> str:
    """The prefix a key was written under: everything before its `logs/` folder."""
    m = re.match(r"^(.*?/)?logs/", key)
    if m:
        return m.group(1) or ""
    return key.rsplit("/", 1)[0] + "/" if "/" in key else ""


class Progress:
    """Prints a status line to stderr at most once per interval, so long steps never look hung."""

    def __init__(self, label: str, total: int, unit: str = "MiB", interval: float = 1.0, stream=None):
        self.label, self.total, self.interval = label, total, interval
        self.stream = stream or sys.stderr
        self._last = 0.0
        self._shown = None  # (done, note) of the last printed line, so a forced repeat is not printed twice
        self._div = 1024 * 1024 if unit == "MiB" else 1
        self.unit = unit

    def update(self, done: int, note: str = "", force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last < self.interval:
            return
        if (done, note) == self._shown:
            return
        self._last, self._shown = now, (done, note)
        pct = 100 * done / self.total if self.total else 100
        fmt = ".1f"
        print(
            f"[{self.label}] {pct:5.1f}%  {done / self._div:{fmt}}/{self.total / self._div:{fmt}} {self.unit}"
            + (f"  {note}" if note else ""),
            file=self.stream,
            flush=True,
        )


class _ProgressBody(io.BytesIO):
    """Part body that reports how many bytes have been sent while botocore reads it.

    botocore first reads the whole body in milliseconds to compute a checksum, rewinds it, and only then
    sends it. Reads before the first rewind are that checksum pass, not network progress, so they are not
    reported; after a rewind the position is the real send position.
    """

    def __init__(self, data: bytes, report: Callable[[int], None]):
        super().__init__(data)
        self._report = report
        self._sending = False

    def seek(self, pos, whence=0):
        if pos == 0 and whence == 0 and self.tell() > 0:
            self._sending = True
        return super().seek(pos, whence)

    def read(self, size=-1):
        chunk = super().read(size)
        if self._sending:
            self._report(self.tell())
        return chunk


SETUP_HELP = ("https://github.com/backblaze-b2-samples/mcap-b2-robot-log-archive/blob/main/"
              "docs/setup-b2.md#if-it-does-not-work")


def _wrap(exc: Exception, what: str, prefix: str = "") -> StorageError:
    """A short, secret-safe error. An access-denied error names the refused prefix (never a bucket
    name, key secret or full key) and points to the setup guide."""
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "Unknown")
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", "?")
        if code in ("403", "Forbidden"):
            # A HEAD response has no body, so the refusal has no code. Store._head_refusal asks B2
            # for the real one; if that is not possible, say both likely causes.
            code = "AccessDenied"
            hint = (f"either the application key does not allow this under "
                    f"{f'prefix {prefix!r}' if prefix else 'the bucket root (no --prefix)'} (keys work only "
                    f"for the prefix they were created for), or the key id or key is wrong. See {SETUP_HELP}")
            return StorageError(f"B2 refused {what}: {code} (HTTP {status}); {hint}")
        where = f"prefix '{prefix}'" if prefix else "the bucket root (no --prefix)"
        hint = {
            "AccessDenied": f"the application key does not allow this under {where}; keys work only for "
                            f"the prefix they were created for. See {SETUP_HELP}",
            "InvalidAccessKeyId": f"the application key id is not valid. See {SETUP_HELP}",
            "SignatureDoesNotMatch": f"the application key does not match its id. See {SETUP_HELP}",
            "NoSuchBucket": f"the bucket does not exist or the key cannot see it. See {SETUP_HELP}",
        }.get(code, "see the B2 error code")
        return StorageError(f"B2 refused {what}: {code} (HTTP {status}); {hint}")
    if type(exc).__name__ == "ConnectionClosedError":
        # B2 closes the connection on an upload signed with an unknown key id.
        return StorageError(f"B2 closed the connection while {what}: check the network, B2_REGION, "
                            f"and the application key id and key. See {SETUP_HELP}")
    return StorageError(f"could not reach B2 while {what}: {type(exc).__name__}")


class Store:
    """One bucket and a key prefix. All keys this object touches start with `prefix`."""

    def __init__(self, client, bucket: str, prefix: str = ""):
        if prefix and not prefix.endswith("/"):
            prefix += "/"
        self.client, self.bucket, self.prefix = client, bucket, prefix
        self.written: set[str] = set()
        self.unfinished: set[str] = set()  # keys whose failed upload could not be cancelled in B2

    # --- key layout -------------------------------------------------------------------------
    def session_prefix(self, robot: str, session: str) -> str:
        return f"{self.prefix}logs/{check_name('robot', robot)}/{check_name('session', session)}/"

    def recording_key(self, robot: str, session: str) -> str:
        return self.session_prefix(robot, session) + "recording.mcap"

    def topic_key(self, robot: str, session: str, topic: str) -> str:
        return self.session_prefix(robot, session) + "topics/" + topic_file_name(topic)

    def index_key(self, robot: str, session: str) -> str:
        return f"{self.prefix}logs/index/{check_name('robot', robot)}/{check_name('session', session)}.parquet"

    @property
    def index_prefix(self) -> str:
        return f"{self.prefix}logs/index/"

    # --- operations -------------------------------------------------------------------------
    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream",
                  metadata: Optional[dict] = None, on_progress: Optional[Callable[[int], None]] = None) -> None:
        extra = {"Metadata": metadata} if metadata else {}
        body = _ProgressBody(data, on_progress) if on_progress else data
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=body, ContentType=content_type, **extra)
        except (ClientError, BotoCoreError) as exc:
            raise _wrap(exc, "an upload", self.prefix) from None
        self.written.add(key)

    def size_of(self, key: str) -> Optional[int]:
        try:
            return self.client.head_object(Bucket=self.bucket, Key=key)["ContentLength"]
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in ("404", "NoSuchKey", "NotFound"):
                return None
            if code in ("403", "Forbidden") and self._is_missing(key):
                return None
            raise self._head_refusal(exc, "a size check") from None
        except BotoCoreError as exc:
            raise _wrap(exc, "a size check", self.prefix) from None

    def _is_missing(self, key: str) -> bool:
        """B2 answers a HEAD for an object that does not exist with 403, not 404, when the application key
        is limited to a prefix. A listing of exactly that key tells the two cases apart: if the listing works
        and does not show the key, the object is missing; if it shows it, or is refused, the 403 is real."""
        try:
            resp = self.client.list_objects_v2(Bucket=self.bucket, Prefix=key, MaxKeys=1)
        except (ClientError, BotoCoreError):
            return False
        return not any(o["Key"] == key for o in resp.get("Contents", []))

    def get_bytes(self, key: str) -> bytes:
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                raise NotFoundError("object not found in the archive") from None
            raise _wrap(exc, "a download", self.prefix) from None
        except BotoCoreError as exc:
            raise _wrap(exc, "a download", self.prefix) from None

    def list_keys(self, prefix: str) -> list[str]:
        keys: list[str] = []
        try:
            for page in self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
                keys += [o["Key"] for o in page.get("Contents", [])]
        except (ClientError, BotoCoreError) as exc:
            raise _wrap(exc, "a listing", self.prefix) from None
        return keys

    def abort_stale_uploads(self, key: str) -> None:
        """Cancel unfinished multipart uploads of exactly `key`, left by an earlier run that could not
        reach B2 to cancel them. Best effort: a key without the listing permission still uploads."""
        try:
            for up in self.client.list_multipart_uploads(Bucket=self.bucket, Prefix=key).get("Uploads", []):
                if up["Key"] == key:
                    self.client.abort_multipart_upload(Bucket=self.bucket, Key=key, UploadId=up["UploadId"])
                    print(f"[upload] cancelled an unfinished upload of {key} left by an earlier run",
                          file=sys.stderr, flush=True)
        except (ClientError, BotoCoreError):
            pass

    def upload_file(self, key: str, path: Path, part_size: int = DEFAULT_PART, label: str = "upload",
                    metadata: Optional[dict] = None, workers: int = DEFAULT_WORKERS) -> dict:
        """put_object for small files, multipart upload for anything larger than one part.

        Every object records its SHA-256 as metadata `sha256`, plus any extra `metadata` given.
        A multipart upload sends up to `workers` parts at once; only that many parts are held in memory."""
        if not 1 <= workers <= MAX_WORKERS:
            raise ConfigError(f"workers must be between 1 and {MAX_WORKERS}")
        metadata = {**(metadata or {}), "sha256": ""}
        size = path.stat().st_size
        sha = hashlib.sha256()
        with path.open("rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                sha.update(block)
        digest = sha.hexdigest()
        metadata["sha256"] = digest
        self.abort_stale_uploads(key)
        progress = Progress(label, size)
        if size <= part_size:
            # One request, so say it started (0%) and report bytes as they are sent: a big single
            # put would otherwise print nothing until it was done.
            progress.update(0, "single put", force=True)
            self.put_bytes(key, path.read_bytes(), metadata=metadata,
                           on_progress=lambda sent: progress.update(sent))
            progress.update(size, "single put done", force=True)
            return {"key": key, "bytes": size, "sha256": digest, "parts": 1}
        if part_size < MIN_PART:
            raise ConfigError("part size must be at least 5 MiB")
        try:
            upload_id = self.client.create_multipart_upload(
                Bucket=self.bucket, Key=key, ContentType="application/octet-stream", Metadata=metadata
            )["UploadId"]
        except (ClientError, BotoCoreError) as exc:
            raise _wrap(exc, "starting a multipart upload", self.prefix) from None
        try:
            parts = self._upload_parts(key, upload_id, path, part_size, size, progress, workers)
            self.client.complete_multipart_upload(
                Bucket=self.bucket, Key=key, UploadId=upload_id, MultipartUpload={"Parts": parts}
            )
        except BaseException as exc:  # includes Ctrl-C: never leave an unfinished upload behind
            try:
                self.client.abort_multipart_upload(Bucket=self.bucket, Key=key, UploadId=upload_id)
            except Exception:
                # No network to cancel with: say so instead of claiming nothing is left. The next
                # upload of this key cancels the leftover (abort_stale_uploads).
                self.unfinished.add(key)
                print(f"[upload] could not cancel the unfinished upload of {key}: it is still open in B2; "
                      "uploading this recording again cancels it", file=sys.stderr, flush=True)
            if isinstance(exc, (ClientError, BotoCoreError)):
                raise _wrap(exc, "a multipart upload", self.prefix) from None
            raise
        self.written.add(key)
        return {"key": key, "bytes": size, "sha256": digest, "parts": len(parts)}

    def _upload_parts(self, key: str, upload_id: str, path: Path, part_size: int, size: int,
                      progress: "Progress", workers: int) -> list[dict]:
        """Send the parts of a multipart upload, up to `workers` at once, and return them in order.

        The file is read in this thread, one part per free worker, so memory stays at about
        workers x part_size. If one part fails, the parts not yet started are dropped and the running
        ones finish before the error is raised, so the caller can cancel the upload cleanly."""
        total = -(-size // part_size)
        sent: dict[int, int] = {}  # part number -> bytes sent so far
        finished = [0]
        lock = threading.Lock()

        def report(number: int, nbytes: int, done: bool = False) -> None:
            with lock:  # Progress prints, so only one thread at a time
                sent[number] = max(sent.get(number, 0), nbytes)
                if done:
                    finished[0] += 1
                progress.update(sum(sent.values()), f"parts {finished[0]}/{total} done", force=done)

        def send(number: int, data: bytes) -> dict:
            body = _ProgressBody(data, lambda n: report(number, n))
            resp = self.client.upload_part(Bucket=self.bucket, Key=key, UploadId=upload_id, PartNumber=number,
                                           Body=body, ContentLength=len(data))
            report(number, len(data), done=True)
            return {"ETag": resp["ETag"], "PartNumber": number}

        parts: list[dict] = []
        pending: set = set()
        number = 0
        with ThreadPoolExecutor(max_workers=workers) as pool, path.open("rb") as fh:
            try:
                while True:
                    while len(pending) < workers:
                        data = fh.read(part_size)
                        if not data:
                            break
                        number += 1
                        pending.add(pool.submit(send, number, data))
                    if not pending:
                        break
                    finished_now, pending = wait(pending, return_when=FIRST_COMPLETED)
                    parts += [f.result() for f in finished_now]
            except BaseException:
                for f in pending:
                    f.cancel()
                raise
        return sorted(parts, key=lambda p: p["PartNumber"])

    def stored_meta(self, key: str) -> dict:
        try:
            return self.client.head_object(Bucket=self.bucket, Key=key).get("Metadata", {})
        except ClientError as exc:
            raise self._head_refusal(exc, "a metadata check") from None
        except BotoCoreError as exc:
            raise _wrap(exc, "a metadata check", self.prefix) from None

    def _head_refusal(self, exc: ClientError, what: str) -> StorageError:
        """A refused HEAD carries no error code: a wrong key and a prefix the key does not cover
        both come back as a bare 403. One small listing under the prefix returns the real code."""
        if exc.response.get("Error", {}).get("Code") in ("403", "Forbidden"):
            try:
                self.client.list_objects_v2(Bucket=self.bucket, Prefix=self.prefix, MaxKeys=1)
            except ClientError as probe:
                return _wrap(probe, what, self.prefix)
            except BotoCoreError:
                pass
        return _wrap(exc, what, self.prefix)

    def stored_sha256(self, key: str) -> Optional[str]:
        return self.stored_meta(key).get("sha256")

    def download_sha256(self, key: str, label: str = "verify") -> tuple[str, int]:
        """Stream the whole object and hash it (used only to verify an upload byte for byte)."""
        try:
            resp = self.client.get_object(Bucket=self.bucket, Key=key)
            body = resp["Body"]
            progress = Progress(label, resp.get("ContentLength") or 0)
            sha, total = hashlib.sha256(), 0
            for block in iter(lambda: body.read(1 << 20), b""):
                sha.update(block)
                total += len(block)
                progress.update(total)
            progress.update(total, force=True)
        except (ClientError, BotoCoreError) as exc:
            raise _wrap(exc, "a verification download", self.prefix) from None
        return sha.hexdigest(), total

    def presign(self, key: str, expires: int) -> str:
        if not 1 <= expires <= MAX_PRESIGN_SECONDS:
            raise ConfigError("link lifetime must be between 1 second and 7 days")
        return self.client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=expires
        )

    def ranged(self, key: str, readahead: int = 64 * 1024) -> "RangedObject":
        size = self.size_of(key)
        if size is None:
            raise NotFoundError("recording not found in the archive")
        return RangedObject(self, key, size, readahead)

    def delete_written(self) -> int:
        """Delete every version and marker of exactly the keys this Store wrote (and nothing else)."""
        removed = 0
        for key in sorted(self.written):
            try:
                resp = self.client.list_object_versions(Bucket=self.bucket, Prefix=key)
                items = resp.get("Versions", []) + resp.get("DeleteMarkers", [])
                for item in items:
                    if item["Key"] == key:
                        self.client.delete_object(Bucket=self.bucket, Key=key, VersionId=item["VersionId"])
                        removed += 1
            except (ClientError, BotoCoreError) as exc:
                raise _wrap(exc, "cleanup", key_prefix(key)) from None
        self.written.clear()
        return removed


class RangedObject:
    """Seekable file object over one B2 object: every read is a ranged get_object request.

    `bytes_fetched` and `requests` count what actually crossed the network, so a caller can
    report the transfer honestly. Small reads fetch `readahead` bytes; large reads fetch exactly
    what was asked.
    """

    def __init__(self, store: Store, key: str, size: int, readahead: int):
        self.store, self.key, self.size, self.readahead = store, key, size, readahead
        self.pos = 0
        self._buf, self._buf_start = b"", 0
        self.bytes_fetched = 0
        self.requests = 0
        self.seconds = 0.0

    # Deliberately not an io.RawIOBase: mcap would wrap that in a BufferedReader, which would
    # fetch in its own block sizes and close this object when garbage collected.
    def tell(self):
        return self.pos

    def seek(self, offset, whence=io.SEEK_SET):
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self.pos, io.SEEK_END: self.size}[whence]
        self.pos = max(0, base + offset)
        return self.pos

    def _fetch(self, start: int, length: int) -> bytes:
        end = min(self.size, start + length) - 1
        t0 = time.monotonic()
        # A ranged read is idempotent, so a network failure is retried. The client's own retries do
        # not cover a stall while the body streams in (a long sleep, a dropped connection), which
        # would otherwise abort a long re-chunk. Only completed reads count in the transfer report.
        for attempt in range(1, FETCH_ATTEMPTS + 1):
            try:
                resp = self.store.client.get_object(Bucket=self.store.bucket, Key=self.key, Range=f"bytes={start}-{end}")
                data = resp["Body"].read()
                break
            except ClientError as exc:
                raise _wrap(exc, "a ranged read", self.store.prefix) from None
            except BotoCoreError as exc:
                if attempt == FETCH_ATTEMPTS:
                    raise _wrap(exc, "a ranged read", self.store.prefix) from None
                print(f"[ranged read] network error ({type(exc).__name__}), retrying {attempt}/{FETCH_ATTEMPTS - 1}",
                      file=sys.stderr, flush=True)
                time.sleep(min(2 ** attempt, 15))
        self.seconds += time.monotonic() - t0
        self.requests += 1
        self.bytes_fetched += len(data)
        if len(data) != end - start + 1:
            raise StorageError("B2 returned fewer bytes than requested for a ranged read")
        return data

    def read(self, n=-1):
        if n is None or n < 0:
            n = self.size - self.pos
        n = min(n, self.size - self.pos)
        if n <= 0:
            return b""
        out = b""
        buf_end = self._buf_start + len(self._buf)
        if self._buf_start <= self.pos < buf_end:
            out = self._buf[self.pos - self._buf_start : self.pos - self._buf_start + n]
        have = len(out)
        if have < n:
            start = self.pos + have
            want = n - have
            data = self._fetch(start, max(want, self.readahead))
            self._buf, self._buf_start = data, start
            out += data[:want]
        self.pos += n
        return out

