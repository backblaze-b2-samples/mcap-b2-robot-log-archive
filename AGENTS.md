# AGENTS.md

Canonical instructions for AI coding agents and people working on `mcap-b2-robot-log-archive`.
`CLAUDE.md` only points here.

## What this is

A Python CLI that archives multi-sensor robot recordings (MCAP) in Backblaze B2, indexes their topics
in Parquet, finds sessions that hold a topic in a time window, and reads one topic back with ranged
GET requests. Hot topics can be re-chunked into narrow per-topic files.

- Entrypoints: `python -m mcap_b2_archive <command>` (`mcap_b2_archive/cli.py`); commands are
  `generate`, `archive`, `archive-dir`, `query`, `extract`, `rechunk`, `share`, `cleanup`, `demo`.
- Modules: `store.py` (B2 access, multipart upload with up to `--workers` parts in flight, `RangedObject`), `recording.py` (MCAP summary and
  windowed reads), `index.py` (Parquet index), `ops.py` (the workflow), `synth.py` (demo recordings),
  `config.py` (settings and the one S3 client factory).
- Extension points: a new command is a `cmd_*` function plus a subparser in `cli.py`; a new index
  column is a field in `index.SCHEMA` and `recording.topic_stats`; a new synthetic topic is a row in
  `synth.TOPICS`.

## Commands

| Purpose | Command | Needs B2 credentials |
|---|---|---|
| Setup | `make setup` (use `make setup PYTHON=python3.13` if `python3` is older than 3.10 or newer than 3.13) | No |
| Tests | `make test` | Optional: offline tests always run, tests against B2 run when `B2_*` is set |
| Demo against real B2 | `make demo` | Yes |
| Cleanup | demo cleans up after itself; for `demo --keep --manifest F` use `make cleanup MANIFEST=F` | Yes |

## B2 integration

- boto3 over the S3-compatible API. The only S3 client is built in `config.make_client`, which sets
  the user agent `b2ai-mcap-robot-log-archive` and `request_checksum_calculation` and
  `response_checksum_validation` to `when_required`. The endpoint is derived from `B2_REGION`.
  `tests/test_config.py` fails if any other module builds a client.
- Configuration comes only from the environment or `.env`, under `B2_APPLICATION_KEY_ID`,
  `B2_APPLICATION_KEY`, `B2_BUCKET_NAME`, `B2_REGION` and `B2_PUBLIC_URL_BASE` (unused here), with no
  aliases.
- Keys: `logs/<robot>/<session>/recording.mcap`, `logs/<robot>/<session>/topics/<topic>-<hash>.mcap`,
  `logs/index/<robot>/<session>.parquet`. `--root` puts a prefix before `logs/` (empty by default).
- The demo and the tests against real B2 write and list only under
  `create-sample/mcap-b2-robot-log-archive/<nonce>/`, with a new nonce per run, and clean up only the
  exact keys (every version) that run wrote. No bucket, lifecycle, CORS or key changes.
- Complete recordings stay in B2 and topic extraction uses ranged GET requests (`RangedObject`);
  neither may change.

## Conventions

- Credentials, bucket names, account and bucket ids, tokens and signed URLs never reach output, logs
  or commits. `share` writes a presigned link to a 0600 file and never prints it. `.env` and `.local/`
  stay gitignored.
- Operations that take noticeable time (generate, upload) print progress to stderr at least every
  couple of seconds.
- Errors are `ArchiveError` subclasses with their own exit codes (2 configuration or input, 3 not
  found, 4 B2 refused or unreachable, 5 corrupt recording) and short secret-safe messages. A failed or
  interrupted multipart upload is aborted, so nothing partial is left and the archive stays usable. If B2 cannot
  be reached to cancel it, a warning says the upload is still open, and the next upload of the same key
  cancels it (`Store.abort_stale_uploads`).
- Library safety defaults stay on: chunk CRCs are validated on every read and `RECORD_SIZE_LIMIT`
  caps record size (`recording.open_reader`). Negative tests: `test_corrupt_chunk_is_detected_by_crc_validation`,
  `test_oversized_record_claims_are_refused`; robot and session names are checked by `store.check_name`.
- Dependencies are pinned with hashes (`requirements.txt`); never install into the global Python.
