# Development

How to set up a development environment for EG4 Web Monitor.

## Prerequisites

- Python 3.14.2+ and [`uv`](https://docs.astral.sh/uv/).
- The [pylxpweb](https://github.com/joyfulhouse/pylxpweb) library (the API and
  transport layer this integration is built on).

## Setup

```bash
git clone https://github.com/joyfulhouse/eg4_web_monitor.git
cd eg4_web_monitor
uv venv --python 3.14
source .venv/bin/activate
uv pip install -r tests/requirements-test.txt -c tests/constraints-ha-latest.txt
```

The constraints file selects the newest Home Assistant version that CI tests, with matching
versions of some of its packages. Without it, newer packages can get installed that Home
Assistant doesn't support yet, and tests fail.

## Quality Checks

```bash
# Lint and format
ruff check .
ruff format --check .

# Type check (strict)
mypy --config-file tests/mypy.ini custom_components/eg4_web_monitor/

# Tests (with coverage)
pytest tests/ -x --tb=short
pytest tests/ --cov=custom_components/eg4_web_monitor --cov-report=term-missing

# Or run tests, coverage, Ruff lint, and Ruff format together
python tests/run_tests.py --all
```

The same ruff and mypy checks are wired as pre-commit hooks in `prek.toml` at the
repository root (the config is `prek.toml`, not `.pre-commit-config.yaml`).

Run all of these before opening a pull request. See
[CONTRIBUTING](https://github.com/joyfulhouse/.github/blob/main/CONTRIBUTING.md)
for the contribution workflow.

## Product Line Baseline

`tests/test_product_baseline.py` runs the integration against one device of each
product line, on cloud, Modbus, dongle and hybrid connections, and compares the
result with `tests/fixtures/product_baseline/snapshots/`. A snapshot holds every
entity (unique ID, name, unit, options, limits, default-enabled, state) and what
each control writes or refuses. Only the wire and the portal are faked.

A refactor must leave these files unchanged. A failure names the device, the
connection, the entity and the old and new value. After an intended change:

```bash
EG4_UPDATE_BASELINE=1 pytest tests/test_product_baseline.py
git diff tests/fixtures/product_baseline/snapshots
```

Explain the changed lines in the pull request. Never add a capture with a real
serial number, host or account.

`devices/*.json` says for each block of data whether it was recorded or is
synthetic. A snapshot of synthetic data shows what the integration does with it,
not how that inverter behaves. These devices rest mostly on synthetic data:

| Device | Recorded |
|---|---|
| 6000XP, GEN-LB-EU | Type code and firmware version only |
| Unknown type code | Nothing; the device is made up |
| 12KPV | Portal parameters |
| 12000XP with type code 2102, LXP 3.6K | Holding registers |
| FlexBOSS18 | Portal parameters, runtime and energy; no local registers |

The input registers of the 18KPV, 12000XP and SNA PRO-EU are synthetic too (six
of the SNA PRO-EU's are recorded), so their local sensor values prove nothing
about those inverters. Battery data is synthetic too, except for the FlexBOSS18.

The snapshots do not cover inverters connected over serial Modbus.

## Quality Scale

This integration targets the Home Assistant **Platinum** quality tier. Tier
validation scripts live alongside the tests:

```bash
python tests/validate_silver_tier.py
python tests/validate_gold_tier.py
python tests/validate_platinum_tier.py
```

Bronze requirements are enforced directly by the quality-validation workflow;
there is no standalone Bronze validator.

## Releasing

Releases follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html) and
the [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) format in
[CHANGELOG.md](../CHANGELOG.md). Bump the `version` in
`custom_components/eg4_web_monitor/manifest.json`, update the changelog (move the
relevant `Unreleased` entries under the new version), and tag the release
(`vX.Y.Z`). HACS publishes the tagged release.
