---
type: Process
title: "Quality gates"
description: "What must pass before a commit, and what only advises."
canonical-for: lint, format, typecheck, tests, coverage, quality-scale tier validators, CI blocking vs advisory
sources:
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/704
  - resource: .github/workflows/home-assistant-validation.yml
  - resource: PR #712 (GHCR registry lookup for HACS action tags)
  - resource: https://github.com/hacs/action/blob/d556e736723344f83838d08488c983a15381059a/action.yml
  - resource: https://github.com/hacs/integration/blob/0704ffc6e790b9714c82384d8c564266434ff6f9/action/action.py
  - resource: https://github.com/hacs/integration/blob/0704ffc6e790b9714c82384d8c564266434ff6f9/custom_components/hacs/validate/manager.py
  - resource: custom_components/eg4_web_monitor/_config_flow/serial_ports.py
  - resource: docs/DEVELOPMENT.md
  - resource: tests/requirements-test.txt
  - resource: tests/mypy.ini
  - resource: prek.toml
  - resource: .github/workflows/quality-validation.yml
  - resource: tests/constraints-ha-minimum.txt
  - resource: tests/constraints-ha-latest.txt
  - resource: tests/test_ci_homeassistant_versions.py
  - resource: scripts/check_ci_dependencies.py
  - resource: tests/test_ci_summary_gates.py
verified-against:
  # Python/HA matrix and workflow inventory re-verified against this PR's base `5bceb57` (PR #711 squash merge); other sections retain this pin.
  # HACS digest and USB drift-guard additions re-verified at 17668da.
  # Constraints pins paragraph re-verified at 46a573e.
  # #704 floor, plugin migration and Hassfest statements re-verified for issue #704 on this branch; other claims retain their pins.
  eg4_web_monitor: 9f6d6e2
  hacs-action: d556e736
  hacs-integration: 0704ffc6
last-verified: 2026-11-11
---

# Quality gates

Canonical local and CI gates for eg4_web_monitor. Prefer `uv run` for agents.

## Local command set

The tool invocations are `verified-against-code` — `prek.toml` (ruff `rev`, mypy hook `entry`) and
`.github/workflows/quality-validation.yml` (jobs `bronze-code-quality`, `gold-test-coverage`,
`platinum-strict-typing`). The command *listing* below also appears in `docs/DEVELOPMENT.md`
"Quality Checks", which is prose and is cited as corroboration only.

```bash
# Lint + format (fix) — agent-preferred form
uv run ruff check custom_components/ --fix && uv run ruff format custom_components/

# Full-tree check (matches CI / docs/DEVELOPMENT.md)
uv run ruff check .
uv run ruff format --check .

# Typecheck — must pass with ZERO errors (strict config via tests/mypy.ini)
uv run mypy --config-file tests/mypy.ini custom_components/eg4_web_monitor/

# Tests
uv run pytest tests/ -x --tb=short

# Coverage
uv run pytest tests/ --cov=custom_components/eg4_web_monitor --cov-report=term-missing

# Combined helper
python tests/run_tests.py --all

# Tier validators (Silver / Gold / Platinum — no standalone Bronze script)
uv run python tests/validate_silver_tier.py
uv run python tests/validate_gold_tier.py
uv run python tests/validate_platinum_tier.py
```

**Divergence:** `docs/DEVELOPMENT.md:23-37` shows bare `ruff`/`mypy`/`pytest`, which assume the
activated venv from its own setup block (`:13-19`); `prek.toml`'s mypy hook invokes `uv run`. Both
work once the venv is provisioned; agents should prefer `uv run` because it needs no activation. The
`uv run` form is `verified-against-code` — `prek.toml:22`; the bare form is what
`docs/DEVELOPMENT.md:23-37` prints, quoted here as the text being compared, not as authority.

### Pre-commit / prek hooks

`verified-against-code` — `prek.toml:1-23`

| Hook | Behavior |
|------|----------|
| check-yaml, end-of-file-fixer, trailing-whitespace, check-added-large-files | Standard hygiene |
| ruff `--fix` + ruff-format | Rev `v0.15.5` |
| mypy | `uv run mypy --config-file tests/mypy.ini custom_components/eg4_web_monitor/` |

## Pins that must stay in lockstep

`verified-against-code` — `tests/requirements-test.txt:20-21`

| Tool | Pin | Failure mode if floated |
|------|-----|-------------------------|
| `ruff` | **0.15.5** | Unpinned CI floated to 0.16 and failed repo-wide (#482) |
| `mypy` | **2.3.0** | Pinned per #528 review; keep in sync with `quality-validation.yml` |

Sync surfaces: `tests/requirements-test.txt:20-21`, `prek.toml:13` (ruff `rev`),
`.github/workflows/quality-validation.yml` (job `platinum-strict-typing` installs `mypy==2.3.0`).

**Strict typing gate:** Platinum CI and local mypy must exit 0 with zero errors — `verified-against-code`
— `quality-validation.yml`, job `platinum-strict-typing`, steps **Verify strict typing configuration**
(asserts `tests/mypy.ini` exists, contains `strict = True`, and `py.typed` is present) and **Run mypy
type checking** (`exit 1` on type errors).

## Quality scale tiers

| Tier | How enforced | Local script |
|------|--------------|--------------|
| Bronze | Directly in `quality-validation.yml` (the `bronze-*` jobs) | None — `tests/` contains `validate_silver_tier.py`, `validate_gold_tier.py`, `validate_platinum_tier.py`, `validate_translations.py` and **no** `validate_bronze_tier.py` — `verified-against-code` — `tests/` listing; stated the same way in `docs/DEVELOPMENT.md` "Quality Scale" |
| Silver | CI job + script | `tests/validate_silver_tier.py` |
| Gold | CI job + script | `tests/validate_gold_tier.py` |
| Platinum | CI job + script | `tests/validate_platinum_tier.py` |

Tier sequencing in CI: every Silver job declares `needs: bronze-summary`, Gold `needs: silver-summary`,
Platinum `needs: gold-summary` (fail-fast across tiers) — `verified-against-code` — `quality-validation.yml`,
jobs `bronze-summary`, `silver-summary`, `gold-summary` and their dependents.

## CI workflows

`verified-against-code` — workflow `on:` blocks

| Workflow | File | Triggers | Role |
|----------|------|----------|------|
| Quality Tier Validation | `.github/workflows/quality-validation.yml` | **push → `develop` only**; PR → `main`,`develop`; `workflow_dispatch` | Bronze→Silver→Gold→Platinum |
| Home Assistant Validation | `.github/workflows/home-assistant-validation.yml` | push → `develop`; PR → `main`,`develop`; daily cron; dispatch | hassfest + HACS |
| Release | `.github/workflows/release.yml` | `release: published` | Zip + attach `eg4_web_monitor.zip` |
| Issue Log Validation | `.github/workflows/issue-log-validation.yml` | issues opened/edited; comments | Auto-close bad debug logs |
| Issue Triage | `.github/workflows/issue-triage.yml` | issues opened (+ dispatch) | Claude triage + rate limit |
| Claude Code | `.github/workflows/claude.yml` | @claude on comments/reviews (collaborators) | Interactive assist |

**Push quality gate is develop-only.** Pushing to `main` does **not** run `quality-validation.yml`;
`main` is covered only via pull request — `verified-against-code` — `quality-validation.yml`, `on:`
(`push.branches: [develop]`, `pull_request.branches: [main, develop]`, `workflow_dispatch`).

### Python and Home Assistant version matrix

This subsection is `verified-against-code` at `5e3752e` —
`quality-validation.yml` jobs `gold-test-coverage`, `platinum-strict-typing`,
`platinum-comprehensive-tests` and `platinum-validation-script`, plus
`tests/constraints-ha-{minimum,latest}.txt` and `tests/mypy.ini`.

| Jobs | Environment selection |
|------|-----------------------|
| Bronze ruff/syntax | Python 3.12 |
| Gold full-suite coverage + Platinum strict mypy | Blocking minimum/latest matrix: Python 3.14 for both |
| Auxiliary Platinum tests + tier validator | Latest constraints on Python 3.14 |

Home Assistant 2026.11.0 is the minimum for future releases.
The paired HA/official `pytest-homeassistant` pins are owned by the two constraints files; do not
copy their version numbers here. The plugin pins HA itself, so a Python upgrade
without explicit paired constraints can silently test an older HA. Both matrix
environments must pass; `fail-fast: false` lets both report failures. Mypy infers
the active interpreter's Python version instead of forcing dependency parsing
to Python 3.13. HA's aiodns pin selects the compatible pycares major version.
The constraints also pin packages that HA itself pins: `aiousbwatcher` and `serialx` from its
USB integration manifest, `aiohasupervisor` from its Hass.io integration manifest, and
`habluetooth` and `pymodbus` from its `package_constraints.txt`. The comments in the two files say
why. `test_pin_matches_ha_constraints` checks the last two against the installed HA
(`verified-against-code` at `46a573e`, `tests/test_ci_homeassistant_versions.py` ->
`test_pin_matches_ha_constraints`). For the other three, `test_usb_constraints_match_installed_home_assistant`
checks the matching installed-HA leg offline and skips the other leg with its
version mismatch in the reason (`verified-against-code` at `46a573e`,
`tests/test_ci_homeassistant_versions.py` ->
`test_usb_constraints_match_installed_home_assistant`).
The guard also asserts that the installed HA matches one constraints leg, so the
USB comparison cannot skip on both legs (`verified-against-code` at `17668da`,
`tests/test_ci_homeassistant_versions.py` ->
`test_installed_homeassistant_matches_a_constraints_leg`).

## Blocking vs advisory (quality-validation.yml)

**Required summaries fail closed** (`verified-against-code` at `d320f5d` — the
four tier-summary jobs and `scripts/check_ci_dependencies.py`): they run with
`always()` and fail unless every dependency reports `success`. Failure, skipped,
cancelled and missing results all block them. Previously an upstream failure
skipped the summaries, which GitHub accepted as satisfying required checks.
`tests/test_ci_summary_gates.py` locks both the policy and workflow wiring.

**Modern-HA test fixtures** (`verified-against-code` at `c94b18c` and `d320f5d`):
`tests/ha_registry.py` scopes device lookup and parent links to their config
entry, retaining the older registry API only where required. Static-data tests
use explicit offline Modbus connection failures rather than attempting fixture
IPs. `test_raw_snapshot.py` restores the negative wall-clock patch before HA
teardown. Socket blocking and lingering-task/timer checks are not relaxed.

### Blocking (job fails / `exit 1`)

Majority of Bronze/Silver/Gold/Platinum steps, including:

- Ruff lint + format check (`bronze-code-quality`)
- Bandit (`bronze-security-scan`)
- `pytest` with coverage in `gold-test-coverage` (ignores `tests/test_plant_api.py`)
- Strict mypy in `platinum-strict-typing`
- Tier scripts: `validate_silver_tier.py`, `validate_gold_tier.py`, `validate_platinum_tier.py`
- Translation completeness via `tests/validate_translations.py`

### Advisory / soft (warn only)

These four look like gates and are not. A green run does **not** mean they passed.

`verified-against-code` — `.github/workflows/quality-validation.yml`, by job and step name:

| Job | Step | Why it is advisory |
|-----|------|--------------------|
| `bronze-entity-naming` | **Check has_entity_name** | Loops the five platform files and `echo`s `⚠️  $file may not use has_entity_name = True`; the branch has no `exit 1`, so the job succeeds either way |
| `silver-entity-availability` | **Check entity availability** | Sets `found=1` on the first file containing `def available` and `break`s; if none match it `echo`s `⚠️  Entity availability property not found` and still exits 0. One match across all platforms satisfies it |
| `platinum-comprehensive-tests` | **(test invocations)** | `pytest tests/test_api_client.py … \|\| echo "⚠️  API client tests failed (non-blocking)"` and the same pattern for `tests/test_coordinator_platinum.py` — the `\|\|` swallows a non-zero exit |
| `gold-test-coverage` | **(codecov upload)** | `codecov/codecov-action` with `fail_ci_if_error: false` — upload failure never fails the job |

## Agent pre-PR gate (integration)

```bash
cd eg4_web_monitor/   # repo root
uv run ruff check . --fix && uv run ruff format .
uv run mypy --config-file tests/mypy.ini custom_components/eg4_web_monitor/
uv run pytest tests/ -x --tb=short
uv run python tests/validate_silver_tier.py
uv run python tests/validate_gold_tier.py
uv run python tests/validate_platinum_tier.py
```

**Never cite a written test count.** The suite total has been copied into prose repeatedly and every
copy rots within a release or two — docs and release notes have disagreed by a factor of three. No
document is authoritative for it, including this one. Collect it:

```bash
uv run pytest tests/ --collect-only -q | tail -1
```

## Hassfest after the HA core dependency transition (#704)

The validation workflow uses the official moving
`ghcr.io/home-assistant/hassfest:latest` image with a read-only workspace mount,
on pull requests, daily schedule and manual dispatch. The separate weekly canary
is redundant and has been removed. `verified-against-code`
(`.github/workflows/home-assistant-validation.yml` -> `hassfest`, issue #704).

Home Assistant 2026.11.0 supplies `pyserial==3.5`; the integration no longer
lists it in its manifest, as current Hassfest rejects custom requirements
already supplied by core. Serial discovery continues through HA's USB API.
`verified-against-code` (HA 2026.11.0 `requirements.txt`;
`custom_components/eg4_web_monitor/manifest.json` -> `requirements`;
`_config_flow/serial_ports.py` -> `list_serial_ports`, issue #704).

The HACS job uses the `ghcr.io/hacs/action:main` index digest from 2026-10-30;
the `22.5.0` tag returned 404 (`asserted-unverified`, PR #712). The workflow sets
`comment: false` to match `action.yml` -> `inputs.comment`
(`verified-against-code` — `hacs-action`, `action.yml` -> `inputs.comment`). In
the pinned image source, module-level assignments in `action/action.py` read
`INPUT_GITHUB_TOKEN`, `INPUT_REPOSITORY`, and `INPUT_CATEGORY`; `preflight` reads
the event data via `get_event_data` (`verified-against-code` — `hacs-integration`,
`action/action.py` -> module-level assignments, `preflight`, `get_event_data`).
`ValidationManager.async_run_repository_checks` in
`custom_components/hacs/validate/manager.py` reads `INPUT_IGNORE`
(`verified-against-code` — `hacs-integration`,
`custom_components/hacs/validate/manager.py` ->
`ValidationManager.async_run_repository_checks`). The pinned image has no
commenting path and neither source reads `INPUT_COMMENT`
(`verified-against-code` — `hacs-integration`, `action/action.py` -> `preflight`,
`custom_components/hacs/validate/manager.py` ->
`ValidationManager.async_run_repository_checks`). The workflow passes the token
for API reads; its `contents: read` permission cannot post comments
(`verified-against-code` — `eg4_web_monitor`,
`.github/workflows/home-assistant-validation.yml` -> `hacs-validation`).
