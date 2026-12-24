---
type: Reference
title: "Entities: inheritance, identity, availability"
description: "Entity base classes, and why `unknown` and `unavailable` differ by class."
canonical-for:
  - entity base-class inheritance graph
  - per-class availability semantics (unknown vs unavailable)
  - unique_id formats as implemented
  - entity_id derivation, and why _attr_entity_id is inert
sources:
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/729
  - resource: https://github.com/joyfulhouse/pylxpweb/blob/79be983/docs/inverters/GridBoss_44xxxxxx64.json
  - resource: tests/test_issue_729_cloud_smart_load.py
  - resource: custom_components/eg4_web_monitor/battery_bus.py
  - resource: tests/test_battery_bus.py
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/pull/707
  - resource: custom_components/eg4_web_monitor/number.py
  - resource: custom_components/eg4_web_monitor/base_entity.py
  - resource: tests/test_energy_guard_restore.py
  - resource: tests/test_sensor_entities.py
  - resource: custom_components/eg4_web_monitor/sensor.py
  - resource: custom_components/eg4_web_monitor/binary_sensor.py
  - resource: custom_components/eg4_web_monitor/update.py
  - resource: custom_components/eg4_web_monitor/utils.py
  - resource: custom_components/eg4_web_monitor/coordinator_mixins.py
  - resource: custom_components/eg4_web_monitor/__init__.py
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/pull/657
  - resource: homeassistant/helpers/entity.py (installed Home Assistant, repo .venv)
  - resource: memory/issue-261-hybrid-sensor-flicker.md
  - resource: memory/issue-253-duplicate-has-runtime-data.md
  - resource: memory/issue-262-operating-state-and-i18n-names.md
  - resource: memory/queue-cleanup-2026-07-26.md
  - resource: eg4_web_monitor issues #550, #253, #256, #261, #479
  - resource: eg4_web_monitor PRs #566, #571
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/765
  - resource: tests/test_issue_765_missing_parameter_block.py
  - resource: custom_components/eg4_web_monitor/switch.py
  - resource: custom_components/eg4_web_monitor/select.py
  - resource: custom_components/eg4_web_monitor/clock_discipline.py
  - resource: tests/test_clock_discipline.py
verified-against:
  pylxpweb: 79be983
  eg4_web_monitor: e42ed86
  homeassistant: 2025.11.2
# Section 1 restore-sensor inheritance re-verified at 0708cc52d101dfcaff7e1f813c14d51ce6dae717 on 2026-10-13.
# PR #657 mainline verification: b6644539588d189e4a2fc671b3730609555037e8.
# Scope: section 6 bounded initial-parameter wait claims, re-verified 2026-10-13.
# This immutable inline pin licenses only those claims; unrelated claims retain
# their existing verification pins; prior # Direct battery sections verified against 7bbb0b2 on 2026-10-20.
# Historical verification date: 2026-08-12.
# The refreshed date applies only to the scope above (no wholesale reverification).
# Countdown discovery subsection verified at af613d779035a19412c84a1bcf300b210f2adf32 on 2026-10-23.
# Other sections retain the scoped pins above.
# Peak-shaving registry defaults verified in the PR #707 change set on 2026-11-12.
# Base: ce50c2509d1cb689a2e90eefc907c1a3a5ae2d7e; change provenance: https://github.com/joyfulhouse/eg4_web_monitor/pull/707.
# Only that claim uses this change-set reference; other claims retain their pins above.
# Only the cloud Smart Load binary sensor row rechecked in #729 on base f3c01b9.
# Quick Charge only rechecked against 4b05642 for #745. Other pins retained.
# Reported-setting sensor subsection and table row added 2026-12-18 in the #626/#617 change set. Other pins retained.
# Inverter clock offset subsection, tree line and table row added 2026-12-18 in the #728 Phase 0 change set (base a12d55e, pylxpweb 9a760c5). Other pins retained.
# Clock offset observer scope (CLOCK_FAMILIES) re-verified 2026-12-21 against PR #800 (https://github.com/joyfulhouse/eg4_web_monitor/pull/800), which adds CLOCK_FAMILIES to clock_discipline.py. Other pins retained.
# Only the section 2.4 absent-state paragraph is verified in the #765 change set
# (PR #777) on base e8be518; other pins retained.
# Only the device-info construction paragraph after the device identity table is verified in
# PR #801 (https://github.com/joyfulhouse/eg4_web_monitor/pull/801, #796) against Home Assistant
# homeassistant/helpers/device_registry.py at tags 2026.11.0, 2026.11.1 and 2026.12.3; other pins retained.
last-verified: 2026-12-18
see-also:
  - ../60-history/open-contradictions.md
  - data-semantics.md
---

# Entities: inheritance, identity, availability

Line numbers are pinned per source by the `verified-against:` mapping above — `e42ed86` for
`eg4_web_monitor`, package version `2025.11.2` for `homeassistant`. Each citation names its source
where it is not this repo. Symbol names are the durable anchor.

Two facts on this page are load-bearing and routinely mis-assumed. Read §2 and §4 before
reasoning about any entity-state bug.

## 1. Inheritance graph


```
CoordinatorEntity
├── EG4DeviceEntity                            base_entity.py:63
│   ├── EG4BaseSensor                          base_entity.py:411
│   │   └── EG4InverterSensor                  sensor.py:683
│   │       ├── EG4LastEventSensor             sensor.py:696
│   │       └── EG4QuickChargeRemainingSensor  sensor.py:731
│   ├── EG4ReportedSettingSensor               sensor.py (#626/#617; not an EG4BaseSensor)
│   ├── EG4InverterClockOffsetSensor           sensor.py (#728; not an EG4BaseSensor)
│   ├── EG4BatteryBankEntity                   base_entity.py:600
│   │   └── EG4BatteryBankSensor               sensor.py:755
│   ├── EG4OffGridBinarySensor                 binary_sensor.py:55
│   └── EG4RefreshButton                       button.py:165
├── EG4BatteryEntity                           base_entity.py:114
│   ├── EG4BaseBatterySensor                   base_entity.py:501
│   │   └── EG4BatterySensor                   sensor.py:767
│   └── EG4BatteryRefreshButton                button.py:288
├── EG4StationEntity                           base_entity.py:179
│   ├── EG4StationSensor                       sensor.py:798
│   └── EG4StationRefreshButton                button.py:364
├── EG4OptimisticEntity                        base_entity.py:707
│   ├── EG4BaseNumber                          base_entity.py:995
│   │   └── EG4BaseNumberEntity(+NumberEntity) number.py:178  → concrete number classes
│   ├── EG4BaseTime                            base_entity.py:1083
│   │   └── EG4ScheduleTimeEntity              time.py:185
│   ├── EG4BaseSelect(+SelectEntity)           base_entity.py:1150  → concrete selects
│   └── EG4BaseSwitch(+SwitchEntity)           base_entity.py:1212  → concrete switches
├── EG4FirmwareUpdateEntity                    update.py:54
└── EG4DSTSwitch                               switch.py:1611   (direct CoordinatorEntity)
```

Evidence: `verified-against-code` — class declarations at the cited lines.

At `0708cc52d101dfcaff7e1f813c14d51ce6dae717` (#649), `EG4BaseSensor`, `EG4BaseBatterySensor` and
`EG4BatteryBankEntity` also inherit `_EG4RestoredSensor(RestoreSensor)` alongside
the coordinator branch shown above. This multiple inheritance is
`verified-against-code` — the class declarations in `base_entity.py` and real HA
entity-lifecycle tests in `tests/test_energy_guard_restore.py`. Restart-baseline
rules are owned by [data-semantics.md §4.2.1](data-semantics.md#421-restart-baseline-restoration-649).

Note the split: **measurement** entities descend from `EG4DeviceEntity` / `EG4BatteryEntity` /
`EG4StationEntity`; **control** entities descend from `EG4OptimisticEntity`. The two branches have
deliberately different availability contracts (§2).

### Quick-charge countdown discovery (#692)

At `af613d779035a19412c84a1bcf300b210f2adf32` (2026-10-23),
`sensor.py` -> `_create_quick_charge_remaining_sensor` is the sole inverter
countdown constructor used by initial and late discovery. Both generic discovery
loops exclude `quick_charge_remaining`; late discovery tracks serials for which
the specialized entity was actually submitted. The model/family and
HTTP-or-configured-local eligibility gate is shared by both paths. These claims
are `verified-against-code` (`sensor.py` -> `_create_inverter_sensors`,
`async_setup_entry`, `_create_quick_charge_remaining_sensor`).

The unique ID remains `{serial}_quick_charge_remaining`, and
`EG4QuickChargeRemainingSensor._get_raw_value` reads `quick_charge_status` rather
than a similarly named generic sensor value. With a present device, absent/idle
status returns zero; a missing device returns `None`, and availability follows
the device health contract. `TestQuickChargeDiscovery` in
`tests/test_sensor_entities.py` covers initial/late keys, late eligibility,
repeated discovery, conflicting generic data, and reuse of an existing renamed
HA registry entry without duplicate-ID warnings. This is software evidence
(`verified-against-code`), not a live quick-charge activation test.

### Read-only reported-setting sensors (#626, #617)

`EG4ReportedSettingSensor` derives from `EG4DeviceEntity` directly, not from
`EG4BaseSensor`. It therefore has no `SENSOR_TYPES` entry, restore baseline or dip
guard. `_create_reported_setting_sensors` creates one per `REPORTED_SETTING_SPECS`
entry on every inverter, at setup and in late device discovery. Each is diagnostic and
`entity_registry_enabled_default=False`, and is named by `translation_key`. Unique IDs
are `{serial}_register_99_charge_voltage_reference` and
`{serial}_reported_pv_start_voltage`. The value comes from
`data["parameters"][serial]` through `parameter_settings.setting_source` and
`read_setting`. The source is pylxpweb's freshness record for the register, else
the cache content plus `params_are_local_raw`. A cloud value must be a string, so
a raw write seed over a cloud-sourced value is never read as cloud volts. With
freshness, superseded keys and keys without recorded provenance are skipped.
Cloud register 99 has no captured format and is always unavailable. Unlike the
`EG4BaseSensor` rule in §2.1, a value that does not decode makes the entity
**unavailable**, not unknown. The class has no write method. All of this is
`verified-against-code`, including the #724 rig's real-coordinator seed sequence
(`tests/test_reported_register_settings.py`, offline; no live hardware). It
proves what the decoder accepts, not that every reported value is right.

### Inverter clock offset sensor (#728 Phase 0)

`EG4InverterClockOffsetSensor` also derives from `EG4DeviceEntity` directly. `_create_clock_offset_sensors` creates it at setup and in late device discovery, but only where `coordinator.has_local_register_path(serial) is True`. The identity test matters: a mock's truthy return creates nothing. It is diagnostic, `entity_registry_enabled_default=False`, and named by `translation_key` `inverter_clock_offset`. Its unique ID is `{serial}_inverter_clock_offset`. The value is `ClockObserver.member_view(serial)["offset_s"]` from the observer's own timed read of H12-H14, never from the parameter cache. A failed read keeps the last good reading. A reading older than `READING_MAX_AGE` (3 h, measured on the monotonic clock), or an inverter outside the observer's scope (a family not in `clock_discipline.py` → `CLOCK_FAMILIES`, which holds `EG4_HYBRID`, `LXP` and `EG4_OFFGRID` since #728's LXP fix; a missing or `UNKNOWN` family is never read), makes the entity **unavailable**. The entity subscribes to `ClockObserver.async_add_listener`, because ticks run after the coordinator update, and arms a timer for the reading's expiry. The class has no write method. `verified-against-code` (`sensor.py`, `clock_discipline.py`, `tests/test_clock_discipline.py`, offline).

## 2. Availability semantics DIFFER per base class

This is the single most-cited non-obvious mechanic in this codebase. There is **no** shared
availability rule.

> **Scope of this section.** Everything in §2.1–§2.4 describes the **verified current
> implementation** at `e42ed86` — what the code does. Whether that behaviour is the *intended*
> contract is an open question, recorded as **C10** in
> [../60-history/open-contradictions.md](../60-history/open-contradictions.md#c10--availability-contract-the-audit-contests-a-base-entity-behaviour-the-bug-notes-rely-on):
> the #261 notes treat "missing key → unknown, stays available" as deliberate, while the
> 2026-08-02 audit lists base-entity convergence treating a `None` cache state as fresh data as
> "deliberate, **contested**". Multiple shipped fixes (#253, #258, #261, #479) are built on the
> first reading. **This page does not pick a side.** Read the rows below as observed behaviour you
> must code against today, not as a contract you may rely on surviving adjudication.

| Class | `available` returns | Checks `last_update_success`? | Checks `"error"` key? | Checks key presence? | Cite |
|---|---|---|---|---|---|
| `EG4DeviceEntity` | serial present in `data["devices"]` | **No** | No | No | `base_entity.py:99-111` |
| `EG4BaseSensor` | `device_present_and_healthy()` | Yes | **Yes** | No | `base_entity.py:496-498`; helper `:279-296` |
| `EG4BaseBatterySensor` | parent healthy **and** `battery_key in parent["batteries"]` | Yes | Yes (on parent) | Yes (battery key) | `base_entity.py:584-597` |
| `EG4BatteryBankEntity` | device present, no `"error"`, **and `sensor_key in device["sensors"]`** | Yes | Yes | **Yes (sensor key)** | `base_entity.py:658-676` |
| `EG4BatteryEntity` | parent device present **and** `battery_key in parent["batteries"]` — **does not check `last_update_success`** | **No** | No | Yes (battery key) | `base_entity.py:159-176` |
| `EG4StationEntity` | `last_update_success` and `"station" in data` — **never reads `data["devices"]`** | Yes | n/a | No | `base_entity.py:210-225` |
| `EG4OptimisticEntity._control_device_available()` — a **helper**, not an `available` property; called by `EG4BaseNumber` / `EG4BaseTime` / `EG4BaseSwitch` | success + `_control_discovery_supported` + device exists + `device["type"] == expected_type` (**defaults** to `"inverter"`; see §2.4) | Yes | **Deliberately No** | No | `base_entity.py:762-778` |
| `EG4OffGridBinarySensor` | mirrors `EG4BaseSensor` on purpose (calls the same helper) | Yes | Yes | No | `binary_sensor.py:90-100` |
| `EG4FirmwareUpdateEntity` | `last_update_success` + serial present | Yes | No | No | `update.py:184-190` |
| `EG4ReportedSettingSensor` | `device_present_and_healthy()` **and** a value that decodes for its register | Yes | Yes | **Yes (parameter key, in the representation its source implies)** | `sensor.py` → `EG4ReportedSettingSensor.available`; `reported_settings.py` → `decode_reported_setting` |
| `EG4InverterClockOffsetSensor` | `device_present_and_healthy()` **and** a fresh observer reading with an offset | Yes | Yes | **Yes (observer reading, at most 3 h old)** | `sensor.py` → `EG4InverterClockOffsetSensor.available`; `clock_discipline.py` → `ClockObserver.member_view` |

Every row: `verified-against-code`.

> **Frame: this table is not the whole availability model.** A component-wide
> `grep -rn 'def available'` at `e42ed86` returns **22** definitions, broken down as:
>
> | Group | Count | Where |
> |---|---|---|
> | Listed above as `available` definitions | 8 | `base_entity.py` ×6 (`:99`, `:159`, `:210`, `:496`, `:584`, `:658`), `binary_sensor.py:90`, `update.py:184` |
> | Control base classes that only delegate | 3 | `EG4BaseNumber` (`base_entity.py:1042`), `EG4BaseTime` (`:1128`), `EG4BaseSwitch` (`:1315`) — each `return self._control_device_available()` |
> | Platform subclasses | 11 | **8 change the contract** (§2.4); 3 only delegate — `EG4OperatingModeSelect` (`select.py:234`), `EG4PVInputModeSelect` (`:338`), `EG4BatteryControlModeSelect` (`:594`) |
>
> 8 + 3 + 11 = 22. Per file: `base_entity.py` 9, `select.py` 4, `switch.py` 4, `number.py` 2,
> `binary_sensor.py` / `update.py` / `time.py` 1 each.
>
> Note `EG4OptimisticEntity` defines **no** `available` at all — it defines the
> `_control_device_available()` **helper** (`base_entity.py:762`) that the three control bases call.
> The row above is the helper's contract, not an inherited property.
>
> Resolving an entity's real behaviour means finding its **concrete class** first. A base-class
> table that reads as complete is the same defect this chapter documents for write paths — see
> [controls-and-writes.md §0](controls-and-writes.md#0-the-write-surface-is-not-reliably-enumerable-from-documentation).
> `verified-against-code` at `e42ed86`.

### 2.1 The asymmetry that causes flicker bugs

> **A missing sensor key means `unknown` for `EG4BaseSensor` but `unavailable` for
> `EG4BatteryBankEntity`.**

| Class | Key absent from `device["sensors"]` | Mechanism |
|---|---|---|
| `EG4BaseSensor` | Entity stays **available**, `native_value` is `None` → HA renders **unknown** | `available` never consults key presence; `_get_raw_value()` returns `None` (`base_entity.py:463-493`) |
| `EG4BatteryBankEntity` | Entity becomes **unavailable** | key presence is *part of* `available` (`base_entity.py:676`) |

Evidence: `verified-against-code` — both properties read at `e42ed86`.

This asymmetry is the root of the #261 HYBRID flicker. It compounds with a coordinator behaviour:
**the coordinator writes a sensor key only when its value is non-None**, so a transient transport
gap silently *drops* the key rather than nulling it. That is why `fault_code` read *unknown* while
`battery_bank_soc` read *unavailable* in the same poll.

| Claim | Grade |
|---|---|
| The coordinator omits a sensor key whose value is `None` | `verified-against-code` (`coordinator_mappings.py` → `_map_device_properties`, and the transport/energy overlays) |
| That omission produced the divergent #261 states in the field | `asserted-unverified` — `memory/issue-261-hybrid-sensor-flicker.md` |
| The same defect shape recurred on #479 | `asserted-unverified` — `memory/issue-479-cloud-lost-freeze.md` |

**Engineering rule (applies to the current implementation):** never gate bank/battery data by
*dropping keys*. **Extract-then-null** instead. Dropping keys reproduces the #261 unavailable
flicker under the semantics above. This rule is stable under either resolution of C10 — nulling is
correct whether or not the key-presence behaviour is later changed.

### 2.2 Full state-resolution table (observed behaviour)

| Situation | Resulting state |
|---|---|
| Sensor key missing, `EG4BaseSensor` | **unknown** (entity stays available) |
| Sensor key missing, `EG4BatteryBankEntity` | **unavailable** |
| `"error"` present in `device_data` | **unavailable** for measurement entities; controls stay **available** |
| `has_data == False` on a device | `_process_inverter_object` early-returns a diagnostic-only dict → every runtime key absent → **unknown**, device still "present and healthy" (no `"error"` key set) |
| Value present but `None` | **unknown** |
| Device absent from `data["devices"]` | **unavailable** for device-, battery- and control-scoped entities. **Not** for `EG4StationEntity`, whose `available` never reads `data["devices"]` — a station entity stays available while every device is gone |

Evidence: `verified-against-code` for the availability rows; the `has_data` row is
`verified-against-code` via `device_present_and_healthy` not setting `"error"` on that path.

An offline device therefore reads `Status = offline` with live metrics *unknown*, rather than
blacking out entirely. That this is the **desired** outcome rather than merely the current one is
the #256 fix rationale, and it is `asserted-unverified`
(`memory/issue-256-offline-inverter-blackout.md`); the state resolution itself is
`verified-against-code`.

### 2.3 Controls do not consult the `"error"` key

| Claim | Grade |
|---|---|
| `EG4OptimisticEntity._control_device_available()` does not test for the `"error"` key | `verified-against-code` (`base_entity.py` → `_control_device_available`) |
| Its docstring gives the reason: *"controls are setpoints, not live readings, and stay available through a transport link-down or a transient processing failure"* | `verified-against-code` (the docstring exists and says this) — note that a code comment is evidence of **stated** intent, not of adjudicated intent |
| The same wording appears on `_sync_transport_link_state` and is applied to never-attached `transport_attach_failed` devices | `verified-against-code` (`coordinator_local.py` → `_sync_transport_link_state`) |

Practical consequence: a link-down does **not** currently make controls unavailable. Before
changing that, note that whether the per-class availability split is the intended contract is
**contested under C10** — see the scope note at the top of §2. A change here would alter the
behaviour several shipped fixes depend on, so it needs the C10 adjudication first, not a local
judgement call.

### 2.4 The platform override layer

Concrete platform classes may narrow availability further. These are the overrides that change
the contract rather than simply delegating to the base:

| Class | Site | What it adds |
|---|---|---|
| `EG4ScheduleTimeEntity` | `time.py:320` | `super().available and self.native_value is not None` — **key-presence semantics for a control**, the shape §2.1 attributes to `EG4BatteryBankEntity` |
| `EG4QuickChargeSwitch` | `switch.py` → `_offgrid_without_cloud` at `4b05642` | Without cloud access the switch requires a supported paired route or the [#745 LOCAL dongle exception](controls-and-writes.md#24-the-h233-exposure-this-makes-visible). Forced service calls check the route again. |
| `EG4CloudStoreSwitch` | `switch.py:755` | Unavailable while the cloud-store state is absent — first fetch pending, an older pylxpweb lacking the getter, or a family that genuinely lacks the feature |
| `EG4WorkingModeSwitch` | `switch.py:1387` | Modes flagged `requires_known_state` go **unavailable** while their state key is absent, instead of publishing a fake OFF (#497) |
| `ACCoupleSOCNumberBase` | `number.py:1766` | Unavailable on an absent value, same known-state rationale |
| `SmartLoadNumber` | `number.py:2051` | `super().available`, then treats a held optimistic value as available |
| `EG4SmartPortModeSelect` | `select.py:458` | `_control_device_available(DEVICE_TYPE_GRIDBOSS)` — the expected device type is a **parameter** (`base_entity.py` → `_control_device_available(expected_type="inverter")`), so the "device type is `inverter`" rule in §2 is the default, not a universal |
| `EG4DSTSwitch` | `switch.py:1663` | Its own coordinator-health check; it descends from `CoordinatorEntity` directly, not from the base classes in §2 |

Whole table: `verified-against-code` at `e42ed86`. The remaining overrides delegate to
`_control_device_available()` or `super().available` and do not change the contract. The set
above is derived — not hand-listed — by the rule in the next paragraph (8 contract-changers +
3 pure delegates among the 11 platform `available` definitions in the §2 frame).

**Derivation, so this does not need hand-maintaining:** `grep -rn 'def available'` over
`custom_components/eg4_web_monitor/`, then for each hit read whether the body delegates to a base
(`super().available`, `_control_device_available()`) or adds a condition. Only the latter belong
in this table.

**Absent parameter state reads unknown, not a default value (#765).** Availability and state are
separate. A control can stay available and still report `unknown`.

| Control | Absent-state behavior | Symbol (`switch.py` / `select.py`) |
|---|---|---|
| EPS Battery Backup | `None` while neither the cloud `battery_backup_status.enabled` nor `FUNC_EPS_EN` is present; a stored `False` is still `False` | `switch.py` → `EG4BatteryBackupSwitch.is_on` |
| Working-mode switches | A key that is absent or stored as `None` counts as no state: `is_on` returns `None`. Modes flagged `requires_known_state` also go unavailable for an absent or `None` key; the other modes stay available. A present value that fails to decode also returns `None`, but availability only checks key presence, so in that case every mode stays available with an unknown state | `switch.py` → `EG4WorkingModeSwitch._state_key_present`, `.available`, `.is_on` |
| Operating Mode | `None` instead of `"Normal"` while `FUNC_SET_TO_STANDBY` is absent | `select.py` → `EG4OperatingModeSelect.current_option` |

Before #765 these fell back to OFF or Normal, so a missing or partial parameter block read as a
confident state. Grade: `verified-against-code` in the #765 change set (PR #777) on base
`e8be518`, using the symbols in the table; `tests/test_issue_765_missing_parameter_block.py`
exercises each one. Derivation for future audits: grep the control platforms for a parameter
read with a non-`None` default (`.get(<key>, False)`, a literal fallback after the read) and ask
whether absence reaches it.

## 3. Value pipeline for sensors

| Stage | Behavior | Evidence |
|---|---|---|
| `native_value` runs `_guard_total_increasing()` | Pins downward dips of **10 % or smaller** (≤10 %) for `total_increasing` sensors to the prior high-water mark; larger drops pass through as genuine resets | `verified-against-code` — `base_entity.py:334-342` (`new_val >= _RESET_DETECTION_THRESHOLD * last_reported`), threshold `_RESET_DETECTION_THRESHOLD = 0.9` at `:306`; boundary covered by `tests/test_base_entity.py` (`test_drop_exactly_at_10pct_is_suppressed`) |
| Why 10 % | Matches HA recorder's own reset threshold; dips at or below that boundary trigger a "state is not strictly increasing" warning and are virtually always cloud rounding noise | `verified-against-code` — comment at `base_entity.py:298-305` |
| Non-numeric / `None` / non-`total_increasing` | Returned untouched, cache not updated | `verified-against-code` — `base_entity.py:320-333` |
| `_apply_sensor_config()` | Applies unit / device_class / state_class / icon / options / `translation_key` / precision / entity_category / `enabled_default` from `SENSOR_TYPES` | `verified-against-code` — `base_entity.py:345-408` |

Two typing gaps worth knowing (`verified-against-code`):

- `SensorConfig` (`const/sensors/types.py:16-37`) **lacks** `options` and `translation_key`, even
  though `_apply_sensor_config` reads both (`base_entity.py:371-381`).
- `SENSOR_TYPES` is **not** annotated as `dict[str, SensorConfig]`; only `STATION_SENSOR_TYPES` is
  (`const/sensors/station.py:13`). `base_entity.py:365-367` casts.
- The `enabled_default` check uses truthiness, not `is False` (`base_entity.py:405`).

This guard is the sanctioned alternative to a coordinator-level energy clamp. See
[data-semantics.md](data-semantics.md) §4 — that section is mandatory reading before touching any
energy sensor.

## 4. `_attr_entity_id` was never a Home Assistant attribute — 17 assignments were inert

### 4.1 The finding (historical; remediated in #566)

Home Assistant claims are verified at the pinned package version **2025.11.2**, not at whatever
version happens to be installed. Three different Home Assistant versions exist in virtualenvs in
this working tree, so an unpinned grep is not reproducible evidence.

| Claim | Evidence |
|---|---|
| The string `_attr_entity_id` appears **0 times in the entire `homeassistant` package** — not merely in `helpers/entity.py` | `verified-against-code` — recursive grep over the installed package at `homeassistant 2025.11.2` (8,521 `.py` files) returned 0 matches |
| `Entity` declares a plain `entity_id: str = None  # type: ignore[assignment]` | `verified-against-code` — `homeassistant/helpers/entity.py:441` at 2025.11.2 |
| This repo **had** **17** `_attr_entity_id` assignments across 5 files (`base_entity.py` 6, `button.py` 4, `select.py` 4, `update.py` 2, `binary_sensor.py` 1) | Historical count from the pre-#566 tree; **removed in #566**. At pin `e42ed86`, `rg '_attr_entity_id' custom_components/eg4_web_monitor/` returns **0** (`verified-against-code`) |
| **All 17 were inert.** Nothing in Home Assistant reads that name | `verified-against-code` — the package-wide zero above (unchanged by the deletion) |
| Tracked as issue **#550**; assignments deleted in PR **#566** | `asserted-unverified` — issue/PR metadata are tracker provenance, not code |

`utils.generate_entity_id` (and its sole feeder `clean_model_name`) likewise only fed those
dead attributes. After #566 removed every assignment, both helpers remained as **uncalled
orphans** at pin `e42ed86` (`verified-against-code` — definitions at `utils.py:655` /
`:694`; `rg 'generate_entity_id|clean_model_name' custom_components/eg4_web_monitor/` finds
only those definition sites plus the one internal call from `generate_entity_id` to
`clean_model_name`). PR **#571** deletes both helpers — verified at the PR #571 head; that
deletion lands when the #571 squash merges onto main.

#### Why they were inert — it is the prefix, not the concept

This is the part that made #550 a **one-character** issue rather than a behaviour bug, and it is
easy to get backwards: **the bare `entity_id` attribute is very much alive.** Home Assistant
reads it.

| Fact | Evidence |
|---|---|
| `Entity.entity_id` is a **plain class attribute**, declared in the block commented *"safe to overwrite when inheriting this class"* | `verified-against-code` — `helpers/entity.py:439-441` |
| Home Assistant **consumes** a pre-set `entity_id`: the platform derives the registry's suggested object id from it, at two sites | `verified-against-code` — `helpers/entity_platform.py:873` and `:936`, both `suggested_object_id = split_entity_id(entity.entity_id)[1]` |
| The `_attr_` prefix is only meaningful for names listed in `CACHED_PROPERTIES_WITH_ATTR_`, which the `ABCCachedProperties` metaclass turns into `_attr_`-backed cached properties | `verified-against-code` — `helpers/entity.py:407` (the set) and `:434` (the metaclass) |
| `entity_id` is **not** in that set, so no `_attr_entity_id` → `entity_id` binding exists. Compare `_attr_name`, `_attr_icon`, `_attr_available`, `_attr_unique_id`, `_attr_device_info`, which are declared and do bind | `verified-against-code` — `helpers/entity.py:407-433`, declarations at `:532-550` |

Each of the 17 assignments created an unused instance attribute beside the live one. The strings
were computed correctly and landed one underscore-prefix away from working. #566 deleted the
assignments rather than dropping the `_attr_` prefix — assigning bare `entity_id` would have made
those statements suddenly authoritative over registry object ids (a mass entity-id change on every
existing installation, with statistics and automations attached to the old ids — §8).

### 4.2 What HA actually does

Every entity in this integration sets `_attr_has_entity_name = True`
(`verified-against-code` — `base_entity.py:459, 549, 638, 1011, 1097, 1266`, and the platform
classes). Under that flag, HA composes the display name as *device name + entity name* and derives
the `entity_id` object_id by **slugifying that name** at first registration.

| Consequence | Detail |
|---|---|
| Entity IDs come from **slugified names**, never from `entity_key` constants | `verified-against-code` — HA `Entity`/`EntityPlatform` naming path + the historical `_attr_entity_id` finding |
| Live registry examples | `switch.18kpv_<serial>_eps_battery_backup` (despite `entity_key='battery_backup'`); `sensor.battery_bank_<serial>_battery_bank_max_cell_temperature` — `asserted-unverified` — production entity-registry capture recorded in `memory/queue-cleanup-2026-07-26.md`; not re-captured here |
| **HA freezes `entity_id` at first registration** | A device whose model string drifted across pylxpweb versions shows entities with two different model prefixes. That is one device, not two (`asserted-unverified` — `memory/queue-cleanup-2026-07-26.md`) |

> **Review trap.** Reasoning about entity IDs from `entity_key` constants produces false positives.
> Adjudicate any entity-ID claim against a live registry capture, not against source constants.
> Three reviewer findings were rejected on exactly this basis.

### 4.3 The documented format never took effect

**The trap was in the code, and it was convincing.** Before #566, `_setup_entity_id` and its
siblings built correct-looking, fully-formed entity IDs — model cleaned, prefix applied,
per-device-type branches — and assigned each one to `_attr_entity_id`. Reading that function, the
format below looked authoritative. It was never registered, because the attribute it landed in
does not exist in Home Assistant (§4.1). Those builders were deleted with the inert assignments
in #566; at pin `e42ed86` they are gone (`verified-against-code` — `rg '_setup_entity_id|_attr_entity_id' custom_components/eg4_web_monitor/` returns empty). Any document that still
repeats these strings inherited them from that removed code.

| Format the old code appeared to promise | Reality |
|---|---|
| `eg4_{model}_{serial}_{sensor_name}` (inverter) | **Never registered by HA.** Was built, then written to `_attr_entity_id`, which HA ignores (§4.1) |
| `eg4_{model}_{serial}_battery_{batteryKey}_{sensor_name}` (battery) | Same — was inert |
| `eg4_gridboss_{serial}_{sensor_name}` (GridBOSS) | Same — was inert |

The strings were constructed correctly; they simply went nowhere. Do not use them to predict a live
entity ID, to write a test assertion about registry contents, or to build a dashboard reference.

### 4.4 Two related naming rules

| Rule | Why | Evidence |
|---|---|---|
| **Do not set `_attr_name` when you want a translatable name.** HA's `_name_internal()` returns `_attr_name` if the attribute exists, so it always beats `translation_key` for the NAME | This integration historically set `_attr_name` on every sensor, which made every locale's `entity.*.name` string dead. State/enum translations are a separate path and localize regardless | `asserted-unverified` — `memory/issue-262-operating-state-and-i18n-names.md` |
| **Two `SENSOR_TYPES` keys must never share a display `name`** | Same slug → same `entity_id` candidate, different `unique_id`s → HA keeps **both** as distinct active entities and neither can be deleted. That is the whole of issue #253 | `asserted-unverified` — `memory/issue-253-duplicate-has-runtime-data.md`; the regression guard is a test asserting no two keys in the property map share a `SENSOR_TYPES` name |

## 5. `unique_id` formats — as implemented

**This page is canonical for the unique-ID format table** (adjudication A1). `00-orientation/repo-map.md`
and `60-history/superseded-claims.md` link here rather than restating it.


These are what the code actually emits. `unique_id` **is** honored by HA (unlike `entity_id`), so
these strings are real and stable.

| Entity kind | Format | Cite |
|---|---|---|
| Device sensor | `f"{serial}_{sensor_key}"` | `base_entity.py:454` |
| Individual battery sensor | `f"{serial}_{battery_key}_{sensor_key}"` | `base_entity.py:544` |
| Battery bank sensor | `f"{serial}_battery_bank_{sensor_key}"` | `base_entity.py:633` |
| Station sensor | `f"station_{coordinator.plant_id}_{sensor_key}"` | `sensor.py:837` |
| Off-grid binary sensor | `f"{serial}_off_grid"` | `binary_sensor.py:72` |
| HTTP-only GridBOSS Smart Load Enable binary sensor | `{serial}_smart_port{port}_cloud_smart_load_enable` on the existing port device; disabled by default, independent of mode. Only explicit booleans count. Missing flags, failed reads and lost runtime mean unavailable. | #729 change set: `binary_sensor.py` → `EG4CloudSmartLoadEnable`, `coordinator_mixins.py` → `_cloud_smart_load_enables`, `tests/test_issue_729_cloud_smart_load.py`. See the [register ledger](../40-hardware/registers.md#gridboss-register-ledger) for GB-H229. The [GridBOSS probe](https://github.com/joyfulhouse/pylxpweb/blob/79be983/docs/inverters/GridBoss_44xxxxxx64.json) records the four boolean fields, not the raw response envelope. A serial or range echo mismatch fails closed; actual portal echoes remain unverified. |
| Firmware update | `f"{serial}_firmware_update"` | `update.py:70` |
| Switch | `generate_unique_id(serial, entity_key)` | `base_entity.py:1272` |
| Select | `generate_unique_id(serial, "operating_mode")` (etc.) | `select.py:179` |
| Number / time (via `EG4OptimisticEntity`) | `generate_unique_id(self._retention_serial.lower(), entity_key)` | `base_entity.py:780-782` |
| GridBOSS smart port sensor | `f"{serial}_smart_port{port}_{id_suffix}"`: `power`, `power_l1`, `power_l2`, `current_l1`, `current_l2` (mode-neutral) and `{mode}_today`, `{mode}_total` for each mode | `smart_port_devices.py` → `PORT_SENSOR_SPECS`, `port_sensor_unique_id` ¹ |

All rows: `verified-against-code`. `utils.generate_unique_id` (`utils.py:722-738`) is literally
`f"{serial}_{entity_type}"` plus an optional `_{suffix}`.

¹ Added and verified in the change that made smart ports their own devices (branch
`feat/smart-port-devices`), not at this page's `e42ed86` pin. It replaces the per-mode
`f"{serial}_smart_load{n}_{suffix}"` / `f"{serial}_ac_couple{n}_{suffix}"` device sensors: setup
rewrites those registry entries to these unique IDs (`smart_port_devices.py` →
`async_migrate_to_port_sensors`), keeping entity ID and history. Energy entries map one-to-one
(one per mode). For a power/current sensor that had entries for both modes, only one can be
adopted, decided by a validated status read (the sensor is not created until then) or, where
statuses never validate (#195/#248), by `resolve_port_mode`'s key-presence rule after
`UNVALIDATED_READS_BEFORE_FALLBACK` reads and `UNVALIDATED_SECONDS_BEFORE_FALLBACK`. That
fallback is provisional (`_FALLBACK_OPTION`): on the skip path both modes' keys carry the same
Smart Load registers, so the first validated active mode that disagrees swaps the two entries back
(`_settle_fallback_adoption`). The other keeps its old unique ID and is disabled and marked, not
deleted. `current_l1`/`current_l2` exist with a local transport, or on Cloud once the data has a
per-port current key (`reports_port_currents`; portal `smartLoad{N}L{1,2}RmsCurr`, #243).

> ⚠️ **Case divergence.** `_stable_control_unique_id` lowercases the serial; switch and select
> unique IDs do not. Lettered serials therefore differ in case **between platforms**. This is why
> `flag_offgrid_control_suppression` matches case-insensitively (`verified-against-code` —
> `utils.py:442`, `:451`, `:466`). Any code matching unique-ID suffixes must be case-insensitive.

### 5.1 The `{data_type}` format that never existed

| Claim | Verdict |
|---|---|
| An older unique-ID form `{serial}_{data_type}_{sensor_key}_{batteryKey?}` | **Never implemented.** No Python in this repo's history emits a data-type segment; `git log --all -S` finds that shape only in markdown and one test fixture |
| Why the allowlist still exists | `_DEVICE_UID_DATA_TYPE_SEGMENTS` is kept **purely defensively** and is an allowlist on purpose |

Evidence: `verified-against-code` — the allowlist `_DEVICE_UID_DATA_TYPE_SEGMENTS` in
`__init__.py` and the comment above it, which records the `git log --all -S` result. The claim is
also recorded as **S1** in
[../60-history/superseded-claims.md](../60-history/superseded-claims.md) and as **C1** in
[../60-history/open-contradictions.md](../60-history/open-contradictions.md).

> **Stale-source warning.** `docs/claude/FINAL_VALIDATION_REPORT.md` still states the fictional
> format as fact. **Do not lift entity-ID or unique-ID formats from that file.** The failure chain
> is instructive: documentation-only fiction → a test fixture written to match the docs → real
> registry-cleanup code designed to satisfy the fixture.

## 6. Device identifiers (`DeviceInfo.identifiers`)

| Device | `identifiers` | Parent device | Cite |
|---|---|---|---|
| inverter / gridboss / parallel_group | `(DOMAIN, serial)` — PG serial is `parallel_group_<name>` | the parallel group, when one is found | `coordinator_mixins.py` → `DeviceInfoMixin.get_device_info` |
| individual battery | `(DOMAIN, battery_key)` | `f"{serial}_battery_bank"` | `coordinator_mixins.py` → `DeviceInfoMixin.get_battery_device_info` |
| battery bank | `(DOMAIN, f"{serial}_battery_bank")` | the inverter, `serial` | `coordinator_mixins.py` → `DeviceInfoMixin.get_battery_bank_device_info` |
| station | `(DOMAIN, f"station_{plant_id}")` | — | `coordinator_mixins.py` → `DeviceInfoMixin.get_station_device_info` |
| GridBOSS smart port | `(DOMAIN, f"{serial}_smart_port_{n}")`, n = 1–4 | the GridBOSS, `serial` | `coordinator_mixins.py` → `DeviceInfoMixin.get_smart_port_device_info` ² |

All rows: `verified-against-code`. Cloud PG naming is
`f"parallel_group_{group.name.lower()}"` (`coordinator_mixins.py` →
`DeviceInfoMixin._get_parallel_group_for_device`).

**How the parent is linked depends on the HA version** (`verified-against-code` —
`coordinator_mixins.py` → `DeviceInfoMixin.via_device_link`): `via_device_id`, the parent's
registry device ID from `device_registry.async_get_device_id_by_identifier`, on HA ≥ 2026.8.0b0;
the legacy `via_device` identifier tuple on older HA. The switch is feature-detected on that
helper. From HA 2026.9.0 a legacy `via_device` add raises when attributed to core or to no
integration (a UI entity-ID rename re-add), which drops the entity until the entry reloads.
This table and paragraph were re-verified in the change that introduced `via_device_link`
([#631](https://github.com/joyfulhouse/eg4_web_monitor/pull/631), squash-merged as `4683d58`); the rest of the page stays pinned at `e42ed86`.
² Added and verified with the smart-port devices change (branch `feat/smart-port-devices`).

**Every row is a real `DeviceInfo` built by constructor keywords and read by attribute**
(`verified-against-code` in [PR #801](https://github.com/joyfulhouse/eg4_web_monitor/pull/801), 2026-12-21; see the scoped pin in the front matter).
`via_device_link` returns a plain `dict` of keywords that callers unpack into the
constructor (`DeviceInfo(..., **link)`), and `get_station_device_info` sets
`configuration_url` as an attribute. HA 2026.12 deprecates the `DeviceInfo` mapping methods
(`update()`, `[]` reads and writes, `in`, `get()`, `keys()`, `items()`) and removes them in
2027.12; HA 2026.11, the `hacs.json` minimum, already has the dataclass with a silent mapping
layer, so the attribute form works on both. `tests/test_device_info_attribute_access.py` makes
every mapping method raise and builds each device info above, plus the battery-bank entity's
fallback (`base_entity.py` → `EG4BatteryBankEntity.device_info`).

Because of the parent chain, the `SENSOR` platform must be forwarded **before** every other
platform — it creates the parent devices, and on HA ≥ 2026.8 an unregistered parent leaves the
child unlinked (`verified-against-code` — `__init__.py` → `SENSOR_PLATFORM` / `OTHER_PLATFORMS`).
Between the two groups, setup waits up to 15 s for an in-flight missing-parameter load
(`async_wait_for_missing_parameters`), ending early once every inverter it is loading has
parameters. On timeout the controls are added anyway and setup logs the measured elapsed
time at INFO. This bounds the startup wait; it does not guarantee that parameters are
present when a slow or failed load outlasts it (`verified-against-code`, re-verified 2026-10-13
at mainline `b6644539588d189e4a2fc671b3730609555037e8` --
`__init__.py` → `_async_setup_entry`, `_INITIAL_PARAMETER_WAIT_SECONDS`;
`coordinator_mixins.py` → `ParameterManagementMixin.async_wait_for_missing_parameters`).
[PR #657](https://github.com/joyfulhouse/eg4_web_monitor/pull/657) is change provenance;
the immutable mainline commit is the verification target for this wait behavior
only. Other section 6 claims retain their existing pins.

**Battery identity is serial-first across all three modes**, with in-place registry migration
(`battery_migration.py`), so switching modes no longer duplicates battery devices (#252). Identity
must stay transport-independent.

## 7. Registry-disabled-by-default conventions

| Category | Rule | Cite |
|---|---|---|
| `SENSOR_TYPES` / `STATION_SENSOR_TYPES` rows with `"enabled_default": False` | Honored by `_apply_sensor_config` (truthiness check) | `base_entity.py:405-406`, `sensor.py:832-835`; example `const/sensors/station.py:44-50` |
| **All** schedule time entities | Disabled by default — explicit product decision | `time.py:226` |
| Regime-gated numbers | Default to `is_control_active(control_key, configured_charge, configured_discharge)`; the non-selected SOC/Voltage set starts disabled | `number.py:203-205` |
| Individually pinned | `SmartLoadNumber` (`number.py:2020`), `StartChargePowerNumber` (`number.py:2345`), `EG4SmartLoadSwitch` (`switch.py:1086`), some `EG4WorkingModeSwitch` rows (`switch.py:1373`) | as cited |

All rows: `verified-against-code`.

`PeakShavingNumber` does not disable its power rows on pure-LOCAL connections;
its SOC/voltage rows follow the regime-gated rule above.
`verified-against-code` in the [PR #707 change set](https://github.com/joyfulhouse/eg4_web_monitor/pull/707) (`number.py` →
`PeakShavingNumber.__init__`, `EG4BaseNumberEntity.__init__`).

## 8. Renaming and retiring entities

| Rule | Consequence | Grade |
|---|---|---|
| Statistics carry over **only** if `unique_id` is unchanged | Changing a `unique_id` orphans the recorded history | `asserted-unverified` — Home Assistant recorder behaviour as relied on in `memory/queue-cleanup-2026-07-26.md`; not re-verified against HA source here |
| A semantic level-shift on an **unchanged** `unique_id` must be documented as breaking | Nothing breaks mechanically, but the recorded series changes meaning mid-stream, and no consumer can detect that from the data | `inferred` — follows from the row above plus the fact that HA stores statistics against `unique_id` with no versioning |
| Renaming an entity's display name affects **new** registrations only | Because `entity_id` is frozen at first registration — see §4.2, which owns that fact and its evidence | `inferred` — from the freeze behaviour in §4.2 |

## Direct battery devices

At `7bbb0b2`, `BatteryBusSensor` derives directly from `CoordinatorEntity` and
`SensorEntity`. Its unique ID is
`battery_bus_{entry.entry_id}_unit_{unit}_{key}`; device identity uses the same
entry/unit prefix. This is an explicit address identity, not a claimed BMS
serial or automatic join to existing inverter battery entities. Unit removal
from a poll makes that unit's sensors unavailable; a responding unit whose
field is absent remains available with an unknown value. Individual cell and
temperature-channel entities are disabled by default. Grade:
`verified-against-code` (`battery_bus.py`, `tests/test_battery_bus.py`).

At `7bbb0b2`, the device-removal hook refuses removal of a configured unit
even when it is missing from a poll. Explicit removal from the configured unit
list allows cleanup of that former address. Grade: `verified-against-code`
(`device_removal.py`, `tests/test_battery_bus.py`).
