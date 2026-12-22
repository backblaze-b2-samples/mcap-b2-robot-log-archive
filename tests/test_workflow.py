"""The card's self-test: multipart upload, Parquet index, narrow ranged reads, re-chunking.

Runs against an in-memory S3 stand-in always, and against real B2 (under MCAP_ARCHIVE_TEST_PREFIX,
or a fresh mcap-b2-robot-log-archive/tests-<timestamp>-<hex>/ prefix) when B2_* settings are present.
"""

import hashlib
import os
import stat
import urllib.request

import pytest
from mcap.reader import SeekingReader

from mcap_b2_archive import index, ops, recording
from mcap_b2_archive.errors import ConfigError, NotFoundError, RecordingError, StorageError
from mcap_b2_archive.store import FETCH_ATTEMPTS, MIN_PART, Store
from mcap_b2_archive.synth import BASE_NS
from tests.conftest import FakeS3

PART = 8 * 1024 * 1024
S = 1_000_000_000
WINDOW = (BASE_NS + 8 * S, BASE_NS + 9 * S)  # one second out of twenty


def local_window(path, topic, start, end):
    with path.open("rb") as fh:
        return [(m.log_time, m.publish_time, m.sequence, m.data)
                for _, _, m in recording.iter_window(recording.open_reader(fh), topic, start, end)]


def read_mcap(path, topic):
    with path.open("rb") as fh:
        reader = SeekingReader(fh)
        return [(m.log_time, m.publish_time, m.sequence, m.data) for _, _, m in reader.iter_messages(topics=[topic])]


@pytest.fixture(scope="module")
def archived(store, recordings, request):
    # Pytest prints nothing during a long upload; say what is happening so the run does not look stuck.
    reporter = request.config.pluginmanager.get_plugin("terminalreporter")
    if reporter:
        reporter.write_line("\n  archiving the test recordings (against real B2 this can take several minutes)...")
    big = ops.archive(store, recordings["big"], "robot-a", "session-01", PART, verify=True)
    small = ops.archive(store, recordings["small"], "robot-b", "session-02", PART, verify=True)
    return {"big": big, "small": small}


def test_large_recording_goes_up_as_multipart_and_reads_back_identical(store, recordings, archived):
    big = archived["big"]
    local = recordings["big"].read_bytes()
    assert big["bytes"] == len(local) and big["parts"] == 3 and len(local) > 2 * PART
    assert big["sha256"] == hashlib.sha256(local).hexdigest()
    assert big["read_back_verified"] is True  # archive(verify=True) hashed the object it downloaded
    assert store.size_of(store.recording_key("robot-a", "session-01")) == len(local)
    assert store.stored_sha256(store.recording_key("robot-a", "session-01")) == big["sha256"]


def test_small_recording_uses_a_single_put(archived):
    assert archived["small"]["parts"] == 1 and archived["small"]["read_back_verified"] is True


def test_narrow_window_returns_the_same_messages_and_fetches_a_small_fraction(store, recordings, archived, tmp_path):
    out = tmp_path / "imu.mcap"
    for topic in ("/imu", "/camera/front", "/lidar/top", "/can/vehicle"):
        rep = ops.extract(store, "robot-a", "session-01", topic, *WINDOW, out=out, use_topic_file=False)
        expected = local_window(recordings["big"], topic, *WINDOW)
        assert rep["messages"] == len(expected) > 0
        assert read_mcap(out, topic) == expected  # every message equal: times, sequence, payload bytes
        assert rep["digest"] == recording.digest(
            recording.iter_window(recording.open_reader(recordings["big"].open("rb")), topic, *WINDOW))
        assert rep["source"] == "recording"
        assert 0 < rep["bytes_fetched"] < 0.15 * rep["object_bytes"], rep
        assert rep["requests"] >= 2


def test_topics_are_interleaved_so_chunks_cannot_be_read_by_topic_alone(recordings):
    with recordings["big"].open("rb") as fh:
        summary = recording.read_summary(recording.open_reader(fh))
    assert all(len(ci.message_index_offsets) == 4 for ci in summary.chunk_indexes[:-1])


def test_extract_never_downloads_the_whole_recording(store, archived):
    if isinstance(store.client, FakeS3):
        before = len(store.client.full_gets)
        ops.extract(store, "robot-a", "session-01", "/imu", *WINDOW, use_topic_file=False)
        assert len(store.client.full_gets) == before
        assert all(size < 2 * 1024 * 1024 for key, size in store.client.ranged_gets if key.endswith("recording.mcap"))


def test_index_query_finds_sessions_without_opening_recordings(store, archived):
    fake = store.client if isinstance(store.client, FakeS3) else None
    gets_before = len(fake.full_gets) + len(fake.ranged_gets) if fake else 0
    table = index.load_index(store)
    hits = index.query(table, "/imu", *WINDOW)
    assert [(r["robot"], r["session"]) for r in hits] == [("robot-a", "session-01")]
    later = index.query(table, "/lidar/top", BASE_NS + 7200 * S, BASE_NS + 7201 * S)
    assert [(r["robot"], r["session"]) for r in later] == [("robot-b", "session-02")]
    assert index.query(table, "/imu", BASE_NS + 100 * S, BASE_NS + 101 * S) == []
    assert index.query(table, "/no/such/topic", *WINDOW) == []
    row = hits[0]
    assert row["message_count"] == 2000 and row["file_bytes"] == archived["big"]["bytes"] and row["chunk_count"] > 10
    assert row["schema_name"] == "synthetic/Imu"
    if fake:  # querying read only the small Parquet files
        indexed = {k for k in fake.objects if "/logs/index/" in k}
        assert len(fake.full_gets) + len(fake.ranged_gets) - gets_before == len(indexed)


def test_rechunked_hot_topic_fetches_fewer_bytes_for_the_same_messages(store, archived, recordings, tmp_path):
    before = ops.extract(store, "robot-a", "session-01", "/imu", *WINDOW)
    rep = ops.rechunk(store, "robot-a", "session-01", "/imu", PART)
    assert store.size_of(store.recording_key("robot-a", "session-01")) == archived["big"]["bytes"]  # the original stays
    assert rep["messages"] == 2000 and rep["topic_file_bytes"] < 0.05 * archived["big"]["bytes"]
    out = tmp_path / "hot.mcap"
    after = ops.extract(store, "robot-a", "session-01", "/imu", *WINDOW, out=out)
    assert after["source"] == "topic-file" and before["source"] == "recording"
    assert after["digest"] == before["digest"] and after["messages"] == before["messages"] == 100
    assert read_mcap(out, "/imu") == local_window(recordings["big"], "/imu", *WINDOW)
    assert after["bytes_fetched"] < before["bytes_fetched"] / 4, (before, after)
    forced = ops.extract(store, "robot-a", "session-01", "/imu", *WINDOW, use_topic_file=False)
    assert forced["source"] == "recording" and forced["bytes_fetched"] == before["bytes_fetched"]


def test_presigned_link_is_written_privately_and_serves_the_recording(store, archived, tmp_path):
    link = tmp_path / "link.txt"
    ops.share(store, "robot-a", "session-01", 300, link)
    assert stat.S_IMODE(os.stat(link).st_mode) == 0o600
    url = link.read_text().strip()
    if isinstance(store.client, FakeS3):
        assert "robot-a/session-01/recording.mcap" in url
    else:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Range": "bytes=0-7"}), timeout=30) as resp:
            assert resp.status == 206 and resp.read()[1:5] == b"MCAP"
    with pytest.raises(ConfigError):
        ops.share(store, "robot-a", "session-01", 10**9, tmp_path / "x.txt")


def test_missing_things_fail_with_not_found(store, archived):
    with pytest.raises(NotFoundError):
        ops.extract(store, "robot-a", "no-such-session", "/imu", *WINDOW)
    with pytest.raises(NotFoundError):
        ops.extract(store, "robot-a", "session-01", "/no/such/topic", *WINDOW)
    with pytest.raises(NotFoundError):
        ops.rechunk(store, "robot-z", "session-01", "/imu")
    with pytest.raises(ConfigError):
        ops.extract(store, "robot-a", "session-01", "/imu", WINDOW[1], WINDOW[0])
    with pytest.raises(ConfigError):
        ops.extract(store, "../robot", "session-01", "/imu", *WINDOW)


def test_a_file_that_is_not_mcap_is_refused_before_any_upload(store, tmp_path):
    junk = tmp_path / "junk.mcap"
    junk.write_bytes(b"this is not an mcap file at all" * 100)
    written = set(store.written)
    with pytest.raises(RecordingError):
        ops.archive(store, junk, "robot-a", "junk", PART)
    assert store.written == written
    with pytest.raises(ConfigError):
        ops.archive(store, tmp_path / "missing.mcap", "robot-a", "junk", PART)


def test_corrupt_chunk_is_detected_by_crc_validation(store, recordings, tmp_path):
    """Negative test for the library safety default: chunk CRCs are validated on every read."""
    data = bytearray(recordings["small"].read_bytes())
    with recordings["small"].open("rb") as fh:
        summary = recording.read_summary(recording.open_reader(fh))
    ci = summary.chunk_indexes[1]
    data[ci.chunk_start_offset + ci.chunk_length // 2] ^= 0xFF  # flip one byte inside a chunk's data
    bad = tmp_path / "bad.mcap"
    bad.write_bytes(bytes(data))
    ops.archive(store, bad, "robot-c", "corrupt", PART)  # summary is intact, so it indexes fine
    start = ci.message_start_time
    with pytest.raises(RecordingError):
        ops.extract(store, "robot-c", "corrupt", "/imu", start, start + S, use_topic_file=False)


def test_oversized_record_claims_are_refused(tmp_path):
    """Negative test for the record size limit: a header claiming a giant record is not loaded."""
    import struct
    from mcap.stream_reader import StreamReader
    magic = b"\x89MCAP0\r\n"
    evil = tmp_path / "evil.mcap"
    evil.write_bytes(magic + struct.pack("<BQ", 0x01, 2**40) + b"\x00" * 64)
    with evil.open("rb") as fh:
        with pytest.raises(Exception) as err:
            list(StreamReader(fh, record_size_limit=recording.RECORD_SIZE_LIMIT).records)
    assert "limit" in str(err.value).lower() or "Record" in type(err.value).__name__
    assert recording.RECORD_SIZE_LIMIT <= 256 * 1024 * 1024


def test_failed_multipart_upload_is_aborted_and_the_next_run_works(recordings):
    from mcap_b2_archive.store import Store
    fake = FakeS3()
    fake.fail_part = 2
    st = Store(fake, "b", "run/")
    with pytest.raises(StorageError):
        ops.archive(st, recordings["big"], "robot-a", "session-01", PART)
    assert fake.aborted == 1 and fake.uploads == {} and st.written == set() and fake.objects == {}
    fake.fail_part = None
    rep = ops.archive(st, recordings["big"], "robot-a", "session-01", PART)
    assert rep["parts"] == 3 and st.recording_key("robot-a", "session-01") in fake.objects


def test_part_size_below_the_b2_minimum_is_refused(store, recordings):
    with pytest.raises(ConfigError):
        store.upload_file(store.prefix + "x", recordings["big"], part_size=MIN_PART - 1)


def test_rearchiving_a_session_makes_its_old_topic_file_inert(store, recordings, tmp_path):
    """A topic file cut from an older recording must never answer for the newer one."""
    from mcap_b2_archive import synth
    ops.archive(store, recordings["small"], "robot-d", "stale", PART)
    ops.rechunk(store, "robot-d", "stale", "/imu", PART)
    start, end = BASE_NS + 7200 * S, BASE_NS + 7201 * S
    assert ops.extract(store, "robot-d", "stale", "/imu", start, end)["source"] == "topic-file"
    other = synth.write_recording(tmp_path / "other.mcap", 3, seed=99, start_s=7200, quiet=True)
    ops.archive(store, tmp_path / "other.mcap", "robot-d", "stale", PART)
    rep = ops.extract(store, "robot-d", "stale", "/imu", start, end)
    assert rep["source"] == "recording"
    expected = local_window(tmp_path / "other.mcap", "/imu", start, end)
    assert rep["messages"] == len(expected) > 0
    assert rep["digest"] == recording.digest(
        recording.iter_window(recording.open_reader((tmp_path / "other.mcap").open("rb")), "/imu", start, end))
    ops.rechunk(store, "robot-d", "stale", "/imu", PART)  # cutting a fresh topic file works again
    assert ops.extract(store, "robot-d", "stale", "/imu", start, end)["source"] == "topic-file"


def test_query_rejects_an_inverted_window(store, capsys):
    from mcap_b2_archive import cli
    with pytest.raises(ConfigError):
        cli.cmd_query(type("A", (), {"topic": "/imu", "start": "10", "end": "5"}), store)


def _archived_fake(recordings):
    fake = FakeS3()
    st = Store(fake, "b", "run/")
    ops.archive(st, recordings["big"], "robot-a", "session-01", PART)
    return fake, st


def test_rechunk_reads_the_recording_in_few_large_requests(recordings):
    fake, st = _archived_fake(recordings)
    fake.ranged_gets.clear()
    ops.rechunk(st, "robot-a", "session-01", "/imu", PART)
    reads = [n for key, n in fake.ranged_gets if key.endswith("recording.mcap")]
    print("rechunk ranged reads:", len(reads))
    assert len(reads) <= 12 and max(reads) <= ops.REWRITE_READAHEAD


def test_a_network_stall_during_a_ranged_read_is_retried(recordings, monkeypatch, capsys):
    fake, st = _archived_fake(recordings)
    monkeypatch.setattr("mcap_b2_archive.store.time.sleep", lambda s: None)
    fake.fail_get = 2
    rep = ops.rechunk(st, "robot-a", "session-01", "/imu", PART)
    assert fake.fail_get == 0 and rep["messages"] > 0
    assert capsys.readouterr().err.count("retrying") == 2


def test_a_ranged_read_gives_up_after_repeated_network_errors(recordings, monkeypatch):
    fake, st = _archived_fake(recordings)
    monkeypatch.setattr("mcap_b2_archive.store.time.sleep", lambda s: None)
    fake.fail_get = 100
    with pytest.raises(StorageError):
        ops.rechunk(st, "robot-a", "session-01", "/imu", PART)
    assert fake.fail_get == 100 - FETCH_ATTEMPTS


def test_upload_that_cannot_be_cancelled_is_reported_and_cancelled_by_the_next_upload(recordings, capsys):
    fake = FakeS3()
    fake.fail_part, fake.fail_abort = 2, True  # the part fails, and so does cancelling it (no network)
    st = Store(fake, "b", "run/")
    with pytest.raises(StorageError):
        ops.archive(st, recordings["big"], "robot-a", "session-01", PART)
    key = st.recording_key("robot-a", "session-01")
    assert len(fake.uploads) == 1 and st.unfinished == {key}  # still open in B2, and we know it
    assert "still open in B2" in capsys.readouterr().err
    fake.fail_part, fake.fail_abort = None, False
    rep = ops.archive(st, recordings["big"], "robot-a", "session-01", PART)
    assert fake.uploads == {} and key in fake.objects and rep["parts"] == 3  # the leftover is gone
    assert "cancelled an unfinished upload" in capsys.readouterr().err


def test_a_key_that_cannot_list_uploads_still_uploads(recordings):
    fake = FakeS3()
    fake.fail_list = True
    st = Store(fake, "b", "run/")
    rep = ops.archive(st, recordings["big"], "robot-a", "session-01", PART)
    assert rep["parts"] == 3 and fake.uploads == {}


def test_rechunk_progress_starts_at_zero_and_never_repeats_a_line(recordings, capsys):
    import re
    fake, st = _archived_fake(recordings)
    capsys.readouterr()
    ops.rechunk(st, "robot-a", "session-01", "/imu", PART)
    lines = [ln for ln in capsys.readouterr().err.splitlines() if ln.startswith("[rechunk /imu read]")]
    pcts = [float(re.search(r"\]\s+([\d.]+)%", ln).group(1)) for ln in lines]
    assert pcts[0] == 0.0 and pcts[-1] == 100.0
    assert pcts == sorted(pcts)  # never goes backwards
    assert len(lines) == len(set(lines))  # no line is printed twice


def test_single_put_prints_progress_from_zero_to_done(recordings, capsys):
    import re
    fake = FakeS3()
    st = Store(fake, "b", "run/")
    ops.archive(st, recordings["small"], "robot-b", "session-02", PART)  # 3 MiB: one put
    lines = [ln for ln in capsys.readouterr().err.splitlines() if ln.startswith("[upload robot-b/session-02]")]
    pcts = [float(re.search(r"\]\s+([\d.]+)%", ln).group(1)) for ln in lines]
    assert pcts[0] == 0.0 and pcts[-1] == 100.0 and pcts == sorted(pcts)
    assert lines[0].endswith("single put") and lines[-1].endswith("single put done")
    assert all("single put" not in ln for ln in lines[1:-1])  # the label is not repeated on every line
    assert len(lines) == len(set(lines))


def test_upload_progress_ignores_the_checksum_pass_and_follows_the_send():
    from mcap_b2_archive.store import _ProgressBody

    seen = []
    body = _ProgressBody(b"x" * 100, seen.append)
    body.read(100)  # checksum pass: fast, not network progress
    assert seen == []
    body.seek(0)    # botocore rewinds before the real send
    body.read(20)
    body.read(80)
    assert seen == [20, 100]


class _SlowS3(FakeS3):
    """Counts how many parts are being sent at the same moment."""

    def __init__(self, delay=0.05):
        super().__init__()
        import threading
        self.delay, self.active, self.peak, self._lock = delay, 0, 0, threading.Lock()

    def upload_part(self, Bucket, Key, UploadId, PartNumber, Body, **kw):
        import time
        with self._lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            time.sleep(self.delay)
            return super().upload_part(Bucket, Key, UploadId, PartNumber, Body, **kw)
        finally:
            with self._lock:
                self.active -= 1


def _parts_file(tmp_path, parts=9):
    data = b"".join(bytes([i]) * MIN_PART for i in range(parts)) + b"tail"
    f = tmp_path / "many.bin"
    f.write_bytes(data)
    return f, data


@pytest.mark.parametrize("workers", [1, 4])
def test_parallel_upload_keeps_the_bytes_and_the_part_order(tmp_path, workers):
    f, data = _parts_file(tmp_path)
    fake = _SlowS3()
    out = Store(fake, "b", "run/").upload_file("run/x", f, part_size=MIN_PART, workers=workers)
    assert out["parts"] == 10 and fake.objects["run/x"] == data
    assert fake.peak <= workers and (fake.peak > 1 if workers > 1 else fake.peak == 1)


def test_parallel_upload_never_sends_more_parts_than_workers(tmp_path):
    f, _ = _parts_file(tmp_path, parts=12)
    fake = _SlowS3()
    Store(fake, "b", "run/").upload_file("run/x", f, part_size=MIN_PART, workers=3)
    assert fake.peak == 3


def test_failed_part_in_a_parallel_upload_aborts_and_leaves_nothing(tmp_path):
    f, _ = _parts_file(tmp_path)
    fake = _SlowS3()
    fake.fail_part = 5
    st = Store(fake, "b", "run/")
    with pytest.raises(StorageError):
        st.upload_file("run/x", f, part_size=MIN_PART, workers=4)
    assert fake.active == 0  # running parts finished before the upload was cancelled
    assert fake.aborted == 1 and fake.uploads == {} and fake.objects == {} and st.written == set()
    fake.fail_part = None
    assert st.upload_file("run/x", f, part_size=MIN_PART, workers=4)["parts"] == 10


def test_parallel_upload_progress_only_goes_up_and_ends_at_100(tmp_path, capsys):
    f, _ = _parts_file(tmp_path)
    Store(_SlowS3(0.01), "b", "run/").upload_file("run/x", f, part_size=MIN_PART, workers=4)
    pct = [float(line.split("%")[0].split()[-1]) for line in capsys.readouterr().err.splitlines() if "%" in line]
    assert pct == sorted(pct) and pct[-1] == 100.0


@pytest.mark.parametrize("workers", [0, 17])
def test_workers_outside_the_allowed_range_are_refused(tmp_path, workers):
    f, _ = _parts_file(tmp_path)
    with pytest.raises(ConfigError):
        Store(FakeS3(), "b", "run/").upload_file("run/x", f, part_size=MIN_PART, workers=workers)


def test_archive_dir_without_workers_uses_the_default(recordings, tmp_path):
    """`demo` calls cmd_archive_dir with no `workers` attribute; it must fall back to the default."""
    import argparse
    import shutil

    from mcap_b2_archive import cli
    dest = tmp_path / "robot-x" / "session-01"
    dest.mkdir(parents=True)
    shutil.copy(recordings["small"], dest / "recording.mcap")
    st = Store(FakeS3(), "fake-bucket", "fake-prefix/no-workers/")
    cli.cmd_archive_dir(argparse.Namespace(dir=str(tmp_path), part_size=MIN_PART, verify=True), st)


def test_manifest_lists_finished_objects_when_a_later_upload_fails(recordings, tmp_path, monkeypatch):
    """A command that fails part way still records what it finished, so cleanup can remove it."""
    import json
    import shutil

    from mcap_b2_archive import cli
    from tests.conftest import _client_error
    for robot in ("robot-a", "robot-b"):
        dest = tmp_path / "rec" / robot / "session-01"
        dest.mkdir(parents=True)
        shutil.copy(recordings["small"], dest / "recording.mcap")

    class FailsOnRobotB(FakeS3):
        def put_object(self, Bucket, Key, Body, Metadata=None, **kw):
            if "/robot-b/" in Key:
                raise _client_error("InternalError", 500, "PutObject")
            return super().put_object(Bucket, Key, Body, Metadata, **kw)

    st = Store(FailsOnRobotB(), "fake-bucket", "fake-prefix/manifest/")
    monkeypatch.setattr(cli, "build_store", lambda args: st)
    manifest = tmp_path / "m.json"
    code = cli.main(["archive-dir", str(tmp_path / "rec"), "--manifest", str(manifest)])
    assert code == 4
    keys = json.loads(manifest.read_text())["keys"]
    assert keys and all("/robot-a/" in k for k in keys)
    assert sorted(keys) == sorted(st.written)
