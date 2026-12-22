# How it works

```mermaid
flowchart LR
  L["Local MCAP"] -->|"archive: multipart, up to --workers parts at once"| R[("B2: recording.mcap")]
  L -->|"archive"| I[("B2: Parquet index")]
  Q["query"] -->|"reads only"| I
  E["extract"] -->|"chunk index, then ranged GETs"| R
  E -.->|"uses it when it exists"| T[("B2: topic file")]
  R -->|"read once"| C["rechunk"]
  C -->|"writes one topic alone"| T
```

## Keys in B2

Every key starts with the `--prefix` value (default `mcap-b2-robot-log-archive/`):

| Object | Key |
|---|---|
| Recording | `<prefix>logs/<robot>/<session>/recording.mcap` |
| Index (topics, counts, time ranges) | `<prefix>logs/index/<robot>/<session>.parquet` |
| Re-chunked topic (16 KiB chunks) | `<prefix>logs/<robot>/<session>/topics/<topic>-<hash>.mcap` |

## The workflow

1. `archive` hashes the file, then uploads it with `create_multipart_upload`, `upload_part` and
   `complete_multipart_upload` (a single `put_object` for a file up to one part). It checks the
   size with `head_object` and the stored SHA-256, and `--verify` downloads the object and
   compares its SHA-256 with the local file.
2. It then reads the object back through `RangedObject` (`mcap_b2_archive/store.py`), a seekable
   file whose every read is a `get_object` request with a `Range` header, and hands it to the
   `mcap` seeking reader. The reader loads only the footer, the summary and the chunk index, and
   the sample writes one Parquet file per session: topic, schema, message count, time range,
   chunk count, size.
3. `query` lists and reads those small Parquet files and filters them, so it never opens a
   recording.
4. `extract` resolves which chunks hold the topic inside the window from the chunk index and
   fetches those chunks with ranged GETs. Writers interleave topics inside chunks, so a window
   costs every chunk it touches, whichever topic you want. The transfer report counts the bytes
   that really crossed the network, read-ahead included.
5. `rechunk` reads a topic once and writes it alone in 16 KiB chunks to `topics/`; from then on
   `extract` uses that file. The topic file records the SHA-256 of the recording it was cut
   from, so after a session is archived again, reads fall back to the new recording until you
   `rechunk` again. The full recording always stays in B2.
6. `share` creates a presigned `get_object` link with `generate_presigned_url`.

**Multipart upload.** The file is read in the main thread and up to `--workers` parts are in
flight at once, so memory use is about `workers` times the part size. When a part fails, the
pending ones are cancelled, the running ones finish, and the upload is aborted so nothing
partial is left. Ctrl+C does the same. If B2 cannot be reached to cancel it, a warning says the
upload is still open, and the next upload of the same key cancels it.

**One S3 client.** The only client is built in `config.make_client`, with the user agent
`b2ai-mcap-robot-log-archive`, `when_required` checksums and the endpoint derived from
`B2_REGION`. `tests/test_config.py` fails if any other module builds one.

## When something goes wrong

Setup and permission errors are in [setup-b2.md](setup-b2.md#if-it-does-not-work). Others:

| Symptom | What to do |
|---|---|
| An upload is cut (network down, Ctrl+C, computer asleep): exit code 4 or 130 | No partial upload is left; run the command again. Objects it finished stay, and `--manifest` lists them. |
| A ranged read stalls or fails | It is tried up to 4 times with a growing wait, then gives up with exit code 4. Uploads and the `--verify` download have no retry of their own: run the command again. |
| `archive` says the uploaded object's size or SHA-256 differs | Something else archived the same session at the same moment. Archive it again from one place. |
| `query` finds a session but `extract` returns 0 messages | Index time ranges are at chunk granularity, so the topic may have no message inside the exact window. |
| `the recording has no summary or chunk index, so topics cannot be read selectively` (exit code 5) | The file was written without a summary or chunk index; re-index it first, for example with `mcap recover`. |
| `cannot read the MCAP summary (the file is truncated or corrupt)` (exit code 5) | The file was cut off (a recording that did not finish) or is damaged; recover it, for example with `mcap recover`, or archive a complete copy. |
| The upload is very slow | Check for a VPN, and try more `--workers` (up to 16); see [benchmarks.md](benchmarks.md). |

## Security

- Credentials, bucket names, account and bucket ids, tokens and signed URLs never reach output,
  logs or commits. `.env` and `.local/` are gitignored.
- A presigned link is a bearer credential: `share` writes it to a 0600 file and never prints
  it. Delete the file when you are done.
- The sample writes and deletes only what a command or a manifest names.
- Chunk CRCs are validated on every read, and `RECORD_SIZE_LIMIT` caps the size of a record
  (`recording.open_reader`). Robot and session names are checked (`store.check_name`) so they
  cannot escape the key layout.
- `make setup` installs dependencies pinned with hashes from `requirements.txt` and
  `requirements-dev.txt`. `uv tool install` and `uv run` pin the four direct dependencies
  (`pyproject.toml`) to the same versions, without hashes, and resolve the others to their
  latest compatible versions.
