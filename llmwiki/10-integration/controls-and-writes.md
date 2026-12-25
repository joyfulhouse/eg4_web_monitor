---
type: Reference
title: "Controls and writes"
description: "How a control write reaches a device, and how to derive each mechanism's population."
canonical-for:
  - the known control-write shapes, the derivation, and its proven blind spots
  - async_write_with_cloud_fallback write routing
  - _execute_switch_action, where pylxpweb chooses the transport
  - local-vs-cloud write decision, incl. link-down short-circuit
  - optimistic state, retention, and the 300s TTL coupling
  - post-write refresh judged by data-object identity
  - control write error surfacing
  - the two lock layers - logical control-transaction locks and the endpoint bus owner (gate turns, admission classes, reentrancy, transaction / poll_transaction / control_admission, deadlines, the battery-bridge exception)
sources:
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/pull/737
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/817
  - resource: tests/test_issue_724_link_down_cloud_params.py
  - resource: custom_components/eg4_web_monitor/utils.py
  - resource: custom_components/eg4_web_monitor/base_entity.py
  - resource: custom_components/eg4_web_monitor/coordinator.py
  - resource: custom_components/eg4_web_monitor/coordinator_mixins.py
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/pull/707
  - resource: custom_components/eg4_web_monitor/number.py
  - resource: custom_components/eg4_web_monitor/switch.py
  - resource: custom_components/eg4_web_monitor/time.py
  - resource: custom_components/eg4_web_monitor/update.py
  - resource: custom_components/eg4_web_monitor/repairs.py
  - resource: custom_components/eg4_web_monitor/parallel_firmware.py
  - resource: tests/test_parallel_firmware.py
  - resource: https://github.com/joyfulhouse/pylxpweb/pull/425
  - resource: custom_components/eg4_web_monitor/control_discovery.py
  - resource: memory/cloud-raw-register-write-broken.md
  - resource: custom_components/eg4_web_monitor/endpoint_bus.py
  - resource: custom_components/eg4_web_monitor/clock_discipline.py
  - resource: custom_components/eg4_web_monitor/battery_bus.py
  - resource: custom_components/eg4_web_monitor/_config_flow/battery.py
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/789
  - resource: memory/issue-476-green-mode-bit14.md
  - resource: memory/battery-control-mode-soc-vs-voltage.md
  - resource: eg4_web_monitor issues #310, #328, #362, #476, #485
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/pull/657
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/pull/569
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/570
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/766
verified-against:
  # Beta.4 changes only: d5ce6bf with pylxpweb fe501a3.
  # #745 Quick Charge only, eg4_web_monitor 4b05642 and pylxpweb 0.10.0b19. Other claims retain their pins.
  # Section 5.4: bb1de170da5c4204fca56f034af6358384e8d7ab, pylxpweb 0.10.0b16.
  # Landmine 4a and the local_values row: PR #737 on base 77820dc,
  # pylxpweb 79be983 (0.10.0b16). Other scopes retain their pins below.
  # Mainline SHAs, re-pinned at the 2026-08-12 release cut from the #559
  # PR-branch heads (eg4 PR #562 branch 0e2366f → merged as e146d91;
  # pylxpweb PR #270 branch aafc4e3 → merged as 9c10a07, contained in the
  # 0.9.39b11 release commit ab87902). The router (§1) and §2.4 were
  # falsified by PR #569 and re-verified at e9853eb for the #570 sweep
  # ingest — those sections carry their pin inline; other sections stand at
  # e146d91. Claims describing the PR #600 change set itself (the
  # local_write_blocked_reason protected-set row in §1, the §1.3/§2.4/§6
  # family gates) are licensed PER CLAIM by their inline PR #600 / issue
  # #570 citations. Re-pinned at the 2026-08-30 release cut (#559
  # precedent): PR #600 merged as d8e2027; the whole page now verifies at
  # the mainline pin below.
  # #592 (2026-09-02, PR branch pollux/issue-592-peak-shaving): the
  # PeakShavingNumber rows in §0.4/§1/§6/§10 describe that change set and
  # are licensed per claim by their inline #592 citations until the
  # release-cut re-pin moves the mainline pin past the merge.
  eg4_web_monitor: 1a2c24e
  pylxpweb: c78ab7e
# PR #657 mainline verification: b6644539588d189e4a2fc671b3730609555037e8.
# Scope: section 9 control-discovery claims, re-verified 2026-10-13.
# This immutable inline pin licenses only those claims; unrelated claims retain
# their existing verification pins; prior last-verified: 2026-09-02.
# The refreshed date applies only to the scope above (no wholesale reverification).
# Cloud error normalization below reverified at ad79479; other claims retain their pins.
# AC charge rejection guidance verified at 57788e681b2050a70c6ecdbc43232137aac7ea5f.
# PeakShavingNumber routing claims and direct-library-call examples verified in the PR #707 change set on 2026-11-12.
# Base: ce50c2509d1cb689a2e90eefc907c1a3a5ae2d7e; change provenance: https://github.com/joyfulhouse/eg4_web_monitor/pull/707.
# Only those claims use this change-set reference; other claims retain their pins above.
# Section 8 only, at the inline pins below.
# #766 H68 exception in the section 1 local_write_blocked_reason row: base 392d303 plus the #766 change set. Other claims retain their pins.
# #789, re-verified at 6689c0a on 2026-12-18: the section 3 _write_with_local_transport row and
# all of section 3.1 (both lock-layer rows, the endpoint-bus semantics rows and the derived
# caller sets). Rechecked unchanged against fa8b644 (#790 merge) the same day. Other claims
# retain their pins.
# "AC charge power on off-grid models" only: added 2026-12-22, checked at 08913e8 and pylxpweb e27a880.
last-verified: 2026-12-18
see-also:
  - ../40-hardware/registers.md
  - ../60-history/open-contradictions.md
  - ../60-history/superseded-claims.md
---

# Controls and writes

Line numbers are pinned per repo by the `verified-against:` mapping above — `e146d91` for
`eg4_web_monitor`, `ab87902` for `pylxpweb`. Between the previous pins (`0e2366f` / `aafc4e3`)
and these, the only cited source files that changed are eg4 `coordinator_mixins.py` (the #560
temperature-blanking merge shifted `_perform_dst_sync`, re-numbered below) and pylxpweb
`constants/registers.py` (comment-only change, not line-cited here); every other cited file is
byte-identical, so its line numbers carry over unchanged.
Inline "at `9f6d6e2`" / "at `204b95d`" stamps on derivations record the commit that analysis was
actually run at and are deliberately retained. Each citation names its repo where it is not this one.
Symbol names are the durable anchor.

**The rule: do not add a second write path.** Route control writes through
`async_write_with_cloud_fallback` so that fallback, cache seeding and the error contract come with
them.

**The rule is not a description of the current code.** Writes reach the device by several shapes,
not all of which are routed by eg4 — some bypass the router (§1.3), and some hand a method name to
pylxpweb and let the library decide the transport (§2). How many shapes exist is **not** something
this page asserts; §0 explains why and gives you the derivation instead.

**Read §0 before trusting any count of write paths, on this page or anywhere else.**

## 0. The write surface is not reliably enumerable from documentation

Three review rounds, three independent engines, and each round found a write shape the previous
round's frame excluded. That is not a run of bad luck — it is the finding. **This page therefore
does not tell you how many write mechanisms exist.** It describes the ones that are known,
publishes the derivation, and names the blind spots that have actually bitten, so you can re-derive
rather than trust a count.

If you need to know whether a specific control writes a specific register locally: **run §0.2 for
that control**, then read the pylxpweb method it lands on. Do not answer from this page's tables.

### 0.1 Known write shapes

Accurate as descriptions; **not asserted to be all of them.**

| Shape | How the write is issued | Who chooses local vs cloud |
|---|---|---|
| **The router** | eg4 calls a coordinator primitive (`write_named_parameter` / `write_raw_parameter` / `write_register`) inside `utils.py` → `async_write_with_cloud_fallback`. Reached via `_execute_local_with_fallback` (switch), `number.py` → `_write_parameter` / `_write_voltage_register`, the select/time `local_write` closures, and the coordinator's battery-regime write | **eg4**, one policy, one place (§1) |
| **Router bypass** | An entity calls a coordinator primitive directly, outside the router (§1.3) | eg4, ad hoc per entity |
| **Switch action** | `base_entity.py` → `_execute_switch_action`, called **directly by an entity**: resolves `getattr(inverter, method_ref)` — a pylxpweb method *name* — or takes a pre-bound callable, and awaits it | **pylxpweb**, per method (§2) |
| **Direct library call** | An entity awaits a pylxpweb method on the inverter object with no eg4 helper at all — e.g. `await inverter.set_operating_mode(mode_value)` (`select.py` → `EG4OperatingModeSelect.async_select_option`) | **pylxpweb**, per method (§2) |
| **Background (no entity)** | Coordinator-scheduled writes with no entity involved — e.g. the hourly portal DST reconciliation | The calling code |

`verified-against-code` at `9f6d6e2` — call sites cited in §1, §1.3, §2.2 and §0.3.

> **Routing and fallback are properties of the pylxpweb method, not of the shape.** An earlier
> version of this page tabulated "cloud fallback: no" against the switch-action shape. That is
> wrong: several library methods implement their **own** cloud fallback internally, so a write eg4
> issued with no fallback of its own may still fall back one layer down. What eg4 loses on the
> non-router shapes is *its* fallback, *its* link-down short-circuit and *its* `local_values`
> seeding — not necessarily fallback as such. **You cannot infer routing or fallback from the eg4
> side at all; open the method.** (§2.1)

### 0.2 The derivation

| Step | Check |
|---|---|
| 1 | `grep -nE '\.write_(named_parameter\|raw_parameter\|register)\(' *.py` — router traffic and its bypasses (§1.4 has the closure-vs-bypass test) |
| 2 | `grep -n '_execute_switch_action' *.py` — switch-action routes (§2.3) |
| 3 | `grep -rnE 'await (inverter\|device)\.[a-z_]+\(' number.py select.py switch.py time.py button.py update.py` — direct library calls; discard reads (`refresh`) and docstring examples |
| 4 | For every pylxpweb method reached by steps 2–3, **resolve the runtime class** and read that method's routing policy (§2.1) |
| 5 | Search the coordinator for scheduled writes with no entity (§0.3, blind spot **d**) |
| 6 | Cross every writable register against [`40-hardware/registers.md`](../40-hardware/registers.md) |

### 0.3 Four blind spots, each with the case that proved it

Every one of these produced a confident, wrong completeness claim in this chapter.

| # | Blind spot | Worked example |
|---|---|---|
| **a** | A coordinator-primitive grep misses **library-mediated writes** entirely, because no `coordinator.write_*` call appears in this repo for them | `EG4QuickChargeSwitch` writes **H233** through `enable_quick_charge`. Invisible to step 1 |
| **b** | An `_execute_switch_action` grep misses **direct `inverter.<method>()` calls** | `select.py` → `EG4OperatingModeSelect.async_select_option` calls `inverter.set_operating_mode`. `select.py` contains **zero** `_execute_switch_action` calls, so step 2 cannot see it |
| **c** | Reading `base.py` misses **runtime subclass overrides** — resolve the class, then check something **constructs** it | `HybridInverter` overrides `enable_pv_sell_to_grid` to "deliberately remain transport-first" on **H179 b3** (pylxpweb `204b95d`, `devices/inverters/hybrid.py:1294`), and `base.py:3487` warns about the override in its own docstring. A previous revision read only `base.py`, concluded "exactly one entity", and had no basis for it. Resolving the class shows **eg4 never holds a `HybridInverter`**, so that override never runs (§2.2) — but the base method keeps a *clientless* local leg, so the class alone still does not settle where the write lands |
| **d** | An entity-scoped search misses **background writes** | `coordinator_mixins.py:4559` → `_perform_dst_sync` calls `station.sync_dst_setting()` hourly. `dst_sync_enabled` defaults to **`True`** (`coordinator.py:408`). No entity is involved |

Whole table: `verified-against-code` at `9f6d6e2` / pylxpweb `204b95d`.

### 0.4 Partial inventory — observed 2026-08-09

`asserted-unverified` (single walk, date above). **Every previous version of this inventory was
incomplete**, including ones that read as exhaustive. Treat it as a starting point for §0.2, never
as the answer.

| Control | Shape | Library method / primitive | Register |
|---|---|---|---|
| `QuickChargeDurationNumber` | router bypass | `write_named_parameter` | H234 |
| `StartChargePowerNumber` | router bypass | `write_raw_parameter` (raw) | H117 |
| `EG4QuickChargeSwitch` | switch action | Paired inverter methods, direct cloud endpoints or the [LOCAL dongle exception](#24-the-h233-exposure-this-makes-visible) | H233 and H234, or H234 alone |
| `EG4WorkingModeSwitch` (`FUNC_PV_SELL_TO_GRID_EN`) | router; reaches the switch-action branch only via the legacy version guard (§2.2) | `BaseInverter.enable_pv_sell_to_grid` — client-first **per instance**. The `HybridInverter` transport-first override is never constructed | H179 b3 |
| `PeakShavingNumber` (six spec rows; `verified-against-code` in the [PR #707 change set](https://github.com/joyfulhouse/eg4_web_monitor/pull/707), `number.py` → `PEAK_SHAVING_NUMBER_SPECS` / `async_set_native_value`, [#707](https://github.com/joyfulhouse/eg4_web_monitor/pull/707)) | **router** — `_write_parameter` with `local_value=` in engineering units, `cloud_write=` the named holdParam writer with readback, `local_write_blocked_reason=_offgrid_cloud_only_reason` | `write_named_parameter` (local, the transport applies ×10 for the DIV_10 rows) / `write_parameter` (cloud). Never `set_grid_peak_shaving_power`, never `_write_voltage_register` | H206/H232 (PS1/2 power), H207/H218 (SOC 1/2), H208/H219 (voltage 1/2) |
| `EG4OperatingModeSelect` | direct library call | `set_operating_mode` → `set_standby_mode` | — |
| DST reconciliation | background | `station.sync_dst_setting()` | cloud-side |

Register grades belong to [`40-hardware/registers.md`](../40-hardware/registers.md) — read them
there. The register-side criterion and the wider surface are owned by
[README](../README.md#the-rule-is-not-enforced-anywhere-in-the-code).

### 0.5 Cloud-only writers

**Non-exhaustive, and scoped strictly to writes that cannot reach a register locally.** Derive with
§0.2 if completeness matters. Known: `_execute_cloud_function_action` (the generic
`control_function` API); `EG4CloudStoreSwitch._async_set_enabled` and `EG4DSTSwitch._set_dst`;
and the direct `client.api.control.*` writers in `ACCoupleSOCNumberBase` (`number.py:1698`),
`SmartLoadNumber` (`number.py:1996`) and `GridSellBackPowerNumber` (`number.py:2103`).
`verified-against-code` at `9f6d6e2`.

## 1. The router: `async_write_with_cloud_fallback`

Location: `utils.py:185-270`. Evidence for this whole section: `verified-against-code`.

```
local_write_blocked_reason set?  (PR #569, #570 — protected-register cloud-only routing)
├── yes → the local path is NEVER attempted
│      → cloud_write() if a cloud client exists (then the local-raw cache seed below)
│      → no cloud client: raise HomeAssistantError(reason)  [pure-LOCAL fail-closed]
└── no → fall through to the transport decision:

local transport attached?  (coordinator.has_local_transport(serial))
├── yes, and link believed UP
│      → await local_write()
│           on HomeAssistantError → cloud_write()  [only if a cloud client exists]
│           no cloud client       → the local error propagates UNCHANGED
│           pylxpweb's WrongDeviceKindError in the cause chain
│                                 → raise, never the cloud (#827)
├── yes, but coordinator.is_transport_link_down(serial)
│      → skip local entirely, log WARNING, go straight to cloud
└── no
       → cloud_write() if a cloud client exists, else raise HomeAssistantError

after a cloud write while a local transport is attached:
    coordinator.note_parameters_written(serial, local_values)   # local-raw seed
```

The `WrongDeviceKindError` branch is `verified-against-code` in the
[#827](https://github.com/joyfulhouse/eg4_web_monitor/issues/827) change set. pylxpweb raises the
error since 0.10.0b26. The branch does not protect writes that go straight to the cloud, such as the
GridBOSS smart port mode in hybrid mode, cloud-only controls and every write while the local link is
known to be down.

pylxpweb's guard checks only writes by name, and only registers where a GridBOSS has a setting of its own.
Names outside these registers, such as Battery Backup (H21) and PV Start Voltage (H22), pass. When an address
leads to the wrong device, those are still written
([#846](https://github.com/joyfulhouse/eg4_web_monitor/issues/846)).

The integration checks these writes by register address itself (`verified-against-code` in the #846 change
set, `coordinator.py` → `_refuse_other_device_type`): `write_register`, `write_raw_parameter`,
`write_pv_input_mode_verified` and `write_midbox_options`. Each reads H19 in the bus turn of the write.

| H19 before the write | Result |
|---|---|
| the type code in `control_target` (50 for `write_midbox_options`) | written |
| any other code, also 0 or an unlisted one | `WrongDeviceKindError`, nothing sent, no cloud attempt |
| any code but 50, while the device's own code isn't known | written: such a code doesn't show another device |
| read failed | `HomeAssistantError`, nothing sent; the router may use the cloud, as after other local failures |

Two devices with the same type code are not told apart. Over a WiFi dongle, pylxpweb checks the serial number
of every answer; a Modbus answer has none. `write_quick_charge_dongle` and `write_ac_charge_start_1_verified`
have their own, stricter checks.

| Parameter | Meaning |
|---|---|
| `local_write` | Coroutine factory performing the local register write |
| `cloud_write` | Coroutine factory for the equivalent cloud write, or `None` when the action has no cloud path (raw-register-only controls) — then local errors propagate unchanged |
| `local_values` | The written parameters **in the LOCAL-RAW representation** the attached-transport cache uses. Merged into the parameter cache when the write landed via cloud. The cache may then hold cloud strings from a link-down refill beside these ints; decoders read each value by its type ([#724](https://github.com/joyfulhouse/eg4_web_monitor/issues/724)). A setting whose cloud form has another name may also carry that form as a `str` (schedule hour/minute, Start Discharge Power) or a `DualFormSeed` (AC Charge reg 71, whose local name is also window 2's cloud end minute). Every merge point — the acknowledgement, read reconciliation and the publish overlay — applies `coordinator.resolve_parameter_seed`: a `str` seed only over a cloud `str`, an int seed on a `PARAMETER_KEYS_WITH_TWO_MEANINGS` name only over an int, so a refill during or after the write cannot turn a window-1 seed into window 2's hour |
| `local_write_blocked_reason` | When not `None`, routes the write CLOUD-ONLY (tree above). Supplied by `number.py` → `_offgrid_cloud_only_reason`, (r5) `time.py`, and `switch.py` → `EG4InverterSwitch`. All ask `control_families.py` → `local_write_allowed`, which **fails closed**: only a family that the control's row lists under `local_write` permits the local path. No schedule or number lists EG4_OFFGRID there; seven switches do, without a recorded off-grid test, as [#570](https://github.com/joyfulhouse/eg4_web_monitor/issues/570) left them. A missing family and UNKNOWN never pass. The #570 evidence sweep applies it to every scalar register the number platform can write on a possibly-off-grid unit — the off-grid-created set (66, 158–161, 74, 101, 102, 105, 125, 202, 227, 228, 169, 100, 22) plus (r5) the fail-open-created grid-tied scalars reachable before family resolution (67, 82, 83, 103, 116; raw 117 is refused outright, having no cloud path) and, since [#592](https://github.com/joyfulhouse/eg4_web_monitor/issues/592), the daily peak-shaving scalars created in the same fail-open branch (206, 207, 208, 218, 219, 232; H206 added by [#707](https://github.com/joyfulhouse/eg4_web_monitor/pull/707), `verified-against-code` in the [PR #707 change set](https://github.com/joyfulhouse/eg4_web_monitor/pull/707), `number.py` → `PeakShavingNumber.async_set_native_value`) — and (r5) to the schedule time entities' packed `write_register` path. That path has one exception ([#766](https://github.com/joyfulhouse/eg4_web_monitor/issues/766)). On a pure-LOCAL entry, `time.py` → `EG4ScheduleTimeEntity._local_write_proven` leaves the AC Charge window-1 start (H68) unblocked when `utils.py` → `ac_charge_start_1_local_allowed` passes its cached pre-check for the one tested 12000XP 15 kW unit. The write then goes through `coordinator.py` → `write_ac_charge_start_1_verified` rather than `write_register`. That method rejects any value that is not a packed time. It resolves the attachment with `ac_charge_start_1_capability`, which mirrors `quick_charge_dongle`. Inside the bus transaction it re-reads the serial, H19, H0-H1 and the raw H7-H10 words, and it rechecks the attachment before and after those reads. It raises if the write is not acknowledged. The cached model and firmware strings are therefore never the last check. The keeper's schedule write evidence boundary owns that scope and its grades. This exception is `verified-against-code` in the #766 change set. Derivation and blind spots live in `_offgrid_cloud_only_reason`'s docstring; per-register evidence grades are the keeper's ([`40-hardware/registers.md`](../40-hardware/registers.md)). It is a hand-maintained list: no mechanism consults ledger grades, and bit-level switch/select writes and direct library calls remain outside it. The Quick Charge Duration live reg-234 adjust is also outside this router but carries its own fail-closed `is_positively_non_offgrid_family` gate at the entity (#570 adversarial round 1 — on off-grid the live-active check is cloud-routed, so no local H233 rejection gated it) |

### 1.1 Why a known-down link skips local entirely

| Fact | Evidence |
|---|---|
| **pylxpweb keeps a transport ATTACHED while its link is down.** Reads keep probing every cycle for recovery, so `has_local_transport()` stays `True` throughout an outage | `verified-against-code` at pylxpweb `204b95d` — `devices/base.py` → `transport_link_down` (`:236`), the attached-but-down state described at `:33` and maintained at `:173-180`. (`coordinator.py:1004-1030`'s docstring says the same, but a docstring is prose: evidence of intent, not of library behaviour) |
| Attachment therefore **cannot** safely choose the write route | `verified-against-code` — `utils.py:194-200` docstring |
| `is_transport_link_down()` reports `True` **only** for an attached-but-dead link; its strict guards require an attached transport and a real bool `transport_link_down`, so stale attributes and older pylxpweb versions never report down | `verified-against-code` — `coordinator.py:1004-1030`, delegating to `coordinator_mixins.is_transport_link_down` |
| Skipping local avoids **waiting out a doomed Modbus timeout** before the fallback even starts | `verified-against-code` — `utils.py:206-209` |
| Recovery is automatic: reads re-probe the link each poll, so local writes re-enable themselves | `verified-against-code` — same docstring |

> Both paths set **absolute** state, so a double-write (local failure then cloud retry) is safe.
> This is stated explicitly in the router's contract and is what makes the fallback legal.

### 1.2 Why the cloud path must seed the parameter cache

After a cloud-routed write with a local transport attached, the follow-up parameter refresh
**cannot** read locally on a down link (LOCAL-only: pylxpweb skips it; HYBRID: the cloud re-read
can lag or fail). Without `local_values` seeding, the entity reverts to the **stale pre-write
value** the moment its optimistic state clears — issue #310.

Evidence: `verified-against-code` — `utils.py:259-267` and its docstring; seeding lands in
`coordinator.note_parameters_written` (`coordinator.py:1110-1144`).

**Rule:** any new call site that passes a `cloud_write` must also pass `local_values`, unless the
control genuinely has no local representation.

### 1.3 Router bypasses

**Scope: the router only, and not asserted complete.** These are the coordinator-primitive writes
that do *not* route through `async_write_with_cloud_fallback`, as derived by §1.4 at `9f6d6e2`.
Re-derive rather than trusting the list. It says nothing about the library-mediated shapes, whose
writes never touch a coordinator primitive and so cannot appear here at all — two review engines
independently re-derived this same set and were right within a scope that was itself too narrow,
which is what §0 exists to prevent.

Both call a coordinator write primitive directly from `async_set_native_value`. Neither is a
defect in itself — each has a reason — but **the router's guarantees do not extend to them**, and
that is what a reader must not assume.

| | `QuickChargeDurationNumber` | `StartChargePowerNumber` |
|---|---|---|
| Bypass site | `number.py:1004` | `number.py:2279` |
| Primitive | `coordinator.write_named_parameter` (H234) | `coordinator.write_raw_parameter` (**raw H117**) |
| Why not the router | Live H234 edits require the paired H233 route and a fresh active check. Off-grid edits store the next start preference. | LOCAL/HYBRID only by construction — H117 has no cloud parameter name, so there is no `cloud_write` to fall back to |
| **Loses: cloud fallback** | n/a — no cloud write exists | n/a — no cloud write exists |
| **Loses: link-down short-circuit** | Yes. `has_local_transport()` stays `True` through an outage, so a known-down link is not detected and the write waits out the Modbus timeout | Yes, same |
| **Loses: `local_values` cache seeding** | Yes — it hand-seeds `quick_charge_status` instead, a different cache | Yes — nothing is seeded |
| **Loses: optimistic envelope** | Yes — no `optimistic_value_context`; it writes, seeds, then calls `async_write_ha_state()` directly, so §5's retention and TTL escape do not apply | No — it runs inside `optimistic_value_context`, so retention applies |
| Error contract | On a positively resolved non-off-grid family: raises `HomeAssistantError` when the live state read returns `None`, rather than the router's no-path error. Off-grid/unresolved families never call the live check — they take the preference-store branch silently, exactly like a CLOUD-mode entry (#570) | Raises `HomeAssistantError` naming the missing cloud path when no local transport is attached |

Whole table: `verified-against-code` — `number.py` → `QuickChargeDurationNumber.async_set_native_value`
and `StartChargePowerNumber.async_set_native_value` at `9f6d6e2`, except the
`QuickChargeDurationNumber` family-gate rows, which are part of the #570 audit change set
(pin in the front matter).

> **H117 is the one to watch.** It is written **raw**, and the keeper grades the mapping
> `asserted-unverified`, status **unresolved**, with "no cloud name or validated behavior"
> ([H117 row](../40-hardware/registers.md)). A raw write to an unresolved mapping is the shape
> §10 rule 1 warns about: the firmware ACKs a wrong target and no readback distinguishes it. The
> LOCAL-only guard limits *who* can trigger it; it does not make the target correct.
>
> The register grade is the keeper's — read it there, not here.

### 1.4 Deriving the router's population

**Scope: the router only.** This derives which coordinator-primitive writes go through the
router and which bypass it. It cannot see the library-mediated shapes (§2), and it is not the full local-write
surface — which registers are reachable, and which stand on an unproven mapping, is derived in
[README](../README.md#the-rule-is-not-enforced-anywhere-in-the-code), which owns that question.

A completeness claim about write paths is only as good as the procedure that produced it, so here
is the procedure rather than a curated list. The distinction that matters is **closure versus
bypass**: most direct `.write_*` calls sit inside a `local_write` closure that is handed *to* the
router, and those are router traffic, not exceptions.

| Step | Command / check |
|---|---|
| 1 | `grep -nE '\.write_(named_parameter\|raw_parameter\|register)\(' number.py select.py switch.py time.py base_entity.py coordinator.py` — match on the **method name, not the receiver**: the coordinator calls its own primitives as `self.write_*`, so a `coordinator\.write_` pattern silently misses the battery-regime path |
| 2 | For each hit, find the **enclosing `def`**. A `local_write` / `_local_write` closure is router traffic; resolve one more level if the closure delegates to a helper |
| 3 | A hit whose enclosing `def` is the entity's own `async_set_native_value` / `async_turn_on` / `async_turn_off` is a **bypass** |
| 4 | Confirm each closure's enclosing scope actually calls `async_write_with_cloud_fallback` — a function named `local_write` is not proof it is passed to the router |
| 5 | Discard hits inside docstrings and comments. At `9f6d6e2` two of the fourteen hits are usage examples in a `coordinator.py` docstring, not call sites |

Applying that at `9f6d6e2` yields fourteen hits: **two bypasses**
(`number.py:1004`, `:2279`), ten closure call sites (`number.py:463`, `:514`, `:831`;
`select.py:370`, `:492`, `:629`; `time.py:378`; `base_entity.py:1943`;
`coordinator.py:1870`, `:1874` inside `_async_write_battery_control_mode`), and two docstring
examples (`coordinator.py:1690`, `:1693`).
`switch.py` contains no direct coordinator write call at all — the switch platform reaches the
router through `base_entity.py` → `_execute_local_with_fallback`.

`verified-against-code` — enumerated with the procedure above at `9f6d6e2`.

> **Step 2 is where a survey goes wrong.** `base_entity.py:1943` looks like a bypass: its
> enclosing `def` is `_execute_named_parameter_action`, not a closure. It resolves to router
> traffic only one level further out, because that helper's sole caller is the `local_write`
> closure at `base_entity.py:1731`. A grep that stops at the first enclosing `def` over-reports;
> a grep scoped to the four platform files misses the site entirely.

## 2. Library-mediated writes

These shapes put the transport decision inside pylxpweb: `_execute_switch_action`, and an entity
awaiting a library method directly. They are grouped because the consequence is identical —
**eg4 does not choose the transport, and no eg4-side reading can tell you what it chose.**

### 2.1 What they do, and why the transport is not eg4's decision

`_execute_switch_action` (`base_entity.py:1543-1668`):

```python
method = (getattr(inverter, method_ref, None)      # a pylxpweb method NAME
          if isinstance(method_ref, str)
          else method_ref)                          # or a pre-bound callable
success = await method(**(enable_kwargs or {})) if turn_on else await method()
```

A direct library call skips even that indirection — for example,
`EG4OperatingModeSelect.async_select_option` calls `inverter.set_operating_mode`
(`select.py:269`). Peak-shaving numbers use the shared router instead (§0.4).

Either way eg4 names a method and **pylxpweb performs the write and chooses the transport.**
`_execute_switch_action`'s body contains no call to `async_write_with_cloud_fallback`, so §1's
fallback, link-down short-circuit and `local_values` seeding are not in play. It does keep the
optimistic envelope — it delegates to `_optimistic_write_envelope`, so §5's retention and TTL
escape apply, and a caller may seed the parameter cache through the separate `seed_param_key`
channel. A direct library call gets whatever its own call site arranges.

The code states the consequence at the log site: *"The routing (local transport vs cloud API) is
decided by the called method itself, so the log names the method, not a transport."*

> **Routing and fallback are per method, and the method may not be the one you read.** Three
> traps, all of which have produced a wrong conclusion in this chapter:
>
> | Trap | Case |
> |---|---|
> | Policies point in opposite directions | `enable_quick_charge` is **transport-first** ("With a local transport … this writes … to holding register 233 bit 0"); `enable_ac_charge_mode` is **client-first** ("cloud and HYBRID instances keep the dedicated cloud endpoint") — pylxpweb `204b95d`, `base.py:4011` and `:4359` |
> | A subclass overrides the base — but check anything builds it | `base.py:3481` `enable_pv_sell_to_grid` is client-first; `HybridInverter` **overrides** it to "deliberately remain transport-first", writing H179 b3 via a lock-held named RMW — pylxpweb `204b95d`, `hybrid.py:1294`. Nothing constructs that class, here or in the library, so the override never runs (§2.2). **Resolve the actual class before reading a policy — then confirm it is ever instantiated** |
> | The library has its own fallback | Historically, `set_grid_peak_shaving_power` wrote H206 locally "falling back to the cloud named-parameter write when no transport is attached, the link is down, or the local write fails" — pylxpweb `204b95d`, `base.py:2996`. Since [#707](https://github.com/joyfulhouse/eg4_web_monitor/pull/707), the integration no longer calls this setter; peak-shaving numbers use the shared router (§0.4) |
>
> **Open the method on the runtime class.** There is no eg4-side signal for any of this.

### 2.2 Known callers

**Not asserted to be complete** — re-derive with §2.3. Two prior revisions of this section stated a
population as exhaustive and both were wrong (§0.3 **b** and **c**).

| Caller | Site | Shape | Library method | Can it write a register locally? |
|---|---|---|---|---|
| `EG4QuickChargeSwitch._async_set_quick_charge` | `switch.py:628` | switch action | `enable_quick_charge` / `disable_quick_charge` | **Yes** — transport-first, targets **H233** (§2.4) |
| `EG4WorkingModeSwitch._execute_working_mode` | `switch.py:1516` | switch action, on the `elif self.coordinator.has_http_api() and methods:` branch | one of `_WORKING_MODE_METHODS` | **Not through the override.** All seven resolve to `base.py` — eg4 never holds a `HybridInverter`, so its transport-first `enable_pv_sell_to_grid` never runs. The base method is client-first *per instance* and reaches H179 b3 locally only on a **clientless** inverter (below) |
| `EG4OperatingModeSelect.async_select_option` | `select.py:266` | direct library call | `set_operating_mode` → `set_standby_mode` | Read the runtime class per §2.1 |

`verified-against-code` — call sites and guards at `9f6d6e2`; routing policies and the
class-resolution chain below at pylxpweb `204b95d`, as cited in §2.1 and in the note.

> **Why the working-mode row changed, twice.** A previous revision checked all seven
> `_WORKING_MODE_METHODS` in `base.py`, found them uniformly client-first, and concluded the branch
> could never write locally. A later revision found `HybridInverter` overriding one of the seven and
> flipped the row to "yes, for one mode". **Both were wrong**, because neither resolved which class
> the coordinator actually holds.
>
> **eg4 never holds a `HybridInverter`.** `grep -rn 'HybridInverter' custom_components/eg4_web_monitor/`
> returns **zero** hits. Entities reach the library through
> `coordinator.get_inverter_object()`, which serves `_inverter_cache: dict[str, BaseInverter]`
> (`coordinator.py:526`, `:990-992`), and every path that fills that cache builds a
> **`GenericInverter`**:
>
> | Cache-fill path | Site | Constructs |
> |---|---|---|
> | Cloud station load | `coordinator.py:979-984` → `station.all_inverters` | pylxpweb `station.py:1190` |
> | Transport-backed station device | pylxpweb `station.py:833` `_create_device_with_transport` | `station.py:862` (`MIDDevice` on the GridBOSS leg) |
> | LOCAL/HYBRID factories | `coordinator_local.py:900`/`:905`, `:1235`/`:1239` → `BaseInverter.from_modbus_transport` / `from_dongle_transport` | pylxpweb `base.py:558`; `from_dongle_transport` (`:587`) delegates at `:620` |
>
> In the library itself, `git grep 'HybridInverter('` at `204b95d` matches only the class statement
> (`hybrid.py:25`) and a **docstring example** (`:38`) — pylxpweb never instantiates it either. The
> override is dead code from this integration's point of view.
>
> **What that does and does not settle.** It removes the *cited* reason for a local write, but it
> does not restore the original "exactly one entity" conclusion, because the base method is
> client-first **per instance**, not per mode: `_set_pv_sell_to_grid` (`base.py:3462`) binds a cloud
> callable only `if self._client is not None`, and `_set_client_first_function_bit` (`:2289`) writes
> H179 b3 through `transport.write_named_parameters` whenever that callable is `None`. A
> transport-built inverter carries `client=None` (`base.py:558` passes a `placeholder_client`), so
> the clientless leg is a real local write on a real object.
>
> The branch guard is what makes it moot in practice. `elif self.coordinator.has_http_api() and
> methods:` is reached only when `param_name` is falsy, and for this param that happens **only**
> through the pylxpweb **version guard** (`switch.py:1479-1486`) on an install predating
> `0.9.36b6`. At the pinned `ab87902` the name resolves, so the entity takes the router branch
> (`_execute_local_with_fallback`) instead. Whether any live HYBRID state pairs a clientless cached
> inverter with that legacy-degraded branch is `asserted-unverified`, status **unresolved** — it
> needs a legacy install to exercise, and this page does not claim either answer.
>
> H179 b3 is `hardware-toggle-proven` in the keeper, so the mapping itself is not in doubt. The
> durable lesson survives all three revisions and is the one worth keeping: **resolve the runtime
> class before reading a routing policy — then confirm something constructs it, and check whether
> the policy branches on the instance rather than the class.** That is why §0 publishes blind spots
> instead of counts.

### 2.3 Deriving the callers

| Step | Check |
|---|---|
| 1 | `grep -n '_execute_switch_action' switch.py number.py select.py time.py base_entity.py` |
| 2 | Discard the definition, docstring mentions, and **`base_entity.py:1766`** — that call is the router's own cloud leg, not a direct entity call |
| 3 | `grep -rnE 'await (inverter\|device)\.[a-z_]+\(' number.py select.py switch.py time.py button.py update.py` — direct library calls. Discard reads (`refresh`) and docstring examples (`base_entity.py:1009`) |
| 4 | For each remaining call, read the **branch guard** — but do not stop there: a guard that forces a cloud client does not force a cloud *write* if the method is transport-first |
| 5 | For every method reached, **resolve the runtime class, then confirm something constructs it** — every path here builds `GenericInverter`, so `HybridInverter`'s override never runs (§2.2). Then read the policy on the class that *is* built, and check whether it branches on the **instance** (client attached or not), as `_set_client_first_function_bit` does |
| 6 | Cross the resulting registers against [`40-hardware/registers.md`](../40-hardware/registers.md) |

`verified-against-code` — run at `9f6d6e2` / pylxpweb `204b95d` to produce §2.2. Steps 3 and 5 exist
because their absence produced §0.3 **b** and **c**.

### 2.4 The H233 exposure this makes visible

Running §2.3 surfaces a write that a coordinator-primitive grep cannot see:

| Fact | Grade |
|---|---|
| Historical (pre-#569): in pure-LOCAL on an `EG4_OFFGRID` family, `EG4QuickChargeSwitch` attempted a **local H233 write** — `_prefers_cloud_control` requires a cloud client, so without one the transport-first `"enable_quick_charge"` method stayed in place | was `verified-against-code` at the pins this page carried before 2026-08-13; superseded |
| Historical (PR #569, merged 2026-08-13, "Fixes #558"): the switch **fails closed** — only a positively resolved non-off-grid family keeps the local H233 route; pure-LOCAL off-grid/unresolved entries get an unavailable switch and a forced service call raises before pylxpweb is reached | `verified-against-code` at `e9853eb` — `switch.py` → `_offgrid_without_cloud` / `is_positively_non_offgrid_family`; availability row in [`entities-identity-availability.md`](entities-identity-availability.md) |
| Historical (#570 audit review round 4, PR #600): with a cloud client, off-grid AND unresolved families go cloud-direct — `_prefers_cloud_control` is now `not is_positively_non_offgrid_family(...) and has_http_api()`, closing the unresolved-family local-first path that was unsafe on CCAA (silently accepted H233 write, unproven bit-0 semantics — no fallback fires on a silent ACK) | part of the PR #600 change set — `switch.py` → `_prefers_cloud_control` (pin in the front matter) |
| #745 limits standalone H234 writes to explicit LOCAL switch actions on a detected EG4_OFFGRID 6000XP with type 38, matching model, firmware `ccaa-1515` or `ccaa-1E1515` and an owner-issued WiFi dongle. Within one bus transaction, check live serial, type and local firmware and recheck attachment. Send one raw write (1–60 to start, 0 to stop). HYBRID retains cloud control. | `verified-against-code` at `4b05642`, `utils.py` → `uses_h234_quick_charge`, `switch.py` → `_set_quick_charge_locked`, `coordinator.py` → `write_quick_charge_dongle`. [Evidence and scope](../40-hardware/registers.md#h234-on-ccaa-firmware) |
| The duration and switch share a serial lock. CCAA edits only set the next preference because expiry or an external stop can intervene even with the lock. A lost acknowledgement does not trigger a second start. | `verified-against-code` at `4b05642`, `utils.py` → `quick_charge_transaction`, `number.py` → `QuickChargeDurationNumber`, `tests/test_ccaa_quick_charge.py` |
| The keeper's H233 off-grid access boundary is now lineage-scoped: CEAA rejection `firmware-proven`, CCAA address implemented but bit-0 semantics unproven | grades owned by [`40-hardware/registers.md`](../40-hardware/registers.md#h233-off-grid-access-boundary) — read them there |

**The durable lesson stands unchanged:** this write was invisible to a coordinator-primitive
grep, which is why §2's derivation exists. The scope gap itself was closed by #569, and the
evidence sweep that derived the full protected set is issue **#570**.

## 3. Coordinator write primitives

| Method | What it calls | Used for | Cite |
|---|---|---|---|
| `write_named_parameter(param, value, serial)` | `transport.write_named_parameters({p: v})` | The default local write | `coordinator.py:1664-1710` |
| `write_raw_parameter(address, value, serial)` | `transport.write_parameters({addr: val})` | Registers with **no name AND no cloud param** (e.g. reg 117) | `coordinator.py:1712-1750` |
| `write_register(register, value, serial)` | same call | Packed schedule registers (FC06) | `coordinator.py:1752-1794` |
| `_write_with_local_transport(...)` | shared shell | Validate the owner-issued capability, take its bus `transaction()` (§3.1), reconnect if needed, recheck the control target, write, translate errors to `HomeAssistantError` | `coordinator.py` → `_write_with_local_transport` (`verified-against-code` at `6689c0a`; the other rows keep the page pin) |
| `async_write_battery_control_mode` | two-bit reg-179 transaction under `control_transaction_lock` | Battery charge/discharge regime | `coordinator.py:1844-1943` |

All rows: `verified-against-code`.

`write_raw_parameter` and `write_register` are **acknowledged near-duplicates**; the code
explicitly says "do not merge them piecemeal" (`verified-against-code` — `coordinator.py:1768-1770`).

### 3.1 Two lock layers

| Lock | Scope | Why | Cite |
|---|---|---|---|
| **Logical transaction locks** | Module-level `asyncio.Lock`s in `_CONTROL_TRANSACTION_LOCKS`, keyed `(serial, control)` and handed out by `control_transaction_lock` | The bus serializes single operations but cannot stop another service call from interleaving between the calls of one multi-call control (a schedule's hour/minute writes, the battery regime's charge/discharge writes). The locks are module level because a config-entry reload must not hand out a fresh lock while the old coordinator's write still holds the previous one | `coordinator.py` → `_CONTROL_TRANSACTION_LOCKS`, `control_transaction_lock`, and the reload-safety comment in `EG4DataUpdateCoordinator.__init__` that names `_CONTROL_TRANSACTION_LOCKS` |
| **Endpoint bus owner** | One HA-scoped `EndpointBusRegistry` (`get_endpoint_bus_registry`, stored in `hass.data`, shared across config entries) keeps one `_EndpointBusOwner` per `physical_endpoint_key`. Inverter and GridBOSS capabilities from `create_capability` / `create_discovery_capability` sit behind it. The battery bridge does not (below) | Wire operations on one physical adapter must not interleave, whichever logical device or config entry issues them | `endpoint_bus.py` → `EndpointBusRegistry.create_capability`, `get_endpoint_bus_registry`, `physical_endpoint_key`, `_EndpointBusOwner` |

Both rows: `verified-against-code` at `6689c0a`. The claims below define the endpoint row's
semantics. Each is `verified-against-code` at `6689c0a`.

| Claim | Cite |
|---|---|
| **What takes a gate turn.** `_EndpointBusOwner.invoke`, `transaction` and `poll_transaction` call `_TaskReentrantGate.acquire`. `shutdown` acquires with `deadline=False`, or holds the gate through `hold_if_locked` when the capability's wire tasks are still in flight. Nothing else acquires: capability properties (`get_property` / `set_property`), `status`, the snapshot accessors, `begin_shutdown`, and `check_link` on a raw transport that lacks it (that returns `True` without a turn). A capability method takes a turn (or, through `shutdown`, a hold) exactly when it reaches one of those four owner methods | `endpoint_bus.py` → `_EndpointBusOwner.invoke` / `transaction` / `poll_transaction` / `shutdown`, `EndpointBusCapability.check_link` |
| **Three admission classes, set in `invoke`.** Write class (`priority=True`): a method in `_WRITE_OPERATIONS`, or a method in `_POLL_OPERATIONS` while `control_admission()` is active. Poll class (`poll=True`): a method in `_POLL_OPERATIONS` otherwise. Ordinary class (both `False`): every other method routed through `invoke`; at this pin that is `connect`, `disconnect`, `check_link` and the identity reads `read_device_type`, `read_firmware_version`, `read_parallel_config`, `read_serial_number`. The two sets are the code's; read them there rather than from this page. How the gate orders the classes is owned by [data-flow-by-mode.md](data-flow-by-mode.md) §3 | `endpoint_bus.py` → `_EndpointBusOwner.invoke`, `_POLL_OPERATIONS`, `_WRITE_OPERATIONS` |
| **Task reentrancy.** If the task that holds the gate acquires again, `acquire` only increments a depth counter, whatever class it asks for. A multi-call `transaction()` therefore cannot deadlock itself | `endpoint_bus.py` → `_TaskReentrantGate.acquire` / `release` |
| **`transaction()`** acquires with `priority=True`. `_write_with_local_transport` holds it across the reconnect check, the control-target recheck and the write. `write_quick_charge_dongle` takes `dongle.transaction()` directly, outside that shell | `endpoint_bus.py` → `_EndpointBusOwner.transaction`; `coordinator.py` → `_write_with_local_transport`, `write_quick_charge_dongle` |
| **`poll_transaction()`** hardcodes `acquire(poll=True)`. It never takes write priority, and `control_admission()` does not change it | `endpoint_bus.py` → `_EndpointBusOwner.poll_transaction` |
| **`control_admission()`** is a `@contextmanager` that sets the private `ContextVar` `_CONTROL_ADMISSION`. The only reader that changes admission is `invoke`, which promotes `_POLL_OPERATIONS` methods to the write class. Tasks created inside the block inherit the flag | `endpoint_bus.py` → `control_admission`, `_CONTROL_ADMISSION`, `_EndpointBusOwner.invoke` |
| **Deadlines.** Only a `deadline=True` acquire that has to queue is bounded. It raises `EndpointAdmissionError` at once if `MAX_ENDPOINT_WAITERS` (`64`) are already queued, otherwise after `ENDPOINT_ACQUIRE_TIMEOUT_SECONDS` (`10.0`). Each time a turn completes and releases the gate, each still-queued poll-class waiter's deadline is renewed, at most twice per waiter; a single turn that holds the gate past the deadline therefore still expires the waiters behind it. Write-class and ordinary-class waiters are never renewed. `shutdown`'s `deadline=False` acquire has no timeout and ignores the waiter cap | `endpoint_bus.py` → `MAX_ENDPOINT_WAITERS`, `ENDPOINT_ACQUIRE_TIMEOUT_SECONDS`, `_TaskReentrantGate.acquire` / `_release_if_idle` |
| **Exception: the battery bridge.** `battery_bus.py` → `BatteryBusCoordinator.__init__` and `_config_flow/battery.py` construct `BatteryModbusTransport` directly and run it outside any owner, serialized by `BatteryBusCoordinator._poll_lock` in steady state. They only call `EndpointBusRegistry.reserve_external_endpoint`, which keeps inverter and discovery owners off that endpoint (and refuses a reservation an owner already holds) | `battery_bus.py` → `BatteryBusCoordinator`; `_config_flow/battery.py`; `endpoint_bus.py` → `EndpointBusRegistry.reserve_external_endpoint` |

**Derived caller sets.** The lists below come from `git grep` over `custom_components/` at
`6689c0a`. **Blind spot:** no code guard limits these callers, so a new call site changes the
set without touching this page. Re-run the grep before relying on it.

| Grep at `6689c0a` | Production callers |
|---|---|
| `poll_transaction` | `clock_discipline.py` → `EndpointBusClockPort.read_words` (the #728 clock read) |
| `\.transaction()` | `coordinator.py` → `_write_with_local_transport`, `write_quick_charge_dongle`; `clock_discipline.py` → `EndpointBusClockPort.transaction`, a `pylxpweb.clock.ClockPort` hook for the later write phase. The class docstring says Phase 0 never runs it, and `write_words` refuses every write |
| `control_admission` | `coordinator_mixins.py` → `_refresh_device_parameters`, only when `control_readback=True`, around the awaited `_fetch_parameters`; `clock_discipline.py` → `_admitted`, a bare `with control_admission(): yield` adapter behind `EndpointBusClockPort.readback_admission`, which has **no production caller** (only `tests/test_clock_discipline.py` calls it) |
| `control_readback=True` | `coordinator_mixins.py` → `async_refresh_device_parameters`. Its own callers settle a control write. Some run inline after the write (entity verification in `base_entity.py`, `number.py`, `select.py`, `switch.py`, `time.py`; the schedule clear in `button.py`). One runs deferred: `coordinator.py` → `_schedule_seed_settle_recheck` → `_recheck_refresh`, a one-shot `async_call_later` timer after a disagreeing post-write read |

The endpoint row replaces an earlier one that described pylxpweb's `_op_lock` rebound to an
`EndpointOperationLock` in `transport_serialization.py`. #582 (`86428c0`) deleted that file
and the rebinding, so that row had cited a missing symbol at every pin since (#789).
pylxpweb's own per-transport locks still run beneath the gate on the wire.
[`20-pylxpweb/transports.md`](../20-pylxpweb/transports.md) owns them.

### 3.2 Routing convention

Entity and coordinator writes go through `coordinator.write_named_parameter` (local) and
`client.api.control.*` (cloud) — **not** through pylxpweb device methods, which need the inverter's
own transport plus reconnect handling.

| Claim | Grade |
|---|---|
| The code routes local writes through `coordinator.write_named_parameter` and cloud writes through `client.api.control.*` | `verified-against-code` — `coordinator.py` → `write_named_parameter`; the cloud legs in `switch.py`, `number.py`, `select.py`, `time.py` |
| The stated reason is that pylxpweb device methods need the inverter's own transport plus reconnect handling | `asserted-unverified` — `memory/battery-control-mode-soc-vs-voltage.md` |
| Whether calling `client.api.*` at all is permitted is **contested** | **C3** in [../60-history/open-contradictions.md](../60-history/open-contradictions.md#c3--never-use-clientapi-versus-the-current-write-routing-convention), status UNRESOLVED: an older internal design doc states the integration must *never* call `client.api.*` ("there are no exceptions") |

This page records what the code does and does not adjudicate C3.

## 4. Switch write envelope

Location: `base_entity.py:1440-1541`. Evidence: `verified-against-code`.

```
_begin_optimistic_write(value)          # snapshot pre-write cache state, publish optimistic
do_write()
  ├─ HomeAssistantError → clear optimistic, re-raise
  └─ other Exception    → clear optimistic, wrap in HomeAssistantError, raise
# ── write acknowledged: nothing below may raise a user-facing write failure ──
seed_param_key ⇒ _seed_cloud_written_parameter()      # BEFORE the refresh
refresh_phase: pre_delay_refresh? → sleep(api_delay=1.0) → do_refresh()
_settle_acknowledged_write(action, pre_write_state, refresh_phase | None)
  refresh ok    → _clear_optimistic()
  refresh fail  → _arm_retention()      (bounded, 300 s)
  refresh None  → deliberate skip (known-down cloud fallback, #485) → retain, log at DEBUG
```

| Detail | Evidence |
|---|---|
| The seed happens **before** the refresh, so the refresh can converge on the written value | `verified-against-code` — envelope ordering |
| Once the write is acknowledged, no later step may surface a write failure to the user | `verified-against-code` — `_settle_acknowledged_write` swallows refresh errors and logs them (`base_entity.py:918-931`) |
| `_execute_local_with_fallback` raises `ValueError` if only one of `cloud_enable_method` / `cloud_disable_method` is supplied — a one-sided call would silently write the wrong `FUNC_` key | `verified-against-code` — `base_entity.py:1713-1718` |
| It keeps the optimistic state across a local failure when a cloud retry follows (`clear_optimistic_on_error = not cloud_available`) | `verified-against-code` — `base_entity.py:1735` |

> **#485.** `_execute_local_with_fallback` originally lacked the link-down short-circuit its sibling
> helper already had, so switch writes attempted a local RMW on a known-down link. The general
> lesson: **when two helpers do "the same thing", diff them.**

### 4.1 Post-write refresh success is judged by data-object identity

```python
# base_entity.py:1422-1438
async def _refresh_coordinator_data(self) -> bool:
    data_before = self.coordinator.data
    await self.coordinator.async_refresh()
    return bool(self.coordinator.last_update_success) and (
        self.coordinator.data is not data_before
    )
```

| Why | Evidence |
|---|---|
| `last_update_success` **lies** during the coordinator's 3-strike tolerance window: the first two consecutive `UpdateFailed` cycles return the OLD `self.data` object unchanged **without** flipping the flag | `verified-against-code` — `base_entity.py:1423-1432` docstring; tolerance implemented at `coordinator.py:897-917` |
| A same-identity data object after the refresh is therefore treated as **failure** — every genuinely successful cycle builds a new dict | `verified-against-code` — `base_entity.py:1436-1438` |

**Never** substitute `last_update_success` for this check. That substitution is bug #362.

## 5. Optimistic state and retention

Location: `EG4OptimisticEntity`, `base_entity.py:741-961`. Evidence: `verified-against-code`.

### 5.1 The two exits

Retention ends at the **first** of:

| # | Exit | Condition | Cite |
|---|---|---|---|
| 1 | **Convergence** | A tick whose decoded cache value equals the written value **or** is anything other than the pre-write value | `base_entity.py:949` |
| 2 | **Expiry** | `RETAINED_OPTIMISTIC_TTL = 300 s`, logged as a WARNING | `base_entity.py:951-960` |

Exit 2 is the **silent-firmware-NAK escape**. Without it, a write the firmware quietly rejected
would display as applied forever.

### 5.2 The 300 s TTL coupling — change both or neither

| Constant | Location | Value |
|---|---|---|
| `RETAINED_OPTIMISTIC_TTL` | `base_entity.py:63` | `300.0` |
| `QUICK_CHARGE_OPTIMISTIC_TTL` | `switch.py:448` | `300` |

> These must stay **numerically equal**. After a quick-charge write-ok + refresh-fail, BOTH holds
> arm within the same call, and **nothing else couples them afterwards** — equal TTLs are the only
> thing keeping them expiring together. The code comment says it outright: *"Change both or
> neither."*
>
> Evidence: `verified-against-code` — `base_entity.py:58-63`.

### 5.3 The `_cache_state()` contract

| Requirement | Consequence if violated | Cite |
|---|---|---|
| **Side-effect-free** | A peek that mutates state corrupts convergence detection | `base_entity.py:825-834` |
| Must read **genuine device data**, masking the optimistic value **and every other held command** | Otherwise the peek echoes the command back, convergence fires immediately, and the TTL escape is defeated — the write looks confirmed when it was never applied | `base_entity.py:825-834`, `:1388-1408` |
| Quick charge overrides it to also mask `_pending_state` (#296) | The canonical example of "every other held command" | `base_entity.py:1388-1408` |

All rows: `verified-against-code`.

### 5.4 HYBRID verification after a link outage (#724)

Cloud edits can leave only raw values in the cache if verification is
skipped or all reads fail. For inverter writes through the fallback helper
with an attached transport and `local_values`, a down link at cloud dispatch
or acknowledgement queues one verification per serial after success. This
does not cover separate switch seeds or partial battery-mode writes outside
that path. Once local reads are possible, the normal attempt floor and
local backoff apply. A recovery-only attempt does not move the periodic
success stamp or requeue itself on failure. Recovery itself is not
confirmation. `verified-against-code` at `bb1de17`:
`utils.py` → `async_write_with_cloud_fallback`,
`coordinator_mixins.py` → `note_outage_parameter_write`, `_hourly_parameter_refresh`,
`tests/test_issue_724_link_down_cloud_params.py` → `TestRecoveryRearm`.

## 6. Per-platform write specifics

| Platform | Mechanism | Notes | Cite |
|---|---|---|---|
| **Number** | `optimistic_value_context()` publishes the optimistic value; the body sets `write.refresh_ok`; the exit either clears or arms retention | `_write_parameter` and `_write_voltage_register` both go through the shared router with `local_values=` seeding. `_refresh_related_entities()` returns a bool and **never raises** | `base_entity.py:984-1026`; `number.py:438-489`, `:491-536`, `:538-555` |
| **Voltage registers** | Local writes by **name**; cloud writes by **raw register address** | Asymmetric on purpose. **Exception ([#592](https://github.com/joyfulhouse/eg4_web_monitor/issues/592)):** the peak-shaving voltage rows H208/H219 do **not** use `_write_voltage_register` — their pylxpweb name carries a DIV_10 transport scaling, so they go through `_write_parameter` with plain volts and the cloud named writer (§10 #10) | `number.py:513-525`; `PeakShavingNumber.async_set_native_value` |
| **Time** | **Explicit** optimistic management — no `finally`-clearing context manager | Because a successful write with a failed refresh must **retain**. LOCAL/HYBRID on a positively resolved non-off-grid family write one packed FC06 register; off-grid/unresolved families are blocked fail-closed onto the cloud paths with the local-raw cache seeded under the register's alias keys (#570 r5/r6, PR #600 change set); CLOUD uses `write_time_parameter` (writeTime families) or separate `*_HOUR` + `*_MINUTE` writes | `base_entity.py:1109-1114`; `time.py` module docstring |
| **Select** | `EG4BaseSelect._cache_state()` masks the optimistic option **synchronously** | **Exception (#798):** `EG4PVInputModeSelect` writes H20 locally only over a WiFi dongle, only to models `utils.py` → `pv_input_mode_local_refusal` allows, and only after a same-lease read shows a known mode. A mode shown through `displayed_pv_input_mode` (LXP-LB-BR) doesn't count as known. EG4 off-grid inverters are refused on every route (#815). LOCAL/HYBRID have no cloud fallback. Other cloud-only entries read H20 from the portal, then send one write (`single_attempt=True`). Only a matching same-lease readback is success; anything else raises and is never retried | `base_entity.py:1220-1233` |
| **Switch** | Full envelope, §4 | | `base_entity.py:1440-1541` |

All rows: `verified-against-code`.

## 7. Error surfacing

The shared router normalizes `pylxpweb.exceptions.LuxpowerError` raised by the
cloud callback to `HomeAssistantError`, naming the action and preserving the
original exception as its cause. This applies to direct cloud writes and local
fallback. A rejected write does not seed the parameter cache; the number
entity's optimistic context clears the requested state on failure. Existing
HA exceptions and unrelated programming errors propagate unchanged.
`verified-against-code` at `ad79479`: `utils.py` ->
`async_write_with_cloud_fallback`, `base_entity.py` -> `optimistic_value_context`,
and `tests/test_number_entities.py` ->
`TestHybridCloudFallback.test_soc_cloud_rejection_is_actionable_and_rolls_back`.
This error contract does not establish the firmware constraint in [#668](https://github.com/joyfulhouse/eg4_web_monitor/issues/668).

| Exception | When | Cite |
|---|---|---|
| `HomeAssistantError` | The standard control-write failure. Raised by the router when no path exists, by `_write_with_local_transport` on translated transport errors, and by the switch envelope wrapping non-HA exceptions | `utils.py:268-270`, `coordinator.py:1594`, `base_entity.py:1497`, `number.py:169-173` |
| `HomeAssistantError` from `require_client()` | No cloud client **and** no local transport — "No local transport or cloud API available for parameter write." | `coordinator.py:1032-1046` |
| `ServiceValidationError` | **User-input validation only**: service handlers (`__init__.py:369-397`, `services.py`, `history_import.py`) and exactly one control precondition — Grid Peak Shaving power writes while the function is disabled | `number.py:1271` |
| Repairs issue | `flag_offgrid_control_suppression()` raises one issue per `(issue_key, serial)` **only if a matching entity was previously registered**, matching unique-ID suffixes with a serial-boundary guard | `utils.py:362-439` |

All rows: `verified-against-code`. Repairs detail: [diagnostics-repairs.md](diagnostics-repairs.md).

> `DATAFRAME_TIMEOUT` on a cloud write does **not** mean the relay is down. The same error appears
> for a parameter the server's write path cannot handle, and for a firmware NAK when the owning
> mode is disabled — Grid Peak Shaving writes are NAKed and the setpoint zeroed while PS mode is
> off. **Always verify with a read.** Evidence: the Grid Peak Shaving register behaviour is owned by
> [../40-hardware/registers.md](../40-hardware/registers.md) (#328) — read the grade there; the
> general error-taxonomy claim is `asserted-unverified`
> (`memory/live-write-window-findings.md`).

## 8. Firmware update entity

Section verified at integration `b966b0571fe21b1d21db5574e132a670ef15c355`
and pylxpweb `43ff0925617871d8eb4aaf92e32d1ce8d693d0e6`. See the
[operator steps](../../README.md#updating-parallel-inverters).

| Behavior | Evidence |
|---|---|
| The entity holds process-local serial and station locks across a chain. It publishes indeterminate progress and requests refresh on exit. | `verified-against-code` via `update.py` → `EG4FirmwareUpdateEntity._install`, `in_progress`, `update_percentage`. |
| A successful `warnParallel` stops the runner before the affected component. HA surfaces the pause as a service error. A ten-minute Repairs form accepts a single grid choice and risk acknowledgement once. | `verified-against-code` via pylxpweb `devices/_firmware_update_mixin.py` → `FirmwareUpdateMixin.run_firmware_update_to_completion` and `repairs.py` → `request_confirmation`, `ParallelFirmwareFlow.async_step_confirm`. |
| On confirmation the update entity starts a background task. Fresh cloud checks guard the offer, grid and status. The on-grid path uses cloud EPS controls and readback. A stored reminder survives interruption. Restart does not authorize writes. | `verified-against-code` via `update.py` → `_confirm` and `parallel_firmware.py` → `ParallelUpdate.run`, `_set_eps`, `check_interruption`. |

At `d5ce6bf`, `ParallelUpdate._ready` requires affirmative eligibility and
idle status. `_verify_mode` checks fresh cloud telemetry. `_restore_eps`
keeps a reminder after an ambiguous disable. An open Repairs form checks
its deadline and issue state again at submission (`verified-against-code`).

The tests in `tests/test_parallel_firmware.py` simulate the cloud. Backup
continuity, inverter restart and physical restoration remain
`asserted-unverified` (#762). Other apps and separate HA processes are
outside the locks.

## 9. Late control discovery

Location: `control_discovery.py` → `setup_control_entity_discovery`.
Evidence for this section: `verified-against-code`, re-verified 2026-10-13 at
mainline `b6644539588d189e4a2fc671b3730609555037e8` (including the platform route
signatures cited below). [PR #657](https://github.com/joyfulhouse/eg4_web_monitor/pull/657)
is change provenance; the immutable mainline commit is the verification target
for this section only. Other sections retain their existing pins.

| Mechanism | Detail / cited symbol in `control_discovery.py` |
|---|---|
| Capability signature per platform | Per-serial type / model / features plus a platform-specific `extra_signature`; fast-moving readings are excluded. `control_capability_signature` |
| Signature change | Rebuild candidates, mark known entities supported/unsupported, add only new unique IDs. `setup_control_entity_discovery` → `_rediscover_controls` |
| Legacy selection | With `migrate_model_prefix` and no stable entry, promote one same-config-entry, same-platform legacy suffix match to the model-free ID. Prefer enabled, then most recently created where HA recorded it; tied timestamps prefer an entity ID without a trailing numeric suffix, then lexical entity-ID order. `_migrate_model_prefixed_unique_ids` |
| Same-entry stable identity | Always keep the existing stable entry untouched. Remove its legacy entries unless they back loaded entities; no stable entry is removed, rewritten or replaced, regardless of metadata, references or legacy disabled state. `_migrate_model_prefixed_unique_ids` |
| Foreign stable identity | Preserve the local legacy entries and foreign stable entry, skip registration of that conflicted control even when there are no local legacy entries, and warn once per control during platform setup. `_migrate_model_prefixed_unique_ids`; `setup_control_entity_discovery` → `warned_conflicts` |
| Removal | Remove superseded legacy entries, except entries backing a loaded entity (a state without `restored`). Each removal logs a WARNING naming the entity ID and its legacy unique ID. `_migrate_model_prefixed_unique_ids`, `_backs_loaded_entity` |
| Listener ordering | Register before the first discovery call so capability convergence occurs in the same tick as entity updates. `setup_control_entity_discovery` |

Historical motivation: two model-prefixed entries were skipped as ambiguous and a third
entity appeared beside them (`asserted-unverified` —
[issue #656](https://github.com/joyfulhouse/eg4_web_monitor/issues/656)).

Platform route signatures: `number.py` → `_number_route_signature`,
`switch.py` → `_switch_route_signature` (`verified-against-code` against the section's verification target).

`_control_discovery_supported` feeds into availability — see
[entities-identity-availability.md](entities-identity-availability.md) §2.

## 10. Write-path landmines

| # | Rule | Evidence |
|---|---|---|
| 1 | **A guessed register bit is worse than no local write.** A wrong-but-writable bit is firmware-ACKed: no exception, no cloud fallback, no log above DEBUG — and readback cannot catch it, because writing a bit sets that bit and reads back true whether or not the feature moved. **Gating is the only mitigation** for an unproven bit mapping | The falsification case is **S2** in [../60-history/superseded-claims.md](../60-history/superseded-claims.md); read the grade there. The consequence for write routing is `inferred` from it |
| 2 | `FUNC_SMART_LOAD_ENABLE` has **no pinned bit** (179 bit 13 is a placeholder) → Smart Load stays cloud-only. `FUNC_ON_GRID_ALWAYS_ON` is **pinned** at H179 b15 (`hardware-toggle-proven` 2026-08-12 on FlexBOSS21 SYNTH00003 — portal toggle flipped local raw 0x1048→0x9048, XOR exactly 0x8000, clean restore verified cloud+local; see [registers.md](../40-hardware/registers.md) H179 safe bit map for the scope and the `app-write-path-proven` lineage that carries the family-wide extension) and is writable locally on the shipped pylxpweb floor (≥0.9.39b11 carries the mapping) | `verified-against-code` — Smart Load gate `switch.py` setup; Grid Always On `_WORKING_MODE_PARAMETERS` + `_local_params_can_carry()`; GH #559 |
| 3 | `_local_params_can_carry()` probes pylxpweb's `REGISTER_TO_PARAM_KEYS` and doubles as a **version guard**: a param absent from that map can never appear in a local-raw cache, so the switch would report a permanent lying OFF | `verified-against-code` — `switch.py:144-159`, used at `:352-360` |
| 4 | `params_are_local_raw()` must **not** treat the deprecated global-transport fallback as raw. Legacy flat HYBRID entries populate the cache from the cloud (already scaled); treating them as raw shows 12 kW as 1.2 | `verified-against-code` — `coordinator.py:1079-1108` |
| 4a | **An attached transport does not make the cache raw** ([#724](https://github.com/joyfulhouse/eg4_web_monitor/issues/724)). While the link is down, pylxpweb can refill parameters from the cloud. Decode the affected fields by representation (cloud strings vs local ints), not by link timing. Type does not establish freshness: b16's `BaseInverter.parameter_freshness` lets targeted and hourly reads drop superseded aliases and track schedule and Start Discharge Power seeds by register. HYBRID fetches serialize generation capture with the fetch per inverter; a failed queued read cannot confirm its predecessor's values. If metadata is invalidated, an existing register seed overlays each readable representation (both if both exist), deferring only if neither is readable. New writes without metadata still use per-name seeds; a name shared by two windows can collide. A cloud JSON number rather than a string could decode as raw. | `verified-against-code` in [PR #737](https://github.com/joyfulhouse/eg4_web_monitor/pull/737): `coordinator_mixins.py` → `_refresh_device_parameters`, `coordinator.py` → `_write_setting_seed`, `time.py` → `decode_schedule_boundary`, `tests/test_issue_724_link_down_cloud_params.py`; cloud types `portal-correlated` from pylxpweb `docs/inverters/*.json` |
| 5 | Voltage scaling is **magnitude-normalised**, not blindly ÷10 — local is decivolts, cloud is already-scaled volts | `verified-against-code` — `number.py` → the voltage normalisation helper. See [data-semantics.md](data-semantics.md#3-value-scaling-cloud-vs-local-divergence) |
| 6 | Cloud-only param stores must **never** be seeded into the parameter cache: with a local transport attached, pylxpweb rebuilds `inverter.parameters` from register reads and wipes anything cloud-seeded. Hence the separate `CloudParamStoreSpec` stores with write-seed registries living **outside** `self.data` | `verified-against-code` — `coordinator_mixins.py:303-337`, `coordinator.py:1273-1347` |
| 7 | **Per-field** seed timestamps: a later write to one store key must not renew an older key's seed, or an in-flight read of a legitimate portal change gets clobbered | `verified-against-code` — `coordinator.py:1304-1310` |
| 8 | A seed may only be superseded when a read **observes a concrete value for that field** (`seed.at <= now AND observed[field] is not None`) — not merely because a read started. Otherwise a partial range-read returning `None` clears the seed and reverts a just-written state | `verified-against-code` — seed supersede logic, `coordinator.py:1273-1347` |
| 9 | Only a **delta test** (write → readback → restore) demonstrates that a write path carries values at all. A no-op write proves format acceptance, not targeting. pylxpweb's cloud `write_parameters({reg: raw})` form-encoded a dict that aiohttp serialised as `data=<key>&data=<key>`, dropping every value while looking successful | Split by what the pin can actually show. The **fix is present**: the named cloud write applies the canonical `ScaleFactor` — `verified-against-code` at pylxpweb `204b95d`, `endpoints/control.py` → `write_parameters` (`:282`, scaling at `:420-431`). The **historical form-encoding defect is not verifiable from a tree in which it is fixed** — `asserted-unverified` (`memory/cloud-raw-register-write-broken.md`), as is "broken since inception". The delta test is `verified-against-code` for the **code path** only; what the write did **physically** stays `asserted-unverified`, because a readback confirms storage and transport |
| 10 | **A DIV_10-scaled pylxpweb name must be written in engineering units on BOTH paths.** For `_12K_HOLD_GRID_PEAK_SHAVING_{POWER_2,VOLT,VOLT_2}` the transport's named read divides the raw register by 10 and its named write multiplies back (`LOCAL_PARAM_SCALE_DIV10`), so an entity that pre-scales (decivolts via `_write_voltage_register`, or `int(value)` from `_write_parameter`'s default) lands raw ×100 (52.0 V → 5200) or truncates (4.5 kW → 4). The cloud readback for these rows must compare as floats within half a step — the int-truncating comparison reads 4 for a 4.5 write and fails a write that landed | `verified-against-code` — pylxpweb `c78ab7e` `transports/protocol.py` read scaling and `write_named_parameters`; eg4 `PeakShavingNumber` + `_write_cloud_named_parameter` (`_FLOAT_READBACK_TOLERANCE`), [#592](https://github.com/joyfulhouse/eg4_web_monitor/issues/592) change set; tests `TestPeakShavingLocalWrites` / `TestPeakShavingCloudWrites` |

### AC charge power on off-grid models (#817)

`number.py` -> `ACChargePowerNumber` shows kilowatts on every family, and stops at 10 kW unless the
model is known not to be off-grid (`verified-against-code` at `08913e8`). On the 12000XP and 6000XP
the register is probably a percentage, so the number shown there may be wrong. Off-grid writes go
through the portal only, and pylxpweb `set_ac_charge_power` sends the number as typed. If the setting
is a percentage, "5 kW" probably sets 5 % (not tested; it depends on how the portal stores it). With a
local read, a raw 50 is shown as 5 kW. Cloud-only, a portal value above 10 is outside the control's
range, so it shows no value. The unit's evidence is in the
[register keeper](../40-hardware/registers.md#units-that-differ-between-families). Don't change the
control before [#817](https://github.com/joyfulhouse/eg4_web_monitor/issues/817) has an answer from an owner.

### AC charge rejection guidance (#668)

`number.py` -> `ACChargeSOCLimitNumber.async_set_native_value` adds a vendor-app
start/stop-setting hint only when the router's `HomeAssistantError` has a
`LuxpowerAPIError` cause containing `REMOTE_SET_ERROR`. It preserves that direct
cause and the router's message, and runs after optimistic rollback. Connection
failures retain their existing error. The tests in
`tests/test_number_entities.py` -> `TestHybridCloudFallback` lock this software
contract (`verified-against-code` at `57788e681b2050a70c6ecdbc43232137aac7ea5f`). This extends
#673's error normalization without reimplementing it. No setting is automatically
changed, and neither a start/stop inequality nor a new write route is introduced.
Hardware interpretation and the missing LXP start exposure are owned by the
[register keeper](../40-hardware/registers.md#lxp-lb-eu-12k-ac-charge-evidence-668).
