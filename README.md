# Read one topic from an MCAP robot log in S3-compatible object storage, without downloading it

A Python CLI that archives multi-sensor robot recordings in MCAP format, indexes their topics in
Parquet, finds the sessions that contain a topic in a time window, and reads just that topic back
with ranged GET requests, so a one-second look at a lidar or IMU stream does not mean downloading a
multi-gigabyte log. It stores the complete recordings, their topic index and re-chunked hot topics in [Backblaze B2 Cloud Storage](https://www.backblaze.com/sign-up/ai-cloud-storage?utm_source=github&utm_medium=referral&utm_campaign=ai_artifacts&utm_content=b2ai-mcap-robot-log-archive) through boto3 and the S3-compatible API.

## Example output

After a run, B2 holds each recording whole under `<prefix>logs/<robot>/<session>/recording.mcap`,
one small Parquet index file per session under `<prefix>logs/index/`, and, for a topic you
re-chunked, a narrow topic file beside the recording. `extract` prints a transfer report: where
the bytes came from, how many crossed the network and in how many ranged GETs, and how many
messages it read.

Output similar to (illustrative; from one `demo` run, reading one second of `/imu` from a
44.66 MiB recording, before and after `rechunk`):

```text
== 5. hot topic /imu: read, re-chunk, read again
  source            recording (robot-a/session-01)
  object size       44.66 MiB
  bytes fetched     1.47 MiB  (3.28% of the object)
  ranged GETs       13
  chunks needed     5
  messages read     100 on /imu
  read time         2988 ms
re-chunked /imu: 4000 messages, 0.56 MiB topic file (read 52.67 MiB of the full recording); the full recording stays
  source            topic-file (robot-a/session-01)
  object size       0.56 MiB
  bytes fetched     0.13 MiB  (22.75% of the object)
  ranged GETs       4
  chunks needed     2
  messages read     100 on /imu
  read time         175 ms
  bytes fetched: 1.47 MiB -> 0.13 MiB (11x fewer); same messages: True
```

On a real 923 MiB recording with 20 topics, a one-second read of one arm topic fetched 50.93 MiB
from the recording and 0.19 MiB from its topic file, as measured in
[docs/benchmarks.md](docs/benchmarks.md).

## Why Backblaze B2

Robot fleets record far more than anyone reads, but an incident review, a replay or a labelling
job needs the full log later. B2 keeps every complete recording in one bucket, and its
S3-compatible API serves byte ranges, so the sample reads a recording's chunk index and then only
the chunks a question needs, straight from storage, without a copy on local disk or a separate
log server.

## Quick start

You need a Backblaze B2 bucket and the application key in [docs/setup-b2.md](docs/setup-b2.md),
which shows how to create them and export `B2_SAMPLE_ROOT`. `b2-mcap-archive` is a sample, not
part of the official B2 CLI. It reads the variables in [.env.example](.env.example) from the
environment or from a `.env` in the current directory.

The first command installs `b2-mcap-archive` with [uv](https://docs.astral.sh/uv/). The second
generates synthetic camera, lidar, IMU and CAN recordings (about 90 MiB), uploads and verifies
them under your prefix, queries the index, reads one topic with ranged GETs, re-chunks it and reads
it again, checks a presigned link, and then deletes every object it wrote. Upload time depends
on your uplink; add `--duration 10` after `demo` for a much smaller run.

```bash
uv tool install git+https://github.com/backblaze-b2-samples/mcap-b2-robot-log-archive
b2-mcap-archive --prefix "$B2_SAMPLE_ROOT" demo
```

It produces the [example output](#example-output) and ends with `demo OK`. Step by step, with the
test inputs in `examples/`: [docs/walkthrough.md](docs/walkthrough.md).

The demo removes what it wrote by itself. Commands that write take `--manifest FILE`, which
records every key they wrote, and this deletes every version of exactly those keys and nothing
else:

```bash
b2-mcap-archive cleanup --manifest walkthrough.json
```

## Tests

From a clone, `make setup` creates `.venv`, then:

```bash
make test-offline   # no B2 credentials needed
MCAP_ARCHIVE_TEST_PREFIX="${B2_SAMPLE_ROOT}tests/" make test   # also runs the tests against real B2
```

The tests against B2 write under `MCAP_ARCHIVE_TEST_PREFIX` and delete exactly the objects they
wrote. With the key from [docs/setup-b2.md](docs/setup-b2.md), which only works under
`$B2_SAMPLE_ROOT`, you must set it as above: without it the tests use a prefix outside the key's
and fail with `AccessDenied` or `B2 closed the connection`. A key for the whole bucket needs no
setting.

## When to use it

- You keep whole recordings, for audit, replay or later labelling, and mostly read a few topics
  over a few seconds, such as a lidar sweep before an incident or a CAN trace around a fault.
- Your recordings are MCAP files with a summary and chunk index, with several topics
  interleaved.
- You want to find the right session first, across many robots, without opening each recording.

Another approach fits better when you read most of every recording (download it whole), when
your logs are not MCAP or are unindexed ROS 2 `.db3` bags (convert them first), when you need
low-latency reads (each ranged GET is a network round trip), or when you need to query message
contents: this indexes topics and time ranges, not messages. To offload whole ROS 2 recordings
from a robot to B2 as they finish, see
[rosbag2-cloud-offload](https://github.com/backblaze-b2-samples/rosbag2-cloud-offload).

## Limits

- Index time ranges are at chunk granularity, so `query` can name a session whose topic has no
  message inside the exact window; `extract` then reports zero messages.
- One `extract` holds its window's messages in memory; keep windows to seconds or minutes.
- There is no catalog service and no locking: archive a given session from one place at a time.
  Archiving a session again replaces its recording and index.
- B2 allows at most 10,000 parts per object, so with the default 8 MiB parts the largest
  recording is about 78 GiB, and the sample does not check this; pass a larger `--part-size` for
  bigger files. A failed part ends the upload, which is cancelled and can be run again.
- It does not record on a robot, convert ROS 2 bags, visualize, label or train. Viewers that
  accept a URL can open a `share` link.
- The synthetic recordings carry opaque camera and lidar bytes, not real images or point clouds.
  Byte counts and times printed by the demo describe that run only.

## FAQ

**What do I need to run it?**
Python 3.11 to 3.13 (pyarrow publishes wheels for these), uv, git, a B2 bucket and one application
key with `listFiles`, `readFiles`, `writeFiles` and `deleteFiles` for your prefix. No GPU.

**What does it store in B2, and how do I delete it?**
Recordings, Parquet index files and topic files, all under the `--prefix` you pass (by default
`mcap-b2-robot-log-archive/`). Pass `--manifest FILE` to commands that write, then
`cleanup --manifest FILE` deletes exactly those objects, every version.

**Why does a one-topic read fetch bytes from other topics?**
MCAP writers interleave topics inside chunks, so a window costs every chunk it touches. Run
`rechunk` on a topic you read often: later reads use its narrow topic file automatically.

**B2 refuses the request with `AccessDenied`. What is wrong?**
The error names the prefix it was refused for. Keys work only for the prefix they were created
for, so pass the same `--prefix "$B2_SAMPLE_ROOT"` your key was made for; see
[If it does not work](docs/setup-b2.md#if-it-does-not-work).

**How do I use it on my own recordings?**
`b2-mcap-archive --prefix "$B2_SAMPLE_ROOT" archive drive.mcap --robot truck-07 --session run-3`
archives one file, and `archive-dir` a whole `<robot>/<session>/recording.mcap` tree. The
recordings need a summary and chunk index, the default for the `mcap` writers.

## Docs and license

- [docs/walkthrough.md](docs/walkthrough.md): the workflow step by step on the example recordings.
- [docs/commands.md](docs/commands.md): every command and option, other ways to install, and the
  exit codes.
- [docs/setup-b2.md](docs/setup-b2.md): the bucket and key, and what to do when it does not work.
- [docs/architecture.md](docs/architecture.md): key layout, how each command works, and failure
  modes.
- [docs/benchmarks.md](docs/benchmarks.md): measured runs, with their conditions.
- [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md): dependencies and the optional dataset.

MIT, see [LICENSE](LICENSE).
