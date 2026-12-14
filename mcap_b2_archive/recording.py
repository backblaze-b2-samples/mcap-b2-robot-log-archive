"""Reading MCAP summaries and topic windows from any seekable stream (a B2 ranged object or a file)."""

import hashlib
import struct
from pathlib import Path
from typing import IO, Iterable, Iterator

from mcap.exceptions import EndOfFile, McapError
from mcap.reader import SeekingReader
from mcap.writer import CompressionType, Writer

from .errors import NotFoundError, RecordingError

# Library safety defaults stay on: chunk CRCs are validated and a record larger than this is
# refused instead of being loaded, so a hostile or corrupt file cannot make the reader allocate
# gigabytes.
RECORD_SIZE_LIMIT = 256 * 1024 * 1024
_READ_ERRORS = (McapError, EndOfFile, struct.error, UnicodeDecodeError, ValueError, KeyError, OverflowError)


def open_reader(stream: IO[bytes]) -> SeekingReader:
    try:
        return SeekingReader(stream, validate_crcs=True, record_size_limit=RECORD_SIZE_LIMIT)
    except _READ_ERRORS as exc:
        raise RecordingError("not a readable MCAP file (the MCAP header is missing or the file is truncated)") from None


def read_summary(reader: SeekingReader):
    """The summary section: channels, statistics and chunk index. Requires an indexed file."""
    try:
        summary = reader.get_summary()
    except _READ_ERRORS as exc:
        raise RecordingError("cannot read the MCAP summary (the file is truncated or corrupt)") from None
    if summary is None or summary.statistics is None or not summary.chunk_indexes:
        raise RecordingError(
            "the recording has no summary or chunk index, so topics cannot be read selectively; "
            "re-index it first (for example with `mcap recover`)"
        )
    return summary


def channel_ids(summary, topic: str) -> list[int]:
    ids = [c.id for c in summary.channels.values() if c.topic == topic]
    if not ids:
        raise NotFoundError(f"topic {topic} is not in this recording")
    return ids


def resolve_chunks(summary, topic: str, start_ns: int, end_ns: int) -> list:
    """Chunk index entries that hold `topic` messages overlapping [start_ns, end_ns)."""
    ids = set(channel_ids(summary, topic))
    return [
        ci for ci in summary.chunk_indexes
        if ids & set(ci.message_index_offsets) and ci.message_end_time >= start_ns and ci.message_start_time < end_ns
    ]


def topic_stats(summary) -> list[dict]:
    """One row per topic: schema, message count and its time range (chunk granularity)."""
    rows: dict[str, dict] = {}
    for ch in summary.channels.values():
        schema = summary.schemas.get(ch.schema_id)
        row = rows.setdefault(ch.topic, {
            "topic": ch.topic, "schema_name": schema.name if schema else "", "message_encoding": ch.message_encoding,
            "message_count": 0, "start_ns": None, "end_ns": None, "chunk_count": 0,
        })
        row["message_count"] += summary.statistics.channel_message_counts.get(ch.id, 0)
        for ci in summary.chunk_indexes:
            if ch.id in ci.message_index_offsets:
                row["start_ns"] = ci.message_start_time if row["start_ns"] is None else min(row["start_ns"], ci.message_start_time)
                row["end_ns"] = ci.message_end_time if row["end_ns"] is None else max(row["end_ns"], ci.message_end_time)
                row["chunk_count"] += 1
    return sorted(rows.values(), key=lambda r: r["topic"])


def iter_window(reader: SeekingReader, topic: str, start_ns: int, end_ns: int) -> Iterator[tuple]:
    """Yield (schema, channel, message) for `topic` with start_ns <= log_time < end_ns."""
    try:
        yield from reader.iter_messages(topics=[topic], starting_at=start_ns, ending_before=end_ns)
    except _READ_ERRORS as exc:
        raise RecordingError(f"corrupt recording while reading {topic}: {type(exc).__name__}") from None


def digest(messages: Iterable[tuple]) -> str:
    """SHA-256 over (log_time, publish_time, sequence, data) of each message, in order."""
    sha = hashlib.sha256()
    for _, _, msg in messages:
        sha.update(struct.pack("<QQI", msg.log_time, msg.publish_time, msg.sequence))
        sha.update(msg.data)
    return sha.hexdigest()


def write_messages(path: Path, messages: Iterable[tuple], chunk_size: int) -> int:
    """Write (schema, channel, message) tuples to a new MCAP and return the message count."""
    count = 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        writer = Writer(fh, chunk_size=chunk_size, compression=CompressionType.NONE)
        writer.start(profile="", library="mcap-b2-robot-log-archive")
        channels: dict[int, int] = {}
        for schema, channel, msg in messages:
            if channel.id not in channels:
                sid = writer.register_schema(schema.name, schema.encoding, schema.data) if schema else 0
                channels[channel.id] = writer.register_channel(
                    channel.topic, channel.message_encoding, sid, dict(channel.metadata)
                )
            writer.add_message(channels[channel.id], msg.log_time, msg.data, msg.publish_time, msg.sequence)
            count += 1
        writer.finish()
    return count
