"""Archive MCAP robot recordings in Backblaze B2, find sessions by topic and time, and read one topic with ranged GETs."""

import argparse
import json
import secrets
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import USER_AGENT_EXTRA, __version__, index, ops, recording, synth
from .config import make_client, settings
from .errors import ArchiveError, ConfigError, RecordingError
from .store import DEFAULT_PART, DEFAULT_WORKERS, MAX_WORKERS, Store

DEFAULT_PREFIX = "mcap-b2-robot-log-archive/"  # stable, so an archive accumulates across runs


def parse_time(text: str) -> int:
    """Epoch seconds (1767225630.5) or ISO-8601 (2026-01-01T00:00:30Z) to nanoseconds."""
    try:
        return int(float(text) * 1_000_000_000)
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ConfigError(f"cannot read time {text!r}: use epoch seconds or ISO-8601 like 2026-01-01T00:00:30Z") from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1_000_000_000)


def fmt_time(ns: int) -> str:
    return datetime.fromtimestamp(ns / 1e9, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def mib(n: float) -> str:
    return f"{n / 1048576:.2f} MiB"


def build_store(args) -> Store:
    prefix = DEFAULT_PREFIX if args.prefix is None else args.prefix
    return Store(make_client(settings()), settings()["B2_BUCKET_NAME"], prefix)


def save_manifest(store: Store, path: str | None) -> None:
    if not path:
        return
    p = Path(path)
    keys = set(json.loads(p.read_text())["keys"]) if p.is_file() else set()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"keys": sorted(keys | store.written)}, indent=2) + "\n")


def print_transfer(rep: dict) -> None:
    print(f"  source            {rep['source']} ({rep['robot']}/{rep['session']})")
    print(f"  object size       {mib(rep['object_bytes'])}")
    print(f"  bytes fetched     {mib(rep['bytes_fetched'])}  ({100 * rep['fraction']:.2f}% of the object)")
    print(f"  ranged GETs       {rep['requests']}")
    print(f"  chunks needed     {rep['chunks']}")
    print(f"  messages read     {rep['messages']} on {rep['topic']}")
    print(f"  read time         {rep['seconds'] * 1000:.0f} ms")


def cmd_generate(a, _):
    for r in synth.generate_fleet(Path(a.out), a.robots, a.sessions, a.duration, a.seed):
        print(f"{r['robot']}/{r['session']}  {mib(r['bytes'])}  {r['messages']} messages  -> {r['path']}")


def cmd_archive(a, store):
    rep = ops.archive(store, Path(a.file), a.robot, a.session, a.part_size, a.verify,
                      getattr(a, "workers", DEFAULT_WORKERS))
    print(f"archived {a.robot}/{a.session}: {mib(rep['bytes'])} in {rep['parts']} part(s), {rep['seconds']:.1f}s, "
          f"{rep['topics']} topics indexed, read-back {'verified' if rep['read_back_verified'] else 'not requested'}")


def cmd_archive_dir(a, store):
    files = sorted(Path(a.dir).glob("*/*/recording.mcap"))
    if not files:
        raise ConfigError(f"no <robot>/<session>/recording.mcap files under {a.dir}")
    for i, f in enumerate(files, 1):
        print(f"[{i}/{len(files)}] {f.parent.parent.name}/{f.parent.name}", file=sys.stderr, flush=True)
        cmd_archive(argparse.Namespace(file=str(f), robot=f.parent.parent.name, session=f.parent.name,
                                       part_size=a.part_size, verify=a.verify,
                                       workers=getattr(a, "workers", DEFAULT_WORKERS)), store)


def cmd_query(a, store):
    start_ns, end_ns = parse_time(a.start), parse_time(a.end)
    if end_ns <= start_ns:
        raise ConfigError("the end of the window must be after its start")
    rows = index.query(index.load_index(store), a.topic, start_ns, end_ns)
    if not rows:
        print(f"no archived session has {a.topic} in that window")
        return
    print(f"{'robot':<10} {'session':<12} {'messages':>9}  {'topic range (chunk granularity)':<50} {'size':>11}")
    for r in rows:
        print(f"{r['robot']:<10} {r['session']:<12} {r['message_count']:>9}  "
              f"{fmt_time(r['start_ns'])} .. {fmt_time(r['end_ns'])} {mib(r['file_bytes']):>11}")


def cmd_extract(a, store):
    rep = ops.extract(store, a.robot, a.session, a.topic, parse_time(a.start), parse_time(a.end),
                      Path(a.out) if a.out else None, not a.no_topic_file)
    print("transfer report")
    print_transfer(rep)
    if a.out:
        print(f"  wrote             {a.out}")


def cmd_rechunk(a, store):
    rep = ops.rechunk(store, a.robot, a.session, a.topic, a.part_size)
    print(f"re-chunked {a.topic}: {rep['messages']} messages, {mib(rep['topic_file_bytes'])} topic file "
          f"(read {mib(rep['source_bytes_fetched'])} of the full recording); the full recording stays")


def cmd_share(a, store):
    ops.share(store, a.robot, a.session, a.expires, Path(a.out))
    print(f"wrote a presigned link for {a.robot}/{a.session} to {a.out} (valid {a.expires}s). "
          "Treat the file like a password: anyone holding the link can read the recording.")


def cmd_cleanup(a, store):
    p = Path(a.manifest)
    if not p.is_file():
        raise ConfigError(f"manifest not found: {a.manifest}")
    store.written = set(json.loads(p.read_text())["keys"])
    removed = store.delete_written()
    p.unlink()
    print(f"removed {removed} object version(s) listed in the manifest")


def demo_prefix(given: str | None) -> str:
    """The demo's prefix: the one given with --prefix, else a fresh one per run."""
    if given is not None:
        return given
    return f"{DEFAULT_PREFIX}demo-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{secrets.token_hex(2)}/"


def ensure_no_archive(store: Store) -> None:
    """The demo cleans up every version of the keys it writes, so it never runs over an existing archive."""
    if store.list_keys(store.prefix + "logs/"):
        raise ConfigError(f"the prefix '{store.prefix}' already holds an archive; give the demo an empty "
                          "prefix with --prefix")


def cmd_demo(a, _):
    if a.keep and not a.manifest:
        raise ConfigError("--keep needs --manifest, so the kept objects can be cleaned up exactly")
    store = build_store(argparse.Namespace(prefix=demo_prefix(a.prefix)))
    print(f"demo prefix: {store.prefix}")
    ensure_no_archive(store)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            plan = [("robot-a", "session-01", a.duration, 0), ("robot-a", "session-02", a.duration / 2, 3600),
                    ("robot-b", "session-01", a.duration / 2, 600)]
            print("== 1. generate recordings (camera, lidar, IMU, CAN)")
            for n, (robot, session, dur, start) in enumerate(plan):
                synth.write_recording(tmp / robot / session / "recording.mcap", dur, seed=1 + n, start_s=start,
                                      label=f"generate {robot}/{session}")
            print("== 2. archive with multipart upload, verify byte for byte, build the Parquet index")
            cmd_archive_dir(argparse.Namespace(dir=str(tmp), part_size=DEFAULT_PART, verify=True), store)
            t0 = synth.BASE_NS
            start_ns, end_ns = t0 + int(a.duration / 2 * 1e9), t0 + int((a.duration / 2 + 1) * 1e9)
            print(f"== 3. which sessions have /imu between {fmt_time(start_ns)} and {fmt_time(end_ns)}?")
            cmd_query(argparse.Namespace(topic="/imu", start=str(start_ns / 1e9), end=str(end_ns / 1e9)), store)
            print("== 4. read /camera/front over that 1 s window from the largest recording (ranged GETs)")
            base = ops.extract(store, "robot-a", "session-01", "/camera/front", start_ns, end_ns)
            print_transfer(base)
            local = recording.digest(recording.iter_window(
                recording.open_reader((tmp / "robot-a/session-01/recording.mcap").open("rb")), "/camera/front", start_ns, end_ns))
            same = local == base["digest"]
            print(f"  messages vs local source: {'identical' if same else 'DIFFERENT'}")
            if not same:
                raise RecordingError("extracted messages differ from the source recording")
            print("== 5. hot topic /imu: read, re-chunk, read again")
            before = ops.extract(store, "robot-a", "session-01", "/imu", start_ns, end_ns)
            print_transfer(before)
            cmd_rechunk(argparse.Namespace(robot="robot-a", session="session-01", topic="/imu", part_size=DEFAULT_PART), store)
            after = ops.extract(store, "robot-a", "session-01", "/imu", start_ns, end_ns)
            print_transfer(after)
            print(f"  bytes fetched: {mib(before['bytes_fetched'])} -> {mib(after['bytes_fetched'])} "
                  f"({before['bytes_fetched'] / after['bytes_fetched']:.0f}x fewer); same messages: {before['digest'] == after['digest']}")
            if not (after["bytes_fetched"] < before["bytes_fetched"] and after["digest"] == before["digest"]):
                raise RecordingError("re-chunking did not reduce the bytes fetched for the hot topic")
            print("== 6. presigned link for a visualization tool")
            link = tmp / "link.txt"
            ops.share(store, "robot-a", "session-01", 300, link)
            req = urllib.request.Request(link.read_text().strip(), headers={"Range": "bytes=0-7"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                magic = resp.read()
            print(f"  link works: fetched {len(magic)} bytes, MCAP magic {'present' if magic[1:5] == b'MCAP' else 'MISSING'}")
            if magic[1:5] != b"MCAP":
                raise RecordingError("the presigned link did not return an MCAP file")
    finally:
        if a.keep:
            print("kept: objects stay under the demo prefix; remove them later with `cleanup --manifest <file>`")
            save_manifest(store, a.manifest)
        else:
            print(f"== cleanup: removed {store.delete_written()} object version(s) this demo wrote")
    print("demo OK")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="b2-mcap-archive", description=__doc__)
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__} ({USER_AGENT_EXTRA})")
    p.add_argument("--prefix", default=None,
                   help=f"key prefix placed before logs/ (default: {DEFAULT_PREFIX}; "
                        "the demo uses a fresh one per run unless given)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_, needs_b2=True):
        sp = sub.add_parser(name, help=help_)
        sp.set_defaults(fn=fn, needs_b2=needs_b2)
        return sp

    def manifest(sp):
        sp.add_argument("--manifest", help="record every key this command writes, for a later `cleanup`")

    def target(sp):
        sp.add_argument("--robot", required=True)
        sp.add_argument("--session", required=True)

    sp = add("generate", cmd_generate, "write synthetic recordings to a local folder", False)
    sp.add_argument("--out", required=True)
    sp.add_argument("--robots", type=int, default=2)
    sp.add_argument("--sessions", type=int, default=2)
    sp.add_argument("--duration", type=float, default=30, help="seconds per recording (about 1.1 MiB/s)")
    sp.add_argument("--seed", type=int, default=1)

    sp = add("archive", cmd_archive, "upload one recording and index it")
    sp.add_argument("file")
    target(sp)
    sp.add_argument("--part-size", type=int, default=DEFAULT_PART)
    sp.add_argument("--workers", type=int, default=DEFAULT_WORKERS,
                    help=f"parts of a multipart upload sent at the same time (1 to {MAX_WORKERS}, default %(default)s)")
    sp.add_argument("--verify", action="store_true", help="download it again and compare SHA-256")
    manifest(sp)

    sp = add("archive-dir", cmd_archive_dir, "archive every <robot>/<session>/recording.mcap in a folder")
    sp.add_argument("dir")
    sp.add_argument("--part-size", type=int, default=DEFAULT_PART)
    sp.add_argument("--workers", type=int, default=DEFAULT_WORKERS,
                    help=f"parts of a multipart upload sent at the same time (1 to {MAX_WORKERS}, default %(default)s)")
    sp.add_argument("--verify", action="store_true")
    manifest(sp)

    sp = add("query", cmd_query, "find sessions that hold a topic in a time window, from the Parquet index")
    sp.add_argument("--topic", required=True)
    sp.add_argument("--start", required=True, help="epoch seconds or ISO-8601")
    sp.add_argument("--end", required=True)

    sp = add("extract", cmd_extract, "read one topic over a time window with ranged GETs")
    target(sp)
    sp.add_argument("--topic", required=True)
    sp.add_argument("--start", required=True)
    sp.add_argument("--end", required=True)
    sp.add_argument("--out", help="write the extracted messages to this MCAP file")
    sp.add_argument("--no-topic-file", action="store_true", help="ignore a re-chunked topic file")

    sp = add("rechunk", cmd_rechunk, "write one hot topic into its own narrow-chunk file")
    target(sp)
    sp.add_argument("--topic", required=True)
    sp.add_argument("--part-size", type=int, default=DEFAULT_PART)
    manifest(sp)

    sp = add("share", cmd_share, "write a presigned link to a recording into a file")
    target(sp)
    sp.add_argument("--out", required=True)
    sp.add_argument("--expires", type=int, default=3600, help="lifetime in seconds (max 604800)")

    sp = add("cleanup", cmd_cleanup, "delete exactly the objects listed in a manifest")
    sp.add_argument("--manifest", required=True, help="manifest written by an earlier command")

    sp = add("demo", cmd_demo, "run the whole workflow on a larger recording and clean up", False)
    sp.add_argument("--duration", type=float, default=40, help="seconds in the largest recording (about 1.1 MiB per second)")
    sp.add_argument("--keep", action="store_true", help="leave the demo's objects in B2 (needs --manifest)")
    manifest(sp)
    return p


def main(argv=None) -> int:
    sys.stdout.reconfigure(line_buffering=True)  # keep stdout and progress (stderr) in order
    args = build_parser().parse_args(argv)
    store = None
    try:
        store = build_store(args) if args.needs_b2 else None
        try:
            args.fn(args, store)
        finally:
            # Also on an error or Ctrl-C: objects finished before it stay listed for cleanup.
            if store is not None and args.cmd != "cleanup":
                save_manifest(store, getattr(args, "manifest", None))
        return 0
    except ArchiveError as exc:
        print(f"error[{type(exc).__name__}]: {exc}", file=sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        if store is not None and store.unfinished:
            print("interrupted; an unfinished upload could not be cancelled and is still open in B2: "
                  "uploading the same recording again cancels it", file=sys.stderr)
        else:
            print("interrupted; no partial upload was left in B2 and the archive is still usable", file=sys.stderr)
        return 130
