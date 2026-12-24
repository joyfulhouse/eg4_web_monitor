---
type: Research
title: "Open hardware and firmware questions"
description: "What evidence would resolve each open hardware question."
canonical-for: evidence-needed-to-resolve-open-hardware-and-firmware-questions
sources:
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/668
  - resource: docs/reference/firmware/FIRMWARE_ACQUISITION.md
  - resource: docs/reference/firmware/OFFGRID_GENERATOR_REGISTERS.md
  - resource: docs/reference/firmware/OFFGRID_EPS_REGISTERS.md
  - resource: docs/reference/firmware/HYBRID_EPS_REGISTERS.md
  - resource: docs/DATA_MAPPING.md
  - resource: docs/audits/2026-08-02-register-race-performance-audit.md
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/670
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/705
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/760
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/760#issuecomment-7833299587
verified-against: 9f6d6e2
# GridBOSS threshold-regime row reviewed against PR #639 on 2026-10-20;
# unrelated rows retain the pin above. The GridBOSS remote-start row (#705),
# added 2026-12-18, cites no code; its owner gridboss.md carries the pins.
# SNA PRO-EU #760 section: reporter captures to 2026-12-18.
# H66, H20 and 6000XP image rows: added or changed 2026-12-22; their owner registers.md carries the pins.
last-verified: 2026-12-18
---

# Open hardware and firmware questions

This page owns only unanswered questions and the evidence needed to close them. [registers.md](registers.md#must-not-regress-register-claims) owns every refuted or must-not-regress register claim; [the contradictions ledger](../60-history/open-contradictions.md) owns cross-chapter conflicts. Unknowns remain family-scoped, gated, or unexposed.

## Required unresolved list

| Open question | Current boundary and durable basis | Current grade | Evidence that would settle it |
|---|---|---|---|
| What is the exact OTA per-record checksum/key algorithm, and what bytes/variant does the final integrity field cover? | Record position and model dependence are established, but the algorithm is not. [`FIRMWARE_ACQUISITION.md`](../../docs/reference/firmware/FIRMWARE_ACQUISITION.md) and [firmware-re.md](firmware-re.md#checksum-status). | `asserted-unverified` | Parse multiple captures by actual record boundaries. Compare equal-payload blocks across model keys, then exhaustively test explicit coverage, byte order, polynomial, init, xor-out, reflection, and key-derivation hypotheses against every normal and final record. |
| Do a 6000XP C28x image and any 12kPV image validate under the corrected method? | The 6000XP ARM image is [decoded](firmware-re.md#known-good-artifact-boundaries). The portal lists no image of its own for the 12kPV ([`FIRMWARE.md`](https://github.com/joyfulhouse/pylxpweb/blob/f634bdfde672148efedb9ddfd77592e66db04430/docs/registers/live/FIRMWARE.md#other-families)). [`FIRMWARE_ACQUISITION.md`](../../docs/reference/firmware/FIRMWARE_ACQUISITION.md). | `asserted-unverified` | Retrieve portal `appLocalUpdate` images; retain metadata/hash; validate ARM vector/load base or C28x MSB-first entry, opcode population, and in-image call targets; publish the exact family/version boundary. |
| Is H110 b14 Green/Off-Grid Mode on 12000XP and 6000XP? | The current family-scoped grade is in [the H110 map](registers.md#h110-safe-bit-map); off-grid portability is unresolved. Issue #476 is the durable 18kPV observation. | `lineage-inferred` | On each family and recorded component firmware, perform one authorized named toggle, capture the complete H110 raw before/after word and XOR, verify intended behavior, restore the original word, and pass the production health check. |
| What are the still-unknown H110 bits? | The register page is the sole owner of accepted, unknown, and refuted positions. [H110 map](registers.md#h110-safe-bit-map); [register audit](../../docs/audits/2026-08-02-register-race-performance-audit.md). | `asserted-unverified` | For one named setting at a time, capture family/firmware/action/full-word before/after/behavior/restore. Never assign a name from proximity or an ACK. |
| What are the still-unknown H179 bits? | See the sole current status in the [H179 map](registers.md#h179-safe-bit-map) and the [register audit](../../docs/audits/2026-08-02-register-race-performance-audit.md). | `asserted-unverified` | Capture one named setting’s full H179 delta, behavior, and clean restore on each applicable family; identify the exact portal parameter. |
| What are the still-unknown H233 bits, and which families implement them? | See the [H233 map](registers.md#h233-safe-bit-map) and [off-grid access boundary](registers.md#h233-off-grid-access-boundary); LOCAL rejection and applicability remain family-dependent. | `asserted-unverified` | Capture one named action per bit with the complete proof tuple, explicitly preserve the raw request and exception response for any family rejection, and preserve atomic read-modify-write around the shared word. |
| Is H66 a percentage on the 12000XP and 6000XP? | [Units that differ](registers.md#units-that-differ-between-families). The control still shows kW. | `inferred` | The unit shown beside the setting in an owner's portal, or the charge power measured at two settings the owner uses anyway. Tracked in [#817](https://github.com/joyfulhouse/eg4_web_monitor/issues/817). |
| What does `0x02` in the high byte of H20 mean on LXP-LB-BR, and what do the modes do on an XP? | [H20 per model](registers.md#h20-per-model). | `asserted-unverified` | For the LXP-LB-BR, an EAAB-2A2B image or the same read on units with other wiring. For the XP, the DSP code or an owner's observation of the PV inputs at modes 0, 3 and 4. |
| Where is genuine off-grid generator power? | The known exclusions and family split are in [registers.md](registers.md#must-not-regress-register-claims); I17 and I27 are only candidates. [`OFFGRID_GENERATOR_REGISTERS.md`](../../docs/reference/firmware/OFFGRID_GENERATOR_REGISTERS.md). | `asserted-unverified` | During an authorized generator start/load/stop sequence, capture complete raw FC04 blocks, portal generator/load flows, voltage/frequency, and an independent signed real-power meter; then trace the matching producer to FC04. |
| What do individual off-grid I124-I126 bits mean? | Word structure and known-written positions do not establish user-facing meanings. [`OFFGRID_GENERATOR_REGISTERS.md`](../../docs/reference/firmware/OFFGRID_GENERATOR_REGISTERS.md). | `asserted-unverified` | Correlate one device-state transition at a time with raw words, then trace the controlling condition for each writer in a validated image. Do not name bits from position alone. |
| What unit does I210 use on each supporting firmware? | The present seconds annotation conflicts with other source material. [`register audit`](../../docs/audits/2026-08-02-register-race-performance-audit.md). | `lineage-inferred` | Start a known-duration quick-charge session; sample raw I210 and wall clock at fixed cadence through zero on the same firmware; repeat after idle/reboot. |
| Is I153 signed for reverse AC-couple flow? | The role is traced; reverse-flow signedness is not. [`OFFGRID_GENERATOR_REGISTERS.md`](../../docs/reference/firmware/OFFGRID_GENERATOR_REGISTERS.md) and [register audit](../../docs/audits/2026-08-02-register-race-performance-audit.md). | `asserted-unverified` | Observe safe bidirectional AC-couple flow and compare raw U16/decoded values with an independent signed reference, including the sign boundary if safely reachable. |
| Which SOC or voltage thresholds does GridBOSS firmware apply? | [Issue #670](https://github.com/joyfulhouse/eg4_web_monitor/issues/670) tracks the evidence gap. PR #639 records the portal greying Smart Load voltage fields while the attached FlexBOSS21 reported voltage control. `const/midbox.py` records the tested GridBOSS IAAB-1300 evidence. The integration configuration selects displayed controls; inverter H179 cannot establish GridBOSS effectiveness. | `asserted-unverified` | On an authorized test installation, correlate vendor control mode, GridBOSS register snapshots, inverter charge/discharge regimes, and independently observed port switching across SOC/voltage thresholds; restore the original configuration. |
| Where does dormant GridBOSS UART4 route externally? | Firmware establishes dormancy, not PCB routing. [gridboss.md](gridboss.md#what-firmware-cannot-answer). | `asserted-unverified` | Trace continuity from MCU pins through any transceiver to connector/test pads, obtain a schematic, or—only with separate authorization—scope purpose-built diagnostic firmware. |
| Which portal request does GridBOSS Remote Turn On/Off send, and what do H224/H225 store locally? | The H225 read name is known, but the write request is not, and two portal mechanisms are candidates. Owner: [GridBOSS generator settings](gridboss.md#generator-settings-and-remote-start-705). | `asserted-unverified` | A browser DevTools Network capture of the portal toggling Remote Turn On/Off on and then off, with credentials, cookies and serials redacted. It must show the endpoint, every form field, and the response, plus one captured portal save of a generator charge setting for comparison. For local storage: dongle reads of H224-H228 before and after one portal change, restored afterwards. |

## Secondary questions

| Open question | Current boundary and durable basis | Current grade | Evidence that would settle it |
|---|---|---|---|
| What is the complete GridBOSS ARM load base/section map, and is there a separately addressed DSP partner? | The portal lists POWER_HUB but the full mapping is not validated. [`FIRMWARE_ACQUISITION.md`](../../docs/reference/firmware/FIRMWARE_ACQUISITION.md). | `asserted-unverified` | Back-solve the base from vectors/self-loop, validate code/RAM-pointer density and literals, then enumerate portal components for a paired DSP image. |
| What are the physical meanings of hybrid I21/I22 and I131? | Decoded structures exist, but physical labels remain unresolved. [`HYBRID_EPS_REGISTERS.md`](../../docs/reference/firmware/HYBRID_EPS_REGISTERS.md). | `asserted-unverified` | Capture simultaneous DSP/raw words, per-leg voltage/current/power, event transitions, and independent meter/GridBOSS peers. |
| Do GB-I50-I51 and GB-I84-I87 accumulate generator energy? | Current decoder labels are unestablished. [`DATA_MAPPING.md`](../../docs/DATA_MAPPING.md). The [#658 portal evidence owner](../30-portal-api/schemas-and-scaling.md#gridboss-generator-energy-658) records candidate field names without assigning registers or leg semantics. | `asserted-unverified` | Run a connected generator long enough to increment daily/lifetime energy; compare raw words, portal runtime/export, and an independent meter. |
| Are inherited I60-I63 fault/warning bit names correct? | Word locations are mapped; individual names lack controlled injection. [`DATA_MAPPING.md`](../../docs/DATA_MAPPING.md). | `lineage-inferred` | Observe naturally occurring safe events or use a factory simulator; never deliberately create hazardous production faults. |
| When does I69-I70 reset? | Seconds are `portal-correlated`; reset semantics are absent from the durable evidence. [`DATA_MAPPING.md`](../../docs/DATA_MAPPING.md). | `asserted-unverified` | Record the U32 series across separately authorized ARM reboot, inverter reboot, replacement, and power-cycle cases. |

Closing an item requires updating [registers.md](registers.md) with the tested family, raw evidence, restore result where writable, and the weakest defensible grade. Record component firmware as scope metadata when available; if it is unrecorded, limit the conclusion to the tested unit. A unit fixture cannot close a hardware question.

## LXP AC charge acceptance (#668)

The [register keeper](registers.md#lxp-lb-eu-12k-ac-charge-evidence-668) owns the
observations and grades. The exact LXP-LB-EU 12K / FAAB-2525 H160 write contract
and strict H67/H160 ordering remain `asserted-unverified` from
[the reporter](https://github.com/joyfulhouse/eg4_web_monitor/issues/668#issuecomment-6314749036).
Before exposing a writable start control on this model, obtain an official-client
write binding or an authorized named-control capture with raw H160/H67/H161/H227
before/after values and restoration, meeting the README write-access rules.
Before adding validation, establish accepted/rejected boundaries (including equality),
mode dependence and sentinel behavior on this exact firmware. A readback alone
proves storage, not charge behavior. Preserve unknown values and independent
AC-couple controls. No universal discharge-cutoff rule follows from this report.

Acceptance also needs the intended PredBat entity/unique ID and confirmation that
the requested automation requires AC-charge stop rather than System Charge SOC
Limit. Keep #668 open; the exception normalization and optimistic rollback were
already fixed by #673. No new live test is authorized by this evidence checklist.

## SNA PRO-EU control evidence (#760)

The [register keeper](registers.md#sna-pro-eu-65k-holding-evidence-760) owns the
observations. H19 16390 has no control family. The fix is not to map it to
`EG4_OFFGRID`: that family also brings split-phase handling and XP-specific
behavior, including H160/H161 AC-charge start/end SOC, H67 suppression and the
quick-charge routes, none of which is established for this single-phase unit. Support would
need a dedicated read-only profile first. Each control would then be enabled
separately, with only what that control's evidence covers. A control must meet
rung 1 of the README write-access ladder on this exact firmware before it ships:

1. **Field binding.** A read-only H0-H255 dump with the portal's field names.
   Supplied by the 2026-12-18 dump on CHAA-0606. It binds AC charge current to
   H168, among other fields. It does not settle the words the portal overlays with
   more than one map, and pylxpweb's two scales for H168 must be reconciled first.
2. **One controlled change per control.** The owner changes one setting from the
   vendor portal or app, never from HA. Capture a complete raw H0-H255 dump
   before and after, and confirm that only the expected word or bit changed, in
   the expected units.
3. **Restoration.** The original value is restored and a third dump matches the
   first.
4. **Independent effect.** Show that the setting changed behavior, for example
   observed charge current under an AC-charge-current change. Storage alone
   proves nothing (#476, #558).
5. **Scope.** Record the firmware string with every capture. Evidence from
   CHAA-0606 does not transfer to other firmware.

The H68/H152 minute-byte record covers steps 2 and 3 only in part. It changed
two settings at once (AC Charge T1 start and AC First T1 start, both to 23:05), so
it is not a single-control change and cannot say which setting drove which word.
It has a raw before, after and restore for those two words, but no full dumps and
no step 4. The reporter offers
steps 2-4 for AC charge start/end SOC (H160/H161) and AC charge current (H168).

This checklist authorizes no new live test. The owner decides whether to make
portal changes on their own system.
