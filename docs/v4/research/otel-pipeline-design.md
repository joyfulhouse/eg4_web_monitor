# EG4 Web Monitor & `pylxpweb` v4.0 — OpenTelemetry (OTel) Pipeline & Fleet Evidence Architecture

**Author:** OTel Pipeline & Fleet Evidence Architect (v4 Research Track)  
**Date:** 2027-01-01  
**Baseline Audited:** `eg4_web_monitor` branch `v4` (`v3.6.0-beta.3`), `pylxpweb` branch `v4` (`0.12.1`), `docs/v4/research/gemini-neon-v4-requirements.md`, `device_sample.py`, `model_selection.py`, `diagnostics.py`, `evidence.py`, `raw_snapshot.py`, `endpoint_bus.py`, `energy_provenance.py`, `energy_evidence.py`, `consumption_continuity.py`, `clock_discipline.py`, `battery_bus.py`, `battery_moves.py`, `cloud_requests.py`, `update.py`, `scripts/download_inverter_firmware.py`, `scripts/download_dongle_firmware.py`, `pylxpweb/endpoints/firmware.py`, `pylxpweb/models.py`, and `pylxpweb/docs/gridboss-firmware-addendum.yaml`.

---

## 1. Executive Summary & Architectural Laws

Today, discovering hardware quirks across EG4 and Luxpower inverters relies on slow, manual GitHub issue round-trips: owners open a bug (`#659`, `#738`, `#760`, `#767`, `#790`, `#794`, `#798`, `#817`, `#859`, `#893`), download diagnostics, capture before/after register dumps by hand, or click a prefilled GitHub issue link (`device_sample.py`). Meanwhile, pure-local installations cannot discover new firmware releases unless the GitHub Catalog is manually updated by maintainers who happen to own that specific inverter family.

Version 4.0 introduces an **opt-in, low-volume, privacy-first OpenTelemetry (OTel) Pipeline** integrated directly into the v4 composable service architecture (`EG4Coordinator`, `ControlWriteEngine`, `EndpointScheduler`, `DeviceIdentityResolver`, `FirmwareService`, `ClockDisciplineService`, `BatteryAssociationService`, and `SnapshotAssembler`) and backed by a **upgraded Device Profile & Override Pane** in initial setup and reconfigure.

### Six Non-Negotiable Engineering Laws

1. **Strictly Opt-In (Default OFF):** Zero OTel buffers allocated on hot paths, zero background export tasks started, and zero bytes leave Home Assistant until the user explicitly selects a consent tier (or configures their own local homelab OTel collector).
2. **Event-Driven & Delta-First (Anti-Flooding by Construction):** Never stream periodic telemetry polls (`5 s` runtime loops). Export only **state transitions**, **before/after control write deltas**, **rare sampled register snapshots**, **cloud-vs-local discrepancy proofs**, **cloud firmware release discoveries**, and **aggregated low-cardinality health histograms** — strictly capped at **≤ 15 KB/day compressed (Tier 1)** or **≤ 50 KB/day compressed (Tier 2)** per installation.
3. **Zero C-Extension / Synchronous-SDK Bloat (HA Platinum Native):** Speak standard **OTLP/HTTP JSON (`v1.3+`)** directly over Home Assistant's injected `aiohttp` `ClientSession` (`async_get_clientsession(hass)`). Avoids `grpcio`, `protobuf` C-extensions, and `opentelemetry-sdk`'s synchronous `requests` background threads, preserving HA Platinum `async-dependency`, `inject-websession`, and `strict-typing` (`mypy --strict`) across HAOS ARM64/x86, Alpine/musl, and Docker.
4. **Scrubbed-by-Construction (3-Layer Defense-in-Depth):** Reuse and harden `diagnostics.py`, `evidence.py::scrub_register_words`, and `device_sample.py` sanitizers so credentials, IPs, plant names, WiFi SSIDs, **`infoForwardUrl` `k=` JWT-exchange tokens**, and raw register ASCII serials can **never** leak — backed by a pre-export serialized-payload regex gate and a server-side OTel Collector `redaction` processor.
5. **User Overrides Upgrade Real Capabilities Safely:** Upgrade `model_selection.py` from "display-only on unmapped H19" into a full **Device Profile & Override Pane** (in both initial setup and reconfigure) supporting real model, phase, MPPT count, and read-only register overlay overrides — while keeping unproven local writes strictly gated behind explicit confirmation.
6. **Closed-Loop Human-in-the-Loop Catalog Automation:** Fleet OTel events feed an OTel Collector pipeline that aggregates multi-installation quorum evidence into **draft GitHub PRs** against `pylxpweb/catalog/` (`devices/*.yaml`, `firmware/releases.yaml`) and automated evidence reports on open hardware issues — **never auto-merging** and **never widening remote `WritePolicy`** without maintainer review and CI Evidence-Ladder checks.

---

## 2. End-to-End Architecture & OTel Transport Stack

### 2.1 System Architecture

```mermaid
flowchart TD
    subgraph HA["Home Assistant: eg4_web_monitor v4"]
        CFG["Config and Reconfigure: Device Profile Override Pane"]
        CWE["ControlWriteEngine: Before/After Write Spans"]
        SCHED["EndpointScheduler and CloudRequestLimiter"]
        IDENT["DeviceIdentityResolver and Hybrid Correlator"]
        FW["FirmwareService: checkUpdates and appLocalUpdate"]
        ENG["SnapshotAssembler, Clock, BatteryAssociation, Migration"]

        subgraph PIPE["TelemetryPipeline (In-Process, Non-Blocking)"]
            GATE["Consent Tier Gate (Tier 0/1/2 + User Opt-Ins)"]
            DEDUP["State-Change Dedup and Token Buckets"]
            SCRUB1["Layer 1: Allowlist Builder + scrub_register_words + Token Strip"]
            RING["Bounded Ring Buffers (256 spans, 256 logs, 64 metrics)"]
            SCRUB2["Layer 2: Serialized JSON PII/Secret Safety Net"]
            EXP["OtlpHttpJsonExporter (HA aiohttp + gzip + Circuit Breaker)"]
        end
    end

    HOMELAB["Optional Self-Hosted OTel Collector (User Homelab: Grafana/Jaeger/Prom)"]

    subgraph BACKEND["Maintainer Fleet Evidence Backend"]
        EDGE["Edge TLS + Per-IP Rate Limit (64 KB Max Body + Kill-Switch Headers)"]
        OTEL["OTel Collector Contrib (otlphttp -> memory_limiter -> redaction -> transform -> batch)"]
        METRICS["VictoriaMetrics / Prometheus (Fleet Health and Beta/RC/Stable Dashboards)"]
        EVID["ClickHouse / DuckDB+R2 (Anonymized Traces and Evidence Events)"]
        VAULT["Isolated Encrypted Vault (Explicit Opt-In Serials, 90d TTL)"]
        BOT["Scheduled Evidence and Catalog Bot (K-of-N Quorum + findAllTypeInfo)"]
        GH["GitHub: pylxpweb/catalog/ (Draft PRs + Issue Evidence Tables)"]
    end

    CFG --> GATE
    CWE --> GATE
    SCHED --> GATE
    IDENT --> GATE
    FW --> GATE
    ENG --> GATE

    GATE --> DEDUP --> SCRUB1 --> RING --> SCRUB2 --> EXP
    EXP -- "Custom OTLP/HTTP Endpoint" --> HOMELAB
    EXP -- "HTTPS POST /v1/{traces,logs,metrics}" --> EDGE
    EDGE --> OTEL
    OTEL --> METRICS
    OTEL --> EVID
    OTEL -- "Only if eg4.serial.explicit=true" --> VAULT
    EVID --> BOT
    BOT -- "Draft PRs (Human Review Gate)" --> GH
```

### 2.2 OTel Export Stack Evaluation (HA Platinum & HACS Compliance)

Home Assistant integrations run inside a single `asyncio` event loop on constrained ARM64/Alpine Linux (HAOS) appliances, and `eg4_web_monitor` maintains **Platinum quality scale** (`manifest.json`: `quality_scale: "platinum"`, `requirements: ["pylxpweb==...", "pymodbus>=3.6.0"]`, `inject-websession`, `async-dependency`, `strict-typing`).

| Criterion | **Option A (Recommended): Zero-Dependency Async OTLP/HTTP JSON Exporter** | Option B: `opentelemetry-sdk` + `opentelemetry-exporter-otlp-proto-http` | Option C: `opentelemetry-exporter-otlp-proto-grpc` |
|---|---|---|---|
| **Wire Standard Interoperability** | **100% standard OTLP/HTTP JSON v1.3+** (`/v1/traces`, `/v1/logs`, `/v1/metrics` with `Content-Type: application/json`, `Content-Encoding: gzip`). Accepted natively by OTel Collector, Grafana Alloy, Tempo, VictoriaMetrics, Jaeger, Datadog, Honeycomb. | Standard OTLP/HTTP Protobuf. | Standard OTLP/gRPC. |
| **Added PyPI Dependencies** | **Zero** (uses Python stdlib `json`, `gzip`, `secrets`, `hmac`, `hashlib` + HA's injected `aiohttp`). | **10+ packages:** `opentelemetry-api`, `opentelemetry-sdk`, `opentelemetry-proto`, `opentelemetry-semantic-conventions`, `protobuf`, `requests`, `urllib3`, `charset-normalizer`, `googleapis-common-protos`, `importlib-metadata`. | **12+ packages including `grpcio` C++/BoringSSL wheels** (~40 MB+, notorious musl/ARMv7 build failures on HAOS/Raspberry Pi!). |
| **HA Platinum `inject-websession` & `async-dependency`** | **Fully compliant.** Reuses `async_get_clientsession(hass)` asynchronously; zero blocking calls or extra daemon threads. | **Violates both:** `OTLPSpanExporter` spawns synchronous `requests.Session` calls inside `BatchSpanProcessor` background threads, bypassing HA's SSL context, proxy settings, and websession lifecycle. | **Violates both:** spawns native C++ gRPC threads with custom DNS/TLS stack outside HA lifecycle. |
| **Dependency Conflict Risk in HA Core** | **Zero.** Cannot clash with HA Core or other HACS integrations pinning different `protobuf` or `opentelemetry-api` versions. | **High:** `protobuf` and `opentelemetry-api` major/minor version pins frequently break HACS installs across HA releases. | **Severe:** `grpcio` ABI / OpenSSL conflicts. |
| **Payload Size & CPU Overhead** | Tiny (~1–4 KB gzipped JSON per 15-min flush; < 0.2 ms JSON encode on RPi4). | Higher memory footprint (~15–25 MB RSS for SDK + protobuf descriptors + worker threads). | Very high (~40–80 MB RSS). |
| **Testing & Inspection** | Trivially unit-testable with `aioresponses`; supports built-in **"Preview Last OTLP Batch"** directly in HA Diagnostics/Options so users can inspect every byte! | Complex SDK provider global singleton state makes pytest isolation fragile. | Hard to mock in unit tests. |

**Decision:** Implement **Option A** as a clean, strictly typed module (`custom_components/eg4_web_monitor/telemetry/` with protocol-neutral event dataclasses in `pylxpweb.telemetry`), speaking canonical **OTLP/HTTP JSON v1.3+** (`resourceSpans`, `resourceLogs`, `resourceMetrics`).

#### Homelab / Power-User Self-Hosted Support
Because Option A speaks unmodified OTLP/HTTP JSON, power users can point the integration at **their own local OTel Collector** (e.g., `http://192.168.1.50:4318`, Grafana Alloy, Jaeger, or Prometheus OTLP endpoint) with optional custom headers (`Authorization: Bearer ...` stored encrypted in HA config entry options and **never** logged) — either **instead of** or **in addition to** the maintainer fleet collector! This gives homelab users rich local Prometheus/Grafana observability into `#738`/`#794` bus wait times and `#790` dongle resets even if they keep community sharing OFF.

### 2.3 Canonical OTel Resource Attributes & Pre-Release Cohort Tracking

Every exported `resource.attributes` block contains **strictly low-cardinality, non-identifying metadata**, including first-class **pre-release cohort tracking** for BOTH `eg4_web_monitor` and `pylxpweb`. Because the project ships frequent `alpha`, `beta`, and `rc` builds (e.g., `v4.0.0-beta.3`, `v4.0.0-rc.1`, `pylxpweb 1.0.0b4`), explicit parsed pre-release fields allow instant filtering and side-by-side regression comparison across `beta` / `rc` / `stable` cohorts without fragile regex parsing in PromQL or SQL.

| Attribute Key | Type | Example | Notes / Privacy & Parsing Rule |
|---|---|---|---|
| `service.name` | `string` | `"eg4_web_monitor"` | Constant |
| `service.version` | `string` | `"4.0.0-beta.3"` | Full integration version string from `manifest.json` |
| `service.is_prerelease` | `bool` | `true` | `false` iff `prerelease_channel == "stable"` |
| `service.prerelease_channel` | `string` | `"beta"` | Closed enum: `"stable"` \| `"alpha"` \| `"beta"` \| `"rc"` \| `"dev"` |
| `service.prerelease_number` | `int \| null` | `3` | Pre-release ordinal (`3` for `4.0.0-beta.3`, `1` for `4.0.0-rc.1`, `null` for `stable`) |
| `pylxpweb.version` | `string` | `"1.0.0b4"` | Full installed `pylxpweb` version string |
| `pylxpweb.is_prerelease` | `bool` | `true` | Parsed via PEP 440 / SemVer rules below |
| `pylxpweb.prerelease_channel` | `string` | `"beta"` | Closed enum: `"stable"` \| `"alpha"` \| `"beta"` \| `"rc"` \| `"dev"` |
| `pylxpweb.prerelease_number` | `int \| null` | `4` | Pre-release ordinal (`4` for `1.0.0b4`, `null` for `stable`) |
| `ha.version` | `string` | `"2026.11.2"` | Major.minor.patch (plus HA beta/dev suffix if any; no OS hostname/IP) |
| `ha.is_prerelease` | `bool` | `false` | Helps isolate HA beta regressions from integration regressions |
| `eg4.install_id` | `string` | `"8f4a..."` (UUIDv4) | Random UUID generated once upon opt-in, stored in `.storage/eg4_web_monitor_telemetry.json`; **user-rotatable & erasable** |
| `eg4.telemetry.tier` | `string` | `"tier1"` \| `"tier2"` | Active consent tier |
| `eg4.telemetry.schema_version` | `int` | `1` | OTel attribute schema version |
| `eg4.connection_mode` | `string` | `"local"` \| `"hybrid"` \| `"http"` \| `"battery_bus"` | Normalized connection type |
| `eg4.catalog.version` | `string` | `"2027.01.01-a1b2c3"` | Active bundled/synced catalog digest |
| `eg4.device_count` | `int` | `3` | Count of physical devices on entry |

#### Deterministic Pre-Release Version Parser (Shared Across Integration, Library & Firmware)
Normalize both SemVer (`manifest.json`: `4.0.0-beta.3`, `4.0.0-rc.1`, `4.0.0-alpha.2`, `4.0.0-dev.5`) and PEP 440 (`pylxpweb`: `1.0.0a2`, `1.0.0b4`, `1.0.0rc1`, `1.0.0.dev3`) into one canonical `ReleaseVersionInfo(version, is_prerelease, prerelease_channel, prerelease_number)` tuple:

| Input Version String | `is_prerelease` | `prerelease_channel` | `prerelease_number` |
|---|---:|---|---:|
| `"4.0.0"` / `"1.0.0"` | `false` | `"stable"` | `null` |
| `"4.0.0-alpha.2"` / `"1.0.0a2"` | `true` | `"alpha"` | `2` |
| `"4.0.0-beta.3"` / `"1.0.0b3"` | `true` | `"beta"` | `3` |
| `"4.0.0-rc.1"` / `"1.0.0rc1"` | `true` | `"rc"` | `1` |
| `"4.0.0-dev.5"` / `"1.0.0.dev5"` / local git checkout | `true` | `"dev"` | `5` (or `null`) |

**Firmware Pre-Release Tracking (`eg4.fw.is_prerelease`, `eg4.fw.prerelease_channel`, `eg4.fw.prerelease_number`):**
On `device.fingerprint`, `firmware.offer_observed`, and `firmware.catalog_metadata_observed` events, also emit firmware release-stage attributes whenever inferable from the catalog or vendor filename (e.g., vendor test/beta builds tagged `beta`/`test`/`rc` in `fileName` or marked `channel: beta` in `catalog/firmware/releases.yaml`, defaulting to `is_prerelease: false, prerelease_channel: "stable", prerelease_number: null` for standard GA builds, or `prerelease_channel: "unknown"` when uncatalogued and ambiguous).

#### Brand-Agnostic Canonical Device Kind (`eg4.device.kind`)
EG4 hardware shares its architecture and wire protocol with OEM Luxpower equivalents — notably **EG4 GridBOSS** is the Luxpower **Power Hub / MIDBox** (`POWER_HUB` in portal firmware enum, API `deviceType=9`, `H19=50`, `MIDDevice` in `pylxpweb`). Therefore, OTel schemas **never hardcode EG4-only brand names** in `eg4.device.kind`:

| Canonical `eg4.device.kind` | Hardware Covered (Brand-Agnostic) | Portal / Wire Mapping |
|---|---|---|
| `"inverter"` | Hybrid, off-grid, and LXP inverters (EG4 18kPV/12kPV/FlexBOSS/12000XP/6000XP, Luxpower LXP-EU/LB/LV/SNA/GEN) | `deviceType=6`, `H19 != 50` |
| `"mid"` | **MID / Power Hub** interconnect devices (EG4 GridBOSS, Luxpower Power Hub / MIDBox) | `deviceType=9`, portal `POWER_HUB`, `H19=50` |
| `"battery_pack"` | Individual BMS battery module (inverter-reported or direct RS485) | `B5002+30n` or direct RS485 unit |
| `"battery_bus"` | Dedicated direct RS485 battery bridge entry (`battery_bus.py`) | `BatteryModbusTransport` |
| `"dongle"` | Wi-Fi / WLAN / Ethernet communication dongle | `DONGLE_E_WIFI_DONGLE` / `ESP_WIFI` |

OEM brand differentiation (e.g., `"EG4"` vs `"DEFAULT"`/Luxpower) is recorded orthogonally in `eg4.portal.brand_platform` / `eg4.fw.platform` and `eg4.portal.model_text`, keeping all cross-brand schema queries, dashboards, and catalog lookups cleanly unified.

**Explicitly OMITTED from Resource Attributes:** `host.name`, `host.ip`, `os.hostname`, `plant_id`, `plant_name`, `time_zone` city name (use coarse DST-observing boolean only in clock signals), HA instance URL, or raw device serials.

---

## 3. High-Value Signal Catalog

### 3.1 Signal Overview Matrix

| # | Signal Name | OTel Signal | Min Tier | Trigger / Cadence | Dedup Key | Primary Maintainer Value |
|---|---|---|---|---|---|---|
| **1** | `device.fingerprint` | Log Event | Tier 1 | Startup + identity/FW change + 7d heartbeat | `(device_id, h19, hold_model, fw_raw, portal_model)` | Auto-discover new H19 codes, `HOLD_MODEL` ratings, firmware builds & portal mappings |
| **2** | `device.override_applied` | Log Event | Tier 1 | User saves/edits/retires override in setup/reconfig | `(device_id, override_hash)` | Crowdsource verified model/phase/MPPT/overlay mappings for unknown/ambiguous devices |
| **3** | `eg4.control.write` | **Trace Span** (+ Event) | Tier 2 | Every control write (with burst cap) | Token bucket (max 30/hr) | Capture pre-write raw word, wire outcome, FC03 post-write readback, cascade/revert side effects, **and optional FC04 physical behavioral corroboration** |
| **4** | `register.snapshot` | Log Event | Tier 2 | **Holding (FC03):** startup/FW/override/7d delta. **Input (FC04 `I0-255+`, `B5000+`, `MID-I*`):** startup/FW/override + 1–2 contextual samples/day | `(device_id, space, content_sha256_or_state_bucket)` | Capture complete serial-scrubbed raw **both FC04 input and FC03 holding** register maps across fleet firmware builds |
| **5** | `firmware.offer_observed` | Log Event | Tier 1 | Cloud `checkUpdates` detects offer or new `fwCode` | `(device_type, standard, v1, v2, lastV1, lastV2)` | Automatically discover new official firmware filenames, steps, & sanitized release URLs |
| **6** | `firmware.catalog_metadata_observed` | Log Event | Tier 1 | Optional `appLocalUpdate` / `findAllTypeInfo` probe | `(portal_device_type, record_id, crc32)` | Capture `recordId`, `fileName`, `crc32`, processor stride & changelog entries for GitHub Catalog |
| **7** | `register.cloud_local_diff` | Log Event | Tier 2 | HYBRID mode **FC04 input + FC03 holding** correlation (1/day or on diff change) | `(device_id, fw_raw, space, register, diff_class)` | Automatically solve input & holding scale/semantic bugs (`I81/82/98`, `I171-173`, `I123-126`, `I131-132`, `I193-194`, `I210`, `I153`, `H66`, `H177`, `H168`, `H20`) |
| **8** | `register.unknown_nonzero` | Log Event | Tier 2 | Unmapped **FC04 input (`I13/14/21/22/72-75/124-126/131-132/233+`, `MID-I50-51/84-87`)** or **FC03 holding** register/bitfield goes nonzero or changes | `(device_id, fw_raw, space, addr, bitmask)` | Discover unmapped inputs, counters, MID gen-energy slots, and schedules (`H370-H375`, `H606`, `H220-223`, `I127`, `MID-I50-51/84-87`) |
| **9** | `eg4.bus.*` & `eg4.transport.*` | **Metrics** | Tier 1 | Aggregated every 15 min flush | Low-cardinality metric dimensions | Track `#738`/`#794` bus wait p95, `#790` dongle resets by FW, CRC/canary errors, `apiBlocked` |
| **10** | `battery.topology` & `battery.move_detected` | Log Event + Metric | Tier 1 | Startup + protocol/count change + move confirmed | `(entry_anon, protocol_set, pack_count)` | Track BMS protocol coverage (`#574`), >4-pack rotation drops (`#258`), `pylxpweb#384`, `#836` |
| **11** | `energy.consumption_correlation` & `energy.daily_guard_event` | Log Event + Metric | Tier 2 (corr) / Tier 1 (guard) | Daily EOD summary (HYBRID) + dip-guard transition | `(device_id, date_bucket)` / guard phase | Solve `#659` (`BASIS_LOAD_SIDE` vs `BASIS_BALANCE` on 6000XP/SNA PRO-EU/LXP) & `#666` |
| **12** | `clock.drift_summary` | Log Event + Metric | Tier 1 | Daily summary + Phase 1 write verification | `(device_id, bucket, drift_ppm_band)` | Validate `#728` drift models, RTT bounds, and `#893` H12-H14 local write readiness |
| **13** | `migration.completed` | Log Event | Tier 1 | One-shot on `async_migrate_entry` (`v1/2/3 -> v4`) | `(install_id, from_ver, to_ver)` | Monitor 3.6 → 4.0 upgrade reliability & catch schema/battery migration regressions fast |
| **14** | `schema.overlay_mismatch` | Log Event | Tier 1 | Profile unknown, override conflict, or out-of-bounds value | `(device_id, fw_raw, mismatch_kind, reg)` | Catch overlay bound bugs (e.g., `H101 > 140`, `H66 > 100`) & new firmware variants early |

---

### 3.2 Core Maintainer-Requested Signals (Detailed Schemas)

#### Signal 1: `device.fingerprint` (Log Event — Tier 1)
Emitted once per device after initial complete read (`parameters_complete == True` or cloud `InverterInfo` ready), whenever `H19` / `H0-H1` / `H7-H10` / `firmware_version` changes, and at most once every 7 days as a catalog liveness heartbeat.

**Replaces & automates:** Manual `device_sample.py` GitHub issue submissions while keeping `device_sample.py` as an offline fallback for Tier-0 users.

```json
{
  "event.name": "eg4.device.fingerprint",
  "severityText": "INFO",
  "attributes": {
    "eg4.device.anon_id": "dev_9c3f1a7b2e04",
    "eg4.device.kind": "inverter",
    "eg4.transport.primary": "modbus_tcp",
    "eg4.transport.has_cloud": true,

    "eg4.hw.h19_type_code": 16390,
    "eg4.hw.hold_model_hex": "0x00090AE1",
    "eg4.hw.hold_model_word0": 2785,
    "eg4.hw.hold_model_word1": 9,
    "eg4.hw.power_rating_code": 7,
    "eg4.hw.h244_h245_hw_rev": "0x00010002",
    "eg4.hw.fw_decoded": "CHAA-0606",
    "eg4.hw.fw_raw_h7_h10": [17224, 16705, 1536, 262],
    "eg4.fw.is_prerelease": false,
    "eg4.fw.prerelease_channel": "stable",
    "eg4.fw.prerelease_number": null,
    "eg4.hw.parallel_i113": 0,

    "eg4.portal.device_type": 6,
    "eg4.portal.sub_device_type": 0,
    "eg4.portal.dtc": 16390,
    "eg4.portal.phase": 1,
    "eg4.portal.power_rating": 7,
    "eg4.portal.volt_class": 1,
    "eg4.portal.machine_type": 3,
    "eg4.portal.hardware_version": 2,
    "eg4.portal.odm": 0,
    "eg4.portal.protocol_version": 2,
    "eg4.portal.allow_export": false,
    "eg4.portal.model_text": "SNA PRO-EU 6.5K",
    "eg4.portal.model_text_app": "SNA PRO-EU",
    "eg4.portal.fw_code": "CHAA-0606",

    "eg4.resolved.family": "SNA_PRO_EU",
    "eg4.resolved.profile_id": "sna_pro_eu_chaa_0606",
    "eg4.resolved.grid_type": "single_phase",
    "eg4.resolved.pv_string_count": 2,
    "eg4.resolved.match_source": "catalog_fingerprint",

    "eg4.user.submitted_model": null,
    "eg4.serial.mode": "none",
    "eg4.serial.pattern": null
  }
}
```

**Notes on Optional User-Submitted Fields (Explicit Opt-In Only):**
- `eg4.user.submitted_model`: Populated **only** when the user explicitly enters their physical nameplate model in the override/submission pane AND checks the submission toggle. Validated through `device_sample.py`'s strict anti-PII filter (`_MODEL_NAME`, `_MAX_MODEL_DIGITS <= 6`, no `_HOST`, no known local serial/plant-name substring).
- `eg4.serial.mode`:
  - `"none"` (default): `eg4.serial.pattern` is omitted.
  - `"prefix_only"` (explicit opt-in): sends ONLY non-identifying batch/product pattern (e.g., first 2 chars + positions 4–5 product code like `"45**0T****"`, matching `LXP-LB-BR` `xxxx0Txxxx` hardware batch discovery while collapsing uniqueness across thousands of units).
  - `"explicit_serial"` (separate explicit opt-in with warning): sets `eg4.serial.explicit = true` and places the user-submitted serial into a dedicated attribute routed by the OTel Collector into the restricted 90-day maintainer vault (never joined into public analytics or PR generators).

---

#### Signal 2: `device.override_applied` (Log Event — Tier 1)
Emitted whenever a user configures, modifies, or resets a device override in the v4 Initial Setup or Reconfigure/Options Device Profile Override Pane (see §6).

```json
{
  "event.name": "eg4.device.override_applied",
  "severityText": "INFO",
  "attributes": {
    "eg4.device.anon_id": "dev_9c3f1a7b2e04",
    "eg4.override.action": "saved",
    "eg4.override.flow_source": "reconfigure",
    "eg4.hw.h19_type_code": 44,
    "eg4.hw.hold_model_hex": "0x00099A85",
    "eg4.hw.power_rating_code": 4,
    "eg4.hw.fw_decoded": "EAAB-2A2B",
    "eg4.portal.model_text": "LXP-LB-BR 10K",

    "eg4.detected.model": "LXP-LB-10K",
    "eg4.detected.family": "LXP",
    "eg4.detected.grid_type": "split_phase",
    "eg4.detected.pv_string_count": 3,
    "eg4.detected.profile_id": "lxp_lb_44_generic",

    "eg4.override.catalog_model": "lxp_lb_br_10k",
    "eg4.override.user_model_text": "Luxpower LXP-LB-BR 10K",
    "eg4.override.family": "LXP",
    "eg4.override.grid_type": "single_phase",
    "eg4.override.pv_string_count": 2,
    "eg4.override.overlay_mode": "read_only_override",
    "eg4.override.fields_changed": ["grid_type", "pv_string_count", "catalog_model"]
  }
}
```

**Why this is extraordinarily high-value:** Every single time a user in Brazil overrides `H19=44` (`EAAB-2A2B`) from `split_phase` + `3 MPPT` to `single_phase` + `2 MPPT`, or a European user overrides an unrecognized H19 code with their exact nameplate model, the fleet pipeline records the exact `(H19, HOLD_MODEL, fw_decoded, portal_model) -> user_override` mapping. After K independent installations agree, the Catalog Bot opens a draft PR fixing auto-detection for everyone permanently!

---

#### Signal 3: `eg4.control.write` (Distributed Trace Span + Before/After Delta — Tier 2)
Hooks directly into **Stage 6 & Stage 7 of v4's `ControlWriteEngine`** (`docs/v4/research/gemini-neon-v4-requirements.md §3.2`) — the single unified write path enforced by CI AST guards. Every control write produces one compact **OTel Span** with pre-write state, wire operation, targeted post-write readback, and side-effect/cascade classification.

```json
{
  "name": "eg4.control.write",
  "kind": "SPAN_KIND_CLIENT",
  "startTimeUnixNano": "1798847400100000000",
  "endTimeUnixNano": "1798847400620000000",
  "status": { "code": "STATUS_CODE_OK" },
  "attributes": {
    "eg4.device.anon_id": "dev_4a11e002b8c9",
    "eg4.hw.h19_type_code": 16390,
    "eg4.hw.fw_decoded": "CHAA-0606",
    "eg4.resolved.profile_id": "sna_pro_eu_chaa_0606",

    "eg4.write.control_id": "ac_charge_stop_soc",
    "eg4.write.policy": "verified_fingerprint_local",
    "eg4.write.idempotency_mode": "always_write",
    "eg4.write.elided_noop": false,
    "eg4.write.transport": "wifi_dongle",
    "eg4.write.fallback_used": false,
    "eg4.write.modbus_fc": 6,
    "eg4.write.register_space": "holding",
    "eg4.write.register_addr": 161,
    "eg4.write.bitmask": null,

    "eg4.write.pre_raw_word": 100,
    "eg4.write.target_raw_word": 95,
    "eg4.write.post_raw_word": 95,
    "eg4.write.pre_value_norm": 100.0,
    "eg4.write.target_value_norm": 95.0,
    "eg4.write.post_value_norm": 95.0,
    "eg4.write.readback_outcome": "matched",
    "eg4.write.wire_outcome": "ack",
    "eg4.write.modbus_exception_code": 0,
    "eg4.write.retries": 0,
    "eg4.write.bus_wait_ms": 48.2,
    "eg4.write.wire_rtt_ms": 215.4,
    "eg4.write.readback_rtt_ms": 208.1,

    "eg4.write.watch_deltas": [
      { "reg": 67, "before": 100, "after": 95 }
    ],
    "eg4.write.side_effect_flags": ["mirrored_register_changed"],
    "eg4.write.behavioral_fc04": {
      "elapsed_s": 10.4,
      "inputs_before": { "I0": 4, "I5": 96, "I10": 3200, "I11": 0, "I98": 612, "I27": 3550, "I68": 84210 },
      "inputs_after":  { "I0": 0, "I5": 96, "I10": 0,    "I11": 0, "I98": 0,   "I27": 350,  "I68": 84220 },
      "physical_effect_class": "charging_stopped_at_soc_threshold"
    }
  }
}
```

**Built-In Side-Effect, Cascade & Physical Behavioral Verification (`eg4.write.readback_outcome`, `watch_deltas` & `behavioral_fc04`):**
1. **`matched`**: `post_raw_word == target_raw_word` (or `(post_raw_word & bitmask) == (target_raw_word & bitmask)`).
2. **`reverted_to_pre`**: Write ACKed, but FC03 readback still equals `pre_raw_word` (e.g., inert bit like `H21 b7` on `EG4_OFFGRID`, or firmware clamped/ignored write without returning Modbus exception 03!).
3. **`clamped_or_remapped`**: FC03 readback differs from both `pre` and `target` (e.g., writing `H20=1` on `CEAA-05` remaps to `4`, or `H160` clamped to `<= H161`).
4. **`unknown_high_bits_changed`**: Bits outside `bitmask` changed unexpectedly during RMW (immediately detects coupled bits like `#809` `H179 b9/b10` on `FAAB-27` or unknown `H20` high-byte behavior on `EAAB-2A2B` `#798`!).
5. **`outcome_unknown`**: Wire ACK lost (`LATE_WRITE_SECONDS` / `TransportTimeoutError` on single-attempt FC06) — records whether the subsequent readback later showed `target_raw_word` (late delivery per `pylxpweb#453`!).
6. **`watch_deltas` (Targeted FC03 Neighbor & Cascade Watch):** For registers tagged in the schema with known mirror/cascade relationships (e.g., `H161` watches `H67`; `H179` watches `H120`; `H234` watches `H233`; `H0` watches `H99`/`H120`/`H147`/`H204`), `ControlWriteEngine` compares post-write FC03 readbacks and emits only the **changed `(reg, before, after)` pairs** (max 8 entries).
7. **Optional Post-Write FC04 Behavioral Corroboration (`eg4.write.behavioral_fc04` — Rung 4 Evidence Without Extra Bus Reads!):**
   - An FC03 storage ACK alone only proves RAM/flash accepted a write — NOT that the inverter's DSP physically acted on it (for example, `H21 b7` on `EG4_OFFGRID` and `H161` on `EG4_HYBRID` both ACK and read back identically while doing nothing physically!).
   - For writes tagged `behavioral_observe_inputs` in the register schema (operating mode `H21 b9`, AC/quick/forced charge/discharge controls, current limits `H101`/`H102`/`H168`, SOC cutoffs `H67`/`H161`/`H105`, EPS enable `H21 b0`, smart port modes `MID-H20`, and reboot-sensitive regs like `H112`), the pipeline snapshots targeted FC04 words from the **already-cached pre-write `RawSnapshotFrame`** and compares them against the **next regular FC04 poll** (~5–30 s later, **zero additional Modbus frames!**):
     - **`I0`** (operating state enum transition, e.g., Normal ↔ Standby, Quick Charge active, Forced Discharge active)
     - **`I4`/`I5`** (battery voltage & SOC/SOH), **`I10`/`I11`** (charge/discharge power W), **`I98`** (BMS battery current, proving `H168`/`H101`/`H102` current limits actually shifted real amps, matching `#760` Rung 4!)
     - **`I24`** (EPS power), **`I26`/`I27`** (grid export/import W), **`I210`** (quick charge remaining timer `#824`), and **`I68`** (running-time seconds — detects unexpected inverter reboot if `I68_after < I68_before`, catching `H112`-style reboot side effects `#893`!)
   - Emitted either inline (when fast local polling settles within 10 s) or as a linked span event (`eg4.control.write.behavioral_effect` sharing the exact `trace_id`/`span_id`)!
8. **Sampling & Privacy:** Never emit write spans for `H12-H14` routine clock trims unless verification fails (handled by `clock.drift_summary`), never emit raw schedules containing anything other than packed HH:MM uint16 words, and never include user credentials or custom labels.

---

#### Signal 4: `register.snapshot` (Sampled Input FC04 & Holding FC03 Register Snapshots — Tier 2)
Provides complete register-map ground truth across **BOTH Input Registers (FC04)** and **Holding Registers (FC03)** without flooding. Because FC04 inputs fluctuate continuously on every 5 s poll while FC03 holdings are mostly static, the two spaces use **tailored anti-flooding sampling policies**:

| Register Space | Scope Covered | Sampling Triggers & Cadence | Dedup Strategy | Typical Compact Size |
|---|---|---|---|---|
| **Holding (`FC03`)** | `H0..H249`, `H250..H399` (when polled), sparse non-zero extended regs (e.g., `H606`), MID `MID-H0..H317` | 1. `startup_baseline` (after first `parameters_complete`)<br>2. `firmware_changed` (immediately after `H7-H10` changes)<br>3. `override_saved`<br>4. `periodic_delta` (max 1 per **7 days**, ONLY if words changed -> sparse `{addr: word}` diff!) | `SHA-256(scrubbed_holding_words)` persisted across restarts | Full baseline: ~700 B raw (~350 B gzip); 7d delta: ~80 B |
| **Input (`FC04`)** | Inverter `I0..I255+` (including `I113-I153`, `I170-I173`, `I193-I204`, `I210`, `I233+`), battery slots `B5000..B5121`, and MID / Power Hub `MID-I0..I127+` (including `MID-I50-I51`, `MID-I84-I87`) | 1. `startup_baseline` (first valid `RawSnapshotFrame`)<br>2. `firmware_changed` (before/after OTA input layout check)<br>3. `override_saved`<br>4. **Contextual low-rate sample (max 2/day/device):** opportunistic capture from existing poll frame on distinct operating-state buckets (e.g., 1 solar/charging daytime frame + 1 discharge/standby or **generator-active** `I121 > 0` / `MID-I50-51 > 0` frame, solving `#658`!) | `(device_anon_id, fw_raw, "input", context_bucket, utc_day)` — **never** triggers on raw voltage/power jitter! | Full scrubbed FC04 frame (omitting zero runs): ~900 B raw (~420 B gzip); max 2/day = < 1 KB/day gzipped |

**Mandatory Serial Scrubbing Across BOTH Spaces Before Emission:**
- **Hard-blanked serial register ranges** unconditionally set to `null` before encoding:
  - **FC03 Holding:** `H2..H6` (inverter 10-byte ASCII serial).
  - **FC04 Input:** Battery ASCII serial registers (`B5002+30n` serial words / any documented ASCII serial window).
- **Dynamic ASCII sweep:** Every contiguous FC03 AND FC04 block MUST pass through `evidence.py::scrub_register_words(layout, words, known_serials)` (checking both big-endian and little-endian byte order across all known inverter, dongle, and battery serials, plus edge fragments `>= 4` bytes) and record `eg4.snapshot.words_blanked_for_serials`.
- **Compact Encoding:** Sparse block list `[{"space": "input"|"holding", "start": 0, "words_b64": "..."}]` omitting all-zero blocks and including `eg4.snapshot.context_bucket` (`"startup"`, `"solar_charge"`, `"discharge_idle"`, `"generator_active"`, `"eps_offgrid"`, `"firmware_changed"`).

---

#### Signal 5 & 6: Cloud Firmware Offer & URL Discovery (`firmware.offer_observed` & `firmware.catalog_metadata_observed` — Tier 1)

This directly fulfills the maintainer's goal: *"when Cloud detects that there is new firmware available, we should be able to get the firmware URL for devices that way"* — feeding the v4 GitHub Versions & Device Repository (`pylxpweb/catalog/firmware/releases.yaml`) automatically from fleet cloud/hybrid installs!

##### Exact Data Sources & Fields Available in `pylxpweb` / Vendor APIs

Auditing `pylxpweb/src/pylxpweb/endpoints/firmware.py`, `pylxpweb/src/pylxpweb/models.py`, `pylxpweb/docs/gridboss-firmware-addendum.yaml`, `scripts/download_inverter_firmware.py`, and `scripts/download_dongle_firmware.py` reveals **four distinct firmware metadata endpoints** — and **one critical security pitfall**:

| Endpoint | Auth Required | Exact Available Fields | What It Gives the Catalog | Critical Caveats / Security Rules |
|---|---|---|---|---|
| **1. `POST /WManage/web/maintain/standardUpdate/checkUpdates`** (`pylxpweb.endpoints.firmware.check_firmware_updates`) | Portal session (already called every 24 h by `FirmwareUpdateMixin`!) | `details.deviceType`, `standard`, `firmwareType`, `fwCodeBeforeUpload`, `v1`, `v2`, `v3Value`, `lastV1`, `lastV1FileName`, `lastV2`, `lastV2FileName`, `m3Version`, `pcs1/2/3UpdateMatch`, `needRunStep2..5`, `midbox`, `lowVoltBattery`, `type6`, AND top-level **`infoForwardUrl`**. | Exact new version numbers (`lastV1`/`lastV2`), exact official filenames (`lastV1FileName`, `lastV2FileName`), multi-step chain requirements (`needRunStep2..5`), hardware compatibility flags (`midbox`, `lowVoltBattery`, `type6`), AND portal device type slug inside `infoForwardUrl` (`deviceType=POWER_HUB`, etc.)! | **CRITICAL SECURITY FINDING:** `infoForwardUrl` has the form `http://os.solarcloudsystem.com/#/apiLogin?targetRouter=releaseLog%3FdeviceType%3DPOWER_HUB&k=<ENCRYPTED_TOKEN>`! The `k=` query parameter is a **live one-time portal login token** (`apiKey`) that exchanges via `/login/fromThirdPlatform` for a JWT containing `userId` and `username`! **MUST NEVER emit `k=` or raw `infoForwardUrl`!** Also note **MID / Power Hub (`POWER_HUB` / GridBOSS) quirk**: `checkUpdates` returns `success: false` ("already latest") WITH `infoForwardUrl` populated — `pylxpweb` currently drops it in `create_up_to_date()`; v4 should preserve the sanitized `release_notes_device_type` even on up-to-date responses! |
| **2. `POST /WManage/web/maintain/appLocalUpdate/listForAppByType`** (`scripts/download_inverter_firmware.py`) | Portal session (read-only) | Per row: `recordId`, `fileName`, `standard`, `v1`, `v2`, `v3`, `encryptedFirmware` (keyed by `firmwareDeviceType` enum: `LXP_LB_8_12K`, `SNA_US_12K`, `SNA_US_6000`, `POWER_HUB`, `DONGLE_E_WIFI_DONGLE`, plus any new enum discovered in `infoForwardUrl`!). | **The authoritative download handle (`recordId` + `fileName`)** for de-framed inverter and MID / Power Hub images across ALL families — even when a user's unit is already up to date! | Only probe on **explicit catalog-discovery trigger** (e.g., once when `checkUpdates` detects a previously unseen `lastV1FileName`/`lastV2FileName` or at most once/week on opted-in cloud installs, strictly 1 small JSON POST, NEVER downloading binary chunks from user HA instances!). |
| **3. `POST /WManage/web/maintain/appLocalUpdate/getUploadFileAnalyzeInfo`** (page 1 probe ONLY: `startIndex=1`) | Portal session (read-only) | `firmwareType`, `crc32`, `hasNext`, `fileName`, `tailEncoded`, plus first chunk `len(base64decode(data))` and `physicalAddr[1] - physicalAddr[0]` stride! | **Zero-binary-redistribution metadata:** `crc32`, `tailEncoded`, and processor classification (`2 B/addr` = TI C28x DSP vs `1 B/addr` = ARM Cortex-M) + load base (`physicalAddr[0]`) from just **1 tiny page**! | **NEVER** transmit `firmwareData` bytes over OTel (copyright/bandwidth). Fetch `startIndex=1` **only** if a brand-new `recordId` is not yet in `catalog-v1.json` (max 1 probe/day/installation). |
| **4. `POST https://res.solarcloudsystem.com:8443/resource/findAllTypeInfo` & `/resource/getAllFirmware`** (`scripts/download_dongle_firmware.py`) | **NO AUTH (public!)** | `findAllTypeInfo`: `id`, `firmwareCode`, `deviceType`, `updateDate`, `firmwareDescription`, `platform` (`EG4`/`DEFAULT`). `getAllFirmware`: `sourceName` -> public dongle URL `http://47.254.33.206:8083/resource/firmware/<sourceName>`. | Public release notes, release dates, and direct dongle `.bin` URLs! | Because these endpoints require **no user authentication**, the **server-side GitHub Action** should poll them centrally rather than making thousands of HA installations hammer `res.solarcloudsystem.com:8443` — HA only reports **newly discovered `deviceType` slugs** extracted from sanitized `infoForwardUrl`s! |

##### Sanitization Rule for `infoForwardUrl` (Mandatory)
Given:
```text
http://os.solarcloudsystem.com/#/apiLogin?targetRouter=releaseLog%3FdeviceType%3DPOWER_HUB&k=eyJ...SECRET...
```
The sanitizer parses URL + fragment query parameters, **drops `k`, `token`, `apiKey`, `session`, `userId`, `serialNum`, and every unrecognized parameter**, and emits ONLY:
- `eg4.firmware.forward_host`: `"os.solarcloudsystem.com"` (only if host is in public allowlist `{"os.solarcloudsystem.com", "monitor.eg4electronics.com", "us.luxpowertek.com", "eu.luxpowertek.com", "res.solarcloudsystem.com"}`, else `"<custom_redacted>"`)
- `eg4.firmware.forward_device_type`: `"POWER_HUB"` (validated against `^[A-Z0-9_-]{1,40}$`)
- `eg4.firmware.forward_target_router`: `"releaseLog"` (allowlisted route name only)

If `infoForwardUrl` points to a direct static release-notes URL (e.g., `https://eg4electronics.com/downloads/...` with no query secrets), strip all query parameters and emit `eg4.firmware.release_notes_url_sanitized`.

##### Concrete `firmware.offer_observed` Event Payload (Tier 1)

```json
{
  "event.name": "eg4.firmware.offer_observed",
  "severityText": "INFO",
  "attributes": {
    "eg4.device.anon_id": "dev_11a8c4e90b72",
    "eg4.device.kind": "inverter",
    "eg4.portal.base_url": "https://monitor.eg4electronics.com",
    "eg4.hw.h19_type_code": 2092,
    "eg4.hw.hold_model_hex": "0x000986C0",
    "eg4.hw.power_rating_code": 6,
    "eg4.portal.model_text": "18kPV",

    "eg4.fw.api_device_type": 6,
    "eg4.fw.standard": "fAAB",
    "eg4.fw.firmware_type": "PCS",
    "eg4.fw.current_code": "fAAB-2525",
    "eg4.fw.v1_current": 37,
    "eg4.fw.v2_current": 37,
    "eg4.fw.v3_current": 0,
    "eg4.fw.m3_version": 0,

    "eg4.fw.v1_latest": 39,
    "eg4.fw.v1_filename": "FAAB-27xx_20260330_App.hex",
    "eg4.fw.v2_latest": 39,
    "eg4.fw.v2_filename": "fAAB-xx27_Para375_20260330.hex",
    "eg4.fw.is_prerelease": false,
    "eg4.fw.prerelease_channel": "stable",
    "eg4.fw.prerelease_number": null,
    "eg4.fw.pcs_update_match": [true, true, false],
    "eg4.fw.need_run_steps": [2],
    "eg4.fw.flags.midbox": false,
    "eg4.fw.flags.low_volt_battery": true,
    "eg4.fw.flags.type6": false,

    "eg4.fw.forward_host": "os.solarcloudsystem.com",
    "eg4.fw.forward_device_type": "LXP_LB_8_12K",
    "eg4.fw.app_local_matches": [
      {
        "record_id": 4821,
        "file_name": "FAAB-27xx_20260330_App.hex",
        "crc32": 2918471022,
        "processor_hint": "arm_cortex_m",
        "load_base_hex": "0x08010000",
        "encrypted": false,
        "tail_encoded": false
      }
    ]
  }
}
```

**Why this is a game-changer:** The moment *any* single opted-in Cloud/Hybrid user's inverter sees a newly published firmware on EG4's or Luxpower's regional portal (`monitor.eg4electronics.com`, `us.luxpowertek.com`, `eu.luxpowertek.com`), the fleet pipeline immediately learns the exact `v1`/`v2` versions, filenames, `recordId`, `crc32`, load base, multi-step flags, and sanitized `deviceType` slug — enabling pure-LOCAL users worldwide to be notified via the GitHub Catalog within 24 hours!

---

### 3.3 Additional High-Value Signals Researched for EG4 / `pylxpweb`

#### Signal 7: Hybrid Mode Auto-Correlation — BOTH Input (FC04) & Holding (FC03) (`register.cloud_local_diff` — Tier 2)
`evidence.py` already constructs `source_pairs` in HYBRID mode for holding registers; v4 extends this into a first-class, zero-extra-traffic correlator across **BOTH Input Registers (FC04)** and **Holding Registers (FC03)** whenever a fresh local `RawSnapshotFrame` and a paired Cloud API read exist (within 60 s, with `endpoint.write_mark` unchanged so no in-flight write skews the diff!).

**1. FC04 Input Register Pairing (Cloud Runtime / Energy / BMS / QuickCharge vs Local Raw `uint16`/`int16`):**
- **`I81`, `I82`, `I98` (BMS Charge/Discharge Current Limits & BMS Current):** Immediately catches `0.1 A` vs `1 A` scaling mismatches across LXP/EG4 builds (`#461`).
- **`I171-I173` (Served Load Energy):** Detects when local `I171-I173` reads constant `0` while Cloud `getInverterEnergyInfo` reports positive daily/total load energy (confirming absent dispatcher slots like `12000XP` `#818`).
- **`I123-I126` & `I131-I132` (Repurposed Generator / EPS Per-Leg Inputs):** Compares local raw words against cloud generator power/energy and per-leg EPS readings — automatically flagging repurposed 1 Hz ARM boot counters (`I123` on `CEAA`), ARM status words (`I124-I126`), sign-split directional power (`I131` on `FAAB`), and event counters (`I132` on `FAAB`)!
- **`I193-I194` (Grid L1/L2 Leg Power & Voltage/Current Split):** Correlates local split-phase L1/L2 grid leg registers against cloud split-phase runtime fields across US/BR/EU models.
- **`I210` (Quick Charge Remaining Timer — solves `#824`!):** During an active quick charge, compares raw `I210` against cloud `QuickChargeStatus.remainTimeBeforeQuickChargeStop` (seconds) AND tracks `delta_I210 / elapsed_monotonic_s` across 2 consecutive polls to prove whether `I210` is **seconds** or **minutes** per firmware family!
- **`I153` (AC-Couple Power Signedness):** When `I153 > 32767` (negative signed `S16`), compares local unsigned vs signed decode against cloud `acCouplePower` to settle `I153` signedness across families!
- **`MID-I50-I51` & `MID-I84-I87` (MID / Power Hub Generator Energy — solves `#658`!):** Correlates raw MID generator energy registers against cloud `getMidboxRuntime` during nonzero generator runs.

**2. FC03 Holding Register Pairing (`ParameterReadResponse` named values vs Local Raw `uint16`):**
- **`H66` (`#817` AC Charge Power on `12000XP`/`6000XP`/`LXP 3.6K`):** If local raw = `100` and cloud `HOLD_AC_CHARGE_POWER_CMD` = `100` (not `10.0`), confirms `%` encoding across the fleet.
- **`H177` (Max Gen Input Power):** Distinguishes `1 W` (`local=15000, cloud=15.0 -> ratio 1000` on `ceaa-0709`/`CHAA-0606`) vs `0.1 kW` (`local=120, cloud=12.0 -> ratio 10` on `FAAB-27`).
- **`H168` (`pylxpweb#484`):** Catches `SCALE_10` vs `1 A` discrepancies immediately on any firmware.
- **`H20` (`#798`):** Captures `(local_raw=0x0204, cloud_value=4)` proving `0x0200` high-byte masking on `EAAB-2A2B` and checking correlation with other cloud parameters (`HOLD_MODEL_*`, `phase`, `shared_battery`).
- **`H67` vs `H161` & `H115`/`H134`:** Detects mirroring vs divergence and `0.001 Hz` vs `0.01 Hz` scaling.

```json
{
  "event.name": "eg4.register.cloud_local_diff",
  "attributes": {
    "eg4.device.anon_id": "dev_7f2109bc3a11",
    "eg4.device.kind": "inverter",
    "eg4.hw.h19_type_code": 54,
    "eg4.hw.fw_decoded": "ceaa-0709",
    "eg4.diff.sample_skew_s": 4.2,
    "eg4.diff.entries": [
      {
        "space": "input",
        "addr": 171,
        "canonical_id": "load_energy_today",
        "local_raw": 0,
        "local_scaled": 0.0,
        "cloud_key": "todayUsage",
        "cloud_numeric": 24.3,
        "ratio_local_raw_to_cloud": 0.0,
        "diff_class": "local_absent_zero"
      },
      {
        "space": "input",
        "addr": 153,
        "canonical_id": "ac_couple_power",
        "local_raw": 65416,
        "local_signed_s16": -120,
        "cloud_key": "acCouplePower",
        "cloud_numeric": -120.0,
        "diff_class": "signedness_mismatch"
      },
      {
        "space": "input",
        "addr": 210,
        "canonical_id": "quick_charge_remaining",
        "local_raw": 45,
        "local_delta_per_60s": -1.0,
        "cloud_key": "remainTimeBeforeQuickChargeStop",
        "cloud_numeric": 2700.0,
        "ratio_local_raw_to_cloud": 0.01667,
        "diff_class": "unit_mismatch_min_vs_sec"
      },
      {
        "space": "holding",
        "addr": 177,
        "canonical_id": "max_gen_input_power",
        "local_raw": 15000,
        "local_scaled": 1500.0,
        "cloud_key": "HOLD_MAX_GEN_INPUT_POWER",
        "cloud_raw_text": "15.0",
        "cloud_numeric": 15.0,
        "ratio_local_raw_to_cloud": 1000.0,
        "diff_class": "scale_mismatch"
      },
      {
        "space": "holding",
        "addr": 20,
        "canonical_id": "pv_input_mode",
        "local_raw": 516,
        "local_hex": "0x0204",
        "cloud_key": "HOLD_PV_INPUT_MODE",
        "cloud_raw_text": "4",
        "cloud_numeric": 4.0,
        "diff_class": "high_byte_nonzero"
      }
    ]
  }
}
```

**Anti-flooding rule:** Emit at most **1 correlated diff event per `(device, firmware, space, register_set_hash)` per 24 hours**, ignoring transient runtime fluctuations (for FC04 inputs, require either >5% relative divergence sustained across ≥ 3 consecutive paired samples, a sign inversion, an absent-zero condition while cloud > 1.0, or an active quick-charge `I210` rate proof; for FC03 holdings, emit on any scale/bitfield mismatch).

---

#### Signal 8: Unknown / Unmapped Nonzero Register Discovery — BOTH Input (FC04) & Holding (FC03) (`register.unknown_nonzero` — Tier 2)
Runs continuously (in-memory O(N) scan over existing `RawSnapshotFrame` blocks — zero extra wire reads!) across **BOTH FC04 Input Registers AND FC03 Holding Registers** to catch previously undocumented or repurposed registers:

1. **FC04 Input Targets (Inverter & MID / Power Hub):**
   - Known-suspicious / unmapped inverter slots: **`I13`, `I14`** (garbage readings on 12000XP `#730`), **`I21`, `I22`** (composite/bitfield words masquerading as EPS S/T voltages), **`I72-I75`**, **`I124-I126`** (ARM status words on off-grid), **`I127-I128`** (1 Hz counter on `CHAA-0606` `#760`), **`I131`, `I132`** (repurposed directional power / event counter on `FAAB`), and **`I233+`** (undocumented high input range).
   - **MID / Power Hub (`eg4.device.kind = "mid"`)** unmapped/open slots: **`MID-I50-I51` and `MID-I84-I87`** (generator energy `#658` — normally `0` until a generator runs; the instant they turn nonzero, this signal captures the exact raw words + operating context automatically!).
2. **FC03 Holding Targets:**
   - Unmapped/reserved holding ranges (excluding scrubbed `H2-H6` serials) that are nonzero or transition value (e.g., **`H370-H375`** Smart Load schedules `#859`, **`H606`** Buzzer ExCfg `#893`, **`H220-H223`** AC Couple thresholds, **`MID-H194-198`/`MID-H224-228`** generator charge `#705`).
   - **Unknown bitfield positions** inside mapped registers (`H110` bits `5,6,8,9,11-13`; `H179` bits `0-2,4-6,8`; `H21` unknown bits; `H20` high byte `0xFF00`) that are set or toggle.

**Noise-Free Classification (`eg4.unknown.kind`):**
- `"unmapped_register_static"`: Nonzero on startup and constant across polls (emitted **once per 7 days** per `(device, fw, space, addr)`).
- `"activity_triggered_nonzero"`: Normally `0`, transitions to nonzero under specific operating state (e.g., generator run waking `MID-I50-I51`/`MID-I84-I87`, or quick-charge waking `I210`/`I233+`) — emitted once per transition class with `operating_state_i0` context!
- `"counter_detected"`: FC04 input increments monotonically across ≥ 3 polls (e.g., `I123` on 12000XP, `I127` on `CHAA-0606`) — tagged with `approx_rate_per_sec` and suppressed for **7 days** so counters never flood!
- `"unknown_bitfield_bits"`: Reports `{addr, prev_word, curr_word, unknown_bits_hex, changed_bits_hex}`.
- Bounded payload: max 32 entries per event, strictly scrubbed of any known serial byte runs.

---

#### Signal 9: Transport, Endpoint Bus & Dongle Health Metrics (Metrics — Tier 1)
Low-cardinality OTel Metrics aggregated in-process and flushed every 15 minutes (Delta temporality for counters/histograms). Directly instruments the pain points behind **`#738`, `#794`, `#790`, `#760`, `#734`, and `pylxpweb#350`**.

| Metric Name | OTel Instrument | Unit | Bounded Dimensions (Strictly Low-Cardinality!) | Diagnostic Question Answered |
|---|---|---|---|---|
| `eg4.bus.admission_wait` | Histogram (explicit buckets: `5, 25, 100, 500, 1000, 2500, 5000, 10000, 30000`) | `ms` | `transport.type`, `admission.class` (`write`, `control_readback`, `poll`, `clock`), `modbus.block_size` | Tracks `#738`/`#794` bus queueing tail latency; proves v4 yielding combined reads cut write wait p95 from ~23 s to < 500 ms! |
| `eg4.bus.wire_rtt` | Histogram (`10, 50, 150, 400, 1000, 2500, 5000, 10000`) | `ms` | `transport.type`, `op.group` (`input_combined`, `input_single`, `param_sweep`, `param_single`, `write`), `dongle.fw_family` | Measures actual hardware/gateway RTT separately from queue wait |
| `eg4.bus.admission_errors` | Counter | `{error}` | `transport.type`, `admission.class`, `error.kind` (`deadline`, `waiter_limit`, `owner_closing`) | Tracks `EndpointAdmissionError` spikes (`#794`) |
| `eg4.bus.poll_renewals` | Counter | `{renewal}` | `transport.type`, `renewals_used` (`1`, `2`) | Measures how often polls need deadline renewal on congested buses |
| `eg4.transport.peer_resets` | Counter | `{reset}` | `transport.type`, `dongle.fw_family`, `dongle.protocol_ver`, `reset.kind` (`conn_reset`, `incomplete_read`, `mute_socket`, `channel_loop`, `channel_mismatch`) | Quantifies `#790` WiFi dongle ~5.5-min TCP RST & mute-socket frequency by dongle firmware (`V1.1`, `V1.2`, `V2.12`, etc.)! |
| `eg4.transport.modbus_exceptions` | Counter | `{exception}` | `transport.type`, `hw.family`, `fw.prefix`, `modbus.fc`, `modbus.exception_code` (`1`..`11`) | Identifies firmware-rejected function codes / illegal data addresses (e.g., `H233` exc 02 on `CEAA`) across fleet! |
| `eg4.transport.integrity_failures` | Counter | `{failure}` | `transport.type`, `failure.kind` (`crc16_mismatch`, `truncated_frame`, `response_mismatch`, `canary_soc`, `canary_freq`, `canary_volt`, `canary_energy_delta`) | Spots bad RS485 wiring vs systematic firmware canary false-positives (like `I127` on `CHAA-0606` `#760`!) |
| `eg4.snapshot.health` | Counter | `{cycle}` | `transport.type`, `outcome` (`published`, `suppressed_incomplete`, `bms_group_short`, `observer_error`) | Monitors `LatestCompleteRawSnapshotStore` & `#790` BMS partial reads |
| `eg4.modbus.block_size_fallback` | Counter | `{fallback}` | `transport.type`, `dongle.fw_family`, `hw.family` | Tracks which dongle/gateway firmwares fail `fast` (120-reg) reads and fall back to `conservative` (`#254`) |
| `eg4.cloud.requests` | Counter | `{request}` | `portal.host_class` (`eg4_us`, `lxp_us`, `lxp_eu`, `custom`), `endpoint.group` (`runtime`, `energy`, `battery`, `params_read`, `params_write`, `firmware`, `login`), `outcome` (`ok`, `api_blocked`, `auth_error`, `timeout`, `http_5xx`, `rate_limited`) | Tracks `cloud_requests.py` `apiBlocked` refusals (`#734`), portal outages, and re-auth frequency |
| `eg4.cloud.budget_saturated` | Counter | `{event}` | `portal.host_class` | Tracks `SharedCloudRequestBudget.saturated` contention across multi-plant accounts |

**Cardinality & Release-Cohort Rule:** Notice that **NO** metric includes `device.anon_id`, `install_id`, `serial`, or arbitrary register numbers as a label! Instead, the OTel Collector promotes the bounded release-cohort resource attributes (`service.version`, `service.is_prerelease`, `service.prerelease_channel`, `pylxpweb.version`, `pylxpweb.prerelease_channel`) onto metric labels via `resource_to_telemetry_conversion` (retaining only active release cohorts via TTL). Per-device anomalies go to deduplicated **Log Events / Trace Spans**; Prometheus/VictoriaMetrics series stay strictly bounded while enabling instant `beta` vs `rc` vs `stable` regression charts!

---

#### Signal 10: Battery BMS & Topology Signals (`battery.topology` & `battery.move_detected` — Tier 1)
Grounded in `battery_bus.py`, `battery_moves.py`, `pylxpweb/transports/battery_modbus.py`, and `#258`/`#574`/`#836`/`pylxpweb#384`:

- **`eg4.battery.topology` (Log Event — startup + on protocol/pack-count change + 7d heartbeat):**
  - `eg4.battery.source`: `"inverter_bms"` | `"direct_rs485"` | `"fused"`
  - `eg4.battery.configured_units`: int (for direct RS485 bus)
  - `eg4.battery.responding_units`: int
  - `eg4.battery.inverter_reported_count`: int (from `I96` / `totalNumber`)
  - `eg4.battery.visible_slots_max`: int (identifies `> 4` pack banks hitting the `#258` 4-slot Modbus ceiling!)
  - `eg4.battery.protocols_detected`: map of `protocol_name -> count` (e.g., `{"eg4_master": 1, "eg4_slave": 3, "unknown": 1}` — directly surfaces unknown BMS protocols like `#574`!)
  - `eg4.battery.fw_versions_distinct`: sanitized list of BMS firmware version strings (e.g., `["Z02T19"]`, validated against ASCII non-serial pattern)
  - `eg4.battery.master_reconstruction.outcome`: string from `master_reconstruction_snapshot()` (`pylxpweb#384`, e.g., `"recovered"`, `"no_master"`, `"missing_slaves"`, `"topology_unattested"`)
  - `eg4.battery.master_reconstruction.missing_count`: int (count only, never raw IDs if not needed, or unit indices `1..16`)
  - `eg4.battery.round_robin_drop_rate_pct`: float (fraction of polls where expected packs vanished in 4-slot rotation)
- **`eg4.battery.move_detected` (Log Event — when `battery_moves.py` confirms 5 reads `#836`):**
  - `eg4.device.old_inverter_anon_id`, `eg4.device.new_inverter_anon_id` (HMAC-aliased, NEVER raw serials!), `eg4.battery.move_confirming_reads`: `5`, `eg4.battery.parallel_group_size`: int, `eg4.battery.canonical_rebind_outcome`: `"rebound_via_device"` | `"repair_raised"`.

---

#### Signal 11: Energy Provenance & Consumption Formula Validation (`energy.consumption_correlation` & `energy.daily_guard_event`)
Directly targets `#659` (`energy_provenance.py`, `energy_evidence.py`, `consumption_continuity.py`) and `#666` (midnight reset / dip guard):

- **`eg4.energy.consumption_correlation` (Log Event — Tier 2, HYBRID mode only, max 1/day/device at local 23:45 or once daily consumption ≥ 5 kWh):**
  - Uses `energy_evidence.py::consumption_evidence()` to compare:
    - `cloud_today_usage_kwh`: `EnergyInfo.todayUsage / 10.0` (only when `receipt.source == "http"` and acquired within 10 min of local sample)
    - `local_load_side_kwh`: `inverter_energy + eps_energy + grid_import - grid_export - ac_charge_energy` (`BASIS_LOAD_SIDE`)
    - `local_balance_kwh`: `yield + discharging + grid_import - charging - grid_export` (`BASIS_BALANCE`)
    - `local_eload_i171_kwh`: `load_energy_today` (nullable if `I171` absent/0 `#818`)
    - `active_basis`: `"load_side"` | `"balance"` | `"portal"`
    - `delta_load_side_vs_cloud_kwh` & `delta_balance_vs_cloud_kwh`
    - `eg4.hw.h19_type_code`, `eg4.hw.fw_decoded`, `eg4.resolved.family`
  - **Impact:** Within 1 week of v4 beta across opted-in HYBRID `6000XP`, `SNA PRO-EU`, and `LXP` installations, maintainers get statistically airtight proof of which formula matches the EG4/Luxpower portal for every inverter family — closing `#659` across the entire fleet!
- **`eg4.energy.daily_guard_event` (Log Event + Counter Metric — Tier 1):**
  - Emitted when `daily_guard_expirations` triggers, when `energy_evidence` rejects a daily counter (`rejection_reasons`: `mixed_day`, `missing_acquisition_time`, `http`, `no_value`), or when `consumption_continuity.py` computes a nonzero continuity `offset` jump (`offset_delta_kwh`, `prev_basis`, `next_basis`, `reset_triggered`).

---

#### Signal 12: Clock Drift & DST Signals (`clock.drift_summary` — Tier 1)
Piggybacks on `clock_discipline.py` (`#728`) with zero extra bus traffic:
- Emitted once per 24 h per observed device (or immediately on DST transition / Phase 1 write attempt):
  - `eg4.hw.h19_type_code`, `eg4.hw.fw_decoded`, `eg4.transport.primary`
  - `eg4.clock.mode`: `"observe"` | `"auto_local_dst"`
  - `eg4.clock.bucket`: `"in_sync"` | `"stale_dst"` | `"doubled"` | `"unknown"`
  - `eg4.clock.offset_seconds`: rounded to 0.1 s (NEVER raw wall clock timestamp or local timezone city name!)
  - `eg4.clock.drift_ppm`: fitted drift from `fit_drift()`
  - `eg4.clock.projected_writes_per_year`: from `projected_writes_per_year()`
  - `eg4.clock.rtt_p50_ms`, `eg4.clock.rtt_p95_ms`
  - `eg4.clock.ha_observes_dst`: bool
  - `eg4.clock.group_preflight_outcome`: `"pass"` | `"uncovered_member"` | `"standalone"` | `"refused"`
  - `eg4.clock.write_outcome` (Phase 1 opt-in `#893` only): `"skipped"` | `"verified_ok"` | `"readback_mismatch"` | `"write_error"`

---

#### Signal 13: Config Migration (3.6 → 4.0) Outcomes (`migration.completed` — Tier 1)
Emitted once (deferred until after opt-in telemetry loads on first post-migration startup; never sent if user is Tier 0):
- `eg4.migration.from_version`: `1` | `2` | `3`
- `eg4.migration.to_version`: `4`
- `eg4.migration.connection_mode`: `"local"` | `"hybrid"` | `"http"` | `"battery_bus"`
- `eg4.migration.device_count`, `eg4.migration.battery_migrated_count`, `eg4.migration.overrides_migrated_count`
- `eg4.migration.outcome`: `"success"` | `"partial_warning"` | `"failed"`
- `eg4.migration.error_type`: Python exception class name only (e.g., `"KeyError"`, never message text!)
- `eg4.migration.duration_ms`: float
- Inherited resource release cohort (`service.version`, `service.is_prerelease`, `service.prerelease_channel`, `service.prerelease_number`, plus `pylxpweb.*`) so migration regressions in e.g. `4.0.0-beta.2` vs `4.0.0-rc.1` stand out immediately!

---

#### Signal 14: Schema & Overlay Mismatch Diagnostics (`schema.overlay_mismatch` — Tier 1)
Emitted (deduplicated 1/24 h per `(device, fw, mismatch_kind, register)`) when live hardware disagrees with v4's compiled catalog:
- `mismatch_kind = "unmapped_device_profile"`: `H19` + `H0-H1` + `fw_decoded` matched no catalog entry (fell back to `UNKNOWN` or generic family).
- `mismatch_kind = "override_conflict_or_changed"`: saved override anchor disagrees with live observation (`model_selection.py` `conflict` / `changed` states).
- `mismatch_kind = "value_out_of_overlay_bounds"`: a live read register value falls outside the active overlay's declared `[min_value, max_value]` (e.g., `H101 = 250` on an overlay capped at `140`, or `H66 = 120` on an overlay assuming `0..100`!).
- `mismatch_kind = "parameters_incomplete_persistent"`: `parameters_complete == False` across ≥ 5 consecutive refresh cycles (`failed_ranges` list of `[start, count]` only).

---

## 4. Volume Control, Sampling, Deduplication & Anti-Flooding Guardrails

The maintainer explicitly required: *"I don't want to flood the amount of information that we get, only sample register reads and writes before and after changes, etc."* Volume safety is enforced at **five independent layers** — both client-side and server-side.

### 4.1 Hard Per-Installation & Fleet Volume Budgets

| Budget Parameter | Tier 1 (`catalog_and_health`) | Tier 2 (`register_evidence`) | Enforcement Mechanism |
|---|---:|---:|---|
| **Max Uncompressed Bytes / Day** | **64 KB / day** | **256 KB / day** | Sliding 24-hour byte ledger inside `TelemetryPipeline`; once exhausted, non-critical events drop silently until midnight UTC reset |
| **Typical Steady-State Traffic / Day** | ~12–25 KB raw (**~3–6 KB gzipped**) | ~40–95 KB raw (**~10–25 KB gzipped**) | Driven by 15-min metric summaries + rare edge-triggered events |
| **Max Events (Logs + Spans) / Hour** | **30 / hour** | **80 / hour** | Global token bucket + per-signal token buckets |
| **Max Single Export Batch Size** | **32 KB uncompressed** | **48 KB uncompressed** | Flush chunks split before serialization; server hard-rejects `> 64 KB` |
| **Flush Interval** | **Every 15 minutes** (plus 0–180 s random jitter) | **Every 15 minutes** (plus 0–180 s random jitter) | Prevents `:00` thundering herd across thousands of HA instances |
| **Bounded In-Memory Ring Buffers** | 128 logs, 0 spans, 64 metric series (~40 KB RAM) | 256 logs, 256 spans, 64 metric series (~120 KB RAM) | `collections.deque(maxlen=...)` — drop-oldest on overflow; **zero unbounded memory growth** |
| **Fleet Bandwidth @ 5,000 Opt-In Installs** | ~15–30 MB / day compressed (~5–10 req/s) | ~50–125 MB / day compressed (~5–10 req/s) | Easily handled by a single $10–20/mo VPS or Cloudflare Worker + ClickHouse/R2! |
| **Fleet Bandwidth @ 20,000 Opt-In Installs** | ~60–120 MB / day compressed (~22 req/s) | ~200–500 MB / day compressed (~22 req/s) | Linear, predictable, cheap! |

### 4.2 Per-Signal Token Buckets & Deduplication Windows

```python
@dataclass(frozen=True, slots=True)
class SignalBudget:
    min_tier: TelemetryTier
    max_burst: int          # Token bucket capacity
    refill_per_hour: float  # Steady-state allowance
    dedup_ttl_s: float      # Suppress identical dedup_key for this long (0 = no dedup)

SIGNAL_BUDGETS: dict[str, SignalBudget] = {
    "eg4.device.fingerprint":              SignalBudget(Tier.T1, max_burst=4,  refill_per_hour=0.25, dedup_ttl_s=7 * 86400),
    "eg4.device.override_applied":         SignalBudget(Tier.T1, max_burst=6,  refill_per_hour=2.0,  dedup_ttl_s=60),
    "eg4.control.write":                   SignalBudget(Tier.T2, max_burst=10, refill_per_hour=30.0, dedup_ttl_s=0),
    "eg4.register.snapshot.holding":       SignalBudget(Tier.T2, max_burst=4,  refill_per_hour=0.5,  dedup_ttl_s=7 * 86400),
    "eg4.register.snapshot.input":         SignalBudget(Tier.T2, max_burst=4,  refill_per_hour=0.25, dedup_ttl_s=12 * 3600),
    "eg4.firmware.offer_observed":         SignalBudget(Tier.T1, max_burst=4,  refill_per_hour=0.5,  dedup_ttl_s=7 * 86400),
    "eg4.firmware.catalog_metadata_observed": SignalBudget(Tier.T1, max_burst=2, refill_per_hour=0.1, dedup_ttl_s=7 * 86400),
    "eg4.register.cloud_local_diff":       SignalBudget(Tier.T2, max_burst=6,  refill_per_hour=0.5,  dedup_ttl_s=86400),
    "eg4.register.unknown_nonzero":        SignalBudget(Tier.T2, max_burst=6,  refill_per_hour=0.5,  dedup_ttl_s=7 * 86400),
    "eg4.battery.topology":                SignalBudget(Tier.T1, max_burst=2,  refill_per_hour=0.25, dedup_ttl_s=7 * 86400),
    "eg4.battery.move_detected":           SignalBudget(Tier.T1, max_burst=2,  refill_per_hour=0.25, dedup_ttl_s=86400),
    "eg4.energy.consumption_correlation":  SignalBudget(Tier.T2, max_burst=2,  refill_per_hour=0.1,  dedup_ttl_s=86400),
    "eg4.energy.daily_guard_event":        SignalBudget(Tier.T1, max_burst=4,  refill_per_hour=1.0,  dedup_ttl_s=3600),
    "eg4.clock.drift_summary":             SignalBudget(Tier.T1, max_burst=2,  refill_per_hour=0.1,  dedup_ttl_s=86400),
    "eg4.migration.completed":             SignalBudget(Tier.T1, max_burst=2,  refill_per_hour=0.1,  dedup_ttl_s=30 * 86400),
    "eg4.schema.overlay_mismatch":         SignalBudget(Tier.T1, max_burst=4,  refill_per_hour=0.5,  dedup_ttl_s=86400),
}
```

#### Automation Write-Loop Anti-Flood Guard
Users running dynamic solar-export or battery-arbitrage automations (e.g., adjusting `H101` charge current every 30 seconds via Node-RED/HA automation) could easily trigger 120 writes/hour:
1. **`eg4.control.write` Per-Control Coalescing:** Within each 15-minute window, for a given `(device_anon_id, control_id)`:
   - Always emit the **first 2 normal (`matched`) writes** plus **100% of anomalous writes** (`reverted_to_pre`, `clamped_or_remapped`, `unknown_high_bits_changed`, `outcome_unknown`, `modbus_exception != 0`, `watch_deltas` non-empty) up to the bucket limit.
   - Roll up additional routine `matched` writes for the same `(device, control_id)` into a low-cardinality counter metric (`eg4.write.routine_coalesced_total`) instead of emitting repetitive spans!
2. **Persisted Dedup State:** Persist the compact SHA-256 dedup cache (max 256 entries, ~16 KB) in `.storage/eg4_web_monitor_telemetry.json` so Home Assistant restarts do **not** trigger a fleet-wide startup burst after a new HA Core release!

### 4.3 Non-Blocking Async Export, Circuit Breaker & Backpressure

1. **Zero Hot-Path Latency:** Instrumentation hooks (`telemetry.record_span(...)`, `telemetry.record_event(...)`, `telemetry.observe_metric(...)`) are **strictly synchronous, in-memory, O(1)** calls (~20 microseconds) that append to bounded `deque`s / counters. They **never** `await` network I/O and **never** raise into calling code (`try/except` swallowed with an internal drop counter).
2. **Background Flush Task:** Scheduled via HA's `async_track_time_interval` (every 15 min + random 0–180 s jitter) using `entry.async_create_background_task`. Cancelled cleanly on `async_unload_entry` (with optional 1.5 s best-effort final flush only on clean HA shutdown, skipped if circuit is open).
3. **HTTP Transport Safety:** Uses HA's `async_get_clientsession(hass)` with `timeout=aiohttp.ClientTimeout(total=5.0, connect=2.0)`, `Content-Encoding: gzip`, and `Accept-Encoding: gzip`.
4. **Circuit Breaker State Machine:**
   ```mermaid
   stateDiagram-v2
       [*] --> CLOSED
       CLOSED --> OPEN : "3 consecutive export failures (5xx / network / timeout)"
       CLOSED --> COOLDOWN : "HTTP 429 (honor Retry-After)"
       OPEN --> HALF_OPEN : "Exponential backoff elapsed (5m -> 15m -> 1h -> 6h cap)"
       COOLDOWN --> CLOSED : "Retry-After elapsed"
       HALF_OPEN --> CLOSED : "1 probe batch succeeds"
       HALF_OPEN --> OPEN : "Probe fails (double backoff up to 6h)"
       CLOSED --> PAUSED_REMOTE : "HTTP 410 Gone (collector sunset/kill-switch)"
       PAUSED_REMOTE --> [*] : "Stops exporting until integration upgrade or user toggle"
   ```
   - **Dynamic Remote Backpressure:** If the collector responds with `X-EG4-Telemetry-Min-Interval: 3600`, clients smoothly extend their flush interval (clamped `[900, 86400]` s). If the collector returns `410 Gone`, clients halt export permanently until upgraded or manually re-enabled.
   - **Zero User Noise:** Collector outages NEVER fail coordinator updates, NEVER create HA Repairs issues, and log at most **one** `DEBUG`/`INFO` message per circuit state transition.

---

## 5. Privacy, Opt-In Consent, Scrubbing & HA Compliance

### 5.1 Explicit Opt-In Consent Tiers

| Tier | Config Key Value | Default? | What Is Collected | User Control |
|---|---|---|---|---|
| **Tier 0** | `"off"` | **YES (Default)** | **Nothing.** Zero network requests, zero `install_id` generated. | Users can still use `device_sample.py` one-click GitHub form or self-hosted homelab OTLP endpoint! |
| **Tier 1** | `"catalog_and_health"` | No | Anonymous `install_id` (UUIDv4), hardware fingerprints (`H19`, `H0-H1`, `H7-H10`, portal model/type metadata), user config/reconfig overrides, scrubbed cloud firmware offers & `recordId`/`crc32`, transport/bus/dongle health metrics, battery protocol/counts, daily guard counters, clock drift summaries, migration outcomes, schema mismatches. **Zero raw register dumps, zero control write history, zero serials.** | Toggleable anytime in **Options → Telemetry & Diagnostics**; one-click "Preview Next Batch" + "Rotate Anonymous ID". |
| **Tier 2** | `"register_evidence"` | No | Everything in Tier 1 **PLUS** before/after control write delta spans (`eg4.control.write`), serial-scrubbed sampled register snapshots (`register.snapshot`), HYBRID cloud-vs-local register diffs (`register.cloud_local_diff`), unmapped nonzero register discovery (`register.unknown_nonzero`), and daily consumption formula correlation (`energy.consumption_correlation`). | Explicit opt-in card explaining exactly what register evidence is sent and showing a live redacted preview before activation. |

#### Independent Explicit Opt-In Sub-Toggles (Default OFF Even in Tier 2)
Because the maintainer noted *"as well as potentially user-submitted model numbers and serial numbers"*, identity-adjacent fields are **never** silently bundled into Tier 1 or Tier 2:

1. **User-Submitted Model Number (`telemetry_share_user_model: bool = False`):**
   - Only populated if the user enters a custom nameplate model string in the Device Profile Override Pane AND ticks *"Share this model name with the EG4/pylxpweb hardware catalog"*.
   - Sanitized with `device_sample.py`'s strict allowlist regex (`_MODEL_NAME = r"[\w .,+/()-]{1,60}"`, `_MAX_MODEL_DIGITS <= 6`, rejecting `_HOST` and any local serial/plant-name substring).
2. **Serial Number Contribution (`telemetry_serial_mode: "none" | "prefix_only" | "explicit_serial" = "none"`):**
   - **`"none"` (Default):** Devices are identified only by `dev_<12-hex>` = `HMAC-SHA256(local_random_salt, f"{install_id}:{serial}")[:12]`. Unlinkable across installations and un-invertible even if the telemetry database were ever public.
   - **`"prefix_only"` (Low-risk opt-in):** Emits ONLY a hardware-batch pattern mask where unique unit digits are replaced by `*` — specifically preserving the 2-char manufacturer/line prefix and characters 4–5 product code (e.g., `45**0T****` or `CE********` if numeric-only prefix) so fleet analytics can distinguish hardware batches (such as `LXP-LB-BR` `xxxx0Txxxx`) without uniquely identifying any individual unit!
   - **`"explicit_serial"` (High-trust opt-in, per-device or explicit checkbox):** Clear warning copy: *"Your inverter serial number uniquely identifies your hardware unit. Maintainers use it only to correlate portal/firmware quirks or follow up on an issue you link. It is stored in a restricted maintainer-only vault, auto-deleted after 90 days, and NEVER published to GitHub or public dashboards."* Optionally supports a user-supplied GitHub issue number (`eg4.user.github_issue_ref`, validated as `^[0-9]{1,6}$`) so maintainers can correlate a volunteer's live telemetry directly with an open ticket like `#798` or `#893`!

### 5.2 Three-Layer Scrubbing & Secret-Prevention Specification

Reuse and unify the battle-tested redaction primitives already proven in `diagnostics.py`, `evidence.py`, and `device_sample.py`:

#### Layer 1 — Construction-Time Allowlist & Specialized Scrubbers
1. **Strict Allowlist Schema:** Every telemetry event/span/metric is built from a typed dataclass with explicit allowlisted fields — **never** serializing raw `coordinator.data`, `entry.data`, `entry.options`, or raw API JSON dicts!
2. **Hard Denylist (inherited & expanded from `diagnostics.py::TO_REDACT`):** Never collect `username`, `password`, `token`, `apiKey`, `JSESSIONID`, `k`, `host`, `transport_host`, `ip`, `serial_port` (normalized to enum `"usb_serial"` / `"tcp"`), `plant_id`, `plant_name`, `name`, `address`, `phone`, `latitude`, `longitude`, `lat`, `lng`, `city`, `country`, `ssid`, `bssid`, `mac`, `dongle_serial` (HMAC-aliased only), `battery_sn` (HMAC-aliased only).
3. **`base_url` Public Allowlist (`diagnostics.py::_PUBLIC_BASE_URLS`):** Only emit `"https://monitor.eg4electronics.com"`, `"https://us.luxpowertek.com"`, `"https://eu.luxpowertek.com"` (or normalized `portal.host_class`). Any custom/proxy URL becomes `"<custom_redacted>"`.
4. **`infoForwardUrl` Token Stripper (Critical Security Control):** Strip `k=` and all non-allowlisted query/fragment params from `infoForwardUrl` so the `/login/fromThirdPlatform` one-time portal JWT exchange secret can **never** leave Home Assistant!
5. **Raw Register Word Scrubber (`evidence.py::scrub_register_words`):**
   - Unconditionally blank `H2..H6` (inverter serial) and known battery ASCII serial slots to `None` before serialization.
   - Run `scrub_register_words(layout, words, all_known_serials)` (big-endian + little-endian ASCII sweeps + 4-byte edge-fragment checks) over every remaining block in `register.snapshot`.
6. **Zero-`repr()` Exception Rule (`diagnostics.py::_jsonable`):** Exceptions emit ONLY `type(err).__name__` + numeric Modbus/HTTP status codes — NEVER `str(err)` or `repr(err)` (which in `aiohttp`/`pymodbus` can embed private LAN IPs, proxy URLs, or auth headers!).

#### Layer 2 — Pre-Export Serialized Payload Safety Net
Immediately before gzipping and POSTing the final OTLP/HTTP JSON payload:
- Run a compiled regex scanner over the serialized JSON string (excluding the explicitly flagged `eg4.serial.explicit_value` field when `telemetry_serial_mode == "explicit_serial"`):
  - Reject/drop any event containing any known local serial from `diagnostics.py::_collect_serials()` (case-insensitive, with digit-boundary guards for numeric serials/plant IDs).
  - Reject/drop any event matching private/public IPv4 (`\b(?:\d{1,3}\.){3}\d{1,3}\b`), IPv6, email addresses, `Bearer\s+[A-Za-z0-9._-]+`, `JSESSIONID=`, `[?&]k=[A-Za-z0-9%+/=_-]{8,}`, or JWT (`eyJ[A-Za-z0-9_-]+\.eyJ`).
- Increment an internal `eg4.telemetry.scrubber_drops` diagnostic counter (visible in local HA Diagnostics) if Layer 2 ever catches a leak — turning any future coding mistake into a **fail-closed drop** + visible test failure!

#### Layer 3 — Server-Side OTel Collector Defense-in-Depth
Even if an older/modified client sends malformed attributes, the Collector's `redaction` + `transform` processors strip HTTP client IP headers (`X-Forwarded-For`, `CF-Connecting-IP`), enforce attribute key allowlists, block secret regexes, and route `eg4.serial.explicit_value` exclusively to the restricted encrypted vault.

### 5.3 Home Assistant Quality Scale, Store & GDPR Compliance

| Requirement | How v4 Satisfies It |
|---|---|
| **HA Analytics & Privacy Policy (Opt-In Only)** | Telemetry defaults to `Tier 0 (Off)`. No consent dialog is forced during initial setup; instead, users see an optional, clearly explained **Telemetry & Community Catalog** section in Options (and an opt-in checkbox on the Device Override screen). |
| **No Telemetry Before Consent** | Config flow discovery and initial setup emit **zero** telemetry. If the user opts in during or after setup, the first batch exports only after the entry loads with explicit consent recorded in `entry.options`. |
| **Full Transparency ("Inspect Before You Send")** | Provide a **"Preview Telemetry Payload (Dry-Run)"** view in Options (mirroring `device_sample.py::sample_preview`) AND expose the last exported/buffered OTLP JSON summary in `diagnostics.py` (`async_get_config_entry_diagnostics`) so any user can audit 100% of exported data! |
| **User Revocation & Right to Erasure** | Turning telemetry to `Off` immediately stops the export task, clears in-memory ring buffers, and deletes `eg4_web_monitor_telemetry.json` storage (including `install_id` and HMAC salt). Provide a **"Rotate Anonymous ID"** button and a documented maintainer deletion endpoint (`DELETE /v1/erasure` authenticated with a one-time local `erasure_token` hash stored alongside `install_id`) to purge any `explicit_serial` vault records immediately! |
| **Platinum `inject-websession` & `async-dependency`** | 100% pure async `aiohttp` via `async_get_clientsession(hass)`. Zero `requests`, zero blocking I/O, zero C-extensions. |
| **Platinum `strict-typing` (`mypy --strict`)** | Complete typed dataclasses & protocols across `pylxpweb.telemetry` and `eg4_web_monitor.telemetry`. |
| **Clean Teardown & Reload Safety** | Background flush timer and in-flight HTTP export task are cancelled cleanly on `async_unload_entry` (`entry.async_on_unload`). |

---

## 6. Config & Reconfigure Override Pane UX (Upgrading `model_selection.py` for v4)

### 6.1 From 3.6.x Display-Only (`model_selection.py`) to v4 Real Profile Overrides

The maintainer asked: *"During the configuration or re-configuration pane, users should be able to override the detected inverter type, phases, etc. Using the OTel, we should be able to further enhance version 4."*

| Capability | 3.6.x (`model_selection.py` v1 + `reconfigure_phase`) | **v4.0 Unified Device Profile & Override Pane** |
|---|---|---|
| **Where Accessible** | Split across two unrelated menus: Phase only in `Reconfigure -> Phase` (local only); Model label only in `Options -> Inverter model` (and hidden when H19 is mapped!). | **Unified pane** available in: **(1) Initial Setup** (`local_device_confirmed` + optional cloud device review) AND **(2) Reconfigure -> Device Profile & Overrides** (works for **LOCAL, HYBRID, AND HTTP** entries!) AND linked from Options. |
| **Inverter Model / Type** | Display-only string on HA device registry; refused on mapped H19 codes; never changes capabilities. | Select any catalog device profile **OR** `"Other / Custom"` (enter exact nameplate model string, e.g., `"EG4 FlexBOSS18"` / `"LXP-LB-BR 10K"`). Allowed on **both unmapped AND mis-detected/ambiguous H19 codes** (e.g., `H19=44`, `H19=2060`, `H19=0`). |
| **Grid Phases (`grid_type`)** | Local-only in `_config_flow/__init__.py` (`reconfigure_phase`); hidden for HTTP-only devices. | Real capability override (`auto` | `split_phase` 120/240V | `single_phase` 230V | `three_phase`) across **all** connection modes — drives L1/L2 vs R/S/T runtime/EPS sensor projection! |
| **MPPT / PV String Count** | Hardcoded in `DEVICE_TYPE_CODE_PV_STRING_COUNT` / `POWER_RATING_PV_STRING_COUNT` — impossible for users to correct without a `pylxpweb` release (`#853`). | Real capability override (`auto` | `0` (AC-coupled/battery-only) | `1` | `2` | `3` | `4`) — directly controls `pv1..pvN` sensor/register creation! |
| **Register Family / Overlay Profile** | Never overridable (fail-closed read-only for unknown H19). | **Two-tier safe override:** Selecting a catalog profile immediately applies its **read-only sensor & telemetry overlay** (`phase`, `mppt`, scaling, EPS layout, absent-register suppressions). **Local Modbus writes stay locked to safe/proven registers by default** unless the user checks an explicit `"Advanced: Unlock local writes using overridden profile (unverified hardware risk)"` confirmation! |
| **Telemetry / Community Feedback** | Manual GitHub link in a separate Options menu (`share_model`). | If OTel Tier 1/2 is enabled, saving an override automatically emits `eg4.device.override_applied` (with optional user nameplate model & serial-prefix opt-in right on the form). If OTel is OFF, offers a one-click **"Send this single override snapshot anonymously"** OR the classic `device_sample.py` GitHub issue link! |

### 6.2 User Experience Flow (Initial Setup & Reconfigure)

```mermaid
flowchart TD
    START1["Initial Setup: Device Discovered (Local or Cloud)"] --> CONF["Device Profile Confirmation Pane (Shows H19, HOLD_MODEL, FW, Model, Phase, MPPTs)"]
    START2["Reconfigure Menu: Device Profile and Overrides"] --> PICK["Select Inverter (Skipped if only 1 inverter)"]
    PICK --> CONF

    CONF --> CHOICE{"Accept Detected Profile or Customize?"}
    CHOICE -- "Accept Auto (1 click)" --> SAVE_AUTO["Store Auto Profile (Zero overrides)"]
    CHOICE -- "Customize / Override" --> EDIT["Device Override Form: Catalog/Custom Model, Grid Phases, PV/MPPT Strings, Overlay Mode, Optional Share"]

    EDIT --> WARN{"Did user enable Unverified Local Writes?"}
    WARN -- "No (Safe Default)" --> APPLY["Save DeviceOverride Record Anchored to Observed Fingerprint"]
    WARN -- "Yes" --> CONFIRM["Explicit Risk Confirmation Step (Shows exact H19/FW + Write Warning)"]
    CONFIRM -- "Confirm" --> APPLY
    CONFIRM -- "Cancel" --> EDIT

    APPLY --> EMIT["Emit eg4.device.override_applied (If OTel Enabled or One-Shot Opt-In)"]
    EMIT --> RECON["DeviceIdentityResolver Reconciles Live (Reloads platforms only if sensors/MPPT/phase changed)"]
```

### 6.3 Persistence Schema & Drift Reconciliation (Evolving `model_selection.py`)

Store per-device overrides cleanly in the v4 config entry under `entry.options["device_overrides"][serial]` (keeping `model_labels` seamlessly migrated on v3 → v4 upgrade!):

```python
@dataclass(frozen=True, slots=True)
class DeviceOverrideRecord:
    version: int                             # 2 (v4 schema; v1 = legacy model_labels)
    catalog_profile_id: str | None           # e.g., "lxp_lb_br_10k" or None ("auto")
    custom_model_name: str | None            # User nameplate text (display + optional OTel)
    grid_type: str | None                    # "split_phase" | "single_phase" | "three_phase" | None (auto)
    pv_string_count: int | None              # 0..4 | None (auto)
    overlay_mode: str                        # "display_only" | "read_only_override" | "allow_unverified_writes"
    # Anchor captured from live Observation at save time (preserving model_selection.py safety!)
    observed_anchor: dict[str, Any]          # {"h19": 44, "hold_model": [39557, 9], "firmware": "EAAB-2A2B"}
    updated_at: str                          # ISO-8601 UTC
```

**Preserving `model_selection.py`'s Proven Safety Invariants:**
1. **Automatic Retirement:** When a future `pylxpweb` catalog release natively matches the device's `(h19, hold_model, firmware)` with the exact same `grid_type`, `pv_string_count`, and `model`, the override automatically transitions to `"retired"`, notifies the user cleanly, and drops the redundant override!
2. **Firmware/Hardware Drift Guard:** If the observed `h19` or `hold_model` changes (e.g., inverter hardware swapped on the same RS485 address or IP!), the integration **immediately suspends** `"allow_unverified_writes"` and `"read_only_override"` and raises a masked Repairs warning (`device_override_changed`) until the user reconfirms — preventing stale overrides from corrupting a replaced inverter!
3. **Overlap Protection (`overlaps()`):** Retain `model_selection.py`'s cross-entry ownership check so two config entries claiming the same serial cannot fight over HA device registry metadata.
4. **Telemetry Separation:** Even when an override is active, `eg4.device.fingerprint` and `eg4.control.write` ALWAYS report **both** the raw wire observations (`h19`, `hold_model`, `fw_raw`) AND the applied override (`override.profile_id`, `override.overlay_mode`) so fleet analytics never mistake a user override for automatic hardware detection!

---

## 7. Closed-Loop Backend: OTel Collector → Dashboards & Automated GitHub Catalog PRs

### 7.1 Reference OpenTelemetry Collector Configuration

A minimal, low-cost, battle-tested **OpenTelemetry Collector Contrib** deployment (`otel-collector-config.yaml`) running behind Caddy/Cloudflare TLS:

```yaml
receivers:
  otlp:
    protocols:
      http:
        endpoint: 0.0.0.0:4318
        max_request_body_size: 65536   # Hard 64 KB cap per POST
        include_metadata: false        # Never forward HTTP headers / client IPs

processors:
  memory_limiter:
    check_interval: 5s
    limit_mib: 256
    spike_limit_mib: 64

  # Layer 3 Defense-in-Depth Redaction (strips any accidental secrets/PII)
  redaction:
    allow_all_keys: false
    allowed_keys:
      - service.name
      - service.version
      - service.is_prerelease
      - service.prerelease_channel
      - service.prerelease_number
      - pylxpweb.version
      - pylxpweb.is_prerelease
      - pylxpweb.prerelease_channel
      - pylxpweb.prerelease_number
      - ha.version
      - ha.is_prerelease
      - eg4.*
    blocked_values:
      - "(?i)(bearer\\s+[a-z0-9._-]+|jsessionid=[a-z0-9]+)"
      - "(?i)[?&]k=[a-z0-9%+/=_-]{8,}"
      - "eyJ[A-Za-z0-9_-]{10,}\\.eyJ[A-Za-z0-9_-]{10,}"
      - "\\b(?:10|172\\.(?:1[6-9]|2\\d|3[01])|192\\.168)\\.\\d{1,3}\\.\\d{1,3}\\b"
      - "[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}"

  # Split explicit user-submitted serials out of public analytics streams
  transform/strip_explicit_serial:
    log_statements:
      - context: log
        statements:
          - delete_key(attributes, "eg4.serial.explicit_value")

  batch:
    send_batch_size: 512
    timeout: 10s

exporters:
  # Low-cardinality fleet health metrics -> VictoriaMetrics / Prometheus
  prometheusremotewrite:
    endpoint: "http://victoriametrics:8428/api/v1/write"
    resource_to_telemetry_conversion:
      enabled: true   # Promotes service/pylxpweb prerelease_channel & version cohort labels

  # Anonymized traces & structured evidence -> ClickHouse (or S3/R2 Parquet via file/awss3)
  clickhouse/evidence:
    endpoint: "tcp://clickhouse:9000?dial_timeout=10s"
    database: "eg4_evidence"
    ttl: 180d

  # Isolated restricted vault ONLY for explicit serial opt-ins (90d hard TTL, encrypted at rest)
  clickhouse/explicit_serial_vault:
    endpoint: "tcp://clickhouse-vault:9000?dial_timeout=10s"
    database: "eg4_restricted_vault"
    ttl: 90d

connectors:
  routing/explicit_serial:
    table:
      - statement: route() where attributes["eg4.serial.explicit"] == true
        pipelines: [logs/vault]

service:
  pipelines:
    metrics:
      receivers: [otlp]
      processors: [memory_limiter, redaction, batch]
      exporters: [prometheusremotewrite]

    traces:
      receivers: [otlp]
      processors: [memory_limiter, redaction, batch]
      exporters: [clickhouse/evidence]

    logs/public_evidence:
      receivers: [otlp]
      processors: [memory_limiter, redaction, transform/strip_explicit_serial, batch]
      exporters: [clickhouse/evidence]

    logs/router:
      receivers: [otlp]
      processors: [memory_limiter, redaction]
      exporters: [routing/explicit_serial]

    logs/vault:
      receivers: [routing/explicit_serial]
      processors: [memory_limiter, batch]
      exporters: [clickhouse/explicit_serial_vault]
```

*(Ultra-low-cost OSS alternative: Replace ClickHouse with OTel Collector's `awss3` exporter writing gzipped OTLP Parquet/NDJSON partitions directly to **Cloudflare R2** (~$0.015/GB/mo, zero egress fees), queried daily by a **GitHub Actions DuckDB job** — total hosting cost < $5–15/month for 10,000+ installations!)*

### 7.2 Three Closed-Loop Automation Workflows Feeding GitHub

A scheduled daily/weekly **Fleet Evidence Bot** (GitHub Action in `pylxpweb`) queries the anonymized `eg4_evidence` store and runs three deterministic, human-gated pipelines:

#### Workflow A: Automated Firmware Catalog Discovery (`firmware.offer_observed` + `firmware.catalog_metadata_observed` + `findAllTypeInfo`)
1. Queries `eg4_evidence` for any `(fw.standard, fw.v1_latest, fw.v2_latest, fw.v1_filename, fw.v2_filename)` tuple not present in `pylxpweb/catalog/firmware/releases.yaml`.
2. Also polls the public unauthenticated `POST https://res.solarcloudsystem.com:8443/resource/findAllTypeInfo` for every known `forward_device_type` enum (`LXP_LB_8_12K`, `SNA_US_12K`, `SNA_US_6000`, `POWER_HUB`, `DONGLE_E_WIFI_DONGLE`, plus any new enum spotted in fleet `eg4.fw.forward_device_type`!).
3. Checks quorum (`>= 2` distinct `eg4.install_id`s, or `1` install tagged `label: needs-single-source-review` for rare models).
4. **Opens a Draft PR** updating `pylxpweb/catalog/firmware/releases.yaml` with:
   - Version code, release date, `v1`/`v2` filenames, `need_run_steps`, `record_id`, `crc32`, processor stride/load base, public release summary from `findAllTypeInfo`, and `ota_local_supported: false`.
   - Posts a checklist comment reminding the maintainer to optionally run `scripts/download_inverter_firmware.py --device-type <enum>` to compute and pin the verified de-framed `sha256` before merging!

#### Workflow B: Unknown Device & Override Quorum Bot (`device.fingerprint` + `device.override_applied`)
1. Clusters all `(h19_type_code, hold_model_hex, power_rating_code, fw_prefix, portal_model_text)` tuples that resolved to `UNKNOWN` or triggered a user override.
2. When **≥ 3 distinct `eg4.install_id`s** (with at least 2 distinct firmware or override timestamps) agree on `(grid_type, pv_string_count, catalog_model / user_model_text)` with ≥ 85% consensus:
   - Generates a candidate YAML block for `pylxpweb/catalog/devices/*.yaml` (defaulting to **read-only** overlay policies — NEVER auto-enabling writes!).
   - Opens a **Draft PR / Catalog Candidate Issue** with a summary table: distinct install count, raw `H19`/`H0-H1`/`H7-H10` distribution, portal `dtc`/`phase`/`powerRating` agreement, and user-submitted model names!

#### Workflow C: Register Discrepancy, Write-Delta & Energy Evidence Compiler
Generates weekly Markdown evidence digests (and updates linked tracking issues like `#658`, `#659`, `#798`, `#817`, `#824`, `#825`) from **both FC04 input and FC03/FC06 holding evidence**:
- **`register.cloud_local_diff` (FC04 Input + FC03 Holding):** Groups by `(hw.h19, fw_decoded, space, register_addr, diff_class)` -> e.g., *"18 distinct `12000XP` (`ceaa-0709`) HYBRID installs show `H66` `local_raw == cloud_numeric` (`ratio = 1.0`, values `10..100`), 0 contradictions -> confirms `%` encoding (`#817`)"*, *"12 `FAAB-27` installs show `I210` decrements by 1/sec matching `remainTimeBeforeQuickChargeStop` (`#824`)"*, or *"7 `ceaa-0709` installs show `I153` matches cloud when decoded as signed `S16`."*
- **`eg4.control.write` (FC03 Readback + FC04 Behavioral Corroboration):** Aggregates write success rates, revert/clamp anomalies, `watch_deltas` cascades, AND `behavioral_fc04` physical-effect confirmation rates per `(fw_decoded, control_id, register_addr)` -> distinguishes real physical actuation from inert RAM writes and immediately detects if a brand-new vendor firmware (e.g., `FAAB-2929`) breaks an existing write, adds a new clamp, or stops mirroring `H67`.
- **`register.unknown_nonzero` (FC04 Input + FC03 Holding):** Aggregates newly active unmapped registers across the fleet (e.g., `MID-I50-I51`/`MID-I84-I87` during generator runs `#658`, `I13/I14/I21/I22/I72-75/I233+`, `H370-H375`, `H606`) to accelerate new-feature discovery and canary-exclusion fixes (`#760`).
- **`energy.consumption_correlation`**: Computes median & p95 absolute error (`|local_load_side - cloud_today_usage|` vs `|local_balance - cloud_today_usage|`) per `(h19, fw_decoded)` -> definitively settles `#659` for `6000XP`, `SNA PRO-EU`, and `LXP`!
- **Fleet Reliability & Pre-Release Regression Dashboards (Grafana / VictoriaMetrics):**
  - **Pre-Release Cohort Comparison Dashboard (`alpha` / `beta` / `rc` / `stable`):** Side-by-side cohort panels filtering on `service.is_prerelease`, `service.prerelease_channel`, `service.prerelease_number`, and `pylxpweb.prerelease_channel` (e.g., comparing `v4.0.0-beta.3` vs `v4.0.0-rc.1` vs `v4.0.0` on write-failure rate, admission wait p95, dongle peer-reset rate, canary rejections, and migration error rate) to gate promoting an RC to GA!
  - **Write Latency SLA Dashboard (`#738`/`#794`):** `eg4.bus.admission_wait` p50/p95/p99 by `transport.type` (`modbus_tcp`, `modbus_serial`, `wifi_dongle`) and `admission.class` (`write`, `control_readback`, `poll`) across v4 releases.
  - **Dongle Stability Matrix (`#790`):** `eg4.transport.peer_resets` rate per device-hour segmented by `dongle.fw_family` & `modbus.block_size`.
  - **v4 Rollout Health Dashboard:** `migration.completed` success/failure rates and `schema.overlay_mismatch` counts by release channel and build number.

### 7.3 Anti-Poisoning & Supply-Chain Trust Guarantees
1. **No Auto-Merge, Ever:** Every bot PR is created as a **Draft PR** requiring maintainer sign-off and passing `pylxpweb-schema compile --check` (L1 CI Evidence-Ladder Gate).
2. **Read-Only Remote Catalog Boundary (`gemini-neon-v4-requirements.md §6.3`):** Even after a PR merges and updates `catalog-v1.json`, live HA instances syncing `catalog-v1.json` online may ONLY accept firmware advisories, SHA-256 verification digests, and read-only display/sensor metadata — **write-enabling overlays ONLY ship inside pinned `pylxpweb`/`eg4_web_monitor` releases**.
3. **Sybil / Spoofing Resistance:** Quorum checks weight distinct `install_id`s with ≥ 24 h observed uptime, enforce per-IP rate limits at the edge, and flag sudden single-IP bursts of identical overrides as `anomalous_quorum` for human inspection.

---

## 8. Concrete v4 Module Map, Service Hooks & Verification Plan

### 8.1 Clean Code Organization Across `pylxpweb` & `eg4_web_monitor`

```text
pylxpweb/src/pylxpweb/
  telemetry/
    __init__.py          # Protocol-neutral telemetry hook protocol (TelemetrySink, NoOpTelemetrySink)
    events.py            # Frozen typed dataclasses for write deltas, transport metrics, firmware offers
    scrubber.py          # Shared infoForwardUrl token stripper + register serial-word scrubber

eg4_web_monitor/custom_components/eg4_web_monitor/
  telemetry/
    __init__.py          # TelemetryService (HA lifecycle, consent tier gate, circuit breaker)
    budgets.py           # Per-signal TokenBucket, 24h byte ledger, persisted dedup cache
    otlp_encoder.py      # Zero-dependency OTLP/HTTP v1.3+ JSON encoder (Traces, Logs, Metrics)
    exporter.py          # Async gzipped aiohttp exporter + circuit breaker + backpressure headers
    scrubber.py          # Layer 1 allowlist + Layer 2 serialized JSON regex safety net (reuses diagnostics._Redactor & evidence.scrub_register_words)
    correlator.py        # Hybrid cloud-vs-local register diff & energy consumption correlator + unknown-nonzero detector
  device_overrides.py    # Upgraded v4 replacement for model_selection.py (profile/phase/MPPT/overlay overrides + drift reconciliation)
```

### 8.2 Exact Integration Points into the 9 v4 Services

| v4 Service | Hook Emitted | Cost When Tier 0 (`off`) |
|---|---|---|
| `ControlWriteEngine` | Starts span before Stage 6 bus turn; attaches pre-raw, target-raw, wire outcome, FC03 targeted readback, `watch_deltas` in Stage 7, and optional FC04 `behavioral_fc04` corroboration on next regular poll | Single `if not self._telemetry.tier2_enabled:` check (~20 ns) |
| `EndpointScheduler` | Observes `admission_wait`, `wire_rtt`, `admission_errors`, `poll_renewals`, `peer_resets`, `crc16_mismatch`, `snapshot.health` | Integer counter / no-op guard |
| `CloudRequestLimiter` | Observes `cloud.requests` (`api_blocked`, `auth_error`, `timeout`, `ok`) & `cloud.budget_saturated` | Single boolean check |
| `DeviceIdentityResolver` | Emits `device.fingerprint`, `device.override_applied`, `schema.overlay_mismatch` | Single boolean check |
| `FirmwareService` | Emits `firmware.offer_observed` on `checkUpdates` (preserving sanitized `infoForwardUrl` even on MID / Power Hub `success=false`!) + optional `firmware.catalog_metadata_observed` on unseen firmware | Single boolean check |
| `HybridStrategy` | Feeds `correlator.py` on paired local+cloud cycles (`register.cloud_local_diff`, `energy.consumption_correlation`) | Completely skipped when Tier 0/1 |
| `SnapshotAssembler` | Feeds `register.snapshot` (BOTH FC03 holding startup/FW/7d-delta AND FC04 input `I0-255+`/`B5000+`/`MID-I*` contextual samples), `register.unknown_nonzero` (FC04 + FC03), and `energy.daily_guard_event` | Completely skipped when Tier 0 |
| `ClockDisciplineService` | Emits daily `clock.drift_summary` from existing `TickReport` / `fit_drift()` state | Zero extra reads |
| `BatteryAssociationService` | Emits `battery.topology` (including `master_reconstruction_snapshot`) & `battery.move_detected` | Zero extra reads |
| `__init__.py::async_migrate_entry` | Records migration result in memory; emits `migration.completed` once if user already opted in | Zero network calls |

### 8.3 Mandatory Verification & Privacy Test Suite

Before shipping v4.0-alpha/beta with telemetry enabled, CI MUST enforce these automated pytest suites:

1. **Default-OFF Zero-Network Proof (`test_telemetry_default_off.py`):** Verifies that a fresh v4 install (and a migrated v3 → v4 install) makes **zero** outbound HTTP requests to any telemetry endpoint, starts zero flush timers, and leaves zero `.storage/eg4_web_monitor_telemetry.json` files on disk.
2. **Adversarial Privacy & Secret-Leak Fuzz Suite (`test_telemetry_scrubbing.py`):**
   - Feeds realistic `FAAB-2727`, `ceaa-0709`, `CHAA-0606`, `EAAB-2A2B`, and `IAAB-1600` fixtures seeded with canary secrets:
     - Inverter serials (plain, lowercase, big-endian ASCII in `H2-H6`, little-endian ASCII split across block boundaries), dongle serials, battery serials, numeric plant IDs (`2026`, `123456`).
     - Credentials (`username`, `password`, `JSESSIONID=abc...`), private LAN IPs (`192.168.1.50`), custom proxy `base_url`, plant street address & GPS coordinates.
     - **Real MID / Power Hub (`POWER_HUB` / GridBOSS) `infoForwardUrl` carrying `k=eyJhbGciOi...SECRET_TOKEN`**!
     - User-submitted custom model strings containing accidental serial numbers, IPs, or email addresses.
   - Asserts **zero occurrences** of any canary secret anywhere in the serialized OTLP/HTTP JSON across all 14 signal types!
3. **Anti-Flooding & Stress Simulation (`test_telemetry_budgets.py`):**
   - Simulates a runaway automation executing 500 control writes/hour + 100 dongle peer resets/hour + 10 HA restarts -> asserts exported uncompressed bytes strictly stay `<= daily_budget`, ring buffers never exceed `maxlen`, and routine writes coalesce cleanly while anomalous writes still get captured.
4. **Collector Failure & Circuit Breaker Resilience (`test_telemetry_circuit_breaker.py`):**
   - Injects HTTP 500, HTTP 429 (`Retry-After: 120`), HTTP 410 (`Gone`), DNS timeout, and slow tarpit responses -> verifies coordinator polling and control writes suffer **0 ms latency impact**, circuit opens after 3 failures, honors `Retry-After` and `X-EG4-Telemetry-Min-Interval`, and shuts down cleanly on entry unload without dangling tasks.
5. **OTLP/HTTP Wire Conformance (`test_telemetry_otlp_conformance.py`):**
   - Validates emitted `/v1/traces`, `/v1/logs`, and `/v1/metrics` JSON payloads against official OpenTelemetry Protobuf JSON schema definitions (and an integration smoke test against a real `otel/opentelemetry-collector-contrib` container in CI!).
6. **Device Override & Drift Safety Suite (`test_device_overrides.py`):**
   - Verifies initial setup + reconfigure overrides for model, phase, MPPT count, and read-only vs unverified-write overlay modes; proves that changing `H19`/`H0-H1` immediately suspends unverified writes and raises a Repairs notice; proves automatic retirement when catalog matches; proves v3 `model_labels` migrate cleanly to v4 `device_overrides`.
7. **Pre-Release Version Parser & Brand-Agnostic Kind Suite (`test_telemetry_version_and_schema.py`):**
   - Verifies deterministic parsing of SemVer (`4.0.0-beta.3`, `4.0.0-rc.1`, `4.0.0-alpha.2`, `4.0.0-dev.5`, `4.0.0`) and PEP 440 (`1.0.0b4`, `1.0.0rc1`, `1.0.0.dev3`, `1.0.0`) into `(is_prerelease, prerelease_channel, prerelease_number)` for both `eg4_web_monitor` and `pylxpweb`, plus asserts `eg4.device.kind` emits `"mid"` (never brand-specific `"gridboss"`) for `H19=50` / `deviceType=9` / `POWER_HUB` devices.

---

## 9. Phased Delivery Alignment with v4 Roadmap

| Milestone | OTel & Override Deliverables |
|---|---|
| **v4.0-alpha (Phase 1)** | • Implement `pylxpweb.telemetry` + `eg4_web_monitor.telemetry` (Zero-dependency async OTLP/HTTP JSON exporter, Tier 0/1/2 consent, 3-layer scrubber, circuit breaker, "Preview Telemetry Batch" UI, Homelab custom endpoint option).<br>• Ship **Tier 1** core signals (`device.fingerprint`, `device.override_applied`, `firmware.offer_observed`, `eg4.bus.*`/`eg4.transport.*` metrics, `migration.completed`, `schema.overlay_mismatch`, `battery.topology`, `clock.drift_summary`).<br>• Ship upgraded **Device Profile & Override Pane** in Initial Setup & Reconfigure (migrating v3 `model_labels`). |
| **v4.0-beta (Phase 2)** | • Ship **Tier 2** register evidence signals (`eg4.control.write` before/after spans with `watch_deltas` + optional FC04 `behavioral_fc04` corroboration, **both FC04 input & FC03 holding** `register.snapshot`, `register.cloud_local_diff`, `register.unknown_nonzero`, and `energy.consumption_correlation`).<br>• Deploy Maintainer OTel Collector + VictoriaMetrics/Grafana + ClickHouse/R2 evidence store.<br>• Activate **Firmware Catalog Discovery Bot** & **Register/Energy Evidence Compiler** for beta testers (`#658`, `#659`, `#738`, `#790`, `#794`, `#798`, `#817`, `#824`, `#893`). |
| **v4.0.0 GA (Phase 3)** | • Activate **Unknown Device & Override Quorum Bot** (Draft PRs against `pylxpweb/catalog/devices/*.yaml`).<br>• Publish public privacy whitepaper & interactive "What We Collect" documentation matching exact Layer 1/2/3 guarantees.<br>• Complete OTel Collector conformance & privacy fuzz gates in Platinum CI. |
