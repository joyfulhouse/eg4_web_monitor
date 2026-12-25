---
type: Reference
title: "Data semantics — the rules behind this project's repeated regressions"
description: "What values mean and the traps in interpreting them."
canonical-for:
  - staleness, carry-forward and eviction rules
  - daily-energy diagnostic lineage, eligibility and guard expirations
  - per-inverter consumption source comparisons and receipt evidence
  - 12000XP load-side consumption formula and its lifetime offset
  - direct battery projection, cell-voltage presentation and consumer acceptance boundaries
  - capability gating by inverter_family (never by model-name substring)
  - INVERTER_FAMILY_UNKNOWN as a truthy string
  - energy monotonicity, consumption vs load, the total_increasing clamp ban
  - float tolerance on quantized deltas
  - battery accumulation keyed by serial; reg 96 unreliability
  - parameter cache seeding after writes
  - the time.monotonic() fresh-boot throttle trap
sources:
  - resource: tests/test_consumption_evidence.py
  - resource: docs/DATA_MAPPING.md
  - resource: pylxpweb src/pylxpweb/devices/inverters/base.py
  - resource: https://github.com/joyfulhouse/pylxpweb/pull/419
  - resource: tests/test_parallel_group_energy_continuity.py
  - resource: tests/test_parallel_group_midnight_alignment.py
  - resource: custom_components/eg4_web_monitor/group_day_alignment.py
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/779
  - resource: custom_components/eg4_web_monitor/coordinator_mappings.py
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/619
  - resource: tests/test_hybrid_energy_fallback.py
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/702
  - resource: https://github.com/joyfulhouse/pylxpweb/issues/396
  - resource: custom_components/eg4_web_monitor/energy_evidence.py
  - resource: custom_components/eg4_web_monitor/energy_provenance.py
  - resource: tests/test_daily_energy_evidence.py
  - resource: custom_components/eg4_web_monitor/battery_bus.py
  - resource: tests/test_battery_bus.py
  - resource: pylxpweb src/pylxpweb/transports/battery_modbus.py
  - resource: pylxpweb src/pylxpweb/battery_protocols/eg4_master.py
  - resource: pylxpweb src/pylxpweb/battery_protocols/eg4_slave.py
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/574
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/176
  - resource: https://github.com/joyfulhouse/pylxpweb/issues/384
  - resource: https://github.com/joyfulhouse/pylxpweb/pull/386
  - resource: custom_components/eg4_web_monitor/utils.py
  - resource: custom_components/eg4_web_monitor/sensor.py
  - resource: custom_components/eg4_web_monitor/const/device_types.py
  - resource: custom_components/eg4_web_monitor/coordinator.py
  - resource: custom_components/eg4_web_monitor/coordinator_local.py
  - resource: custom_components/eg4_web_monitor/coordinator_http.py
  - resource: custom_components/eg4_web_monitor/coordinator_mixins.py
  - resource: custom_components/eg4_web_monitor/base_entity.py
  - resource: custom_components/eg4_web_monitor/const/sensors/inverter.py
  - resource: tests/test_energy_guard_restore.py
  - resource: tests/test_local_daily_sample_provenance.py
  - resource: tests/test_diagnostics_acquisition_times.py
  - resource: tests/test_energy_provenance_adoption.py
  - resource: custom_components/eg4_web_monitor/diagnostics.py
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/694
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/666
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/649
  - resource: pylxpweb src/pylxpweb/transports/data.py
  - resource: memory/issue-227-consumption-no-reset-local-clamp.md
  - resource: memory/issue-258-battery-rr-reg96-unreliable.md
  - resource: memory/issue-258-beta18-carry-forward.md
  - resource: memory/issue-259-control-gate-family-aware.md
  - resource: memory/issue-346-daily-energy-float-boundary.md
  - resource: memory/issue-348-one-inverter-all-unknown.md
  - resource: memory/issue-479-cloud-lost-freeze.md
  - resource: memory/issue-514-capacity-percent-fake-zero.md
  - resource: memory/issue-544-generator-power-offgrid.md
  - resource: memory/voltage-param-scaling-cloud-vs-local.md
  - resource: memory/consumption-energy-sources.md
  - resource: memory/queue-cleanup-2026-07-26.md
  - resource: eg4_web_monitor issues #170, #256, #258, #261, #300, #367, #378, #380, #490, #511, #516
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/pull/569
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/570
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/648
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/661
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/664
  - resource: tests/test_base_entity.py
  - resource: tests/test_gridboss_listener_lifecycle.py
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/pull/665
  - resource: tests/test_released_family_discovery.py
  - resource: https://github.com/joyfulhouse/pylxpweb/pull/382
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/612
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/659
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/739
  - resource: tests/test_issue_739_offgrid_family.py
  - resource: tests/test_model_write_safety.py
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/760
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/740
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/767
  - resource: tests/test_issue_767_h19_identity.py
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/730
  - resource: tests/test_issue_659_offgrid_consumption.py
  - resource: custom_components/eg4_web_monitor/consumption_continuity.py
verified-against:
  # Section 4.3.3 (#659) describes PR #776 merged with v3.5.2 (cb581df) and pylxpweb
  # 0.10.0; licensed per claim by its inline #659 citation until that PR merges.
  # Section 2.1.3 (#767) only: discovery and gate claims at 0851b3d, the beta.3
  # replay at 24d9dfa (v3.5.2-beta.3); the detection
  # retry is licensed by PR #771 until re-pinned to its merge commit; pylxpweb fe501a3.
  # Beta.4 changes only: d5ce6bf with pylxpweb fe501a3.
  # #745 Quick Charge only, eg4_web_monitor 4b05642 and pylxpweb 0.10.0b19. Other claims retain their pins.
  # Sections 2.1 and 2.2 control eligibility updated at
  # 895cbe20b20c5ac65a02f0fbcc7fc24e83adc88b with pylxpweb b18.
  # Section 4.2.3 guard events only: #666/#694 verified at
  # 138a380ef54de040c722a4f37d8a38da232d89d1 on 2026-12-12.
  # Sections 4.2.4 and 4.3: #659/#702 comparisons and regression tests at
  # 9fa893ea770f542d688eb04b5b45181ba61526b9, pylxpweb b16 at
  # 79be983fe809db3c58c20027841fde64c70c33d8. Older claims retain their pins.
  # Section 4.2.2 restore snapshot replay (#666) verified at
  # 52113e0a12c06172f798af0f0de8147da8f1889a against f3c01b9.
  # Partial-group energy (#619) verified at 23670be0de73d68191b694ca3aee7b3b6bdb754e.
  # Staggered member resets (#779) verified against the PR #780 change set;
  # licensed per claim by its inline #779 citation until merged.
  # Other sections retain their pins.
  # Section 2.1.2 describes the issue #739 change set against base
  # 91cf5dab536fdc8be9e8fcb48c9ef7ed567e1d62 and pylxpweb v0.10.0b15
  # (ff3389d0204e471e858771f3856fdbd403a49192); licensed per claim by its
  # inline issue #739 citation until the change merges.
  # Section 2.1.1 regression verified at e24fc95; consumer code at cb7b6c8;
  # library source at
  # bce390936f2068000b7a53e2e981e9399139753f (released b13). Other sections
  # retain their existing scoped pins.
  # Section 4.3.2 re-verified at e4ca3f0f23254ee280669854eaafedef1c3e9f27.
  # Section 4.3.1 startup policy re-verified at d889f82feb88e75d4518fd09d5efc8224e8618ad.
  # Section 4.2.2 verified at a9bab41 (scoped LOCAL day provenance).

  # Sections 4.3.1-4.3.2 were re-verified at mainline 89fe2957f6b2e6c4132ea1c0e979354a02bf1b1e
  # on 2026-10-14; other sections retain their scoped pins below.
  # Page verified at 9f6d6e2; the off-grid write-routing sections (H161,
  # Quick Charge/H233) were falsified by PR #569 and re-verified at e9853eb
  # for the #570 sweep ingest — those sections carry their pin inline.
  # Claims describing the PR #600 change set itself (the sweep-extended
  # protected set, the quick-charge fail-closed predicates, the schedule
  # and QuickChargeDuration family gates) are licensed PER CLAIM by their
  # inline PR #600 / issue #570 citations — the pin itself stays
  # commit-only per _conventions.md. Re-pinned at the 2026-08-30 release
  # cut (#559 precedent): PR #600 merged as d8e2027; that historical
  # whole-page pin remains the baseline for sections not re-verified below.
  # Direct battery projection only is re-verified at these pins. Other sections
  # retain previous page pins (eg4_web_monitor d8e2027, pylxpweb 204b95d)
  # and their explicitly scoped inline pins.
  # Section 4.2.4 is verified at the current integration/library pins.
  # Section 4.2.3 retains ca2bbf0; prior sections
  # retain their scoped pins, including direct battery projection at 7d697a4.
  # Direct battery master-reconstruction diagnostics (pylxpweb #384) only:
  # library symbols at pylxpweb v0.10.0b22 (767a08b483f30bcadc5f4a9089a8404bdce91bba);
  # consumer claims licensed by their inline PR #783 citation until it merges.
  # Other claims retain their pins.
  eg4_web_monitor: 0b7cbb6b15efb5fce05f598bc89cf1f7304e308a
  pylxpweb: cac7a9f498aa20528577a08ce1541fdb59f77481
# Section 4.2.1 re-verified at 0708cc52d101dfcaff7e1f813c14d51ce6dae717 on 2026-10-13; other sections retain their pins.
# Direct battery projection re-verified against 7d697a4d4c66ef151588faa12c999a25be50c22e on 2026-10-22.
# Partial-group runtime behavior re-verified at e5fa860 on 2026-10-20.
# #766 pointer in the #570 gate table only: base 392d303 plus the #766 change set.
# The `shown_with` note in the gate table and the H160 consequence row were checked 2026-12-24 against the #859 change set; other claims retain their pins.
last-verified: 2026-12-24
see-also:
  - ../40-hardware/registers.md
  - ../60-history/open-contradictions.md
  - ../60-history/superseded-claims.md
---

# Data semantics — the rules behind this project's repeated regressions

Line numbers are pinned per repo by the `verified-against:` mapping above — `9f6d6e2` for
`eg4_web_monitor`, `204b95d` for `pylxpweb`. Each citation names its repo where it is not this one.
Symbol names are the durable anchor.

**Read this page before changing anything that touches sensor values, entity lifetimes, or
capability gates.** Every section below corresponds to a defect class that has shipped more than
once. Several of them are *irreversible for the user* when they go wrong — a wrong purge deletes
entities and the customizations attached to them.

## 1. Staleness, carry-forward and eviction

### Partial parallel-group outages (#619)

At `e5fa860`, `_process_parallel_group_object` computes runtime measurements
from members whose cloud `is_lost` flag is false, using a shallow group copy.
The original membership remains intact for discovery and controls. The result
includes `has_lost_member` and `available_member_count`; a member lost before
its first runtime payload still counts as missing. A cloud-lost member blanks
the group's inverter-derived daily and lifetime energy even when the portal
returns a numeric aggregate. Grade: `verified-against-code`
(`coordinator_mixins.py`, `tests/test_issue_479_cloud_lost_blanking.py`).

For a **known member set**, a missing numeric contribution invalidates that
LOCAL or locally derived HYBRID counter and its dependent consumption balance
for the affected period. Zero is a reading. A cloud group without an accepted
energy snapshot reports unknown, not placeholder zeros. Complete independent
GridBOSS CT overlays still run afterward. Grade: `verified-against-code`
(`coordinator_mappings.py` → `blank_incomplete_group_energy`,
`coordinator_local.py` → `_process_local_parallel_groups`,
`coordinator_mixins.py` → `_process_parallel_group_object`;
`tests/test_parallel_group_energy_continuity.py` →
`test_incomplete_group_after_restart_does_not_reset_recorder`).

**Staggered member resets (#779).** Members reset their daily counters on
their own clocks. On one production HYBRID install, HA saw the two inverters'
daily counters drop to 0 about ten seconds apart. For one poll the group
published `0 + <other member's previous-day value>`. HA's recorder counts both
that drop and the later drop to 0 as meter resets, so the intermediate value was
added to the sum each night. Grade: `asserted-unverified` (production state
history and 5-minute statistics, recorded in
[#779](https://github.com/joyfulhouse/eg4_web_monitor/issues/779)).

On the same install, 3.5.2-beta.11 withheld the group's Charging, Discharging and Yield for 18 seconds at midnight
of 2026-12-24, and the first hour's statistics had no false energy (charging 1.1 kWh, 15.1 the night before).
One system, one night. Grade: `asserted-unverified`, same issue.

LOCAL groups and locally derived HYBRID groups now track the rollover per
member. Cloud group aggregates (`source == "http"`) are server-computed and
unchanged. Grade: `verified-against-code` (`group_day_alignment.py` →
`withhold_staggered_daily_resets`, called from `_process_local_parallel_groups`
and, for derived provenance only, `_process_parallel_group_object`;
`tests/test_parallel_group_midnight_alignment.py`).

- **Reset:** each balance counter of the member that was at least
  `MIN_RESET_KWH` (0.5 kWh) on the previous poll fell below 0.9 of that value.
  A member with no counter that large resets when each positive counter does.
  The ratio matches `_RESET_DETECTION_THRESHOLD` in `base_entity.py`. One
  counter stepping down while the member's others hold is not a reset.
- **Window:** the first reset opens it. Members with a positive balance counter
  on the previous poll, or reported for the first time in this poll, are
  expected to reset.
- **While open:** every balance counter (`BALANCE_KEYS`) and the dependent
  consumption are withheld. A member that has reset stays reset while it
  counts up again.
- **Close:** the window closes when every expected member still in the group
  has reset, or after `MAX_HOLD` (3 minutes).
- **History:** a reading is compared only while it is at most `HISTORY_TTL`
  (15 minutes) old. Polls with an error-marked (LOCAL) or lost (HYBRID) member
  are skipped, because that group is not published.

Blind spots:
- There is no history for the first poll after a restart.
- A stagger longer than `MAX_HOLD` (for example a member clock an hour off)
  publishes the mixed value once the window ends.
- With a poll interval longer than `MAX_HOLD`, the last member's reset opens a
  second window, so the group stays unknown for one more poll.
- A member whose counters are all below 0.5 kWh, one of which ticks up in its
  first new-day poll, shows no drop. If it is expected, the window holds to
  `MAX_HOLD`. If it resets first, no window opens.
- A member whose counters drop mid-day withholds the group for at most
  `MAX_HOLD`. The lower value is then published.

This does not establish which device reset first or why, and no reset timezone
is inferred.

Reordering known members is not removal. If discovery omits a serial entirely
or substitutes another, a complete sum for the new set need not be comparable
to the previous meter. [#619](https://github.com/joyfulhouse/eg4_web_monitor/issues/619)
remains open for that continuity policy; no unobserved energy is reconstructed.

### 1.1 The rules

| # | Rule | Rationale | Evidence |
|---|---|---|---|
| 1 | **Once published, never silently dropped.** `_apply_battery_carry_forward()` keeps a battery in the dict once it has been published | A cloud payload that momentarily omits or re-keys a battery must not vanish its entities | `verified-against-code` — `coordinator_http.py:598-696` |
| 2 | **Staleness is expressed as data, not as availability.** Carried entries keep their **old** `battery_last_seen` | The consumer can see the entry is stale; the entity does not flap | `verified-against-code` — same |
| 3 | **Bound every never-evict rule.** LOCAL keeps a 6 h eviction bound so a physically removed pack converges without a restart | `BATTERY_CARRY_FORWARD_MAX_AGE = timedelta(hours=6)` | `verified-against-code` — `coordinator_mixins.py:382`; enforced at `coordinator_local.py:492-524` |
| 4 | **Eviction must run unconditionally per merge**, not only on empty polls | The original eviction was gated on an empty poll and was therefore **unreachable** on non-empty polls — a removed pack stayed frozen until restart (#300) | `verified-against-code` — `coordinator_local.py:479-488` ("Age-based eviction must run on every merge, not only on empty…") |
| 5 | **Freshness must be relative, not absolute.** The supplemental-battery gate counts a transport battery as "surfaced" only if its `last_seen` is within a short window **of the freshest sibling** | Relative ⇒ poll-interval agnostic, needs no clock read, and is shorter than the transport-freshness overlay window so cloud data is ready before the overlay switches | `verified-against-code` — `coordinator_http.py` → the supplemental-battery gate and the transport-freshness constant |
| 6 | **Status codes may be carried forward; measurements may not.** `fault_code` / `warning_code` carry forward across link-down polls (no other source of truth); measurements stay honestly absent | | `verified-against-code` — the fault/warning carry-forward in `coordinator_mixins.py`; `asserted-unverified` (`memory/issue-261-hybrid-sensor-flicker.md`) for the rule's origin |
| 7 | **Cloud freshness must be gated on the portal's own `lost` verdict.** A `lost:true` payload still returns `success:true` with the last register mirror — indistinguishable from live data unless you read the flag | This is #479 | `portal-correlated` — verified against live portal payloads during #479 |
| 8 | Parameter/param-cache carry-forward: a single failed range read must **not** blank parameter-backed controls for an hour. Sticky carry-forward + a **2-minute retry floor** + a per-device retry set, at both the integration and library layers | This is #282 | `verified-against-code` — retry floor `coordinator_mixins.py:371`; retry set `coordinator_local.py:2174-2202` |

### 1.2 The meta-rule: independent staleness heuristics fight each other

> **Contradictory assumptions compound.** The never-evict accumulator assumes "seen once ⇒
> reappears" — true for rotating firmware, **false** for non-rotating firmware. Combined with the
> supplemental gate and the freshness overlay, a battery's *single* local appearance poisoned it:
> the cached entry made the gate believe all batteries were surfaced, so the cloud refresh that had
> been keeping it alive switched off.
>
> **When adding a staleness rule, enumerate what the other rules already assume.**
>
> Evidence: `asserted-unverified` — `memory/issue-258-battery-rr-reg96-unreliable.md`.

### 1.3 Never blank by dropping keys

Because availability semantics differ per base class (see
[entities-identity-availability.md](entities-identity-availability.md) §2), *how* you express
"no value" changes the entity state:

| Technique | Result on `EG4BaseSensor` | Result on `EG4BatteryBankEntity` |
|---|---|---|
| Drop the key | unknown | **unavailable** ← flicker |
| **Extract-then-null** (key present, value `None`) | unknown | unknown |

**Always extract-then-null.** #479's blanking used a keep-set and nulled at 4 levels for exactly
this reason. Evidence: `verified-against-code` — `coordinator_mappings.py:273-382`
(`LOST_KEEP_SENSOR_KEYS`, `LOST_KEEP_BATTERY_KEYS`, `CLOUD_SUPPLEMENTAL_LOST_KEYS`).

### 1.4 Carry-forward guard list

| Guard | Why | Evidence |
|---|---|---|
| Exclude legacy **migration aliases** from carry-forward | Otherwise a migration is blocked by "legacy key still active" | `verified-against-code` — `coordinator_http.py:598-696` |
| **Supersede** a cached key whose serial is republished under a new key | Prevents a duplicate identity surviving a re-key | `verified-against-code` — same |
| LOCAL rr-cache uses the **same 6 h bound**, with authoritative retirement | Symmetry with the cloud path | `verified-against-code` — `coordinator_local.py:492-524`, `:1494-1497` |

## 2. Capability gating: family, never model-name substring

### 2.1 The rule

> **Gate capability on the detected `inverter_family`. Never on a model-name substring alone.**

Gating on `model.lower()` substrings produced **zero** control entities for an `"SNA-US 15K"`
(a 15 kW EG4_OFFGRID unit, device type code 54) — while an `"SNA-US 12K"` matched by accident on
`"12k"` and a `"12000XP"` matched on `"xp"`. That is issue #259.

`verified-against-code` at `895cbe20`. In `utils.py`,
`is_supported_control_model` requires a recognized family, rejects configured
substitutes and model fallback, and checks any supplied raw code against the
library map. Sensor profiles can still use a model hint. The #760 H19 value
16390 gets single-phase presentation while its control family stays UNKNOWN.
`tests/test_model_write_safety.py` covers initial and stale control decisions.
The [#760 capture](https://github.com/joyfulhouse/eg4_web_monitor/issues/760#issuecomment-7725545883)
supports I20 as EPS R at 230.1 V (`portal-correlated`). At pylxpweb `fe501a3`, `BaseInverter`
uses `with_single_phase_eps` before validating either transport read.
`verified-against-code` via `tests/unit/devices/test_sna_pro_eu.py`.
An explicit UNKNOWN transport uses the default measurement decoder.
A forced feature refresh skips optional control inference for that code. See the
[dated integration review](../../docs/analysis/2026-12-15-inverter-gaps.md).

### 2.1.1 Released recognition acceptance (#612; recognition only for #659)

`verified-against-code` — at integration `cb7b6c8`, the manifest and test
requirements pin the published dependency containing pylxpweb PR #382. Earlier
issue comments saying the integration still pins b12 describe an older state.
The current dependency pin remains owned by `manifest.json`.

The released library's feature detection (`InverterFeatures.from_device_type_code`)
and local discovery (`discover_device_info` via `get_model_family_name`)
recognize exact raw code **20** as `LXP` and **2102** (`0x0836`) as
`EG4_OFFGRID`, preserving the raw code. They do not mask arbitrary high bytes.
Grade: `verified-against-code` — pylxpweb
[`_features.py`](https://github.com/joyfulhouse/pylxpweb/blob/bce390936f2068000b7a53e2e981e9399139753f/src/pylxpweb/devices/inverters/_features.py)
and
[`discovery.py`](https://github.com/joyfulhouse/pylxpweb/blob/bce390936f2068000b7a53e2e981e9399139753f/src/pylxpweb/transports/discovery.py).

At integration `e24fc95`, `tests/test_released_family_discovery.py` supplies raw identification inputs to
the installed library's real `HybridInverter.detect_features` and
`discover_device_info`, passes the detected features through
`DeviceProcessingMixin._extract_inverter_features`, and invokes number, switch,
and select platform setup. It covers initial and late discovery, duplicate
prevention, code-20 `GEN-LB-EU 3.6K` controls, code-2102 off-grid exclusions, and
an unknown high-byte variant. The historical consumer gates were those in
`is_supported_control_model`, `_create_number_entities`, and
`_create_switch_entities` at `cb7b6c8`; discovery does not establish physical
control semantics. Grade: `verified-against-code`.

Software acceptance is separate from reporter confirmation on the affected
units. Identification and platform setup establish neither new register-write
evidence nor resolution of #659's consumption discrepancy. The reported models
and raw codes are `asserted-unverified` hardware observations from the reporters
in #612 and #659; this regression checks software behavior for those inputs.

### 2.1.2 Config-flow discovery and the stored family (#739)

`verified-against-code` — §2.1.1's "local discovery" is pylxpweb's
`discover_device_info`. The integration's config flow did not use it:
`_config_flow/discovery.py` → `_get_model_from_device_type` kept its own
device-type table (54, 2092, 10284, 12, 44, 50) and stored `EG4_HYBRID` for any
other code, including 38 (6000XP variant), 2102 and 20. pylxpweb corrects the
transport register map at runtime, but the static first refresh
(`_build_static_local_data` → `_features_from_family`, whose
`InverterFeatures.from_family` ignores a code that contradicts the family),
platform setup, and the setup-time registry cleanups read the stored family.
For a code-38 unit stored as `EG4_HYBRID` those cleanups removed
`eps_apparent_power_l1/l2` and `battery_discharge_power`, and EG4_HYBRID-only
controls were created.

The #739 change derives the discovered family from pylxpweb's
`DEVICE_TYPE_CODE_TO_FAMILY`, so the two tables cannot drift. At setup,
`_async_correct_stored_inverter_families` rewrites only `inverter_family` for a
stored transport whose stored `device_type_code` pylxpweb maps to a different
family. It leaves alone entries with no stored code, codes pylxpweb does not map,
GridBOSS transports, and legacy aliases of the correct family. The call sits
directly before coordinator construction with no `await` between them, and
`EG4ConfigFlow._build_entry_data` applies the same correction. Every flow save
(create, reconfigure, hybrid conversion) goes through that method, so a
reconfigure flow opened before the correction cannot write the stale family back
(PR #742 review). Regressions:
`tests/test_issue_739_offgrid_family.py`. The reporter's 6000XP and type code
are `asserted-unverified` hardware observations (issue #739). The [#740 follow-up](https://github.com/joyfulhouse/eg4_web_monitor/issues/740#issuecomment-7725395601)
reports correct runtime detection and stale registry metadata on beta.2
(`asserted-unverified`). At `895cbe20` the local code-38 path and
`_refresh_6000xp_model` in `coordinator_local.py` target that exact old
label and preserve user names (`verified-against-code`).

**Entries without a stored code** come from the version 1 migration. They store
no family either: the one picked by hand was often left at its default, and only
an unused key ever held it. Their static first refresh therefore had the sensors
of every phase and PV4-PV6, and Home Assistant kept them. On a local entry,
`coordinator_local.py` → `_confirm_type_code` now compares the live H19 with the
stored code. If they differ, or the entry has no firmware version, it reads H19 a
second time and the serial number once. If the code matches and the serial number
is the configured one, code, family and live firmware version are stored, so that
the next start knows the inverter. Codes without a family in pylxpweb (0, 50,
unknown ones) are never stored; 16390 is stored with `UNKNOWN`. The running entry
isn't reloaded: `options_changed` in `__init__.py` recognizes this save
(`saved_entry_data`). A HYBRID entry doesn't need it, because its first refresh
already uses live data. `EG4ConfigFlow.async_step_reconfigure_phase` sets the
phase of an existing inverter, which these entries never stored
(`verified-against-code`, `tests/test_store_type_code.py`,
`tests/test_reconfigure_phase.py`).

### 2.1.3 H19 = 0 and the session detection cache (#767)

**A stored family is not an identification.** For a code pylxpweb does not
map, including 0, `_config_flow/discovery.py::_get_model_from_device_type`
stores model `Unknown` and family `EG4_HYBRID` as the historical default
register map. Two codes have their own branches before that default: 50 stores
GridBOSS / `MID_DEVICE`, and 16390 (0x4006) stores SNA PRO-EU / `UNKNOWN`. §2.1.2's correction leaves unmapped codes alone
(`verified-against-code` at `0851b3d`; PR #771 adds
`tests/test_issue_767_h19_identity.py`, which replays it).
[#767](https://github.com/joyfulhouse/eg4_web_monitor/issues/767) is an
LXP 3.6K with firmware AAAA-221D on a dongle in HYBRID. Its entry holds exactly
that triple plus code 0. Every parameter read in the attached diagnostics has
H19 = 0, beside coherent neighbors H15-H18 and HOLD_MODEL 0x00011AA6. The unit
and its readings are `asserted-unverified` reporter data. Because discovery
and the runtime reads agree on 0, H19 is persistently zero on this unit. A
partial read or a detection race would not produce that agreement.

**Why controls disappeared.** An offline replay of the reporter's frame through
`is_supported_control_model` gives these results:

- **beta.3** (`v3.5.2-beta.3`, `24d9dfa`): controls appear in HYBRID through the
  `"lxp"` model-name substring in the cloud name `LXP 3.6K`, and in the static
  startup frame built from the stored default. The substring set is
  `const/diagnostics.py` → `SUPPORTED_INVERTER_MODELS` at that tag.
- **beta.4 onward** (`0851b3d`): no controls appear for any frame, by the design
  described in §2.1.

The family was never identified from H19, so this is the intended fail-closed
behavior, not a detection regression. Each replay is `verified-against-code` at
the commit named in its bullet.
The reporter's earlier version and mode are unconfirmed.

**What may not open controls:**

- **The stored family.** It is the unmapped-code default. A genuinely positive
  stored identification also cannot detect a replaced inverter, a moved dongle
  or a firmware change. Readback cannot detect a wrong mapping either (#558).
  Stored families have been wrong in the field before (§2.1.2, #739).
- **The cloud name.** `LXP 3.6K` is a model-name substring, which §2.1 excludes.
- **The cloud `dtc` field.** pylxpweb `tests/samples/login.json` at `fe501a3`
  shows `dtc: 1` for an 18KPV, a FlexBOSS21 and a GridBOSS, whose H19 codes are
  2092, 10284 and 50. The field does not use H19 numbering, and no mapping to
  families exists. Its meaning is `asserted-unverified`.
- **An LXP assumption.** Assuming LXP would still lack register-level write
  evidence for this firmware (README write-access rule).

The firmware evidence is limited. The repository holds no other AAAA-firmware
data. The entry stored the same firmware string when it recorded code 0, so a
firmware change does not explain the 15 December onset. Nothing indicates
whether AAAA-2521 would populate H19.

**Session cache.** At pylxpweb `fe501a3`, `BaseInverter.detect_features` returns
its first result unless forced. That result has code 0 when the parameter cache
lacks `HOLD_DEVICE_TYPE_CODE`, and `None` when the key is present with no value.
`from_modbus_transport` also caches code 0 when its single H19 read raises, and
sets `_features_detected`. At `0851b3d` the integration never forces detection, so
any of these paths closes controls for the whole session
(`verified-against-code`, offline repro). PR #771 adds
`coordinator_mixins.detect_inverter_features` on the HTTP/HYBRID path
(`_process_inverter_object`), the LOCAL poll path and the background-load path. When the cached code is 0 or `None` and parameters hold a
nonzero H19 that is not 0xFFFF and not GridBOSS 50, it forces detection once. That uses
the same evidence a restart would. An existing nonzero identity is never
replaced, and an H19 that reads 0 stays UNKNOWN. The transport register map is
unchanged, as on the HYBRID path. pylxpweb 0.11.0 (checked at `c09fba7c`, before the
release) no longer caches a result without H19, and treats 65535 and 50 like a
missing code. A code that really reads 0 is still cached, so the workaround still
covers an early 0
(`verified-against-code`, offline repro).

### 2.2 The gate inventory

| Gate | Semantics | Fails… | Cite |
|---|---|---|---|
| `is_supported_control_model()` | family and provenance check in §2.1 | closed | `895cbe20` `utils.py` |
| `is_offgrid_family()` | `family == EG4_OFFGRID` | **open** (False when unknown) — so family-based suppression never removes entities from unidentified hardware | `utils.py:340-348` |
| `is_hybrid_family()` | `family == EG4_HYBRID` | **closed** (False when unknown) | `utils.py:351-359` |
| `control_shown()`, `local_write_allowed()` | one row per control in `control_families.py`: the families that get it, and those that may write it locally. It covers every inverter control: `time.py`, `number.py`, `switch.py`, `select.py` and the clear-schedule buttons. For selects, `local_write` only records what their write paths do. The EPS switch also follows pylxpweb's `supports_off_grid` flag of the unit. A row's `shown_with` names a `FIRMWARE_RULES` feature that also gives the control to a unit outside `shown`; it never allows a local write | **closed** — an unknown family, or one the row does not name, gets neither | `control_families.py`; `tests/test_control_families.py` |
| `is_control_active()` | regime-gated (SOC vs Voltage) number entities | — | `const/device_types.py:369-382` |

All rows: `verified-against-code`.

> Note the deliberate asymmetry between `is_offgrid_family` (**open**) and `is_hybrid_family`
> (**closed**). Each direction was chosen so that the *unknown* case does the least-damaging thing
> for that specific consumer — for suppression gates, not deleting a working entity. Do not
> "unify" them.

> **A gate that fails open is no safety check for writes.** `is_offgrid_family` answers False for a
> device whose family is missing or `UNKNOWN`, and `INVERTER_FAMILY_UNKNOWN` is a truthy string
> (§2.3). That suits its use: it decides whether to explain a removed entity, and that needs a
> certain family. It must never decide whether a register may be written. Inverter controls ask
> `is_supported_control_model` and the row in `control_families.py`, which both fail closed. GridBOSS
> controls have no row: they are chosen by device type. Whether a given
> write is reachable is answered by the entity and its routing; see
> [controls-and-writes.md §0](controls-and-writes.md#0-the-write-surface-is-not-reliably-enumerable-from-documentation).
>
> `verified-against-code` — `utils.py` → `is_offgrid_family`, `is_supported_control_model`;
> `control_families.py`; `const/device_types.py` → `INVERTER_FAMILY_UNKNOWN`.

### 2.3 `INVERTER_FAMILY_UNKNOWN` is a TRUTHY STRING

```python
# const/device_types.py:48-55
INVERTER_FAMILY_UNKNOWN = "UNKNOWN"
```

| Fact | Evidence |
|---|---|
| The value is the **literal string `"UNKNOWN"`**, not `None` and not an absent key | `verified-against-code` — `const/device_types.py:55` |
| pylxpweb's `InverterFeatures.model_family` defaults to `InverterFamily.UNKNOWN`, and `detect_features()` returns that default **without raising** when the parameter fetch leaves `parameters` unavailable | `verified-against-code` at pylxpweb `204b95d` — the dataclass default `model_family: InverterFamily = InverterFamily.UNKNOWN` (`devices/inverters/_features.py:537`) and the detection path's own `UNKNOWN` seed (`devices/inverters/base.py:460`). The eg4 comment at `const/device_types.py:48-54` records the same, but is prose |
| So this truthy string is what the pipeline actually emits for a device whose family could not be determined | `verified-against-code` — same |
| `if features.get("inverter_family"):` is therefore **True** for an unresolved device | `verified-against-code` — Python truthiness of a non-empty string |

#### Why mishandling it irreversibly deletes entities

A gate written as `family != EG4_OFFGRID` treats `"UNKNOWN"` as "definitely not off-grid" and
creates (or, worse, a purge treats it as "definitely is X" and **deletes**) entities on the very
hardware the gate exists to protect. Deletion takes the user's customizations — name, area, icon,
dashboard references, automations — with it, and there is no undo.

**One transient parameter-read failure is enough to produce `"UNKNOWN"`.**

The correct posture, as implemented for the #544 inverse gate:

```python
# sensor.py:122-133 — OFFGRID_EXCLUDED_SENSORS
family = (features or {}).get("inverter_family")
if not family or family == INVERTER_FAMILY_UNKNOWN:
    _LOGGER.debug("Deferring %s: inverter family unresolved (%s); ...", ...)
    return False              # fail CLOSED — create nothing
return bool(family != INVERTER_FAMILY_EG4_OFFGRID)
```

Evidence: `verified-against-code` — `sensor.py:106-133`.

**Failing closed costs nothing permanent**, and this is the part that makes it safe: a key filtered
here stays eligible for late registration, and `_async_discover_device_sensors` re-evaluates
`_should_create_sensor` with fresh features on **every changed cycle**, so a genuine
`EG4_HYBRID` sensor appears as soon as its family resolves (`verified-against-code` — comment at
`sensor.py:117-121`).

> **The late-registration path had its own bug.** Seeding `known_device_sensor_keys` from *all*
> present keys marked filtered keys as "known" forever, stranding them until a manual reload
> (#243). **Seed only with keys that actually passed `_should_create_sensor` and created an
> entity.** Evidence: `verified-against-code` — `sensor.py:413-427`.

### 2.4 But family is not always the right grain either

> **#490 is the cautionary tale.** The internal-temperature-zero defect **splits within device type
> code 54**: a 6000XP owner reports live values while 12000XPs report 0 — and 6000XP is classified
> `EG4_OFFGRID`. A family gate would have permanently deleted a working sensor along with the
> user's customizations.
>
> Final shape: **no gate, no purge.** An *exact* 0 in `internal_temperature` /
> `battery_temperature` / `bt_temperature` is blanked to `None` on every path (CLOUD, HYBRID,
> LOCAL), and only when at least one radiator reading is strictly `> 0` °C — cold-consistent
> (`<= 0`) or absent radiators publish the 0. #560 falsified the original cloud-only shape
> (transport-backed values served the same constant 0) and warmth-narrowed the predicate.
>
> Evidence: `verified-against-code` — `blank_constant_zero_temperatures` in
> `coordinator_mappings.py`, verified at `500f5ed` (the #560 fix branch; supersedes the
> cloud-only handling this page originally cited at this page's pin). The two-owner
> observation split is `asserted-unverified` (reporter data).

**Two observations do not make a family rule.** Prefer a value-scoped fix over a gate whenever the
evidence is thin, because a wrong purge is irreversible for the user and a wrong gate is not
self-correcting.

### 2.5 Family-scoped register behaviour

**Register ground truth is owned by
[../40-hardware/registers.md](../40-hardware/registers.md), including its evidence grades.** This
page does not restate register semantics and must never state a register claim more broadly, or at
a higher grade, than the canonical ledger does.

Each row below pairs an *integration consequence* — what this code must do — with the register
claim it rests on. **The Grade column is echoed from the owning ledger row, not assigned here.**
If an echoed grade disagrees with the ledger, the ledger is right and this table is stale.

| Integration consequence | Register claim, and its scope as the owner states it | Grade (echoed from owner) |
|---|---|---|
| AC Charge SOC Limit is gated off `EG4_OFFGRID` with a one-shot Repairs issue | H67 is the AC-charge stop SOC on **grid-tied only**; off-grid rejects the control | `portal-correlated` — [H67 row](../40-hardware/registers.md) |
| AC Charge Start Battery SOC exists as the off-grid equivalent | H160, AC-charge start SOC, off-grid plus hybrid read scope, plus 18kPVs with type code 44 and FAAB-27 (cloud write only, [#859](https://github.com/joyfulhouse/eg4_web_monitor/issues/859)) | `portal-correlated` — [H160 row](../40-hardware/registers.md) |
| AC Charge End Battery SOC is created on `EG4_OFFGRID`; since PR #569 its write is **routed cloud-only** there and on unresolved families (pure-LOCAL raises) — see the routing note below | H161 mapping is `firmware-proven` on the decoded CEAA/CCAA images (#570); **LOCAL writability is still unresolved** — no live off-grid write exists, and both tested grid-tied hybrids are inert. The owner says explicitly: do not treat H161 as a safe local write | Owner rows: [H161](../40-hardware/registers.md); conflict preserved as [C6/C7](../60-history/open-contradictions.md) |
| On the matching LOCAL 6000XP, H234 supplies active state (positive minutes) and remaining seconds (minutes × 60). Invalid samples carry forward the previous status if available. HYBRID off-grid status stays cloud-routed. | `verified-against-code` at `4b05642`, `coordinator_mixins.py` → `_read_quick_charge_status` and `_fetch_quick_charge_status` | [Control eligibility](controls-and-writes.md#24-the-h233-exposure-this-makes-visible) |
| Generator Power and its two siblings are suppressed on `EG4_OFFGRID` (purged, with a Repairs issue) and kept on `EG4_HYBRID` | The owner splits I123 **by decoded image, not by family**: on the decoded 12000XP off-grid image it is an ARM-initialization counter, not generator power; on the decoded 18kPV/FlexBOSS hybrid image it is genuine GEN-port power; on **6000XP the meaning is unresolved** with no validated image | `firmware-proven` (12000XP off-grid), `firmware-proven` (hybrid), `asserted-unverified` (6000XP) — [I123 rows](../40-hardware/registers.md) |
| The Off-Grid/green switch writes bit 14 of H110 | H110 b14 is Green/Off-Grid Mode on the **tested 18kPV hybrid unit**; for 12000XP/6000XP it is a layout inference awaiting a family-specific capture. H110 b8 is **UNKNOWN** and was the wrong bit (#476) | `hardware-toggle-proven` (tested 18kPV), `lineage-inferred` (12000XP/6000XP) — [H110 rows](../40-hardware/registers.md); refutation recorded as **S2** in [../60-history/superseded-claims.md](../60-history/superseded-claims.md) |

Grades for the **left** column — that these gates, purges and routings exist in this code — are
`verified-against-code`: `sensor.py` → `_should_create_sensor`, `utils.py` →
`flag_offgrid_control_suppression`, plus the control platforms `switch.py`, `number.py`, `time.py`.

> ### ⚠ H161 routing: cloud-only since PR #569 — but the gate is a list, not a mechanism
>
> **A register the ledger marks "writability unresolved" is not thereby un-writable in this code.**
> Those are independent facts: the ledger records what has been *proven about the hardware*, the
> router decides what the integration *attempts*. Nothing links them — there is STILL no mechanism
> by which a ledger grade suppresses a write. What changed is that a **hand-maintained gate** now
> exists for the number platform's scalar registers.
>
> **What actually ships** (since PR #569, merged 2026-08-13; extended by the #570 evidence sweep;
> `verified-against-code` at `e9853eb` for the #569 half, this change set for the extension):
>
> | Step | Site |
> |---|---|
> | `ACChargeEndBatterySOCNumber` passes `local_write_blocked_reason` from `_offgrid_cloud_only_reason` | `number.py` → `ACChargeEndBatterySOCNumber.async_set_native_value` |
> | The gate FAILS CLOSED: EG4_OFFGRID, a missing family, and UNKNOWN all block the local path; only a positively resolved non-off-grid family keeps local-first | `number.py` → `_offgrid_cloud_only_reason`, `control_families.py` → `NUMBER_FAMILIES` |
> | With the reason set, the router never attempts the local write; it goes cloud, or raises a clear error on a pure-LOCAL install | `utils.py` → `async_write_with_cloud_fallback` |
> | The #570 sweep extended the same gate to **every** scalar register the number platform can write on a possibly-off-grid unit: the off-grid-created set (74, 101, 102, 105, 125, 202, 227, 228, 169, 100, 22 — alongside the original 66, 158–161) plus, after review round 5, the fail-open-created grid-tied scalars reachable before family resolution (67, 82, 83, 103, 116; the RAW 117 write is refused outright — no cloud path exists) and the schedule time entities' packed `write_register` path in `time.py`, which has one H68 exception for a single tested unit ([#766](https://github.com/joyfulhouse/eg4_web_monitor/issues/766); [controls](controls-and-writes.md) owns it) | `number.py` — derivation recorded in `_offgrid_cloud_only_reason`'s docstring |
>
> **Limits of the gate — do not read more into it than it is.** (1) The table is
> curated by hand: a number without a row fails when it is created, but no lint compares the rows
> against the ledger. (2) Bit-level switch/select writes (H110/H179 bits, H179 b9/b10 regime selects, H20)
> and direct `inverter.<method>()` calls remain outside it — their per-bit risk stays recorded
> in the keeper and [C7](../60-history/open-contradictions.md) — with one exception: the grid
> peak-shaving direct call (H206) is family-gated at its entity since round 6, because
> pylxpweb's method is transport-first (an earlier "cloud-only by construction" claim the
> pinned wheel falsified). Since round 5 the schedule time
> entities' packed `write_register` path carries an equivalent inline fail-closed gate in
> `time.py`, and the Quick Charge Duration live reg-234 adjust carries its own at the entity
> (#570 adversarial round 1: on off-grid the live-active check is cloud-routed per #296, so no
> local H233 rejection ever gated that write). (3) On resolved non-off-grid
> families the local-first write still runs on mappings whose proof is scoped to one or two
> tested units. **The readback still does not cover any of this** — storage and transport only,
> the #476 mechanism.
>
> **Status:** the off-grid local-write exposure that #558 filed is discharged by routing; the
> underlying writability question stays OPEN as **C6/C7**. History (pre-#569 local-first
> exposure) is preserved in C7's entry, not here.
>
> **H161 is not the only register in this shape, and this page does not enumerate the others.**
> That set is not a list anyone maintains — it is a consequence of tables in the code. README owns
> both halves and this page restates neither:
>
> | What you want | Where it lives |
> |---|---|
> | How to **derive** the current local-write surface | [README → the rule is not enforced anywhere in the code](../README.md#the-rule-is-not-enforced-anywhere-in-the-code) |
> | The narrower set where **the keeper itself** marks writability or family scope unresolved | [README → registers the keeper marks unresolved](../README.md#registers-the-keeper-marks-unresolved) |
>
> Run the derivation rather than reading the tables as complete. **A register's absence from
> README's table is not a clearance** — it means only that the keeper has not flagged it, and
> README says so in terms.

> **Do not infer a gate from a weak grade.** H161 is one instance of a general fact: a
> `lineage-inferred`, `asserted-unverified` or scope-unresolved grade in the ledger does not close
> a write path, and nothing in the code consults the grade. Whether a register is reachable is
> answered by the entity and its write routing — see
> [controls-and-writes.md §0](controls-and-writes.md#0-the-write-surface-is-not-reliably-enumerable-from-documentation) for the procedure
> that derives the routing, and the README table above for the register-side criterion.

> **The off-grid Quick Charge scope gap is closed (PR #569, merged 2026-08-13).**
>
> | Fact | Grade |
> |---|---|
> | Off-grid Quick Charge keeps the cloud route when available. The LOCAL exception uses H234 alone. | [Control routes at `4b05642`](controls-and-writes.md#24-the-h233-exposure-this-makes-visible) |
> | On the matching CCAA unit the duration number displays a start preference even while charging. Quick Charge Remaining shows the countdown. | `verified-against-code` at `4b05642`, `number.py` → `QuickChargeDurationNumber.native_value` |
> | The CEAA image rejects H233. The CCAA image implements the address with unresolved bit-0 semantics. | [H233 off-grid access boundary](../40-hardware/registers.md#h233-off-grid-access-boundary) |
>
> The pre-#569 exposure — pure-LOCAL off-grid attempting the firmware-rejected write — is
> history; it is preserved in the keeper's boundary section and
> [controls-and-writes.md §2.4](controls-and-writes.md#24-the-h233-exposure-this-makes-visible).

> **The H233 rejection is a tested-scope observation, not a family property.**
> "Returns ILLEGAL DATA ADDRESS on the off-grid units we tested" and "no off-grid inverter has this
> register" are different claims, and only the first has ever been observed here. The distinction is
> binding under README's negative-claims rule. The integration's response — routing Quick Charge via
> the cloud on off-grid families outside the #745 LOCAL exception — is deliberately *broader* than the evidence, because the cost of
> over-routing is a slower control path while the cost of under-routing is a control that silently
> fails on unsurveyed hardware. Widening the **claim** to match the gate would be the error.
> Both the [H233 off-grid access boundary row](../40-hardware/registers.md#h233-off-grid-access-boundary)
> and [bug-postmortems #296/#308](../60-history/bug-postmortems.md) carry the observation and its
> missing capture; the register row now carries the address **and** the rejection together, so cite
> it first.

> **Portal page presence per family is evidence** for register applicability — weaker than a
> hardware toggle, stronger than lineage inference. The ordering is defined in
> [../README.md](../README.md#evidence-grade-legend); this page does not restate it.

## 3. Value scaling: cloud vs local divergence

| Fact | Evidence |
|---|---|
| Local `read_named_parameters` returns the **raw register** (decivolts) while cloud `read_parameters` returns the **already-scaled value in volts** — the same reading, two representations | The **transformation** is `verified-against-code` (the local read path returns the register word; the cloud path returns a scaled string). The **agreement** between the two — a live read of reg 228 giving `595` locally and `"59.5"` from the portal — is `portal-correlated` (`memory/voltage-param-scaling-cloud-vs-local.md`). This is one reading seen twice, **not** a before/after pair, so it does not meet the `hardware-proven` bar |
| A blind ÷10 makes the cloud read 10× low → fails the entity range → blank/unavailable | `verified-against-code` — normalization at `number.py:283-294` |
| Normalize **by magnitude** (`value/10 if value >= 100 else value`) for battery-bank voltages: 400–640 decivolts vs 40–64 volts is unambiguous | `verified-against-code` — `number.py:283-294` |
| This trick **cannot** work for PV Start Voltage (90–500 V overlaps the decivolt range) — that needs a mode-aware fix, shipped as `VoltageNumberSpec.decivolt_threshold = 600` | `verified-against-code` — `number.py:2739` (`VoltageNumberSpec`) |
| **The write side is uniform:** raw decivolts (value × 10) for both transports. Only reads need normalization | `verified-against-code` — `number.py:491-536` |
| Cloud **named** writes take engineering units; the raw→string conversion must use the canonical ScaleFactor (`%g` format) | The conversion is `verified-against-code` (pylxpweb's named-write path applies the ScaleFactor). That a write→readback→restore delta test succeeded is `verified-against-code` for the **code path**; that the write reached the intended physical setting is `asserted-unverified` — a readback confirms storage and transport, never the physical semantic (`memory/cloud-raw-register-write-broken.md`) |
| Unit conventions per register (energy resolution, power units, charge-power units, current scaling) | **Owned by [../40-hardware/registers.md](../40-hardware/registers.md)**, which grades each register individually — several energy rows there are `lineage-inferred`, not proven. Do not summarise them as a single "everywhere" rule |

### 3.1 Compare physical values, never scale symbols

**Rule:** two scale tables disagreeing on the *symbol* is not evidence of a bug. Convert both to
the physical quantity first; if they agree, there is nothing to fix. Different raw units producing
the same amps, volts, or kWh is normal across the cloud and Modbus paths.

The worked case — cloud `maxChgCurr` versus Modbus register 81, where two independent reviewers
called a 10× bug that did not exist and a prior session had already "fixed" it into a wrong reading
— is recorded as **S7** in
[../60-history/superseded-claims.md](../60-history/superseded-claims.md). The genuine
counter-example (a real scale mismatch, #172) is recorded there too. Read both before acting on any
scale report.

**Standing rule:** every scaling fix must be validated against a live system — production HA or
real cloud payloads — before shipping. Unit tests cannot settle a scale question, because they
encode the same assumption they are meant to test.
(`asserted-unverified` — `memory/feedback_empirical-register-validation.md`.)

## 4. Energy: monotonicity, clamps, and the two consumption meters

### 4.1 NEVER add a reset-to-zero or never-decrease clamp to a `total_increasing` sensor

> An unbounded `if curr < prev: keep prev` clamp at the coordinator layer **pinned daily
> consumption at the running peak and ate every midnight reset** (LOCAL only, because only the
> LOCAL path computes consumption). That is #218/#227.
>
> HA natively treats a >10 % drop as a meter reset. **Trust `total_increasing`.**
>
> Evidence: `asserted-unverified` — `memory/issue-227-consumption-no-reset-local-clamp.md` for the
> field symptom; the Home Assistant reset semantics and the current threshold are
> `verified-against-code` (`base_entity.py` → `_guard_total_increasing` and its comment).

### 4.2 The sanctioned alternative

`_guard_total_increasing` at the **entity** layer: pin dips **≤10 %** to the prior high-water mark;
let >10 % drops through unchanged.

| Property | Detail | Cite |
|---|---|---|
| Threshold | `_RESET_DETECTION_THRESHOLD = 0.9` — matches HA recorder's own reset threshold | `base_entity.py:309` |
| Why bounded | Sub-10 % dips are virtually always cloud rounding noise (e.g. `consumption_lifetime` stepping 2917.1 → 2917.0), which produce recorder "state is not strictly increasing" warnings | `base_entity.py:302-308` |
| Why >10 % passes | Midnight rollover, inverter replacement, lifetime counter wrap are all genuine | `base_entity.py:305-308` |
| Non-numeric / `None` / non-`total_increasing` | Returned untouched; cache not updated | `base_entity.py:314-329` |

All rows: `verified-against-code`.

> **Ship both halves.** Removing the coordinator clamp *without* adding the bounded entity guard
> re-surfaces the recorder warnings from 0.1 kWh rounding jitter.

### 4.2.1 Restart baseline restoration (#649)

`verified-against-code` at `0708cc52d101dfcaff7e1f813c14d51ce6dae717` — `base_entity.py` →
`_EG4RestoredSensor.async_added_to_hass`; `const/sensors/inverter.py` →
`reset_period` metadata; `tests/test_energy_guard_restore.py`.

The guard previously initialized `_last_reported_value` to `None` on entity
recreation. Its first reading therefore bypassed dip suppression, even when HA
had recorded a slightly higher value before shutdown. The three guarded sensor
bases now share `_EG4RestoredSensor`, which uses HA's `RestoreSensor` native extra
data to seed the baseline before the first state publication.

Restoration requires `total_increasing`, a finite numeric native value and an
exact match of native units (including unitless counters). Display-unit state
strings are not used as numeric baselines. Daily counters are classified by
explicit `reset_period: daily` configuration, not runtime name heuristics; their
restored state's `last_updated` must fall on the current HA local calendar day,
and its display state must parse as a finite number. The display state is only
an eligibility check; native extra data remains the numeric baseline.
Lifetime baselines may span days and do not require a numeric display state. Missing or invalid restore data leaves the
baseline empty; an older installation without native extra data must first save
it while running the updated integration.

Only the guard's comparison baseline is restored: a missing live reading remains
unknown, and availability still follows the coordinator. The existing 10% bound
and large-reset behavior are unchanged. The tests cover the first published
state, native versus display units, invalid values, local/UTC day boundaries,
unitless counters, missing live readings and remove/re-add persistence across
the device, individual-battery and battery-bank sensor classes.

HA can publish `unavailable` after midnight with a fresh `last_updated` while
retaining yesterday's numeric native extra data. The real remove/re-add lifecycle
regression verifies that combination and accepts live daily `13.5` instead of
clamping it to yesterday's `14.3`; the lifetime counterpart retains `14.3`.
The unknown-state lifecycle stores a missing native value in the tested HA
versions; separate restore-cache cases reject nonnumeric or nonfinite display
states even when native extra data is numeric. `verified-against-code` at
`0708cc52d101dfcaff7e1f813c14d51ce6dae717` —
`tests/test_energy_guard_restore.py` →
`test_nonnumeric_state_after_midnight_then_reload` and
`test_nonnumeric_restore_with_numeric_payload`.

Conservative tradeoff: a daily sensor shut down while `unknown` or `unavailable`
loses its restored dip protection even on the same local day. A numeric same-day
daily state and valid lifetime native data retain their existing restore behavior.
This eligibility check applies only during entity restoration; it does not expire
a running entity's daily baseline across midnight or missed reset samples. That
separate runtime limitation is tracked by [#666](https://github.com/joyfulhouse/eg4_web_monitor/issues/666).
`verified-against-code` at `0708cc52d101dfcaff7e1f813c14d51ce6dae717` —
`base_entity.py` → `_EG4RestoredSensor.async_added_to_hass` and
`_guard_total_increasing`; the same-day nonnumeric restore cases are in
`test_nonnumeric_restore_with_numeric_payload`.

### 4.2.2 Daily baselines follow conservative per-field LOCAL provenance (#666)

The physical LOCAL guard shipped in #678. The conservative consumer adoption
at integration `c3c444392de0fb57baef1fa1be1762d6a97c06b7` uses released pylxpweb `v0.10.0b13`
(`bce390936f2068000b7a53e2e981e9399139753f`, including library #385).
Verification scope/date: this subsection only, 2026-10-22.

`energy_provenance.py` -> `daily_sample_times` accepts a field only when its
nonempty lineage consists entirely of LOCAL leaves with aware acquisition
stamps on one HA-local calendar day. It preserves the earliest stamp. Unknown,
HTTP receipt, missing contributors, empty derived records and mixed local days
provide no expiration timestamp. Legacy `snapshot.timestamp`, property access,
processing time, numeric changes and HA publication time cannot create evidence.
This is an acquisition-day policy, not proof of a device's counter day, reset
timezone or atomic register sampling.

`local_daily_sample_times` follows inverter transport fields. Public
`energy_provenance` properties follow the library's selected inverter,
parallel-group and GridBOSS sources; the coordinator maps them alongside the
numeric properties. Per-string local overlays qualify only the fields they
actually replace. The integration's existing consumption balance requires all
five operands; its LOCAL group sums require every member. A GridBOSS overlay
replaces the corresponding provenance too, and CT consumption requires both
UPS and load lineage (including every phase). Missing evidence never borrows
an inverter/group stamp. These adapters do not change the numeric calculations.

`EG4BaseSensor` retains #678's behavior: the first sample from a later HA-local
day clears the daily baseline, including after missed low/reset samples. Same-day
small dips stay guarded; lifetime counters and large-reset behavior are unchanged.
Undated restored baselines cannot pin the first trusted LOCAL sample. Cache hits,
failed/rejected reads and availability changes cannot change a sample's
acquisition time.

**Restore snapshots (#666).** At `f3c01b926a4c3d496098bdc2ece92b1351dada39`, a
stale GridBOSS could make a LOCAL group unavailable while its inverter yield
already carried a new day's acquisition. HA collecting restore data called
`EG4BaseSensor.native_value` and advanced the running guard to that unpublished
yield. Recovery then depended on whether a restore dump happened during the
outage. In the #666 change set, `EG4BaseSensor.extra_restore_state_data` previews
the same guarded daily value without updating the high-water mark or sample
time. Lifetime and battery restore paths are unchanged. `verified-against-code`
(`base_entity.py` → `EG4BaseSensor._guarded_value`; offline HA replay in
`tests/test_local_daily_sample_provenance.py` →
`test_unavailable_group_restore_does_not_consume_rollover`).

Evidence: `verified-against-code` for `energy_provenance.py`, the coordinator
call sites and `tests/test_energy_provenance_adoption.py` /
`tests/test_local_daily_sample_provenance.py`. Regression evidence uses the
released library's real aggregate/conversion/property implementations and HA
entity lifecycle in UTC, Los Angeles and Kolkata. The library's
`docs/ENERGY_CONSUMER_HARNESS.md` and `scripts/check_energy_consumer.py` define
and exercise the same conservative policy; they are software contract evidence,
not hardware evidence.

**Residual acceptance:** #666 remains open. Cloud response acquisition is now
preserved by the library, but does not establish the device counter day.
Battery accumulation and chart-derived values still lack usable day evidence.
Unknown/mixed-day aggregates keep the bounded guard until qualifying evidence
arrives; no day, timezone, missing component or lifetime source is fabricated.
Reliable device counter-day/reset evidence for those paths remains outstanding.

### 4.2.3 Daily-energy diagnostic evidence (#666)

At `ca2bbf0bbf086f2b0d798d5d84dbb451845f5b21`, processed device/group data
retains `energy_evidence` beside `sensors` and `energy_sample_times`. Its
population is derived from sensor keys
present in the mapping whose `SENSOR_TYPES` metadata declares
`reset_period="daily"`; this is not a catalog of every energy source or a
lifetime-counter feature. Each record binds the raw mapped coordinator value to
a detached recursive lineage tree. That value precedes the HA entity's bounded
dip guard and need not equal the entity's displayed state.

The tree preserves source kind, original `acquired_at` and component structure.
It omits `source_id` and `field_name`, which can contain serials, URLs or group
names. Contributor positions remain visible, but the tree alone cannot identify
which physical device supplied each leaf. It does not expose or infer device
measurement time, counter day or reset timezone. Grade: `verified-against-code`
(`energy_evidence.py` -> `_daily`, `_lineage`, `_evidence`,
`mapped_daily_evidence`).

`accepted_for_daily_guard` describes diagnostic eligibility under the existing
LOCAL/same-HA-day lineage policy. It is not an instruction to the guard and does
not mean that an entity baseline expired or a device counter reset. Rejected
records retain explicit reasons: `missing`, `unknown`, `http`, `empty`,
`missing_acquisition_time`, `mixed_day` or `no_value`. Multiple failures can be
reported together. The existing `energy_provenance.py` guard adapters remain
the policy inputs; this diagnostic projection does not change their timestamps,
energy formulas, polling or lifetime behavior. Grade: `verified-against-code`
(`energy_evidence.py` -> `_evidence`; `energy_provenance.py` ->
`daily_sample_times`).

**Actual guard expirations (#666, #694).** At `138a380`,
`coordinator.daily_guard_expirations` in downloaded diagnostics lists the last
128 clears of an existing daily `total_increasing` baseline, oldest first,
across the entry. The list lives outside poll data and starts empty on each
coordinator creation. It is not a complete history. Match `device` and
`sensor_key` [within one download](diagnostics-repairs.md#1-diagnostics-output-shape).

`day_advance` means `sample_at` was on a later HA-local day than
`previous_guard_sample_at`. Both retain their local offsets at the decision.
The previous time is the guard's last trusted reference, not necessarily the
acquisition of `previous_value`: an intervening undated value can change the
baseline without moving the reference. `undated_baseline` means no reference
existed, including after restoration. It does not prove a day change. Compare
`sample_value` with `previous_value` to inspect a missed small dip. `expired_at`
is the UTC guard decision time, not acquisition, HA publication or device reset
time. The event does not snapshot the full contributor tree; a later poll's
lineage must not be attributed to an earlier event.

Initialization without a baseline, same-day cached reads, rejected lineage,
restore previews and downloads do not log expirations. Equal values on different
days can still produce an event. A same-day large drop can pass through without
one. An event proves a guard decision on a native value read, not that HA
published the state. Grade: `verified-against-code`
(`base_entity.py` -> `EG4BaseSensor._guarded_value`, `_record_daily_expiration`;
`diagnostics.py` -> `async_get_config_entry_diagnostics`;
`tests/test_energy_provenance_adoption.py` -> `test_released_lineage_through_entity_lifecycle`;
`tests/test_diagnostics_acquisition_times.py` -> `test_expirations_are_bounded_detached_and_aliased`).

Evidence is projected when numeric values are mapped or overlaid, before later
asynchronous work can replace a device snapshot. LOCAL group aggregation reads
the evidence stored with member values, retaining cached contributor times and
missing contributors. GridBOSS overlays replace selected grid-energy lineage
and build consumption from the UPS/load trees; missing CT values cannot retain
an inverter-consumption explanation. Numeric blanking clears eligibility.
Grade: `verified-against-code` (`coordinator_local.py` ->
`_build_local_device_data`, `_process_single_local_device`,
`_process_local_parallel_groups`; `coordinator_mixins.py` ->
`_process_inverter_object`, `_process_parallel_group_object`,
`_process_mid_device_object`, `apply_gridboss_to_parallel_group`;
`energy_evidence.py` -> `aggregate_daily_evidence`,
`overlay_gridboss_evidence`, `reconcile_daily_evidence`).

Whole-device interval skips keep the prior evidence. Individual PV-string
carry-forward copies the prior tree only when it copies that numeric value.
A new chart response clears old local evidence even when its numeric value is
unchanged, because that chart response has no usable acquisition-lineage
contract here. Numeric equality alone cannot establish source continuity:
future same-valued source replacements must update evidence at their assignment
site, rather than relying on `reconcile_daily_evidence` to detect them.
Grade: `verified-against-code` (`coordinator_local.py` ->
`_async_update_local_data`; `coordinator_mixins.py` ->
`_carry_forward_pv_string_energy`, `_fetch_pv_string_energy`;
`energy_evidence.py` -> `carry_daily_evidence`).

The real-library/coordinator regressions in `tests/test_daily_energy_evidence.py`
cover mixed source/day and missing/empty contributors, source changes during an
await, a failed energy read retaining cached acquisition, the actual LOCAL
interval-skip path, lost-member blanking, GridBOSS phase/CT replacement, and an
equal-valued fresh chart response replacing cached local evidence. These are
software-contract tests, not hardware acquisition or natural-midnight results.
The [diagnostics owner](diagnostics-repairs.md#acquisition-timestamps-and-capture-time)
owns how these retained datetime objects reach a download. Production acceptance
and undated cloud/battery/chart counter-day boundaries remain open under #666.

### 4.2.4 Locally configured HYBRID inverter energy during gaps (#702)

At `0b7cbb6b15efb5fce05f598bc89cf1f7304e308a`, a HYBRID inverter with an attached transport
or matching local configuration cannot publish energy when `transport_energy`
is absent. Present sensor keys whose `SENSOR_TYPES` entry declares
`device_class="energy"` become `None`; matching daily sample times are removed
and diagnostic evidence is reconciled. This covers daily/lifetime counters and
chart/carry-forward energy, including the no-runtime-data return. Runtime power
and SOC retain their existing fallback. Pure-cloud devices remain unchanged.
Grade: `verified-against-code` (`coordinator_mixins.py` ->
`_inverter_local_energy_gap`, `_blank_energy_measurements`,
`_process_inverter_object`; `tests/test_hybrid_energy_fallback.py`).

Eligibility is captured with the initial numeric mapping before supplemental
awaits. If energy returns during a chart/event fetch, that cycle stays unknown;
the next mapping may use the accepted local snapshot. No retained value is
retimestamped, and no never-decrease clamp or synthetic zero is introduced.
A trusted next-day local reset still reaches the existing entity guard.
Grade: `verified-against-code` (same processing method and the recovery/midnight
regressions in `tests/test_hybrid_energy_fallback.py`).

Parallel-group inverter energy also becomes unknown if any locally configured
member lacks energy. This prevents partial sums and an old group HTTP snapshot
from replacing the prior counter. Later independent GridBOSS grid/CT overlays
retain their existing authority, including complete CT consumption; the gate
does not assert that those MID values are LOCAL. Grade: `verified-against-code`
(`_process_parallel_group_object`, `apply_gridboss_to_parallel_group`).

The root library mismatch is separately tracked in pylxpweb #396. At b14,
inverter `_fetch_energy` and `_fetch_energy_http` compare different snapshot
slots while using shared validation clocks. `_on_transport_link_down` clears
local energy; HTTP rejection/failure leaves the older cloud snapshot selected
by public properties. The real-library regression reproduces 16.6 -> 2.6 kWh
with a 52-second delta window before the integration gate, and the HA state
sequence 16.6 -> unknown -> 16.7 in the original regression. Grade: `verified-against-code`
(library `devices/inverters/base.py`, `devices/base.py` at the front-matter
library pin; integration `tests/test_hybrid_energy_fallback.py`).

With b16, both separate and combined local read paths still reproduce the
rejected HTTP update. The extended `test_real_library_outage_never_publishes_cloud_energy`
in `tests/test_hybrid_energy_fallback.py` uses real local fetch methods on
recovery. HA's statistics compiler (mocked storage) sees 16.6 -> unknown ->
16.9 and adds 0.3 kWh, not 16.9. Grade: `verified-against-code` for this
offline replay. This verifies the integration gate independently of the
upstream [source-history change](https://github.com/joyfulhouse/pylxpweb/pull/419);
it does not establish reporter acceptance or change the installed dependency.

This is an explicit continuity tradeoff: even a valid cloud energy response is
withheld during the configured local gap. Library validation/recovery clocks,
MID source mixing and historic statistics repair are not changed. Reporter
observations and production acceptance belong to the
[readiness owner](../60-history/final-release-readiness-2026-10-23.md).

### 4.3 Consumption and load are two distinct meters

| Concept | CLOUD | LOCAL / HYBRID | Authoritative when GridBOSS CT consumption is available |
|---|---|---|---|
| `consumption` / `consumption_lifetime` | inverter `todayUsage` / `totalUsage` | locally attached inverter: `_energy_balance()` = yield + discharge + grid_import − charge − grid_export; **12000XP**: `load_side_energy()` = inverter + EPS + grid_import − grid_export − AC charge (§4.3.3) | the **parallel-GROUP** value via the GridBOSS CT overlay |
| `load_power` | — | reg 170, Modbus-only | — |
| `total_load_power` | — | Modbus-only | — |

Evidence: `asserted-unverified` for the per-mode source mapping
(`memory/consumption-energy-sources.md`); the overlay tables themselves are
`verified-against-code` (`coordinator_mixins.py` → `_GRIDBOSS_PG_OVERLAY`, `_TRANSPORT_OVERLAY`,
`_ENERGY_OVERLAY`).

| Claim | Grade |
|---|---|
| A divergence of roughly 7 % between a computed value and a counter value is **expected, not a bug** | `asserted-unverified` — `memory/consumption-energy-sources.md` |
| `hybridPower` has **no Modbus register** — it is cloud-computed and must be derived locally | `portal-correlated` — `memory/consumption-energy-sources.md`; register absence is owned by [../40-hardware/registers.md](../40-hardware/registers.md) |
| LOCAL and locally attached HYBRID inverters use the balance, except the 12000XP (§4.3.3). Cloud-only inverters use the usage properties. | `verified-against-code` (`coordinator_mixins.py` → `_process_inverter_object`, `coordinator_mappings.py` → `_build_energy_sensor_mapping`) for selection, not physical equivalence |

**12000XP comparison (#659).** The October report's operands give a 3.3 kWh
daily and 4,868 kWh lifetime balance against a 2.5 kWh / 4.37 MWh portal
screenshot that was not a paired sample. EPS alone is not the meter. The
paired December capture resolved the source; see §4.3.3.

`energy_evidence.py` → `consumption_evidence` copies only the accepted
inverter HTTP cache's two usage counters (raw tenths of a kWh) and a fixed
set of transport fields (kWh). The property path alone hides the former
while transport energy exists. No poll, full response, identifier, history,
or guard input is added. Each field keeps its own receipt; derived PV has
at most six direct component receipts. Older or missing receipts are not
evidence of concurrent reads, and even equal receipts do not date device
measurements. Grade: `verified-against-code` (`tests/test_consumption_evidence.py`
→ `test_hybrid_preserves_distinct_cached_usage_and_transport_receipts`).

#### 4.3.3 A 12000XP's consumption uses load-side counters (#659)

Describes PR #776, licensed per claim by its
[#659](https://github.com/joyfulhouse/eg4_web_monitor/issues/659) citation until it merges.

| Claim | Grade |
|---|---|
| With a local connection, LOCAL (`_build_energy_sensor_mapping`) and HYBRID (`_process_inverter_object`, same `transport_energy` snapshot) publish `load_side_energy` = `inverter_energy` + `eps_energy` + `grid_import` − `grid_export` − `ac_charge_energy` for a 12000XP. A missing counter makes it unknown. The daily guard and `energy_evidence` follow the same five counters. | `verified-against-code` (`coordinator_mappings.py` → `load_side_energy`; `energy_provenance.py` → `local_consumption_basis`; `tests/test_issue_659_offgrid_consumption.py`) |
| The formula gives the portal's counter on three 12000XP units, all `ceaa-0709`. #659 on 2026-12-15: 2.6 + 3125.5 + 2254.3 − 0 − 123.0 = 5259.4, `totalUsage` 5259.4; today 2.0 and 2.0. [#730](https://github.com/joyfulhouse/eg4_web_monitor/issues/730), one local and one cloud entry in the same Home Assistant: 11761.9 and 11761.8, 107.9 and 107.9; today 4.9 and 4.8, 4.3 and 4.3. The October capture in #659 gives 4367.2 against 4.37 MWh in a screenshot. | `portal-correlated`, scoped to these units |
| The balance of the same captures is 7 to 15 % higher: 5865.8, 12591.0, 124.4, 4868.0. | `verified-against-code` for the arithmetic; that the excess is conversion and standby loss is `inferred` |
| `eps_energy` is the counter of the whole inverter (I35, I54-I55), not a sum of the legs (I133-I138). | `verified-against-code` (`_ENERGY_OVERLAY`; [#852](https://github.com/joyfulhouse/eg4_web_monitor/issues/852)) |
| It also holds for a 6000XP, an SNA PRO-EU, a generator, or an AC-coupled source. | Not established. No capture has the portal's counter beside the local ones. The generator voltage and AC couple power were 0 in the captures above |
| Grid export has to be subtracted. | `inferred` from the meaning of the counter. It was 0 in every capture, so no comparison tests this term |

The 12000XP is recognized by the `two_pv_inputs` rule in `utils.py` → `FIRMWARE_RULES` (type code 54 or 2102
and CEAA firmware). Every other unit keeps the balance, also one without a known type code, like the LXP 3.6K
(#767). The config entry normally has both values, so the formula is right from the first read. If they are read
late or wrong, the formula changes later. Then the offset below keeps the lifetime series, but the daily counter
steps, and HA can count up to one day's value again.

**Lifetime offset.** HA's recorder takes a `total_increasing` value below 0.9× the previous one for a
reset and adds the whole new value (`homeassistant/components/sensor/recorder.py` → `reset_detected`):
5259.4/5865.8 = 0.897 would add 5.26 MWh. The §4.2 dip guard would hold a smaller step for weeks.
`consumption_continuity.py` therefore keeps one offset for each `consumption_lifetime` entity, in the native
restore data as `eg4_consumption_continuity`, together with the formula (`basis`) and the last published value.

| Case | Offset |
|---|---|
| Upgrade: restore data without a record | Last value − first load-side value. The last value is the larger of the restored one and the recorder's latest short-term statistic, which the compiler compares with, so an `unknown` at shutdown doesn't lose it |
| New entity; formula unchanged (cloud-only, other models); statistics disabled | 0 |
| The formula changes between `load_side` and `balance` later | Last published value − first value of the new formula; it can be negative. Only the consumption between the two reads is missing |
| The portal's counter takes over (entry changed to cloud-only) | Kept: this counter equals the load side |
| Last value more than 1 % above the balance of the same counters | 0: the counters were reset. The balance only grows, so it tells a reset from the changed formula at any ratio between them |
| Value unknown, unavailable entity, restore snapshot | Not changed; the record keeps the last published value |
| Later drop of more than 10 % | Ends: the recorder starts over, so the offset would be false energy |
| Rollback to v3.5.2 and a second upgrade | v3.5.2 writes no record, so the second upgrade starts from the last value v3.5.2 published |

Parallel groups keep the balance in LOCAL (`coordinator_mappings.py` → `group_member_sensors`) and HYBRID, so a
group of 12000XPs stays above the sum of its members. Both modes use one entity; with different formulas, a
change of the connection type would add false energy. A HYBRID group can't use the load side as things are: a
member without a local snapshot has no EPS, inverter and AC charge counters there.
The daily counter has no offset: on the day of the upgrade, HA can count that day's value a second time.

Grade: `verified-against-code` (`sensor.py` → `EG4InverterSensor._get_raw_value`, `extra_restore_state_data`;
`tests/test_issue_659_offgrid_consumption.py` → `test_upgrade_adds_only_real_consumption`: HA's statistics
compiler adds 0.7 kWh with the offset and 5260.1 kWh without it; `test_one_wrong_start_adds_no_energy`;
`test_group_is_the_same_in_local_and_hybrid`). Upgraded entities stay above the portal by
the offset for good, 606.4 kWh in the #659 capture, and recorded statistics are not rewritten. This does not
adjudicate C4 (GridBOSS group lifetime).

#### 4.3.1 GridBOSS per-inverter consumption is not a resetting meter (#648)

At `d889f82feb88e75d4518fd09d5efc8224e8618ad`, inverter `consumption` and
`consumption_lifetime` omit their state class when GridBOSS topology is known.
The exclusion applies to every inverter in the entry, across connection modes.
It remains latched for the entity lifetime, so a transient missing device cannot
re-enable reset accounting. Other inverter counters and group/GridBOSS meters
keep their configured classes.

Startup seeds the exclusion before native baseline restoration and first state
publication from configured `is_gridboss` transports or persistent HA device
registry ownership. Newly registered GridBOSS devices carry
`model_id: eg4_web_monitor:gridboss`; historical registry records with the exact
library model `GridBOSS` are also recognized. A different config entry's GridBOSS
does not affect eligibility. HTTP/HYBRID startup cleanup preserves this known
registry topology when discovery is incomplete.

**Explicit reset policy:** permanently remove the GridBOSS using the existing
HA device deletion flow (which retains its observation/health safeguards), then
reload the entry. Removing it from a LOCAL configuration also permits normal
registry cleanup on setup. Missing discovery alone is never permanent removal.
After removal/reload, an actual inverter-only entry regains its normal class;
rediscovery disables it again. No additional persistent boolean is introduced.

Evidence: `verified-against-code` at `d889f82feb88e75d4518fd09d5efc8224e8618ad` -
`sensor.py` -> `EG4InverterSensor.async_added_to_hass` and `state_class`,
`coordinator_mixins.py` -> `get_device_info`, `__init__.py` ->
`_async_cleanup_removed_registry_devices`, and
`tests/test_gridboss_topology_restore.py`. Tests cover first published metadata,
reload with failed/delayed discovery, entry isolation, legacy registry records,
explicit removal/reload and LOCAL configuration removal. These are software
lifecycle tests, not production miscount captures.

The entity guard uses the effective state class, so these excluded balances pass
through real decreases, including dips small enough that a `total_increasing`
sensor would suppress them (`verified-against-code` at `89fe2957f6b2e6c4132ea1c0e979354a02bf1b1e` —
`base_entity.py` → `EG4BaseSensor.native_value`; `tests/test_base_entity.py` →
`test_gridboss_consumption_is_not_a_resetting_meter`).

When a coordinator update changes the entry from no recognized GridBOSS to a
recognized GridBOSS, `_listener_contexts_for_data_change` also selects every
current inverter device context. This covers both a newly arriving device and
recognition of an existing device's type, even with unchanged inverter data.
The real coordinator dispatch therefore republishes consumption metadata and
evaluates the entity-lifetime latch before a later GridBOSS omission. Ordinary
GridBOSS ticks and disappearance retain normal scoped notifications; startup topology retention is described above (`verified-against-code` at `89fe2957f6b2e6c4132ea1c0e979354a02bf1b1e` —
`coordinator.py` → `_listener_contexts_for_data_change`;
`tests/test_gridboss_listener_lifecycle.py` →
`test_gridboss_recognition_notifies_unchanged_inverters`, exercising
`EG4DataUpdateCoordinator.async_set_updated_data` with actual HA entities).
Review of PR [#665](https://github.com/joyfulhouse/eg4_web_monitor/pull/665) exposed
that the earlier mocked-coordinator late-discovery test did not establish this
unchanged-inverter dispatch dependency; the regression observes published HA
states without invoking the getter to establish the latch
(`verified-against-code` at `89fe2957f6b2e6c4132ea1c0e979354a02bf1b1e` —
`tests/test_gridboss_listener_lifecycle.py` →
`test_gridboss_recognition_notifies_unchanged_inverters`; compare the
mocked listener in `tests/test_base_entity.py` →
`test_late_gridboss_discovery_disables_consumption_statistics` at `89fe2957f6b2e6c4132ea1c0e979354a02bf1b1e`).

The balance is a difference of independently advancing counters, which does not
imply monotonicity (`inferred` from `coordinator_mappings.py` → `_energy_balance`
at `89fe2957f6b2e6c4132ea1c0e979354a02bf1b1e`). Issue #648 reports daytime daily-consumption decreases on a live
GridBOSS system (`asserted-unverified` — the issue's production scan). Missing
AC-coupled energy is a hypothesis, not a proven missing term. This fix changes the
statistics contract, not the formula or the contested physical-source claims
below. Existing incorrect statistics are not rewritten; the upgrade guidance is
owned by `CHANGELOG.md` → 3.5.1-beta.19 / #648.

#### 4.3.2 GridBOSS group consumption keeps its CT source through gaps (#661)

At `e4ca3f0f23254ee280669854eaafedef1c3e9f27`, the shared
`apply_gridboss_overlay` requires both UPS and non-backup Load CT components
for each period independently. A missing component produces `None` for that
consumption reading instead of a partial sum or inverter energy balance.
Zero is a valid component. The HTTP/HYBRID workflow blanks consumption before
MID processing so an exception cannot expose its already-computed inverter balance.
Both coordinator paths retain `consumption_source: gridboss` on the group record
through temporary MID discovery loss; complete CT data restores the same series.
Other power/grid overlay fields keep their existing policy.

Evidence: `verified-against-code` at the commit above -
`coordinator_mixins.py` -> `apply_gridboss_overlay`, `coordinator_http.py` ->
`HTTPUpdateMixin._process_station_data`, `coordinator_local.py` ->
`LocalTransportMixin._process_local_parallel_groups`, and
`tests/test_gridboss_consumption_source.py` ->
`test_ct_gap_and_recovery_preserve_consumption_source`.
The regression exercises real coordinator processing in HTTP, HYBRID and LOCAL,
including missing daily/lifetime components, missing MID discovery, processing
failure and recovery. It is software evidence, not a captured hardware outage.
The group remains `total_increasing`; missing readings are unknown, while LOCAL
error-marked contributors retain the existing whole-group unavailability policy.
The group source also persists in the HA device registry as a `model_id`
(`eg4_web_monitor:gridboss_group` or `eg4_web_monitor:inverter_group`), before
consumption entity registration. `gridboss_topology.group_consumption_source`
uses that entry-owned marker and the #664 known-GridBOSS predicate on startup.
A previously CT-backed group stays unknown if MID discovery is absent. A legacy
unclassified group in a known-GridBOSS entry is conservatively unknown until its
association is rediscovered. In HTTP/HYBRID, positive current associations of
all known GridBOSS serials to other groups or standalone devices also permit
inverter classification; a still-unresolved known serial prevents that promotion.
LOCAL has no equivalent unrelated-group association and retains its existing
entry-wide MID overlay policy. A confirmed inverter group in the same entry keeps
its inverter source. An entry with no known GridBOSS permits inverter consumption.
The first positive MID association registers its topology before data processing,
so an initial MID exception cannot erase that evidence at the next restart.
Guarded GridBOSS device removal followed by reload (or authoritative LOCAL config
removal) permits source re-evaluation; the runtime CT latch lasts for the run.
Registry source changes invalidate cached device information so entity metadata
cannot restore an old role. Foreign/shared group registry records neither supply
nor receive source markers; `get_device_info` applies the same guard even if a
record became shared after its metadata was cached. On HA versions with entry-scoped
registry identities, topology and device-information lookup select the current entry
explicitly; identical identifiers in another entry cannot hide its own role. The
legacy global lookup retains foreign/shared-record guards. The colliding-identifier
regressions exercise both registry models, classification and actual device information
(`verified-against-code`, PR #678; `gridboss_topology.get_topology_device`).
`test_restart_preserves_group_source` exercises new
coordinators, legacy records, explicit removal, first CT samples with no numeric
readings, first-read exceptions, repeated reload, and recovery across HTTP/HYBRID/LOCAL. These are
`verified-against-code` policy claims at the same scoped pin, not claims that a
partial discovery can prove physical topology.


#### The lifetime-consumption source is CONTESTED — no binding rule here

`memory/consumption-energy-sources.md` contains **both** of these, sequenced by date and never
reconciled:

| Position | Text |
|---|---|
| Earlier | Whole-home consumption ≈ cloud GROUP `todayUsage`, "so `energy_balance` for the GROUP is right" |
| Later | "`energy_balance` is unusable for LIFETIME consumption. Sum 10.6 MWh vs true 34.71 MWh" — lifetime must come from the cloud group (CLOUD/HYBRID) or GridBOSS UPS+Load CT totals (LOCAL) |

This is **C4** in
[../60-history/open-contradictions.md](../60-history/open-contradictions.md#c4--consumption-source-an-early-conclusion-was-reversed-and-both-texts-still-read-as-current),
status **UNRESOLVED**. Neither position is adopted here: issuing the later one as a "must never"
imperative would resolve the contradiction by fiat, which the conventions forbid.

What is safe to act on today:

| Statement | Grade |
|---|---|
| The two positions exist and disagree | `asserted-unverified` — both appear in `memory/consumption-energy-sources.md`. An observation about what a **prose** file says is never a code grade, however directly it can be read off the page |
| The later position carries a concrete arithmetic discrepancy (10.6 MWh vs 34.71 MWh) that the earlier one does not address | `asserted-unverified` — `memory/consumption-energy-sources.md` |
| The same file separately retracts its own older table for using a lifetime register with slave counter-drift | `asserted-unverified` — same file |
| Therefore: **do not lift the earlier table**, and **do not ship a lifetime-source change** on the strength of either position until C4 is adjudicated | `inferred` — from the two rows above |

### 4.4 Other energy validation facts

| Fact | Where | Evidence |
|---|---|---|
| Lifetime counters are protected in **pylxpweb** (`validate_energy_monotonicity`), not in the coordinator. Warm-up bypasses the first reads; self-heal accepts a persistent drift after a bounded number of rejections | pylxpweb `validation.py` | `verified-against-code` (pylxpweb → `validate_energy_monotonicity`) for the mechanism; `asserted-unverified` (`memory/data-validation-architecture.md`) for the specific counts, not re-read here |
| Daily bounds scale with rated power and **elapsed measured from the last value change**, not from the poll interval — which is why logs show sub-poll-interval windows | pylxpweb `validation.py` | `asserted-unverified` — `memory/data-validation-architecture.md` |
| **Widening a validation cap requires evidence of a stale source**, not just a large delta. The post-outage lifetime catch-up widening is armed only by `lost` payloads or a link-down transition, never by transient fetch errors; idle devices keep the tight canary | #479 | `portal-correlated` — the `lost` flag is a portal field; `memory/issue-479-cloud-lost-freeze.md` |
| Battery temperature has a "no reading" sentinel that must be normalised to `None` on **every** read path, including the raw cloud property that bypasses `__post_init__` — and the temperature canary must **not** be widened to accommodate it | #348 | The sentinel value and its register are owned by [../40-hardware/registers.md](../40-hardware/registers.md) (I67 rows) — read the grade there. The integration-side rule is `verified-against-code` (pylxpweb normalises on all read paths; the canary is unchanged) |

#### Bank-current canary thresholds (owned by this page)

The corrupt-read guard on aggregate battery-bank current is **not** a flat cap: a flat cap falsely
rejected a large bank's genuine solar-noon charging current, staling the bank sensors exactly at
peak (#367).

| Element | Value | Grade |
|---|---|---|
| Per-battery allowance | 150 A | `verified-against-code` — pylxpweb `transports/data.py` → `BatteryBankData.is_corrupt`, `max_amps = min(max(500.0, count * 150.0), 2000.0)` |
| Floor | 500 A | `verified-against-code` — same expression |
| Ceiling | 2000 A | `verified-against-code` — same expression; the comment derives it as the 20-battery count canary × a 100 A-class physical max |
| Count used | `max(battery_count, batteries actually present in this read)` | `verified-against-code` — same method. Register 96 alone is not trusted: it shares the BMS block with the current register, so a correlated desync can garble both, and it under-reports on some rotating firmware |
| Rationale for a ceiling at all | Keeps the canonical corrupt value rejected even when a garbled-but-plausible count inflates the scaled cap | `verified-against-code` — the method's own comment |
| Sibling canaries | Per-battery current bound, per-battery SOC/SOH bounds, and a battery-count bound, all in the same module | `verified-against-code` — pylxpweb `transports/data.py` → the per-battery and bank `is_corrupt` methods |

**Rule:** a canary threshold must scale with the installation. A constant that is correct for a
4-battery bank rejects real data on a 9-battery bank.

## 5. Float tolerance on quantized deltas

> `4.4 - 4.3 == 0.10000000000000053` — it **overshoots** a 0.1 floor.
> `5.1 - 5.0 == 0.09999999999999964` — it does not.

| Consequence | Detail |
|---|---|
| A `delta > floor` comparison on quantized floats **rejects or accepts depending on the base value** | Valid 0.1 kWh daily ticks were rejected (#345/#346) |
| The existing boundary test **passed by luck** — its chosen pair happened not to overshoot | This is why the bug survived |
| Fix | `DELTA_FLOAT_TOLERANCE = 1e-6` |
| Test discipline | Pick test pairs that **actually overshoot**. A boundary test that does not exercise the overshoot proves nothing |

Evidence: `asserted-unverified` — `memory/issue-346-daily-energy-float-boundary.md` for the field
case; the IEEE-754 arithmetic is `verified-against-code` (reproducible in any Python REPL).

**Generalization:** any `delta > floor` or `delta >= floor` comparison over values that arrive
quantized (0.1 kWh, 0.1 A, decivolts) needs an explicit tolerance.

## 6. Battery accumulation: key by SERIAL, distrust reg 96

### 6.1 The protocol ceiling belongs to the hardware chapter

The dongle Modbus window's **four-slot battery ceiling** — the register block, its extent, and the
evidence for it — is owned by
[../40-hardware/registers.md](../40-hardware/registers.md#individual-battery-extended-input-ledger).
The refuted "fifth slot" is recorded as **S6** in
[../60-history/superseded-claims.md](../60-history/superseded-claims.md). Read the grade there;
this page does not restate it and must not out-grade it.

What this page owns is the **behavioural consequence** for the integration:

| Consequence | Grade |
|---|---|
| Banks larger than the readable window are reachable only via rotation accumulation, cloud backfill, or another transport — never by widening the read | `inferred` — from the ceiling fact owned by `40-hardware/registers.md` |
| Therefore the accumulator keys on **serial** and does not evict on a short page (§6.3) | `verified-against-code` (`coordinator_local.py` → `_merge_round_robin_batteries`) |
| Therefore eviction must be **age-bounded rather than absence-triggered**, or a rotating bank evicts itself every poll (§1.1 rule 4) | `verified-against-code` (`coordinator_local.py` → `_evict_aged_rr_batteries`) |
| A proposal to "read the 5th slot" is a refuted design, not a feature request | see S6 in `60-history/superseded-claims.md` |

### 6.2 Register 96 (battery count) is unreliable and ambiguous

| Claim | Grade |
|---|---|
| A logged `reg 96 = 0` is **ambiguous**: it can mean a genuine firmware zero / rotation state, or a dropped read | `inferred` — from the two structural facts below plus field reports in `memory/issue-258-battery-rr-reg96-unreliable.md` |
| Register 96 is decoded from the `bms_data` register group, which is the **only** group allowed to fail non-fatally, while battery voltage/SOC come from the `power_energy` group | `verified-against-code` — pylxpweb `transports/data.py`, group definitions and the non-fatal `bms_data` branch |
| A bms-only drop therefore yields a **half-empty bank** (SOC valid, count `None`) that can overwrite a good cache, whereas a *full* read failure is safe | `verified-against-code` — pylxpweb read path; the asymmetry follows from the group split above |
| Distinguish the two by the `bms_data registers unavailable` debug line | `verified-against-code` — pylxpweb debug logging |
| Fix: return `battery=None` on a failed/short bms read so callers preserve the last-good cache | `verified-against-code` — pylxpweb read path |
| In this integration, reg 96 is used **only as a rotation hint** (values greater than slots-per-page) | `verified-against-code` — `coordinator_local.py` → `_merge_round_robin_batteries` docstring and body |
| A momentary reg-96 = 0 under-report is explicitly guarded against | `verified-against-code` — `coordinator_local.py`, the battery-bank creation guard |
| The bank-current canary deliberately takes `max(reg 96, batteries present in this read)` for the same reason | `verified-against-code` — pylxpweb `transports/data.py` → `BatteryBankData.is_corrupt` (§4.4) |

### 6.3 Accumulation rules

| Rule | Grade |
|---|---|
| **Accumulate by serial, never by slot position** | `verified-against-code` — serial-keyed accumulation in `coordinator_local.py` → `_merge_round_robin_batteries` |
| Within-page duplicate serials are disambiguated as `{serial}@pos{N}` and re-verified on the next clean read of that position | `verified-against-code` — pylxpweb; consumed in `coordinator_local.py` → the rr-cache merge |
| **Do not diagnose serial collisions from the `Pos N:` debug dump without checking its width first.** A truncated dump printing 14 of the 15 serial characters makes distinct packs look identical | `verified-against-code` — pylxpweb now prints the full serial; `asserted-unverified` (`memory/issue-258-battery-rr-reg96-unreliable.md`) for the truncated-dump episode |
| Rotation is **firmware-dependent and its trigger is unknown.** At least one reporter's firmware never rotates and shows a different battery count by day and by night | `asserted-unverified` — reporter capture recorded in `memory/issue-258-battery-rr-reg96-unreliable.md`; the raw page-by-page capture is not reproduced here |
| Diagnostics must log the **RAW physical-slot → identity page** *before* accumulation. The accumulator's own dump is a merged/virtual map and will print a frozen value indefinitely | `asserted-unverified` — `memory/issue-258-battery-rr-reg96-unreliable.md` |
| Positional battery retirement/migration is **deliberately conservative**: rotating packs and duplicate serials suppress migration for that inverter for the session; colliding canonical targets are dropped with a WARNING | `verified-against-code` — `coordinator.py` → the positional-retirement helpers |

## 7. Parameter cache seeding after writes

| Rule | Detail | Evidence |
|---|---|---|
| After a successful write, **seed the parameter cache with the written value** | Otherwise the entity displays a stale read | `verified-against-code` — `coordinator.py:1110-1144`; router seeding `utils.py:259-267` |
| **Seed unconditionally** — never gate the seed on the success of a preceding read | A conditional seed leaves the entity showing a stale value whenever the read that would have refreshed it failed, which is exactly when the seed is needed | `verified-against-code` — the seed is unconditional in `coordinator.py`; `asserted-unverified` (repo `CHANGELOG.md`, v3.5.0) for the Quick Charge Duration field symptom |
| Seeds must live **outside** `self.data` when the store is replaced each cycle | A HYBRID healthy-local parameter refresh **hard-replaces** `data["parameters"][serial]`, wiping cloud-only keys hourly and after every other control write. Hence `CloudParamStoreSpec` stores with their own per-serial/per-field seed registries | `verified-against-code` — `coordinator_mixins.py:303-337`, `coordinator.py:1273-1347` |
| **Per-field** seed timestamps | A later write to one store key must not renew an older key's seed, or an in-flight read of a legitimate portal change gets clobbered | `verified-against-code` — `coordinator.py:1304-1310` |
| A seed may only be superseded when a read **observes a concrete value for that field** (`seed.at <= now AND observed[field] is not None`) — not merely because a read started | Otherwise a partial range-read returning `None` clears the seed and reverts a just-written state | `verified-against-code` — `coordinator.py` → the seed-supersede predicate |
| A seed expires on its own TTL, with a shorter grace window once the write is confirmed | Bounds how long an acknowledged write can override a genuine read. Values live in `coordinator.py` — read them there rather than copying them | `verified-against-code` — `coordinator.py` → the write-seed TTL and confirmed-grace constants |
| A fresh read that **disagrees** with a seed inside the per-key **settle window** does NOT retire it | Cloud-ACKed writes take seconds to propagate portal → dongle → register, so the post-write refresh can observe the pre-write value — "confirming" it reverted the entity. Each key runs on its own write stamp and retires on its own confirmation; a sibling write never re-arms it. An **agreeing** read confirms immediately; past the window, disagreement is authoritative device truth again | part of the PR #600 change set (#570 reviews r7/r8) — `coordinator.py` → `_reconcile_parameter_read` and the `PARAMETER_WRITE_SEED_SETTLE` constant |
| A retained disagreement schedules a **one-shot targeted recheck** at that key's settle expiry | Without it a never-propagating cloud write (or an immediate external change) showed the seeded value until the hourly parameter poll. Deduplicated per serial, reusing the existing targeted per-device refresh — no new polling loop | part of the PR #600 change set (#570 review r9) — `coordinator.py` → `_schedule_seed_settle_recheck` |
| While a seed is **active**, number reads behave **params-first** for that key | The default inverter-first read order let the pylxpweb attribute — refreshed from the same still-stale register — shadow the seeded cache value entirely, clearing optimism onto the pre-write value | part of the PR #600 change set (#570 review r7) — `coordinator.py` → `has_active_parameter_write_seed`, `number.py` → `_read_param_value`'s convergence gate |

Write-then-refresh retention semantics and the data-object-identity check live in
[controls-and-writes.md](controls-and-writes.md) §4–5.

## 8. The `time.monotonic()` fresh-boot throttle trap

### 8.1 The trap

`time.monotonic()` on Linux is **host uptime**. A throttle written as:

```python
if now - last.get(key, 0.0) < INTERVAL:   # ← WRONG
    return False
```

reports "throttled" for the **first-ever call** on any host whose uptime is below `INTERVAL` —
which is **every CI runner**, and real production for `INTERVAL` seconds after a HAOS host reboot.
The work then **silently never fires**.

### 8.2 The fix

Use a **`None` sentinel**. Throttle only when a previous stamp exists.

```python
# coordinator.py:678-686
# Per-transport last-poll timestamps (monotonic).  ``None`` means the
# transport gate has never fired; a numeric zero is not a safe sentinel
# because monotonic time is host uptime and may still be below the poll
# interval immediately after boot.
self._last_modbus_poll: float | None = None
self._last_dongle_poll: float | None = None
```

```python
# coordinator.py:1435-1439
if last_poll is not None and now - last_poll < interval:
    return False
setattr(self, ts_attr, now)
return True
```

Evidence: `verified-against-code` — `coordinator.py:678-686`, `:1414-1439`; `_should_poll_transport`
docstring explicitly says *"Returns True on the first call (timestamp is `None`), including
immediately after a fresh host boot."*

### 8.3 History and scope

| Fact | Evidence |
|---|---|
| It bit two PRs on the same day, #378 and #380 | `asserted-unverified` — PRs #378/#380 and fix commit `d66cc92`; the commit is the durable artifact, and neither it nor the PRs were re-read here |
| A 2026-08-02 audit found further sites (finding INT-08) | `asserted-unverified` — `docs/audits/2026-08-02-register-race-performance-audit.md` |
| Regression-test it by patching `monotonic` to a small value, simulating a freshly booted host | `verified-against-code` — this is the shape the existing throttle tests use |

**Every** monotonic-based throttle, fetch stamp, and poll gate in this codebase must use the
`None` sentinel. Grep for `time.monotonic()` before adding one.

### 8.4 Two sibling throttle traps

| Trap | Failure | Evidence |
|---|---|---|
| A **shared throttle stamp consumed inside a per-item loop** starves every item after the first. With 2+ same-type local devices, only the first was ever polled | Pre-compute one due-decision per cadence class per cycle | `verified-against-code` — `coordinator_local.py:2013-2024`, `coordinator_http.py:151-157` |
| A throttle stamp must record **success**, not attempt — except where the code deliberately stamps on a due cycle regardless of per-device outcome **and** queues the incomplete devices into a retry set with its own floor (#282's shape) | Stamping attempt without a retry set blanks controls for an hour | `verified-against-code` — `coordinator_local.py:2174-2202` |

## 9. Cloud payload robustness

These are **cloud/portal** behaviours. None of them is a hardware observation, so none carries a
hardware grade.

| Rule | Grade |
|---|---|
| **Any cloud live-measurement field must be Optional.** A device that goes offline returns a partial payload; a required field turns that into a total entity blackout (#256) | `portal-correlated` — the partial payload came from the live portal; `memory/issue-256-offline-inverter-blackout.md`. The fix is `verified-against-code` (pylxpweb models declare the omittable live fields Optional) |
| This class has recurred at least three times: `InverterRuntime`/`BatteryInfo` (#256); `UserVisitRecord` on login (#258 — the portal reports a parallel GROUP as the "last visited device", omitting fields declared required, which broke logins for that account); the firmware `UpdateStatus` enum missing `WAITING` (#353) | `portal-correlated` — all three are portal-payload shapes; `memory/issue-258-battery-rr-reg96-unreliable.md`, `memory/issue-353-firmware-status-round2.md` |
| **Any vendor enum needs an unknown-value fallback** (`_missing_`) | `verified-against-code` — pylxpweb firmware enums implement it |
| **A silent `except` on a fetch hides the whole class.** One HTTP fetch swallowed every exception at DEBUG while its sibling already split `ValidationError` → WARNING; that diagnostic gap sent #348 down three wrong hypotheses | `verified-against-code` for the asymmetry between the two fetch helpers; `asserted-unverified` (`memory/issue-348-one-inverter-all-unknown.md`) for the investigation cost |
| **Fake-confident zeros are their own family** (#490 internal temperature, #497 known-state, #514 capacity percent): the cloud returns a structurally valid 0 for a field it cannot compute. **Detect by contradiction with a live sibling value** (capacity 0 while SOC is non-zero), then derive or blank — do not trust the 0 | `portal-correlated` — the zeros are cloud-payload values contradicted by live sibling fields in the same payload; `memory/issue-514-capacity-percent-fake-zero.md` |
| A truthiness check on a schema-shaped result is **not** a reachability check. Store getters returning truthy all-`None` schema dicts on total failure hid failures inside normal returns, so the breaker never opened (#511/#516). **Only a non-`None` value proves reachability** (`False`/`0` count) | `verified-against-code` — `coordinator_mixins.py` → `_breakered_cloud_call` and the store getters |
| `0 if 0 else None` — **falsy-vs-absent confusion in a merge is a whole bug class.** A merge written `inv if inv else bms` turned a healthy 0 into `None` (#261) | `asserted-unverified` — `memory/issue-261-hybrid-sensor-flicker.md` |

## 10. Grading a new register claim

The evidence-grade legend — including the **register-annotation refinement** (toggle-proven >
canonical definition plus an independent capture > canonical definition alone > vendor table) — is
defined once, in [../README.md](../README.md#evidence-grade-legend). This page does not define a
vocabulary. Use README's, and record register claims themselves in
[../40-hardware/registers.md](../40-hardware/registers.md).

Two consequences that bite integration code specifically:

> **The contract harness is valuable but NOT independent.** It resolves against the same pylxpweb
> tables the runtime uses, so it catches internal drift but **cannot prove an address is correct on
> hardware**. A green harness is not evidence for a register mapping.
> (`verified-against-code` — `tests/test_register_contract_harness.py` resolves against pylxpweb.)

> **A wrong-but-writable bit is firmware-ACKed.** No exception, no cloud fallback, no log above
> DEBUG — and readback cannot catch it, because writing a bit sets that bit and reads back true
> whether or not the feature moved. **Gating is the only mitigation** for an unproven bit mapping.
> The falsification case is **S2** in
> [../60-history/superseded-claims.md](../60-history/superseded-claims.md); read the grade there.

## 11. Quick regression checklist

Before shipping a change in this area, confirm each line:

| # | Check |
|---|---|
| 1 | No new `0.0` default in a `time.monotonic()` throttle — use `None` |
| 2 | No key **dropped** to express "no value" — extract-then-null |
| 3 | No capability gate keyed on a model-name substring alone |
| 4 | Every family gate handles the literal `"UNKNOWN"` explicitly, and chooses fail-open vs fail-closed deliberately |
| 5 | No reset-to-zero / never-decrease clamp added at the coordinator layer for a `total_increasing` sensor |
| 6 | Every `delta > floor` on quantized values carries a tolerance |
| 7 | Battery data keyed by **serial**, and reg 96 used only as a hint |
| 8 | Every write path that can land via cloud also seeds the parameter cache |
| 9 | Every never-evict rule has a bound, and eviction runs unconditionally per merge |
| 10 | New staleness rules checked against what the existing three already assume |
| 11 | The **sibling mode path** grepped and fixed too (HTTP vs LOCAL vs the HYBRID delegate) |
| 12 | Any new register claim is recorded in `40-hardware/registers.md` with a grade from README's legend, and no local write ships on a bit mapping weaker than toggle-proven without a gate |

## Direct battery projection

At `7d697a4d4c66ef151588faa12c999a25be50c22e`, with the released pylxpweb `v0.10.0b13`
(`bce390936f2068000b7a53e2e981e9399139753f`), `battery_bus.py` ->
`project_battery` accepts only `eg4_master` and `eg4_slave` detected protocols.
Unknown protocols publish no measurements. Missing units leave each coordinator
snapshot without carrying forward old measurements. Zero cell voltage is missing;
zero current and zero Celsius remain real values. Grade: `verified-against-code`
(`battery_bus.py` -> `project_battery`, `tests/test_battery_bus.py`).

### Cell-voltage presentation

`BatteryBusSensor` descriptions suggest three decimal places for the 16 cell
voltages and minimum/maximum cell voltage. This is HA presentation metadata: the
native numeric values and state strings retain their existing voltage scaling.
The HA registry/rendering regression exercises `3.286 V`, the extremum sensors,
and an explicit one-decimal user override without changing the state value.
Optional cell channels remain disabled by default. Grade: `verified-against-code`
(`battery_bus.py` -> `_descriptions`, `tests/test_battery_bus.py` ->
`test_cell_voltage_precision_preserves_native_measurements`,
`test_cell_precision_reaches_ha_registry`).

The #574 screenshot showed whole-volt cell values, then the reporter confirmed
on October 21 that the battery card showed the full decimals. This supports a
presentation diagnosis, not decoder rescaling. Grade: `asserted-unverified`
([screenshot report](https://github.com/joyfulhouse/eg4_web_monitor/issues/574#issuecomment-6318602302),
[reporter clarification](https://github.com/joyfulhouse/eg4_web_monitor/issues/574#issuecomment-6329045542)).
Automated HA tests verify metadata and state behavior, not a new hardware capture
or a confirmation that the reporter has installed this presentation change.

### Master values and remaining acceptance

The [October 22 #176 offer](https://github.com/joyfulhouse/eg4_web_monitor/issues/176#issuecomment-6348900896)
reports master cell voltages and some other readings but missing fields present on
slaves, and offers another Wall Mount master capture. This is `asserted-unverified`
reporter testimony, not new register data. It is consistent with the known
protocol distinction below; it does not prove that every firmware lacks the
missing fields. Another duplicate capture is not required to establish already
known bank-aggregate versus per-pack behavior. New model/firmware or populated
register evidence could change that boundary.

`project_battery` keeps master current, temperature and cycle count unknown
rather than relabeling the decoder's bank sum/maximum fields as per-pack readings.
It also deliberately
withholds master per-pack SOC and remaining capacity. The original low-SOC
uint16-unwrapping failure (#384) is corrected in the released b13 dependency by
#386, but `BatteryBusCoordinator` does not attest `topology_complete=True`.
The library default remains false; even all configured/remembered units replying
cannot establish that the configured list covers the physical bank. Grade:
`verified-against-code` (`battery_bus.py` -> `BatteryBusCoordinator`,
`project_battery`; pylxpweb `transports/battery_modbus.py` ->
`BatteryModbusTransport.__init__`, `read_all`; `battery_protocols/eg4_master.py`
-> `EG4MasterProtocol.decode_with_slaves`).

The master reconstruction outcome that pylxpweb added for #384 is surfaced as a
diagnostic and does not opt in. After each `read_all()` that returns,
`BatteryBusCoordinator` copies `BatteryModbusTransport.master_reconstruction` and
`master_reconstruction_missing_units` into the battery-bridge diagnostics as
`coordinator.master_reconstruction` (`outcome`, `missing_units`).

- **Poll that raises.** The copy is cleared at the start of every poll, so a
  connect or `read_all()` exception reports `null`, never an earlier outcome.
- **Poll that returns no units.** `read_all()` returns an empty list without
  raising, and the library sets `no_master`. The copy records
  `{"outcome": "no_master", "missing_units": []}` before the empty poll fails.
- **Outcomes without an opt-in.** The bridge never attests completeness, so the
  outcome is `not_attested` when a master answered and `no_master` otherwise.
- **`missing_units`.** This lists configured or remembered units that returned no
  decodable data **only when a master answered**. Under `no_master` the library
  sets it to `()`, so the copy is empty even if configured units were silent. The
  listed units are what the library contract offers for checking an inventory
  before any opt-in.

Grade: `verified-against-code` for the library half at pylxpweb `v0.10.0b22`
(`767a08b`): `transports/battery_modbus.py` -> `BatteryModbusTransport.read_all`
(`master_reconstruction_missing_units = missing if master_uid is not None else ()`)
and `BusMasterReconstruction`; `battery_protocols/eg4_master.py` ->
`MasterReconstruction`. Grade: `verified-against-code` for the consumer half
(`battery_bus.py` -> `master_reconstruction_snapshot`,
`BatteryBusCoordinator._read_batteries`; `diagnostics.py` ->
`async_get_config_entry_diagnostics`, `_master_reconstruction`), licensed by
PR #783 until it merges. `tests/test_battery_bus.py` ->
`test_real_transport_outcomes_reach_diagnostics` drives the real library
`read_all()` with synthetic registers for both outcomes. That is a software
regression, not hardware evidence.

The snapshot reads the attributes defensively. It returns `None` on pylxpweb older
than 0.10.0b22, which lacks them, and for values that are not the documented
`str` and `tuple` of `int` (a test double, for example). This changes no entity
and does not lift the master SOC/remaining suppression.

Consumer re-enablement requires deliberate complete-physical-inventory opt-in
and validation of complete, partial, missing-unit and ambiguous reconstruction
behavior. Current/temperature/cycle fields require their own per-pack evidence;
SOC reconstruction does not establish those measurements. These acceptance
requirements are recorded in [#384](https://github.com/joyfulhouse/pylxpweb/issues/384)
and [#176](https://github.com/joyfulhouse/eg4_web_monitor/issues/176).

The direct path neither overlays inverter/cloud battery measurements nor
publishes a duplicate bank-current sum. Address-based identity is owned by
[entities-identity-availability.md](entities-identity-availability.md#direct-battery-devices);
a trustworthy serial/CAN/cloud join and automatic source replacement/fallback
remain unresolved under #176. A firmware string is not serial identity. The
#574 dedicated-bus passive-listen and stable-address reports already exist;
this presentation finding does not require another capture of that bus.
Grade: `asserted-unverified` for the scoped reporter observations
([bus and address evidence](https://github.com/joyfulhouse/eg4_web_monitor/issues/574#issuecomment-5293341188));
`verified-against-code` for the separate direct projection (`battery_bus.py`).

Cell-balance status is not in the pinned `BatteryData` contract and is not
synthesized. The slave protocol declares `balance_bitmap` register metadata,
but its `decode` does not project it into a public field. The #176 LL-S register
map attachment names a balance field; that table alone does not establish a
validated public decoder contract or cross-family bit semantics. Grade:
`verified-against-code` for the contract limitation (pylxpweb
`transports/data.py` -> `BatteryData`, `battery_protocols/eg4_slave.py` ->
`EG4SlaveProtocol.decode`); `asserted-unverified` for the table's semantics
([LL-S attachments](https://github.com/joyfulhouse/eg4_web_monitor/issues/176#issuecomment-5300630760)).
The detected-protocol cache remains a pinned private library seam and fails
closed if absent.
