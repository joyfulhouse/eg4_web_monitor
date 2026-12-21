---
type: Reference
title: "Diagnostics, Repairs, and device removal"
description: "Diagnostics output, redaction, and the Repairs surface."
canonical-for:
  - diagnostics output shape and redaction rules
  - serial/plant aliasing with digit-boundary guards
  - evidence bundle sections, raw-word scrubbing and the daily guard trace
  - repairs issue keys and who raises them
  - device-removal observation ledger
sources:
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/pull/723
  - resource: https://github.com/home-assistant/core/blob/2026.11.1/homeassistant/components/diagnostics/__init__.py
  - resource: custom_components/eg4_web_monitor/diagnostics.py
  - resource: custom_components/eg4_web_monitor/repair_registry.py
  - resource: custom_components/eg4_web_monitor/entry_overlap.py
  - resource: tests/test_entry_overlap.py
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/730
  - resource: custom_components/eg4_web_monitor/device_removal.py
  - resource: custom_components/eg4_web_monitor/utils.py
  - resource: custom_components/eg4_web_monitor/coordinator_local.py
  - resource: custom_components/eg4_web_monitor/__init__.py
  - resource: custom_components/eg4_web_monitor/strings.json
  - resource: memory/issue-reporting-hardening.md
  - resource: eg4_web_monitor issues #174, #322, #515
  - resource: docs/production/beta21-2026-10-23.json
  - resource: docs/production/release-preflight-2026-10-25.json
  - resource: docs/production/candidate-deployment-2026-10-25.json
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/697
  - resource: tests/test_diagnostics_acquisition_times.py
  - resource: tests/test_diagnostics.py
  - resource: tests/test_repair_registry.py
  - resource: tests/test_init.py
  - resource: custom_components/eg4_web_monitor/evidence.py
  - resource: tests/test_evidence_capture.py
verified-against:
  # Section 1 output shape and daily guard redaction only: verified at
  # 138a380ef54de040c722a4f37d8a38da232d89d1 on 2026-12-12.
  eg4_web_monitor: 9ba73a84cc2ca03a6484244670eedeff94a7a618
  core: 2026.11.1
# Metadata executor/redaction-order subsection re-verified at bf8bfe6 on 2026-10-23.
# Other sections retain their original pin and date scope.
# Acquisition-time subsection and output pipeline retain ca2bbf0.
# Link-down address selection is rechecked at the current pin.
# The historical limitation retains 77e6c86; the privacy fix retains c006150.
# The #722 wrapper retains 0b7cbb6; only the Repairs key list and overlap
# lifecycle were rechecked at 9ba73a8 on 2026-12-12.
# Section 1.1 (evidence bundle, capture_evidence, daily guard trace) and the
# capture_evidence services row verified at merged
# fb6d0bd5c2fc88256ba1428d1e18b6bcb3a3b4f5 (PR #778) on 2026-12-18.
# The transport_timing row and paragraph in section 1.1 only: #794 change set
# on base 88e1985 on 2026-12-21.
last-verified: 2026-12-12
see-also:
  - ../50-operations/issue-pipeline.md
---

# Diagnostics, Repairs, and device removal

Historical line-number citations retain `9f6d6e2`; the October 25 privacy fix
below retains its named c006150 pin; the acquisition-time additions use the
front-matter pin. Symbol names are the durable anchor.

## 1. Diagnostics output shape

```python
{
  "captured_at": "<aware UTC ISO 8601 capture timestamp>",
  "entry": {"data": {...}, "options": {...}},
  "versions": {"pylxpweb": "<version>" | "unknown"},
  "coordinator": {
     "connection_type", "last_update_success", "update_interval",
     "device_count", "serial_aliases", "daily_guard_expirations", "bus_owner", "data"
  } | None
}
```

This example shows the inverter/station coordinator shape; the direct-battery
branch has its own coordinator metadata. Evidence: `verified-against-code` —
`diagnostics.py` -> `async_get_config_entry_diagnostics` at `138a380`.

| Behavior | Detail | Cite |
|---|---|---|
| **Works on a failed-setup or unloaded entry.** `runtime_data` is only assigned after the first successful refresh, so the dump degrades to a config-only snapshot (`"coordinator": None`) instead of raising | The reporter whose setup fails is exactly the reporter who most needs to attach evidence | `diagnostics.py:201-216`, `:254-256` |
| Per-value pipeline | `_jsonable(preserve_datetimes=True)` → `async_redact_data(TO_REDACT)` → `_alias_serials()` → `_jsonable()` | `diagnostics.py` -> `async_get_config_entry_diagnostics`, `_jsonable`, `_alias_serials` at the front-matter pin |
| [Daily guard events](data-semantics.md#423-daily-energy-diagnostic-evidence-666) | The event payload uses the per-value pipeline. Its separate `device` field is the current download alias or null, never the raw key. Aliases can change with inventory. | `diagnostics.py` -> `async_get_config_entry_diagnostics`; `tests/test_diagnostics_acquisition_times.py` -> `test_expirations_are_bounded_detached_and_aliased` at `138a380` |
| `pylxpweb` version resolution | `importlib.metadata.version("pylxpweb")`, falling back to `"unknown"` on `PackageNotFoundError` | `diagnostics.py:232-236` |

All rows: `verified-against-code`.

### Package metadata I/O and the October 23 smoke test

The production beta.21 diagnostics download completed on HA 2026.10.2 but
triggered blocking `listdir`, `read_text`, and `open` warnings while resolving
the installed library version. The dated observation is `asserted-unverified`,
recorded in [the sanitized evidence](../../docs/production/beta21-2026-10-23.json);
it does not establish a newly introduced beta.21 regression. This page's older
pin does not cover the following fix.

At `bf8bfe6ef02570288cae809445773e1e29fb074a`, the merged fix runs
`importlib.metadata.version` through `hass.async_add_executor_job`
and keeps the `PackageNotFoundError` fallback. Metadata lookup completes before
coordinator capture and alias collection; no await separates alias collection
from serialization. `test_inventory_changed_during_metadata_lookup_is_redacted`
checks new device and battery identifiers introduced during the wait. The regression test
`test_package_metadata_lookup_runs_outside_event_loop` checks actual thread
identity for successful and missing-package lookups. Both cases fail against
the original synchronous implementation and pass with the executor call.
The executor and ordering claims are `verified-against-code` at that scoped pin
(`diagnostics.py` -> `async_get_config_entry_diagnostics` and the named tests).
These are software validation results; the fix was not installed on
production during the [smoke test](../60-history/production-beta21-2026-10-23.md).
Issue #691's separate production acceptance remains tracked in the
[final-release readiness report](../60-history/final-release-readiness-2026-10-23.md).

### Acquisition timestamps and capture time

At the deployed candidate `77e6c8652d46042e2a919c8e461ddd2c10724c3a`,
`_jsonable` did not recognize `datetime`, so acquisition values in
`energy_sample_times` and last-polled fields became `<datetime>` placeholders.
That historical code claim is `verified-against-code` at its named pin; the
October 25 [preflight](../../docs/production/release-preflight-2026-10-25.json)
and [partial-soak record](../../docs/production/candidate-soak-progress-2026-10-25.json)
retain their dated observations (`asserted-unverified`). They are not repaired
retroactively by a later serializer change.

At `ca2bbf0bbf086f2b0d798d5d84dbb451845f5b21`, aware datetime objects are
preserved through redaction and identifier aliasing, then rendered with
`isoformat()` including their offset
and precision. This ordering prevents numeric plant identifiers from replacing
an ISO timestamp's year or fractional seconds. Naive datetimes still produce
`<datetime>`; unrelated unknown objects retain bounded type placeholders rather
than `repr()` output. Existing identifier aliasing remains effective on ordinary
identifier-bearing strings. Grade: `verified-against-code` (`diagnostics.py` ->
`_jsonable`, `_alias_serials`, `async_get_config_entry_diagnostics`;
`tests/test_diagnostics_acquisition_times.py` ->
`test_only_aware_datetimes_become_acquisition_strings`,
`test_repeated_downloads_do_not_refresh_cached_acquisition`).

The top-level `captured_at` is the diagnostics snapshot time in UTC. Repeated
downloads can change it while leaving retained sample acquisitions unchanged,
including across HA-local midnight; it must never substitute for acquisition,
measurement or counter-reset time. The [data-semantics owner](data-semantics.md#423-daily-energy-diagnostic-evidence-666)
defines the retained daily-energy tree and its eligibility/privacy limits.
The serializer exposes existing evidence; it does not discover absent provenance
or establish production rollover, transport recovery or device counter day.

### Full-download redaction boundary observed October 25

At `77e6c8652d46042e2a919c8e461ddd2c10724c3a`, `TO_REDACT` covers
`modbus_host` and `dongle_host` but not the generic `host` key used under
`entry.data.local_transports`. `_clean` therefore retains those nested hosts.
Grade: `verified-against-code` (`diagnostics.py` -> `TO_REDACT`, `_clean`).

Private before/after checks on HA 2026.10.3 also found serial-bearing repair IDs
under the downloaded HA wrapper's `issues[*].issue_id`, outside the integration's
returned `data` object. Both exposures were present on published beta.21 and
the authorized candidate; neither is established as a candidate regression.
These capture observations are `asserted-unverified`, recorded without private
values in the [deployment evidence](../../docs/production/candidate-deployment-2026-10-25.json)
and [#697](https://github.com/joyfulhouse/eg4_web_monitor/issues/697).

The authorized candidate's metadata lookup produced no new blocking warnings
after restart and preserved raw EG4 config and entity identity. That validates
the stated metadata-I/O acceptance of #691. Complete download redaction remains
the separate #697 gate. Do not attach the raw download publicly or treat payload
aliasing as coverage of the outer wrapper.

### Wrapper `setup_times` carries the config entry ID (#722)

HA 2026.11.1 builds the download wrapper in
`homeassistant/components/diagnostics/__init__.py`: `setup_times` is
`async_get_domain_setup_times(hass, domain)` (line 221) and the integration's
return value becomes only `payload["data"]` (line 222). The mapping's keys are
config entry IDs, because `config_entries.py` starts setup timing with
`group=self.entry_id` and `setup.py` stores phases under that group. The
mapping is domain-wide, so it can include other entries of this domain. Nothing
in the integration's diagnostics callback can redact, rename or suppress it,
and `async_redact_data` only walks the object it is given. Grade:
`verified-against-code` (HA core 2026.11.1, `config_entries.py:1021`,
`setup.py:825`, `components/diagnostics/__init__.py:221` and `:287`).

Other wrapper fields outside `data`: `home_assistant`, `custom_components`
(the whole custom-component inventory), `integration_manifest` and `issues`.
Only `issues` is integration-influenced, and the integration already
pseudonymises its IDs (see below). The download filename also embeds the entry
ID for config-entry downloads.

**Decision (accepted limitation).** The entry ID is a random, stable,
installation-unique identifier, not a host, serial or credential. No integration-side
mitigation exists short of replacing HA's diagnostics platform, which is out of
scope. The remedy is reporter guidance in `docs/TROUBLESHOOTING.md` and the bug form; an upstream
HA report is drafted for the owner and not filed. Grade of the sensitivity
judgement: `asserted-unverified`.

### October 25 privacy fix

At `c006150eeef0486db30e2c986dba9415b7e0e644`, nested `host`,
`transport_host` and `serial_port` keys are redacted. Serial collection includes
entry options, generic configured serial fields and supported direct-battery
coordinator data, including integer serial values. The actual authenticated HA
HTTP download is covered by `test_full_download_does_not_expose_legacy_repairs`;
configuration-only and direct-battery tests preserve non-sensitive readings.
These are `verified-against-code` claims (`diagnostics.py`,
`tests/test_diagnostics.py`), not deployed production acceptance.

HA snapshots domain Repairs before calling the integration diagnostics callback.
`repair_registry.async_initialize` therefore migrates domain records during
component setup, with entry migration/setup/removal safeguards. Stored IDs are
`eg4_v2_` plus HMAC-SHA256 of the complete legacy identity using HA's stable
instance ID. This is installation-scoped pseudonymization, not encryption or a
guarantee that the instance ID is secret. The facade prevents double hashing and
keeps all current create/delete callers on one identity scheme.
Grade: `verified-against-code` (`repair_registry.py`, `__init__.py`,
`coordinator_local.py`, `utils.py`).

Repairs retain UI placeholders in memory but are nonpersistent, so HA omits that
metadata from serialized diagnostics/storage. Migration preserves creation time,
activity and dismissal; collisions retain any active warning and an existing
dismissal, choosing the earliest creation. Tests cover both insertion orders,
idempotence, store reload and instance-ID reload. Recovery deletes both opaque
and legacy identities. Duplicate-cloud conditions reconstruct their UI details
through `async_migrate_entry` after restart. The state-preserving registry rekey
uses HA internals because HA exposes no rename API; this is a compatibility
boundary requiring minimum/latest validation. Grade: `verified-against-code`
(`repair_registry.py`, `tests/test_repair_registry.py`, `tests/test_init.py`).

The residual alias-collection limits in section 3.1 and the
[acquisition-time contract](#acquisition-timestamps-and-capture-time) remain
distinct. The [readiness owner](../60-history/final-release-readiness-2026-10-23.md)
tracks the authorized private production acceptance still required by #697.

> The diagnostics platform **did not exist until 2026-08-02** (issue #515). Triage comments
> predating that asked reporters to download diagnostics that were not implemented.
> (`asserted-unverified` — `memory/issue-reporting-hardening.md`.)

### 1.1 Evidence bundle (`evidence` section and `capture_evidence`)

Verified at `fb6d0bd5c2fc88256ba1428d1e18b6bcb3a3b4f5`, the merge of PR #778.

The diagnostics download gains an `evidence` key (schema
`eg4_web_monitor.evidence/1`) for inverter/station coordinators, and the
response-only, admin-only `capture_evidence` service returns the same bundle on
demand (registered with `async_register_admin_service`, matching the admin-only
diagnostics download). Both come from `evidence.py` -> `build_evidence`, which reads
**only in-memory coordinator state**: no device read, no portal request, no write.
`verified-against-code` — `evidence.py` -> `build_evidence`;
`tests/test_evidence_capture.py` -> `test_service_is_response_only_and_read_only`,
`test_service_is_admin_only`. A failure while building the bundle replaces only the
`evidence` key with `available: false` and the exception type name; the rest of the
download is unaffected (`diagnostics.py` -> `async_get_config_entry_diagnostics`;
`test_evidence_failure_keeps_the_diagnostics_download`).

| Section | Source | Issues it serves |
|---|---|---|
| `clock` | `dt_util.utcnow()`, HA-local time and `hass.config.time_zone` | #666, #694, #728 |
| `devices` | device dict `type`, `model`, `features`, `error`, `cloud_runtime_lost`, `energy_sample_times`, `energy_evidence`, plus firmware/type-code/family sensors when present | #612, #617, #694 |
| `parallel_groups` | `member_serials`, `member_count`, `available_member_count`, `has_lost_member`, and the group sensors currently `None` | #619, #730 |
| `parameter_refresh` | `_last_parameter_refresh`, `_last_parameter_attempt`, refresh interval, retry-pending serials | #617, #724, #729 |
| `parameters` | pylxpweb `ParameterFreshness` for the published dict: last read source, completeness, failed ranges, write-during-read; per-key value/source/generation/register/current (value and unknown source when no freshness exists); `source_pairs` for registers present in both local and cloud spellings | #724, #729, #626 |
| `raw_registers` | each tracked bus capability's `latest_complete_snapshot` frame: generation, poll cycle, block layout and words, an approximate wall time derived from monotonic age | #728, #617, #658, #670 |
| `daily_guard` | `daily_guard_trace` (below) and the existing expirations | #666, #702, #694 |
| `entry_overlap` | `entry_overlap.local_claims` / `station_claims` of other enabled entries, intersected with this entry's devices | #730 |
| `transport_timing` | per tracked bus capability: the endpoint gate's admission waits by class (`write`, `poll`, `ordinary`), split into `admitted` and `expired`, plus pylxpweb's raw transport counters (`operation_wait`, `operation_hold`, `frame_round_trip`, `frame_failure`), and an opaque positional `endpoint` label shared by capabilities on one gate. Attached by `diagnostics._redacted_evidence`, outside `build_evidence` | #794, #738 |

`verified-against-code` for every row — the named symbols in `evidence.py`.

**The raw section takes a separate redaction path.** The structured bundle goes
through the same per-value pipeline as the rest of the download (`diagnostics.py` ->
`_Redactor.clean`). The whole `raw_registers` section does not: its frame metadata
(start address, count, unit, generation, poll cycle) and words are plain integers,
and integer aliasing rewrites any integer equal to a numeric plant id to `PLANT_1`.
Review of #778 reproduced that corruption, including a `TypeError` that failed the
whole download for plant id `4`. `build_evidence` therefore returns the raw section
apart from the bundle, keyed by the serial alias (or by position for an endpoint
without one); it holds no other identifier. `scrub_register_words` then blanks (to
`null`), against the unredacted layout, every word that carries part of a collected
serial as ASCII, in either byte order, joining contiguous blocks of one register
space and unit before matching, plus a serial fragment of at least four bytes cut
off at the start or end of a run, and a run of at least four bytes lying wholly
inside a serial. Endpoint keys (host and port) are omitted. `verified-against-code`
— `tests/test_evidence_capture.py` -> `test_bundle_sections_and_redaction`,
`test_plant_id_equal_to_frame_integers_keeps_layout`,
`test_scrub_finds_serial_in_either_byte_order_across_blocks`,
`test_scrub_blanks_a_serial_cut_off_by_the_frame_edge`,
`test_scrub_blanks_a_run_lying_inside_a_serial`. A failing service call raises an
error naming only the exception type
(`test_service_failure_names_only_the_exception_type`).

**Transport timing (#794).** `verified-against-code` (#794 change set on base
`88e1985`). `endpoint_bus._TaskReentrantGate.acquire` records each granted turn's
wait in its class, a turn granted at once as a zero wait, and each wait that ends in
`EndpointAdmissionError` at the deadline as `expired`. `write` is the priority class
(writes, `transaction()`, readbacks under `control_admission()`), `poll` is
`_POLL_OPERATIONS` and `poll_transaction()`, and `ordinary` is the rest. Reentrant
nested acquisitions, deadline-free acquisitions (terminal shutdown), waiter-limit
rejections and cancelled waits are not recorded. Nothing reads the counters back, so
admission order, deadlines and renewals are unchanged
(`tests/test_endpoint_bus_owner.py` ->
`test_admission_wait_is_recorded_per_class_without_reordering`,
`test_expired_admission_is_recorded_in_its_class`,
`test_reentrant_turns_and_deadline_free_acquisitions_are_not_counted`). The raw
transport counters come from pylxpweb's `timing_snapshot()` (#350), read without
I/O; a transport without it reports `transport: null`
(`test_capability_exposes_raw_transport_timing_read_only`). Like `raw_registers`,
the section holds only numbers keyed by serial alias or position, so it bypasses
aliasing: a count equal to a numeric plant id is kept
(`tests/test_evidence_capture.py` ->
`test_transport_timing_section_in_evidence_and_diagnostics`). Blind spots: the
counters are cumulative since the owner and transport were created, so they show
averages and worst cases, not which operation was slow at a given moment. Waits
outside the gate are not included: the per-serial `_parameter_refresh_locks` and
pylxpweb's `_parameters_cache_lock`, which a control's post-write readback takes
before its gate turns.

**Blind spots.** Raw words exist only where the bus owner publishes complete
snapshots (`bus_owner.eligible`); otherwise the record states `snapshots_disabled`
or `no_complete_refresh_yet`. Cloud-only entries have no register words. The scrub
inherits §3.1: a serial the collector did not find is not blanked, an identifier
stored in registers in any form other than ASCII is not recognised, and an edge
fragment shorter than four bytes is kept. The frame time is approximate to the
poll's duration.

**Daily guard trace (#666, #702).** `EG4BaseSensor._trace_daily_publication`
records, for daily-reset sensors only, each change of publication phase — `numeric`,
`pinned` (the dip guard published its baseline instead of the raw value) or
`withheld` (no numeric value) — and every published decrease within `numeric`
(`kind: drop`: a midnight reset or a republished stale value).
`EG4BaseSensor._handle_coordinator_update` adds the `unavailable` phase, because HA
does not evaluate `native_value` for an unavailable entity and a LOCAL link-down
marks the device with `error` (`coordinator_local.py` ->
`_LOCAL_TRANSPORT_LINK_DOWN_ERROR`). Only a device-scoped loss is traced (the device
is missing or carries `error` while the update itself succeeded): a coordinator-wide
update failure would add two entries per daily sensor per blip and evict the pinned,
drop and midnight entries, so it is left to HA's own availability history
(`test_coordinator_wide_failure_is_not_traced_per_sensor`). The first phase observed
after setup is not a transition. Entries carry the previous and new published value,
the raw value, the LOCAL sample time and how long the previous phase lasted; the
deque holds 256 entries and is cleared whenever the entry is reloaded or HA
restarts. The trace observes publication and never feeds back into the guard. A
departed device's entries report `device: null`, matching the expirations rule.
`verified-against-code` — `base_entity.py` -> `_trace_daily_publication`;
`tests/test_evidence_capture.py` -> `test_replay_missed_reset_rollover_666`,
`test_replay_hybrid_outage_702` (LOCAL energy withheld while the device stays
available), `test_replay_local_link_down_702` (device `error`, unavailable),
`test_departed_device_in_trace_is_not_exposed`. The replays use synthetic samples
through real entities; they are not production observations and do not establish any
device's reset time.

## 2. Redaction rules

| Rule | Detail | Cite |
|---|---|---|
| **Entry title is never emitted** | It embeds the plant name | `verified-against-code` — the result dict contains only `entry.data` and `entry.options` (`:243-248`) |
| Redacted keys (`TO_REDACT`) | Credentials, plant/location fields and transport keys, including nested `host`, `transport_host`, `serial_port`. Nested occurrences are covered because `async_redact_data` walks the whole tree | `diagnostics.py` -> `TO_REDACT` at the front-matter pin |
| Base URL allowlist | Kept only if it is one of 3 public portal URLs (`monitor.eg4electronics.com`, `us.luxpowertek.com`, `eu.luxpowertek.com`), else `**REDACTED**`. Anything else is the reporter's private topology (a proxy, an internal hostname) | `diagnostics.py:57-61`, `:238-241` |
| **No `repr()`, ever** | Unknown objects become a bounded `<TypeName>` placeholder. A `repr` can embed credentials, hosts or tokens — an aiohttp exception repr carries the connection target — and nothing downstream could redact free-form repr text reliably | `diagnostics.py:184-198` |

All rows: `verified-against-code`.

## 3. Serial and plant-id aliasing

| Rule | Detail | Cite |
|---|---|---|
| Each **collected** serial → `SN_1 … SN_n`; plant id → `PLANT_1` | Built as an uppercase-keyed alias map. "Collected" is doing real work here — see §3.1 | `diagnostics.py:218-226` |
| Applied to **keys, values, and embedded substrings**, recursively | `_alias_serials` walks dicts (both key and value), lists/tuples, and strings | `diagnostics.py:153-181` |
| **Case-insensitive matching** | Letter-bearing dongle/battery serials appear **lowercased** inside derived strings such as entity IDs; the pattern compiles with `re.IGNORECASE` and looks the match up via `.upper()` | `diagnostics.py:150`, `:175` |
| **Longest-first ordering** | So a serial that embeds another is replaced before its fragment can be | `diagnostics.py:128-131` |
| **Digit-boundary guards** | A purely numeric serial or plant id is wrapped in `(?<!\d)…(?!\d)`, so it only matches where it is not part of a longer number. Without this, an energy reading containing the plant id as a substring would be corrupted | `diagnostics.py:134-151` |
| **Minimum serial length = 4** | Shorter (or empty) values are **dropped from the alias map** rather than aliased — a short string is more likely to be a coincidental substring than a serial. This is a deliberate trade-off with a residual gap; see §3.1 | `diagnostics.py:68-69`, `:127` |
| **int-typed occurrences handled explicitly** | The cloud returns `plantId` as a number; an int-typed serial or plant id would otherwise sail past the string replacement | `diagnostics.py:178-180` |
| Serial collection sources | Device dict keys, supported coordinator data, entry data/options and transports; recursive `batteries` keys and string/integer serial-designated values | `diagnostics.py` -> `_collect_serials`, `_walk_serials` at the front-matter pin |

All rows: `verified-against-code`.

### 3.1 Residual limitation — aliasing is not a redaction guarantee

Aliasing is **not** a guarantee that no serial reaches the output. The gap is worth stating
precisely, because a reporter attaches this output to a public issue.

| Claim | Grade |
|---|---|
| The alias map is built only from serials the collector **found**, then filtered to those at least four characters long | `verified-against-code` — `diagnostics.py` → `_collect_serials`, `_MIN_SERIAL_LEN` |
| A real serial shorter than four characters is therefore **dropped from the alias map and survives verbatim** in the dump | `verified-against-code` — the length filter drops it before `_build_alias_pattern` runs; nothing else removes it |
| A serial-bearing value the collector does not reach is likewise not aliased. The collector walks device keys, `batteries` keys, keys containing `serial` or `battery_sn`, entry data, and transports — anything outside that walk is uncovered | `verified-against-code` — `diagnostics.py` → `_collect_serials` |
| Whether any real EG4/dongle/battery serial is under four characters | **Unknown here.** Observed serials are 10+ characters (`memory/issue-reporting-hardening.md`), which is the assumption the filter encodes — but the code enforces a length rule, not a schema, so a short value in a serial-designated field is not protected | `asserted-unverified` |

The trade-off the length filter buys is real: a two-character "serial" would match constantly as a
coincidental substring and corrupt the dump. The current code chooses dump integrity over
guaranteed coverage.

**Until the code changes, state the guarantee accurately:** diagnostics aliases *collected serials
of at least four characters*, plus the plant id. It is not a proof that no identifier appears in the
output. A fix would redact serial-**designated** fields by key regardless of value length (or drop
them), independently of the substring aliasing — that is a code change, out of scope for this page.

> **These rules must be preserved as a set.** Each one closes a specific leak: the title omission
> hides the plant name; case-insensitivity catches serials lowercased into entity IDs; the
> digit-boundary guard prevents corrupting numeric telemetry; the int handling catches the cloud's
> numeric `plantId`; the `repr` ban prevents connection targets leaking through exception text; and
> the failed-setup path exists because that reporter needs it most.

## 4. Repairs issues

Derive the issue keys from `issues` in `strings.json` (`verified-against-code`).

| Issue key | Raised by |
|---|---|
| `offgrid_grid_controls_removed` | `flag_offgrid_control_suppression` |
| `offgrid_battery_backup_removed` | `flag_offgrid_control_suppression` |
| `offgrid_ac_charge_soc_limit_removed` | `flag_offgrid_control_suppression` |
| `offgrid_forced_charge_times_removed` | `flag_offgrid_control_suppression` |
| `offgrid_generator_sensors_removed` | `__init__.py` → `_async_cleanup_family_excluded_entities` |
| `dongle_validation_disabled` | Options/validation state |
| `unknown_family_fallback` | Family resolution fallback |
| `serial_attach_failed` | Local transport attach (per-serial) |
| `transport_attach_failed` | Local transport attach (whole transport) |
| `transport_link_down` | `_sync_transport_link_state` |
| `duplicate_cloud_entry` | Refused cloud identity migration, `__init__.py` → `async_migrate_entry` |
| `hybrid_eps_apparent_power_sensors_removed` | `_async_cleanup_family_excluded_entities` |
| `offgrid_ac_charge_switch_removed` | `_async_cleanup_family_excluded_entities` |
| `overlapping_entries` | `entry_overlap.py` → `async_watch_entry_overlap`, installed by `async_setup` |

For #730, a single non-fixable warning lists conflicts by physical serial,
not by registry association or parallel-group name. Local transport rows
and supported legacy flat keys count as configuration evidence. Cloud
membership comes from a loaded station's inverters and MID devices, not a
potentially stale setup snapshot. Until that first load, cloud-only claims
are unknown. Confirmed membership survives a reload of the same plant.
Each enabled, non-ignored entry counts once per serial, including HYBRID.
Entry changes refresh the list and clear resolved overlaps without choosing
an owner. A dismissal applies to the combined warning, including updates.
`verified-against-code` — `entry_overlap.py` → `_local_claims`,
`_station_claims`, `async_watch_entry_overlap`; `tests/test_entry_overlap.py`
→ `test_legacy_cloud_and_two_local_entries`, `test_real_entry_setup_and_station_reload`.

### 4.1 `flag_offgrid_control_suppression`

| Rule | Detail | Cite |
|---|---|---|
| Raises **one issue per `(issue_key, serial)`** | Not per entity | `verified-against-code` — `utils.py:362-439` |
| Raises **only if a matching entity was previously registered** | A fresh install that never had the control gets no noise | `verified-against-code` — `utils.py:362-439` |
| Matches unique-ID **suffixes with a serial-boundary guard**, case-insensitively | Number/time control unique IDs lowercase the serial while switch/select ones do not — see [entities-identity-availability.md](entities-identity-availability.md) §5 | `verified-against-code` — `utils.py:406`, `:421` |
| Callers | `switch.py:291-313`, `number.py:633-656`, `time.py:140-152` | `verified-against-code` |

### 4.2 Link-down issue lifecycle

| Behavior | Evidence |
|---|---|
| Created **once** per down transition; deleted on recovery | `verified-against-code` — `coordinator_local.py:2934-2961` |
| The healthy path performs an idempotent registry no-op, which clears a stale issue left by a restart that happened mid-outage | `verified-against-code` — same |
| LOCAL passes `processed` (sets the device `error` key **and** the issue); HYBRID passes `None` (issue only) | `verified-against-code` — `coordinator_local.py:2120` vs `coordinator_http.py:416` |

The link-down UI address comes from the matching configured `host` or
`serial_port`, falling back to transport attributes. Owner-issued capabilities
can hide both attributes, so relying only on the capability produced `?` in
Repairs. The nonpersistent Repairs adapter still omits these placeholders from
serialization. Grade: `verified-against-code` at `0b7cbb6b15efb5fce05f598bc89cf1f7304e308a`
(`coordinator_local.py` -> `_sync_transport_link_state`,
`tests/test_hybrid_energy_fallback.py` -> `test_repair_host_uses_config_for_owner_capability`).

## 5. Services (context for diagnostics consumers)

Registered in `async_setup`, so they exist even with no loaded entry
(`verified-against-code` — `__init__.py:149-167`, `:360-416`).

| Service | Response | Handler |
|---|---|---|
| `refresh_data` | none | `__init__.py:360-416` |
| `reconcile_history` | none | `services.py:async_reconcile_history` |
| `import_historical_data` | `SupportsResponse.OPTIONAL` | `history_import.py` |
| `fetch_events` | `SupportsResponse.ONLY` | `services.py:async_fetch_events` |
| `capture_evidence` | `SupportsResponse.ONLY`, admin-only | `services.py:async_capture_evidence_service` (§1.1; PR #778) |

`CONFIG_SCHEMA` is `cv.config_entry_only_config_schema(DOMAIN)` — there is no YAML configuration
(`verified-against-code` — `__init__.py:167`). Fifteen translated exception keys exist under
`exceptions` in `strings.json` (`verified-against-code`).

> `refresh_data` forces runtime + energy + battery + parameters and **raises** on
> `parameters_complete=False`. A bare `refresh()` is a cache-respecting no-op that never reads
> params — that was issue #322. Note also that "log and raise" is fiction inside a
> `gather(return_exceptions=True)`. (`verified-against-code` — `__init__.py` → the `refresh_data`
> handler; `asserted-unverified` for the #322 field history.)

## 6. Device-removal observation ledger

`async_remove_config_entry_device` is re-exported from `__init__.py:61-63` and implemented in
`device_removal.py`. Deletion is judged over an **observation ledger**, never over a single cycle.

### 6.1 Windows and classes

| Constant | Value | Meaning | Cite |
|---|---|---|---|
| `DEVICE_ABSENCE_WINDOW` | `15 * 60.0` s (15 min) | Inverters, GridBOSS, parallel groups, station — re-enumerated every healthy cycle, so a short window suffices | `device_removal.py:117` |
| `BATTERY_ABSENCE_WINDOW` | `BATTERY_CARRY_FORWARD_MAX_AGE` = **6 h** | Battery absence is only meaningful past the #258 carry-forward eviction window | `device_removal.py:118` |
| `_LEDGER_PRUNE_AGE` | `4 × BATTERY_ABSENCE_WINDOW` (24 h) | Bounds ledger growth; chosen well beyond both windows so a pruned entry can only ever become a conservative "never seen" one | `device_removal.py:130`, `:393` |

All rows: `verified-against-code`.

### 6.2 What the clock actually measures

> Coverage counts only **complete observed** time — an unbroken run of cycles that observed that
> identifier class **completely**. Neither blind outage time nor a silently-incomplete discovery
> can age an identifier toward deletion.

A clock is reset to `None` whenever the run is broken:

| Reset trigger | Cite |
|---|---|
| The previous cycle failed | `coordinator.py:879-892` |
| The **3-strike cached fallback** served old data (`last_update_success` stays True across a ≤2-strike blip) | `coordinator.py:900-906` |
| This cycle's completeness verdict for that class was not met | `assess_discovery_completeness()`, `coordinator.py:879-892` |

`verified-against-code` — mechanism documented at `device_removal.py:40-60`.

### 6.3 Refusal conditions

| Condition | Behavior | Cite |
|---|---|---|
| No coordinator, or `last_update_success` is False | **Refuse** — no healthy data to judge staleness against; an outage must not make every device look removable | `device_removal.py:424-427` |
| `_consecutive_update_failures != 0` | **Refuse** — a fetch failed this cycle and cached data is being served while `last_update_success` is still True. The table's absences are an outage, not a fresh observation | `device_removal.py:428-433` |
| Identifier never seen this session | Held to the **conservative battery-class window** (6 h) — its class is unknowable | `device_removal.py:58-60` |
| Per-parent battery clocks | One degraded inverter cannot block sibling battery cleanup | `device_removal.py:300-328` |

All rows: `verified-against-code`.

**Cold-start consequence:** battery-class deletions are refused for the first 6 observed *complete*
hours, and device-class for the first 15 observed *complete* minutes. An identifier never seen in a
whole complete observed window is deletable — that is exactly the stale-device case the feature
exists for (the #174 ghost inverter parked disabled after a hardware swap).

### 6.4 Related: setup-time registry pruning is a different mechanism

`_async_cleanup_removed_registry_devices` runs at setup and prunes serial/station trees proven
absent, guarded by a **liveness floor**: zero physical device roots is *not* proof of removal, so
it never prunes in that case (`verified-against-code` — `__init__.py:300-310`, `:1240`).

Do not conflate the two. The ledger governs *user-initiated* per-device deletion; the setup pass
governs orphan cleanup.
