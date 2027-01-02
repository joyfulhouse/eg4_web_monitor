# EG4 Web Monitor & `pylxpweb` v4.0 — First-Principles Architecture & Requirements Specification

**Author:** Gemini Neon Architecture Review (Parallel Multi-Model v4 Research Track)  
**Date:** 2027-01-01  
**Baseline Audited:** `eg4_web_monitor` branch `v4` (`v3.6.0-beta.3`, 52,886 LOC across `custom_components/eg4_web_monitor/`), `pylxpweb` branch `v4` (`0.12.x`), `llmwiki/` ground-truth ledgers, firmware RE analyses, and GitHub issues `#612`, `#626`, `#658`, `#668`, `#670`, `#705`, `#738`, `#760`, `#767`, `#790`, `#794`, `#798`, `#809`, `#815`, `#817`, `#824`, `#825`, `#859`, `#887`, `#893`, `pylxpweb#350`, `pylxpweb#474`, `pylxpweb#484`.

---

## 1. Executive Summary & v4 North Star

Between v3.0 and v3.6.0-beta.3, `eg4_web_monitor` achieved Platinum quality-scale compliance, multi-transport local polling (Modbus TCP, RS485 serial, WiFi dongle), GridBOSS smart-port control, and rigorous hardware-evidence discipline. However, delivering those capabilities incrementally produced severe structural accretion:

- **17,273 LOC across 5 coordinator files** composed via an **8-mixin / 9-base-class MRO** (`EG4DataUpdateCoordinator`), with 214 methods and 175 distinct `self.*` references in `coordinator.py` alone.
- **8 distinct control write shapes** across the integration (far beyond the original "one router" goal), causing inconsistent link-down routing, manual cache seeding, duplicated optimistic/retention state machines, and invisible library-mediated writes (`llmwiki/10-integration/controls-and-writes.md §0`).
- **Dual-source register drift** (`pylxpweb#484`: 53 holding registers, 16 bits, and 5 scaling entries disagree between `registers/inverter_holding.py`, `constants/registers.py`, and `constants/scaling.py`), compounded by hand-maintained control tables in `control_families.py`, `const/modbus.py`, `const/limits.py`, and per-unit hardcoded gates in `utils.py` and `coordinator.py`.
- **Bus contention and tail latency (`#738`, `#790`, `#794`, `pylxpweb#350`)** where local single-register writes trigger full 2×125-register (8-frame) readbacks behind an unbounded `pylxpweb` lock (`_parameters_cache_lock`), producing ~23 s p95 write latency on busy RS485 buses.

### The Four North Star Pillars for v4.0

1. **Full Local Control at Parity with Cloud:** Every controllable setting with hardware/firmware evidence must work over local Modbus/Dongle without requiring EG4/Luxpower cloud credentials. Cloud becomes an optional mirror/fallback and archive provider, never a mandatory control dependency where local registers exist.
2. **Single Unified Write Pipeline + Composable Service Coordinator:** Replace the 8-mixin MRO with a thin `EG4Coordinator` (<350 LOC) composing explicit, strictly typed domain services, and route **100% of control writes** through one typed, capability/overlay-aware `ControlWriteEngine` enforced by CI AST guards.
3. **Single-Source-of-Truth Register & Device Profile Engine + GitHub-Hosted Catalog:** Consolidate all register definitions, local/cloud parameter names, scaling, bounds, enums, evidence grades, and family/firmware overlays into **one machine-readable schema** paired with a **GitHub-hosted Versions & Device Repository** inside the repo — eliminating `#484`-style drift by construction and allowing pure-local installations to identify devices, select overlays, and detect firmware updates offline.
4. **Phased, Safe Local OTA Firmware Push:** Define the exact protocol gaps, zero-redistribution binary sourcing model, and anti-bricking safeguards required to deliver cloud-independent firmware updates safely.

---

## 2. Forensic Audit of 3.6.x Organic Complexity

### 2.1 The 8-Mixin Coordinator & MRO Fragility

Codebase audit of `custom_components/eg4_web_monitor/` on branch `v4`:

| File | LOC | Classes / Mixins | Methods / Top-Level Funcs | Distinct `self.*` Refs | Core Structural Debt |
|---|---:|---|---:|---:|---|
| `coordinator.py` | 3,099 | `EG4DataUpdateCoordinator` (+8 mixins + `DataUpdateCoordinator`) | 59 methods, 7 funcs | 175 | God-class hub: holds scheduling, transport registry glue, 8 separate write primitives, seed overlays, listener diffing, battery regime writes. |
| `coordinator_mixins.py` | 6,345 | 6 mixins (`DeviceProcessing`, `DeviceInfo`, `ParameterManagement`, `DSTSync`, `BackgroundTask`, `FirmwareUpdate`) | 108 methods, 22 funcs | 142 | Unbounded grab-bag: device projection, cloud side-fetches, circuit breakers, smart-port authority, backoff state, DST, firmware, task teardown. |
| `coordinator_local.py` | 3,845 | `LocalTransportMixin` | 37 methods, 5 funcs | 112 | Duplicates parallel-group construction, parameter reading, and overlay logic separately from `coordinator_http.py`. |
| `coordinator_http.py` | 1,455 | `HTTPUpdateMixin` | 10 methods, 1 func | 59 | Owns **both** HTTP and HYBRID (`_async_update_hybrid_data` delegates into `_async_update_http_data`), creating the notorious "fix landed in LOCAL, missed in HYBRID" defect class. |
| `coordinator_mappings.py` | 2,529 | Pure functions / tables | 45 funcs | — | Duplicated mapping tables alongside `DeviceProcessingMixin` property maps, requiring a 2,111-line contract harness (`test_register_contract_harness.py`) just to detect drift. |
| **Total Coordinator Core** | **17,273** | **8 mixins + 1 god class** | **214 methods, 80 funcs** | — | **Fragile implicit MRO ordering (`HTTP -> Local -> Processing -> ... -> Background -> HA`), transactional `__init__` ordering hazards, `_MixinBase` stub masking real coupling.** |

**Observed failure modes directly caused by this structure:**
- **Implicit MRO hazards:** `HTTPUpdateMixin` and `LocalTransportMixin` must precede processing mixins; `BackgroundTaskMixin` must precede `DataUpdateCoordinator`; `super().__init__(..., config_entry=None)` must defer entry attachment until after fallible registrations.
- **Mode-path divergence:** Parallel groups are constructed in 3 separate places (`coordinator_http`, `coordinator_local` static, `coordinator_local` runtime); `apply_gridboss_overlay()` is called from 3 disconnected lifecycle sites; energy and runtime overlays differ between LOCAL dataclass mappings and CLOUD/HYBRID device-object properties.
- **Untyped mega-dict (`dict[str, Any]`):** `coordinator.data` conflates device runtime, parameters, smart-port authority stamps, error sentinel presence (`"error" in device_data`), battery maps, and side-fetch stores. A missing key causes `EG4BaseSensor` to show `unknown` while `EG4BatteryBankEntity` flips `unavailable` (the `#261`/`#479` flicker root cause and Open Contradiction **C10**).

### 2.2 Complete Audit of the 8 Current Control Write Shapes

Direct AST/grep enumeration of `custom_components/eg4_web_monitor/` on branch `v4` reveals **8 distinct write shapes** (expanding the 5 recorded in `controls-and-writes.md §0.1`):

| # | Write Shape | Concrete Call Sites (`v4` branch) | Who Chooses Transport | What Guarantees Are Lost vs Unified Router |
|---|---|---|---|---|
| 1 | **Shared Router (`async_write_with_cloud_fallback`)** | `number.py` (`_write_parameter`, `_write_voltage_register`, `PeakShavingNumber`, `SystemChargeSOCLimitNumber`), `switch.py` (`_execute_local_with_fallback`), `select.py` (`EG4SmartPortModeSelect`, `EG4BatteryControlModeSelect`), `time.py`, `coordinator.py` (`async_write_battery_control_mode`) | Integration (`utils.py`) | Baseline — but `local_write_blocked_reason` is ad-hoc per caller, `local_values` seeding requires `DualFormSeed` hacks (`#724`), and readbacks trigger full 250-reg sweeps. |
| 2 | **Router Bypasses (direct coordinator primitives)** | `QuickChargeDurationNumber` (`number.py:1135` -> `write_named_parameter` H234); `StartChargePowerNumber` (`number.py:2865` -> `write_raw_parameter` raw H117) | Ad-hoc per entity | Loses link-down short-circuit, standard `local_values` seeding, and (for H234) optimistic retention envelope. |
| 3 | **Switch-Action Library Delegation** | `base_entity.py:1802` `_execute_switch_action` -> `EG4QuickChargeSwitch` (`switch.py:638`), legacy fallback in `EG4WorkingModeSwitch` (`switch.py:1544`) | **`pylxpweb` per method** | Integration cannot tell which transport ran; loses eg4 link-down short-circuit and standard cache seeding; policies conflict across library methods (`enable_quick_charge` is transport-first while `enable_ac_charge_mode` is client-first). |
| 4 | **Direct Library Calls (no eg4 helper)** | `EG4OperatingModeSelect` (`select.py:269` -> `inverter.set_operating_mode`); `EG4DSTSwitch` (`switch.py:1663` -> `station.set_daylight_saving_time`) | **`pylxpweb` per method** | Completely invisible to coordinator primitive audits; bypasses `WrongDeviceKindError` guards, link-down checks, and unified error/optimistic handling. |
| 5 | **Bespoke Verified Single-Register Writers** | `coordinator.write_quick_charge_dongle` (`#745`), `coordinator.write_ac_charge_start_1_verified` (`#766`), `coordinator.write_pv_input_mode_verified` (`#798`) | Custom per-method logic | Proves the pattern that v4 needs (bus-lease live identity check + single-attempt FC06 + readback), but copy-pasted as 300+ LOC of bespoke Python per register! |
| 6 | **GridBOSS Smart-Port Option Writer** | `smart_port_options.py:199` -> `coordinator.write_midbox_options` (Switch, Select, Number, Time) | Local-only (`_midbox_transport`) | Bypasses `async_write_with_cloud_fallback`, implements manual `try/finally` optimistic clearing without `EG4OptimisticEntity` retention, and has no cloud path. |
| 7 | **Direct Cloud-Only Writers (`client.api.control.*`)** | `EG4CloudStoreSwitch` / `EG4SmartLoadSwitch` (`switch.py`), `ACCoupleSOCNumberBase` (`number.py:2011`), `SmartLoadNumber` (`number.py:2011`), `GridSellBackPowerNumber` (`number.py:2628`), `EG4ClearScheduleButton` (`button.py:600`), `_execute_cloud_function_action` (`base_entity.py:2141`) | Hardcoded Cloud | Directly contradicts `DEVICE_OBJECTS_DESIGN_PRINCIPLES.md` (**Open Contradiction C3**); leaves local-only installs permanently unable to control settings whose registers are known. |
| 8 | **Background Non-Entity Writes** | `DSTSyncMixin._perform_dst_sync` (`station.sync_dst_setting()` hourly), `ParallelUpdate._set_eps` (`parallel_firmware.py:121`, direct `client.api.control.enable/disable_battery_backup`) | Calling code | Invisible to entity-based write audits; hourly DST sync is cloud-only even when `clock_discipline.py` already observes H12-H14 locally. |

**Adjudication of Open Contradiction C3 (`client.api.*` vs device methods):**  
Both sides of C3 fail in isolation: calling `client.api.control.*` directly scatters cloud wire semantics across HA entity classes, while calling `BaseInverter.set_*` methods embeds hidden transport-selection rules inside `pylxpweb` (`HybridInverter` dead override, inconsistent client-first vs transport-first policies). **v4 resolves C3 cleanly:** `pylxpweb` exposes a **typed, transport-explicit `RegisterTransport` / `CloudControlAdapter` layer** (no hidden fallback magic inside `BaseInverter.set_*`), and `eg4_web_monitor` executes **all** writes through its single `ControlWriteEngine`, which explicitly chooses between the local `EndpointBusCapability` and the cloud adapter.

### 2.3 Subsystem Friction & Open Issue Root-Cause Synthesis

#### A. `endpoint_bus.py` (1,639 LOC), `#738`, `#794`, `#790`, and `pylxpweb#350`
- **What `endpoint_bus.py` got right:** One HA-scoped `_EndpointBusOwner` per normalized `physical_endpoint_key`, mechanical capability encapsulation (no raw transport leakage), task-reentrant gate with poll/write alternation, and atomic `LatestCompleteRawSnapshotStore` for diagnostics/evidence.
- **Why `#738` & `#794` still exhibit ~23 s p95 write latency (2× FlexBOSS21 + GridBOSS on Waveshare RS485, 5 s poll, 5 m param refresh):**
  1. **Oversized Post-Write Readback:** Changing ONE scalar register (e.g., `H101` charge current) triggers `async_refresh_device_parameters` -> `pylxpweb._fetch_parameters`, which reads **250 holding registers (`H0-124`, `H125-249` = 8 frames)** instead of reading back the **1 written register (1 frame)**!
  2. **Invisible Lock Inversion:** `BaseInverter._fetch_parameters` holds `pylxpweb`'s internal `_parameters_cache_lock` with **no deadline**. Because every write invalidates `_parameters_cache_time`, the 5-minute periodic parameter refresh always runs under that lock in poll class (renewable up to ~30 s), blocking incoming control readbacks outside the endpoint gate's visibility (`#794` diagnosis).
  3. **Concurrent Gather Collision:** `BaseInverter.refresh(include_parameters=True)` runs `asyncio.gather` on the combined input read (`read_all_input_data`, 6.5–9.5 s on a WiFi dongle) *alongside* `_fetch_parameters()`. Those parameter reads queue in poll class behind the combined read; if the combined read exceeds `ENDPOINT_ACQUIRE_TIMEOUT_SECONDS` (10 s), queued parameter reads and writes (fixed 10 s deadline, no renewal) expire with `EndpointAdmissionError` (`#794` items 1 & 3).
  4. **Combined Read vs Inter-Group Yielding (`#790` vs `#794` trade-off):** Re-enabling `read_all_input_data` fixed `#790` (dongle TCP RST every ~5.5 min no longer trips 3-strike link-down in 1 cycle or permanently starves the battery bank), **but** holding the endpoint gate across all ~10 input frames + 7×0.5 s sleeps creates a 6.5–9.5 s unpreemptible turn!
  5. **Host-Wide Gateway Scheduling (`pylxpweb#350`):** Non-pipelining gateways (Waveshare TCP-to-RTU) fail if two `modbus_connection` / `tmodbus` consumers share a TCP gateway without host-owned endpoint arbitration. Also, `BatteryBusCoordinator` sits *outside* `EndpointBusOwner` (only calling `reserve_external_endpoint`), duplicating connection lifecycle and locking.

#### B. `clock_discipline.py` (944 LOC, `#728`)
- Already built cleanly in Phase 0 observe-only mode using a strict port boundary (`pylxpweb.clock.ClockPort` + `EndpointBusClockPort`), per-group scope tracking, monotonic age bounds (`READING_MAX_AGE = 3 h`), and `poll_transaction()` timing inside the bus turn.
- `#893` (Tier A on `ceaa-0709`) now confirms that FC06 writes to `H14`/`H13` update the inverter's live LCD clock — establishing the foundation for opt-in local clock/DST write support in v4 (scoped by firmware overlay), retiring cloud-only `DSTSyncMixin` on local-only installations.

#### C. `energy_provenance.py` (165 LOC) & `consumption_continuity.py` (142 LOC)
- Both modules are well-isolated pure-logic / small-state components that solved real HA Energy Dashboard corruption bugs (`#659`, `#702`, daily-guard midnight rollover).
- **Friction in 3.6.x:** They depend on ad-hoc sideband keys injected into the untyped `coordinator.data` dict (`energy_sample_times`, `consumption_basis`, `energy_evidence`) and import private helpers (`_RESET_DETECTION_THRESHOLD`, `_finite_number`, `_energy_balance`) across `base_entity.py` and `coordinator_mappings.py`. In v4, provenance and basis belong on typed `EnergyReading` / `DeviceSnapshot` dataclasses.

#### D. `#887` (Idempotent Actions) & `pylxpweb#474` (Silent Zero/False Getters)
- **`#887`:** Naive cache-based skip is unsafe because parameter caches refresh hourly by default and miss portal/app/LCD edits. However, **smart idempotency** fits directly into v4's `ControlWriteEngine` (see §3.2): free zero-write elision on every live-read RMW register, configurable `if_changed` mode backed by freshness age or live single-register read for automation-driven scalar writes, and mandatory no-op protection for reboot-triggering registers (`H112`).
- **`pylxpweb#474`:** `get_quick_charge_status`/`get_quick_charge_detail` still return `False` / `0` when registers 233/234 are absent (e.g., `HybridTransport` cloud fallback), and `get_ac_charge_soc_limits` / `get_ac_charge_settings` / `set_ac_charge_soc_limits` hardcode `H67` even on `EG4_OFFGRID` (where `H161` is the active stop register and `H67` reads `0`). v4 fixes both by driving library getters/setters from the overlay-aware register schema and returning explicit errors/`None` rather than fabricated zeros.

---

## 3. First-Principles v4 Target Architecture

### 3.1 Composable Domain-Service Coordinator (Zero Custom Mixins)

Replace the 8-mixin `EG4DataUpdateCoordinator` with a thin `EG4Coordinator(DataUpdateCoordinator[PlantSnapshot])` (**< 350 LOC**) that owns ONLY HA coordinator lifecycle and delegates all domain logic to explicit, dependency-injected services:

```mermaid
flowchart TD
    HA["Home Assistant Platforms<br/>(sensor, number, switch, select, time, button, binary_sensor, update)"]
    COORD["EG4Coordinator<br/>(Thin DataUpdateCoordinator[PlantSnapshot])"]

    subgraph Services["Composable Domain Services (Zero Mixins)"]
        SCHED["EndpointScheduler<br/>(Unified Bus Owner + Yielding Polls + Metrics)"]
        STRAT["AcquisitionStrategy<br/>(LocalStrategy / CloudStrategy / HybridStrategy)"]
        IDENT["DeviceIdentityResolver<br/>(H19 + H0-H1 + H7-H10 + Catalog Profiles)"]
        PSTORE["ParameterStore<br/>(Canonical Typed Store + Freshness + Seeds)"]
        WRITE["ControlWriteEngine<br/>(THE Single Unified Write Pipeline)"]
        ASM["SnapshotAssembler<br/>(Pure Projection + EnergyProvenance + Continuity + SmartPort)"]
        CLOCK["ClockDisciplineService<br/>(Observe + Opt-In Local H12-H14 DST/Trim)"]
        FW["FirmwareService<br/>(Catalog Check + Cloud/Local OTA Orchestrator)"]
        BAT["BatteryAssociationService<br/>(Inverter BMS + Direct RS485 Fusion)"]
    end

    subgraph Library["pylxpweb v1.0 (Single-Source-of-Truth Schema)"]
        SCHEMA["Compiled Register & Profile Registry<br/>(Baseline + Family/Model/FW Overlays)"]
        CAT["GitHub-Hosted Device & Firmware Catalog<br/>(Bundled + ETag-Cached Sync)"]
        TRANS["Transports<br/>(Modbus TCP/RTU, Dongle, Battery RS485, Cloud HTTP)"]
    end

    HA -- "Read immutable PlantSnapshot" --> COORD
    HA -- "Submit typed WriteIntent" --> WRITE
    COORD --> STRAT
    COORD --> ASM
    COORD --> CLOCK
    COORD --> FW
    STRAT --> SCHED
    STRAT --> IDENT
    STRAT --> PSTORE
    STRAT --> BAT
    WRITE --> IDENT
    WRITE --> PSTORE
    WRITE --> SCHED
    IDENT --> SCHEMA
    IDENT --> CAT
    WRITE --> SCHEMA
    FW --> CAT
    FW --> SCHED
    SCHED --> TRANS
```

#### Service Responsibility Boundaries

| Service | Replaces (3.6.x) | Core Invariant / Design Rule |
|---|---|---|
| **`EndpointScheduler`** | `endpoint_bus.py` + `ha_modbus.py` + `BatteryBusCoordinator._poll_lock` | Single HA-scoped owner per `physical_endpoint_key` covering **inverters, GridBOSS, AND direct battery buses**. Supports **inter-group yield checkpoints** inside combined reads so a waiting high-priority write enters between register groups (~0.5 s max wait!) without breaking single-tracked-read failure counting (`#790` + `#738` + `#794` solved simultaneously!). Exposes per-class admission wait & frame RTT histograms in diagnostics. |
| **`AcquisitionStrategy`** | `HTTPUpdateMixin`, `LocalTransportMixin`, HYBRID-in-HTTP delegation | Three explicit implementations of one `AcquisitionStrategy` protocol: `CloudStrategy`, `LocalStrategy`, and `HybridStrategy` (composing `LocalStrategy` + `CloudStrategy` explicitly rather than mutating HTTP dicts in place!). Eliminates 3× parallel-group duplication and ensures `_fetch_parameters` runs **sequentially after** input reads on local endpoints (`#794` item 1). |
| **`DeviceIdentityResolver`** | Scattered checks in `utils.py`, `control_families.py`, `coordinator_mappings.py`, `_features.py` | Produces an immutable `ResolvedDeviceProfile(kind, family, type_code, model_words, firmware_raw, firmware_line, overlay_ids, capabilities)` from live wire/portal observations + GitHub Catalog. Persists live-verified `device_type_code` (after 2 matching reads) without triggering reload. |
| **`ParameterStore`** | `coordinator.data["parameters"]`, `DualFormSeed`, `CloudParamStoreSpec`, `LOCAL_PARAM_SCALE_DIV10`, `_parameters_cache_lock` | Keyed by **`canonical_param_id`** (typed engineering values + raw register words + `ParameterFreshness` metadata). Normalizes local raw ints and cloud strings **at the ingestion boundary** using the active device overlay — entities NEVER see raw vs scaled string discrepancies or `DualFormSeed` collisions! Removes the unbounded `_parameters_cache_lock` stall on targeted single-register reads. |
| **`ControlWriteEngine`** | All 8 write shapes (§2.2) | The **only** module permitted to issue device writes (enforced by CI AST test). See §3.2. |
| **`SnapshotAssembler`** | `DeviceProcessingMixin`, `coordinator_mappings.py`, `energy_provenance.py`, `consumption_continuity.py`, `smart_port_devices.py` | Pure functional assembly from `RawObservation` + `ParameterStore` -> immutable `PlantSnapshot` dataclass. Eliminates key-omission bugs (`#261`) by using typed dataclass fields defaulting to `None`, never absent dict keys. |
| **`ClockDisciplineService`** | `clock_discipline.py` + `DSTSyncMixin` | Unified time/DST engine: observes H12-H14 locally, optionally trims/applies DST locally on verified overlays (`ceaa-0709` `#893` and future proven builds), falls back to portal DST sync only on cloud-only entries. |
| **`FirmwareService`** | `FirmwareUpdateMixin`, `update.py` lock globals, `parallel_firmware.py` | Unifies version checking (Cloud API or GitHub Catalog for pure-local) and OTA execution (Cloud runner or phased Local OTA runner) behind one reload-safe per-serial/per-station lock manager. |
| **`BatteryAssociationService`** | `battery_bus.py`, `battery_migration.py`, `battery_moves.py`, round-robin accumulation | Unified battery registry fusing inverter-reported BMS data and optional direct RS485 bridge data onto canonical serial-based battery devices (§8.2). |

#### Settling Open Contradiction C10 (Unified Availability Contract)
Replace the 22 scattered `def available` overrides with **four declarative `AvailabilityPolicy` rules** shared by all platforms:
1. **`MEASUREMENT_TELEMETRY`** (Inverter/GridBOSS/Battery/Bank sensors, off-grid binary sensor): Available iff `coordinator.last_update_success` AND `device.present` AND `not device.link_down_without_fallback`. A missing/unreadable field produces **`unknown` (`None`)**, NEVER `unavailable` — unifying `EG4BaseSensor` and `EG4BatteryBankEntity` and eliminating `#261` flicker permanently.
2. **`CONTROL_SETPOINT`** (Numbers, Switches, Selects, Times): Available iff `coordinator.last_update_success` AND `device.present` AND `control_spec.supported_by(device.profile)` AND (`route_available(local_or_cloud)`). On pure-LOCAL with link-down, controls may either stay available (to surface clear `HomeAssistantError` on service call) or reflect local-only unavailability consistently across **all** control platforms (including `smart_port_options` and `time`!). Absent parameter state ALWAYS renders **`unknown`**, never fake `False`/`Normal` (`#765`).
3. **`DIAGNOSTIC_OBSERVED`** (`EG4ReportedSettingSensor`, `EG4InverterClockOffsetSensor`, `GeneratorChargeRawSensor`): Available iff `MEASUREMENT_TELEMETRY` AND decoded reading is present and within its monotonic freshness window.
4. **`STATION_SERVICE`** (Station sensors, Cloud-only services): Available iff `coordinator.last_update_success` AND `snapshot.station is not None`.

---

### 3.2 The Single Unified Write Pipeline (`ControlWriteEngine`)

Every control entity (`number`, `switch`, `select`, `time`, `button`, `smart_port_options`, options-flow battery mode, and clock writes) becomes a thin declarative adapter that constructs ONE `WriteIntent` and calls `await coordinator.writes.execute(intent)`.

```mermaid
flowchart LR
    ENT["Entity / Service<br/>WriteIntent(serial, control_id, value, idempotency)"]
    S1["1. Resolve Profile<br/>& Register Overlay"]
    S2["2. Validate Bounds,<br/>Enum & Safety Policy"]
    S3["3. Acquire Logical<br/>Transaction Lock"]
    S4["4. Deterministic<br/>Route Selection"]
    S5["5. Publish Unified<br/>Optimistic State"]
    S6["6. Bus Transaction:<br/>Identity Check +<br/>RMW / Idempotency +<br/>Single-Attempt Wire Write"]
    S7["7. Targeted Readback<br/>(Written Reg Only,<br/>control_admission)"]
    S8["8. Seed Canonical<br/>ParameterStore &<br/>Outage Re-arm"]
    S9["9. Settle Optimistic<br/>or Bounded Retention"]

    ENT --> S1 --> S2 --> S3 --> S4 --> S5 --> S6 --> S7 --> S8 --> S9
```

#### Concrete Data Model & Execution Contract

```python
class WritePolicy(StrEnum):
    ALLOWED_LOCAL = "allowed_local"          # Baseline or family-verified local write
    VERIFIED_FINGERPRINT_LOCAL = "verified_fingerprint_local"  # Live H19+H0-H1+H7-H10 check required (#745/#766/#893)
    CLOUD_ONLY = "cloud_only"                # Local write unverified or absent; cloud allowed
    CONFIRMATION_REQUIRED = "confirmation_required"  # Destructive / generator start / reboot (#705, H112)
    FORBIDDEN = "forbidden"                  # Permanently blocked (e.g., H11 reboot collision)

class IdempotencyMode(StrEnum):
    ALWAYS_WRITE = "always_write"            # Default for explicit UI writes (except RMW identical-word elision)
    SKIP_IF_FRESH = "skip_if_fresh"          # Skip if ParameterStore value matches & age <= freshness_s
    LIVE_CHECK_NOOP = "live_check_noop"      # Read target register in bus turn; skip FC06 if identical (#887)

@dataclass(frozen=True, slots=True)
class WriteIntent:
    serial: str
    control_id: str                          # Canonical ID from Register/Control Schema
    value: Any                               # Typed engineering value (float, int, bool, time, str enum)
    idempotency: IdempotencyMode = IdempotencyMode.ALWAYS_WRITE
    freshness_window_s: float = 60.0
    confirmation_token: str | None = None    # Required when policy == CONFIRMATION_REQUIRED
```

#### Key Guarantees Enforced at Every Stage

1. **Data-Driven Fingerprint Verification (Generalizing `#745`, `#766`, and `#893`):**
   - Instead of writing 150 lines of bespoke Python per verified register (`write_quick_charge_dongle`, `write_ac_charge_start_1_verified`, `write_pv_input_mode_verified`), `ControlWriteEngine` reads the overlay's `verification_requirements`:
     - `DEVICE_KIND`: live `H19` read inside the bus turn (`#846`, refuses GridBOSS↔Inverter mismatch with `WrongDeviceKindError` — **never falls back to cloud**).
     - `EXACT_FINGERPRINT`: live `serial` + `H19` + `H0-H1` + raw `H7-H10` words inside the bus turn (satisfies `#745`, `#766`, `#893`, `#767` with **one** generic engine!).
     - `PRE_READ_KNOWN_BITS`: live pre-read of the target register inside the same bus turn; refuses if unknown high bits are set (`#798` H20 `0x0200`) and executes atomic RMW for bitfields (`H21`, `H110`, `H120`, `H179`, `H233`, `GB-H229`, `GB-H2101`).
     - `SINGLE_ATTEMPT_ONLY`: enforces non-replaying transport (WiFi dongle or zero-retry pymodbus call) and records an `OUTCOME_UNKNOWN` journal entry on ambiguous ACK loss without replaying (`#745`, `#798`, `dongle-emulation.md §4`).
2. **Solving `#738` & `#794` Write Latency by Design:**
   - **Targeted Readback:** After writing register `R`, Stage 7 reads **only register `R`** (1 Modbus frame, ~40–400 ms) inside `control_admission()` — NEVER a 250-register (8-frame) full sweep and NEVER waiting behind a background `_parameters_cache_lock`!
   - **Inter-Group Yielding in `EndpointScheduler`:** `read_all_input_data` yields between its 4–8 input register groups (still tracked as one logical poll for link-down counting!). A waiting write takes the bus in **≤ 1 frame time (~0.1–0.5 s)** instead of waiting 6.5–9.5 s for a full dongle poll!
3. **Solving `#887` (Safe Idempotent Actions):**
   - **Bitfield RMW registers (all switches, modes, smart-port options):** Stage 6 already reads the live register inside the bus transaction; if `new_raw == current_raw`, the FC06 frame is **always skipped** (zero flash wear, zero EG4 set-log spam, zero staleness risk!).
   - **Scalar writes (numbers, schedules):** Default `ALWAYS_WRITE` preserves deterministic UI overrides even if the 60-minute cache is stale; automations can pass `if_changed: true` (or configure per-entry automation idempotency `LIVE_CHECK_NOOP` on local transports — 1 cheap local FC03 read before FC06 — or `SKIP_IF_FRESH` within a tight configurable window like 30–60 s on cloud).
   - **Reboot-on-write safety (`H112`):** Registers tagged `side_effect: REBOOTS_ON_WRITE` (`#893` finding!) unconditionally refuse identical-value writes AND require `CONFIRMATION_REQUIRED`.
4. **Unified Optimistic State & TTL Convergence:**
   - Replaces `EG4OptimisticEntity._optimistic_state`, `_optimistic_value`, `_pending_state`, `QUICK_CHARGE_OPTIMISTIC_TTL`, and `smart_port_options.py` manual `try/finally` with ONE `OptimisticTracker` inside `ParameterStore` keyed by `(serial, control_id)` with a single `RETAINED_OPTIMISTIC_TTL = 300.0` s. Eliminates the `#296` / `controls-and-writes.md §5.2` coupled-TTL trap forever.
5. **Cloud Fallback & Representation-Neutral Seeding:**
   - If local fails with a transport error (NOT `WrongDeviceKindError`, `SafetyRefusalError`, or `OUTCOME_UNKNOWN`) and cloud is configured, Stage 4 routes to the cloud adapter (which translates canonical engineering value -> portal `holdParam`/`valueText` or `writeTime` using the same schema). Stage 8 seeds `ParameterStore` by canonical ID, and marks `outage_verification_pending` if the local link was down (`#724`).

---

## 4. Full Local Control Parity Audit (North Star #1)

Every currently cloud-only or cloud-restricted control and feature in `eg4_web_monitor` 3.6.0-beta.3 audited for its concrete path to full local parity in v4.0:

### 4.1 Controls Currently Cloud-Only Across All Families

| Control / Feature | Current 3.6.x Implementation | Target Register(s) | Current Evidence Status | Concrete Path to Full Local Parity in v4 |
|---|---|---|---|---|
| **Inverter Smart Load Switch** (`EG4SmartLoadSwitch`) | Cloud-only (`EG4CloudStoreSwitch`), H179 b13 placeholder blocked | `H179 b13` (`FUNC_SMART_LOAD_ENABLE`) | **`#893` Tier B LCD-verified on 12000XP `ceaa-0709`** (`1536 -> 9728 -> 1536`, XOR `0x2000` = b13!); `portal-correlated` on SNA PRO-EU (`#760`); unpinned on hybrids. | **Unlock local in v4.0** for `ceaa-0709` via fingerprint overlay. Run 1 authorized portal toggle + raw H179 read on FlexBOSS21/18kPV to unlock hybrids & LXP globally. |
| **Inverter Smart Load Numbers** (5 entities: Start/End Volt, Start/End SOC, Start PV Power) | Cloud-only (`SmartLoadNumber`, `client.api.control.write_parameter`) | `H213` (Start V, ÷10), `H214` (End V, ÷10), `H215` (Start SOC, %), `H216` (End SOC, %), `H217` (Start PV Power, ÷10 kW) | **`#893` Tier A verified on `ceaa-0709`** for `H213`, `H214`, `H217`! **`#760` H0-H255 dump** binds all 5 (`H213-H217`) on `CHAA-0606`! | **Unlock `H213`, `H214`, `H217` locally on `ceaa-0709`** in v4.0. Capture 1 portal change of `H215`/`H216` (SOC mode) + hybrid check to unlock all 5 locally across families. |
| **Inverter AC Couple SOC Numbers** (`ac_couple_start_soc`, `ac_couple_end_soc`) + **AC Couple Voltage** (new) | Cloud-only (`ACCoupleSOCNumberBase`, `local_write=∅`, 0–101/255 sentinel `#768`) | `H220` (Start SOC), `H221` (End SOC), `H222` (Start V, ÷10), `H223` (End V, ÷10) | **`#893` Tier A verified `H222`/`H223`** on `ceaa-0709`; **`#760` dump** binds `H220=50`, `H221=90`, `H222=500`, `H223=540` on `CHAA-0606` (overlapping LSP bits on portal dump). | Add `H220-H223` to canonical register schema (`H222`/`H223` unlockable locally on `ceaa-0709`). Capture 1 portal change of `H220`/`H221` (including `101` & `255` sentinel readback `#768`) to unlock local writes across families. |
| **Clear AC Charge / AC First Schedule Buttons** (`EG4ClearScheduleButton`) | Cloud-only (`button.py:600`, writes `00:00` via `write_parameter`) | `H68-H73` (AC Charge), `H152-H157` (AC First) | **`#893` Tier A verified all 12 registers** (`H68-H73`, `H152-H157`) on `ceaa-0709`; `portal-correlated` on hybrids/LXP/SNA. | **Unlock locally in v4.0** by routing Clear Schedule through `ControlWriteEngine` as a transactional batch of packed `0x0000` writes whenever the underlying schedule's registers allow local writes! |
| **Station DST Switch & Hourly DST Sync** (`EG4DSTSwitch`, `DSTSyncMixin`) | Cloud-only (`station.set_daylight_saving_time`, `station.sync_dst_setting`) | `H12-H14` (`HOLD_TIME`: month/year-2000, hour/day, sec/min) | **`#893` Tier A verified FC06 write to H14/H13 updates inverter LCD time** on `ceaa-0709`; `portal-correlated` on all 13 dumps (`#728`). | **Promote `ClockDisciplineService` to opt-in Phase 1 local clock/DST writes** on verified firmware overlays (starting with `ceaa-0709`, then 1 guarded FC06/FC16 capture on `FAAB-27` and `EAAB`). Replace cloud DST sync automatically on pure-LOCAL entries! |

### 4.2 Controls Currently Blocked to Cloud-Only on Specific Families/Models

| Control Group | Current 3.6.x Gate | Evidence Now Available | v4.0 Local Parity Action |
|---|---|---|---|
| **EG4 Off-Grid (`12000XP` `ceaa-0709`) Numbers & Schedules** | Blocked fail-closed (`#558`/`#570`) EXCEPT `H68` (`#766`) | **`#893` verified 29+ registers Tier A/B** (see §5.4!) | **Unlock 29+ registers locally** via `VERIFIED_FINGERPRINT_LOCAL` overlay for `EG4-15KXP` / `ceaa-0709` once `#893` raw logs/dumps are archived! |
| **EG4 Off-Grid Quick Charge (`6000XP` `ccaa-1515` vs `12000XP` `ceaa-0709`)** | `6000XP` `ccaa-1515` dongle-only H234 (`#745`); `12000XP` cloud-only (`H233` rejected in CEAA firmware) | `#745` proven on `ccaa-1515`; CEAA `H233` rejection `firmware-proven`; `H234` untested on `ceaa-0709` (`#893` Not Tested). | Keep `H234`-only overlay on `ccaa-1515` (extend to Modbus RTU/TCP once single-attempt transport is proven). Ask `#893` reporter for a single safe `H234` capture on `ceaa-0709` to settle 12000XP local Quick Charge. |
| **PV Input Mode (`H20`)** | Refused on ALL off-grid (`#815`), refused on Modbus TCP/RTU, refused on non-`FAAB-27` LXP (`#798`) | **`#893` Tier B verified H20 = `0/3/4`** on `ceaa-0709` matching `CEAA-05` firmware menu! `EAAB-2A2B` still has unknown `0x02` high byte (`#798`). | **Unlock XP 3-option enum (`0="DC source input"`, `3="Same for 2 MPPTs"`, `4="PV1 & PV2 independent"`)** on `ceaa-0709` (read everywhere on XP, local write on verified overlay). Keep `EAAB-2A2B` read-only until `0x02` high byte is decoded. |
| **SNA PRO-EU 6.5K (`H19=16390`, `CHAA-0606`)** | Read-only (`UNKNOWN` family, `#760`) | **`#760` Rungs 2–4 complete dumps D1–D5** proving `H168` (AC Charge Current, BMS-measured!) and `H161` (AC Charge End SOC + mirrored `H67`). | Create dedicated `SNA_PRO_EU` / `CHAA-0606` profile overlay (single-phase, NOT `EG4_OFFGRID`) unlocking **H168** and **H161** locally in v4.0 (after fixing `pylxpweb` H168 scaling conflict). |
| **LXP 3.6K (`H19=0`, `AAAA-221D`)** | All 35 controls unavailable (`#767`) | **`#767` full H0-H124 + H125-H249 dumps + portal discharge graph** proving `H105`, `H21 b10`, `H83`, `H84-H85` physical operation! | Support **composite fingerprint matching** (`H19==0 & H0==6822 & H1==1 & fw==AAAA-221D`) in `DeviceIdentityResolver` to unlock the proven control subset locally! |
| **GridBOSS Generator Charge (`GB-H194-198`, `GB-H224-228`)** | Read-only raw diagnostics (`#705`, `generator_charge.py`); no writes in any mode | Reporter table (`#705`) + DevTools endpoints `genQuickStart`/`genStop`/`genStatus`. Missing: form payload/response + before/after raw local dongle dumps for `H224-H228`. | Keep `GB-H225` remote start strictly gated (`CONFIRMATION_REQUIRED`, no optimistic state). Unlock `GB-H194-H198`, `GB-H226`, `GB-H228` locally once 1 controlled before/after raw dump confirms scales & `GB-H226` bit-sharing safety. |

### 4.3 Genuinely Cloud-Only Features (No Direct Local Register) & Local Parity Strategy

| Feature | Why Cloud-Only Today | Local Parity Strategy for v4 |
|---|---|---|
| **Firmware Update Detection & Push** (`update.py`, `parallel_firmware.py`) | Queries portal `checkUpdates` / `standardUpdate/run` | **Solved by North Star #2 (GitHub Catalog for local update detection) + North Star #3 (Phased Local OTA Push).** |
| **Portal Event Log / `last_event` / `fetch_events`** (`#327`) | Portal stores out-of-band historical fault/warning log | **Local Parity Equivalent:** Synthesize local `last_event` & HA event-bus emissions on edge transitions of `I60-I61` (inverter fault), `I62-I63` (inverter warning), and `I99-I100` (BMS fault/warning), persisted in HA Recorder! Keep `fetch_events` explicitly cloud-only. |
| **Station Entities & Cloud Parallel Groups** | Portal aggregates plant totals across inverters | **Already mostly local:** `LocalStrategy` synthesizes parallel groups from `I113`/`H112` + GridBOSS totals. Add optional synthetic station roll-up in pure-LOCAL mode for feature parity. |
| **Off-Grid Backup-Output Split** (`smart_load_power`, `grid_load_power`, `eps_load_power`) | Computed/reported by cloud; `I232` unproven off-grid | **Honest Hardware Boundary:** Document as cloud-supplemental unless firmware RE traces the producer to an FC04 slot. Never fabricate from `I129-I130` (combined backup legs). |
| **Historical Backfill** (`reconcile_history`, `import_historical_data`) | Reads years of vendor cloud archive | **Inherent Cloud Archive:** No local inverter stores multi-day hourly history; HA Recorder is the local archive. |

---

## 5. Cross-Firmware & Cross-Family Register Evidence Synthesis

### 5.1 Baseline + Overlay Layered Model

Evidence from `pylxpweb/docs/registers/{REGISTERS.md,FAMILIES.md}`, `llmwiki/40-hardware/{registers.md,gridboss.md,firmware-re.md}`, firmware traces (`OFFGRID_GENERATOR_REGISTERS.md`, `OFFGRID_EPS_REGISTERS.md`, `HYBRID_EPS_REGISTERS.md`), and issues `#612`–`#893` proves a crisp architectural law:

> **Law of EG4/Luxpower Register Maps:**
> 1. **DeviceKind (`INVERTER` vs `GRIDBOSS`)** is a hard top-level boundary — GridBOSS reuses 74 input and 51 holding addresses with incompatible semantics (`GB-H20`, `GB-H224-280`). Zero inheritance crosses `DeviceKind`.
> 2. **Inverter Holding Locations** are shared across every observed inverter family (no setting has moved address across 460 shared addresses — only functional routing shifts, e.g., `H67` vs `H161`, `H233` vs `H234`, and `H120 b4` vs `H179 b10`).
> 3. **Units, Bounds, Enums, Bit Meanings, Absent Inputs, and Side Effects follow the Firmware Line & Build** (`FAAB-27`, `CEAA-0709`, `CCAA-1515`, `EAAB-2A2B`, `CHAA-0606`, `AAAA-221D`, `IAAB-16`), NOT just the coarse family enum (`EG4_HYBRID` / `EG4_OFFGRID` / `LXP`).

Therefore, v4 models every device with a **4-layer deterministic inheritance stack**:
`DeviceKind` (`INVERTER` | `GRIDBOSS`) → `Baseline Schema` → `Family Overlay` (`EG4_HYBRID` | `EG4_OFFGRID` | `LXP` | `SNA_PRO_EU`) → `Model/Firmware Overlay` (matched by `H19` + `H0-H1` + `firmware_line`/exact raw `H7-H10`).

### 5.2 Confirmed Consistent Baseline Registers (Inverter Baseline)

Registers confirmed consistent in location and encoding across `EG4_HYBRID` (`FAAB`), `EG4_OFFGRID` (`CEAA`/`CCAA`), `LXP` (`EAAB`/`FAAB`/`AAAA`), and `SNA PRO-EU` (`CHAA`) — safe as the shared inverter baseline (subject to per-overlay write policy):

| Space | Register(s) | Canonical Semantic | Encoding / Scale | Highest Evidence Across Families |
|---|---|---|---|---|
| **Input** | `I0` | Operating state / device status enum | U16 enum | `live-confirmed` (hybrid), `documented` (off-grid/LXP) |
| **Input** | `I1`, `I2` | PV1 / PV2 voltage | 0.1 V | `live-confirmed` (hybrid), `documented` (all); note `I3` PV3 absent/0 on 2-MPPT models |
| **Input** | `I4`, `I5` | Battery voltage (0.1 V), SOC (lo byte %) / SOH (hi byte %) | U16 / packed bytes | `live-confirmed` (hybrid), `owner-reported` (12000XP/CHAA) |
| **Input** | `I7`, `I8` | PV1 / PV2 power | W | `live-confirmed` (hybrid), `documented` (all) |
| **Input** | `I10`, `I11`, `I12`, `I15`, `I16`, `I17`, `I18`, `I19` | Charge/discharge power, Grid R volt, Grid freq (0.01 Hz), Inv power, Rectifier power, RMS current, PF (2-branch decode!) | W / 0.1 V / 0.01 Hz / 0.01 A / 0.001 | `live-confirmed` / `portal-correlated`; fix `I19` 2-branch PF decode (`#463`) |
| **Input** | `I20`, `I23`, `I24` | EPS R voltage (0.1 V), EPS freq (0.01 Hz), EPS active power (W) | U16 | `firmware-proven` (`FAAB-27`, `ceaa-0709`), `live-confirmed` (`CHAA-0606`) |
| **Input** | `I26`, `I27` | Export / import power (`PtoGrid`, `PtoUser`) | W | `live-confirmed` (hybrid), `documented` (all) |
| **Input** | `I28-I29`, `I31-I37`, `I40-I43`, `I46-I59` | Daily (U16) & Lifetime (U32 lo-first) PV1-2, Inv, AC-Charge (`Erec`), Chg, Dischg, EPS, Export, Import energy | 0.1 kWh | `live-confirmed` / `portal-correlated`; `I30`/`I44-45` PV3 gated by MPPT count |
| **Input** | `I60-I63`, `I64-I70` | Fault/Warning U32 bitmaps, Temps (`I67` `0x7F` sentinel!), Running time (U32 s) | U32 / S16 / °C / s | `portal-correlated` / `lineage-inferred` |
| **Input** | `I80-I84`, `I95-I108`, `I113` | BMS type, limits (`I81/I82/I98` **0.1 A**!), permissions (`I95`), capacity, cells (`I101-I104`), cycles, T1, parallel cfg | Mixed (see `I81/82/98` LXP cloud ÷10 fix `#461`) | `live-confirmed` (hybrid), `owner-reported` (12000XP/CHAA) |
| **Input** | `I121`, `I122`, `I195`, `I196` | Generator voltage/freq & L1/L2 voltage | 0.1 V / 0.01 Hz | `firmware-proven` (`ceaa-0709`, `ccaa-xx15`, `FAAB-27`) |
| **Input** | `I129`, `I130` | EPS L1 / L2 active power (split-phase models) | W | `firmware-proven` (`ceaa-0709`, `FAAB-27`) |
| **Input** | `I153`, `I170` | AC-couple power, Total output/load power | W (I170 signed; I153 signedness open) | `firmware-proven` (`ceaa-0709`, `ccaa-xx15`) |
| **Holding** | `H0-H1`, `H2-H6`, `H7-H10`, `H15`, `H19` | Model word, Serial (ASCII), Firmware code (raw H7-H10!), Modbus addr, Device type code | Raw / ASCII / U16 | `firmware-proven` / `live-confirmed` (note `H0 b5-7` rating code meaning is type-code scoped) |
| **Holding** | `H12-H14` | Wall clock (`HOLD_TIME`: H12 mo/yr-2000, H13 hr/day, H14 sec/min) | 3× packed bytes | `portal-correlated` (13 dumps) + `#893` Tier A write-verified on `ceaa-0709` |
| **Holding** | `H21` (except b7) | Function enable word 1 (`b0` EPS, `b9` Normal/Standby, `b10` Forced Dischg, `b11` Forced Chg, `b12` ISO, `b15` Feed-in) | Bitfield | `live-confirmed` / `#893` Tier B (`b9`, `b12`) / `#767` (`b10`); **overlay b7 off-grid!** |
| **Holding** | `H68-H73`, `H76-H81`, `H84-H89`, `H152-H157`, `H209-H212`, `H256-H259`, `H269-H274` | All daily schedule windows (when feature exists on family) | Packed `(min << 8) \| hr` | `firmware-proven` (`FAAB-27`/`CEAA`/`CCAA`), `#893` Tier A/B (H68-73, H152-157, H256-259), `#760` (H68, H152), `#859` (H68-89, H209-212, H269-274 on `EAAB-2A2B`) |
| **Holding** | `H90`, `H91`, `H99`, `H100`, `H101`, `H102`, `H105`, `H119`, `H125`, `H144`, `H146`, `H158`, `H159`, `H160`, `H162`, `H168`, `H169`, `H194-H198`, `H201`, `H202`, `H213-H217`, `H220-H223`, `H227`, `H228`, `H237`, `H253`, `H254` | Core voltage (0.1 V), current (1 A), SOC (%), power/offset, hysteresis, and discrete EPS V/Hz settings | 0.1 V / 1 A / 1% / W / 0.1 min | Baseline location & encoding consistent across `#893` (`ceaa-0709`), `#760` (`CHAA-0606`), `#767` (`AAAA-221D`), `#570` (`FAAB-27`) — **bounds & write policies come from overlays!** |
| **Holding** | `H110` (`b0, b1, b2, b3, b4, b7, b10, b14, b15`) | System function word (`b0` PV Grid Off, `b1` Fast Zero Export, `b3` Shared Bat, `b4` Charge Last, `b7` Buzzer, `b10` Take Load Together, `b14` Green/Off-Grid, `b15` Bat ECO) | Bitfield (unknowns `b5,b6,b8,b9,b11-13` decode-only!) | `hardware-toggle-proven` (`b10`, `b14` on 18kPV) + `#893` Tier B (`b0, b3, b7, b14, b15` on `ceaa-0709`) |
| **Holding** | `H179` (`b3, b7, b9, b10, b11, b12, b13, b14, b15`) | Extended function word (`b3` PV Sell Only, `b7` Grid PS, `b9/b10` Bat Chg/Dischg Ctrl, `b11` AC Couple, `b12` PV Arc, `b13` Smart Load, `b14` RSD inv, `b15` Grid Always On) | Bitfield (unknowns `b0-2,b4-6,b8` decode-only!) | `hardware-toggle-proven` (`b3`, `b15` hybrid) + `#893` Tier B (`b11, b12, b13, b14, b15` on `ceaa-0709`) — **overlay `b9/b10` link on `FAAB-27` (`#809`) & `b13` write gate on hybrids!** |
| **Battery** | `B5002+30n` (`B+1..B+15`, 4 slots max `B5002-B5121`) | Per-pack BMS telemetry (`B+14` temp cell #, `B+15` volt cell #) | Standardized 30-reg stride | `live-confirmed` (hybrid), `owner-reported` (`B+6` on 6000XP); 4-slot ceiling (`#258`) |

### 5.3 Complete Overlay Evidence Matrix (Registers Requiring Family / Model / Firmware Overlays)

Every register where baseline inheritance FAILS or requires an explicit family/model/firmware overlay:

| Register(s) | Overlay Axis | Baseline (`EG4_HYBRID` / `FAAB-27`) | Divergent Family / Firmware Overlay | Evidence Source & Grade | Required v4 Overlay Behavior |
|---|---|---|---|---|---|
| **`GB-I*`, `GB-H20`, `GB-H224-280`, `GB-H2101`** | **DeviceKind** | Inverter runtime & settings | **GridBOSS (`H19=50`, `IAAB-1300`/`IAAB-1600`):** 74 distinct inputs, 51 distinct holdings (`GB-H20` 4×2-bit smart port modes, `GB-H229` enables, `GB-H230-317` port options, `GB-H2101` based-on, `GB-H194-198`/`H224-228` gen settings) | `firmware-proven` (`IAAB-16`), `hardware-toggle-proven` (`GB-H229 b13`, `GB-H2101 b2/b4`), `gridboss.md`, `#705` | Hard `DeviceKind.GRIDBOSS` namespace; never mix inverter names/writes (`#827`, `#846`). |
| **`H20`** (PV Input Mode) | **Enum + High Byte + Bounds** | `FAAB-27`: whole word `0–7` (8 PV combinations), high byte `0` | • **`CEAA-05`/`ceaa-0709` & `CCAA-xx15` (12000XP/6000XP):** `0–4` (`0`="DC source input", `3`="Same for 2 MPPTs", `4`="PV1,PV2,independent"; `1,2` remapped to `4`, `≥5` refused).<br>• **`LXP-LB-BR` `EAAB-2A2B` (`#798`):** low byte `0–7`, high byte **`0x02`** (unknown meaning; persisted across 3-phase→2-phase + shared-bat changes!). | `firmware-proven` (`FAAB-27`, `CEAA-05`, `CCAA-xx15`), `#893` Tier B (`ceaa-0709`), `#798` owner captures, `#815` | Per-firmware enum table + high-byte policy: unlock 3-option XP enum on `ceaa-0709`; mask `0x02` for display-only & **refuse writes** on `EAAB-2A2B` until `0x02` is understood. |
| **`H66`** (AC Charge Power) | **Units + Bounds** | `EG4_HYBRID`: `0.1 kW` steps (`0–150` = `0–15.0 kW`, `pylxpweb#273` capped 10 kW for safety) | • **`EG4_OFFGRID` (`12000XP`/`6000XP`) & `SNA PRO-EU` (`CHAA-0606`):** `0–100` (`≥101` exception 03 in CEAA/CCAA firmware); portal shows `100` -> **percent fits** (`#817`).<br>• **`LXP 3.6K` (`AAAA-221D`, `#767`):** reads `100` in H66/74/82/103 -> percent fits.<br>• **`LXP-LB 10K/12K` (`#603`/`#668`):** `0.1 kW` fits (`H74/H103` read `120`/`121`). | `firmware-proven` (limit 0–100 CEAA/CCAA), `portal-correlated` (`#760`, `#817`), `inferred` (percent unit) | Overlay `unit` & `scale` per firmware/model (`0.1 kW` vs `%`). Keep off-grid write cloud-only until `#817` confirms `%` with 1 owner check. |
| **`H67` vs `H161`** (AC Charge Stop SOC) | **Active Register + Mirroring** | `EG4_HYBRID` & `LXP`: **`H67`** stops AC charge (`0–101%`); `H161` inert/read-only (confirmed on 18kPV + FlexBOSS21 `#570`) | • **`EG4_OFFGRID` (`CEAA`/`CCAA`):** **`H161`** (`20–100%`, `≥H160`) stops AC charge; `H67` has **no write handler** and reads `0`.<br>• **`SNA PRO-EU` (`CHAA-0606`, `#760`):** Portal edit writes **both `H161` and `H67`** identically (`100->95->100`).<br>• **`LXP-LB-EU 12K` (`FAAB-2525`, `#668`):** `H67` stops charge; rejects `H67 ≤ H160` (`REMOTE_SET_ERROR`). | `firmware-proven` (`CEAA`/`CCAA`), `hardware-toggle-proven` (`#570`, `#760` D4-D5), `portal-correlated` (`#668`) | Overlay routes logical `ac_charge_stop_soc` to `H67` (hybrid/LXP) or `H161` (off-grid/`CHAA-0606`), fixing `pylxpweb#474`! Never hardcode cross-field inequality without firmware proof. |
| **`H177` & `H176`** (Max Gen / Grid Input Power) | **Units** | `EG4_HYBRID` & `LXP-EU 12K`/`LXP-LB 10K`: **`0.1 kW`** (`120` = 12.0 kW; `H176=65535` = no limit) | • **`EG4_OFFGRID` (`ceaa-0709`, `#893`) & `SNA PRO-EU` (`CHAA-0606`, `#760`):** **`H177` is `1 W`** (`15000` = 15 kW, `7370` = 7.37 kW)! **`H176` is `0.1 kW`** (`240` = 24.0 kW on `ceaa-0709`; `90` = 9 kW on `CHAA-0606`; older `ceaa-0507` portal showed `2400`). | `#893` Tier A (`H177=15000->14900`, `H176=240->239`), `#760` dump (`H177=7370`, `H176=90`), `FAMILIES.md` | Explicit `scale` overlay: `H177` scale `1 W` on `CEAA`/`CHAA`, `0.1 kW` on `FAAB`/`EAAB`. `H176` scale `0.1 kW` (check `ceaa-0507` separately). |
| **`H115`, `H134`** (Freq Derate Start) | **Units + Writability** | `EG4_HYBRID` & `LXP 10K/12K`: **`0.001 Hz`** (`60040` = 60.04 Hz, `50250` = 50.25 Hz) | • **`SNA PRO-EU` (`CHAA-0606`, `#760`):** **`0.01 Hz`** (`5020` / `4980` at 50 Hz).<br>• **`CEAA-05`/`CCAA-xx15`:** No write handler; reads `0`. | `portal-correlated` (`#760`, `#603`, `#668`), `firmware-proven` (absent handlers CEAA/CCAA) | Overlay `scale` (`0.001 Hz` vs `0.01 Hz`) and `writable=False` on `CEAA`/`CCAA`. |
| **`H158`, `H159`, `H160`** (AC Charge Thresholds) | **Bounds + Exposure** | `FAAB-27`: `H158` `400–570` (40–57 V), `H159` `480–590`, `H160` `1–90%` (`H160` shown on hybrid + `type_44_with_faab_27` `#859`) | • **`CEAA`/`CCAA`:** `H158` **`384–570`** (38.4–57.0 V, `≤H159`), `H159` `480–590` (`≥H158`), `H160` **`1–90%`** (0 rejected with exc 03!).<br>• **`LXP` (non-`FAAB-27`):** `H160` write untested (`#668`). | `firmware-proven` (`#570` CEAA/CCAA), `hardware-toggle-proven` (`#570` hybrid), `#893` Tier A (`H158`/`H159`), `#859` | Overlay `min_value`/`max_value` per firmware line (`38.4 V` on XP vs `40.0 V` on hybrid; `min=1%` globally for `H160`). |
| **`H101`, `H102`, `H105`, `H116`, `H168`, `H169`** | **Bounds + Constraints + Scale Fix** | `H101/102` max `250 A` (hybrids read 250 A; library had wrong 140 A cap!), `H105` `0–100%` (5% & 95% stored `#713`/`#603`), `H116` `50 W` min EG4 | • **`LXP`:** `H116` accepts `0 W` (`#628`).<br>• **`CHAA-0606` & `ceaa-0709`:** `H168` AC charge current is **`1 A`** (fixes `pylxpweb#484` `PARAMETER_SCALING` `SCALE_10` bug!), `0–140 A`.<br>• **`ceaa-0709` (`#893`):** `H169` On-Grid EOD Volt must stay ≥2 V below `H158`. | `live-confirmed` (`H101/102`), `#760` Rung 1 (`H168`), `#893` Tier A (`H101/102/168/169`), `#628`, `#603`, `#713` | Fix `H168` scale to `NONE` (1 A) in `pylxpweb`; raise `H101/102` max to model-rated ceiling (`≥250 A` hybrid, `140 A` CHAA/LXP); overlay `H116` min `0 W` on `LXP`. |
| **`H21 b7`** (AC Charge Enable) | **Inert Bit** | `EG4_HYBRID` & `LXP`: enables AC Charge mode | **`EG4_OFFGRID` (`CEAA`/`CCAA`):** Stored in RAM/flash, **never read by ARM→DSP mapper** (inert!). AC Charge is governed by `H120 b1-3` + `H68-H73`. | `firmware-proven` (`#570` disassembly), live confirmed `#563` | Suppress `ac_charge` switch on `EG4_OFFGRID`; expose `H120 b1-3` (`AC Chg Based On`) instead! |
| **`H120` & `H179 b9/b10`** (Charge / Discharge Mode Control) | **Bit Semantics + Coupling** | `FAAB-27`: `H179 b9` (charge) & `b10` (discharge) select SOC/Volt — **static analysis shows `FAAB-27` always stores `b9 == b10` (`#809`)**! `H120 b1-3` mapped as 3 options `0/1/2`. | • **`ceaa-0709` (`#893` Tier B):** `H120 b1-3` is a **6-value enum** (`0=Disable, 1=Time, 2=Bat Volt, 3=Bat SOC, 4=Bat Volt+Time, 5=Bat SOC+Time`), **`H120 b4` is Discharge Control (`1=Use SOC`)**, `H120 b7` is Gen Charge Type (`1=Use SOC`).<br>• **`CHAA-0606` (`#760`):** `H120 = 154` has `BIT_AC_CHARGE_TYPE = 5` (matching `#893`!). | `#893` Tier B (`ceaa-0709`), `#760` (`CHAA-0606`), `#809` (`FAAB-27` firmware analysis) | **Critical finding:** On `ceaa-0709`, Discharge Control SOC/Volt lives in **`H120 b4`** (and `H120 b1-3` is 0..5, not 0..2)! Do not blindly reuse `H179 b10` on `ceaa-0709` without checking if `H179 b10` is even active there. Investigate `#809` on `FAAB-27` with 1 live toggle. |
| **`H233` & `H234`** (Quick Charge) | **Absent Register + Side Effect** | `EG4_HYBRID` & `LXP-LB`: `H233 b0` starts/stops, `H234` sets duration (minutes) | • **`CEAA` (`12000XP`):** `H233` **unimplemented** (returns Modbus ILLEGAL DATA ADDRESS).<br>• **`CCAA` (`6000XP`, `#745`):** `H233` exists (b1-2 only, no b0 consumer); writing **`H234 = 1..60` alone starts charging**, `0` stops! | `firmware-proven` (`CEAA`/`CCAA`), `hardware-toggle-proven` (`#745` `ccaa-1515`), `live-confirmed` (`FAAB`) | Overlay `quick_charge_strategy`: `PAIRED_H233_H234` (hybrid/LXP), `STANDALONE_H234` (`ccaa-1515`), `CLOUD_ONLY` (`CEAA` until H234 tested). |
| **`H11`** (Reset / Reboot) | **Hazardous Collision** | 18kPV table: `b7` reboot, `b5` BMS charge switch | 6000XP table: **`b5` reboot** | `asserted-unverified` (conflicting tables) | **`WritePolicy.FORBIDDEN` globally** — never expose or write `H11`. |
| **`H112` & `H0 b9:8`** | **Side Effects** | `H112` Master/Slave/Parallel type; `H0 b9:8` Battery Type | **`#893` (`ceaa-0709`):** **Every write to `H112` restarts the inverter, even with an unchanged value!** Changing `H0 b9:8` cascades writes into `H99`, `H120`, `H147`, `H204`! | `#893` Tier B/C live observation on `ceaa-0709` | Tag `H112` `REBOOTS_ON_WRITE` (`FORBIDDEN` or `CONFIRMATION_REQUIRED`, never auto-written). Tag `H0` read-only. |
| **`H606`** (Weekly vs Buzzer ExCfg) | **Address Reuse** | `FAAB-27`: part of weekly forced-charge schedule (`H500-H723`, reads `0`) | **`ceaa-0709` (`#893` Tier B):** `H606` (`0/1`) is **Buzzer On ExCfg Enable**! | `firmware-proven` (`FAAB-27`), `#893` Tier B (`ceaa-0709`) | Overlay `H606` as Buzzer ExCfg on `ceaa-0709`, weekly schedule slot on `FAAB-27`. |
| **`H370-H375`** (Smart Load Schedule) | **New Discovery** | Unmapped in 3.6.x | **`LXP-LB-BR` `EAAB-2A2B` (`#859` comment 2026-12-31):** Smart Load T1–T3 packed times (`11:01-11:07`) observed at **`H370-H375`**! | Owner report + diagnostic ZIP (`#859`, `EAAB-2A2B`) | Add read-only mapping to `EAAB-2A2B` overlay; promote to writable after 1 write-restore check. |
| **`I21`, `I22`** (Legacy EPS S/T Volt) | **Invalid Measurement** | `FAAB-27`: coherent DSP words, implausible live values (`256 V` / `4832 V`) | **`ceaa-0709` & `CHAA-0606`:** Byte/bitfield composites (`1004.8 V`, `417.8 V`) — NOT voltages! | `firmware-proven` (`OFFGRID_EPS_REGISTERS.md`, `HYBRID_EPS_REGISTERS.md`), `#760` | Suppress on all split-phase & single-phase profiles; mark experimental/unproven on 3-phase. |
| **`I25`, `I131`, `I132`** (EPS Apparent Power) | **Inverted Semantics Across Families!** | **`FAAB-27` (`EG4_HYBRID` & `type_44_with_faab_27`):** `I25` is ARM-computed `V×I÷100` clamped `S≥P`; **`I131` is sign-split directional power**; **`I132` is a persistent event counter**! | **`ceaa-0709` (`EG4_OFFGRID`):** `I25`, `I131`, `I132` are **genuine DSP-measured apparent power (VA)**! (`EAAB` owner chart also fits apparent power). | `firmware-proven` (`OFFGRID_EPS_REGISTERS.md`, `HYBRID_EPS_REGISTERS.md`) | Overlay excludes `eps_apparent_power_l1`/`l2` on **`FAAB-*`** regardless of whether `H19` is `2092`, `10284`, or `44` (`#548`, `#859`); keeps them on `CEAA`/`EAAB`. |
| **`I123-I126`** (Generator Power/Energy) | **Repurposed Counter/Status** | `FAAB-27`: `I123` = genuine DSP GEN-port power; `I124-I126` = gen energy | **`ceaa-0709` & `ccaa-xx15` (`EG4_OFFGRID`):** `I123` = **1 Hz ARM boot-seconds counter mod 65536** (6000XP: timer struct); `I124-I126` = ARM status words! | `firmware-proven` (`OFFGRID_GENERATOR_REGISTERS.md`, `#544`) | Suppress `I123-I126` generator sensors on `EG4_OFFGRID` overlay. |
| **`I127-I128`** (EPS L1/L2 Volt) | **Repurposed Counter on Single-Phase SNA!** | Split-phase (`FAAB`/`CEAA`/`CCAA`): L1/L2 EPS voltages (0.1 V) | **`CHAA-0606` (`SNA PRO-EU`, `#760`):** **`I127` is a 1 Hz timer/counter** (`6760 -> 6782 -> 6803` in 42 s!) that broke data validation as "1380 V"; `I128` = `0`! | Owner live capture (`#760` comment 7725545883) | Suppress `I127-I128` and exclude from canary validation on `CHAA-0606` single-phase overlay! |
| **`I133-I138`** (EPS Per-Leg Energy) | **Per-Leg vs Duplicated Total** | `FAAB-27`/`FAAB-2525`/`LXP-LB-BR`: both legs mirror whole-inverter EPS energy (`#852`) | **`12000XP` (`ceaa-0709`):** Genuine per-leg L1 + L2 energy summing to `I35`/`I54-55`! | Multi-unit local diagnostics (`#852`, `#617`, `#725`, `#730`) | Enable/annotate genuine per-leg semantics on `ceaa-0709`; keep disabled-by-default & documented as mirrored total on `FAAB`/`EAAB`. |
| **`I171-I173`** (Served Load Energy) & **`I30`, `I44-45`** (PV3) & **`I14`** | **Absent Registers Returning `0` / Garbage** | `FAAB-27`: `I171-I173` = `Eload_day`/`Eload_all`; 3 MPPTs (`I30`/`I44-45`); `I14` grid T | **`ceaa-0709` (`12000XP`):** 51 inputs absent in dispatcher (`I30`, `I44-45`, `I171-I173` return `0` without error `#818`; `I14` reads garbage `2355.3`/`614.5` `#730`). 2 MPPTs also on `12kPV` & `LXP-LB-BR` (`#853`). | `firmware-proven` (`OFFGRID_GENERATOR_REGISTERS.md`), `#818`, `#821`, `#853`, `#730` | Overlay marks `I171-I173` absent (uses load-side consumption formula `#659`), sets `pv_string_count=2` on `CEAA`/`12kPV`/`LXP-LB-BR`, suppresses `I14`. |
| **`H0 b5-7`** (Power Rating) & **`H19`** (Type Code) | **Model Identification** | `2092` (18kPV/12kPV), `10284` (FlexBOSS), `54`/`2102` (12000XP), `38` (6000XP) | `H19=44` spans LXP-LB-US, LXP-LB-BR (`EAAB`, serial `xxxx0Txxxx`), AND some 18kPVs (`FAAB-27`, `#728`/`#859`); `H19=2060` (`FAAB-2A2B`, 16 kW rating); `H19=16390` (`CHAA-0606`); `H19=20` (`ACAB-0C0A`, `#612`); **`H19=0`** (`AAAA-221D` LXP 3.6K, `H0=6822, H1=1`, `#767`). | `device-families.md`, `#612`, `#760`, `#767`, `#798`, `#859` | Composite fingerprint matching in `DeviceIdentityResolver` (`H19` + `H0-H1` + `firmware_line` + optional serial pattern), never `H19` alone! |

### 5.4 Controls Ready to Unlock in v4 vs Controls Still Gated

#### Tier 1: Ready to Unlock in v4.0 (Sufficient Evidence Already Captured)

1. **`EG4-15KXP` / `12000XP` (`H19=54`, `H0-H1=EG4-15KXP`, raw `H7-H10=ceaa-0709`) — 29+ Controls from `#893`**  
   *(Precondition before flip: ingest and archive the reporter's offered raw register dumps, batch write logs, and LCD photos from `#893` into the evidence ledger so every row satisfies Rung 2 / Rung 1 formally.)*
   - **Schedules (16 registers, Tier A/B):** `H68-H73` (AC Charge P1–P3), `H152-H157` (AC First P1–P3), `H256-H259` (Gen Charge P1–P2) — PLUS local `EG4ClearScheduleButton` for AC Charge and AC First!
   - **Numbers (20 registers, Tier A/B):** `H158`/`H159` (AC Charge Start/End Volt), `H168` (AC Charge Current, A — **new entity!**), `H101`/`H102` (Charge/Discharge Current), `H227`/`H228` (System Charge SOC/Volt), `H100`/`H169` (Off-Grid/On-Grid EOD Volt), `H162` (Battery Warning Volt), `H254` (Recovery Threshold Volt), `H196`/`H197`/`H198` (Gen Charge Start/End SOC & Current), `H176`/`H177` (Max Grid Input 0.1 kW / Max Gen Input **1 W**), `H213`/`H214`/`H217` (Smart Load Start/End Volt & Start PV Power), `H222`/`H223` (AC Couple Start/End Volt), `H119` (CT Power Offset), `H237` (Gen Cool Time 0.1 min), `H99` (Lead-Acid Charge Volt — noting `H0` cascade).
   - **Switches & Selects (12 controls, Tier B):** `H20` (PV Input Mode: `0`/`3`/`4` XP enum — answers `#815`!), `H21 b9` (Operating Mode Normal/Standby — closes `#825` row!), `H21 b12` (ISO Enable), `H110 b0` (PV Grid Off), `H110 b7` (Buzzer), `H110 b14` (Green/Off-Grid Mode — closes `#825` row & `#476`!), `H110 b15` (Battery ECO), `H179 b11` (AC Couple — closes `#825` row!), `H179 b13` (Smart Load — **proves H179 b13 on 12000XP!**), `H179 b15` (Grid Always On — closes `#825` row!), `H120 b1-3` (AC Chg Based On 6-option enum), `H120 b4` (Discharge Control Use Vol/SOC), `H120 b7` (Gen Charge Type Use Vol/SOC), `H146` (AC Input Range APL/UPS), `H90`/`H91` (EPS Volt/Freq discrete selects), `H606` (Buzzer On ExCfg).
   - **Clock Sync (Tier A):** `H12-H14` opt-in local clock/DST write!
   - **Explicitly EXCLUDED from auto-unlock despite `#893`:** `H112` (reboots on every write!), `H179 b12`/`b14` (PV Arc / RSD safety-critical — keep read-only or confirmation-gated), `H110 b3` (not isolated from `H112`), `H226 b4` (Tier C only, no Modbus restore test), `H0 b9:8` (cascades to 4 registers, read-only).

2. **`SNA PRO-EU 6.5K` (`H19=16390`, `CHAA-0606`) — 2 Controls from `#760`**  
   - **`H168` (AC Charge Battery Current, 1 A)** and **`H161` (AC Charge End SOC, %; firmware mirrors `H67`)** — BOTH passed full Rungs 1–4 (`D1-D5` complete H0-H255 diffs + independent BMS current & charge-stop physical observations!). Unlock via `CHAA-0606` overlay once `pylxpweb` removes the stale `SCALE_10` entry on `H168` (`pylxpweb#484`).

3. **`LXP 3.6K` (`H19=0`, `H0=6822`, `H1=1`, `AAAA-221D`) — 5+ Controls from `#767`**  
   - Reporter supplied complete `H0-H124` + `H125-H249` clean dumps (2027-01-01) AND portal discharge-power graph proving physical actuation of **`H105`** (On-Grid Cutoff SOC), **`H21 b10`** (Forced Discharge Enable), **`H83`** (Forced Discharge Stop SOC), and **`H84-H85`** (Forced Discharge T1 window). Unlock via composite-fingerprint overlay (`H19==0 & H0==6822 & H1==1 & fw==AAAA-221D`) once maintainer signs off on the `#767` gate.

4. **`LXP-LB-BR` (`H19=44`, `EAAB-2A2B`) — Schedules from `#859`**  
   - Reporter's 2026-12-31 `modbus_diag` capture confirms `H209-H212` (Peak Shaving), `H269-H274` (Off-Grid), and `H370-H375` (Smart Load) alongside `H68-H89`. Unlock **read + cloud write** immediately in v4; unlock local write after 1 controlled write/restore check.

#### Tier 2: Remain Guarded Until Exact Missing Evidence Arrives

| Issue | Control / Register | Exact Missing Evidence Blocking Unlock |
|---|---|---|
| `#817` | `H66` AC Charge Power on `12000XP`/`6000XP` & `LXP 3.6K` | Portal unit screenshot (`%` vs `kW`) or measured charge power at two settings. |
| `#798` | `H20` local write on `LXP-LB-BR` `EAAB-2A2B` | Meaning of `0x02` high byte (ruled out 3-phase & shared battery; likely firmware flag). |
| `#809` | `H179 b9` vs `b10` separation on `FAAB-27` | Single-bit portal toggle + raw `H179` capture confirming whether firmware forces `b9 == b10`. |
| `#626` | `H99` "Charge Voltage Limitation" on `FlexBOSS21` | Reporter comparison of disabled-by-default `register_99_charge_voltage_reference` vs portal setting + observed charge stop voltage change. |
| `#668` | `H160` on `LXP-LB-EU 12K` (`FAAB-2525`) | Controlled portal write/restore capture with raw `H67`/`H160`/`H161`/`H227`. |
| `#705` | `GB-H225` GridBOSS Generator Remote Start & `GB-H194-198`/`H224-228` | Form **Payload + Response** JSON for `POST /WManage/api/midbox/genQuickStart` & `genStop` (for cloud-only confirmation-gated control); raw local before/after dongle dumps for local writes. |
| `#670` | GridBOSS Smart-Port active SOC vs Voltage regime | Observed port switching across thresholds correlated with `GB-H2101`/`GB-H224` and inverter `H179`. |
| `#658` | `GB-I50-51` / `GB-I84-87` GridBOSS Generator Energy | Nonzero generator run capture comparing raw words + portal runtime/chart values. |
| `#824` | `I210` Quick Charge Remaining unit (seconds vs minutes) | 30 s timed samples of `I210` + `H233`/`H234` during one quick charge per model. |
| `#825` | Remaining 5 off-grid local switches without LCD/portal toggle | `H21 b0` (EPS Backup), `H21 b11` (PV Charge Priority), `H110 b4` (Charge Last), `H179 b9/b10` (note: `#893` already closed `H21 b9`, `H110 b14`, `H179 b11`, `H179 b15`, and showed `H120 b4` for Discharge Control on `ceaa-0709`!). |

---

## 6. GitHub-Hosted Versions & Device Repository (North Star #2)

### 6.1 Problem Statement
Pure-LOCAL installations (no EG4/Luxpower cloud credentials) currently face three blind spots:
1. `EG4FirmwareUpdateEntity` has no `latest_version`, `release_summary`, or `release_url` — users never learn about bug-fix firmware releases (e.g., `FAAB-2727` or `ceaa-0709`).
2. Onboarding a newly observed device/firmware variant (`#612`, `#760`, `#767`, `#859`, `#893`) requires a full `pylxpweb` release + `eg4_web_monitor` pin bump even for read-only metadata or model identification.
3. Users running air-gapped or cloud-free installations need trustworthy device profiles, model names, PV string counts, and register-overlay selection derived solely from local wire registers (`H19`, `H0-H1`, `H7-H10`).

### 6.2 Repository Layout & Schema Design

Host the canonical catalog inside `pylxpweb` (single source of truth shared by CLI tools, `eg4_web_monitor`, and external library users) and mirror a compiled JSON artifact via GitHub Releases / `catalog/v1/index.json`:

```text
pylxpweb/
  catalog/
    schema/
      catalog-v1.schema.json       # JSON Schema validating all profiles & firmware entries
    devices/
      gridboss.yaml                # H19=50, IAAB-1300 / IAAB-1600
      eg4_hybrid.yaml              # H19=2092/10284, 18kPV, 12kPV, FlexBOSS21/18
      eg4_offgrid.yaml             # H19=54/2102/38, 12000XP/15KXP (CEAA), 6000XP (CCAA)
      lxp_hybrid.yaml              # H19=12/20/44/2060/0 (FAAB/EAAB/ACAB/AAAA overlays)
      sna_pro_eu.yaml              # H19=16390 (CHAA-0606)
    firmware/
      releases.yaml                # Known official firmware versions, release notes, SHA-256 hashes
    dist/
      catalog-v1.json              # Deterministic compiled artifact (CI-verified up to date)
      catalog-v1.json.sha256       # Integrity digest
```

#### Concrete Entry Structure (`firmware/releases.yaml` + `devices/*.yaml`)

```yaml
# Example compiled catalog entry (NO copyrighted binaries — metadata & hashes ONLY)
firmware_lines:
  FAAB:
    portal_device_type: LXP_LB_8_12K
    applicable_models: ["18kPV", "FlexBOSS21", "FlexBOSS18", "LXP-LB-EU 12K"]
    latest:
      version: "FAAB-2727"
      released: "2026-03-30"
      release_url: "https://eg4electronics.com/downloads/"
      release_summary: "App v27 + DSP Para v27; fixes EPS register handling."
      components:
        - role: arm_app
          version_byte: "27"
          load_base: "0x08010000"
          size_bytes: 351642
          sha256: "63d0efba3495a8c601b44c020ecd04aa1329abcbbb64148f5b43ab477149f4a2"
        - role: c28x_dsp
          model_variant: "18kPV"
          version_byte: "27"
          load_base: "0x00080000"
          sha256: "<verified-deframed-sha256>"
      known_quirks:
        - "I131 directional power, I132 event counter (exclude per-leg VA sensors)"
        - "H179 b9/b10 linked in static analysis (#809)"
      ota_local_supported: false   # Flipped true ONLY when §7 protocol gates pass

device_fingerprints:
  - id: "eg4_15kxp_ceaa_0709"
    device_kind: "inverter"
    family: "EG4_OFFGRID"
    match:
      device_type_code: 54
      model_name: "EG4-15KXP"
      firmware_prefix: "ceaa"
      raw_firmware_words: [0x0700, 0x0109]
    pv_string_count: 2
    grid_type_default: "split_phase"
    register_overlays: ["ceaa_offgrid_base", "ceaa_0709_verified_writes_893"]
    evidence_refs: ["eg4_web_monitor#766", "eg4_web_monitor#893"]
```

### 6.3 Runtime Consumption & Security Trust Boundary

1. **Bundled First, Optional Online Refresh (100% Air-Gap Safe):**
   - `pylxpweb` ships `catalog-v1.json` inside the wheel (`importlib.resources`). A pure-LOCAL installation with ZERO internet access immediately identifies devices, applies overlays, and knows the latest firmware at release time.
   - An optional background refresh (default: daily, configurable toggle `Check GitHub firmware catalog` in Options, OFF for air-gapped users) fetches `catalog-v1.json` via HA's injected `aiohttp` session (`async_create_clientsession` — preserves Platinum `inject-websession`!), using `ETag`/`If-None-Match` and persisting the verified cache in HA `.storage/eg4_web_monitor_catalog.json`.
   - Local-only `EG4FirmwareUpdateEntity` compares live `H7-H10` decoded firmware against `catalog.firmware_lines[line].latest`:
     - **Important H7-H10 4-digit vs 6-digit nuance (`firmware-re.md` / `#745`):** Local `H7-H10` decodes 4 hex digits (e.g., `ccaa-1515`) while portal versions can show 6 digits (`ccaa-1E1515`). The catalog matches on **both** canonical suffix and raw `(H9, H10)` words so local update entities never show false-positive "update available" alerts!
2. **Hard Supply-Chain Security Rule (Read-Only Remote vs Pinned Write Policy):**
   - **Remote catalog refreshes may ONLY update firmware version advisories (`latest_version`, `release_summary`, `release_url`), SHA-256 verification hashes, and read-only display metadata (model labels, sensor quirks).**
   - **Remote catalog refreshes MUST NEVER unlock or widen `WritePolicy` on a running Home Assistant instance!** Write-enabling overlays MUST come strictly from the cryptographically pinned installed `pylxpweb` / `eg4_web_monitor` release (reviewed via PR + CI evidence-ladder gate). This prevents a compromised CDN/branch from silently enabling dangerous Modbus writes across thousands of homes.
3. **Automated Catalog Maintenance:**
   - A scheduled GitHub Action in `pylxpweb` (optional maintainer workflow) can query `res.solarcloudsystem.com:8443/resource/findAllTypeInfo` for new public release-note entries and open a draft PR updating `firmware/releases.yaml` for human verification — never auto-merging without review.

---

## 7. Local OTA Firmware Push Architecture (North Star #3)

### 7.1 Current State & Wire Protocol Anatomy

From `docs/reference/firmware/FIRMWARE_OTA_PROTOCOL.md`, `FIRMWARE_ACQUISITION.md`, `llmwiki/40-hardware/firmware-re.md`, `update.py`, and `parallel_firmware.py`:

- **Cloud OTA today (`update.py` + `parallel_firmware.py`):** HA invokes `standardUpdate/run` via `pylxpweb`, holding reload-safe module-level `_INSTALL_LOCKS[serial]` and `_PLANT_LOCKS[plant_id]`. For parallel inverters (`warnParallel`), `ParallelUpdate` requires a 10-minute Repairs confirmation form, verifies live grid voltage/freq, persists a recovery marker in HA `Store`, disables EPS (`H21 b0`) if on-grid, runs multi-component chains (`run_firmware_update_to_completion`), polls up to 130 s for reboot + version convergence, and restores EPS.
- **On-wire OTA protocol (captured on 18kPV & FlexBOSS21 `FAAB-2525 -> FAAB-2727`):**
  - Uses the `A1 1A` TCP envelope (`0xC2` data) carrying proprietary extended Modbus function codes:
    - **`0x21` (Firmware Init, 24 bytes Modbus data):** `[slave=0, fc=0x21, serial(10), fw_type_id(4), total_chunks(u16 LE), fw_hash(6)]`.
    - **`0x22` (Firmware Data Chunk, up to 791 bytes Modbus data):** `[slave=0, fc=0x22, serial(10), seq(u16 LE, 1-based), fw_type_byte(0x42 App / 0x02 Para), sub_cmd(0x04), page_count(u16 LE), page_addr(u16 LE), record_data]`.
    - **`record_data` framing (de-framing proven in `FIRMWARE_ACQUISITION.md`):** `[0x08 prefix (1B) + firmware_payload (up to 768B) + model_keyed_check (2B)]`, with the final chunk appending `[fw_type_id (4B) + CRC16_LE (2B)]`.
    - **Dongle ACK (`0x22`, 17 bytes Modbus data):** echoes inverter serial + byte-offset ACK.
    - **Cadence:** ~0.5 s/chunk, ~13 chunks/burst, ~20 s inter-burst pause (~12–15 min/pass, ~25–30 min for 2 passes).

### 7.2 Five Blocking Protocol Gaps (Must Close Before Shipping Local OTA)

Local OTA **cannot** ship safely in v4.0 on day one without closing five concrete, hardware-verifiable protocol gaps:

| # | Gap | Current Status | How to Close (Concrete Research Path) |
|---|---|---|---|
| **G1** | **Per-record 2-byte model-keyed check algorithm** | **UNKNOWN** (`firmware-re.md` / `open-questions.md`). Same App payload produces different check bytes on 18kPV vs FlexBOSS21. | Disassemble the ARM OTA receiver inside the already-decoded `FAAB-27xx_20260330_App.bin` (base `0x08010000`) and `ceaa-07xx` (base `0x08005000`) where `0x22` frames are validated before flash write! (We already have valid binaries + two pcaps with known inputs/outputs to verify 100% of blocks!) |
| **G2** | **Final-chunk 2-byte CRC-16 polynomial & covered byte range** | **UNKNOWN** (failed standard Modbus/CCITT/XMODEM checks in `FIRMWARE_OTA_PROTOCOL.md`). | Same ARM OTA receiver trace in `FAAB-27xx` App + exhaustive check against all 4 captured passes (`App` + `Para375` + `Para075`). |
| **G3** | **0x21 Init-frame 6-byte firmware hash & `fw_type_id` / `fw_type_byte` table** | **UNKNOWN** (`6e142537aa72` vs `6e1425370b05` for identical App binary on 18kPV vs FlexBOSS21). | Trace the `0x21` handler in `FAAB-27xx` App (likely incorporates serial/model/pass metadata or CRC). Build per-family table (`FAAB`, `CEAA`, `CCAA`, `IAAB`, `EAAB`). |
| **G4** | **Local Transport Path Reachability (Port 8000 vs Direct RS485)** | **UNPROVEN.** `firmware-re.md` proved ESP32 WLAN `V1.1`/`V1.2` port-8000 handler dispatches `C1-C4`, and cloud OTA runs inside `C2` on port 4346. Does the dongle forward `0x21`/`0x22` inside `C2` from local port 8000? Does the inverter RS485 port accept `0x21`/`0x22` directly via Modbus TCP-to-RTU gateway (Waveshare)? | 1. Trace `FUN_400db764` (`C2` path in `WL_LINK_V1_2.bin`) to confirm whether local `C2` filters inner Modbus function codes or transparently forwards `0x21`/`0x22` to UART.<br>2. Trace inverter ARM Modbus RX handler to confirm whether `0x21`/`0x22` arrives as raw RS485 Modbus frames or dongle-translated frames. |
| **G5** | **Multi-family load bases, chunk geometry, and bootloader recovery behavior** | Only `FAAB-2727` (18kPV/FlexBOSS21) OTA pcap exists. `12000XP` (`0x08005000`), `6000XP` (3-component `ccaa-1E1515`), `GridBOSS` (`IAAB`, load base open) have no captured OTA transfer. | Capture or trace `0x21`/`0x22` handling per firmware line; gate Local OTA strictly per verified firmware line (`ota_local_supported: true` in catalog). |

### 7.3 Binary Sourcing & Legal Redistribution Architecture

**Hard Rule:** Neither `eg4_web_monitor` nor `pylxpweb` nor the GitHub Catalog may host or redistribute proprietary EG4/Luxpower inverter firmware binaries (`.bin`/`.hex`), avoiding copyright/DMCA liability and supply-chain tampering exposure.

Support **two clean, zero-redistribution sourcing workflows**:
1. **User-Provided Local Package (Air-Gapped Friendly):** User obtains official firmware files (from EG4 support, vendor portal download, or `pylxpweb-firmware-fetch` CLI using their own portal account) and places/uploads them into HA (via config/service upload or `/config/eg4_firmware/`). `FirmwareService` validates:
   - Exact **SHA-256 hash match** against `catalog-v1.json` (refuse unrecognized/corrupted/tampered binaries by default, with no silent override!).
   - **Structural binary validation** (`FIRMWARE_ACQUISITION.md §2a/§3`): ARM Cortex-M vector table (SP in RAM, Thumb-odd Reset/NMI/HardFault in flash, load-base match) or TI C28x MSB-first `LB 22bit` entry + opcode density check — preventing catastrophic wrong-processor/wrong-model flashing (e.g., flashing ESP32-C3 onto classic ESP32 or 18kPV `Para375` onto FlexBOSS21 `Para075`!).
   - **Exact hardware match**: live `H19` + `H0-H1` + `H244-H245` (hardware revision, read in step 4 of vendor OTA sequence!) + current `H7-H10` version eligibility.
2. **Optional Authenticated On-Demand Portal Fetch:** For users who *do* have portal credentials but want local push (or want to download via `appLocalUpdate/listForAppByType` + `getUploadFileAnalyzeInfo` without letting the cloud push unpredictably), `pylxpweb` can fetch and cache the de-framed image locally, verify its SHA-256 against the catalog, and push it deterministically over the local transport.

### 7.4 Anti-Bricking & Safety Safeguards

Any local OTA implementation MUST enforce **all** of the following non-negotiable invariants:

| Safeguard | Mechanism |
|---|---|
| **Exclusive Bus Quiesce** | Acquire an exclusive `ota_lease()` on `EndpointScheduler` for the entire transfer + reboot window (15–45 min), suspending ALL periodic polling, clock reads, and HA control writes on that endpoint so zero stray frames interleave with `0x22` chunks. |
| **Pre-Flight Power & Hardware Interlocks** | Require live local telemetry (`< 30 s` old): battery SOC ≥ 30% (or confirmed stable grid AC `90–280 V` / `45–65 Hz`), no active inverter fault (`I60-I63 == 0`), exact `serial` + `H19` + `H0-H1` + `H244-H245` match, and catalog SHA-256 match. |
| **Local Parallel-Inverter Protection** | Port `ParallelUpdate` safety locally: read `I113`/`H112` parallel role; if part of a parallel group, require the same 10-minute Repairs confirmation form, persist the `Store` recovery marker before touching `H21 b0` (EPS backup), disable EPS locally via `ControlWriteEngine`, verify reboot + new `H7-H10`, and restore EPS only after confirmed idle + version change. |
| **No-Skip Chunk State Machine** | Strict sequential ACK verification per chunk (`1..N`), matching burst pacing (configurable conservative default ~0.5 s/chunk, 20 s pause). On timeout, retry ONLY the un-ACKed chunk up to N times; abort before sending final CRC trailer if retries exhaust (leaving bootloader/inactive flash bank intact rather than committing a corrupt image!). Never start Pass 2 (DSP) if Pass 1 (ARM) fails verification. |
| **Restart-Safe Locks & Recovery** | Reload-safe module/hass-scoped per-serial + per-station locks; persistent OTA journal in `.storage` so an HA restart mid-transfer never starts a second concurrent transfer and surfaces an explicit Repairs recovery banner until live `H7-H10` confirms idle state. |
| **Phased Delivery Roadmap** | **v4.0:** Ship GitHub Catalog + local update detection (`UpdateEntity` read-only without `INSTALL` feature in pure-LOCAL mode) + structural/SHA-256 offline verifier.<br>**v4.1+ (Experimental, Opt-In):** Enable local `UpdateEntityFeature.INSTALL` ONLY per firmware line after G1–G5 are closed via ARM disassembly + bench/spare-inverter HIL proof (starting with `FAAB-27` / `18kPV` or `ceaa-0709`). |

---

## 8. Upgrade Path (3.6.x → 4.0), Battery Architecture & Quality Strategy

### 8.1 Clean 3.6.x → 4.0 Upgrade Path & Platinum Preservation

#### Config Entry Schema v3 → v4 Migration (`async_migrate_entry`)
Maintain a **seamless, zero-reconfigure, zero-history-loss** automatic upgrade from v3 (and v1/v2) to v4:

1. **Atomic Staged Migration (Zero Await Mid-Election):** Extend `__init__.py::async_migrate_entry` to stage `v1 → v2 → v3 → v4` in memory before committing `async_update_entry(..., version=4)`.
2. **Concrete v3 → v4 Schema Improvements:**
   - **Fix legacy v1 `family` key drift (`device-families.md §4`):** Stop writing the unused `family` key; preserve existing `device_type_code` where present, and let `DeviceIdentityResolver` persist live-confirmed `device_type_code` after **two matching reads** of `H19` without triggering an entry reload (using an explicit non-reloading data update path, like model labels).
   - **Structured Entry Data:** Normalize `data` into clean versioned sub-keys (`cloud`, `local_transports`, `device_profiles`) while preserving backward-readable migration tests for every v1/v2/v3 fixture.
   - **New v4 Options (safe defaults preserving 3.6.x behavior):**
     - `catalog_sync_enabled: bool = True` (ETag daily check against GitHub catalog; user can disable for air-gapped LANs).
     - `clock_discipline_mode: "observe" | "auto_local_dst" | "disabled" = "observe"` (opt-in local clock writes; cloud DST sync remains default on HTTP entries).
     - `write_idempotency: "always_write" | "live_check_noop" = "always_write"` (RMW bitfields always elide no-op frames regardless).
3. **Strict Registry Continuity (Zero Orphaned History):**
   - **MUST NOT change** any existing entity `unique_id` or device `identifiers` tuple! Keep existing platform case conventions (`lower()` on number/time vs raw serial on switch/select/sensor) for all existing entity keys so HA Recorder long-term statistics, Energy Dashboard bindings, and user automations survive 3.6.x → 4.0 untouched.
   - **Retire ancient v3.0–v3.2 one-shot cleanups** behind `if migrated_from_version < 4:` so fresh v4 installs don't execute 9 legacy entity-registry scans on every startup; keep defensive safety invariants (`SMART_PORT_VALIDATED_KEY` guard against `#217`, `_DEVICE_UID_DATA_TYPE_SEGMENTS` allowlist).
4. **Explicit Breaking Changes / Deprecations (Release Notes & Repairs):**
   - **`pylxpweb` 1.0 (paired with v4.0):** Remove dead `HybridInverter` class (`controls-and-writes.md §2.2`), remove deprecated `SNA`/`PV_SERIES`/`LXP_EU`/`LXP_LV` aliases from internal code (keep migration shim in `resolve_family` until v4.1), fix `#474` silent-zero getters to raise/return `None`, fix `#484` 53-register/16-bit/5-scaling discrepancies cleanly in one major semver bump!
   - **`eg4_web_monitor` 4.0:** Document `H20` option-name change on XP models (`#815`), `H66` unit change if `#817` confirms `%` before v4 GA, and removal of unsupported direct `client.api.control.*` internal seams.
5. **Platinum Quality Scale Preservation & CI Hardening:**
   - Maintain 100% compliance with `async-dependency`, `inject-websession` (including GitHub catalog HTTP client!), `strict-typing` (`mypy --strict` zero errors, `py.typed`), `probatio` schemas, `DeviceInfo` dataclass attribute access (HA 2027.12 compliant), `reauth` + `reconfigure`, Gold translations/diagnostics/repairs.
   - **Upgrade the 4 currently advisory steps in `.github/workflows/quality-validation.yml` (`quality-gates.md`) to blocking:** fix `bronze-entity-naming` (`has_entity_name` check), `silver-entity-availability` (per-platform check instead of breaking on 1 hit), and remove `|| echo ...` swallowing on `platinum-comprehensive-tests`!

---

### 8.2 Independent Architectural Recommendation: Batteries (Unified Sub-Entries & Source Fusion vs Separate Integration)

#### Evaluation of the Two Alternatives

| Dimension | Option A: Separate Integration (`eg4_battery_monitor`) | Option B: Monolithic Inside `eg4_web_monitor` (Current 3.6.x) | **Option C (Recommended): Unified `eg4_web_monitor` with HA Sub-Entries + Canonical Serial Fusion** |
|---|---|---|---|
| **Endpoint Bus Safety (`#574` / `endpoint_bus.py`)** | ❌ **Broken by design:** Two integrations cannot share `EndpointBusRegistry`, risking RS485 bus collision if a user points both at the same gateway! | ⚠️ Partial: `battery_bus.py` reserves the endpoint but runs its own lock outside `_EndpointBusOwner`. | ✅ **Unified:** Direct battery bridges register as capabilities inside `EndpointScheduler` (one owner per endpoint, zero bus collision). |
| **Master Battery BMS Overlay** | ❌ **Impossible cleanly:** Master RS485 protocol lacks per-cell temps & needs inverter BMS overlay (`BatteryModbusTransport.read_all(inverter_runtime)`). | ❌ Not wired today (`battery_bus.py` never passes inverter runtime to `read_all()`). | ✅ **Native:** `BatteryAssociationService` passes live inverter BMS data to `BatteryModbusTransport` automatically when associated with a station! |
| **>4 Battery Banks (`#258` 4-slot ceiling)** | ❌ Creates duplicate HA devices (4 inverter-reported + N RS485 bridge devices) with split history. | ❌ Same duplicate-device problem today (`battery_bus_{entry}_unit_{n}` vs `{inv}-{bat_sn}`). | ✅ **Source Fusion:** Matches direct RS485 units to inverter-reported packs by serial (or user DIP-to-serial mapping), merging per-cell voltages/temps + inverter telemetry onto **ONE canonical HA device per physical pack**! |
| **Moved Battery Across Parallel Inverters (`#836`)** | N/A | ❌ `battery_moves.py` only raises a Repairs warning because `{inv}-{bat_sn}` hardcodes parent inverter serial! | ✅ **Solved:** Canonical v4 battery device identifier `(DOMAIN, f"battery_{bat_sn}")` (with automatic in-place registry migration like `battery_migration.py`) stays stable when moved between Inverter A & B — only `via_device_id` updates, preserving 100% of history! |
| **Standalone Users (EG4 Batteries + Non-EG4 Inverter)** | ✅ Clean UX for Victron/Sol-Ark owners. | ⚠️ Awkwardly bundled inside "EG4 Web Monitor" config flow. | ✅ **Supported via Standalone Mode + Clean `pylxpweb` Subpackage:** `eg4_web_monitor` allows standalone direct-battery setup (as today) AND keeps `pylxpweb.battery_protocols` + `BatteryModbusTransport` decoupled so a thin standalone `eg4_battery` HACS wrapper can optionally exist with zero code duplication if standalone demand warrants it. |

#### Concrete Recommendation
**Do NOT split batteries out of `eg4_web_monitor` into an isolated repo.** Instead, in v4.0:
1. Keep **one installable integration** (`eg4_web_monitor`) so `EndpointScheduler` guarantees single-owner RS485 safety and inverter-BMS master overlays work seamlessly.
2. Refactor `battery_bus.py` to use **Home Assistant Config Subentries** (supported since HA 2025.2; v4 targets HA ≥ 2026.11) attached to the station entry (while keeping standalone battery-only entries working for non-EG4-inverter users), and route `BatteryModbusTransport` through `EndpointScheduler`.
3. Implement **Station-Scoped Canonical Battery Identity + Source Fusion** in `BatteryAssociationService`:
   - New batteries (and migrated parallel-group batteries via in-place registry re-identification, preserving device UUIDs and entity `unique_id`s on single-inverter installs) decouple physical battery identity from whichever inverter currently polls it (`#836`).
   - When a direct RS485 sub-entry covers packs on the same station, fuse RS485 cell-level telemetry (`cell_1..16_voltage`, `temperature_1..6`, individual pack SOC/current) with inverter-reported BMS telemetry onto the same device (with clear provenance attributes), eliminating the `#258` 4-slot rotation blind spot without duplicating devices!

---

### 8.3 V4 Testing & Contract-Verification Architecture (Making `pylxpweb#484` Impossible)

#### Root Cause of `pylxpweb#484` Drift
In 3.6.x / `pylxpweb` 0.12.x, register truth is split across **9 hand-maintained locations**:
1. `pylxpweb/src/pylxpweb/registers/inverter_holding.py` (`HoldingRegisterDefinition`)
2. `pylxpweb/src/pylxpweb/constants/registers.py` (`REGISTER_TO_PARAM_KEYS`, `_NAMES_WITHOUT_DEFINITION`, `_DEFINED_WITHOUT_NAME`, `_OTHER_BIT_NAMES`, `LOCAL_PARAM_SCALE_DIV10`, `CLOUD_WRITE_DIV10_REGISTERS`)
3. `pylxpweb/src/pylxpweb/constants/scaling.py` (`PARAMETER_SCALING` — 5 stale entries contradicting definitions!)
4. `pylxpweb/docs/registers/{register-map.yaml,family-comparison.yaml,REGISTERS.md,FAMILIES.md}`
5. `eg4_web_monitor/const/{modbus.py,limits.py,working_modes.py,midbox.py,sensors/}`
6. `eg4_web_monitor/control_families.py`
7. `eg4_web_monitor/utils.py` (`FIRMWARE_RULES`, `uses_h233_quick_charge`, `allows_local_ac_charge_start_1_write`, `pv_input_mode_local_refusal`)
8. `eg4_web_monitor/{number.py,switch.py,select.py,time.py}` (inline specs & route guards)
9. `eg4_web_monitor/llmwiki/40-hardware/registers.md`

Every time a register was corrected in one file, 2–4 sibling tables silently drifted until a user hit a live bug or a manual audit caught 53+ discrepancies (`pylxpweb#484`).

#### Single-Source-of-Truth Compilation Pipeline

In v4 (`pylxpweb` 1.0 + `eg4_web_monitor` 4.0), **ONE canonical YAML schema** in `pylxpweb/schema/` is the sole human-edited definition of every register, bitfield, scale, bound, enum, overlay, and evidence grade:

```mermaid
flowchart LR
    YAML["Single Source of Truth<br/>pylxpweb/schema/<br/>registers/*.yaml<br/>overlays/*.yaml<br/>firmware/releases.yaml"]
    GEN["Compiler / Validator<br/>pylxpweb-schema compile --check"]

    PY1["Generated Python Registry<br/>pylxpweb/_generated/registers.py<br/>(Definitions, Local/Cloud Maps,<br/>Bit Layouts, Scaling, Bounds)"]
    CAT["Compiled Catalog Artifact<br/>catalog/dist/catalog-v1.json<br/>+ .sha256"]
    DOC["Generated Reference Docs<br/>REGISTERS.md, FAMILIES.md,<br/>Evidence Accounting"]
    EG4["eg4_web_monitor v4<br/>Reads pylxpweb Schema API Directly<br/>(Zero Duplicated Register/Limit/Family Tables)"]

    YAML --> GEN
    GEN --> PY1
    GEN --> CAT
    GEN --> DOC
    PY1 --> EG4
    CAT --> EG4
```

**Zero hand-maintained exception lists:**
- `REGISTER_TO_PARAM_KEYS`, `BIT_FIELD_LAYOUT`, `PARAMETER_SCALING`, `LOCAL_PARAM_SCALE_DIV10`, `CLOUD_WRITE_DIV10_REGISTERS`, `GRIDBOSS_OWN_HOLDING_REGISTERS`, and `SCHEDULE_CONFIGS` are **all generated deterministically** from the single schema (explicitly modeling `local_key`, `cloud_read_key`, `cloud_write_key`, `local_scale`, and `cloud_scale` as fields on **one** register entry rather than 4 separate lookup tables!).
- `eg4_web_monitor` **deletes** its duplicated copies (`control_families.py`, most of `const/modbus.py`, `const/limits.py`, hardcoded `utils.py` firmware allowlists) and instantiates control entities directly from `pylxpweb`'s resolved `ControlDescriptor` objects!

#### Five-Layer Automated Verification Architecture

| Layer | Enforcement Mechanism | What Failure Class It Eliminates Forever |
|---|---|---|
| **L1: Schema & Evidence-Ladder Gate** | JSON Schema + Python semantic validator on `pylxpweb/schema/` (`--check` in CI). | • Duplicate addresses/bit positions or colliding local/cloud keys (`pylxpweb#484`).<br>• Any register declaring `write_policy: ALLOWED_LOCAL` or `VERIFIED_FINGERPRINT_LOCAL` without a valid `evidence_grade` + issue/capture citation.<br>• Asymmetric read vs write scaling without explicit `cloud_scale != local_scale` declaration.<br>• Un-rebuilt generated artifacts (`--check` fails CI immediately). |
| **L2: Mechanical Architectural AST Guards** | Pytest AST suite scanning `custom_components/eg4_web_monitor/`. | • **Single Write Path Law:** Fails if ANY call to `write_parameters`, `write_named_parameters`, `client.api.control.*`, or `inverter.set_*`/`enable_*`/`disable_*` exists outside `ControlWriteEngine`! (Eliminates `controls-and-writes.md §0` blind spots mechanically!)<br>• **Single Bus Owner Law:** Fails if ANY raw transport class is instantiated outside `EndpointScheduler` (`dongle-emulation.md §3.1`).<br>• **Zero Mixin Law:** Fails if `EG4Coordinator` inherits from any custom mixin class.<br>• **Zero Absent-Key Return Law:** Fails if entity state properties return literal `False`/`0`/`"Normal"` on missing parameter data (`#765`). |
| **L3: Cross-Mode Canonical Contract Matrix** | Evolved `test_register_contract_harness.py` running against generated descriptors. | • Proves `LOCAL`, `HTTP`, and `HYBRID` map every sensor and control to the **exact same canonical register ID, scale, unit, and engineering value** across every profile in `catalog-v1.json`.<br>• Verifies `pylxpweb#474` invariants: missing registers ALWAYS raise or return `None`, NEVER `0`/`False`/`"standby"`. |
| **L4: Wire-Level Hardware-Profile Simulator & Soak Harness** | Deterministic loopback fake Modbus TCP / RS485 / WiFi Dongle / Cloud server seeded with real sanitized hardware frames (`FAAB-2727`, `CEAA-0709`, `CCAA-1515`, `EAAB-2A2B`, `CHAA-0606`, `AAAA-221D`, `IAAB-1600`). | • Exercises full HA setup → poll → write → targeted readback → link-down → recovery across all 7 captured firmware profiles!<br>• Reproduces `#738`/`#794` high-write-rate contention (verifies write p95 < 2 s with yielding combined reads + targeted readback!).<br>• Reproduces `#790` 5.5-minute dongle TCP RST + mute-socket cycles (verifies zero single-cycle link-down, zero battery-bank starvation!).<br>• Verifies `EndpointScheduler` max concurrent in-flight wire ops == `1` under cancellation storms. |
| **L5: Cross-Repo Integration & Strict Platinum CI** | Nightly + PR cross-repo test matrix (`eg4_web_monitor` `v4` against `pylxpweb` `v4` HEAD) + HA `minimum` (2026.11) & `latest` matrix + blocking Bronze/Silver/Gold/Platinum checks. | • Catches library/integration contract breaks BEFORE `pylxpweb` tags a release.<br>• Eliminates the 4 advisory-only CI checks in `quality-validation.yml` so every tier gate genuinely blocks merges. |

---

## 9. Phased v4.0 Execution Roadmap & Decision Checklist

| Phase | Scope | Key Deliverables & Exit Criteria |
|---|---|---|
| **Phase 0: Schema Consolidation (`pylxpweb` 1.0)** | Resolve `pylxpweb#484` & `#474`; build `schema/` compiler + `catalog-v1.json` + overlay engine + `EndpointScheduler` yielding hooks (`pylxpweb#350`). | All 53 register / 16 bit / 5 scaling conflicts adjudicated in schema; `REGISTER_TO_PARAM_KEYS` & docs 100% generated; `BaseInverter.refresh()` runs parameters after input reads on local transports; `pylxpweb#474` closed. |
| **Phase 1: Core v4 Architecture (`eg4_web_monitor` 4.0-alpha)** | Replace 8-mixin coordinator with thin `EG4Coordinator` + 9 domain services; implement `ControlWriteEngine` + AST guards; v3→v4 config entry migration. | Zero custom mixins; 100% of writes pass AST Single-Write-Path guard; targeted single-register readback cuts `#738`/`#794` p95 latency by >80% in simulator; 100% existing `unique_id` preservation verified against v3.6 fixtures. |
| **Phase 2: Local Parity & Evidence Unlocks (`4.0-beta`)** | Ingest `#893` raw dumps/logs; enable `ceaa-0709` (29+ controls), `CHAA-0606` (`H168`/`H161`), `AAAA-221D` (`#767`), `EAAB-2A2B` schedules (`#859`); promote `ClockDisciplineService` opt-in writes; wire GitHub Catalog into pure-LOCAL `UpdateEntity` & `DeviceIdentityResolver`. | Full local parity audit items in §4.1–§4.2 unlocked where evidence-qualified; pure-LOCAL `UpdateEntity` reports latest versions via bundled + ETag-cached catalog; Battery Sub-Entries + Canonical Fusion live. |
| **Phase 3: Platinum Hardening & GA (`4.0.0`)** | Promote advisory CI checks to blocking; 24-hour multi-profile simulator soak (`#738`/`#790`/`#794`); beta HIL verification with `#893`, `#760`, `#767`, `#738`, `#790` community reporters. | All Bronze/Silver/Gold/Platinum gates strictly blocking & green on HA minimum + latest; zero mypy errors; documented v3.6→v4.0 upgrade guide. |
| **Phase 4: Local OTA Push (`4.1.0`, Experimental)** | Disassemble `FAAB-27xx` / `ceaa-07xx` ARM OTA handlers + ESP32 `WL_LINK_V1_2` `C2` dispatcher to close protocol gaps G1–G5 (§7.2); build SHA-256-verified local OTA runner with §7.4 anti-bricking interlocks. | 100% byte-exact reproduction of captured 18kPV/FlexBOSS21 OTA `0x21`/`0x22` frames from de-framed portal binaries; bench/spare-inverter HIL flash + power-loss abort drill passed before opt-in release. |

### Open Maintainer Decisions Needed Before Phase 1 Coding Begins
1. **Ingest `#893` raw evidence bundle:** Request the reporter's offered zip of dumps/logs/LCD photos on `#893` so all 29+ `ceaa-0709` overlay rows enter the schema with full durable proof.
2. **Sign off on `#767` composite fingerprint (`H19==0 & H0==6822 & H1==1 & AAAA-221D`):** Approve the exact-fingerprint gate for type-code-0 devices.
3. **Confirm Battery Sub-Entry + Station-Scoped Identity scope:** Approve using HA Config Subentries for direct RS485 battery bridges and migrating moved/parallel battery identifiers to `(DOMAIN, f"battery_{bat_sn}")`.
4. **Confirm `H179 b13` (Smart Load) & `H179 b9/b10` (`#809`) hybrid probe authorization:** Authorize two low-risk portal toggles with raw `H179` capture on the maintainer's FlexBOSS21/18kPV to unlock Smart Load locally on hybrids and settle `#809`.
5. **Confirm Local OTA Phase 4 boundary:** Confirm shipping GitHub Catalog version checking in v4.0 while gating actual local flashing to v4.1+ after protocol gaps G1–G5 are closed via disassembly + HIL testing.
