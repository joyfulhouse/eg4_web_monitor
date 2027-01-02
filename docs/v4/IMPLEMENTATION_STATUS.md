# v4.0 Implementation Status (`pylxpweb` & `eg4_web_monitor` `v4` Branches)

This document tracks the completed v4.0 implementation across the local `v4` branches of `pylxpweb` and `eg4_web_monitor`, built from first principles per [README.md](README.md), the 5 multi-model research reports in [research/](research/), and the read-only homelab/portal/pcap corroboration in [server0-corroboration.md](research/server0-corroboration.md).

---

## 1. `pylxpweb` (`v4` Branch)

### Executable Baseline + Overlay Register Schema (`src/pylxpweb/schema/`)
- **`models.py`**: Brand-agnostic `DeviceKind` (`inverter`, `mid`, `battery`), `RegisterSpace` (`holding`, `input`, `battery_input`), `RiskClass` (`routine`, `disruptive`, `installer`), `WritePolicy` (`allowed`, `opt_in`, `read_only`, `absent`, `refused`), `EvidenceGrade` (decoupled from write policy), typed codecs (`ScaledInt`, `U32LE`, `PackedTime`, `BitFlag`, `BitEnum`, `Choice`, `TwoBranchPowerFactor`, `RawU16`), `FieldSpec.encode_word()` with mandatory bitfield RMW protection, `Overlay`, `DeviceOverride`, `WriteAuthorization`, and `DeviceProfile.authorize_write()`.
- **`baseline.py`**: Canonical `INVERTER_BASELINE` covering **both FC03/06 holding AND FC04 input registers**, plus completely independent `MID_BASELINE` (`H19 == 50`, covering both **EG4 GridBOSS** and **Luxpower PowerHub**, including `GB-H224` and hard-refused `GB-H225` Remote Turn On/Off).
- **`overlays.py`**: Evidence-backed overlays applied by ascending specificity (`family` → `type_code` → `firmware_line` → `firmware_version`): `EG4_HYBRID`, `EG4_OFFGRID`, `CEAA` (`#893`, `#296`, `#544`, `#818`), `CCAA` (`#745`), `CHAA` (`#760`), `AAAA` (`#767`), `EAAB-2A2B` (`#798`).
- **`resolver.py`**: `resolve_profile()`, composite fingerprints (`H19 == 0` `#767`, `H19 == 44 + FAAB` `#859`, `H19 == 16390 + CHAA` `#760`), `decode_firmware_words()` & `parse_firmware_version_words()` (preserving `H9` low byte on 3-component lines like 6000XP `ccaa-1E1515` while keeping 4-digit lines like `FAAB-2525` portal-compatible; wired into `transports/_register_readers.py`).
- **`grid_inference.py`**: Regional grid priors + live AC input register corroboration (`I12–I15`, `I193–I194`, `I20–I23`, `I127–I128`, `I113`), explicitly handling mixed-voltage regions including **Brazil (`BR`: 127 V & 220 V monofásico, 127/220 V bifásico, 220/380 V trifásico at 60 Hz)**.
- **Device integration**: `BaseInverter` and `MIDDevice` expose `apply_device_override()`, `get_profile()`, and `authorize_write()` without breaking any existing 3.x property snapshots (`test_family_baseline.py`).
- **Evidence-as-data (`evidence/*.toml`)**: Masked hardware assertion fixtures (`EG4_OFFGRID-54-CEAA.toml`, `LXP-0-AAAA.toml`, `SNA-16390-CHAA.toml`) validated directly by unit tests.

### Versions & Device Repository (`src/pylxpweb/catalog/`)
- **`devices.json` & `firmware_releases.json`**: Offline-first bundled catalog synchronized with `server0`'s 173-record portal verification, including `portal_crc32`, chunk counts, image tags (`EAA1` / `a2ea` / `A2EA`), clean App SHA-256, and GridBOSS `encrypted: "yes"` protection (`checkUpdates` returns `encryptedFirmware=true`).
- **`resolver.py`**: `DeviceCatalog`, `CatalogClient` with ETag-cached GitHub JSON refresh over injected `aiohttp.ClientSession`, strict read-only boundary (never alters write allowlists/codecs), and `FirmwareCheckResult(state="update"|"current"|"unknown")` so unknown devices never falsely report "Up to date".

### Verified Local OTA Wire Protocol & Safe Orchestrator (`src/pylxpweb/ota/`)
- **`frames.py`**: Exact `0x21`/`0x22`/`0x23` codec verified against 3,392 live capture frames (Modbus CRC-16 LE over `frame[20:-2]`, 10-byte `0x21` body `tag + chunk_count LE16 + portal_crc32 LE32`, 1-indexed `0x22` chunks with `0x42`/`0x02` component type and `length16LE` including 4-byte address, 7-byte `0x23` body `0x02 + chunk_count LE16 + portal_crc32 LE32`).
- **`updater.py`**: Safe `LocalOTAUpdater` defaulting to `dry_run=True`, refusing encrypted firmware (`OTAUnsupportedImageError`), enforcing catalog SHA-256 verification (`OTAIntegrityError`), self-verifying CRC-16 on every generated & received frame, and supporting bounded retries + progress callbacks over an injectable `OTATransportProtocol`.

### Standalone Inverter-Agnostic Battery Package (`src/pylxpweb/batteries/`)
- **`__init__.py`**: Clean public API (`BatteryModbusTransport`, `EG4MasterProtocol`, `EG4SlaveProtocol`, `detect_protocol`, `BatteryData`, `BatteryBankData`) usable with zero inverter or cloud dependency.
- **`validation.py`**: `validate_battery_serial()` & `sanitize_bank_serials()` rejecting `#574`-style garbage/duplicate RS485 slave serials, plus `check_bank_capacity_consistency()` implementing the register-27 modulo-65536 bank capacity cross-check (`pylxpweb#384`).

---

## 2. `eg4_web_monitor` (`v4` Branch)

### Rollback-Safe Additive Config Entry Migration
- **`_config_flow/__init__.py` & `_config_flow/migration.py` & `__init__.py`**: Keeps `VERSION = 3` and bumps `MINOR_VERSION = 2` so v4.0 beta testers can cleanly roll back to 3.6.x without hitting HA's major-version downgrade lock (`#767`). Pure offline, idempotent `migrate_entry_3_1_to_3_2()` retains all 3.6.x keys while seeding `device_overrides`, default-OFF telemetry options, and catalog refresh flags.

### Real Config & Reconfigure Device Profile Override Pane
- **`device_overrides.py` & `_config_flow/options.py` & `strings.json` / `translations/en.json`**: Executable per-device overrides (`model_id`, `grid_type` single/split/three-phase, `pv_string_count` 0–4, `custom_nameplate`, `allow_disruptive_opt_in`) that feed directly into `pylxpweb.schema.resolve_profile()` via `coordinator.get_device_profile(serial)`.

### Full Local-First Control Parity & Granular Overlay Guarding
- **`control_families.py`, `number.py`, `time.py`, `button.py`, `switch.py`, `write_engine.py`**:
  - Lifted the legacy v3.6 blanket `#558/#570` off-grid read-only ban across all safe baseline & firmware-verified holding registers (schedules `ac_charge` H68–H73, `ac_first` H152–H157, `gen_charge` H196–H198/H256–H259; scalars H74, H100, H101, H102, H105, H125, H158, H159, H160, H161, H169, H202, H227, H228; clear-schedule buttons `clear_ac_charge_schedule` & `clear_ac_first_schedule`), routing strictly **local-first with automatic cloud fallback** in Hybrid mode.
  - Preserved every specific evidence-backed guard (`ac_charge_power` H66 off-grid `#817`, `pv_start_voltage` H22 off-grid, `quick_charge` H233/H234 `#296`/`#745`, `pv_input_mode` H20 `#815`, unresolved/unknown families) and wired `profile_local_write_block_reason()` so firmware-line overlays (`fw_line:AAAA` `#767`, `fw_line:CHAA` `#760`, `fw_version:EAAB-2A2B` `#798`) automatically guard disputed registers without blocking unrelated controls.
  - Unified 7-stage `ControlWriteEngine` enforces profile authorization, idempotency (`#887`), strict local-first + cloud fallback (halting on `WrongDeviceKindError`), readback verify, cache seeding, and OTel span emission.

### HA Location + Live Inverter Register Corroboration
- **`grid_inference.py` & `_config_flow/discovery.py` & `_config_flow/__init__.py`**: Captures live AC voltage & frequency registers during local probe at zero extra bus cost, corroborates with `hass.config.country` / `hass.config.time_zone` (including mixed-voltage countries like Brazil), pre-selects the corroborated `grid_type` during setup, and emits coarse region-level `grid.inference` telemetry when opted in.

### Decoupled Battery Association, RS485 Fusion & Batteries-Only Mode (No Inverter)
- **`battery_association.py`**: Validates/sanitizes bank serials (`#574`), preserves 3.6.x device keys & entity `unique_id`s while dynamically updating HA `via_device_id` when a battery moves between inverters (`#836`), and fuses direct RS485 cell-level telemetry onto inverter-reported batteries (`#176`) without duplicate devices.
- **`battery_bus.py` & `_config_flow/battery.py` & `_config_flow/__init__.py`**: First-class **Batteries Only (No Inverter)** setup option directly in initial onboarding, inside local connection selection, automatically offered when LAN discovery finds 0 inverters (`network_scan_empty`), and when Modbus TCP probe detects a standalone battery (`StandaloneBatteryDetectedError`, pre-filling host & port). Supports auto-discovery of responding unit IDs (`1..16`), dedicated **EG4 Battery Bank** summary device (`BatteryBusBankSensor`), `#574` serial sanitization, and opt-in `battery_topology_complete` reconstruction.

### Pure-Local Firmware Catalog Updates & Opt-In OpenTelemetry Pipeline
- **`catalog_service.py` & `update.py` & `coordinator.py`**: Non-blocking daily GitHub ETag catalog refresh wired into coordinator post-refresh cadence; pure-local `EG4FirmwareUpdateEntity` reports real updates, release notes, or honest `None` (`unknown`).
- **`telemetry.py` & `coordinator.py` & `_config_flow/options.py`**: Zero extra PyPI dependencies; async, non-blocking gzip-compressed OTLP/HTTP JSON v1.3+ over HA's injected `aiohttp` session; collector endpoint pinned strictly in-repo (`REPOSITORY_TELEMETRY_ENDPOINT = "https://otel.joyful.house"`, HTTPS-only, never user-editable or exposed in UI); default ON at `catalog_and_health` with simple opt-out to `off` (and opt-in `register_evidence` / model / serial sharing); 60 s startup grace window + 5 s connect/total timeout + 2 s bounded shutdown flush so OTel never degrades HA performance; pre-release cohort attributes (`is_prerelease`, `prerelease_channel`, `prerelease_number`) for both `eg4_web_monitor` and `pylxpweb`; brand-agnostic `mid` kind; **both FC04 input and FC03 holding** register signals; 3-layer `infoForwardUrl` `k=` token & serial scrubber with fail-closed guard; O(1) bounded `deque` queues, 2048-entry dedup hard cap, HTTP `429 Retry-After` backoff, and `410 Gone` session disable.

### CI/CD Pipeline & Home Assistant Core 54-Rule Integration Quality Scale
- **`custom_components/eg4_web_monitor/quality_scale.yaml` & `tests/validate_quality_scale.py`**: Tracks and validates all **54 official Home Assistant Core rules** (20 Bronze + 10 Silver + 21 Gold + 3 Platinum) mirrored directly from `home-assistant/core/script/hassfest/quality_scale.py`.
- **Canonical `PARALLEL_UPDATES` across all 8 platforms**: `PARALLEL_UPDATES = 0` on coordinator-driven read-only platforms (`sensor.py`, `binary_sensor.py`) and `PARALLEL_UPDATES = 1` on write/action platforms (`number.py`, `switch.py`, `button.py`, `select.py`, `time.py`, `update.py`).
- **Upgraded Tier Validators (`tests/validate_{silver,gold,platinum}_tier.py`) & Workflows (`.github/workflows/{quality-validation,home-assistant-validation}.yml`, `pylxpweb/.github/workflows/ci.yml`)**: Added `v4` branch triggers and `concurrency`, upgraded Python to `3.14` (and `["3.13", "3.14"]` + HA `2026.12.3` in `pylxpweb`), enforced all 8 platforms for `PARALLEL_UPDATES`/unique IDs/availability, validated Gold `diagnostics.py`/`stale-devices`/`exceptions`/`issues`/`repair-issues`, enforced Platinum websession injection across `catalog_service.py` and `telemetry.py` with zero standalone `ClientSession()`, made Platinum v4 tests blocking, and synchronized all 13 translation locales (1,051 keys each).

### Streamlined Serial Reads, Safe FC06/FC16 Write Batching & Selective Update Coordination
- **`pylxpweb.transports._batch` & `BaseTransport` / `_ModbusBaseTransport`**:
  - `coalesce_holding_ranges()` & `coalesce_register_addresses()` merge contiguous and intra-40-register-block holding spans without ever crossing 40-register firmware block boundaries, with automatic per-member fallback on older firmware via `read_parameters_batch()` / `read_named_parameters_batch()` under a single `_op_guard()` lock acquisition.
  - `plan_holding_writes()` caps contiguous FC16 writes at 40 registers while automatically splitting schedule registers (`FC06_ONLY_SCHEDULE_REGISTERS`) into single-register FC06 writes.
- **`eg4_web_monitor` (`coordinator_mixins.py`, `button.py`, `time.py`, `number.py`, `utils.py`, `diagnostics.py`, `device_overrides.py`)**:
  - `async_refresh_register_targets(serial, registers)` performs minimal coalesced post-write readback (1 FC03 read instead of a ~20-range bank sweep) and dispatches selectively to ONLY that serial's entities — wired into `button.py`, `time.py`, and `number.py`.
  - `EG4ClearScheduleButton` skips already-zero schedule registers on local-raw caches (cutting typical Window-1 clears from 6 FC06 writes to 2) followed by targeted readback.
  - `async_write_with_cloud_fallback()` emits bounded opt-in OTel `eg4.control.write` spans when telemetry is enabled.
  - `apply_profile_input_masks()` derives FC04 absent-sensor masks directly from `pylxpweb.schema.DeviceProfile`, and `diagnostics.py` includes a redacted `v4` profile/overlay/catalog/telemetry summary.
  - Full local parameter refreshes strictly preserve family-gated register boundaries (never bridging unmapped or family-gated zones such as Peak Shaving `206..232` on off-grid inverters).

### Release Readiness (`pylxpweb` `1.0.0b1` / `eg4_web_monitor` `4.0.0-beta.1`) & Docs Hygiene
- Bumped `pylxpweb` to **`1.0.0b1`** (`pyproject.toml`, Python 3.13/3.14 classifiers) and `eg4_web_monitor` to **`4.0.0-beta.1`** (`manifest.json` & `tests/requirements-test.txt` aligned on `pylxpweb==1.0.0b1`).
- Scrubbed remaining real-looking `plantId: 19147` examples from `pylxpweb/docs/luxpower-api.yaml`.
- Retired duplicate refuted `eg4_web_monitor/docs/reference/firmware_re/` (repointing analysis scripts to `docs/reference/firmware/re/` with a superseded banner on `00_SUMMARY.md`) and removed 21 obsolete Nov 2025 `docs/claude/` session logs.

### Performance Optimization, Hardening & Synthetic Dump Verification
- **`pylxpweb` (`fb1d39f`)**:
  - `@lru_cache(maxsize=128)` memoization in `schema.resolver.resolve_profile()` and `@lru_cache(maxsize=1)` bundled JSON/catalog memoization in `catalog.resolver.DeviceCatalog`.
  - Hardened `CatalogClient`: seeded raw cache from bundled JSON (clean single-file `200` + `304` merges), 1 MiB streaming response size cap before JSON parsing, and HTTPS-only base URL validation.
  - Capture-verified `LocalOTAUpdater` reply-body validation (`0x21` `41/01 + 01 00`, `0x22` non-zero `status8` NAK rejection + `seq16` echo match, `0x23` `0x01`) plus overall wall-clock write retry budget in `DongleTransport.write_named_parameters()`.
  - Synthetic regression tests (`tests/unit/schema/test_synthetic_dumps_regression.py`) across all 10 real hardware register dumps in `docs/inverters/*.json`.
- **`eg4_web_monitor`**:
  - Replaced general-purpose `copy.deepcopy(self.data)` on the 5 s local poll path with `_fast_data_snapshot()`; memoized `coordinator.get_device_profile(serial)` per serial on inputs + catalog version; bounded `_background_tasks` cancellation and drain on `async_shutdown()`.
  - Extended targeted single-register FC03 readback (`async_refresh_register_targets`) to `number.py` (`_write_parameter`) and `base_entity.py` (`_execute_named_parameter_action`), plus optional `skip_if_unchanged` idempotent skip in `utils.async_write_with_cloud_fallback()`.
  - Fixed `update.py` so cloud-connected entries trust authoritative portal firmware status while pure-local entries use the offline GitHub Versions Catalog (`has_http_api()` properly invoked).
  - Synthetic hardware dump & migration regression suite (`tests/test_v4_synthetic_dumps_and_migration.py`) validating all 14 real device dumps (`tests/fixtures/product_baseline/devices/*.json`), all 30 product baseline snapshots (`snapshots/*.json`), and all 6 legacy entry shapes (`http`, `hybrid`, `local`, `modbus`, `dongle`, `battery_bus`) across clean, idempotent, rollback-safe `3.1 → 3.2` migration.

### Cloud API Efficiency & Anti-Ban Optimizations (`pylxpweb` & `eg4_web_monitor`)
- **`pylxpweb` (`client.py`, `devices/station.py`, `devices/inverters/base.py`)**:
  - **In-flight singleflight coalescing** (`_inflight_requests` on `cache_key`) so concurrent identical cloud reads share one wire request.
  - **Selective hour-boundary cache invalidation** (`clear_volatile_caches()`) preserving `devices:*`, `inverter_info:*`, `params:*`, `battery:*`, and `quick_charge:*` across non-midnight hour ticks while still resetting daily energy/runtime caches.
  - **HTTP `429 Retry-After` backoff** elevation (clamped to `[5s, 300s]`).
  - **Profile-aware cloud parameter ranges** skipping Range 3 (`240..366`) when the resolved `DeviceProfile` defines no holding registers `>= 254` (−33% `remoteRead/read` calls on 2-range inverters).
  - **Offline (`lost=True`) inverter skip** avoiding redundant `getInverterEnergyInfo` and `getBatteryInfo` calls while keeping `getInverterRuntime` polling for reconnect.
  - **`Station.load(..., warm_caches=False)`** allowing Hybrid startup to attach local transports first without burning startup cloud parameter/runtime bursts.
- **`eg4_web_monitor` (`coordinator_http.py`, `coordinator_mixins.py`, `cloud_requests.py`)**:
  - **Tiered cloud cache TTLs**: real-time tier (`inverter_runtime`, `midbox_runtime`) at `http_interval`, medium tier (`battery_info`, `quick_charge_status`) at `max(http * 2, 60s)`, slow energy tier (`inverter_energy`) at `max(http * 3, 180s)`, parameter tier (`parameter_read`) at `max(http, 120s)` (−55% to −65% steady-state RPM with faster real-time runtime reads).
  - **Targeted cloud post-write readback** in `async_refresh_register_targets()` issuing 1 minimal `remoteRead/read` span instead of 3×127-register sweeps (never multiplying traffic on cloud errors).
  - **Account token-bucket pacer** in `SharedCloudRequestBudget` (`burst=6`, `rate_per_sec=5.0`) smoothing micro-bursts across concurrent refreshes.
  - **Local-first Hybrid startup ordering**: aligns tiered TTLs before `Station.load(..., warm_caches=False)` and attaches local transports before refreshing devices.
