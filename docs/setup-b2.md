# Set up Backblaze B2

This sample needs one private bucket and one application key limited to a prefix of that
bucket. Four steps, about ten minutes:

1. [Choose the prefix](#1-choose-the-prefix)
2. [Create the bucket and the key](#2-create-the-bucket-and-the-key), in the web console or with the B2 CLI
3. [Fill in `.env`](#3-fill-in-env)
4. [Check that it works](#4-check-that-it-works)

Backblaze's generic docs: [Create and Manage Buckets](https://www.backblaze.com/docs/cloud-storage-create-and-manage-buckets),
[Create and Manage App Keys](https://www.backblaze.com/docs/cloud-storage-create-and-manage-app-keys)
and [Install the B2 Command-Line Tool](https://www.backblaze.com/docs/cloud-storage-command-line-tools).

## 1. Choose the prefix

Every object the sample writes goes under one prefix, and the key will be limited to it.
Export it now, and again in each new terminal:

```bash
export B2_SAMPLE_ROOT=mcap-b2-robot-log-archive/my-first-run/
```

- **A key works only for the prefix it was created for.** If you change `B2_SAMPLE_ROOT`,
  B2 refuses the sample's requests with `AccessDenied`: create a new key for the new value.
- Every command in the docs passes `--prefix "$B2_SAMPLE_ROOT"`. Without `--prefix`, the sample
  writes under `mcap-b2-robot-log-archive/`, which this key does not cover.
- If `B2_SAMPLE_ROOT` is not exported in the terminal, `--prefix "$B2_SAMPLE_ROOT"` becomes
  `--prefix ""`, the bucket root: a limited key refuses it, and a broad key would write there.
  Check with `echo "$B2_SAMPLE_ROOT"`.

## 2. Create the bucket and the key

Pick one option. In both, `<bucket>` is the name you give your bucket; bucket names are
unique across all of B2.

### Option A: web console (no CLI, no master key)

1. Create the bucket as **Private** (B2 Cloud Storage, Buckets, Create a Bucket).
2. Open Application Keys, click Add a New Application Key and fill in:

| Field | Value |
|---|---|
| App key name | `mcap-b2-robot-log-archive` |
| Allow Access to Bucket(s) | `<bucket>` |
| Allow List All Bucket Names | off |
| Access type | Read and Write |
| File name prefix | your `B2_SAMPLE_ROOT` value, `mcap-b2-robot-log-archive/my-first-run/` |
| Duration (seconds) | optional: the key expires after it |

3. Click Create New Key and copy the key ID and the secret right away: the console shows the
   secret only once.

Backblaze's docs do not say which capabilities each access type grants. Read and Write is
enough for the sample, but it can grant more than the four capabilities in
[What the key allows](#what-the-key-allows). To get exactly those, use Option B.

### Option B: B2 CLI

[Install the B2 CLI](https://www.backblaze.com/docs/cloud-storage-command-line-tools) first.

**Run these in a terminal where `B2_APPLICATION_KEY_ID` and `B2_APPLICATION_KEY` are unset**
(a new terminal, not one that loaded this sample's `.env`). The `b2` CLI reads the same
variables and would silently act with the sample's narrow key, failing with `unauthorized`.

1. Authorize the CLI with your master application key, once, for this setup only. In the web
   console, under Application Keys, the Master Application Key section has the Generate New
   Master Application Key button; the console shows the key only when it is generated.
   **Generating a new master key invalidates the previous one**, so anything still using the old
   one stops working. The command prompts for the key ID and key, which keeps them out of
   shell history:

   ```bash
   b2 account authorize
   ```

2. Create the bucket, once:

   ```bash
   b2 bucket create <bucket> allPrivate
   ```

3. Create the key, limited to your bucket and your `B2_SAMPLE_ROOT`. It prints the key ID and
   the secret, shown only once: copy both right away.

   ```bash
   b2 key create --bucket <bucket> --name-prefix "${B2_SAMPLE_ROOT}" mcap-b2-robot-log-archive listFiles,readFiles,writeFiles,deleteFiles
   ```

4. Remove the cached master authorization from this machine:

   ```bash
   b2 account clear
   ```

`b2 key list --long` shows each key's bucket, prefix and capabilities; use it to check a key
made in the web console too.

## 3. Fill in `.env`

Copy `.env.example` to `.env`, in the folder where you run the sample's commands, and set:

| Variable | Value |
|---|---|
| `B2_APPLICATION_KEY_ID`, `B2_APPLICATION_KEY` | the key ID and secret from step 2 |
| `B2_BUCKET_NAME` | `<bucket>` |
| `B2_REGION` | the part of the bucket's Endpoint between `s3.` and `.backblazeb2.com`, for example `us-west-004` |
| `B2_PUBLIC_URL_BASE` | not used by this sample; leave it as it is |

## 4. Check that it works

With `B2_SAMPLE_ROOT` exported and the sample installed (see the README), run the demo. It
generates synthetic recordings, archives, queries and extracts them, and deletes what it
wrote. `--duration 10` keeps it small (about 11 MiB for the largest recording):

```bash
b2-mcap-archive --prefix "$B2_SAMPLE_ROOT" demo --duration 10
```

It ends with `demo OK`. If the prefix already holds an archive, the demo refuses; use
`--prefix "${B2_SAMPLE_ROOT}demo/"` instead. If anything fails,
see [If it does not work](#if-it-does-not-work).

## What the key allows

| Variables | Capabilities | File name prefix | Used for |
|---|---|---|---|
| `B2_APPLICATION_KEY_ID`, `B2_APPLICATION_KEY` | `listFiles`, `readFiles`, `writeFiles`, `deleteFiles` | `$B2_SAMPLE_ROOT` | Uploading recordings, topic files and index files (single and multipart uploads, and cancelling unfinished ones); ranged reads, size checks and presigned links; listing the index, unfinished uploads and object versions; deleting the exact object versions a manifest names |

The code needs each of these, and nothing more:

- `writeFiles`: `put_object`, `create_multipart_upload`, `upload_part`,
  `complete_multipart_upload` and `abort_multipart_upload` (`mcap_b2_archive/store.py`).
- `readFiles`: `head_object`, `get_object` with and without a `Range` header, and the
  presigned `get_object` link that `share` writes.
- `listFiles`: `list_objects_v2` (how `query` finds the index files, and how `demo` checks its
  prefix is empty), `list_multipart_uploads` (cancelling an upload a failed run left open) and
  `list_object_versions` (`cleanup`).
- `deleteFiles`: `delete_object` with a version id (`cleanup`, and the demo's own cleanup).

The sample never lists buckets and never changes bucket settings, lifecycle rules, CORS or keys.

## If it does not work

| What you see | Likely cause | What to do |
|---|---|---|
| `error[StorageError]: B2 refused ...: AccessDenied (HTTP 403); the application key does not allow this under prefix '...'`, or `...; either the application key does not allow this under prefix '...' ..., or the key id or key is wrong` (exit code 4) | The prefix the sample uses (the one in quotes) is not the root the key was created for, or `B2_SAMPLE_ROOT` is not exported in this terminal, or the key lacks one of the four capabilities; with the `either ...` message, also a mistyped key id or key | Compare `echo "$B2_SAMPLE_ROOT"` with the prefixes `b2 key list --long` shows; export the root the key was made for, or create a new key for the new value; with the `either ...` message, also check the key id and key in `.env` |
| `SignatureDoesNotMatch` or `InvalidAccessKeyId` (HTTP 403) | In `.env`, a key ID and its secret are swapped, mistyped or from different keys | Copy both values again; if the secret is lost, create the key again, since B2 shows it only once |
| `NoSuchBucket` (HTTP 404) | `B2_BUCKET_NAME` is mistyped, or the key is limited to another bucket | Compare `B2_BUCKET_NAME` with the bucket `b2 key list --long` shows for the key |
| `error[ConfigError]: missing B2 settings: ...` (exit code 2) | `.env` is not filled in, or the command runs from a folder without it | Copy `.env.example` to `.env`, fill in every variable, and run from that folder, or export the variables |
| `B2 closed the connection while ...` (exit code 4) | The application key id is wrong (B2 closes an upload signed with an unknown key), or the network or `B2_REGION` is wrong | Check the key id and key in `.env` first, then the region and your connection |
| `could not reach B2 while ...` (exit code 4) | `B2_REGION` does not match the bucket's endpoint, or the network is down | Copy the region from the bucket's Endpoint in the web console, and check your connection |
| `no recording archived for ...` or `no archived session has ...` | The command used another prefix than the one the recordings were archived under | Pass the same `--prefix "$B2_SAMPLE_ROOT"` to every command |
| `the prefix '...' already holds an archive` (from `demo`) | The demo refuses to run where an archive exists, because its cleanup removes every version of the keys it writes | Run `cleanup --manifest` for the earlier work first, or give the demo a sub-prefix such as `--prefix "${B2_SAMPLE_ROOT}demo/"` |
| The `b2` CLI is refused, or acts with an unexpected key | `B2_APPLICATION_KEY_ID` and `B2_APPLICATION_KEY` are exported in this shell, and the CLI uses them instead of the master key | Open a new terminal, or run `unset B2_APPLICATION_KEY_ID B2_APPLICATION_KEY`, then `b2 account authorize` again |
| `no such file or directory` after pasting a command | A placeholder such as `<bucket>` was pasted without your value | Replace every `<...>` with your own value |
