"""Synthetic multi-topic MCAP recordings (camera, lidar, IMU, CAN) for the demo and the tests.

Camera and lidar messages carry deterministic opaque bytes; IMU and CAN messages are small JSON.
Topics are interleaved by time, so every chunk mixes all four, like a real recorder's output.
"""

import heapq
import json
import random
import time
from pathlib import Path
from typing import Iterator

from mcap.writer import CompressionType, Writer

from .store import Progress

BASE_NS = 1_767_225_600 * 1_000_000_000  # 2026-01-01T00:00:00Z

# topic, rate (Hz), payload bytes (None = small JSON), schema name
TOPICS = [
    ("/camera/front", 10, 48 * 1024, "synthetic/CameraFrame"),
    ("/lidar/top", 10, 64 * 1024, "synthetic/PointCloud"),
    ("/imu", 100, None, "synthetic/Imu"),
    ("/can/vehicle", 50, None, "synthetic/CanFrame"),
]
_JSON_SCHEMA = json.dumps({"type": "object"}).encode()


def _messages(topic_idx: int, seed: int, duration_s: float, start_ns: int) -> Iterator[tuple]:
    topic, rate, size, _ = TOPICS[topic_idx]
    rng = random.Random(f"{seed}:{topic}")
    step = 1_000_000_000 // rate
    for seq in range(int(duration_s * rate)):
        t = start_ns + seq * step
        if size is None:
            data = json.dumps({"seq": seq, "t_ns": t, "v": [round(rng.uniform(-1, 1), 4) for _ in range(6)]}).encode()
        else:
            data = rng.randbytes(size)
        yield (t, topic_idx, seq, data)


def write_recording(
    path: Path, duration_s: float, seed: int = 1, start_s: float = 0.0, chunk_size: int = 256 * 1024,
    label: str = "generate", quiet: bool = False,
) -> dict:
    """Write one recording; returns its size and message count."""
    path.parent.mkdir(parents=True, exist_ok=True)
    start_ns = BASE_NS + int(start_s * 1e9)
    count = 0
    progress = Progress(label, duration_s, unit="s", interval=2.0)
    with path.open("wb") as fh:
        writer = Writer(fh, chunk_size=chunk_size, compression=CompressionType.NONE)
        writer.start(profile="", library="mcap-b2-robot-log-archive")
        channels = []
        for topic, _, size, schema_name in TOPICS:
            if size is None:
                sid = writer.register_schema(schema_name, "jsonschema", _JSON_SCHEMA)
                channels.append(writer.register_channel(topic, "json", sid))
            else:
                sid = writer.register_schema(schema_name, "", b"")
                channels.append(writer.register_channel(topic, "application/octet-stream", sid))
        streams = [_messages(i, seed, duration_s, start_ns) for i in range(len(TOPICS))]
        for t, idx, seq, data in heapq.merge(*streams, key=lambda m: (m[0], m[1])):
            writer.add_message(channels[idx], log_time=t, data=data, publish_time=t, sequence=seq)
            count += 1
            if not quiet and seq % 50 == 0:
                progress.update((t - start_ns) / 1e9, f"{count} messages")
        writer.finish()
    if not quiet:
        progress.update(duration_s, f"{count} messages", force=True)
    return {"path": str(path), "bytes": path.stat().st_size, "messages": count}


def generate_fleet(out: Path, robots: int, sessions: int, duration_s: float, seed: int = 1) -> list[dict]:
    """out/<robot>/<session>/recording.mcap for each robot and session, staggered in time."""
    results = []
    for r in range(robots):
        for s in range(sessions):
            robot, session = f"robot-{chr(97 + r)}", f"session-{s + 1:02d}"
            res = write_recording(
                out / robot / session / "recording.mcap", duration_s, seed + 100 * r + s,
                start_s=3600 * s + 600 * r, label=f"generate {robot}/{session}",
            )
            res.update(robot=robot, session=session)
            results.append(res)
    return results
