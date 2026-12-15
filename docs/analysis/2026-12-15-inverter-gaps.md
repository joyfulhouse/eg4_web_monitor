# Inverter integration gaps, 2026-12-15, revision 1

**Decision.** Keep the parallel update hold. Preserve global controls with their existing meaning. Do not infer new schedule fields or control authority from a firmware suffix, SNA page, model label or readback. Ship the consumer gate before adopting the decoder in a published dependency.

This is an offline assessment of HA integration `24d3f5d5` (3.5.2-beta.2) and
[pylxpweb b18](https://github.com/joyfulhouse/pylxpweb/tree/01b004db0a079bd9c4416e66c938015e3b239592).
The proposed changes are HA `895cbe20` and [pylxpweb #426](https://github.com/joyfulhouse/pylxpweb/pull/426) at `9e97c14`.
Grades follow [the evidence rules](../../llmwiki/README.md). Implementation observations
are `verified-against-code`. Vendor behavior and reporter observations remain
`asserted-unverified` except for specific portal comparisons marked below.

## FAAB change impact

The [preflight at ef00a1a0](https://github.com/joyfulhouse/eg4_web_monitor/blob/ef00a1a0/docs/production/inverter-preflight-2026-12-14.md)
records adjacent April 2 and October 27 DEFAULT descriptions and their hashes.
2727 already includes New England, Meter485/PPL, phase labels, uneven-PV parallel
charging and switching/AC coupling fixes. The vendor gives no migration defaults,
register changes or rollback guarantee. Scope is the type-6 offers for 18kPV and
FlexBOSS21. Do not transfer it to CHAA, ACAB, XP or GridBOSS firmware.

| Area | 2727 baseline and 2A2B delta | HA gap and acceptance test |
|---|---|---|
| Forced discharge | On-grid cutoff gives way to the forced-discharge cutoff during forced discharge. | Compare H105, H83 and EPS H125 separately. With 30% on-grid and 15% forced, the new rule could discharge deeper. Reverse them and it could stop earlier. Replay active and inactive windows, SOC and voltage regimes. Do not copy one threshold over another. |
| Parallel grid protection | Synchronization added. Winner and mixed-version behavior unspecified. | Keep member-specific snapshots of approved profiles and protection parameters. Flag divergent peers, unknown owner and partial data. Require installer review of post-upgrade differences. Never fan out a group write. |
| Recovery | New offsets delay restart after discharge cutoff and charge stop. | Model cutoff plus offset and stop minus offset independently. Record units, defaults and equality behavior before adding controls. Test just below, at and above each boundary. Existing recovery feature flags cannot identify the new fields. |
| Period limits | AC charge, PV charge and forced discharge gain independent start and stop SOC or voltage per period. | Current time entities edit boundaries. Global H160/H67, H227 and H83 cannot encode a period matrix. Compare distinct periods, overnight, disabled, overlapping and migrated windows in each regime. Require a confirmed per-period binding before edits. |
| Smart load | Three configurable periods added. | The inverter Smart Load panel has SOC, voltage and start PV power controls. No matching three-period schedule in the HA table. Check migrated enable state and overlaps with external automations. Keep GridBOSS smart ports separate (#629). |
| AC coupling | Start threshold constrained by system charge limit. | Compare the start setting and current system limit in matching units. Capture conflicts, refresh after rejection, avoid auto-reordering writes or silently clamping. Test equality, above-limit and stale peer values. |
| Busbar PCS | Ampere rating should persist across restart. | No dedicated persistence check found in the inverter controls. Compare approved rating and fresh post-restart read per member, without rewriting on reconnect. |
| LCD | Remote LCD upgrade reliability improved. | No evidence the offer carries an LCD image. Record independent component versions and verify fresh telemetry after restart. |

Derivation follows `number.py` (cutoffs, AC Couple and Smart Load specs),
`const/modbus.py::SCHEDULE_TIME_TYPES`, `time.py::_schedule_supported`,
`select.py`, `switch.py`, and b18 `registers/inverter_holding.py`.
The schedule table covers AC charge, AC First, forced charge/discharge,
peak shaving, generator charge and off-grid windows, with distinct family gates.
The absence of an HA entity does not establish absence of a firmware feature.

**Upgrade handoff.** The recorded beta.1/b16 sample used one application image
but Para375 on 18kPV and Para075 on FlexBOSS21. Preserve case and per-device
selection. Both eligibility calls returned success with `warnParallel`. The
portal's on-grid branch requests EPS disablement and warns about manual
re-enablement. An off-grid choice is installation-specific. The offline replay
stopped both starts and simulated allowed one- and two-step transfers including
intermediate 2A27. No transfer, sequencing, interruption recovery or EPS
restoration was demonstrated on hardware. [#762](https://github.com/joyfulhouse/eg4_web_monitor/issues/762)
and [library #424](https://github.com/joyfulhouse/pylxpweb/issues/424) own operator
confirmation and recovery. Verify both component versions, backup independently
of HA, grid protection, member settings, faults and fresh samples before
unattended automation resumes.

## Identification and measurements

| Primary evidence | Disposition |
|---|---|
| [#760 capture](https://github.com/joyfulhouse/eg4_web_monitor/issues/760#issuecomment-7725545883), CHAA-0606, dongle, grid absent | Exact H19 16390 (0x4006). H0/H1 6885/1 combine to 0x00011AE5, matching portal frame 5RoBAA== and rating field 7. Display SNA PRO-EU 6.5K for that rating. No inferred kW ceiling, US split-phase or XP controls. |
| [#740 follow-up](https://github.com/joyfulhouse/eg4_web_monitor/issues/740#issuecomment-7725395601), [#739](https://github.com/joyfulhouse/eg4_web_monitor/issues/739) | Two physical 6000XP units, H19 38 and rating 6. b18 already resolves EG4-6KXP at runtime. LOCAL reused the stored EG4-12KXP label. Correct that exact mismatch after a good live read for a sole owning entry. Preserve user names, serial, history and config. Stored labels can recur during static startup. No general rating-6 remap. [#741](https://github.com/joyfulhouse/eg4_web_monitor/issues/741) concerns a separate shared-bank topology issue. |
| [#612 cloud discovery](https://github.com/joyfulhouse/eg4_web_monitor/issues/612#issuecomment-5553029460) and [acceptance](https://github.com/joyfulhouse/eg4_web_monitor/issues/612#issuecomment-6348434438) | ACAB-0C0A GEN-LB-EU 3.6K reports 20. b13 and later recognize LXP. Preserve code 20 and exact 2102 for [#659](https://github.com/joyfulhouse/eg4_web_monitor/issues/659). No masking high bits, new rating table or claim of reporter acceptance. Consumption remains separate. |
| [#730](https://github.com/joyfulhouse/eg4_web_monitor/issues/730#issuecomment-7724262204), [#725](https://github.com/joyfulhouse/eg4_web_monitor/issues/725), [#726](https://github.com/joyfulhouse/eg4_web_monitor/issues/726), [#731](https://github.com/joyfulhouse/eg4_web_monitor/issues/731) | Two dongles and one cloud entry can compete over serial and group IDs. beta.2 Repairs warns of overlaps. Check ownership, membership completeness and independent banks before interpreting aggregate SOC. A partial group cannot represent all peers. The 12000XP reporter says settings do not sync. Never infer sync from the FAAB notes. |

**#760 fixture.** At 0, 21 and 42 seconds the tuples (I20, I21, I22, I127, I128)
were (2301, 10048, 4172, 6760, 0), (2301, 10048, 4172, 6782, 0) and
(2301, 10048, 4172, 6803, 0). Portal vepsr 2301 gives 230.1 V
(`portal-correlated`), feps 5000 and peps 320. Do not invent corresponding raw
frequency or power samples. I127 advances by 43 in 42 seconds. Its meaning
and that of I21/22 remain unknown. Suppress S/T and L1/L2 EPS voltages.
Validate R against the existing 300 V ceiling and preserve raw SOC/SOH,
temperature, power and other canaries. Test combined and individual reads,
bad frames retaining the last good value and adjacent unknown codes.
b18 alone still rejects the sample before HA sees it. No recommendation to
turn off validation. Cross-check grid-present operation and other firmware
before extending this profile.

The [original report](https://github.com/joyfulhouse/eg4_web_monitor/issues/760)
compares the SNA Remote Set page with AC charge disabled, zero AC windows,
100% end, 46.4/48.0 V, 15% on/off-grid and forced cutoffs, 42 V on/off-grid,
101% system/forced charge, 0 forced power, 00:00-23:59 and 140 A limits.
These are `portal-correlated` reads. No AC First H152-157 raw sample was
supplied. Keep that read expansion and writes pending independent evidence.

## Write review and next evidence

| Surface | Decision and remaining risk |
|---|---|
| Control creation | In HA `utils.py::is_supported_control_model`, a name alone, unresolved family, configured substitute or model fallback cannot create number, switch, select or schedule controls. Cross-check a supplied raw code against the library. Gate clear buttons separately. Keep sensor inference visible. Test stale entities and late changes in `tests/test_model_write_safety.py` and `tests/test_control_discovery.py`. |
| Off-grid schedules and charging | [#331](https://github.com/joyfulhouse/eg4_web_monitor/issues/331), [#332](https://github.com/joyfulhouse/eg4_web_monitor/pull/332), [#563](https://github.com/joyfulhouse/eg4_web_monitor/issues/563) and [#295](https://github.com/joyfulhouse/eg4_web_monitor/issues/295) distinguish the XP H160/H161 window from hybrid H160/H67. Suppress XP H67, AC Charge toggle and grid-tied forced schedules. Cloud schedule clears can partially succeed. Refresh every boundary on failure. Preserve the protected cloud route and pure-local refusal where no safe local route exists. |
| Routing | Audit `_create_number_entities`, switch working modes, selects, time gates and clear buttons through `async_write_with_cloud_fallback`, direct cloud calls, coordinator named/raw/register paths and library setters. [#476](https://github.com/joyfulhouse/eg4_web_monitor/issues/476), [#558](https://github.com/joyfulhouse/eg4_web_monitor/issues/558), [#570](https://github.com/joyfulhouse/eg4_web_monitor/issues/570) explain why an ACK plus readback cannot establish semantics. Review protected settings including active H234 separately from an idle duration preference. This gate does not sandbox direct library calls or certify every existing write. |
| Cutoff range | [#603](https://github.com/joyfulhouse/eg4_web_monitor/issues/603) challenged the ceiling. [#713](https://github.com/joyfulhouse/eg4_web_monitor/issues/713#issuecomment-6832023613) reports success below 5% after the 5% observation. H105 already permits 0-100 in HA and b18. No universal zero-floor acceptance or cross-model relative rule follows. [#668](https://github.com/joyfulhouse/eg4_web_monitor/issues/668) reports refusal below the off-grid cutoff. Keep rejection visible and test equality and both orderings offline. |
| Verification | For each proposed write require a model, firmware, route, units, field binding, controlled before/after comparison and independent semantic effect. Include negative cases for missing evidence, stale identity, link loss, fallback and partial writes (#724). Preserve existing controls on positively detected devices. |

## Beta.4 follow-through

[Manual labels](manual-model-selection-v1.md) are now available for unidentified
units. The single-phase validation fix ships with pylxpweb 0.10.0b20.
[Quick Charge](../CONFIGURATION.md) gained a narrow LOCAL exception for #745.
The [firmware comparison](../production/inverter-preflight-2026-12-14.md)
records the earlier production preflight. The subsequent Repairs flow and
recovery checks were tested with simulated transfers.
