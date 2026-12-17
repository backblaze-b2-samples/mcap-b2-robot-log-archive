# Read one topic from an MCAP robot log in S3-compatible object storage, without downloading it

A Python CLI that archives multi-sensor robot recordings in MCAP format on Backblaze B2, indexes their
topics in Parquet, finds the sessions that contain a topic in a time window, and reads just that topic
back with ranged GET requests, so a one-second look at a lidar or IMU stream does not mean downloading a
multi-gigabyte log. It stores its data in [Backblaze B2 Cloud Storage](https://www.backblaze.com/sign-up/ai-cloud-storage?utm_source=github&utm_medium=referral&utm_campaign=ai_artifacts&utm_content=b2ai-mcap-robot-log-archive) through boto3 and the S3-compatible API.

## Quick start

You need Python 3.10 to 3.13, a Backblaze B2 bucket, and an application key for that bucket (read and
write; the sample never changes bucket settings).

```bash
git clone https://github.com/backblaze-b2-samples/mcap-b2-robot-log-archive.git
cd mcap-b2-robot-log-archive
make setup            # use `make setup PYTHON=python3.13` if python3 is older than 3.10 or newer than 3.13
cp .env.example .env  # then fill in your B2 values
make test             # offline tests always; tests against your bucket when .env is filled in
make demo
```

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

## Use it on your own recordings

Every command takes `--root` before the command name to put a prefix in front of `logs/` (empty by
default, so recordings land in `logs/<robot>/<session>/`). Add `--manifest FILE` to `archive`,
`archive-dir`, `rechunk` or `demo` to record every key written, so `cleanup --manifest FILE` can remove
exactly those objects later.

```bash
# archive one finished recording (multipart upload above 8 MiB) and index it
.venv/bin/python -m mcap_b2_archive archive drive-0412.mcap --robot truck-07 --session 2026-04-12-run3 --verify

# which sessions have /lidar/top between these two times? (reads only the Parquet index)
.venv/bin/python -m mcap_b2_archive query --topic /lidar/top --start 2026-04-12T09:30:00Z --end 2026-04-12T09:30:05Z

# read that topic over the window with ranged GETs; --out saves the messages as a small MCAP
.venv/bin/python -m mcap_b2_archive extract --robot truck-07 --session 2026-04-12-run3 \
    --topic /lidar/top --start 2026-04-12T09:30:00Z --end 2026-04-12T09:30:05Z --out lidar-window.mcap

# a topic you read often: write it alone in narrow chunks; later extracts use it automatically
.venv/bin/python -m mcap_b2_archive rechunk --robot truck-07 --session 2026-04-12-run3 --topic /lidar/top

# a presigned link for a viewer that accepts URLs (written to a private file, never printed)
.venv/bin/python -m mcap_b2_archive share --robot truck-07 --session 2026-04-12-run3 --out link.txt --expires 3600
```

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

## Clean up

`make demo` removes everything it wrote (every object version under its own
`create-sample/mcap-b2-robot-log-archive/<nonce>/` prefix) when it finishes, and prints how many. If you
archived recordings of your own, they stay until you delete them from the bucket yourself. To keep a
demo's objects, run `python -m mcap_b2_archive demo --keep --manifest demo.json`, and remove exactly those
objects later with `make cleanup MANIFEST=demo.json`.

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
