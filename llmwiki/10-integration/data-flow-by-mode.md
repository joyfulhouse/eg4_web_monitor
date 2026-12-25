---
type: Reference
title: "Data flow by connection mode"
description: "HTTP / LOCAL / HYBRID end to end, and why HYBRID is not a third code path."
canonical-for:
  - HTTP / LOCAL / HYBRID data flow end to end
  - the fact that HYBRID is not a third code path
  - poll intervals, throttles, cache TTLs
  - LOCAL static first-refresh phase
  - combined local input read and its raw-snapshot completeness rule
  - local endpoint bus admission order across gate classes (#738)
sources:
  - resource: custom_components/eg4_web_monitor/endpoint_bus.py
  - resource: tests/test_endpoint_bus_owner.py
  - resource: tests/test_coordinator_local.py
  - resource: custom_components/eg4_web_monitor/coordinator_http.py
  - resource: custom_components/eg4_web_monitor/coordinator_local.py
  - resource: custom_components/eg4_web_monitor/coordinator.py
  - resource: custom_components/eg4_web_monitor/coordinator_mixins.py
  - resource: custom_components/eg4_web_monitor/cloud_requests.py
  - resource: joyfulhouse/pylxpweb/src/pylxpweb/devices/inverters/base.py
  - resource: joyfulhouse/pylxpweb/src/pylxpweb/transports/_modbus_base.py
  - resource: joyfulhouse/pylxpweb/src/pylxpweb/transports/_register_data.py
  - resource: custom_components/eg4_web_monitor/const/config_keys.py
  - resource: memory/architecture-patterns.md
  - resource: memory/feedback_eg4-data-model-and-sensor-noise.md
  - resource: memory/consumption-energy-sources.md
  - resource: eg4_web_monitor issues #83, #233, #653, #734, #738, #765
  - resource: tests/test_issue_765_missing_parameter_block.py
  - resource: tests/test_local_startup_snapshot.py
  - resource: tests/test_hybrid_startup_registry.py
  - resource: tests/test_issue_790_dongle_reset_recovery.py
  - resource: tests/test_issue_794_status_read_after_failed_poll.py
  - resource: tests/test_endpoint_raw_snapshot.py
  - resource: eg4_web_monitor issue #790 (discussion #746)
verified-against:
  eg4_web_monitor: 9f6d6e2
  # This pylxpweb pin backs the control readback admission note (#738); the #765
# notes below cite their own pylxpweb tag.
  pylxpweb: fe501a3
# LOCAL static-phase claims below rechecked at f352c23; other sections retain this pin.
# HYBRID registry-key startup seeding rechecked at f6abc8c.
# Automatic parameter-read backoff row and its 6.0 relationship verified 2026-12-08 in the PR #736 change set (base 91cf5dab536fdc8be9e8fcb48c9ef7ed567e1d62; change provenance: https://github.com/joyfulhouse/eg4_web_monitor/pull/736).
# Endpoint admission only: #738 change set on base 48bb861.
# LOCAL endpoint grouping only: #738 follow-up on base a2c8ea6.
# Control readback admission only: #738 readback change set on base cca5e00.
# Serial-bus sequential-refresh note in section 3.2, and the section 3 admission paragraph's
# pointer to controls-and-writes section 3.1, only: re-verified at 6689c0a on 2026-12-18 (#789),
# rechecked unchanged against fa8b644.
# Static secondary battery-bank exception: #741 change set, tests/test_local_startup_snapshot.py.
# Incomplete-block targeted retry row, and the #765 note in the automatic
# parameter-read backoff row, only: #765 change set (PR #777) on base e8be518,
# with the library read routing they rely on checked at pylxpweb v0.10.0b22 (767a08b).
# Combined local input read (#790) only: change set on base 6689c0a, with the
# library behaviour it relies on checked at pylxpweb v0.10.0b23 (9a760c5).
# Quick-charge status after a failed read (#794) only: change set on base cb581df2,
# with pylxpweb v0.10.0.
last-verified: 2026-12-24
see-also:
  - ../00-orientation/repo-map.md
  - ../40-hardware/registers.md
  - ../60-history/open-contradictions.md
---

# Data flow by connection mode

Line numbers pinned to `9f6d6e2`; symbol names are the durable anchor.

## 0. Read this first: HYBRID is not a third code path

| Claim | Evidence |
|---|---|
| `_async_update_hybrid_data` **calls `_async_update_http_data`** and then overrides `data["connection_type"] = CONNECTION_TYPE_HYBRID` | `verified-against-code` — `coordinator_http.py:342-418` (the delegation is at `:366-369`) |
| Local transports are attached to the pylxpweb `Station` | `verified-against-code` — `_attach_local_transports_to_station`, `coordinator_local.py:2545` |
| Once attached, **pylxpweb** routes runtime/energy locally and battery data via the cloud | This is library behaviour, not this repo's; the attach call above does not evidence it. Owned by [../20-pylxpweb/transports.md](../20-pylxpweb/transports.md), which pins pylxpweb — take the grade there |
| HYBRID therefore inherits every HTTP-path behavior — station refresh, endpoint serialization, battery carry-forward, error taxonomy — unless it explicitly overrides it | `verified-against-code` — `coordinator_http.py:342-418` |
| HYBRID lives in `coordinator_http.py`, **not** in `coordinator_local.py` | `verified-against-code` — file location |

**Consequences an agent must internalize:**

1. A bug reported "only in HYBRID" is usually an HTTP-path bug plus a local-overlay interaction —
   read `_async_update_http_data` first.
2. A fix applied to the LOCAL path does **not** reach HYBRID. This is the shape of the HYBRID
   GridBOSS energy-divergence bug: the CT overlay was fixed in LOCAL and missed in HTTP
   (`asserted-unverified` — `memory/architecture-patterns.md`; the general rule below is what
   matters, not the specific incident).
3. **When fixing anything mode-specific, grep for the sibling path.** Parallel-group construction
   exists in three places (`coordinator_http`, `coordinator_local` static, `coordinator_local`
   runtime), and `apply_gridboss_overlay()` is shared but called from three unrelated lifecycle
   points (`inferred` from the module inventory; treat as a search obligation, not a fact).

## 1. Mode derivation

| has_cloud | has_local | `connection_type` |
|---|---|---|
| yes | yes | `hybrid` |
| yes | no | `http` |
| no | yes/no | `local` |

Evidence: `verified-against-code` — `_config_flow/__init__.py:113-120`. `_has_cloud = bool(username
and plant_id)`; `_has_local = bool(local_transports)` (`:189-197`).

The mode is **never** selected by the user. It is recomputed whenever the entry is built or updated.

## 2. HTTP / cloud mode

Entry point: `_async_update_http_data` (`coordinator_http.py:420-596`). Evidence throughout:
`verified-against-code`.

| Phase | Behavior | Cite |
|---|---|---|
| First cycle | `Station.load(client, int(plant_id))` → `station.refresh_all_data()` → `_rebuild_inverter_cache()` → `_align_client_cache_with_http_interval()` | `:459-472` |
| Later cycles | `_refresh_station_devices()` | `:197-340` |
| Client cache alignment | TTLs for `battery_info`, `midbox_runtime`, `quick_charge_status`, `inverter_runtime`, `inverter_energy`, `parameter_read` are set to the HTTP polling interval | `:114-133` |
| DST | Portal DST sync near the top of the hour, when enabled | `:526-527`, `coordinator_mixins.py:4544-4562` |
| Publish | `_process_station_data()` builds the published dict | `:724` |
| Errors | → `ConfigEntryAuthFailed` / `UpdateFailed`, each flipping `_last_available_state` once with a WARNING (Silver-tier logging requirement) | `:554-596` |
| Labels | `connection_type = "http"`; per-device `connection_transport = "Cloud"` | `:531-539` |

`Station.id` is an **int** in production — string/int confusion here caused the multi-station
onboarding bug #275 (`verified-against-code` — noted in `tests/conftest.py:347-380` docstring).

## 3. LOCAL mode

Entry point: `_async_update_local_data` (`coordinator_local.py:1946-2221`). Evidence throughout:
`verified-against-code`.

**Local bus admission (#738).** `verified-against-code` in the
[#738](https://github.com/joyfulhouse/eg4_web_monitor/issues/738) change set:
`endpoint_bus.py` → `_TaskReentrantGate` alternates waiting poll operations
with direct writes and control transactions, keeping other operations as
ordering barriers. The deadline and renewal rules per class are owned by
[controls-and-writes.md](controls-and-writes.md) §3.1. This bounds queueing,
not time on the wire.
`tests/test_endpoint_bus_owner.py` exercises cancellation at handoff and
write priority during a poll. No live latency improvement is inferred.

**Combined local input read (#790).** `verified-against-code` in the #790
change set on `6689c0a` (v3.5.2-beta.7), with the library behaviour checked at
pylxpweb v0.10.0b23 (`9a760c5`). pylxpweb `BaseInverter.refresh()`
(`devices/inverters/base.py`) takes the combined path only when
`getattr(transport, "read_all_input_data", None)` is set and runtime is due;
otherwise it gathers `_fetch_runtime`, `_fetch_energy` and `_fetch_battery` as
three tracked reads, and `BaseDevice._record_transport_read_failure` counts each
failed read toward `TRANSPORT_LINK_DOWN_THRESHOLD` (3). From #582 until #790,
`EndpointBusCapability` did not expose the method, so every local inverter took
the fan-out. The three reads queue on the gate above, and a sibling that misses
its admission deadline raises `EndpointAdmissionError` without touching the
wire. That error is still a failed read. Two consequences:

- One stalled runtime read plus two admission failures trip link-down in a
  single cycle.
- When the runtime read alone outlasts `ENDPOINT_ACQUIRE_TIMEOUT_SECONDS`
  (10 s), so on a slow dongle, the queued energy and battery reads fail in the
  queue on every cycle in which all three caches are due. The stale bank hides
  that until link-down's `_on_transport_link_down` clears `_transport_battery`;
  after that the bank never repopulates, while runtime keeps recovering.

*Method.* Both were reproduced offline, never on hardware. A loopback fake
dongle drove the real coordinator, capability and `DongleTransport` under the
pytest `hass` fixture, on eg4 v3.5.1 with pylxpweb v0.10.0b15 and on
`3b02f63` with v0.10.0b23. The fake reset every client socket while idle, then
for 40 s refused connects, accepted and stayed mute, or accepted and reset;
optional per-frame latency modelled a slow dongle, and a short cache TTL forced
all three cache clocks due. Only "mute" reproduced link-down in one cycle. Under
"refuse" and "reset" pylxpweb's `read_battery` swallowed its connect error and
returned None, which counts as a successful read, so the counter peaked at 2 and
that dongle stayed "available" on stale data. The starved bank reproduced with
1.5 s per frame (runtime read 16 s) and all caches due. v3.5.0 with pylxpweb
0.9.40 under "mute" stayed at one failure per cycle. The harness is
`tests/manual_dongle_reset_repro_790.py.skip` in PR #792 commit `d503011`. It is
not collected by pytest, and it was removed from the PR before merge, so it never
reached main.

*Fix.* `EndpointBusCapability.read_all_input_data` forwards the raw transport's
combined read as one poll-class gate turn (`_POLL_OPERATIONS`). Support is
decided once, from the raw transport, when `_EndpointBusOwner.add()` issues the
capability, so the two lookups pylxpweb makes per refresh always agree, and a
closed capability fails through `invoke()` as one failed read. One tracked read
per cycle is what the raw transports gave before #582. A dead link, including a
dongle that refuses connections, trips after three failed cycles, as in 3.5.0.
Tests: `tests/test_issue_790_dongle_reset_recovery.py`.

*Raw snapshot completeness.* A refresh publishes a complete frame only if every
invoked read contributed observations (#583). The combined read emits on its
degraded path too: pylxpweb `_register_data.read_all_input_data` treats a failed
or short `bms_data` group (input 80-112) as non-fatal, notifies the other groups
and returns a None battery. A combined invocation is therefore complete only if
its observed INPUT segments cover 80-112 (`_covers_bms_data`). Every bms-ok path
reads that span: the plain plan sets `bms_ok` only after a full-length read, and
in a coalesced plan a failed or short block raises `_CoalescedReadFallback` and
re-reads plain. Battery-less units read it too, so they keep publishing. Tests:
`tests/test_endpoint_raw_snapshot.py` → `test_combined_read_without_bms_data_is_suppressed`,
`test_battery_less_combined_read_publishes`.

*Trade-off: one longer gate turn.* The combined read holds the gate across every
input group, including in-read timeouts that it treats as non-fatal. A healthy
read is about 10 frames (8 input groups, plus the battery header and the
120-register battery block when batteries are present) with 7 inter-group
sleeps. On a dongle (0.5 s sleep) that is about 6.5-9.5 s at 0.3-0.6 s per
frame; on Modbus TCP (0.05 s sleep) about 0.5-1.5 s at 20-100 ms per frame. Both
are `inferred` from those constants; the per-frame times are not measured. The
fake measured 8.3-9.7 s at 0.4 s per frame, and `const/config_keys.py` states
"WiFi dongle reads take ~8-10s" (`asserted-unverified`). A write or a
control-readback read waits with a fixed 10 s deadline and no renewal, so on a
slow or degraded dongle it can now miss admission behind one combined read where
the fan-out let it in between reads. `refresh(include_parameters=True)` gathers
the combined read beside `_fetch_parameters`, so those parameter reads queue
behind it too. A queued poll's deadline is renewed only when another turn
completes and releases the gate (at most twice), so one combined read that holds
the gate past 10 s still expires a parameter read queued behind it, with no
renewal (`endpoint_bus.py` → `_TaskReentrantGate._release_if_idle`). None of this
was observed in the field.

*Quick-charge status after a failed read (#794).* `verified-against-code` in the
#794 change set on `cb581df2`, with pylxpweb v0.10.0. `_fetch_quick_charge_status`
runs right after the poll read, so on a mute dongle its H233/H234 read waited out
a second response timeout. It is now skipped while
`coordinator_mixins.py` → `last_local_read_failed` is true: the newest tracked
read failed, or the link is down. The previous status is carried forward and the
30 s throttle isn't stamped, so the next good poll reads at once. A status read
that goes to the cloud still runs; only its local H234 mirror is skipped, and the
Duration number then shows the start preference. Tested with a simulated
transport only: `tests/test_issue_794_status_read_after_failed_poll.py`.

*Combined-path deltas from the fan-out* (pylxpweb v0.10.0b23, all
`verified-against-code`; the first two match 3.5.0, which used the same path):

- `_fetch_combined_input_data` never stamps `_battery_read_attempt_time`. A
  battery-less unit's battery cache therefore always looks due, and a refresh
  that runs before the runtime TTL expires, such as the deferred parameter load,
  issues an extra `read_battery`.
- With `validate_data`, corrupt energy discards the whole combined read,
  runtime and battery included.
- A non-fatal `bms_data` failure installs runtime with every input 80-112 field
  None instead of keeping the cached runtime. That cycle, `battery_current`
  (reg 98) and `bt_temperature` (reg 108) read unknown, and `fault_code` /
  `warning_code` lose their BMS fallback (a BMS-only fault reads 0). The fan-out
  failed the whole runtime read instead, counting a failure and keeping the
  cached values.

Known blind spots. That the reporter's dongle accepts TCP and then stays mute
after its reset is `inferred` from the reported log (a socket error, then
link-down, with no connect failures between). Field phase-lock of the three cache
clocks is `inferred`. The admission gate is unchanged, so other concurrent poll
operations can still raise `EndpointAdmissionError`.

**Control readback admission (#738).** `verified-against-code` in the #738
readback change set on `cca5e00`. A local `number.set_value` call does not
return when the write is acknowledged. It returns after the post-write
parameter readback, `async_refresh_device_parameters` → pylxpweb
`devices/inverters/base.py` → `_fetch_parameters`: two 125-register
`read_named_parameters` reads. `transports/_register_data.py` →
`read_parameters` sends each as 4 holding frames. Those reads used to enter the gate as polls, so they
queued behind every waiting background read. Now
`_refresh_device_parameters(control_readback=True)` wraps only that awaited
read in `endpoint_bus.control_admission()`. It alternates with polls like a
write does, keeps the fixed deadline and never preempts in-flight work.
Publication and any refresh it schedules run outside the scope.
The routine poll stays in the poll class. So do the Refresh button and switches that settle
through a full coordinator refresh (`_refresh_coordinator_data`). Tests:
`tests/test_endpoint_bus_owner.py` →
`test_control_readback_alternates_with_poll_backlog`,
`test_control_admission_is_scoped_and_leaves_polls_renewable`;
`tests/test_coordinator_local.py` →
`test_control_readback_promotes_only_the_parameter_read`.
Known blind spots. Each mechanic is `verified-against-code` at the pins
above. Its latency effect on hardware is unmeasured; #738 is open for field
timing.

- A readback that arrives during a background parameter fetch still waits on
  pylxpweb's per-inverter lock. The gate cannot see it:
  `devices/inverters/base.py` → `_fetch_parameters` holds
  `_parameters_cache_lock`.
- A stalled frame still holds the endpoint until the transport gives up:
  `endpoint_bus.py` → `_TaskReentrantGate.hold_for_wire_task`, and
  `transports/_modbus_base.py` → `_read_registers` retries.
- An admitted operation finishes all its frames before a write can enter:
  the gate admits per capability call, and `transports/_modbus_base.py` →
  `_op_guard` holds the operation lock across the frames.

### 3.1 The static first refresh — zero Modbus reads, by design

| Fact | Evidence |
|---|---|
| On the first refresh only, `_build_static_local_data()` seeds placeholders from `ALL_INVERTER_SENSOR_KEYS` or `GRIDBOSS_STATIC_ENTITY_KEYS`, with **zero Modbus reads**. For configured secondary role 2 (not three-phase master role 3), subtract `BATTERY_BANK_CORE_KEYS`: the first real bank data triggers late registration before individual batteries. This does not delete registered devices or assume a secondary has no bank. | `verified-against-code` — [#741](https://github.com/joyfulhouse/eg4_web_monitor/issues/741) change set: `coordinator_local.py` → `_build_static_local_data`, `sensor.py` → `_async_discover_battery_bank_sensors`, `tests/test_local_startup_snapshot.py` |
| Purpose: entities get created inside HA's setup timeout | `verified-against-code` — comment at `:1969-1971` |
| The phase is one-shot, gated by `_local_static_phase_done` | `verified-against-code` — `coordinator_local.py:1971` |
| It schedules an immediate follow-up `async_request_refresh()` as a tracked background task; Phase 2 populates real data | `verified-against-code` — `coordinator_local.py:1978-1985` |
| Features on this path come from `_features_from_family()` — without it, BOTH split-phase and three-phase sensors get created | `verified-against-code` — `coordinator_mappings.py:1935` |

**Startup states (#653).** `verified-against-code` at `f352c23`:
`_async_update_local_data` schedules `async_request_refresh`, but HA's first-refresh
debouncer can defer the real read until after platform forwarding. Measurement
entities therefore initially publish `unknown`. This is deliberate: setup stays
independent of a stalled gateway. `tests/test_local_startup_snapshot.py` exercises
HA's real first-refresh and sensor forwarding, including a never-completing read.
HYBRID transport-only discovery is a separate delay described on #653.
At `f6abc8c`, `sensor.py` -> `_seed_registered_hybrid_sensor_keys` seeds missing
keys with `None` before entity creation for previously registered inverter and
battery-bank sensors belonging to this entry. The inverter must still have a
configured local transport; inverter keys pass the current feature filter.
Live values are preserved. The ordinary setup and late-discovery key tracking
then create each entity once. Grade: `verified-against-code`, with real HA
first-refresh/platform tests covering delayed and never-completing subsequent
reads. This restores existing entity presence without waiting on a gateway;
it does not accelerate the first poll or create never-observed transport keys.

**Why the phase exists.**

| Claim | Grade |
|---|---|
| Multiple devices on one Modbus gateway produced enough sequential reads on first setup to exceed Home Assistant's config-entry setup timeout; the resulting `CancelledError` left the connection dirty (issue #83) | `asserted-unverified` — `memory/architecture-patterns.md` and issue #83. The exact read count and the exact timeout are not re-derived here |
| The static phase exists specifically so entity creation completes inside that timeout | `verified-against-code` — `coordinator_local.py` → `_async_update_local_data`, the static-phase comment |
| The steady-state per-inverter read budget is on the order of two dozen Modbus transactions per refresh (input reads including one atomic battery block, holding parameters, coordinator reads) | `asserted-unverified` — `memory/architecture-patterns.md`; not re-counted at `9f6d6e2`. Treat the magnitude, not the number, as the knowledge |

> Do **not** "optimize" the static phase away by making the first refresh read registers. That is
> the exact regression #83 documents.

### 3.2 Phase 2+ steady state

| Step | Behavior | Cite |
|---|---|---|
| Pre-populate | `processed` is seeded from `self.data` so interval-skipped transports retain values | `:1998-2002` |
| Poll decisions | Per-gate poll decisions computed **once per tick** | `:2013-2024` |
| Parameters | Inclusion/retry decided for the whole cycle | `:2029-2051` |
| Grouping | Within one LOCAL entry, groups poll concurrently and members sequentially. Poll grouping and the bus registry use the same key: trimmed, case-folded network host plus port, or trimmed case-sensitive serial path. Unit IDs do not split groups. This does not resolve DNS aliases. | `verified-against-code` in the #738 follow-up: `coordinator_local.py` → `_async_update_local_data`, `endpoint_bus.py` → `physical_endpoint_key`, `tests/test_coordinator_local.py` → `test_poll_groups_match_endpoint_owners` |
| Link state | `_sync_transport_link_state(processed)` marks link-down devices with `error` and syncs Repairs **before** the all-failed check | `:2120` |
| All failed | Error-mark carried-forward parallel groups, then raise `UpdateFailed` | `:2139-2140` |
| Parameter bookkeeping | A due cycle stamps the hourly throttle **regardless of per-device outcome**, and queues any inverter that did not complete into `_param_retry_pending` | `:2174-2202` |
| Deferred load | After the first successful refresh, a background `_deferred_local_parameter_load()` loads parameters + feature detection, so controls appear on a later cycle | `:2208-2219` |

> **Serial-bus devices must refresh sequentially.** Concurrent frames on one RS485 adapter
> interleave and corrupt (#233). Two mechanisms enforce this. The bus owner for the adapter
> admits one capability operation at a time, and the poll grouping refreshes that adapter's
> devices one after another. Both key a serial endpoint by its path, which avoids the bogus
> `":0"` endpoint collapse (`verified-against-code` at `6689c0a` — `endpoint_bus.py` →
> `physical_endpoint_key`, `_TaskReentrantGate`, `_EndpointBusOwner.invoke`;
> `coordinator_local.py` → `_async_update_local_data` groups LOCAL configs by
> `physical_endpoint_key()`; `coordinator_http.py` → `_refresh_station_devices` groups
> HYBRID devices by bus `owner_identity`).

## 4. HYBRID mode

Entry point: `_async_update_hybrid_data` (`coordinator_http.py:342-418`). Evidence throughout:
`verified-against-code`.

| Concern | Behavior | Cite |
|---|---|---|
| Core | Delegates to `_async_update_http_data(include_mid_refresh=include_mid)`, then relabels | `:366-369` |
| MID/GridBOSS gating | `_should_poll_hybrid_local()` gates MID refresh on the **dongle** interval, evaluating every gate **eagerly** so all monotonic stamps advance | `:135-168`, `:151-157` |
| Degraded-MID escalation | A failed attach **or** `transport_link_down` escalates `include_mid`, so the MID's cloud fallback is not throttled to the dongle window | `:353-366` |
| Per-device label | `Hybrid (<label>)`, or `Hybrid (<label> — link down)`, or `"Cloud"` when no transport | `:398-413` |
| Link state | `_sync_transport_link_state(None)` — Repairs issues only, **no `error` key**, because cloud fallback is still serving data | `:416`; contract at `coordinator_local.py:2885-2911` |
| Attach retry | `_ensure_local_transports()` retries whole-attach and per-serial failures, bounded by `ATTACH_RETRY_INTERVAL_SECONDS = 60.0` | `:170-195`, `coordinator_local.py:153` |
| Degraded cache busting | `_maybe_bust_degraded_cloud_cache()` busts per-device cloud caches for degraded devices, throttled per serial to the HTTP interval | `:74-108` |

> **The HYBRID first refresh must not force a Modbus read.** Python 3.11's `asyncio.wait_for()`
> does not interrupt an in-flight pymodbus read; a stale RS485 bus can block 3–5 minutes and take
> the whole setup with it. The first regular poll populates `_transport_runtime` once the bus
> clears. Evidence: `asserted-unverified` — `memory/architecture-patterns.md`; the HYBRID
> path's reliance on the HTTP first cycle is `verified-against-code` (`coordinator_http.py` →
> `_async_update_hybrid_data`).

The inverter energy source-gap rule introduced for #702 is owned by
[data semantics](data-semantics.md#424-locally-configured-hybrid-inverter-energy-during-gaps-702).
The runtime fallback described here does not authorize switching locally
configured inverter counters to HTTP while their local energy snapshot is absent.

### 4.1 Why HYBRID omits the `error` key but LOCAL sets it

| Mode | `_sync_transport_link_state` argument | `error` key set? | Rationale |
|---|---|---|---|
| LOCAL | `processed` | **Yes** | No other source of truth — a link-down device's measurements are genuinely gone |
| HYBRID | `None` | **No** | Cloud fallback is still serving data; marking `error` would flip healthy measurement entities unavailable |

Evidence: `verified-against-code` — `coordinator_local.py:2120` (LOCAL) vs
`coordinator_http.py:416` (HYBRID); contract documented at `coordinator_local.py:2885-2911`.

## 5. Transport-exclusive and cloud-only data

Both field lists below are `asserted-unverified` (`memory/architecture-patterns.md`,
`memory/issue-243-eps-aggregate-and-pv-current.md`) — they were not re-derived from the overlay
tables at `9f6d6e2`. The **mechanism** is `verified-against-code`: the overlay tables `_TRANSPORT_OVERLAY` and `_ENERGY_OVERLAY` exist at
`coordinator_mixins.py:446` / `:483` and are asserted by `tests/test_register_contract_harness.py`.

| Class | Fields |
|---|---|
| Modbus-only, overlaid onto cloud data when a local transport is attached | `bt_temperature` (reg 108), `grid_current_l1/l2/l3`, `battery_current`, `total_load_power`, `grid_voltage_l1/l2`, `eps_voltage_l1/l2`, `load_power` (reg 170), `fault_code`/`warning_code` (regs 60-63 — the cloud has **no** fault field at all). GridBOSS smart-port currents (I18-25) are Modbus-only too |
| Cloud-only, no local equivalent | Station/plant-level entities; `smart_load_power` / `grid_load_power` / `eps_load_power` (the backup-output split, see below); `bms_model`; PV1-3 yield via chart side-fetch |

With a healthy local link, pylxpweb reads the backup-output split from the cloud on the runtime TTL for
`EG4_OFFGRID`, and every 5 minutes in the background for every other family, which only has
`smart_load_power` (#858). A value whose last cloud read is older than 15 minutes is None, for
every family; an answer marked `lost` doesn't count as a read. Before pylxpweb
0.10.0, the other families kept the value from the start. `verified-against-code` at pylxpweb `v0.10.0`:
`devices/inverters/base.py` → `_start_hybrid_cloud_runtime_read`, `_runtime_properties.py` →
`_cloud_only_runtime`. Not seen on a live system yet.

> **Whole-home lifetime consumption is deliberately absent from the list above.** Its source is an
> **open** disagreement, recorded as **C4** in
> [../60-history/open-contradictions.md](../60-history/open-contradictions.md), status UNRESOLVED;
> [data-semantics.md §4.3](data-semantics.md#43-consumption-and-load-are-two-distinct-meters) owns
> the question and tabulates both positions without picking one. Every other row in that table is a
> settled fact, so adding this field — in either direction — would settle C4 by assertion and hide
> the disagreement behind a list that reads as decided. **Do not add it from this page.** It belongs
> here only once C4 is adjudicated.

**Founding principle:** *the cloud is not a separate data source.* The EG4 cloud relays the same
Modbus register values the dongle reads, or computes a derivation from them. When a cloud field
looks "missing", trace it to its register before calling it cloud-only. `cloud_api_field=None` on a
register means the cloud does not carry that field — not that the data is unavailable.
(`asserted-unverified` — `memory/feedback_eg4-data-model-and-sensor-noise.md`.)

## 6. Intervals, throttles and caches

**Values are not reproduced here.** `const/config_keys.py` owns every user-configurable interval
default and bound, and the coordinator modules own the internal TTLs; see
[`00-orientation/repo-map.md`](../00-orientation/repo-map.md). Copying those numbers into prose is
exactly the duplication that rotted the old docs. What this page owns is **which knob governs
what**, and the relationships between them.

| Knob | Governs | Constant / symbol that owns the value |
|---|---|---|
| HTTP polling interval | Cloud poll cadence, and the pylxpweb client cache TTLs aligned to it | `const/config_keys.py` → `DEFAULT_HTTP_POLLING_INTERVAL`, `MIN_HTTP_POLLING_INTERVAL`, `MAX_HTTP_POLLING_INTERVAL` |
| Legacy generic sensor interval | Pre-split entries that never gained a per-transport interval | `const/config_keys.py` → `DEFAULT_SENSOR_UPDATE_INTERVAL_HTTP`, `MIN_SENSOR_UPDATE_INTERVAL`, `MAX_SENSOR_UPDATE_INTERVAL` |
| Modbus interval | Modbus TCP **and** serial poll cadence (one shared knob) | `const/config_keys.py` → `DEFAULT_MODBUS_UPDATE_INTERVAL`, `MIN_MODBUS_UPDATE_INTERVAL`, `MAX_MODBUS_UPDATE_INTERVAL` |
| Dongle interval | WiFi-dongle poll cadence; also gates HYBRID MID/GridBOSS refresh | `const/config_keys.py` → `DEFAULT_DONGLE_UPDATE_INTERVAL`, `MIN_DONGLE_UPDATE_INTERVAL`, `MAX_DONGLE_UPDATE_INTERVAL` |
| Parameter refresh interval | How often holding parameters are re-read | `const/config_keys.py` → `DEFAULT_PARAMETER_REFRESH_INTERVAL`, `MIN_/MAX_PARAMETER_REFRESH_INTERVAL` |
| Modbus block size | Registers per read frame (conservative vs fast preset) | `const/config_keys.py` → `BLOCK_SIZE_CONSERVATIVE`, `BLOCK_SIZE_FAST`, `DEFAULT_MODBUS_BLOCK_SIZE` |
| Parameter retry floor | Minimum spacing between per-device parameter retries | `coordinator_mixins.py` → the parameter-retry floor constant |
| Automatic parameter-read backoff | Per-inverter delay after a failed automatic parameter read (missing-parameter load or periodic refresh; explicit and post-write reads are never gated). The cloud and local legs keep independent histories, and a read is gated only by the leg it will use: a cloud-bound read doubles from the retry floor up to the parameter refresh interval, a local-bound read keeps the flat retry floor, and a success clears only its own leg, so local link flaps never reset a cloud backoff (#734). Since #765 each read records its own outcome as it finishes, against the leg pylxpweb actually used. The evidence, strongest first: the installed read's `source`; any cloud parameter request seen at the limiter; for a read that left neither, the cloud leg when the inverter has no transport, or when its link was down both before and after the read and a cloud fallback exists. The last rule covers a cloud read that fails before any parameter request, for example in authentication. A read whose link changed state and that left no trace is recorded on the local leg, whose flat retry floor bounds a wrong guess. A down link without a cloud fallback makes pylxpweb skip the read; that skip is recorded on the local leg, and the gate before an automatic read consults the same leg, so the gate and the record always name one leg. Link-recovery verification (#724) still waits for a transport whose link is up. A pre-read guess can be wrong, because the link can drop between the guess and the library's own check. A cancelled read records nothing, and a failure while recording never replaces the read's own result or exception. Any complete read clears its leg, including an explicit Refresh or a post-write read; a cloud clear also needs the inverter's own successful cloud parameter request. Only automatic reads record failures, and a batch never records outcomes after the fact, so an older result cannot overwrite a newer one | `coordinator_mixins.py` → `ParameterBackoff`, `LegBackoff`, `_note_background_parameter_result`, `_background_parameter_read_due`, `_record_parameter_read`, `_parameter_read_leg`, `_parameter_read_uses_cloud`, `_parameter_read_goes_local`; `cloud_requests.py` → `ApiBlockedObservation`; #765 library routing at pylxpweb `v0.10.0b22` → `BaseInverter._fetch_parameters` (read `source`, link-down cloud fallback), `BaseDevice._cloud_fallback_available`, `ControlEndpoints.read_parameters` (authenticates before the request) |
| Battery carry-forward eviction | Age at which a carried battery is dropped | `coordinator_mixins.py` → `BATTERY_CARRY_FORWARD_MAX_AGE` |
| HYBRID transport battery freshness | Overlay window for transport-sourced batteries | `coordinator_http.py` → the hybrid transport-freshness constant |
| Cloud side-fetch timeouts and cadences | Quick charge, firmware, battery backup, event log, PV strings, cloud param stores | `coordinator_mixins.py` → the per-fetch timeout/interval constants |
| Side-fetch breaker | Consecutive-failure count and skip window | `coordinator_mixins.py` → the breaker constants |
| Parameter write seed TTL / confirmed grace | How long an acknowledged write overrides a read | `coordinator.py` → the write-seed TTL constants |
| Optimistic retention TTL | Entity-level hold after write-ok + refresh-fail | `base_entity.py` → `RETAINED_OPTIMISTIC_TTL`; see [controls-and-writes.md](controls-and-writes.md#52-the-300-s-ttl-coupling--change-both-or-neither) |
| Cloud request budget | Concurrency cap shared per account | `coordinator.py` → the shared request-budget semaphore |
| Local transport attach retry | Spacing of attach retries after a failure | `coordinator_local.py` → `ATTACH_RETRY_INTERVAL_SECONDS` |

Whole table: `verified-against-code` — symbols read at `9f6d6e2`.

### 6.0 Relationships the constants do not tell you

| Relationship | Detail | Grade |
|---|---|---|
| **Coordinator tick derivation** | HTTP: the HTTP interval. LOCAL/HYBRID: the **fastest** configured transport interval. MODBUS/DONGLE-only: its own interval | `verified-against-code` (`coordinator.py` → `_compute_update_interval`) |
| **Client cache alignment** | On the cloud path the pylxpweb per-endpoint cache TTLs are set **equal to** the HTTP polling interval, so raising the interval does not double-poll | `verified-against-code` (`coordinator_http.py` → `_align_client_cache_with_http_interval`) |
| **One gate key for two transport types** | Modbus TCP and serial normalize to a single gate key, so they share both the interval and the timestamp | `verified-against-code` (`coordinator.py` → `_poll_gate_key`) |
| **`None`, never `0.0`, is the "never ran" sentinel** | Monotonic time is host uptime; a `0.0` default throttles the first-ever call on a freshly booted host | `verified-against-code` (`coordinator.py` → `_should_poll_transport`, and the initializer comment on the poll stamps) |
| **HYBRID MID gating is the dongle interval, not the HTTP interval** | And a degraded MID escalates past it | `verified-against-code` (`coordinator_http.py` → `_should_poll_hybrid_local`, `_async_update_hybrid_data`) |
| **A background parameter load requests a coordinator refresh only when it loaded something** | Each poll re-schedules the load while an inverter has no parameters. When a failed load also requested a refresh, Home Assistant's 10 s request-refresh cooldown replaced the configured interval as the cloud polling rate (#734) | `verified-against-code` in the [PR #736 change set](https://github.com/joyfulhouse/eg4_web_monitor/pull/736) (`coordinator_mixins.py` → `_refresh_missing_parameters`, `_schedule_missing_parameter_refresh`) |
| **HTTP/HYBRID: a partial parameter block gets a targeted, bounded retry** | The missing-parameter loader also takes an inverter whose block exists but whose last read pylxpweb reports as partial (`parameters_complete` False). It does so only while the periodic refresh stamp is still fresh, because an unset or expired stamp already re-runs the periodic refresh for every inverter on the retry floor. A partial result, or a read that installed nothing (`_refresh_device_parameters` returned False or raised), counts as a failed automatic read, even when a block is already cached. The #734 per-leg backoff spaces retries, and they stop after `_INCOMPLETE_PARAMETER_RETRY_LIMIT` consecutive failures. A changed block is published at once in one scoped dispatch. A retry that completes the block, or loads a block for the first time, also requests a coordinator refresh (#653); one that is still partial requests none (#734). Healthy peers are not read. Before #765 a partial block counted as loaded, so its missing ranges waited for the next periodic refresh. LOCAL keeps its own per-device `_param_retry_pending` retry and is unchanged | `verified-against-code` in the #765 change set (PR #777) on base `e8be518` (`coordinator_mixins.py` → `_inverters_needing_parameter_load`, `_refresh_missing_parameters`; `coordinator_http.py` → `_process_station_data`); pylxpweb `v0.10.0b22` → `BaseInverter._fetch_parameters` sets `parameters_complete` |

### 6.1 Two poll-gate rules that have each caused a shipped bug

| Rule | Failure mode if broken | Evidence |
|---|---|---|
| Evaluate **every** gate eagerly, even after an earlier gate already returned True | Stable-order starvation: later transports never advance their stamp and never poll | `verified-against-code` — `coordinator_http.py:151-157`; LOCAL equivalent `poll_gates_seen` at `coordinator_local.py:2013-2024` |
| Ask the gate **once** for the normalized key, then apply that decision to both concrete Modbus types in the same tick | Mixed TCP + serial: the later type starves every cycle | `verified-against-code` — `coordinator.py:1401-1412` |

Related and equally load-bearing: a shared throttle stamp consumed inside a per-device loop starves
every device after the first. With 2+ same-type local devices, only the first was ever polled
(`asserted-unverified` — `memory/architecture-patterns.md`, "per-transport interval bug"; the
current pre-compute-once shape is `verified-against-code` at `coordinator_local.py` →
`_async_update_local_data`).

See also the `time.monotonic()` fresh-boot trap in [data-semantics.md](data-semantics.md) — the
`None` sentinel in the table above is not stylistic.

## 7. Where staleness / carry-forward logic lives

| Concern | Location | Evidence |
|---|---|---|
| Battery carry-forward (HYBRID/CLOUD baseline rebuild) | `coordinator_http.py:598-696`; state in `coordinator.py:613` | `verified-against-code` |
| LOCAL round-robin battery accumulation + aged eviction | `coordinator_local.py:177-527` | `verified-against-code` |
| Parameter sticky carry-forward + per-device retry queue | `coordinator_local.py:2029-2051`, `:2167-2202`; `coordinator_mixins.py:4473-4538` | `verified-against-code` |
| Acknowledged-write seeds (parameter cache) | `coordinator.py:1110-1249` | `verified-against-code` |
| Cloud-param-store seeds surviving a `self.data` swap | `coordinator.py:1273-1347`, `coordinator_mixins.py:2051-2110` | `verified-against-code` |
| Quick-charge / event / PV-string / store carry-forward | `coordinator_mixins.py:1410-1552`, `:2063-2118` | `verified-against-code` |
| "Cloud lost" blanking sets | `coordinator_mappings.py:273-382` | `verified-against-code` |
| Optimistic retention (entity level) | `base_entity.py:741-961` | `verified-against-code` |

The **rules** governing all of the above are in [data-semantics.md](data-semantics.md). This table
is only the map.

## 8. Mode-parity expectations for validation sweeps

| Expectation | Status |
|---|---|
| `hybrid ⊇ cloud` exactly | `asserted-unverified` — `memory/architecture-patterns.md` (three-mode validation sweeps) |
| `local − cloud` = the documented cloud-only set (§5) | `asserted-unverified` — `memory/architecture-patterns.md` |
| Compare **registries by unique_id, not states** | `asserted-unverified` — `memory/architecture-patterns.md`: a states-only comparison produces false "missing" entries from slug drift (`grid_boss` vs `gridboss`, `output_power` vs `power_output`) and from enablement differences |

Entity **counts** per mode are deliberately omitted here. Six sources give six different numbers,
each a snapshot of a different version, and several state them as standing facts; the conflict is
recorded as **C2** in
[../60-history/open-contradictions.md](../60-history/open-contradictions.md). Do not quote a mode
entity count without a version stamp.
