# Measurements

Figures from real runs of `mcap-b2-robot-log-archive` against Backblaze B2. The README quotes figures only from
here, each with the conditions it was taken under. Every figure comes from **one run**: treat differences of
about ±20 % as noise, and expect yours to differ with the recording, the region, the connection and whether a VPN is on.
The byte counts for a given recording and window do not depend on the connection and should match.

**Host:** MacBook (macOS 26.7.3, arm64), Python 3.13.18, boto3 1.44.23, mcap 1.7.0, pyarrow 26.0.1.
**Bucket region:** `us-east-005`. A home connection. Download speed was about 13 to 17 MiB/s.

## 1. Part parallelism (`--workers`) and a VPN

One synthetic recording of 101.59 MiB uploaded in 13 parts of 8 MiB, with the same command each time:

| VPN | `--workers` | Time | Speed | vs. 1 worker, VPN on |
|---|---|---|---|---|
| on | 1 | 379.7 s | 0.27 MiB/s | 1.0x |
| on | 4 | 266.2 s | 0.38 MiB/s | 1.4x |
| off | 1 | 193.9 s | 0.52 MiB/s | 2.0x |
| off | 4 | 76.9 s | 1.32 MiB/s | 4.9x |

- With the VPN off, 4 workers were about 2.5 times faster than 1. With the VPN on, about 1.4 times.
- Turning the VPN off was worth about 2.0 times with 1 worker.
- The runs with the VPN on were done before those with it off, so the order is a possible confound.
- More workers help only while the uplink has room. A single small `put` test (5 MiB, four objects) showed the same pattern:
  0.26 MiB/s sequential and 0.50 parallel with the VPN, 0.71 and 1.33 without.

## 2. One real recording, 922.87 MiB

`data/bimanual/xarm6/place_clothing_into_basket/recording_0021.mcap` from the Labelbox
[robotics-datasets](https://huggingface.co/datasets/Labelbox/robotics-datasets) collection (CC BY 4.0; see
[THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) for the attribution): 967,695,423 bytes, 17.1 s, 501 chunks, 23,968 messages on 20 topics.

| Step | VPN on, 1 worker (before parallel parts) | VPN off, 4 workers |
|---|---|---|
| `archive` | 5779.2 s, 116 parts (0.16 MiB/s) | 573.2 s, 116 parts (1.61 MiB/s) |
| `extract` `/left-arm-proprio`, 1 s (5 to 6 s), from the recording | 37.0 s | 12.7 s |
| `extract` `/top-left-camera/image-raw`, same window | 33.3 s | not run |
| `rechunk` `/left-arm-proprio` | read 930.94 MiB, wrote a 1.06 MiB topic file | the same |
| `extract` `/left-arm-proprio`, 1 s, from the topic file | 0.63 s | 0.27 s |

Bytes did not change between the two conditions:

| `extract` | Bytes fetched | Ranged GETs | Chunks | Messages |
|---|---|---|---|---|
| from the recording (either topic) | 50.93 MiB (5.52 % of the object) | 62 | 29 | 250 (`/left-arm-proprio`), 30 (camera) |
| from the topic file | 0.19 MiB | 5 | 4 | 250 |

- Both reads from the recording fetch the same bytes because every chunk mixes all the topics: the arm signals are a few KiB,
  but each chunk also carries the camera frames.
- Re-chunking cut 50.93 MiB to 0.19 MiB (about 270 times fewer bytes) for the same messages.
- The messages before and after `rechunk` were identical, and identical to the local original (250 and 250, compared message
  by message).
- The object downloaded through a `share` link had the same SHA-256 as the local file
  (`aa89536994ef4042456b43b3d6afd453c66dfdad0566b286929ae2f911bc7651`, 967,695,423 bytes each). A ranged request for the first
  8 bytes returned HTTP 206 and the MCAP magic.
- The 923 MiB upload with the VPN on took about 96 minutes; the faster column is the same file sent with 4 workers and the VPN off.
  Both effects are in that change; see section 1 for how they split.

## 3. Several GB across four sessions

Synthetic recordings from `generate --robots 2 --sessions 2 --duration 930`: four recordings of 1038.39 MiB each
(about 1,088,830,000 bytes each; 4.06 GiB in all), robot-a and robot-b at two sessions each. VPN off. All writes under one test prefix,
removed afterwards with `cleanup` (9 object versions: 4 recordings, 4 indexes, 1 topic file).

```bash
b2-mcap-archive --prefix "$B2_SAMPLE_ROOT" archive-dir /tmp/mcap-big --workers 4 --verify --manifest big.json
```

| Step | Result |
|---|---|
| `archive-dir`, 4 recordings, `--workers 4 --verify` | 42 min 53 s for the whole command, read-back verification included; the last session reported 130 parts in 546.5 s |
| `query --topic /imu` over the whole range | 4 sessions, 93,000 messages each |
| `query --topic /imu`, 1 s window at 00:05:00 | only `robot-a/session-01` |
| `extract /camera/front`, 1 s, from the recording | 1.85 MiB (0.18 % of 1038.39 MiB), 19 GETs, 5 chunks, 10 messages, 20.3 s |
| `extract /imu`, 1 s, from the recording | 1.85 MiB (0.18 %), 19 GETs, 5 chunks, 100 messages, 3.3 s |
| `rechunk /imu` | 93,000 messages in a 13.16 MiB topic file; it reports reading 1046.79 MiB of the recording |
| `extract /imu`, 1 s, from the topic file | 0.18 MiB (1.40 % of 13.16 MiB), 4 GETs, 2 chunks, 100 messages, 133 ms |
| messages before and after `rechunk`, and against the local original | 100, 100 and 100; identical |

- The two reads from the recording ask for the same bytes and the same number of requests, so the 20.3 s against 3.3 s is not
  explained by the transfer. It may be a cold start on the first read, or network variation; it was not measured separately.
  Compare byte counts, not single read times.
- The `rechunk` report adds about 8 MiB to the size of the recording it read, also seen on the real recording (930.94 MiB read
  of 922.87 MiB) and in the demo (52.67 MiB of 44.66 MiB). An earlier demo log, from before this branch, reported 44.62 MiB for
  the same recording. The excess is one re-read block: `rechunk` reads with an 8 MiB
  read-ahead (`ops.REWRITE_READAHEAD`), the block it fetches at the start of the file for the header is replaced by the
  summary read at the end, and the sequential read then fetches the start again.
- Both `query` answers come from the Parquet index alone and open no recording.

## 4. The demo

The log that `make demo` printed with the default settings (4 workers, a 40 s largest recording, about 90 MiB uploaded), VPN off.
The whole command took 2 min 21 s, including generating the recordings, the read-back verification and the cleanup.

```text
demo prefix: <prefix>
== 1. generate recordings (camera, lidar, IMU, CAN)
== 2. archive with multipart upload, verify byte for byte, build the Parquet index
archived robot-a/session-01: 44.66 MiB in 6 part(s), 34.5s, 4 topics indexed, read-back verified
archived robot-a/session-02: 22.33 MiB in 3 part(s), 34.3s, 4 topics indexed, read-back verified
archived robot-b/session-01: 22.33 MiB in 3 part(s), 31.6s, 4 topics indexed, read-back verified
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
  read time         2742 ms
  messages vs local source: identical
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
== 6. presigned link for a visualization tool
  link works: fetched 8 bytes, MCAP magic present
== cleanup: removed 7 object version(s) this demo wrote
demo OK
```

The byte counts (1.47 MiB and 0.13 MiB, 13 and 4 GETs) are the ones a given recording size should reproduce; the times are
this connection's. The `rechunk` line reports 52.67 MiB read for a 44.66 MiB recording, about 8 MiB more than the object, the
same excess as in sections 2 and 3: the first 8 MiB read-ahead block, fetched twice.

## Reproduce

Use a prefix of your own with `--prefix` and the manifest, as in [walkthrough.md](walkthrough.md), and remove what you wrote with
`cleanup --manifest`. Record your host, region, library versions and whether a VPN is on next to any number you keep.
