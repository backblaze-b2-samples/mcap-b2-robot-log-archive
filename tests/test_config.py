import re
from pathlib import Path

import pytest

from mcap_b2_archive import USER_AGENT_EXTRA, cli, config
from mcap_b2_archive.errors import ConfigError

REGION = "-".join(["xx", "test", "001"])  # any region-shaped name
VALUES = {
    "B2_APPLICATION_KEY_ID": "test-key-id", "B2_APPLICATION_KEY": "test-secret-value",
    "B2_BUCKET_NAME": "test-bucket", "B2_REGION": REGION,
}


def test_client_sets_user_agent_checksums_and_region_endpoint():
    client = config.make_client(VALUES)
    cfg = client.meta.config
    assert cfg.user_agent_extra == USER_AGENT_EXTRA == "b2ai-mcap-robot-log-archive"
    assert cfg.request_checksum_calculation == "when_required"
    assert cfg.response_checksum_validation == "when_required"
    assert client.meta.endpoint_url == f"https://s3.{REGION}.backblazeb2.com"


def test_only_config_builds_storage_clients():
    """No module may create its own boto3 client or session: that would skip the user agent."""
    pattern = re.compile(r"boto3\.(client|resource|Session|session)|botocore\.session")
    offenders = [
        p.name for p in Path(config.__file__).parent.glob("*.py")
        if p.name != "config.py" and pattern.search(p.read_text())
    ]
    assert offenders == []


def test_missing_settings_are_named_but_no_value_is_printed(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for name in config.REQUIRED:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("B2_BUCKET_NAME", "only-this-one-is-set")
    with pytest.raises(ConfigError) as err:
        config.settings()
    text = str(err.value)
    assert "B2_APPLICATION_KEY_ID" in text and "B2_REGION" in text
    assert "only-this-one-is-set" not in text


def test_invalid_region_is_refused(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for k, v in VALUES.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("B2_REGION", "evil.example.com/x")
    with pytest.raises(ConfigError):
        config.settings()


def test_cli_missing_config_exit_code_and_message(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    for name in config.REQUIRED:
        monkeypatch.delenv(name, raising=False)
    code = cli.main(["query", "--topic", "/imu", "--start", "0", "--end", "1"])
    err = capsys.readouterr().err
    assert code == 2 and "missing B2 settings" in err and "Traceback" not in err


def test_parse_time_accepts_epoch_and_iso_and_rejects_junk():
    assert cli.parse_time("1767225600") == 1_767_225_600 * 10**9
    assert cli.parse_time("2026-01-01T00:00:30Z") == (1_767_225_600 + 30) * 10**9
    with pytest.raises(ConfigError):
        cli.parse_time("tomorrow-ish")


def test_prefix_defaults_to_the_sample_name_and_the_flag_overrides_it(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for k, v in VALUES.items():
        monkeypatch.setenv(k, v)
    parser = cli.build_parser()
    assert cli.build_store(parser.parse_args(["query", "--topic", "/imu", "--start", "0", "--end", "1"])).prefix \
        == "mcap-b2-robot-log-archive/"
    args = parser.parse_args(["--prefix", "mine/run-1/", "query", "--topic", "/imu", "--start", "0", "--end", "1"])
    assert cli.build_store(args).prefix == "mine/run-1/"


def test_demo_uses_the_given_prefix_else_a_fresh_one():
    assert cli.demo_prefix("mine/demo/") == "mine/demo/"
    fresh = cli.demo_prefix(None)
    assert re.fullmatch(r"mcap-b2-robot-log-archive/demo-\d{8}T\d{6}Z-[0-9a-f]{4}/", fresh)


def test_demo_refuses_a_prefix_that_already_holds_an_archive():
    from mcap_b2_archive.store import Store
    from tests.conftest import FakeS3

    s3 = FakeS3()
    st = Store(s3, "b", "mine/")
    cli.ensure_no_archive(st)
    s3.objects["mine/logs/robot-a/s1/recording.mcap"] = b"x"
    with pytest.raises(ConfigError):
        cli.ensure_no_archive(st)


def test_settings_are_read_from_a_dotenv_in_the_current_folder(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for name in config.REQUIRED:
        monkeypatch.setenv(name, "")  # so the values the .env loads are removed after the test
        monkeypatch.delenv(name)
    (tmp_path / ".env").write_text("".join(f"{k}={v}\n" for k, v in VALUES.items()))
    assert config.settings()["B2_REGION"] == REGION
