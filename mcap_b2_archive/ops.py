"""The archive workflow: upload, index, query, ranged extract, re-chunk, share."""

import os
import tempfile
import time
from pathlib import Path

from .errors import ConfigError, NotFoundError, RecordingError
from . import index, recording
from .store import DEFAULT_PART, DEFAULT_WORKERS, Progress, Store

HOT_CHUNK_SIZE = 16 * 1024  # narrow chunks for a re-chunked topic file
REWRITE_READAHEAD = 8 * 1024 * 1024  # block size for the sequential read of a re-chunk


def archive(store: Store, path: Path, robot: str, session: str, part_size: int = DEFAULT_PART, verify: bool = False,
            workers: int = DEFAULT_WORKERS) -> dict:
    """Upload one finished recording, then index it from what B2 now holds."""
    if not path.is_file():
        raise ConfigError(f"recording not found: {path}")
    with path.open("rb") as fh:  # fail before any upload if the file is not an indexed MCAP
        recording.read_summary(recording.open_reader(fh))
    key = store.recording_key(robot, session)
    t0 = time.monotonic()
    up = store.upload_file(key, path, part_size, label=f"upload {robot}/{session}", workers=workers)
    seconds = time.monotonic() - t0
    if store.size_of(key) != up["bytes"]:
        raise RecordingError("the uploaded object's size differs from the local file")
    if store.stored_sha256(key) != up["sha256"]:
        raise RecordingError("the uploaded object's stored SHA-256 differs from the local file")
    verified = None
    if verify:
        sha, total = store.download_sha256(key, label=f"verify {robot}/{session}")
        if sha != up["sha256"] or total != up["bytes"]:
            raise RecordingError("read-back of the uploaded object does not match the local file")
        verified = True
    ranged = store.ranged(key)
    summary = recording.read_summary(recording.open_reader(ranged))
    stats = recording.topic_stats(summary)
    index_key = index.write_index(store, robot, session, stats, up["bytes"], key)
    return {
        **up, "robot": robot, "session": session, "seconds": seconds, "index_key": index_key,
        "topics": len(stats), "index_bytes_fetched": ranged.bytes_fetched, "read_back_verified": verified,
    }


def _source(store: Store, robot: str, session: str, topic: str, use_topic_file: bool):
    """Prefer a re-chunked topic file when one exists and really holds the topic."""
    main_key = store.recording_key(robot, session)
    if use_topic_file:
        tkey = store.topic_key(robot, session, topic)
        # A topic file is only trusted while it was cut from the recording now in B2: it records
        # that recording's SHA-256, so re-archiving a session makes an old topic file inert.
        if store.size_of(tkey) is not None and store.stored_meta(tkey).get("source-sha256") == store.stored_sha256(main_key):
            ranged = store.ranged(tkey)
            try:
                recording.channel_ids(recording.read_summary(recording.open_reader(ranged)), topic)
                return tkey, "topic-file", ranged
            except (NotFoundError, RecordingError):
                pass
    if store.size_of(main_key) is None:
        raise NotFoundError(f"no recording archived for {robot}/{session}")
    return main_key, "recording", store.ranged(main_key)


def extract(
    store: Store, robot: str, session: str, topic: str, start_ns: int, end_ns: int,
    out: Path | None = None, use_topic_file: bool = True,
) -> dict:
    """Read `topic` over [start_ns, end_ns) using ranged GETs only, and report what crossed the wire."""
    if end_ns <= start_ns:
        raise ConfigError("the end of the window must be after its start")
    _, kind, ranged = _source(store, robot, session, topic, use_topic_file)
    t0 = time.monotonic()
    reader = recording.open_reader(ranged)
    summary = recording.read_summary(reader)
    chunks = recording.resolve_chunks(summary, topic, start_ns, end_ns)
    messages = list(recording.iter_window(reader, topic, start_ns, end_ns))
    if out is not None:
        recording.write_messages(out, messages, chunk_size=HOT_CHUNK_SIZE)
    seconds = time.monotonic() - t0
    return {
        "robot": robot, "session": session, "topic": topic, "source": kind,
        "object_bytes": ranged.size, "bytes_fetched": ranged.bytes_fetched, "requests": ranged.requests,
        "fraction": ranged.bytes_fetched / ranged.size, "chunks": len(chunks), "messages": len(messages),
        "digest": recording.digest(messages), "seconds": seconds,
    }


def rechunk(store: Store, robot: str, session: str, topic: str, part_size: int = DEFAULT_PART) -> dict:
    """Write `topic` alone, in narrow chunks, to topics/ next to the full recording (which stays)."""
    key = store.recording_key(robot, session)
    if store.size_of(key) is None:
        raise NotFoundError(f"no recording archived for {robot}/{session}")
    source_sha = store.stored_sha256(key)
    if not source_sha:
        raise RecordingError("the archived recording has no stored SHA-256; archive it again before re-chunking")
    # A re-chunk reads nearly the whole recording in order, so fetch big blocks: far fewer requests.
    ranged = store.ranged(key, readahead=REWRITE_READAHEAD)
    reader = recording.open_reader(ranged)
    summary = recording.read_summary(reader)
    recording.channel_ids(summary, topic)
    stats = next(r for r in recording.topic_stats(summary) if r["topic"] == topic)
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp) / "topic.mcap"
        # Reading the topic walks most of the recording; show how far through it we are so the step
        # does not look hung. This is the read position, not bytes fetched: the summary and the
        # read-ahead blocks fetched before the first message would otherwise make it start near 12%.
        progress = Progress(f"rechunk {topic} read", ranged.size)

        def messages():
            seen = 0
            progress.update(0, force=True)
            for item in recording.iter_window(reader, topic, stats["start_ns"], stats["end_ns"] + 1):
                seen = max(seen, min(ranged.tell(), ranged.size))
                progress.update(seen)
                yield item
            progress.update(ranged.size, force=True)

        count = recording.write_messages(local, messages(), HOT_CHUNK_SIZE)
        tkey = store.topic_key(robot, session, topic)
        up = store.upload_file(tkey, local, part_size, label=f"rechunk {topic}", metadata={"source-sha256": source_sha})
    return {
        "robot": robot, "session": session, "topic": topic, "key": tkey, "messages": count,
        "topic_file_bytes": up["bytes"], "source_bytes_fetched": ranged.bytes_fetched,
    }


def share(store: Store, robot: str, session: str, expires: int, out: Path) -> str:
    """Write a presigned link to `out` (mode 0600). The link is a bearer credential, so it is never printed."""
    key = store.recording_key(robot, session)
    if store.size_of(key) is None:
        raise NotFoundError(f"no recording archived for {robot}/{session}")
    url = store.presign(key, expires)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(url + "\n")
    return key
