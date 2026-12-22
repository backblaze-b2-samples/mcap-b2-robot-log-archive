# Commands

## Install

The README installs `b2-mcap-archive` globally. Other ways:

- Try it without installing: `uvx --from git+https://github.com/backblaze-b2-samples/mcap-b2-robot-log-archive b2-mcap-archive -h`.
- From a clone, `make install` installs the same command from your checkout; `uv run b2-mcap-archive`
  runs it without installing.
- From a clone without uv, `make setup` creates `.venv` with the hash-pinned dependencies, and
  `.venv/bin/python -m mcap_b2_archive` runs the same commands.

The command reads `B2_APPLICATION_KEY_ID`, `B2_APPLICATION_KEY`, `B2_BUCKET_NAME` and `B2_REGION`
from the environment, and fills any that are unset from a `.env` in the current folder. The
environment wins over `.env`. `B2_PUBLIC_URL_BASE` is not used.

## Reference

| Command | What it does |
|---|---|
| `b2-mcap-archive generate` | Writes synthetic multi-topic recordings to a local folder (no B2). |
| `b2-mcap-archive archive` | Uploads one recording (multipart above one part) and writes its Parquet index file. |
| `b2-mcap-archive archive-dir` | Archives every `<robot>/<session>/recording.mcap` under a folder. |
| `b2-mcap-archive query` | Lists the sessions that hold a topic in a time window, from the index alone. |
| `b2-mcap-archive extract` | Reads one topic over a time window with ranged GETs and prints a transfer report. |
| `b2-mcap-archive rechunk` | Writes one topic alone, in narrow chunks, beside the recording, for cheaper reads. |
| `b2-mcap-archive share` | Writes a presigned link to a recording into a private file. |
| `b2-mcap-archive cleanup` | Deletes every version of exactly the keys a manifest lists. |
| `b2-mcap-archive demo` | Runs the whole workflow on generated recordings, checks each result, and cleans up. |

`b2-mcap-archive <command> -h` lists a command's options.

## Options

`--prefix PREFIX` goes **before** the command name and puts every key under that prefix. It
defaults to `mcap-b2-robot-log-archive/`, a stable prefix so an archive grows across runs; give
every command that reads or writes the same data the same value. `demo` instead uses a fresh
`mcap-b2-robot-log-archive/demo-<UTC time>-<hex>/` prefix per run unless `--prefix` is given.
`--version` prints the version and the user agent.

`*` marks a required option; defaults are in brackets.

| Command | Options |
|---|---|
| `generate` | `--out DIR`\*, `--robots N` [2], `--sessions N` [2], `--duration SECONDS` per recording [30; about 1.1 MiB per second], `--seed N` [1] |
| `archive` | `FILE`\*, `--robot NAME`\*, `--session NAME`\*, `--part-size BYTES` [8 MiB; at least 5 MiB, the B2 minimum], `--workers N` [4; parts sent at the same time, 1 to 16], `--verify`, `--manifest FILE` |
| `archive-dir` | `DIR`\* holding `<robot>/<session>/recording.mcap`, `--part-size BYTES`, `--workers N`, `--verify`, `--manifest FILE` |
| `query` | `--topic`\*, `--start`\*, `--end`\* |
| `extract` | `--robot`\*, `--session`\*, `--topic`\*, `--start`\*, `--end`\*, `--out FILE` (save the messages as an MCAP), `--no-topic-file` (ignore a re-chunked topic file and read the recording) |
| `rechunk` | `--robot`\*, `--session`\*, `--topic`\*, `--part-size BYTES`, `--manifest FILE` |
| `share` | `--robot`\*, `--session`\*, `--out FILE`\*, `--expires SECONDS` [3600; at most 604800] |
| `cleanup` | `--manifest FILE`\* |
| `demo` | `--duration SECONDS` for the largest recording [40; about 1.1 MiB per second], `--keep` (leave the objects in B2; needs `--manifest`), `--manifest FILE` |

What the options mean:

- `--robot` and `--session` name the recording's place in the archive,
  `logs/<robot>/<session>/`: letters, digits, `.`, `_` and `-`, up to 64 characters, starting
  with a letter or digit; a name containing `..` is refused. The robot name `index` is reserved.
- `--start` and `--end` take epoch seconds or ISO-8601 such as `2026-04-12T09:30:00Z`. A time
  without a zone is read as UTC, and printed times are UTC.
- `--verify` downloads the uploaded object again and compares its SHA-256 with the local file,
  which doubles the transfer.
- `--manifest FILE` adds every key the command wrote to `FILE` (it merges with an existing
  manifest), so `cleanup --manifest FILE` can delete exactly those objects later. It is written
  also when the command fails or is interrupted, listing the objects it finished.
- `--part-size BYTES`: a recording at or below it goes up as one request and is read into
  memory whole, so keep it to tens of MiB; above it, the upload is multipart.
- `--workers N` holds about N parts in memory. More workers help only while your uplink has
  room; [benchmarks.md](benchmarks.md) has measured examples.

## Behavior to know

- `archive` replaces a session that already exists (recording and index). Two `archive` runs on
  the same session at the same time are not coordinated: the last to finish wins. Both
  usually report success, and `--verify` does not detect it; a run whose upload is replaced
  before its own checks fails with a size or SHA-256 mismatch.
- `rechunk` reads almost the whole recording once, so on a large file it takes about as long as
  a download. It does one topic per run and cannot resume; if it is interrupted, run it again.
- `share` creates `--out` with mode 0600 only if it did not exist; an existing file keeps its
  permissions and is overwritten, and a symbolic link is followed, so the file it points to is
  overwritten. Give it a new path in a private folder.
- Objects that `archive`, `archive-dir` or `rechunk` write without `--manifest` stay in B2
  until you delete them yourself, in the web console or with the `b2` CLI. `demo` deletes its
  own objects unless you pass `--keep`.
- `cleanup` deletes the exact keys a manifest lists, every version of each, under any prefix:
  `--prefix` does not limit it, so check a manifest before you run it. It then deletes the
  manifest, so a second run on the same file ends with `manifest not found`.
- `demo` generates about 90 MiB with the defaults (`--duration 10` is much smaller), archives it
  with `--verify`, queries, extracts, re-chunks, checks a presigned link, then deletes what it
  wrote. It refuses a prefix that already holds an archive, because its cleanup removes every
  version of the keys it writes. `make demo PREFIX="$B2_SAMPLE_ROOT"` runs it from a clone.

## Tests

From a clone, `make setup` creates `.venv`. The offline tests need no B2 credentials:

```bash
make test-offline
```

`make test` also runs the tests against real B2. They write under `MCAP_ARCHIVE_TEST_PREFIX` and
delete exactly the objects they wrote. With the key from [setup-b2.md](setup-b2.md), which only
works under `$B2_SAMPLE_ROOT`, you must set it as below: without it the tests use a prefix
outside the key's and fail with `AccessDenied` or `B2 closed the connection`. A key for the whole
bucket needs no setting.

```bash
MCAP_ARCHIVE_TEST_PREFIX="${B2_SAMPLE_ROOT}tests/" make test
```

## Reading the output

- **Progress lines** go to stderr, at most one a second, so a long step does not look hung:
  `[upload robot-a/session-01]  42.5%  4.8/11.2 MiB  parts 1/2 done`. The label names the step
  (`generate`, `upload`, `verify`, `rechunk`). A recording at or below `--part-size` goes up as
  one request and shows `single put`. With many workers the parts finish at about the same time,
  so the byte percentage is what shows progress.
- **Transfer report** (`extract`): `source` is `recording` or `topic-file`; `object size` is the
  object the bytes came from; `bytes fetched` is what crossed the network, read-ahead included,
  with its share of the object; `ranged GETs` is the number of requests; `chunks needed` is how
  many chunks overlap the window; `messages read` is what was returned for the topic.
- **Exit codes:** `0` success; `2` configuration or invalid input; `3` recording, session or
  topic not found; `4` B2 refused the request or could not be reached; `5` the recording is
  corrupt or failed an integrity check; `130` stopped with Ctrl+C; `1` an unexpected error (such
  as a manifest that is not valid JSON). Error messages never contain credentials, bucket names
  or presigned links; access, key and bucket errors from B2 end with a link to the setup guide's
  troubleshooting table.
