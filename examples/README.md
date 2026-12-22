# Example inputs

`recordings/` holds four small synthetic MCAP recordings, laid out as
`<robot>/<session>/recording.mcap` so `archive-dir` can archive them in one command. Each is 5 seconds
(about 5.6 MiB) of four interleaved topics: `/camera/front` and `/lidar/top` (opaque bytes at 10 Hz),
`/imu` (JSON at 100 Hz) and `/can/vehicle` (JSON at 50 Hz). Sessions start at different times on
2026-01-01 (UTC): `robot-a/session-01` at 00:00, `robot-b/session-01` at 00:10, `robot-a/session-02`
at 01:00 and `robot-b/session-02` at 01:10.

They were made with the sample's own generator, which is deterministic, so this command writes the
same bytes again:

```bash
b2-mcap-archive generate --out examples/recordings --robots 2 --sessions 2 --duration 5 --seed 1
```

`fetch.sh` downloads one real recording (923 MiB, CC BY 4.0) for the optional last step of
[docs/walkthrough.md](../docs/walkthrough.md) into `downloads/`, which is gitignored, and checks its
SHA-256. Its source and license are in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).
