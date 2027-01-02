# EG4 Web Monitor & `pylxpweb` — Version 4.0 Master Architecture & Requirements Specification

**Date:** 2027-01-01  
**Branch:** `v4` (`eg4_web_monitor` from `v3.6.0-beta.3` @ `6663874`; `pylxpweb` from `v0.12.1` @ `e1de50c`)  
**Status:** Design specification & multi-model research synthesis (pre-implementation)

This document synthesizes five independent research reports produced for the first-principles v4 redesign:

| Research Stream | Model / Role | Full Report |
|---|---|---|
| Baseline + Overlay Register Schema, Write-Guard Audit & 3.6 → 4.0 Upgrade | Codex (`gpt-6.3-astra`, `xhigh`) | [codex-v4-requirements.md](research/codex-v4-requirements.md) |
| Battery Architecture, 240-File Stale Docs Audit & First-Principles Critique | Opus 5.6 (`claude-opus-5-6`, `xhigh`) | [opus-v4-requirements.md](research/opus-v4-requirements.md) |
| Coordinator/Write Simplification, Local Parity, Catalog & Evidence Matrix | Gemini-Neon (`XHigh`) | [gemini-neon-v4-requirements.md](research/gemini-neon-v4-requirements.md) |
| OpenTelemetry (OTel) Pipeline, Config/Reconfig Overrides & Catalog Automation | Gemini-Neon (`XHigh`) | [otel-pipeline-design.md](research/otel-pipeline-design.md) |
| Unknown Registers Catalog (FC03+FC04), Firmware RE Plan, Local OTA & Server0 Packet | Opus 5.6 (`claude-opus-5-6`, `xhigh`) | [unknown-registers-and-firmware-re.md](research/unknown-registers-and-firmware-re.md) |

---

## 1. North Star & Architectural Laws

1. **Full local control at parity with cloud.** Every user-facing control and sensor available through the cloud portal has an explicit path to local register control and sensing — no permanent cloud-only crutches where hardware registers exist.
2. **Hybrid mode is strictly local-first with cloud fallback.** Across **both reads and writes**, Hybrid mode always uses the local transport first and falls back to the cloud only when the local link is down, a local read/write fails with a transport error, or the device's overlay marks a register genuinely absent locally. The only hard non-fallback exceptions are safety refusals (`WrongDeviceKindError` and explicit danger-list refusals).
3. **One baseline per device kind + minimal evidence-backed overlays.** Inverter **Input (FC04)** and **Holding (FC03/FC06)** registers share a single canonical baseline schema; **MID devices** (generic internal kind `mid` / `mid_device`, covering both **EG4 GridBOSS** and **Luxpower PowerHub**, `deviceType == 9`, `H19 == 50`) and **Batteries** each have their own independent schema. Nothing is inherited to or from a MID device.
4. **Risk class first, evidence as data — end blanket read-only over-guarding.** Keep honest evidence grades separate from runtime write permission. Reversible `ROUTINE` baseline settings inherit write access across applicable inverters unless concrete evidence shows a conflict, wrong unit, absent write handler, or danger-list hazard.
5. **Single source of truth.** Register definitions, local parameter names, portal mappings, scaling, validation bounds, and documentation derive from one executable schema in `pylxpweb` — making `pylxpweb#484`-style drift (53 registers, 16 bits) mechanically impossible.
6. **Zero-breakage upgrade from 3.6.x.** Existing Home Assistant entity `unique_id`s, `entity_id`s, device UUIDs, recorder history, and long-term statistics survive untouched, with an additive config-entry minor bump (`VERSION = 3, MINOR_VERSION = 2`) that preserves rollback to 3.6.x.
7. **Privacy-first, opt-in fleet learning.** Low-volume OpenTelemetry (OTel) + real Config/Reconfigure device overrides close the loop between real-world hardware diversity and the GitHub-hosted Versions & Device Repository.

---

## 2. Baseline + Overlay Register Architecture (Input FC04 & Holding FC03/FC06)

### 2.1 Why the current structure breaks down
- Across **248 comparable off-grid holding register locations**, **zero** addresses relocated (`FAMILIES.md`). No register difference even follows the line between `EG4_HYBRID` and `LXP` — the same `FAAB-2525` firmware runs on both.
- The actual pain is not "four separate maps" but **10+ parallel hand-maintained tables** (`registers/inverter_holding.py`, `REGISTER_TO_PARAM_KEYS`, `PARAM_KEY_TO_REGISTER`, `_NAMES_WITHOUT_DEFINITION`, `_DEFINED_WITHOUT_NAME`, `BIT_FIELD_LAYOUT`, `MULTI_BIT_FIELDS`, `constants/scaling.py`, `transports/_field_mappings.py`, and integration `control_families.py`) that disagree at **53 registers and 16 bits** (`pylxpweb#484`).
- Real divergences are compact and cluster primarily by **firmware line** (`FAAB`, `CEAA`, `CCAA`, `EAAB`, `CHAA`, `AAAA`), **type code (`H19`)**, and **grid-tied vs. off-grid capability** — across **both FC04 input and FC03/FC06 holding spaces**.

### 2.2 Canonical Device Kinds & Resolution Chain
Three independent baselines live in `pylxpweb 1.0.0`:
1. **`inverter`** — Unified FC04 Input + FC03/FC06 Holding baseline.
2. **`mid`** — Generic brand-agnostic MID baseline (UI display: **EG4 GridBOSS** or **Luxpower PowerHub** depending on brand; portal enum `POWER_HUB`, `H19 == 50`, `deviceType == 9`). Reuses 74 input and 51 holding addresses differently from inverters — never inherits from `inverter`.
3. **`battery`** — Dedicated battery schema (`pylxpweb.batteries`: inverter `B5000+` slots + direct RS485 `eg4_master` / `eg4_slave` protocols).

For any inverter, `pylxpweb` resolves a frozen `DeviceProfile` once (and rebuilds on firmware change) from general to specific:

```text
device_kind ("inverter")
  → family (EG4_HYBRID | EG4_OFFGRID | LXP | UNKNOWN)
    → type_code (H19) + model words (H0–H1)
      → firmware_line (FAAB | CEAA | CCAA | EAAB | CHAA | AAAA)
        → firmware_version (only when version-specific behavior is proven)
          → user_override (configured profile / phase / MPPT override from HA)
```

Each overlay supports exactly four declarative operations: **`replace`** (unit, scale, bounds, enum, or alternate address), **`mask` / `absent`** (register/capability not implemented on this device), **`narrow`** (tighter valid range), and **`add`** (model-specific extensions such as `H275–H280`/`H370–H375` on `FAAB-2A2B`).

### 2.3 Key Confirmed Overlays Across Both Input (FC04) & Holding (FC03/FC06) Spaces

| Space | Address(es) | Baseline | Proven Overlay / Mask | Basis |
|---|---|---|---|---|
| **Holding (FC03/06)** | `H67` / `H161` | AC Charge Stop SOC at `H67` (`H161` inert on hybrids) | `EG4_OFFGRID` (`CEAA`/`CCAA`/`CHAA`): active stop at `H161`; `H67` inactive/mirrored | `FAMILIES.md`, `#331`, `#570`, `#760` |
| **Holding** | `H177` | Max Generator Input Power in `0.1 kW` | `EG4_OFFGRID` (`CEAA`, `CHAA`): **`1 W`** (`15000` = 15 kW) | `#289`, `#760`, `#893` |
| **Holding** | `H66` | AC Charge Power in `0.1 kW` | `EG4_OFFGRID` & `LXP 3.6K`: **disputed (`%` vs `0.1 kW`, `#817`)** — read-only until unit settles | `#760`, `#767`, `#817` |
| **Holding** | `H115`, `H134` | Grid frequency limits in `0.001 Hz` | `CHAA` (SNA PRO-EU): `0.01 Hz`; `CEAA`/`CCAA`: no write handler | `FAMILIES.md`, `#760` |
| **Holding** | `H20` | PV Input Mode (`0–7`, high byte `0` on `FAAB`) | `CEAA`/`CCAA`: `0` DC source / `3` parallel 2 MPPT / `4` independent (`#815`, `#893`); `EAAB-2A2B`: high byte `0x02` (`#798`) — mask write where high byte/enum is unresolved | `#798`, `#815`, `#893` |
| **Holding** | `H233`, `H234` | Quick Charge: `H233 b0` start + `H234` minutes | `CEAA`: `H233` **absent** (rejected); `CCAA`: `H234` alone starts (`1–60`) / stops (`0`) | `#296`, `#570`, `#745` |
| **Holding** | `H21 b7` | AC Charge master enable | `EG4_OFFGRID`: stored, unused by firmware → masked absent | `#563`, `#570` |
| **Holding** | `H120 b1–3` | AC Charge type (`0–3` on hybrids) | `CEAA`/`CHAA`: 3-bit enum `0–5` (Disable, Time, Volt, SOC, Volt+Time, SOC+Time) | `#760`, `#893` |
| **Holding** | `H500–H723` vs `H606` | Weekly schedules (`FAAB-27`) | `CEAA`: `H606` is standalone `Buzzer On ExCfg Enable` — do not assume weekly block off-grid | `#893` |
| **Holding** | `H112`, `H0 b8:9`, `H11` | System type / Battery type / Reset | **Danger list:** `H112` restarts inverter even on identical value; `H0` cascades into `H99`/`H120`/`H147`/`H204`; `H11` bit differs (`b5` vs `b7`) | `#893`, `FAMILIES.md` |
| **Holding** | `H19`, `H9`, `H0–H1` | Identity & firmware parsing | Fix `pylxpweb` to keep **`H9` low byte** (6000XP `ccaa-1E1515`); recognize `H19 == 44` as `2092` with `ODM == 0` (`#728`/`#859`); support composite fingerprint `H19==0 & H0==6822 & H1==1 & fw_prefix=="AAAA"` (`#767`) | Firmware RE report, `#745`, `#767`, `#859` |
| **Input (FC04)** | `I123`, `I124–I126` | Generator power & generator energy | `CEAA` (`12000XP`): `I123` is a **1 Hz seconds counter**; `I124–I126` are **status bitfields** → mask generator power/energy off-grid | `OFFGRID_GENERATOR_REGISTERS.md`, `#544` |
| **Input (FC04)** | `I127` | Per-leg voltage / status | `CHAA-0606` (SNA PRO-EU): **1 Hz counter** — mask from device-type/leg decode | `#760` |
| **Input (FC04)** | `I131`, `I132` | L1/L2 apparent power (off-grid) | `EG4_HYBRID` (`FAAB`): directional DSP word & event counter (meaning unresolved) → mask apparent power on hybrids | `HYBRID_EPS_REGISTERS.md` |
| **Input (FC04)** | `I21`, `I22` | Legacy S/T phase voltage labels | Composite non-voltage words on both `FAAB` and `CEAA` → masked unresolved | `HYBRID_EPS_REGISTERS.md`, `OFFGRID_EPS_REGISTERS.md` |
| **Input (FC04)** | `I171–I173` | Load energy today & lifetime | `12000XP` (`CEAA`): **absent** (reads `0` with no error while portal shows real usage, `#818`) → return `None`/unavailable locally, fall back to cloud in Hybrid | `#818`, `FAMILIES.md` |
| **Input (FC04)** | `I81`, `I82`, `I98` | BMS current limits (`0.1 A` local; cloud `I98` `0.01 A`) | Normalize local + cloud scaling (`÷10` for `I81`/`I82`); verify LXP units via OTel/probe | `REGISTERS.md`, `#461` |
| **Input (FC04)** | `I19` | Power factor | Two-branch decode (`x/1000` for `x ≤ 1000`, `(1000-x)/1000` for `x > 1000`) | `REGISTERS.md` |
| **Input (FC04)** | `I153`, `I193–I194`, `I210` | AC-couple power / grid legs / QC remaining | Flagged for signedness (`I153`), 6000XP vs 12000XP (`I193`), and units (`I210`, `#824`) | `open-questions.md`, `#824` |
| **MID (FC03+FC04)** | `GB-H20`, `H194–H198`, `H224–H229`, `I18–I25`, `I50–I51`, `I84–I87` | Separate `mid` baseline | **`GB-H225` = Remote Turn On/Off (generator start — danger list!)**; **`GB-H224` = Generator SOC/Vbat Enable**; `GB-I50–I51`/`I84–I87` generator energy pending generator run verification (`#658`) | `gridboss.md`, `#658`, `#705`, Firmware RE report |

---

## 3. First-Principles Write Policy & Ending Blanket Over-Guarding

### 3.1 Root Cause Fixed on `v4`
Three interlocking instruction artifacts (`llmwiki/README.md` register-annotation ladder, `pylxpweb/docs/registers/FAMILIES.md` rule 4/6, and `eg4_web_monitor/AGENTS.md` delegation) caused agents to block **32 of 42** off-grid controls locally (`control_families.py`), remove all 35 working controls from an `LXP 3.6K` owner when `H19` read `0` (`#767`), and force users to submit 50+ manual LCD photos (`#893`) to unlock ordinary baseline registers one at a time (`#766`).

**Already updated on the `v4` branches:** `eg4_web_monitor/AGENTS.md`, `eg4_web_monitor/llmwiki/README.md`, `pylxpweb/CLAUDE.md`, `pylxpweb/docs/registers/FAMILIES.md`, and `pylxpweb/docs/registers/REGISTERS.md`.

### 3.2 v4 Runtime Policy (Risk Class → Evidence → Single Guarded Pipeline)

| Risk Class | Examples | Baseline / Expected | Proven | Disputed Unit/Enum | Refused / Refuted |
|---|---|---|---|---|---|
| **`ROUTINE`** | SOC/voltage cutoffs, charge/discharge currents, charge power, schedules, peak shaving, smart load & AC couple thresholds | **Writable** | **Writable** | Read-only (citing issue) | Masked absent |
| **`DISRUPTIVE`** | Operating mode (`H21 b9`), PV input mode (`H20`), EPS V/Hz (`H90`/`H91`), Off-Grid mode (`H110 b14`), MID generator remote start (`GB-H225`) | Opt-in / disabled by default (existing shipped ones stay enabled) | Writable (with guard / option check) | Read-only | Masked absent |
| **`INSTALLER`** | Grid code protection (`H26–H62`, `H115`/`H134`), `H0` battery type, `H11` reboot/reset, `H112` system type, `H226 b4` N-PE bond | Read-only | Read-only | Read-only | Masked absent |

### 3.3 Unified `ControlWriteEngine` (Replacing All 8 Write Shapes)
Every entity, option handler, service call, and background task routes through ONE 7-stage pipeline:
1. **Resolve** target register/bitfield, codec, bounds, and risk class from the active `DeviceProfile` (never raw register addresses in entity platforms).
2. **Pre-Flight Idempotency (`#887`)** — compare against fresh/cached value (with optional `force=True`); **mandatory** for `H112` (restarts even on unchanged write) and avoids unnecessary bus traffic.
3. **Decode Sanity & Device-Kind Guard** — verify current raw word decodes cleanly within domain (catches wrong register/unit before writing) and verify device kind (`H19 == 50` vs inverter; `WrongDeviceKindError` halts immediately with **no** cloud fallback).
4. **Route (Strictly Local-First in Hybrid)** — Local write first whenever overlay supports it and link is up; automatic cloud fallback on link-down, transport failure, or overlay `local_write: absent`.
5. **Execute Under Single Endpoint Bus Owner** — atomic read-modify-write for bitfields under the endpoint lock; priority lane preempts background multi-group polls between ~250 ms frames (cutting `#738`/`#794` 23 s–34 s write tail).
6. **Targeted Single-Register Verify** — read back only the 1–2 written register(s) (and any declared cascade registers like `H0` → `H99`/`H120`/`H147`/`H204`), eliminating full 8-frame post-write sweeps.
7. **Unified Cache Seed + Optimistic Commit + OTel Write-Delta Span** — single canonical parameter cache representation (no string/int race) + opt-in write-delta telemetry.

### 3.4 Immediate Tier-1 Local Control Unlocks Ready for v4.0
- **`CEAA` (12000XP / 15KXP — `#893`, archive reporter's raw bundle first):** AC Charge schedules (`H68–H73`), AC First schedules (`H152–H157`), Gen Charge schedules (`H256–H259`), charge/discharge currents (`H101`/`H102`), cut-off voltages (`H100`/`H169`), AC charge start/end voltages (`H158`/`H159`), system charge limits (`H227`/`H228`), Smart Load volts/PV power/enable (`H213`/`H214`/`H217`/`H179 b13`), AC Charge battery current (`H168`), PV Input Mode (`H20` modes `0`/`3`/`4`, `#815`), and local clock sync (`H12–H14`).
- **`CHAA` (SNA PRO-EU 6.5K, `H19=16390` — `#760`):** `H168` AC charge current (`1 A`) and `H161` AC charge stop SOC.
- **`AAAA-221D` (LXP 3.6K, `H19=0` — `#767`):** Restore all controls via composite fingerprint (`H19==0 & H0==6822 & H1==1 & fw_prefix=="AAAA"`), specifically proven on `H105`, `H21 b10`, `H83`, `H84–H85`.
- **`EAAB-2A2B` (LXP-LB-BR — `#859`):** `H209–H212` (Peak Shaving), `H269–H274` (Off-Grid), `H370–H375` (Smart Load), and `H160` on type-44 `FAAB-27` hybrids.
- **Evidence as data:** Store verified captures in `pylxpweb/evidence/*.toml` (with all serials masked!) checked by CI, plus a release regression gate banning silent removal of any previously working control without a recorded harm or firmware refusal.

---

## 4. Coordinator & Transport Simplification

Replace the 8-mixin `EG4DataUpdateCoordinator` (~17,273 LOC across 5 files with implicit MRO coupling) with a thin `EG4Coordinator` composing explicit, independently testable services:

| Service | Responsibility | Key 3.6.x Bugs Solved |
|---|---|---|
| `EndpointScheduler` | Sole owner of every physical `(host, port)` / serial bus; priority lanes (controls > single-reg verify > polls); inter-group yield checkpoints; 2-failure link-down hysteresis; clean stale-socket drop | `#738`, `#794`, `#790`, `pylxpweb#350` |
| `PollOrchestrator` | Sequential input-then-parameter scheduling per bus (never `gather`-ing concurrent reads on one half-duplex socket); strict `None` on missing registers (never synthetic `0`/`False`) | `#794`, `pylxpweb#474` |
| `ControlWriteEngine` | Single 7-stage write pipeline for all platforms/services/options | All 8 write shapes, `#887` |
| `DeviceIdentityResolver` | Resolves `DeviceProfile` from registers + GitHub Catalog + user overrides (`H9` low byte, `H19==44` ODM=0, `H19==0` composite fingerprint) | `#767`, `#760`, `#859`, `#612` |
| `BatteryAssociationService` | Unified battery inventory, handle/alias registry, RS485 + BMS source fusion, move tracking | `#836`, `#176`, `#574`, `pylxpweb#384` |
| `EnergyProvenanceEngine` | Daily/lifetime continuity, per-family consumption basis (`load_side` vs `balance`), local virtual parallel-group aggregation | `#659`, `#666`, `#619` |
| `ClockDisciplineService` | Drift detection + opt-in local `H12–H14` sync (when cloud DST sync absent) | `#728`, `#893` |
| `CatalogUpdateService` | Bundled + daily ETag-cached GitHub Versions & Device Catalog → real local `UpdateEntity` | Local false "up to date" |
| `TelemetryService` | Opt-in, rate-limited, scrubbed OTLP/HTTP JSON exporter | Fleet register & FW discovery |

---

## 5. Battery Population, Association & Integration Boundary

### 5.1 Unanimous 3-Model Decision: Clean Library Split + Unified HA Integration
All three independent architects (Codex, Opus 5.6, Gemini-Neon) converged on **one unified Home Assistant integration (`eg4_web_monitor`) backed by a standalone, inverter-agnostic `pylxpweb.batteries` subpackage** — **NOT** a separate HA integration:

- **Decisive Home Assistant 2026.8 constraint:** Since HA 2026.8, a device belongs to **exactly one config entry**, and identical device identifiers **no longer merge across integrations**. A separate `eg4_battery` integration therefore **cannot** enrich an inverter-discovered battery device — it would create duplicate battery devices and split entity histories.
- **Battery-only users still work seamlessly:** `pylxpweb.batteries` has zero inverter/cloud dependency, and `eg4_web_monitor` supports standalone direct-RS485 battery entries (via HA Config Subentries when attached to a station, or standalone `battery_bus` config entries for users with no EG4 inverter or cloud account) sharing `EndpointScheduler` so bus contention is prevented.

### 5.2 Decoupled Battery Identity & Source Fusion
- **Permanent opaque handle + aliases:** Each physical pack gets a stable internal handle (`pack_id`) with mutable aliases (`bms_serial`, `rs485_unit_id`, `inverter_slot`). On upgrade from 3.6.x, existing unique IDs are kept as the handle — zero entity renames or history loss.
- **Parent inverter as dynamic association (`#836`):** The parent inverter becomes a mutable association (`via_device_id` / attribute) rather than part of the pack's permanent identity. Moving a pack to another inverter moves its existing device/entities with full history intact.
- **RS485 + Inverter BMS source fusion (`#176`, `#574`):** When both inverter-reported BMS data and direct RS485 Modbus data observe the same physical pack, RS485 enriches the **same** device with 16 cell voltages, 6 temperatures, and cell-balance bitmasks (bypassing the inverter's 4-slot round-robin ceiling).
- **Two verified library bugs to fix in `pylxpweb.batteries`:**
  1. **RS485 serial sanity validation (`#574`):** In the `#574` capture, multiple slave packs returned the same garbage serial string over RS485. Reject non-unique/malformed serials and fall back cleanly to `(bus_id, unit_id)` + owner-confirmed pack matching.
  2. **Master capacity reconstruction (`pylxpweb#384`):** Use register 27's capacity consistency check to detect missing packs instead of requiring manual `topology_complete` attestation.

---

## 6. GitHub-Hosted Versions & Device Repository + Local OTA Firmware Push

### 6.1 Versions & Device Repository — **GO for v4.0**
- **Authoritative source in GitHub (`pylxpweb/catalog/`):**
  - `devices/*.yaml` — matcher rules (`type_code`, `power_rating` from `H0–H1`, `fw_prefix` from `H7–H8`, optional `H9` low byte), model names, brand display names (`EG4 GridBOSS` vs `Luxpower PowerHub`), capability masks, overlay references, and firmware channel ID.
  - `firmware/releases.yaml` — per-channel release history (`FAAB`, `CEAA`, `CCAA`, `EAAB`, `CHAA`, `IAAB`), component version bytes, release date, summary, vendor release-notes URL, availability state (`announced` / `offered` / `withdrawn`), and verified file SHA-256 digests.
- **Distribution & security boundary:**
  - CI compiles `catalog-v1.json` + `.sha256` and **bundles it in the `pylxpweb` wheel** (air-gapped baseline works with zero internet).
  - Optional daily ETag-cached fetch from GitHub via HA's injected `aiohttp` session keeps firmware notifications fresh for pure-local users.
  - **Hard security invariant:** Remote catalog fetches may update **ONLY** firmware advisories, SHA-256 digests, and read-only display/identification metadata. **Write allowlists and register write addresses ship exclusively inside signed, version-pinned `pylxpweb` releases.**
  - **Never redistribute proprietary vendor `.bin`/`.hex` binaries in GitHub.** Store metadata, checksums, and official portal/release-note references only.
- **Fixes local `update` entity bug:** Pure-local `EG4FirmwareUpdateEntity` stops falsely reporting `latest_version = installed_version` ("up to date") when unchecked — it resolves `update` / `current` / `unknown` against the catalog (`unknown-registers-and-firmware-re.md` Appendix C).

### 6.2 Local OTA Firmware Push — **NO-GO for v4.0 → Target v4.1+ (Experimental Opt-In)**
- **Breakthrough protocol progress from firmware analysis:**
  - The `0x21` init frame's "6-byte hash" is proven on both 18kPV and FlexBOSS21 captures to be a **4-byte image digest + standard 2-byte Modbus CRC-16** (`0x2F97` / `0xEC52`).
  - The `0x22` chunk header carries **length + 32-bit flash address** (reproducing the exact 462-chunk geometry of `FAAB-27xx_App`), and the 2-byte per-record check is very likely standard per-frame Modbus CRC-16 (one offline run of `ota_pcap_check.py` on `server0` settles it).
- **8 Open Safety Gates (G1–G8) blocking v4.0 release:**
  - `G1–G2`: Offline capture confirmation of per-record CRC-16 & 4-byte image digest algorithm (`ota_pcap_check.py` + `fw_meta.py` on `server0`).
  - `G3`: **Encrypted firmware images** (recent builds like `ccaa-1E1515` note encrypted firmware update support).
  - `G4`: **Local transport reachability** — proving whether local port-8000 `C2` forwarding or direct RS485 accepts FC `0x21`/`0x22` (cloud OTA runs over the dongle's outbound port-4346 tunnel).
  - `G5`: **Pre-upgrade `H21` write & final commit/reboot step** (`0x23` or final-chunk commit semantics).
  - `G6`: **Failure/interruption recovery & anti-bricking** (mid-transfer timeout, power/battery stability check, parallel-group EPS interlock from `parallel_firmware.py`).
  - `G7`: **Multi-family geometry** (ARM Cortex-M + TI C28x DSP across `FAAB`, `CEAA`, `CCAA`, `EAAB`, `IAAB`).
  - `G8`: **Bench / spare-inverter HIL verification** before exposing any flashing action to users.

---

## 7. OpenTelemetry (OTel) Fleet Pipeline & Config/Reconfig Override Pane

Full specification: [otel-pipeline-design.md](research/otel-pipeline-design.md).

### 7.1 Zero-Dependency HA Platinum Transport & Pre-Release Cohorts
- Pure-Python async **OTLP/HTTP JSON v1.3+** over HA's injected `aiohttp` session — zero new PyPI dependencies, zero C-extensions/gRPC wheels, full Platinum compliance, plus optional **self-hosted OTel Collector URL** for homelab users.
- Every resource & event carries structured pre-release cohort attributes for **both** `eg4_web_monitor` and `pylxpweb` (plus firmware):
  - `service.version` / `pylxpweb.version` (full semver)
  - `is_prerelease` (`bool`)
  - `prerelease_channel` (`"stable" | "alpha" | "beta" | "rc" | "dev"`)
  - `prerelease_number` (`int | null`, e.g., `3` for `4.0.0-beta.3`, `1` for `4.0.0-rc.1`)
- Uses canonical brand-agnostic `eg4.device.kind` (`"inverter" | "mid" | "battery_pack" | "battery_bus" | "dongle"`).

### 7.2 High-Signal, Low-Volume Event & Metric Catalog (FC04 Input + FC03 Holding)
1. **`device.fingerprint` & `device.override_applied`**: Raw `H19`, `H0–H1`, `H7–H10`, `H244–H245`, portal model vs. user-overridden model/phase/MPPT/overlay, optional user-submitted model name and opt-in serial mode.
2. **`eg4.control.write` (Trace Span)**: Pre-write FC03 raw word, target/value/transport, wire ACK / Modbus exception / `OUTCOME_UNKNOWN`, targeted FC03 readback (detecting silent reverts, clamps, high-byte artifacts, `H0`/`H67↔H161` watch-deltas), **plus post-write FC04 behavioral corroboration** (`I0`, `I4–I5`, `I10–I11`, `I24`, `I26–I27`, `I68` reboot detection, `I98`, `I210`)piggybacked on the next regular poll with zero extra bus traffic.
3. **`register.snapshot` (FC03 + FC04)**: Serial-scrubbed holding + input (`I0–I255+`, `B5000–B5121`, `MID-I*`) snapshots on startup / firmware change / override + sparse 7-day holding delta and max 2 contextual operating-state/generator-active input samples/day.
4. **`firmware.offer_observed` & `firmware.catalog_metadata_observed`**: Captures new cloud firmware offers (`checkUpdates`, `appLocalUpdate/listForAppByType`, `getUploadFileAnalyzeInfo` page-1 metadata: `lastV1`/`lastV2`, filenames, `recordId`, `crc32`, release-notes URL, processor stride — zero firmware bytes over OTel) to automatically feed the GitHub Versions & Device Repository.
5. **`register.cloud_local_diff` (Hybrid Auto-Correlation — FC04 + FC03)**: Automatically compares simultaneous Cloud API vs. local raw registers in Hybrid mode to surface cross-family unit/scale mismatches (`H66`, `H177`, `H168`, `H20`, `I81`/`I82`/`I98`, `I171–I173`, `I123–I126`, `I131–I132`, `I193–I194`, `I210`, `I153`, `MID-I50–I51`/`I84–I87`).
6. **`register.unknown_nonzero` (FC04 + FC03)**: Deduplicated alert when unmapped/unresolved registers or unknown bitfield positions go nonzero (with automatic counter suppression for `I123`/`I127`).
7. **Fleet Health & Subsystem Signals**: Endpoint bus admission-wait histograms (`#738`/`#794`), dongle peer resets by FW (`#790`), Modbus exceptions/CRC/canary failures, battery BMS protocol/topology/moves (`#574`/`#836`/`pylxpweb#384`), energy consumption formula correlation (`#659`/`#666`), clock drift (`#728`), and 3.6 → 4.0 migration outcomes.

### 7.3 Privacy, Security & Anti-Flooding Guardrails
- **Critical security catch (`infoForwardUrl` `k=` token):** Portal `infoForwardUrl` strings carry `k=<ENCRYPTED_TOKEN>` (exchangeable for a session JWT via `/login/fromThirdPlatform`). Enforced via **3-layer scrubbing**: Layer 1 strips `k=` and non-allowlisted query params; Layer 2 fail-closed drops any serialized payload matching `[?&]k=` or secret/serial patterns; Layer 3 enforces Collector-side redaction.
- **Strictly Default-OFF opt-in tiers:** Tier 0 (`off`, default) → Tier 1 (`catalog_and_health`, ≤ 64 KB raw / ~15 KB gzipped per day) → Tier 2 (`register_evidence`, ≤ 256 KB raw / ~50 KB gzipped per day), plus independent toggles for user-submitted model name and serial mode (`none` | `prefix_only` | `explicit_serial` routed to an isolated 90-day vault, never public PRs).
- **Zero HA loop impact:** Persisted SHA-256 dedup cache, per-signal token buckets, automation write-loop coalescing, bounded `deque` ring buffers, 15-min jittered async flush, exponential circuit breaker + remote `429`/`410` backpressure.

### 7.4 Real Config & Reconfigure Override Pane (Upgrading `model_selection.py`)
Evolves `model_selection.py` from "display-only" into a real **Device Profile & Override Pane** available during **both initial setup and Reconfigure/Options**:
- Override detected **inverter model/profile** (selects actual catalog overlay, not just a label), **grid phase** (`single_phase` / `split_phase` / `three_phase`), and **MPPT/PV string count** (`1–6`).
- Optional **custom nameplate model** + opt-in **serial sharing** for unrecognized units.
- Fingerprint-anchored drift detection & automatic retirement once a future catalog release natively recognizes the unit.
- Emits `device.override_applied` via opt-in OTel → feeds a human-gated GitHub Draft PR bot to update `pylxpweb/catalog/`.

---

## 8. Clean Upgrade Path from 3.6.x → 4.0

1. **Additive config-entry minor bump:** Keep `EG4ConfigFlow.VERSION = 3` and bump `MINOR_VERSION = 2` (avoiding `#767`'s HA major-version rollback lock so 4.0 beta testers can cleanly downgrade to 3.6.x). Pin `pylxpweb==1.0.0` exactly in `manifest.json` once released.
2. **Offline, idempotent normalization:** Pure migration normalizer runs in `async_migrate_entry` with **zero hardware or cloud I/O**, normalizing legacy flat hybrid/local dicts into `local_transports[]` while keeping shadow compatibility keys during the rollback window, preserving explicit `False`/`0` options and existing `model_labels`.
3. **Published entity & device ABI:** Preserve 100% of existing 3.6.x `(domain, platform, unique_id)` tuples, `entity_id`s, device UUIDs, `via_device` links, recorder history, and external statistics (`{DOMAIN}:plant_*`).
4. **Never delete-and-recreate:** `async_remove_entry` invokes `recorder.purge_entities(keep_days=0)`. All upgrades are strictly in-place. Where a physical unit genuinely changes semantics (e.g., off-grid `H66` kW → `%` once confirmed), retain the legacy entity/history, stop publishing misleading values, and surface a targeted Repair.

---

## 9. Unknown Registers, Firmware RE Plan & `server0` Corroboration Packet

- Full catalog of **69 grouped unknown/unresolved items (11 P0)** plus **all 1,704 flagged addresses** across Inverter Holding, Inverter Input, Battery Input, MID Holding, and MID Input lives in [unknown-registers-and-firmware-re.md](research/unknown-registers-and-firmware-re.md).
- **Important environment note:** No raw firmware binaries (`.bin`/`.hex`), OTA `.pcap` captures, or portal `.env` credentials exist in this sandbox, and no online `server0` sibling session is discoverable via `sys_session_list` / `sys_project_list` from this session.
- **Ready-to-run `server0` handoff packet** (`unknown-registers-and-firmware-re.md` §6 & Appendix D):
  - **`ota_pcap_check.py`** (offline, read-only): verifies the derived `0x21`/`0x22` CRC-16 + 32-bit flash address layout against the two existing OTA captures on `server0`.
  - **`fw_meta.py`** (portal-only, read-only): fetches portal `appLocalUpdate` image metadata, segment maps, SHA-256s, and tests candidate 4-byte digest algorithms (including STM32 CRC-32/MPEG-2) without touching any inverter.
  - Targeted read-only live corroboration queries for production 18kPV / FlexBOSS21 / GridBOSS / battery instances.

---

## 10. Documentation Overhaul (Completed Now + v4 Cleanup Plan)

Opus 5.6 audited all **240 tracked documentation files** across both repositories (`127 KEEP & UPDATE`, `32 CONSOLIDATE`, `25 ARCHIVE/TOMBSTONE`, `56 DELETE` — see [opus-v4-requirements.md](research/opus-v4-requirements.md) §2).

### Urgent fixes applied immediately on the `v4` branches
- **`pylxpweb` (`v4`):**
  - Removed dangerous raw register-21 write examples in `docs/USAGE_GUIDE.md` and `src/pylxpweb/devices/inverters/base.py` (which turned off normal op + EPS + AC charge locally).
  - Fixed inverted `FUNC_SET_TO_STANDBY` polarity in `docs/PARAMETER_REFERENCE.md` and `docs/api/LUXPOWER_API.md`.
  - Upgraded `.devcontainer/devcontainer.json` and `docs/COLLECT_DEVICE_DATA.md` from Python 3.12 → 3.13 + `pylxpweb>=0.11.0` + `--sanitize` (preventing install of the old 0.9.40 leaking collector).
  - Removed `--no-sanitize` from public-issue debugging instructions in `src/pylxpweb/cli/README.md`.
  - Fixed broken `README.md` control/exception examples and 10x wrong current scaling (`÷10`, not `÷100`).
  - Rewrote `CLAUDE.md` cleanly from stale v0.3.5/0.6.5 to current `0.12.1` + v4 baseline/overlay architecture.
  - Updated `docs/registers/FAMILIES.md` and `docs/registers/REGISTERS.md` with v4 baseline+overlay inheritance rules and fresh-clone `git fetch` rebuild steps.
- **`eg4_web_monitor` (`v4`):**
  - Updated `AGENTS.md` and `llmwiki/README.md` to end blanket read-only over-guarding, fix the stale Smart Port select example, remove unconditional auto-push instructions, and link `docs/v4/`.
  - Fixed `docs/CONFIGURATION.md`, `docs/DATA_MAPPING.md`, and `docs/TROUBLESHOOTING.md` (Data Validation default `False`, accurate 120 s / 30 s / 5 s poll intervals, 108 kWh spike guard).
  - Fixed 10x wrong scaling in `docs/api/README.md` (`vBus1/2`, `maxChgCurr`/`maxDischgCurr`, MidBox RMS currents → `÷10`).
  - Fixed `examples/automations/battery_management.yaml` (`3.0` kW instead of `3000` W on a 0–15 kW entity) and `examples/automations/daylight_saving_time.yaml` (`03:05` instead of nonexistent US spring-forward `02:00`).
  - Updated `README.md` (AC Couple switch supports local writes), `docs/ARCHITECTURE.md`, `docs/README.md`, and added a superseded tombstone banner to top-level `docs/reference/FIRMWARE_BINARY_ANALYSIS.md`.

### Remaining doc consolidation & deletion scheduled with v4 implementation
1. Rescue live-probe readings from `docs/reference/firmware/re/REGISTER_MAP_LIVE_PROBE.md`, repoint `scripts/firmware_re_analysis.py`, then delete the duplicate invalid `docs/reference/firmware_re/` tree.
2. Delete the 21+ obsolete Nov 2025 session logs under `docs/claude/` and consolidate `PLANT_API_DOCUMENTATION.md`, `BATTERY_CURRENT_CONTROL.md`, and `pylxpweb/docs/api/*.md` into the single OpenAPI spec (`pylxpweb/docs/luxpower-api.yaml`) + `CONFIGURATION.md`.
3. Scrub the real-looking account/plant IDs identified in `pylxpweb/docs/api/` and `docs/luxpower-api.yaml` (`opus-v4-requirements.md` §2.6 Privacy table).
4. Generate `DATA_MAPPING.md` register tables, `PROPERTY_REFERENCE.md`, and entity-ID examples directly from code/schema with CI `--check` gates.

---

## 11. Phased Delivery Roadmap & Open Maintainer Decisions

### Phased Execution Plan
| Phase | Scope | Exit Gate |
|---|---|---|
| **Phase 0 (Now / 3.6.x)** | Archive `#893` raw dumps/logs/photos (with serial masked); run `server0` packet (`ota_pcap_check.py`, `fw_meta.py`, live probes); finish doc privacy scrub | `server0` packet complete; `#767` unblocked |
| **Phase 1 (`pylxpweb 1.0.0`)** | Single executable baseline + overlay schema (FC04 + FC03/06) for `inverter` and `mid`; derived local/portal tables; unified `device.write()` + risk/evidence policy; `H9` low byte & `H19=44`/`H19=0` fixes; `pylxpweb.batteries` subpackage | Byte-for-byte decode parity on all `docs/inverters/*.json`; `#484` closed; zero control loss |
| **Phase 2 (`eg4_web_monitor 4.0`)** | Thin `EG4Coordinator` + 9 domain services; `EndpointScheduler` priority lanes; single `ControlWriteEngine` (local-first Hybrid); additive `VERSION=3, MINOR_VERSION=2` migration; decoupled battery identity + RS485 fusion; real Config/Reconfig Override Pane; GitHub Versions & Device Catalog (`UpdateEntity`); opt-in OTel pipeline | 100% 3.6.x entity/unique_id snapshot parity; rollback tested; Platinum validators & AST guards green |
| **Phase 3 (v4.0 Docs & Cleanup)** | Retire `docs/claude/` & duplicate `firmware_re/`; generate register/property docs from schema in CI; publish 4.0.0-beta.1 → rc → stable | `pytest` + `test_llmwiki_okf.py` + Platinum CI green |
| **Phase 4 (v4.1+ Experimental)** | Local OTA firmware push once gates G1–G8 (encrypted images, local transport reachability, commit/recovery, bench HIL) pass | Passing HIL flash + failure-recovery test on spare hardware |

### Decisions Needed from Maintainer Before Phase 1 Coding
1. **Archive `#893` raw bundle & scope:** Request the reporter's offered dumps/logs/photos (masking the serial in the issue body), and confirm applying `#893` across all `CEAA` 12000XP/15KXP units (recommended) vs. `ceaa-0709` only.
2. **Type-code-0 identification (`#767`):** Confirm allowing composite fingerprint `(H19==0, H0/H1, fw_prefix)` to resolve `LXP 3.6K` (`AAAA-221D`).
3. **Battery duplicate default (`#836`):** Confirm "keep current active history, offer older history via Repair" as the non-destructive default when two histories already exist.
4. **OTel Collector endpoint & default tiers:** Confirm default-OFF opt-in tiers (Tier 1 catalog/health, Tier 2 register/write-delta, independent serial/model toggles) and where the community OTel Collector will be hosted.
5. **Local OTA phasing:** Confirm shipping the GitHub Versions & Device Catalog (update notifications + verified metadata) in **v4.0** while gating actual local OTA flashing to **v4.1+** after `server0` capture checks and G1–G8 bench verification.
6. **`server0` handoff:** If you'd like me to coordinate directly with the `server0` sibling agent, share its session ID (or paste §6 of `unknown-registers-and-firmware-re.md` to it directly).
