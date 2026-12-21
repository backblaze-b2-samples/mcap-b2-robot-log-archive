# Read one topic from an MCAP robot log in S3-compatible object storage, without downloading it

A Python CLI that archives multi-sensor robot recordings in MCAP format on Backblaze B2, indexes their
topics in Parquet, finds the sessions that contain a topic in a time window, and reads just that topic
back with ranged GET requests, so a one-second look at a lidar or IMU stream does not mean downloading a
multi-gigabyte log. It stores its data in [Backblaze B2 Cloud Storage](https://www.backblaze.com/sign-up/ai-cloud-storage?utm_source=github&utm_medium=referral&utm_campaign=ai_artifacts&utm_content=b2ai-mcap-robot-log-archive) through boto3 and the S3-compatible API.

## Quick start

You need Python 3.10 to 3.13, a Backblaze B2 bucket, and an application key for that bucket. The key needs
the capabilities **listFiles, readFiles, writeFiles and deleteFiles** (a key limited to that one bucket is
enough). Listing is how `query` finds sessions, writing includes cancelling unfinished uploads, and
deleting is how `cleanup` and the demo remove what they wrote. The sample never changes bucket settings,
lifecycle rules, CORS or keys.

```bash
git clone https://github.com/backblaze-b2-samples/mcap-b2-robot-log-archive.git
cd mcap-b2-robot-log-archive
make setup            # use `make setup PYTHON=python3.13` if python3 is older than 3.10 or newer than 3.13
cp .env.example .env  # then fill in your B2 values
make test             # offline tests always; tests against your bucket when .env is filled in
make demo
```

Fill `.env` with these values (or export them in your shell; the environment wins over `.env`):

| Variable | What to put |
|---|---|
| `B2_APPLICATION_KEY_ID` | The key id of the application key. |
| `B2_APPLICATION_KEY` | The application key itself. It is shown once, when you create it. |
| `B2_BUCKET_NAME` | The name of your bucket. |
| `B2_REGION` | The region of the bucket. The S3 endpoint is derived from it. |
| `B2_PUBLIC_URL_BASE` | Not used by this sample; leave it commented out. |

The examples below write `python -m mcap_b2_archive ...`. Activate the virtual environment first
(`source .venv/bin/activate`), or write `.venv/bin/python` instead of `python`.

`make test` runs the offline tests and, with `.env` filled in, also tests against your bucket. The B2 tests
upload two synthetic recordings (one of about 22 MiB, one of 3 s), so on a slow uplink they take minutes
(about 5 minutes on a home connection); pytest runs with `-v` so each test name appears as it runs. They write only under
`create-sample/mcap-b2-robot-log-archive/<nonce>/` and remove exactly what they wrote.

`make demo` generates synthetic camera, lidar, IMU and CAN recordings (about 1.1 MiB per second of
recording; about 90 MiB in total with the default settings), uploads them, queries the index, reads one topic
over a one-second window, re-chunks a hot topic and reads it again. Upload time depends on your uplink:
use `python -m mcap_b2_archive demo --duration 10` for a much smaller run.

## Expected output

This is a real run from a laptop on a slow home uplink (about 0.2 MiB/s; host: macOS arm64, Python 3.13, region
`us-east-005`, mcap `1.7.0`, pyarrow `26.0.1`). Your numbers for time will differ; the byte counts for a
given recording size will match.

```text
demo prefix: create-sample/mcap-b2-robot-log-archive/20261214T181733Z-fa32-demo/
== 1. generate recordings (camera, lidar, IMU, CAN)
== 2. archive with multipart upload, verify byte for byte, build the Parquet index
archived robot-a/session-01: 44.66 MiB in 6 part(s), 209.0s, 4 topics indexed, read-back verified
archived robot-a/session-02: 22.33 MiB in 3 part(s), 127.0s, 4 topics indexed, read-back verified
archived robot-b/session-01: 22.33 MiB in 3 part(s), 176.3s, 4 topics indexed, read-back verified
== 3. which sessions have /imu between 2026-01-01T00:00:20.000Z and 2026-01-01T00:00:21.000Z?
robot      session       messages  topic range (chunk granularity)                           size
robot-a    session-01        4000  2026-01-01T00:00:00.000Z .. 2026-01-01T00:00:39.990Z   44.66 MiB
== 4. read /camera/front over that 1 s window from the largest recording (ranged GETs)
  source            recording (robot-a/session-01)
  object size       44.66 MiB
  bytes fetched     1.47 MiB  (3.28% of the object)
  ranged GETs       13
  chunks needed     5
  messages read     10 on /camera/front
  read time         2889 ms
  messages vs local source: identical
== 5. hot topic /imu: read, re-chunk, read again
  source            recording (robot-a/session-01)
  object size       44.66 MiB
  bytes fetched     1.47 MiB  (3.28% of the object)
  ranged GETs       13
  chunks needed     5
  messages read     100 on /imu
  read time         2869 ms
re-chunked /imu: 4000 messages, 0.56 MiB topic file (read 44.62 MiB of the full recording); the full recording stays
  source            topic-file (robot-a/session-01)
  object size       0.56 MiB
  bytes fetched     0.13 MiB  (22.75% of the object)
  ranged GETs       4
  chunks needed     2
  messages read     100 on /imu
  read time         247 ms
  bytes fetched: 1.47 MiB -> 0.13 MiB (11x fewer); same messages: True
== 6. presigned link for a visualization tool
  link works: fetched 8 bytes, MCAP magic present
== cleanup: removed 7 object version(s) this demo wrote
demo OK
```

## Run on a real recording

The synthetic demo is small. This is the same workflow on a real robot recording that the sample did not
generate: one bimanual xArm6 session from the Labelbox
[robotics-datasets](https://huggingface.co/datasets/Labelbox/robotics-datasets) collection (CC BY 4.0, which
allows commercial use with credit). The file is `data/bimanual/xarm6/place_clothing_into_basket/recording_0021.mcap`:
922.87 MiB, 17.1 s, 501 chunks, 23,968 messages on 20 topics (four camera streams, arm and end-effector
proprioception at about 250 Hz, leader-arm commands, inverse-kinematics solutions and transforms).

> Data: Labelbox Robotics. *LBX Robotics Datasets — Bimanual xArm Manipulation.* Hugging Face, 2026.
> https://huggingface.co/datasets/Labelbox/robotics-datasets, licensed CC BY 4.0.

Download it and run the workflow (the file is 923 MiB, and the upload took about 96 minutes on a home
uplink of roughly 0.16 MiB/s; uploads send one part at a time, so a faster connection is what shortens it):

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
seconds, `--start 5 --end 6`. A real run (host and region not recorded; a home connection, mcap `1.7.0`):

| Step | Result |
|---|---|
| `archive` | 922.87 MiB in 116 parts, 5779 s, 20 topics indexed |
| `extract` `/left-arm-proprio`, 1 s, from the recording | 50.93 MiB fetched (5.52 % of the object), 62 ranged GETs, 29 chunks, 250 messages, 37.0 s |
| `extract` `/top-left-camera/image-raw`, 1 s, from the recording | the same 50.93 MiB, 62 GETs and 29 chunks, 30 messages, 33.3 s |
| `rechunk` `/left-arm-proprio` | 4285 messages in a 1.06 MiB topic file; read 930.94 MiB of the recording once |
| `extract` `/left-arm-proprio`, 1 s, from the topic file | 0.19 MiB fetched, 5 ranged GETs, 4 chunks, 250 messages, 0.63 s |
| messages before and after `rechunk` | identical (250 and 250, compared message by message) |
| `share` link | a ranged request for the first 8 bytes returned HTTP 206 and the MCAP magic |

Both reads from the recording fetch the same bytes because every chunk mixes all the topics: the arm signals
are a few KiB, but each chunk also carries the camera frames. Re-chunking the topic turns 50.93 MiB into
0.19 MiB (about 270 times fewer bytes, about 59 times faster) for the same messages. These figures are from
one run of one recording; yours will differ with the recording, the region and the connection.

## Walkthrough with synthetic recordings

This is the whole workflow on small recordings, with about 67 MiB uploaded. Everything lands under the prefix
`try-it/`, and the last command removes it. Use the same `--root` on every command that reads or writes
the same data.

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

## Options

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
| `archive` | `FILE`\*, `--robot`\*, `--session`\*, `--part-size BYTES` (8 MiB; at least 5 MiB, the B2 minimum), `--verify`, `--manifest FILE` |
| `archive-dir` | `DIR`\* holding `<robot>/<session>/recording.mcap`, `--part-size BYTES`, `--verify`, `--manifest FILE` |
| `query` | `--topic`\*, `--start`\*, `--end`\* (epoch seconds or ISO-8601, such as `2026-04-12T09:30:00Z`) |
| `extract` | `--robot`\*, `--session`\*, `--topic`\*, `--start`\*, `--end`\*, `--out FILE` (save the messages as an MCAP), `--no-topic-file` (ignore a re-chunked topic file and read the full recording) |
| `rechunk` | `--robot`\*, `--session`\*, `--topic`\*, `--part-size BYTES`, `--manifest FILE` |
| `share` | `--robot`\*, `--session`\*, `--out FILE`\* (written with mode 0600), `--expires SECONDS` (3600, at most 604800) |
| `cleanup` | `--manifest FILE`\* |
| `demo` | `--duration SECONDS` for the largest recording (40), `--keep` (leave the objects in B2; needs `--manifest`), `--manifest FILE`, `--nonce ID` (the id in the demo's `create-sample/.../<nonce>/` prefix; a new one each run by default) |

## Reading the output

- **Progress lines** go to stderr, at most one a second, so you can tell a long step from a hung one:
  `[upload robot-a/session-01]  42.5%  4.8/11.2 MiB  part 1`. The label names the step (`generate`,
  `upload`, `verify`, `rechunk`); `part N` is the multipart part being sent. A recording at or below
  `--part-size` goes up as one `put_object` and shows `single put`.
- **Transfer report** (`extract`): `source` is `recording` or `topic-file`; `object size` is the object the
  bytes came from; `bytes fetched` is what crossed the network, read-ahead included, with its share of the
  object; `ranged GETs` is the number of requests; `chunks needed` is how many chunks overlap the window;
  `messages read` is what was returned for the topic.
- **Exit codes:** `0` success; `2` configuration or invalid input; `3` recording, session or topic not
  found; `4` B2 refused the request or could not be reached; `5` the recording is corrupt or failed an
  integrity check; `130` stopped with Ctrl+C; `1` an unexpected error (a traceback, such as a manifest
  that is not valid JSON). Error messages are short and never contain credentials, bucket names or links.

## If something fails

- **An upload is cut** (network down, Ctrl+C, computer asleep): the command stops with code 4 or 130 and
  cancels the unfinished multipart upload, so no partial object appears. If B2 cannot be reached to cancel
  it, a warning says the upload is still open; uploading the same recording again cancels it. A manifest is
  written only when the command succeeds, so a failed `archive` does not add to it.
- **A ranged read stalls or fails:** it is tried up to 4 times with a growing wait and then gives up with
  code 4. Uploads and the `--verify` download have no retry of their own: run the command again.
- **`B2 refused ... AccessDenied`:** the key lacks a capability for this bucket (see Quick start).
  `InvalidAccessKeyId` or `SignatureDoesNotMatch` means the key id or key is wrong. `NoSuchBucket` can also
  mean the key cannot see the bucket. A key that cannot list still uploads, but without cancelling
  stale uploads.
- **Cannot reach B2:** check `B2_REGION` against the bucket's region, and your network.
- **`archive` says the object size differs:** the object in B2 is not what you uploaded. This happens when
  something else archived the same session at the same moment. Archive it again from one place.
- **`query` finds a session but `extract` returns 0 messages:** the index is at chunk granularity, see
  Limits.

## Clean up

`make demo` removes everything it wrote (every object version under its own
`create-sample/mcap-b2-robot-log-archive/<nonce>/` prefix) when it finishes, and prints how many. If you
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

## How it works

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

## When to use it

- You keep whole recordings (for audit, replay or later labelling) and mostly want a few topics over a
  few seconds, such as a lidar sweep before an incident or a CAN trace around a fault.
- Recordings are MCAP files with a summary and chunk index, written with several topics interleaved.
- You want to find the right session first, across many robots, without opening each recording.

## When not to use it

- You read most of every recording: download it whole, or use a bulk transfer tool.
- Your recordings are not MCAP, or are unindexed ROS 2 `.db3` bags; convert them first.
- You need low-latency reads: each ranged GET is a network round trip, so reading many small chunks is
  slower than one local read.
- You need to update or query message contents: this indexes topics and time ranges, not messages.

## Limits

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
- Uploads send one part at a time and a file at or below the part size is read into memory whole. `--verify`
  downloads the object again, which doubles the transfer.
- For scale, see "Run on a real recording" above: a 923 MiB recording took about 96 minutes to upload on a
  slow home uplink, while reading one second of one topic fetched 5.5 % of it.
- Numbers printed by the demo describe that run only. Real robots, longer recordings and other regions
  will give different times and fractions.

## FAQ

**Does a topic read download the whole recording?** No. `extract` issues ranged GETs for the summary and
for the chunks that overlap the window. The transfer report shows the exact bytes.

**Why did a re-chunked topic read so much less?** The original chunks mix camera, lidar, IMU and CAN, so
reading IMU still fetches the camera and lidar data in the same chunks. The re-chunked file holds only
that topic in small chunks.

**Where do my credentials go?** Into `.env` (gitignored) or the environment, under the `B2_*` names in
`.env.example`. They are never printed. A presigned link is a bearer credential: `share` writes it to a
0600 file and does not print it.

**Can I use a public recording instead?** Yes: any indexed MCAP file works with `archive`. Check its
license before you redistribute it.

## License

MIT, see [LICENSE](LICENSE).

The [mcap](https://github.com/foxglove/mcap) Python library (MIT), [pyarrow](https://arrow.apache.org/)
(Apache-2.0) and [boto3](https://github.com/boto/boto3) (Apache-2.0) are installed from PyPI. All demo
recordings are generated locally by `mcap_b2_archive/synth.py`; no third-party recording is included.
