"""Configuration from the environment or a gitignored .env, and the single S3 client factory."""

import os
import re
from pathlib import Path

import boto3
from botocore.config import Config

from . import USER_AGENT_EXTRA
from .errors import ConfigError

REQUIRED = ("B2_APPLICATION_KEY_ID", "B2_APPLICATION_KEY", "B2_BUCKET_NAME", "B2_REGION")
_REGION = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


def load_env_file(path: str = ".env") -> None:
    """Load KEY=VALUE lines into os.environ without overriding values already set."""
    p = Path(path)
    if not p.is_file():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def settings() -> dict:
    """Return the B2 settings, naming (never printing values of) anything missing or invalid."""
    load_env_file()
    missing = [k for k in REQUIRED if not os.environ.get(k)]
    if missing:
        raise ConfigError(
            "missing B2 settings: " + ", ".join(missing) + ". Export them, or put them in a .env file in "
            "the current folder (see .env.example)."
        )
    values = {k: os.environ[k] for k in REQUIRED}
    if not _REGION.match(values["B2_REGION"]):
        raise ConfigError("B2_REGION must be your bucket's region name (lowercase letters, digits, hyphens)")
    return values


def make_client(values: dict):
    """The only place an S3 client is built; it always sets the sample's user agent."""
    region = values["B2_REGION"]
    return boto3.client(
        "s3",
        endpoint_url=f"https://s3.{region}.backblazeb2.com",
        region_name=region,
        aws_access_key_id=values["B2_APPLICATION_KEY_ID"],
        aws_secret_access_key=values["B2_APPLICATION_KEY"],
        config=Config(
            user_agent_extra=USER_AGENT_EXTRA,
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            signature_version="s3v4",
            retries={"max_attempts": 5, "mode": "standard"},
            connect_timeout=15,
            read_timeout=60,
        ),
    )
