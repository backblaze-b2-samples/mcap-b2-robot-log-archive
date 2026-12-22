"""Fixtures: an offline S3 stand-in that always runs, and real B2 under a unique run prefix when configured."""

import io
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError, ReadTimeoutError

from mcap_b2_archive import synth
from mcap_b2_archive.config import REQUIRED, load_env_file, make_client
from mcap_b2_archive.store import Store

FAKE_PREFIX = "fake-prefix/"


def b2_test_prefix() -> str:
    """MCAP_ARCHIVE_TEST_PREFIX when set, else a fresh prefix per run, so runs never share keys."""
    given = os.environ.get("MCAP_ARCHIVE_TEST_PREFIX")
    if given:
        return given
    return f"mcap-b2-robot-log-archive/tests-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{secrets.token_hex(2)}/"


def _client_error(code: str, status: int, op: str) -> ClientError:
    return ClientError({"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, op)


class FakeS3:
    """The few S3 calls the sample makes, kept in memory. Records how each object was read."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.meta: dict[str, dict] = {}
        self.uploads: dict[str, dict] = {}
        self.full_gets: list[str] = []
        self.ranged_gets: list[tuple[str, int]] = []
        self.aborted = 0
        self.fail_part: int | None = None
        self.fail_get = 0  # next N ranged reads raise a read timeout
        self.fail_abort = False  # cancelling an upload fails, as it does with no network
        self.fail_list = False  # listing unfinished uploads is refused

    def put_object(self, Bucket, Key, Body, Metadata=None, **kw):
        self.objects[Key] = Body.read() if hasattr(Body, "read") else bytes(Body)
        self.meta[Key] = Metadata or {}
        return {}

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise _client_error("404", 404, "HeadObject")
        return {"ContentLength": len(self.objects[Key]), "Metadata": self.meta.get(Key, {})}

    def get_object(self, Bucket, Key, Range=None):
        if Key not in self.objects:
            raise _client_error("NoSuchKey", 404, "GetObject")
        data = self.objects[Key]
        if Range and self.fail_get > 0:
            self.fail_get -= 1
            raise ReadTimeoutError(endpoint_url="https://fake.invalid")
        if Range:
            start, end = (int(x) for x in Range.removeprefix("bytes=").split("-"))
            data = data[start : end + 1]
            self.ranged_gets.append((Key, len(data)))
        else:
            self.full_gets.append(Key)
        return {"Body": io.BytesIO(data)}

    def create_multipart_upload(self, Bucket, Key, Metadata=None, **kw):
        uid = secrets.token_hex(4)
        self.uploads[uid] = {"key": Key, "parts": {}, "meta": Metadata or {}}
        return {"UploadId": uid}

    def upload_part(self, Bucket, Key, UploadId, PartNumber, Body, **kw):
        if self.fail_part == PartNumber:
            raise _client_error("InternalError", 500, "UploadPart")
        self.uploads[UploadId]["parts"][PartNumber] = Body.read()
        return {"ETag": f"etag-{PartNumber}"}

    def complete_multipart_upload(self, Bucket, Key, UploadId, MultipartUpload):
        up = self.uploads.pop(UploadId)
        self.objects[Key] = b"".join(up["parts"][p["PartNumber"]] for p in MultipartUpload["Parts"])
        self.meta[Key] = up["meta"]
        return {}

    def abort_multipart_upload(self, Bucket, Key, UploadId):
        if self.fail_abort:
            raise EndpointConnectionError(endpoint_url="https://fake.invalid")
        self.uploads.pop(UploadId, None)
        self.aborted += 1

    def list_multipart_uploads(self, Bucket, Prefix):
        if self.fail_list:
            raise _client_error("AccessDenied", 403, "ListMultipartUploads")
        return {"Uploads": [{"Key": u["key"], "UploadId": uid} for uid, u in self.uploads.items()
                            if u["key"].startswith(Prefix)]}

    def list_objects_v2(self, Bucket, Prefix, MaxKeys=1000):
        keys = [k for k in sorted(self.objects) if k.startswith(Prefix)][:MaxKeys]
        return {"Contents": [{"Key": k} for k in keys], "KeyCount": len(keys)}

    def get_paginator(self, name):
        outer = self

        class P:
            def paginate(self, Bucket, Prefix):
                yield {"Contents": [{"Key": k} for k in sorted(outer.objects) if k.startswith(Prefix)]}

        return P()

    def list_object_versions(self, Bucket, Prefix):
        return {"Versions": [{"Key": k, "VersionId": "1"} for k in self.objects if k.startswith(Prefix)]}

    def delete_object(self, Bucket, Key, VersionId=None):
        self.objects.pop(Key, None)

    def generate_presigned_url(self, op, Params, ExpiresIn):
        return f"https://fake.invalid/{Params['Key']}?expires={ExpiresIn}"


def b2_settings():
    load_env_file()
    values = {k: os.environ.get(k) for k in REQUIRED}
    return values if all(values.values()) else None


@pytest.fixture(scope="module", params=["fake", pytest.param("b2", marks=pytest.mark.b2)])
def store(request):
    """The same tests run against the in-memory stand-in and, when configured, real B2.

    `pytest -m "not b2"` (make test-offline) deselects the real-B2 cases even when B2_* is set."""
    if request.param == "fake":
        st = Store(FakeS3(), "fake-bucket", FAKE_PREFIX)
        yield st
        return
    values = b2_settings()
    if not values:
        pytest.skip("B2_* settings not present: skipping tests against real B2")
    st = Store(make_client(values), values["B2_BUCKET_NAME"], b2_test_prefix())
    try:
        yield st
    finally:
        st.delete_written()  # exactly the keys this module wrote, every version


@pytest.fixture(scope="session")
def recordings(tmp_path_factory):
    """Two synthetic recordings: a 20 s one (about 22 MiB) and a later 3 s one."""
    d = tmp_path_factory.mktemp("rec")
    big = synth.write_recording(d / "big.mcap", 20, seed=7, start_s=0, quiet=True)
    small = synth.write_recording(d / "small.mcap", 3, seed=8, start_s=7200, quiet=True)
    return {"big": Path(big["path"]), "small": Path(small["path"])}
