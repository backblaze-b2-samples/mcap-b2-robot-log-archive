import pytest

from mcap_b2_archive.errors import ConfigError, StorageError
from mcap_b2_archive.store import RangedObject, Store, check_name, key_prefix, topic_file_name
from tests.conftest import FakeS3


@pytest.mark.parametrize("bad", ["../x", "a/b", "", ".hidden", "x" * 65, "a..b", "a b", "a\nb"])
def test_names_that_could_escape_the_prefix_are_refused(bad):
    with pytest.raises(ConfigError):
        check_name("session", bad)


def test_robot_name_index_is_reserved():
    with pytest.raises(ConfigError):
        check_name("robot", "index")
    assert check_name("session", "index") == "index"


def test_key_layout_follows_the_card():
    st = Store(FakeS3(), "b", "run/")
    assert st.recording_key("robot-a", "s1") == "run/logs/robot-a/s1/recording.mcap"
    assert st.topic_key("robot-a", "s1", "/imu").startswith("run/logs/robot-a/s1/topics/imu-")
    assert st.index_key("robot-a", "s1") == "run/logs/index/robot-a/s1.parquet"


def test_topic_file_names_differ_for_lookalike_topics():
    assert topic_file_name("/a/b") != topic_file_name("/a_b")
    assert "/" not in topic_file_name("/camera/front")


def test_ranged_object_counts_every_byte_it_fetches_and_never_does_a_full_get():
    fake = FakeS3()
    fake.objects["k"] = bytes(range(256)) * 1024  # 256 KiB
    st = Store(fake, "b")
    r = st.ranged("k", readahead=4096)
    r.seek(-10, 2)
    assert r.read(10) == fake.objects["k"][-10:]
    assert r.bytes_fetched == 10 and r.requests == 1  # read-ahead stops at the end of the object
    r.seek(1000)
    r.read(8)
    assert r.bytes_fetched == 10 + 4096 and r.requests == 2
    r.seek(100_000)
    assert r.read(50_000) == fake.objects["k"][100_000:150_000]
    assert r.read(0) == b""
    assert fake.full_gets == []
    assert r.bytes_fetched == 10 + 4096 + 50_000
    assert isinstance(r, RangedObject) and r.size == 262144


def test_ranged_object_serves_repeated_small_reads_from_its_buffer():
    fake = FakeS3()
    fake.objects["k"] = b"x" * 100_000
    r = Store(fake, "b").ranged("k", readahead=8192)
    for i in range(10):
        r.seek(i * 100)
        r.read(50)
    assert r.requests == 1


def test_storage_errors_do_not_echo_credentials():
    class Denied(FakeS3):
        def head_object(self, Bucket, Key):
            from tests.conftest import _client_error
            raise _client_error("AccessDenied", 403, "HeadObject")

    with pytest.raises(StorageError) as err:
        Store(Denied(), "secret-bucket-name").size_of("secret/key")
    assert "AccessDenied" in str(err.value)
    assert "secret-bucket-name" not in str(err.value) and "secret/key" not in str(err.value)


def test_access_denied_names_the_refused_prefix_and_the_setup_guide():
    class Denied(FakeS3):
        def head_object(self, Bucket, Key):
            from tests.conftest import _client_error
            raise _client_error("AccessDenied", 403, "HeadObject")

    with pytest.raises(StorageError) as err:
        Store(Denied(), "secret-bucket-name", "team/robots/").size_of("team/robots/logs/a/b/recording.mcap")
    text = str(err.value)
    assert "AccessDenied" in text and "'team/robots/'" in text
    assert "docs/setup-b2.md#if-it-does-not-work" in text
    assert "secret-bucket-name" not in text and "recording.mcap" not in text


def test_bodiless_403_on_head_is_reported_as_access_denied():
    # Real B2 answers a HEAD outside the key's prefix with 403 and no body; botocore's code is "403".
    class Denied(FakeS3):
        def head_object(self, Bucket, Key):
            from tests.conftest import _client_error
            raise _client_error("403", 403, "HeadObject")

    with pytest.raises(StorageError) as err:
        Store(Denied(), "secret-bucket-name", "team/robots/").size_of("team/robots/logs/a/b/recording.mcap")
    text = str(err.value)
    assert "AccessDenied" in text and "'team/robots/'" in text
    assert "docs/setup-b2.md#if-it-does-not-work" in text
    assert "secret-bucket-name" not in text


def test_access_denied_on_cleanup_names_the_prefix_of_the_refused_key():
    class Denied(FakeS3):
        def list_object_versions(self, Bucket, Prefix):
            from tests.conftest import _client_error
            raise _client_error("AccessDenied", 403, "ListObjectVersions")

    st = Store(Denied(), "b", "other/")
    st.written = {"kept/run-1/logs/robot-a/s1/recording.mcap"}
    with pytest.raises(StorageError) as err:
        st.delete_written()
    assert "'kept/run-1/'" in str(err.value) and "setup-b2.md#if-it-does-not-work" in str(err.value)


def test_key_prefix_is_everything_before_logs():
    assert key_prefix("p/q/logs/robot-a/s1/recording.mcap") == "p/q/"
    assert key_prefix("mylogs/logs/index/r/s.parquet") == "mylogs/"
    assert key_prefix("logs/robot-a/s1/recording.mcap") == ""
