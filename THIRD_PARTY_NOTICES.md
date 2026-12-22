# Third-party notices

The sample's own code is MIT licensed ([LICENSE](LICENSE)). It ships no third-party code, model,
weights or media. The packages below are installed from PyPI at the versions pinned in
`requirements.txt` and `requirements-dev.txt`; none is GPL, LGPL or AGPL.

## Python packages

| Package | Version | License | Source |
|---|---|---|---|
| boto3 | 1.44.23 | Apache-2.0 | https://github.com/boto/boto3 |
| botocore | 1.44.23 | Apache-2.0 | https://github.com/boto/botocore |
| s3transfer | 0.19.3 | Apache-2.0 | https://github.com/boto/s3transfer |
| jmespath | 1.1.0 | MIT | https://github.com/jmespath/jmespath.py |
| python-dateutil | 2.9.0.post0 | Apache-2.0 and BSD-3-Clause (dual) | https://github.com/dateutil/dateutil |
| six | 1.17.0 | MIT | https://github.com/benjaminp/six |
| urllib3 | 2.8.0 | MIT | https://github.com/urllib3/urllib3 |
| mcap | 1.7.0 | MIT | https://github.com/foxglove/mcap |
| lz4 | 4.4.5 | BSD-3-Clause | https://github.com/python-lz4/python-lz4 |
| zstandard | 0.26.0 | BSD-3-Clause | https://github.com/indygreg/python-zstandard |
| pyarrow | 26.0.1 | Apache-2.0 | https://github.com/apache/arrow |

Tests only (`requirements-dev.txt`): pytest 9.2.0 (MIT), pluggy 1.7.0 (MIT), iniconfig 2.3.1 (MIT),
packaging 26.4 (Apache-2.0 or BSD-2-Clause) and Pygments 2.21.0 (BSD-2-Clause).

## Dataset

The optional last step of [docs/walkthrough.md](docs/walkthrough.md) and section 2 of
[docs/benchmarks.md](docs/benchmarks.md) use one recording that is **not** in this repository:
[examples/fetch.sh](examples/fetch.sh) downloads it from a pinned revision and checks its SHA-256.

| Item | License | Source |
|---|---|---|
| `data/bimanual/xarm6/place_clothing_into_basket/recording_0021.mcap` (923 MiB) | CC BY 4.0 (allows commercial use with credit) | https://huggingface.co/datasets/Labelbox/robotics-datasets, revision `0960b924abcf0250ab0c47d4410c32caf5abfebe` |

> Data: Labelbox Robotics. *LBX Robotics Datasets — Bimanual xArm Manipulation.* Hugging Face, 2026.
> https://huggingface.co/datasets/Labelbox/robotics-datasets, licensed
> [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

The recordings in `examples/recordings/` and those the `generate` and `demo` commands write are
synthetic, made by the sample's own `mcap_b2_archive/synth.py`.

This is a Backblaze sample. It is not affiliated with, sponsored by, or endorsed by Labelbox or
Foxglove.
