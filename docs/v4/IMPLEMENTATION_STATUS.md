# v4.0 Implementation Status (Both `pylxpweb` and `eg4_web_monitor` `v4` Branches)

This document tracks the concrete v4.0 foundation implemented on the local `v4` branches of `pylxpweb` and `eg4_web_monitor`, built from the synthesized requirements in [README.md](README.md) and the 5 multi-model research reports in [research/](research/).

---

## 1. `pylxpweb` (`v4` Branch)

### Executable Baseline + Overlay Register Schema (`src/pylxpweb/schema/`)
- **`models.py`**: Brand-agnostic `DeviceKind` (`inverter`, `mid`, `battery`), `RegisterSpace` (`holding`, `input`, `battery_input`), `RiskClass` (`routine`, `disruptive`, `installer`), `WritePolicy` (`allowed`, `opt_in`, `read_only`, `absent`, `refused`), `EvidenceGrade` (decoupled from write policy), typed codecs (`ScaledInt`, `U32LE`, `PackedTime`, `BitFlag`, `BitEnum`, `Choice`, `TwoBranchPowerFactor`, `RawU16`), `FieldSpec.encode_word()` with mandatory bitfield RMW protection, `Overlay`, `DeviceOverride`, `WriteAuthorization`, and `DeviceProfile.authorize_write()`.
- **`baseline.py`**: Canonical `INVERTER_BASELINE` covering **both FC03/06 holding AND FC04 input registers**, plus completely independent `MID_BASELINE` (`H19 == 50`, covering both **EG4 GridBOSS** and **Luxpower PowerHub**, including `GB-H224` and hard-refused `GB-H225` Remote Turn On/Off).
- **`overlays.py`**: Evidence-backed overlays applied by ascending specificity (`family` → `type_code` → `firmware_line` → `firmware_version`): `EG4_HYBRID`, `EG4_OFFGRID`, `CEAA` (`#893`, `#296`, `#544`, `#818`), `CCAA` (`#745`), `CHAA` (`#760`), `AAAA` (`#767`), `EAAB-2A2B` (`#798`).
- **`resolver.py`**: `resolve_profile()`, composite fingerprints (`H19 == 0` `#767`, `H19 == 44 + FAAB` `#859`, `H19 == 16390 + CHAA` `#760`), `decode_firmware_words()` & `parse_firmware_version_words()` (preserving `H9` low byte on 3-component lines like 6000XP `ccaa-1E1515` while keeping 4-digit lines like `FAAB-2525` portal-compatible; wired into `transports/_register_readers.py`).
- **Device integration**: `BaseInverter` and `MIDDevice` expose `apply_device_override()`, `get_profile()`, and `authorize_write()` without breaking any existing 3.x property snapshots (`test_family_baseline.py`).
- **Evidence-as-data (`evidence/*.toml`)**: Masked hardware assertion fixtures (`EG4_OFFGRID-54-CEAA.toml`, `LXP-0-AAAA.toml`, `SNA-16390-CHAA.toml`) validated directly by unit tests.

### Versions & Device Repository (`src/pylxpweb/catalog/`)
- **`devices.json` & `firmware_releases.json`**: Offline-first bundled catalog covering EG4 & Luxpower inverters and brand-agnostic `mid` (**EG4 GridBOSS / Luxpower PowerHub**) aliases.
- **`resolver.py`**: `DeviceCatalog`, `CatalogClient` with ETag-cached GitHub JSON refresh over injected `aiohttp.ClientSession`, strict read-only boundary (never alters write allowlists/codecs), and `FirmwareCheckResult(state="update"|"current"|"unknown")` so unknown devices never falsely report "Up to date".

### Standalone Inverter-Agnostic Battery Package (`src/pylxpweb/batteries/`)
- **`__init__.py`**: Clean public API (`BatteryModbusTransport`, `EG4MasterProtocol`, `EG4SlaveProtocol`, `detect_protocol`, `BatteryData`, `BatteryBankData`) usable with zero inverter or cloud dependency.
- **`validation.py`**: `validate_battery_serial()` & `sanitize_bank_serials()` rejecting `#574`-style garbage/duplicate RS485 slave serials, plus `check_bank_capacity_consistency()` implementing the register-27 modulo-65536 bank capacity cross-check (`pylxpweb#384`).

---

## 2. `eg4_web_monitor` (`v4` Branch)

### Rollback-Safe Additive Config Entry Migration
- **`_config_flow/__init__.py` & `_config_flow/migration.py` & `__init__.py`**: Keeps `VERSION = 3` and bumps `MINOR_VERSION = 2` so v4.0 beta testers can cleanly roll back to 3.6.x without hitting HA's major-version downgrade lock (`#767`). Pure offline, idempotent `migrate_entry_3_1_to_3_2()` retains all 3.6.x keys while seeding `device_overrides`, default-OFF telemetry options, and catalog refresh flags.

### Real Config & Reconfigure Device Profile Override Pane
- **`device_overrides.py` & `_config_flow/options.py` & `strings.json` / `translations/en.json`**: Executable per-device overrides (`model_id`, `grid_type` single/split/three-phase, `pv_string_count` 0–4, `custom_nameplate`, `allow_disruptive_opt_in`) that feed directly into `pylxpweb.schema.resolve_profile()` via `coordinator.get_device_profile(serial)`.

### Unified Local-First `ControlWriteEngine`
- **`write_engine.py` & `coordinator.py`**: 7-stage deterministic write pipeline enforcing:
  1. Executable `DeviceProfile` resolution.
  2. Risk-class + overlay authorization (refused/disputed/installer fields halt without cloud bypass).
  3. Pre-flight idempotency (`#887` / `restarts_device` skips identical writes).
  4. Strictly **local-first** execution in Hybrid mode with automatic **cloud fallback** only on local transport/protocol errors (halting immediately on `WrongDeviceKindError`).
  5. Targeted 1-register readback verification (`#738`/`#794`).
  6. Unified cache seeding.
  7. Bounded OTel `eg4.control.write` span emission.

### Decoupled Battery Association, RS485 Fusion & Batteries-Only Mode (No Inverter)
- **`battery_association.py`**: Validates/sanitizes bank serials (`#574`), preserves 3.6.x device keys & entity `unique_id`s while dynamically updating HA `via_device_id` when a battery moves between inverters (`#836`), and fuses direct RS485 cell-level telemetry onto inverter-reported batteries (`#176`) without duplicate devices.
- **`battery_bus.py` & `_config_flow/battery.py`**: First-class **Batteries Only (No Inverter)** setup option directly in the initial onboarding menu (no inverter and no cloud account required), supporting:
  - Automatic Modbus unit ID discovery when unit IDs are left blank / `"auto"` (scans units `1..16`), or explicit comma-separated IDs.
  - Dedicated **EG4 Battery Bank** summary device (`BatteryBusBankSensor`: bank SOC, voltage, aggregate current, power W, total & remaining capacity Ah, bank min/max cell voltage & cell delta, max temperature, online pack count) alongside per-pack `Battery unit N` devices.
  - Garbage/duplicate RS485 serial filtering (`#574`) via `pylxpweb.batteries.sanitize_bank_serials`.
  - Optional `battery_topology_complete` opt-in (in setup, reconfigure, and options) enabling register-27 verified master-pack SOC & remaining-capacity reconstruction.

### Pure-Local Firmware Catalog Updates
- **`catalog_service.py` & `update.py`**: Wraps `CatalogClient` with HA's injected `aiohttp` session and daily ETag refreshes. Pure-local `EG4FirmwareUpdateEntity` now reports real update availability, release notes, or `None` (`unknown`) instead of falsely showing "Up to date", and strips `INSTALL` when no install path is available.

### Opt-In, Low-Volume OpenTelemetry Pipeline
- **`telemetry.py` & `_config_flow/options.py`**: Zero extra PyPI dependencies; OTLP/HTTP JSON v1.3+ over HA's injected `aiohttp` session; default-OFF tiered opt-in (`off` / `catalog_and_health` / `register_evidence`); pre-release cohort attributes (`is_prerelease`, `prerelease_channel`, `prerelease_number`) for both `eg4_web_monitor` and `pylxpweb`; brand-agnostic `mid` kind; **both FC04 input and FC03 holding** register snapshots/writes/diffs/unknowns; 3-layer `infoForwardUrl` `k=` token & serial scrubber with fail-closed guard; daily raw byte caps (64 KB / 256 KB), SHA-256 dedup, and 3-failure circuit breaker.

---

## 3. Active Parallel Work & Next Milestones
- **`server0` Sibling Session (`4f8e0352a9514741a2e705101500006b`)**: Actively running read-only homelab corroboration (offline OTA pcap CRC/header verification, portal firmware metadata & 4-byte digest matching, live production HA corroboration, and FAAB-27/CEAA static disassembly). Findings will fold directly into `pylxpweb/catalog/firmware_releases.json`, `pylxpweb/schema/overlays.py`, and local OTA protocol docs.
- **Next implementation wave**:
  - Migrate entity platforms (`number.py`, `switch.py`, `time.py`, `select.py`) incrementally onto `coordinator.async_execute_profile_write()` and lift the legacy v3.6 blanket `_offgrid_cloud_only_reason` blocks using `DeviceProfile` once `server0` corroboration completes.
  - Wire `CatalogUpdateService.async_maybe_refresh()` and `EG4TelemetryPipeline.async_flush()` into coordinator background refresh cadence & lifecycle teardown.
  - Implement local OTA push protocol in `pylxpweb` once `server0` confirms the `0x21`/`0x22` CRC/digest contract and encryption flags.
