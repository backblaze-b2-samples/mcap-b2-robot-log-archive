# Read one topic from an MCAP robot log in S3-compatible object storage, without downloading it

A Python CLI that archives multi-sensor robot recordings in MCAP format on Backblaze B2, indexes their
topics in Parquet, finds the sessions that contain a topic in a time window, and reads just that topic
back with ranged GET requests, so a one-second look at a lidar or IMU stream does not mean downloading a
multi-gigabyte log. It stores its data in [Backblaze B2 Cloud Storage](https://www.backblaze.com/sign-up/ai-cloud-storage?utm_source=github&utm_medium=referral&utm_campaign=ai_artifacts&utm_content=b2ai-mcap-robot-log-archive) through boto3 and the S3-compatible API.

## Prerequisites

- [ ] Python 3.10 to 3.13 (`make setup PYTHON=python3.13` if `python3` is older or newer), `make` and `git`
- [ ] A Backblaze B2 bucket
- [ ] An application key for it with the capabilities `listFiles`, `readFiles`, `writeFiles` and `deleteFiles`
  (a key limited to that one bucket is enough). Listing is how `query` finds sessions, writing includes
  cancelling unfinished uploads, and deleting is how `cleanup` and the demo remove what they wrote.
- [ ] Disk space for the recordings you generate or download

The sample never changes bucket settings, lifecycle rules, CORS or keys.

## Quickstart

```bash
git clone https://github.com/backblaze-b2-samples/mcap-b2-robot-log-archive.git
cd mcap-b2-robot-log-archive
make setup
cp .env.example .env    # then fill in your B2 values (see Configuration)
make test
make demo
```

| Step | Expected output |
|---|---|
| `make setup` | the pinned dependencies install into `.venv` |
| `make test` | offline tests pass; with `.env` filled in, tests against your bucket run too |
| `make demo` | `== 1.` to `== 6.` steps, then `cleanup: removed N object version(s) this demo wrote` and `demo OK` |

The examples below write `python -m mcap_b2_archive ...`. Activate the virtual environment first
(`source .venv/bin/activate`), or write `.venv/bin/python` instead of `python`.

`make test` writes only under its own test prefix and removes exactly what it wrote. The tests against B2 upload two synthetic recordings (about 22 MiB and 3 s), so on a slow uplink they
take minutes. `make demo` generates synthetic camera, lidar, IMU and CAN recordings (about 1.1 MiB per
second; about 90 MiB with the defaults), uploads them, queries the index, reads one topic over a one-second
window, re-chunks a hot topic and reads it again, then deletes what it wrote. Upload time depends on your
uplink: `python -m mcap_b2_archive demo --duration 10` is a much smaller run. A sample log of the demo, with
timings, is in [docs/benchmarks.md](docs/benchmarks.md).

## Walkthrough with synthetic recordings

The whole workflow on small recordings, about 67 MiB uploaded. Everything lands under the prefix `try-it/`,
and the cleanup removes it. Use the same `--root` on every command that reads or writes the same data.

```bash
# 1. two robots x three sessions of 10 s each (about 11 MiB per recording), written to a local folder
python -m mcap_b2_archive generate --out /tmp/mcap-fleet --robots 2 --sessions 3 --duration 10

# 2. archive every <robot>/<session>/recording.mcap in the folder, verify each upload, record the keys
python -m mcap_b2_archive --root try-it archive-dir /tmp/mcap-fleet --verify --manifest try-it.json

# 3. which sessions have /imu in the whole range? (epoch seconds work too) Reads only the Parquet index
python -m mcap_b2_archive --root try-it query --topic /imu --start 0 --end 4102444800

# 4. read one second of /imu from one session with ranged GETs and save it
python -m mcap_b2_archive --root try-it extract --robot robot-a --session session-01 --topic /imu \
    --start 2026-01-01T00:00:02Z --end 2026-01-01T00:00:03Z --out imu.mcap

# 5. write /imu alone, then repeat step 4: the report says `topic-file` and fetches far fewer bytes
python -m mcap_b2_archive --root try-it rechunk --robot robot-a --session session-01 --topic /imu --manifest try-it.json
python -m mcap_b2_archive --root try-it extract --robot robot-a --session session-01 --topic /imu \
    --start 2026-01-01T00:00:02Z --end 2026-01-01T00:00:03Z

# 6. a presigned link to the recording, written to link.txt (valid for 10 minutes)
python -m mcap_b2_archive --root try-it share --robot robot-a --session session-01 --out link.txt --expires 600

# 7. remove everything the walkthrough wrote, then the local files
python -m mcap_b2_archive cleanup --manifest try-it.json
rm -rf /tmp/mcap-fleet imu.mcap link.txt
```

| Step | Expected output |
|---|---|
| 2 | one line per session: `archived robot-a/session-01: ... read-back verified` |
| 3 | a table with the 6 sessions, each with its `/imu` message count and time range |
| 4 | a transfer report: `source recording`, with a small share of the object in `bytes fetched` |
| 5 | `re-chunked /imu: ...`, then a report with `source topic-file` and fewer bytes fetched |
| 6 | nothing printed: the link is in `link.txt` |
| 7 | `removed N object version(s) listed in the manifest` |

## Use it on your own recordings

Every command takes `--root` before the command name to put a prefix in front of `logs/` (empty by
default, so recordings land in `logs/<robot>/<session>/`). Add `--manifest FILE` to `archive`,
`archive-dir`, `rechunk` or `demo` to record every key written, so `cleanup --manifest FILE` can remove
exactly those objects later.

```bash
# archive one finished recording (multipart upload above 8 MiB) and index it
python -m mcap_b2_archive archive drive-0412.mcap --robot truck-07 --session 2026-04-12-run3 --verify

# which sessions have /lidar/top between these two times? (reads only the Parquet index)
python -m mcap_b2_archive query --topic /lidar/top --start 2026-04-12T09:30:00Z --end 2026-04-12T09:30:05Z

# read that topic over the window with ranged GETs; --out saves the messages as a small MCAP
python -m mcap_b2_archive extract --robot truck-07 --session 2026-04-12-run3 \
    --topic /lidar/top --start 2026-04-12T09:30:00Z --end 2026-04-12T09:30:05Z --out lidar-window.mcap

# a topic you read often: write it alone in narrow chunks; later extracts use it automatically
python -m mcap_b2_archive rechunk --robot truck-07 --session 2026-04-12-run3 --topic /lidar/top

# a presigned link for a viewer that accepts URLs (written to a private file, never printed)
python -m mcap_b2_archive share --robot truck-07 --session 2026-04-12-run3 --out link.txt --expires 3600
```

Things to know about these commands:

- `archive` replaces a session that already exists (recording and index). Two `archive` runs on the same
  session at the same time are not coordinated: the last one to finish wins, and without `--verify` both
  report success.
- `rechunk` reads almost the whole recording once, so on a large file it takes about as long as a download.
  It does one topic per run and cannot resume; if it is interrupted, run it again.
- `share` writes the link to `--out` and never prints it. The file is created with mode 0600 only if it did
  not exist; an existing file keeps its permissions, and a symbolic link is followed and the file it
  points to is overwritten. Give it a new path in a private folder.
- `query` and `extract` take `--start` and `--end` as epoch seconds or ISO-8601; times without a zone
  are read as UTC, and the index times it prints are UTC.

Recordings must carry a summary and chunk index (the default for the `mcap` writers); an unindexed file
is refused with a hint to run `mcap recover` first.

### With a real recording

To try a recording the sample did not generate, use one bimanual xArm6 session from the Labelbox
[robotics-datasets](https://huggingface.co/datasets/Labelbox/robotics-datasets) collection (CC BY 4.0, which
allows commercial use with credit): `data/bimanual/xarm6/place_clothing_into_basket/recording_0021.mcap`,
922.87 MiB, 17.1 s, 501 chunks, 23,968 messages on 20 topics (four camera streams, arm and end-effector
proprioception at about 250 Hz, leader-arm commands, inverse-kinematics solutions and transforms).

> Data: Labelbox Robotics. *LBX Robotics Datasets — Bimanual xArm Manipulation.* Hugging Face, 2026.
> https://huggingface.co/datasets/Labelbox/robotics-datasets, licensed CC BY 4.0.

The file is 923 MiB, so the upload takes minutes to hours depending on your connection;
[docs/benchmarks.md](docs/benchmarks.md) has the times measured for it.

```bash
curl -L -o recording_0021.mcap \
  https://huggingface.co/datasets/Labelbox/robotics-datasets/resolve/main/data/bimanual/xarm6/place_clothing_into_basket/recording_0021.mcap

python -m mcap_b2_archive --root real-run archive recording_0021.mcap --robot xarm6 --session place-clothing-0021 --manifest real.json
python -m mcap_b2_archive --root real-run query --topic /left-arm-proprio --start 5 --end 6
python -m mcap_b2_archive --root real-run extract --robot xarm6 --session place-clothing-0021 \
    --topic /left-arm-proprio --start 5 --end 6 --out before.mcap
python -m mcap_b2_archive --root real-run rechunk --robot xarm6 --session place-clothing-0021 \
    --topic /left-arm-proprio --manifest real.json
python -m mcap_b2_archive --root real-run extract --robot xarm6 --session place-clothing-0021 \
    --topic /left-arm-proprio --start 5 --end 6 --out after.mcap
python -m mcap_b2_archive cleanup --manifest real.json
```

This recording uses relative timestamps that start at 0 (1970 in ISO-8601), so the window is given in epoch
seconds, `--start 5 --end 6`. Both reads from the recording fetch the same bytes because every chunk mixes all
the topics: the arm signals are a few KiB, but each chunk also carries the camera frames. The read from the
topic file after `rechunk` fetches far less.

## Architecture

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

Keys in B2, after the optional `--root` prefix:

| Object | Key |
|---|---|
| Recording | `logs/<robot>/<session>/recording.mcap` |
| Index (topics, counts, time ranges) | `logs/index/<robot>/<session>.parquet` |
| Re-chunked topic (16 KiB chunks) | `logs/<robot>/<session>/topics/<topic>-<hash>.mcap` |

1. `archive` hashes the file, then uploads it to `logs/<robot>/<session>/recording.mcap` with
   `create_multipart_upload`, `upload_part` and `complete_multipart_upload` (a single `put_object` for
   files up to one part). It checks the size with `head_object` and the stored SHA-256, and `--verify`
   downloads the object and compares its SHA-256 to the local file.
2. It then reads the object back through `RangedObject`, a seekable file whose every read is a
   `get_object` request with a `Range` header, and hands it to the `mcap` seeking reader. The reader loads
   only the footer, the summary and the chunk index, and the sample writes one Parquet file per session to
   `logs/index/<robot>/<session>.parquet`: topic, schema, message count, time range, chunk count, size.
3. `query` lists and reads those small Parquet files and filters them, so it never opens a recording.
4. `extract` resolves which chunks hold the topic inside the window from the chunk index and fetches those
   chunks with ranged GETs. The writer interleaves topics inside chunks, so a window costs every chunk it
   touches, whichever topic you want. The transfer report counts the bytes that really crossed the
   network, read-ahead included.
5. `rechunk` reads a topic once, writes it alone in 16 KiB chunks to
   `logs/<robot>/<session>/topics/`, and from then on `extract` uses that file when it exists. The full
   recording stays in B2.
6. `share` creates a presigned `get_object` link with `generate_presigned_url`.

**Multipart upload.** The file is read in the main thread and up to `--workers` parts are in flight at once, so
memory use is about `workers` times the part size. Parts are sorted by number before the upload is completed.
When a part fails, the pending ones are cancelled, the running ones finish, and the upload is aborted so nothing
partial is left. Ctrl+C does the same.

**One S3 client.** The only client is built in `mcap_b2_archive/config.py`, with the user agent
`b2ai-mcap-robot-log-archive`. The endpoint is derived from `B2_REGION`.

### When to use it

- You keep whole recordings (for audit, replay or later labelling) and mostly want a few topics over a
  few seconds, such as a lidar sweep before an incident or a CAN trace around a fault.
- Recordings are MCAP files with a summary and chunk index, written with several topics interleaved.
- You want to find the right session first, across many robots, without opening each recording.

### When not to use it

- You read most of every recording: download it whole, or use a bulk transfer tool.
- Your recordings are not MCAP, or are unindexed ROS 2 `.db3` bags; convert them first.
- You need low-latency reads: each ranged GET is a network round trip, so reading many small chunks is
  slower than one local read.
- You need to update or query message contents: this indexes topics and time ranges, not messages.

## Scope

- Topic time ranges in the index are at chunk granularity, so a query can name a session whose topic has
  no message inside the exact window. `extract` then reports zero messages.
- The sample does not record on a robot, convert ROS 2 bags, draw a visualization, label or train.
  Visualization tools that accept a URL can use the `share` link.
- One `extract` holds its window's messages in memory; keep windows to seconds or a few minutes.
- The synthetic recordings carry opaque camera and lidar bytes, not real images or point clouds.
- Re-archiving a session replaces its recording and index. A topic file cut from the old recording
  stays in B2 but is ignored (it records the SHA-256 of the recording it came from), so reads fall back
  to the new recording until you `rechunk` again.
- Index files are rewritten for a session each time you archive it; there is no catalog service and no
  locking, so archive a given session from one place at a time.
- B2 allows at most 10,000 parts per object. With the default 8 MiB part size the largest recording is
  about 78 GiB, and the sample does not check this; pass a larger `--part-size` for bigger files.
- A multipart upload holds about `--workers` parts in memory; a file at or below the part size goes up as one
  request, read into memory whole. More workers help only while your uplink has room, and a VPN can slow the
  uplink more than anything else; [docs/benchmarks.md](docs/benchmarks.md) has measured examples. A part that
  fails ends the upload; parts are not retried one by one. `--verify` downloads the object again, which doubles
  the transfer.
- Times and fractions printed by the demo describe that run only. Real robots, longer recordings and other
  regions will give different ones.

## Configuration

Fill `.env` with these values (or export them in your shell; the environment wins over `.env`). Names are
exact and have no aliases.

| Variable | What to put |
|---|---|
| `B2_APPLICATION_KEY_ID` | The key id of the application key. |
| `B2_APPLICATION_KEY` | The application key itself. It is shown once, when you create it. |
| `B2_BUCKET_NAME` | The name of your bucket. |
| `B2_REGION` | The region of the bucket. The S3 endpoint is derived from it. |
| `B2_PUBLIC_URL_BASE` | Not used by this sample; leave it commented out. |

Run `python -m mcap_b2_archive <command> --help` for the list of any command. Here is what each option does,
using the `archive` command as an example:

```bash
python -m mcap_b2_archive --root manual-test archive drive-0412.mcap \
    --robot truck-07 --session 2026-04-12-run3 --verify --manifest manifest.json
```

| Part | Meaning |
|---|---|
| `--root manual-test` | A key prefix placed before `logs/`, so the objects land under `manual-test/logs/...`. It goes **before** the command name, and must be the same on every later command for that data. Empty by default. |
| `archive` | The command. |
| `drive-0412.mcap` | The local recording to upload. |
| `--robot`, `--session` | Which robot and session the recording belongs to; together they form its key `logs/<robot>/<session>/`. Letters, digits, `.`, `_` and `-` only, up to 64 characters; the robot name `index` is reserved. |
| `--verify` | After uploading, download the object again and compare its SHA-256 with the local file. It doubles the transfer, so on a very large file it adds a long wait. |
| `--manifest manifest.json` | Write the list of every key this command wrote to a file, so `cleanup --manifest manifest.json` can delete exactly those objects later. |

All options by command (`*` means required):

| Command | Options |
|---|---|
| any | `--root PREFIX` before the command name; `--version` |
| `generate` | `--out DIR`\*, `--robots N` (2), `--sessions N` (2), `--duration SECONDS` per recording (30, about 1.1 MiB per second), `--seed N` (1) |
| `archive` | `FILE`\*, `--robot`\*, `--session`\*, `--part-size BYTES` (8 MiB; at least 5 MiB, the B2 minimum), `--workers N` (4; parts sent at the same time, 1 to 16), `--verify`, `--manifest FILE` |
| `archive-dir` | `DIR`\* holding `<robot>/<session>/recording.mcap`, `--part-size BYTES`, `--workers N`, `--verify`, `--manifest FILE` |
| `query` | `--topic`\*, `--start`\*, `--end`\* (epoch seconds or ISO-8601, such as `2026-04-12T09:30:00Z`) |
| `extract` | `--robot`\*, `--session`\*, `--topic`\*, `--start`\*, `--end`\*, `--out FILE` (save the messages as an MCAP), `--no-topic-file` (ignore a re-chunked topic file and read the full recording) |
| `rechunk` | `--robot`\*, `--session`\*, `--topic`\*, `--part-size BYTES`, `--manifest FILE` |
| `share` | `--robot`\*, `--session`\*, `--out FILE`\* (written with mode 0600), `--expires SECONDS` (3600, at most 604800) |
| `cleanup` | `--manifest FILE`\* |
| `demo` | `--duration SECONDS` for the largest recording (40), `--keep` (leave the objects in B2; needs `--manifest`), `--manifest FILE`, `--nonce ID` (the id in the demo's `create-sample/.../<nonce>/` prefix; a new one each run by default) |

## Reading the output

- **Progress lines** go to stderr, at most one a second, so you can tell a long step from a hung one:
  `[upload robot-a/session-01]  42.5%  4.8/11.2 MiB  parts 1/2 done`. The label names the step (`generate`,
  `upload`, `verify`, `rechunk`); `parts N/M done` counts the finished parts of a multipart upload. A recording
  at or below `--part-size` goes up as one `put_object` and shows `single put`. With many workers the parts
  finish at about the same time, so `parts N/M done` can stay at 0 until near the end; the percentage of
  bytes is what shows the progress.
- **Transfer report** (`extract`): `source` is `recording` or `topic-file`; `object size` is the object the
  bytes came from; `bytes fetched` is what crossed the network, read-ahead included, with its share of the
  object; `ranged GETs` is the number of requests; `chunks needed` is how many chunks overlap the window;
  `messages read` is what was returned for the topic.
- **Exit codes:** `0` success; `2` configuration or invalid input; `3` recording, session or topic not
  found; `4` B2 refused the request or could not be reached; `5` the recording is corrupt or failed an
  integrity check; `130` stopped with Ctrl+C; `1` an unexpected error (a traceback, such as a manifest
  that is not valid JSON). Error messages are short and never contain credentials, bucket names or links.

## Clean up

`make demo` removes everything it wrote (every object version under its own
test prefix) when it finishes, and prints how many. If you
archived recordings of your own, they stay until you delete them from the bucket yourself. To keep a
demo's objects, run `python -m mcap_b2_archive demo --keep --manifest demo.json`, and remove exactly those
objects later with `make cleanup MANIFEST=demo.json`.

`cleanup` works from the manifest alone:

- It deletes the exact keys listed there, every version of each one, under any prefix. `--root` does not
  limit it, so check what a manifest holds before you run it. A prefix such as `logs/robot-a/` is not
  expanded; it matches nothing.
- It prints the number of object versions removed, which can be higher than the number of keys (archiving
  a session twice leaves two versions of the recording and two of the index).
- It deletes the manifest file afterwards, so running it twice on the same file ends with
  `manifest not found`.
- Commands that write add to the manifest you name instead of replacing it, so one manifest can cover a
  whole session of work.

## Troubleshooting

| Symptom | Fix |
|---|---|
| An upload is cut (network down, Ctrl+C, computer asleep): code 4 or 130 | The unfinished multipart upload is cancelled, so no partial object appears. Parts already being sent finish first, then the upload is cancelled. If B2 cannot be reached to cancel it, a warning says the upload is still open; uploading the same recording again cancels it. A manifest is written only when the command succeeds. |
| A ranged read stalls or fails | It is tried up to 4 times with a growing wait, then gives up with code 4. Uploads and the `--verify` download have no retry of their own: run the command again. |
| `B2 refused ... AccessDenied` | The key lacks a capability for this bucket (see Prerequisites). `InvalidAccessKeyId` or `SignatureDoesNotMatch` means the key id or key is wrong. `NoSuchBucket` can also mean the key cannot see the bucket. A key that cannot list still uploads, but without cancelling stale uploads. |
| Cannot reach B2 | Check `B2_REGION` against the bucket's region, and your network. |
| `archive` says the object size differs | The object in B2 is not what you uploaded, which happens when something else archived the same session at the same moment. Archive it again from one place. |
| `query` finds a session but `extract` returns 0 messages | The index is at chunk granularity; see Scope. |
| `unindexed` recording refused | Run `mcap recover` on the file first. |
| The upload is very slow | Check for a VPN, and try `--workers 4` or more (up to 16); see [docs/benchmarks.md](docs/benchmarks.md). |
| `workers must be between 1 and 16` | `--workers` takes a whole number from 1 to 16. |

## Tests

```bash
make test
```

Offline tests always run. When `B2_*` is set (in `.env` or the environment), tests against your bucket run too. They
write and list only under `create-sample/mcap-b2-robot-log-archive/<nonce>/`, with a new nonce per run, and
remove exactly the keys (every version) that run wrote. `tests/test_config.py` fails if any module other than
`config.py` builds an S3 client. Negative tests cover a corrupt chunk (`test_corrupt_chunk_is_detected_by_crc_validation`)
and oversized records (`test_oversized_record_claims_are_refused`).

## Security

- Credentials, bucket names, account and bucket ids, tokens and signed URLs never reach output, logs or
  commits. `.env` and `.local/` are git-ignored.
- A presigned link is a bearer credential: `share` writes it to a 0600 file and never prints it. Delete
  the file when you are done.
- Use a key limited to one bucket. The sample writes and deletes only what a command or a manifest names.
- Chunk CRCs are validated on every read, and `RECORD_SIZE_LIMIT` caps the size of a record
  (`recording.open_reader`).
- Robot and session names are checked (`store.check_name`) so they cannot escape the key layout.
- Dependencies are pinned with hashes in `requirements.txt`; do not install into the global Python.

## Pins

| Component | Pin |
|---|---|
| Python | 3.10 to 3.13 |
| boto3 | `1.44.23` |
| mcap | `1.7.0` |
| pyarrow | `26.0.1` |
| Dependency lock | `requirements.txt` and `requirements-dev.txt`, with hashes |
| User agent | `b2ai-mcap-robot-log-archive` |

## Licenses and disclaimer

| Item | License | In this repo |
|---|---|---|
| Sample code | MIT ([LICENSE](LICENSE)) | yes |
| [mcap](https://github.com/foxglove/mcap) Python library | MIT | installed from PyPI |
| [pyarrow](https://arrow.apache.org/) and [boto3](https://github.com/boto/boto3) | Apache-2.0 | installed from PyPI |
| Demo recordings | generated locally by `mcap_b2_archive/synth.py` | no third-party recording is included |
| Labelbox robotics recording (optional) | CC BY 4.0, attribution to Labelbox Robotics | no, downloaded by you |

This is a Backblaze sample. It is not affiliated with, sponsored by, or endorsed by Labelbox or Foxglove.
