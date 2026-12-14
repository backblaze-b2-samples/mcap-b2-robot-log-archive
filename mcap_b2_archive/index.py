"""Parquet topic index: one small file per session under logs/index/, queried across sessions."""

import io

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .errors import RecordingError
from .store import Store

SCHEMA = pa.schema([
    ("robot", pa.string()), ("session", pa.string()), ("topic", pa.string()), ("schema_name", pa.string()),
    ("message_encoding", pa.string()), ("message_count", pa.int64()), ("start_ns", pa.int64()),
    ("end_ns", pa.int64()), ("chunk_count", pa.int32()), ("file_bytes", pa.int64()), ("key", pa.string()),
])


def write_index(store: Store, robot: str, session: str, stats: list[dict], file_bytes: int, key: str) -> str:
    rows = [dict(r, robot=robot, session=session, file_bytes=file_bytes, key=key) for r in stats]
    table = pa.Table.from_pylist(rows, schema=SCHEMA)
    buf = io.BytesIO()
    pq.write_table(table, buf, compression="zstd")
    index_key = store.index_key(robot, session)
    store.put_bytes(index_key, buf.getvalue(), "application/vnd.apache.parquet")
    return index_key


def load_index(store: Store) -> pa.Table:
    """Read every session's index file. Tables with an unexpected schema are refused."""
    tables = []
    for key in store.list_keys(store.index_prefix):
        if not key.endswith(".parquet"):
            continue
        try:
            table = pq.read_table(io.BytesIO(store.get_bytes(key)))
        except (pa.ArrowException, OSError) as exc:
            raise RecordingError(f"unreadable index file ({type(exc).__name__})") from None
        if table.schema != SCHEMA:
            raise RecordingError("an index file has an unexpected schema; rebuild it by archiving again")
        tables.append(table)
    return pa.concat_tables(tables) if tables else SCHEMA.empty_table()


def query(table: pa.Table, topic: str, start_ns: int, end_ns: int) -> list[dict]:
    """Sessions whose `topic` time range overlaps [start_ns, end_ns), without opening any recording."""
    mask = pc.and_(
        pc.equal(table["topic"], topic),
        pc.and_(pc.less(table["start_ns"], end_ns), pc.greater_equal(table["end_ns"], start_ns)),
    )
    rows = table.filter(mask).to_pylist()
    return sorted(rows, key=lambda r: (r["robot"], r["session"]))
