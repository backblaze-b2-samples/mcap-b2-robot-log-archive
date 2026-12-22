#!/usr/bin/env bash
# Downloads the optional real recording used in docs/walkthrough.md (step 8) into
# examples/downloads/ and checks its SHA-256. It is 923 MiB, so it is not committed.
# Source: Labelbox robotics-datasets on Hugging Face, CC BY 4.0 (see THIRD_PARTY_NOTICES.md).
set -euo pipefail

REVISION=0960b924abcf0250ab0c47d4410c32caf5abfebe
FILE=data/bimanual/xarm6/place_clothing_into_basket/recording_0021.mcap
URL="https://huggingface.co/datasets/Labelbox/robotics-datasets/resolve/${REVISION}/${FILE}"
SHA256=aa89536994ef4042456b43b3d6afd453c66dfdad0566b286929ae2f911bc7651

dir="$(cd "$(dirname "$0")" && pwd)/downloads"
out="${dir}/recording_0021.mcap"
mkdir -p "$dir"

sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

if [ -f "$out" ] && [ "$(sha256 "$out")" = "$SHA256" ]; then
  echo "already downloaded and verified: $out"
  exit 0
fi

echo "downloading recording_0021.mcap (923 MiB; minutes to an hour depending on your connection)" >&2
curl -fL --retry 3 --progress-bar -o "${out}.part" "$URL"
if [ "$(sha256 "${out}.part")" != "$SHA256" ]; then
  rm -f "${out}.part"
  echo "error: the download does not match the expected SHA-256; run the script again" >&2
  exit 1
fi
mv "${out}.part" "$out"
echo "downloaded and verified: $out"
