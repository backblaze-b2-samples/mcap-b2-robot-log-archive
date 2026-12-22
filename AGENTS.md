# AGENTS.md

Canonical instructions for AI coding agents and people working on `mcap-b2-robot-log-archive`.
`CLAUDE.md` only points here.

## What this is

A Python CLI, `b2-mcap-archive`, that archives MCAP robot recordings in Backblaze B2 (multipart
upload), indexes their topics in Parquet, finds sessions that hold a topic in a time window,
reads one topic back with ranged GET requests, re-chunks hot topics, shares a presigned link and
cleans up by manifest.

- Entrypoints: the `b2-mcap-archive` console command, or `python -m mcap_b2_archive`, both
  `mcap_b2_archive.cli:main`. Commands: `generate`, `archive`, `archive-dir`, `query`,
  `extract`, `rechunk`, `share`, `cleanup`, `demo`.
- Modules: `store.py` (B2 access, key layout, multipart upload with up to `--workers` parts in
  flight, `RangedObject`), `recording.py` (MCAP summary and windowed reads), `index.py` (Parquet
  index), `ops.py` (the workflow), `synth.py` (synthetic recordings), `config.py` (settings and
  the one S3 client factory).
- Extension points: a new command is a `cmd_*` function plus a subparser in `cli.py`; a new
  index column is a field in `index.SCHEMA` and `recording.topic_stats`; a new synthetic topic
  is a row in `synth.TOPICS`.

## Commands

Python 3.10 to 3.13 (pyarrow publishes wheels for these): `make setup` uses the newest of them on
PATH; `make setup PYTHON=<path to python>` picks another.

| Purpose | Command | Needs B2 credentials |
|---|---|---|
| Setup | `make setup` | No |
| Offline tests | `make test-offline` | No |
| All tests (offline, plus real B2 when `B2_*` is set) | `make test` | Yes |
| Install the command from the clone | `make install` | No |
| Demo against real B2 | `make demo PREFIX="$B2_SAMPLE_ROOT"` | Yes |
| Cleanup | `make cleanup MANIFEST=<file>` (the demo cleans up after itself unless `--keep`) | Yes |

## B2 integration

- boto3 over the S3-compatible API. The only S3 client is built in `config.make_client`, which
  sets the user agent `b2ai-mcap-robot-log-archive` and `request_checksum_calculation` and
  `response_checksum_validation` to `when_required`; the endpoint is derived from `B2_REGION`.
  `tests/test_config.py` fails if any other module builds a client.
- Configuration comes only from the environment or a `.env` in the current folder, under
  `B2_APPLICATION_KEY_ID`, `B2_APPLICATION_KEY`, `B2_BUCKET_NAME`, `B2_REGION` and
  `B2_PUBLIC_URL_BASE` (unused here), with no aliases.
- Every key goes under a prefix given at run time (`--prefix`, before the command name), by
  default `mcap-b2-robot-log-archive/`, kept stable so an archive accumulates: then
  `logs/<robot>/<session>/recording.mcap`, `logs/<robot>/<session>/topics/<topic>-<hash>.mcap`
  and `logs/index/<robot>/<session>.parquet`. The demo uses `--prefix` when given, else a fresh
  `mcap-b2-robot-log-archive/demo-<UTC time>-<hex>/`, and refuses a prefix that holds an
  archive. Tests against real B2 use `MCAP_ARCHIVE_TEST_PREFIX`, else a fresh
  `mcap-b2-robot-log-archive/tests-<UTC time>-<hex>/`. Both clean up only the exact keys (every
  version) that run wrote. No bucket, lifecycle, CORS or key changes.
- Complete recordings stay in B2 and topic extraction uses ranged GET requests (`RangedObject`);
  neither may change.

## Conventions

- Credentials, bucket names, account and bucket ids, tokens and signed URLs never reach output,
  logs or commits. `share` writes a presigned link to a 0600 file and never prints it. `.env`
  and `.local/` stay gitignored.
- Keep the user informed: a command that does work prints at once (`--help`, `--version`,
  usage and validation errors print only their own text); long steps (generate, upload, verify,
  rechunk) print progress to stderr with bytes or n of N.
- Errors are `ArchiveError` subclasses with their own exit codes (2 configuration or input, 3 not
  found, 4 B2 refused or unreachable, 5 corrupt recording) and short secret-safe messages. A B2
  access-denied error names the refused prefix and points to
  `docs/setup-b2.md#if-it-does-not-work` (`store._wrap`). A failed or interrupted multipart
  upload is aborted, so the archive stays usable; if B2 cannot be reached to cancel it, the next
  upload of the same key cancels it (`Store.abort_stale_uploads`).
- Library safety defaults stay on: chunk CRCs are validated on every read and
  `RECORD_SIZE_LIMIT` caps record size (`recording.open_reader`). Negative tests:
  `test_corrupt_chunk_is_detected_by_crc_validation`, `test_oversized_record_claims_are_refused`;
  robot and session names are checked by `store.check_name`.
- Tests that need real B2 carry the `b2` marker; `make test-offline` deselects them.
- Dependencies are pinned with hashes (`requirements.txt`, `requirements-dev.txt`), and
  `pyproject.toml` pins the direct ones to the same versions; never install into the global
  Python.
