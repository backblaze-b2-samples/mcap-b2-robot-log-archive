# Walkthrough

This walks through the main workflow on the four small recordings in
[examples/recordings](../examples/recordings) (see [examples/README.md](../examples/README.md)):
archive them, find the sessions that hold a topic, read one topic over one second with ranged
GET requests, re-chunk that topic and read it again, share a recording, and remove everything.
About 23 MiB goes up to B2, and twice that comes back down for the read-back checks.

`--prefix` is a global option, so it goes before the command name. Every command that reads or
writes B2 passes the same `--prefix "$B2_SAMPLE_ROOT"`, the prefix your key was created for.

## 1. Set up

`make install` installs the `b2-mcap-archive` command from your clone with
[uv](https://docs.astral.sh/uv/) (on Python 3.11 to 3.13), so it runs from any folder. The
command reads the `B2_*` variables from the environment or from a `.env` in the current folder.
Create the bucket and key first, and keep `B2_SAMPLE_ROOT` exported:
[setup-b2.md](setup-b2.md).

```bash
git clone https://github.com/backblaze-b2-samples/mcap-b2-robot-log-archive.git
cd mcap-b2-robot-log-archive
make install
cp .env.example .env
b2-mcap-archive --version
```

Fill `.env` with your key ID, key, bucket name and region before step 2.

**Expected:**

**In the terminal:**

- `make install` ends by naming the one executable it installed, `b2-mcap-archive`.
- `b2-mcap-archive --version` prints the version and the user agent `b2ai-mcap-robot-log-archive`.
- `echo "$B2_SAMPLE_ROOT"` prints the prefix your key was created for.

**On disk:**

- `.env` exists in the clone and holds your four `B2_*` values; git ignores it.

If a command fails, see [If it does not work](setup-b2.md#if-it-does-not-work).

## 2. Archive the example recordings

`archive-dir` archives every `<robot>/<session>/recording.mcap` under a folder: it uploads each
recording, checks its size and stored SHA-256, then reads the recording's chunk index back from
B2 with ranged GETs and writes one Parquet index file per session. `--part-size 5242880` sets
5 MiB parts, the smallest B2 allows, so each 5.6 MiB example goes up as a two-part multipart
upload, as a large recording would. `--verify` downloads each recording again and compares its
SHA-256 with the local file. `--manifest` records every key written, so step 7 can delete
exactly those.

```bash
b2-mcap-archive --prefix "$B2_SAMPLE_ROOT" archive-dir examples/recordings --part-size 5242880 --verify --manifest walkthrough.json
```

**Expected:**

**In the terminal:**

- Progress lines on stderr count the sessions, 1 of 4 to 4 of 4, and show each upload's
  percentage and finished parts.
- One `archived` line per session, four in all, each with 2 parts, 4 topics indexed and the
  read-back verified.

**On disk:**

- `walkthrough.json` lists 8 keys: 4 recordings and 4 index files.

**In B2:**

- Under `<prefix>logs/`, each `<robot>/<session>/` holds a `recording.mcap`, and
  `<prefix>logs/index/<robot>/` holds one `.parquet` file per session.

## 3. Find the sessions that hold a topic

`query` reads only the small Parquet index files and never opens a recording. This window
covers the first 20 minutes of 2026-01-01 (UTC), when the two `session-01` recordings ran.

```bash
b2-mcap-archive --prefix "$B2_SAMPLE_ROOT" query --topic /imu --start 2026-01-01T00:00:00Z --end 2026-01-01T00:20:00Z
```

**Expected:**

- A table with two rows, `robot-a session-01` and `robot-b session-01`, each with 500 `/imu`
  messages and a 5-second time range.
- The `session-02` recordings, which ran an hour later, are not listed.

## 4. Read one topic over one second

`extract` reads the recording's chunk index, works out which chunks overlap the window, and
fetches only those chunks with ranged GETs. `--out` saves the messages it read as a small MCAP
file. The transfer report it prints counts the bytes that really crossed the network.

```bash
b2-mcap-archive --prefix "$B2_SAMPLE_ROOT" extract --robot robot-a --session session-01 --topic /imu --start 2026-01-01T00:00:02Z --end 2026-01-01T00:00:03Z --out imu-window.mcap
```

**Expected:**

**In the terminal:**

- The report's `source` is `recording`: the full recording was read, not a topic file.
- `messages read` is 100 on `/imu` (one second at 100 Hz) and `chunks needed` is 5.
- `bytes fetched` is about a quarter of the object: every chunk mixes all four topics, so the
  one-second window costs its chunks' camera and lidar bytes too. On a long recording the share
  is far smaller; [benchmarks.md](benchmarks.md) has examples.

**On disk:**

- `imu-window.mcap` holds the 100 messages, about 15 KB.

## 5. Re-chunk the topic and read it again

`rechunk` reads `/imu` once from the recording and writes it alone, in narrow chunks, to a
topic file beside the recording, which stays in B2. From then on `extract` uses the topic file.
The second command repeats step 4 without `--out`.

```bash
b2-mcap-archive --prefix "$B2_SAMPLE_ROOT" rechunk --robot robot-a --session session-01 --topic /imu --manifest walkthrough.json
b2-mcap-archive --prefix "$B2_SAMPLE_ROOT" extract --robot robot-a --session session-01 --topic /imu --start 2026-01-01T00:00:02Z --end 2026-01-01T00:00:03Z
```

**Expected:**

**In the terminal:**

- `rechunk` reports 500 messages written to a topic file of under 0.1 MiB, and says the full
  recording stays.
- The second report's `source` is `topic-file`, with the same 100 messages, 2 chunks needed,
  and fewer ranged GETs and far fewer bytes fetched than in step 4.
- The share of the object in `bytes fetched` can pass 100% here: each read fetches 64 KiB
  ahead, and on a topic file this small those read-ahead blocks overlap. The bytes, not the
  share, are what to compare.

**On disk:**

- `walkthrough.json` now lists 9 keys.

**In B2:**

- `<prefix>logs/robot-a/session-01/topics/` holds one `imu-<hash>.mcap` file.

## 6. Share a recording

`share` writes a presigned link to the recording into a file and never prints it, because
anyone holding the link can read the recording until it expires. `--expires 600` makes it
valid for 10 minutes. The second command shows the file's permissions.

```bash
b2-mcap-archive --prefix "$B2_SAMPLE_ROOT" share --robot robot-a --session session-01 --out link.txt --expires 600
ls -l link.txt
```

**Expected:**

- The terminal names `link.txt` and the lifetime, never the link itself.
- `ls -l` shows `-rw-------`: only you can read the file.
- Opening the link in `link.txt` within 10 minutes downloads `recording.mcap`, the same 5.6 MiB.

## 7. Clean up

`cleanup` deletes every version of exactly the keys `walkthrough.json` lists, whatever prefix
they are under, then deletes the manifest. It does not expand prefixes, so nothing else in the
bucket is touched. The second command removes the local files the walkthrough wrote.

```bash
b2-mcap-archive cleanup --manifest walkthrough.json
rm imu-window.mcap link.txt
```

**Expected:**

- The terminal reports 9 object versions removed: 4 recordings, 4 index files and 1 topic file
  (more if you ran a step twice, since each run adds a version).
- `walkthrough.json` is gone.
- Under `<prefix>logs/` in B2 nothing is left, and the link from step 6 no longer works.

## 8. Optional: a real recording

To try a recording the sample did not generate, `examples/fetch.sh` downloads one bimanual xArm6
session from the Labelbox [robotics-datasets](https://huggingface.co/datasets/Labelbox/robotics-datasets)
collection (CC BY 4.0; see [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)) into
`examples/downloads/` and checks its SHA-256. It is 923 MiB with 20 topics, so the download and
the upload each take minutes to hours depending on your connection. The recording's timestamps
start at 0, so the window is given in epoch seconds, `--start 5 --end 6`.

```bash
bash examples/fetch.sh
b2-mcap-archive --prefix "$B2_SAMPLE_ROOT" archive examples/downloads/recording_0021.mcap --robot xarm6 --session place-clothing-0021 --manifest real.json
b2-mcap-archive --prefix "$B2_SAMPLE_ROOT" extract --robot xarm6 --session place-clothing-0021 --topic /left-arm-proprio --start 5 --end 6
b2-mcap-archive --prefix "$B2_SAMPLE_ROOT" rechunk --robot xarm6 --session place-clothing-0021 --topic /left-arm-proprio --manifest real.json
b2-mcap-archive --prefix "$B2_SAMPLE_ROOT" extract --robot xarm6 --session place-clothing-0021 --topic /left-arm-proprio --start 5 --end 6
b2-mcap-archive cleanup --manifest real.json
```

**Expected:**

- `fetch.sh` ends by saying the file was downloaded and verified.
- `archive` reports 116 parts and 20 topics indexed.
- The first `extract` reads 250 messages from the `recording` and fetches about 51 MiB, about
  5.5% of the object; the second reads the same 250 from the `topic-file` and fetches about
  0.2 MiB. These byte counts are from the run in [benchmarks.md](benchmarks.md), section 2.
- `cleanup` reports 3 object versions removed: the recording, its index file and the topic file.
