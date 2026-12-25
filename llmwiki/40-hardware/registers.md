---
type: Reference
title: "Register ground truth"
description: "The register keeper. Per-row evidence grades for every inverter and GridBOSS register. Authoritative for any register question."
canonical-for:
  - inverter-and-gridboss-register-ground-truth
  - cloud-only inverter AC Couple End SOC value domain (101 and 255)
sources:
  - resource: https://github.com/joyfulhouse/pylxpweb/pull/457
  - resource: https://github.com/joyfulhouse/pylxpweb/pull/468
  - resource: https://github.com/joyfulhouse/pylxpweb/pull/470
  - resource: https://github.com/joyfulhouse/pylxpweb/pull/454
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/852
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/165
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/798
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/817
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/818
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/760
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/728
  - resource: pylxpweb@9a760c5:src/pylxpweb/clock/codec.py
  - resource: pylxpweb@9a760c5:docs/inverters
  - resource: docs/reference/firmware/re/REGISTER_MAP_LIVE_PROBE.md
  - resource: docs/reference/firmware/re/REGISTER_MAP_FROM_FIRMWARE.md
  - resource: custom_components/eg4_web_monitor/clock_discipline.py
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/760#issuecomment-7750889216
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/760#issuecomment-7763123445
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/760#issuecomment-7833299587
  - resource: docs/analysis/2026-12-15-inverter-gaps.md
  - resource: pylxpweb@fe501a3:src/pylxpweb/constants/scaling.py
  - resource: pylxpweb@fe501a3:src/pylxpweb/registers/inverter_holding.py
  - resource: pylxpweb@fe501a3:src/pylxpweb/constants/registers.py
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/768
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/pull/770
  - resource: https://github.com/joyfulhouse/pylxpweb/pull/427
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/713
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/668#issuecomment-6507853454
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/668
  - resource: docs/DATA_MAPPING.md
  - resource: "eg4_web_monitor issue #603 (reporter diagnostics, LXP-LB-US 10K): HOLD_DISCHG_CUT_OFF_SOC_EOD stored 95"
  - resource: "pylxpweb PR #322 / c78ab7e (0.10.0b7): H105 canonical ceiling 100"
  - resource: "pylxpweb PR #327 / 80e8221 (0.10.0b8): H207/H208/H218/H219 constants, five peak-shaving entity keys, and H208/H219 bounds"
  - resource: "pylxpweb@80e8221:src/pylxpweb/registers/inverter_holding.py H208 row: https://github.com/joyfulhouse/pylxpweb/blob/80e82214f72bdcbf3669ad60cf8826883fe9842d/src/pylxpweb/registers/inverter_holding.py#L1534-L1544"
  - resource: "pylxpweb@80e8221:src/pylxpweb/registers/inverter_holding.py H219 row: https://github.com/joyfulhouse/pylxpweb/blob/80e82214f72bdcbf3669ad60cf8826883fe9842d/src/pylxpweb/registers/inverter_holding.py#L1572-L1582"
  - resource: docs/reference/firmware/OFFGRID_GENERATOR_REGISTERS.md
  - resource: docs/reference/firmware/OFFGRID_EPS_REGISTERS.md
  - resource: docs/reference/firmware/HYBRID_EPS_REGISTERS.md
  - resource: docs/audits/2026-08-02-register-race-performance-audit.md
  - resource: custom_components/eg4_web_monitor/base_entity.py
  - resource: custom_components/eg4_web_monitor/const/device_types.py
  - resource: custom_components/eg4_web_monitor/number.py
  - resource: custom_components/eg4_web_monitor/switch.py
  - resource: custom_components/eg4_web_monitor/utils.py
  - resource: memory/issue-476-green-mode-bit14.md
  - resource: memory/live-write-window-findings.md
  - resource: memory/issue-258-battery-rr-reg96-unreliable.md
  - resource: memory/soc-charge-limit-101-top-balance.md
  - resource: memory/cloud-raw-register-write-broken.md
  - resource: memory/voltage-param-scaling-cloud-vs-local.md
  - resource: memory/quick-charge-local-control-registers.md
  - resource: pylxpweb@204b95d:src/pylxpweb/devices/inverters/base.py
  - resource: pylxpweb@204b95d:src/pylxpweb/transports/data.py
  - resource: pylxpweb@204b95d:src/pylxpweb/transports/dongle.py
  - resource: pylxpweb@204b95d:src/pylxpweb/transports/_canonical_reader.py
  - resource: pylxpweb@204b95d:src/pylxpweb/registers/__init__.py
  - resource: pylxpweb@204b95d:src/pylxpweb/constants/registers.py
  - resource: https://github.com/joyfulhouse/pylxpweb/issues/242
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/559
  - resource: https://github.com/joyfulhouse/pylxpweb/pull/270
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/570
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/pull/569
  - resource: https://github.com/joyfulhouse/pylxpweb/issues/271
  - resource: https://github.com/joyfulhouse/pylxpweb/issues/272
  - resource: https://github.com/joyfulhouse/pylxpweb/pull/273
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/766
verified-against:
  # #766 H68 rows only: base 392d303 plus the #766 change set, pylxpweb 0.10.0b20 (fe501a3). Other claims retain their pins.
  # #766 pylxpweb citations rechecked at v0.10.0b22 (767a08b): SCHEDULE_CONFIGS, pack_time, the H68 row, decode_firmware_from_registers, InverterModelInfo and RegisterDataMixin.write_parameters are unchanged since fe501a3, so those pins stand.
  # #745 Quick Charge only, eg4_web_monitor 4b05642 and pylxpweb 0.10.0b19. Other claims retain their pins.
  # Re-pinned at the 2026-09-04 beta.16 release cut: eg4_web_monitor main
  # is 1d09823 and pylxpweb tag v0.10.0b9 is f3ced1a. The pylxpweb delta
  # since 80e8221 touches only transport, CI and release files (#326,
  # #329 / PR #330), so no register definition, semantic, or evidence
  # grade changed.
  # Re-pinned at the 2026-09-02 beta.15 release cut: PR #608 merged as
  # 5092b5b and pylxpweb PR #327 merged as 80e8221 (released in 0.10.0b8).
  # Re-pinned at the 2026-09-02 beta.14 release cut: PR #605 merged as 041032f.
  # The pin is commit-only per _conventions.md (machine tooling passes it to
  # git show) and covers the pre-existing claims, verified at e9853eb
  # (v3.5.1-beta.12 mainline, contains the PR #569 routing). Rows
  # describing the #570 sweep-extended routing (H227/H234 shipped-path notes,
  # the H22 row, the cloud-only scalar set, the H233 boundary and
  # schedule-write routing rows) are licensed PER CLAIM by their inline
  # PR #600 / issue #570 citations (the durable artifact — the PR diff
  # survives branch deletion; embedded SHAs staled twice in review).
  # Re-pinned at the 2026-08-30 release cut: PR #600 merged as d8e2027, so
  # the sweep-extended rows now verify at the mainline pin below (inline
  # PR #600 / issue #570 citations remain as provenance). pylxpweb was
  # ab87902 (0.9.39b11) until the 2026-09-02 #603 ingest moved it to
  # c78ab7e (0.10.0b7), then to 80e8221 (0.10.0b8) for the complete
  # Grid Peak Shaving library surface. Holding-definition deltas from
  # ab87902 to c78ab7e (git diff ab87902..c78ab7e --
  # registers/inverter_holding.py): H105
  # ceiling 90 -> 100 (PR #322, this ingest); H66 max 15000 -> 10000 and
  # H160 min 0 -> 1 (PR #273 for #271/#272 — already carried per claim by
  # the H66/H160 rows below and shipped family-scoped in the integration).
  # The c78ab7e..80e8221 holding-definition delta adds entity keys for
  # H207/H208/H218/H219/H232 and 40.0-64.0 V bounds to H208/H219; register
  # semantics and their portal-correlated grades are unchanged. The H208/H219
  # rows in src/pylxpweb/registers/inverter_holding.py state that these bounds
  # are a maintainer-chosen guard with no firmware/portal bound captured, so
  # `verified-against-code` attests only that the rows carry the bounds, not
  # that the window is hardware-correct (see the two pinned blob sources).
  # Inline ab87902 blob links on older rows remain valid historical URLs.
  eg4_web_monitor: 1d09823
  pylxpweb: f3ced1a
# H116 portal zero-bound evidence refreshed 2026-10-20 against issue #628.
# Issue #668 subsection rechecked at cb7b6c8 on 2026-10-22; other claims retain their pins.
# H105 floor evidence rechecked against #713 and the 2026-10-29 #668 comment;
# earlier code claims retain their existing pins.
# H234-on-CCAA section added 2026-12-09 from an owner capture; other claims retain their pins.
# H99 row and the H22 reported-sensor note added 2026-12-18 against pylxpweb fe501a3 (v0.10.0b20) and the #626/#617 read-only sensor change set; other claims retain their pins.
# AC Couple End SOC keeper note added 2026-12-17 from #768 attachments, verified against PR #770 (#768)
# and pylxpweb fe501a3 (0.10.0b20) plus pylxpweb PR #427 (merged as 873c53c, released in
# v0.10.0b21 on 2026-12-18); other claims retain their pins.
# Its grades were narrowed 2026-12-18 after the PR #770 review, rechecked against the #768 screenshot
# and diagnostics.
# SNA PRO-EU #760 section: reporter captures to 2026-12-18, pylxpweb fe501a3; other claims retain their pins.
# H68 tested-unit rows and the #766 schedule-routing exception added 2026-12-18; accounting recomputed.
# H12-H14 rows added 2026-12-18 for #728 Phase 0 against pylxpweb 9a760c5 (v0.10.0b23) and the
# fix/728-clock-observe change set (base a12d55e); accounting recomputed. Other claims retain their pins.
# Accounting rechecked 2026-12-21 at eg4_web_monitor 88e1985: the awk audit prints 459 claims, 45 proven,
# matching the banner and table; tests/test_llmwiki_register_accounting.py now gates it (#786).
# The refreshed date applies only to that accounting check; other claims retain their pins.
# H75 and H201 rows changed 2026-12-25 for #617 against pylxpweb v0.10.0; accounting recomputed (461 claims, 45 proven).
# Other claims retain their pins.
# Model-family section added 2026-12-22 from pylxpweb #468 and #470 (b0d667a) and #454 (f634bdf); the scope of
# the H66, H67, H74 and I171-I173 rows narrowed in the same change. No claim count or grade changed.
# H160 row for the 18kPV with type code 44 added 2026-12-24 (#859); accounting recomputed. Other claims retain their pins.
# "EPS energy per leg" added 2026-12-24 (#852) from the issue's readings; other claims retain their pins.
last-verified: 2026-12-25
---

# Register ground truth

> **Audited result: 45 of 461 counted current register claims are proven: 33 `firmware-proven` + 12 `hardware-toggle-proven` = 45; 33 + 12 + 280 `portal-correlated` + 134 `lineage-inferred` + 2 `inferred` = 461.** The arithmetic and row contributions are reproducible from the audit command below; this accounting assertion is `asserted-unverified`, not a code-behavior claim. Register semantics retain their own row grades.

This page is canonical for register semantics and evidence status. **When it conflicts with [`docs/DATA_MAPPING.md`](../../docs/DATA_MAPPING.md), this page wins.** `DATA_MAPPING.md` remains a useful implementation/derivation source, but its names and derivations are subordinate to the family scope, evidence grade, and status recorded here.

The grade vocabulary is owned by the [llmwiki evidence-grade legend](../README.md#evidence-grade-legend); this page does not redefine it. The register-annotation ladder in that legend applies here. In particular, `hardware-toggle-proven` requires a named action on the target family, a captured pair of raw integer register words before and after, and successful restoration. Scaled engineering values are not raw captures and must not be back-computed into one. Component firmware is scope metadata: when it was not recorded, the claim is limited to the tested unit. `refuted` is recorded only in the **Status** column; the **Evidence** column grades the evidence that disproves the historic claim.

## Auditable accounting

| Evidence | Count | Proven? |
|---|---:|:---:|
| `firmware-proven` | 33 | yes |
| `hardware-toggle-proven` | 12 | yes |
| `app-write-path-proven` | 0 | no |
| `portal-correlated` | 280 | no |
| `lineage-inferred` | 134 | no |
| `inferred` | 2 | no |
| `verified-against-code` | 0 | no |
| `asserted-unverified` | 0 | no; candidate rows are excluded |
| **Current total** | **461** | **45 proven (9.8%)** |

The `Claim count` column is the machine-checkable contribution. One separately named semantic is one claim; a U32 low/high pair is one; family-specific meanings are separate; a compound packed-word contract is one claim unless its bits are separately exposed as independent semantics. Structural-only, candidate, unknown, and `asserted-unverified` rows contribute zero. Refuted historic labels are outside the counted ledger. The markers around the ledger allow an `awk -F'|'` sum of column 7 to reproduce every subtotal.

From the repository root, this prints the exact grade subtotals and total used above. `tests/test_llmwiki_register_accounting.py` recomputes the ledger the same way (ASCII whitespace only, as `LC_ALL=C` awk) and fails when the banner or this table no longer matches it, so a row added to the ledger must update both ([#786](https://github.com/joyfulhouse/eg4_web_monitor/issues/786)):

```sh
LC_ALL=C awk -F'|' '/counted-ledger:start/{on=1;next}/counted-ledger:end/{on=0} on && /^\|/ && $7 ~ /^[[:space:]]*[0-9]+[[:space:]]*$/ {g=$5;c=$7;gsub(/[`[:space:]]/,"",g);gsub(/[[:space:]]/,"",c);n[g]+=c;t+=c} END{for(g in n)print g,n[g];print "TOTAL",t}' llmwiki/40-hardware/registers.md | sort
```

## Notation

| Prefix | Register space | Access | Evidence | Status |
|---|---|---|---|---|
| `I` | Inverter input, FC04 | Read-only | `verified-against-code` | current |
| `H` | Inverter holding, FC03 to read | Potentially writable by FC06/FC16 or portal controls | `verified-against-code` | current |
| `GB-I` | GridBOSS input, FC04/device type 50 | Read-only | `verified-against-code` | current |
| `GB-H` | GridBOSS holding | Potentially writable | `verified-against-code` | current |

Pinned code anchors for this notation are the `registers/__init__.py` exports [`INVERTER_INPUT_REGISTERS`](https://github.com/joyfulhouse/pylxpweb/blob/204b95d/src/pylxpweb/registers/__init__.py#L104-L123), [`INVERTER_HOLDING_REGISTERS`](https://github.com/joyfulhouse/pylxpweb/blob/204b95d/src/pylxpweb/registers/__init__.py#L77-L100), and [`GRIDBOSS_REGISTERS`](https://github.com/joyfulhouse/pylxpweb/blob/204b95d/src/pylxpweb/registers/__init__.py#L46-L72); [`dongle.py::MODBUS_READ_HOLDING` / `MODBUS_READ_INPUT`](https://github.com/joyfulhouse/pylxpweb/blob/204b95d/src/pylxpweb/transports/dongle.py#L73-L77) pins FC03/FC04. [`constants/registers.py::MIDBOX_REGISTER_TO_PARAM_KEYS`](https://github.com/joyfulhouse/pylxpweb/blob/204b95d/src/pylxpweb/constants/registers.py#L1072-L1098) pins the GridBOSS holding map, and [`DEVICE_TYPE_CODE_GRIDBOSS`](https://github.com/joyfulhouse/pylxpweb/blob/204b95d/src/pylxpweb/constants/registers.py#L1825) is 50.

Unless a row says signed, the current canonical decoder treats it as unsigned. U32 values use the lower-address word as low word: `(high << 16) | low`. This decoding convention is `verified-against-code` at [`_canonical_reader.py::read_raw`](https://github.com/joyfulhouse/pylxpweb/blob/204b95d/src/pylxpweb/transports/_canonical_reader.py#L34-L82).

<!-- counted-ledger:start -->

## Inverter input-register ledger

| Register(s) | Current semantic | Scope | Evidence | Status | Claim count | Durable basis and qualification |
|---|---|---|---|---|---:|---|
| I0 | Device status / operating-state code | all | `lineage-inferred` | current | 1 | [`DATA_MAPPING.md` §2](../../docs/DATA_MAPPING.md#2-inverter-input-registers); enum details below. |
| I1/I2/I3 | PV1/PV2/PV3 voltage, 0.1 V | all | `lineage-inferred` | current | 3 | `DATA_MAPPING.md` §2 canonical map. |
| I4 | Battery voltage, 0.1 V | all | `lineage-inferred` | current | 1 | `DATA_MAPPING.md` §2 canonical map. |
| I5 low/high | SOC / SOH, 1% bytes | all | `lineage-inferred` | current | 2 | `DATA_MAPPING.md` §15.3 packed-byte implementation. |
| I7/I8/I9 | PV1/PV2/PV3 power, W | all | `lineage-inferred` | current | 3 | `DATA_MAPPING.md` §2 canonical map. |
| I10/I11 | Battery charge/discharge power, W | all; I11 entity off-grid-gated | `lineage-inferred` | current | 2 | `DATA_MAPPING.md` §2 canonical map. |
| I12/I13/I14 | Grid R/S/T voltage, 0.1 V | all; [I14 not on the 12000XP](#registers-that-are-missing-off-grid) | `lineage-inferred` | current | 3 | `DATA_MAPPING.md` §2 canonical map. |
| I15 | Grid frequency, 0.01 Hz | all | `lineage-inferred` | current | 1 | `DATA_MAPPING.md` §2 canonical map. |
| I16 | Inverter power, W | all | `lineage-inferred` | current | 1 | `DATA_MAPPING.md` §2 canonical map. |
| I17 | Rectifier power, not grid power, W | all | `portal-correlated` | current | 1 | `DATA_MAPPING.md` §9 plus off-grid DSP-block correlation; I17/I27 remain generator-power candidates only. |
| I18 | Inverter RMS current R/L1, 0.01 A | all | `lineage-inferred` | current | 1 | `DATA_MAPPING.md` §2 canonical map. |
| I19 | Power factor, special encoded-negative representation, 0.001 | all | `lineage-inferred` | current | 1 | Canonical decoder plus register audit; not conventional S16 or percent. |
| I20 | EPS R/aggregate voltage, 0.1 V | decoded off-grid and hybrid images | `firmware-proven` | current | 2 | [`OFFGRID_EPS_REGISTERS.md`](../../docs/reference/firmware/OFFGRID_EPS_REGISTERS.md) and [`HYBRID_EPS_REGISTERS.md`](../../docs/reference/firmware/HYBRID_EPS_REGISTERS.md). |
| I21/I22 | Decoded quantities whose physical meanings remain unknown | observed US split-phase images | `firmware-proven` | structural-only | 0 | Firmware disproves the old EPS S/T voltage labels; the replacement semantics remain unresolved. |
| I23 | EPS frequency, 0.01 Hz | decoded hybrid image | `firmware-proven` | current | 1 | `HYBRID_EPS_REGISTERS.md`. |
| I23 | EPS frequency, 0.01 Hz | other families | `lineage-inferred` | current | 1 | Broader canonical definition has no separate reviewed trace. |
| I24 | EPS active power, wire W; internal deciwatts ÷10 | decoded off-grid and hybrid images | `firmware-proven` | current | 2 | Both EPS firmware analyses. |
| I25 | EPS apparent power; whole VA off-grid, computed/clamped hybrid | decoded off-grid and hybrid images | `firmware-proven` | current | 2 | Both EPS firmware analyses; hybrid live accuracy remains unvalidated. |
| I26/I27 | Export/import power, W | all | `lineage-inferred` | current | 2 | `DATA_MAPPING.md` §2; I27 is only a generator-power candidate. |
| I28/I29/I30 | PV1/PV2/PV3 energy today, 0.1 kWh | all; [I30 is missing on the 12000XP](#registers-that-are-missing-off-grid) | `lineage-inferred` | current | 3 | Canonical register definitions. |
| I31 | Inverter output energy today, not PV yield, 0.1 kWh | all | `portal-correlated` | current | 1 | `DATA_MAPPING.md` energy comparison. |
| I32 | AC/grid charge energy today, `Erec_day`, 0.1 kWh | all | `lineage-inferred` | current | 1 | `DATA_MAPPING.md` §2; historic load-energy alias is refuted below. |
| I33/I34 | Battery charge/discharge energy today, 0.1 kWh | all | `lineage-inferred` | current | 2 | Canonical register definitions. |
| I35 | EPS energy today, 0.1 kWh | all | `lineage-inferred` | current | 1 | Canonical register definitions. |
| I36/I37 | Grid export/import energy today, 0.1 kWh | all | `lineage-inferred` | current | 2 | Canonical register definitions. |
| I38/I39 | Bus voltage 1/2, 0.1 V | all | `lineage-inferred` | current | 2 | `DATA_MAPPING.md` §2. |
| I40-I45 | PV1/PV2/PV3 lifetime-energy U32 pairs, 0.1 kWh | all; [I44-I45 are missing on the 12000XP](#registers-that-are-missing-off-grid) | `lineage-inferred` | current | 3 | Canonical register definitions. |
| I46-I47 | Inverter output energy lifetime, U32, 0.1 kWh | all | `lineage-inferred` | current | 1 | Not lifetime PV yield. |
| I48-I49 | AC/grid charge energy lifetime, `Erec_all`, U32, 0.1 kWh | all | `lineage-inferred` | current | 1 | Historic load-energy alias is refuted below. |
| I50-I51 | Charge energy lifetime, U32, 0.1 kWh | all | `lineage-inferred` | current | 1 | Canonical register definitions. |
| I52-I53 | Discharge energy lifetime, U32, 0.1 kWh | all | `lineage-inferred` | current | 1 | Canonical register definitions. |
| I54-I55 | EPS lifetime energy, U32, 0.1 kWh | all | `lineage-inferred` | current | 1 | Canonical register definitions. |
| I56-I57 | Grid export energy lifetime, U32, 0.1 kWh | all | `lineage-inferred` | current | 1 | Canonical register definitions. |
| I58-I59 | Grid import energy lifetime, U32, 0.1 kWh | all | `lineage-inferred` | current | 1 | Canonical register definitions. |
| I60-I61 | Inverter fault bitmap, U32 | all; LOCAL/HYBRID sensor | `lineage-inferred` | current | 1 | `DATA_MAPPING.md` §2; individual bit names lack controlled fault injection. |
| I62-I63 | Inverter warning bitmap, U32 | all; LOCAL/HYBRID sensor | `lineage-inferred` | current | 1 | Same evidence boundary as the fault word. |
| I64 | Internal temperature, signed two’s-complement °C | all | `lineage-inferred` | current | 1 | Canonical register definition. |
| I65/I66 | Radiator temperature 1/2, °C | all | `lineage-inferred` | current | 2 | Canonical register definitions. |
| I67 | Battery temperature; raw `0x007f` is the no-reading sentinel | all canonical families | `portal-correlated` | current | 1 | [`CHANGELOG.md` #348/#521](../../CHANGELOG.md) and [`register audit` MAP-01](../../docs/audits/2026-08-02-register-race-performance-audit.md#map-01--battery-temperature-is-mapped-but-cannot-become-an-entity). Live reproduction was not a controlled before/after induction, so this is not `hardware-proven`. Full keeper note below. |
| I68 | Battery-control temperature, 0.1 °C | all | `lineage-inferred` | current | 1 | Canonical register definition. |
| I69-I70 | Running time, U32 seconds | all | `portal-correlated` | current | 1 | Unit corroborated; reset behavior unproven. |
| I72/I73/I74 | Asserted direct PV1/PV2/PV3 current, 0.01 A | all | `asserted-unverified` | unresolved | 0 | [`register audit` MAP-01 vicinity](../../docs/audits/2026-08-02-register-race-performance-audit.md); live EG4 probes often return zero/garbage and integration derives P/V. |
| I75 | Inverter-measured battery current, 0.01 A | all | `lineage-inferred` | current | 1 | Canonical register definition. |
| I77 b0 | AC source: 0 grid, 1 generator | all | `portal-correlated` | current | 1 | `DATA_MAPPING.md` read-only diagnostics. |
| I80 | BMS communication/battery type, asserted 0 CAN / 1 RS485 | all | `lineage-inferred` | current | 1 | Canonical register definition. |
| I81/I82 | BMS charge/discharge current limits, 0.1 A | all | `lineage-inferred` | current | 2 | Canonical definitions; I81 scaling described as empirical. |
| I83/I84 | BMS charge-voltage reference / discharge cutoff, 0.1 V | all | `lineage-inferred` | current | 2 | Canonical register definitions. |
| I85-I94 | Opaque BMS status words | all | `asserted-unverified` | structural-only | 0 | [`DATA_MAPPING.md` input-register map](../../docs/DATA_MAPPING.md#2-inverter-input-registers) names only opaque status words; no word semantics are claimed. |
| I95 | Packed BMS charge/discharge-permission and force-charge-request bitmap | all | `portal-correlated` | current | 1 | `DATA_MAPPING.md` §7 cloud-boolean correlation; the current named bits are b0, b1, and b5. |
| I96 | Battery parallel count | all | `lineage-inferred` | current | 1 | Known unreliable with rotating banks; do not use it as slot capacity. |
| I97 | BMS-reported capacity, Ah | all | `lineage-inferred` | current | 1 | Canonical register definition. |
| I98 | BMS battery current, signed 0.1 A | all | `lineage-inferred` | current | 1 | Canonical register definition. |
| I99/I100 | BMS fault/warning fallback enums | all | `lineage-inferred` | current | 2 | Used when inverter I60-I63 is zero; descriptions are provisional. |
| I101/I102 | Maximum/minimum cell voltage, 0.001 V | all | `lineage-inferred` | current | 2 | Canonical register definitions. |
| I103/I104 | Maximum/minimum cell temperature, signed 0.1 °C | all | `lineage-inferred` | current | 2 | Canonical register definitions. |
| I105 | BMS update-state enum and b4 generator dry-contact indication | inverter scope | `lineage-inferred` | current | 2 | Canonical inverter definition; unrelated to GridBOSS smart-port mode. |
| I106 | BMS cycle count | all | `lineage-inferred` | current | 1 | Canonical register definition. |
| I107 | Inverter-sampled battery voltage, 0.1 V | all | `lineage-inferred` | current | 1 | Canonical register definition. |
| I108 | T1/BT board temperature, 0.1 °C | all | `lineage-inferred` | current | 1 | Modbus-only in current integration. |
| I109-I112 | Reserved T2-T5 temperature slots | all | `asserted-unverified` | structural-only | 0 | [`DATA_MAPPING.md` temperature map](../../docs/DATA_MAPPING.md#temperature-registers) and the canonical decoder reserve them; no sensor assignment is asserted. |
| I113 | Packed parallel-configuration word | all | `lineage-inferred` | current | 1 | `DATA_MAPPING.md` read-only diagnostics assign role, phase, and unit-number subfields; phase-source comparison conflicts. |
| I121/I122 | Generator voltage/frequency, 0.1 V / 0.01 Hz | decoded 12000XP/off-grid image | `firmware-proven` | current | 2 | [`OFFGRID_GENERATOR_REGISTERS.md`](../../docs/reference/firmware/OFFGRID_GENERATOR_REGISTERS.md). |
| I121/I122 | Generator voltage/frequency | other families | `lineage-inferred` | current | 2 | No separate reviewed firmware trace. |
| I123 | ARM-initialization counter modulo 65,536, nominal ~1 Hz | decoded 12000XP/off-grid image | `firmware-proven` | current | 1 | `OFFGRID_GENERATOR_REGISTERS.md`; not generator power. |
| I123 | Timer-structure field; exact writer/meaning unknown | 6000XP/off-grid | `asserted-unverified` | structural-only | 0 | `OFFGRID_GENERATOR_REGISTERS.md` comparison section. The `CCAA-xx15` image builds the word like the 12000XP, but no seconds counter or writer was found. |
| I123 | Multiplexed GEN-port power, low16 of signed DSP difference | decoded 18kPV/FlexBOSS hybrid image | `firmware-proven` | current | 1 | `OFFGRID_GENERATOR_REGISTERS.md` hybrid comparison. |
| I124 | High DSP metadata byte plus low ARM status byte | decoded 12000XP/off-grid image | `firmware-proven` | current | 1 | `OFFGRID_GENERATOR_REGISTERS.md`; not energy. |
| I125-I126 | One ARM-maintained U32 status word | decoded 12000XP/off-grid image | `firmware-proven` | current | 1 | Written positions known; individual meanings unknown. |
| I124 | Generator daily energy, 0.1 kWh | hybrid/LXP | `lineage-inferred` | current | 1 | Family-gated canonical definition. |
| I125-I126 | Generator lifetime energy, U32, 0.1 kWh | hybrid/LXP | `lineage-inferred` | current | 1 | Family-gated canonical definition. |
| I127/I128 | EPS L1/L2 voltage, 0.1 V | hybrid and off-grid | `portal-correlated` | current | 2 | `DATA_MAPPING.md` split-phase/live values. |
| I129/I130 | EPS L1/L2 active power, combined backup-path legs, W | decoded off-grid image | `firmware-proven` | current | 2 | `OFFGRID_EPS_REGISTERS.md`; not EPS-only load. |
| I129/I130 | EPS L1/L2 active power, W | decoded hybrid image | `firmware-proven` | current | 2 | `HYBRID_EPS_REGISTERS.md`. |
| I131/I132 | EPS L1/L2 apparent power, VA | decoded off-grid image | `firmware-proven` | current | 2 | `OFFGRID_EPS_REGISTERS.md`. |
| I131 | Sign-split directional DSP quantity, 0.1 power unit | decoded hybrid image | `firmware-proven` | current | 1 | `HYBRID_EPS_REGISTERS.md`; exact physical label remains unresolved, and old apparent-power label is refuted below. |
| I132 | Thresholded persistent event counter | decoded hybrid image | `firmware-proven` | current | 1 | `HYBRID_EPS_REGISTERS.md`; old L2 apparent-power label is refuted below. |
| I133/I134 | EPS L1/L2 energy today, 0.1 kWh | all | `lineage-inferred` | current | 2 | Canonical register definitions. Seen per leg only on the 12000XP, see [below](#eps-energy-per-leg). |
| I135-I138 | EPS L1/L2 lifetime-energy U32 pairs, 0.1 kWh | all | `lineage-inferred` | current | 2 | Canonical register definitions. Seen per leg only on the 12000XP, see [below](#eps-energy-per-leg). |
| I153 | AC-couple power, W; signedness unresolved | decoded off-grid image | `firmware-proven` | current | 1 | `OFFGRID_GENERATOR_REGISTERS.md` known-live dispatcher anchor. |
| I153 | AC-couple power, W | other families | `lineage-inferred` | current | 1 | Broader canonical mapping lacks separate reviewed traces. |
| I170 | Total output/load power, signed W | decoded 12000XP/off-grid image | `firmware-proven` | current | 1 | `OFFGRID_GENERATOR_REGISTERS.md` known-live dispatcher anchor. |
| I170 | Total output/load power, signed W | 6000XP, 12kPV, and other unreviewed images | `lineage-inferred` | current | 1 | Explicitly not `firmware-proven` outside the decoded 12000XP trace. |
| I171 | Inverter-served `Eload_day`, 0.1 kWh | EG4 hybrids; missing on the 12000XP (ceaa-0709); 6000XP and LXP not compared with a portal | `portal-correlated` | current | 1 | Exact per-inverter portal match; not whole-home consumption. A 12000XP answers 0 without an error: see [missing registers](#registers-that-are-missing-off-grid). |
| I172-I173 | Inverter-served `Eload_all`, U32, 0.1 kWh | as I171 | `portal-correlated` | current | 1 | Same evidence and scope as I171. |
| I188/I189 | Unimplemented/reserved dispatcher slots | decoded 12000XP/off-grid image | `firmware-proven` | current | 2 | `OFFGRID_GENERATOR_REGISTERS.md`; not generator-power candidates. |
| I190/I191 | Inverter RMS current S/T, 0.01 A | LXP three-phase | `lineage-inferred` | current | 2 | Canonical three-phase map. |
| I193/I194 | Inverter grid L1/L2 voltage, 0.1 V; zero on tested US hybrids | nominal all; observed 18kPV/FlexBOSS zero | `portal-correlated` | current | 2 | `DATA_MAPPING.md` live block comparison; portability unproven. |
| I195/I196 | Generator L1/L2 voltage, 0.1 V | decoded 12000XP/off-grid image | `firmware-proven` | current | 2 | `OFFGRID_GENERATOR_REGISTERS.md`. |
| I195/I196 | Generator L1/L2 voltage, 0.1 V | other families | `lineage-inferred` | current | 2 | Broader portable definition is inherited. |
| I197-I204 | Firmware-proven DSP source-block provenance; portable per-field semantics remain weaker | decoded 12000XP block | `firmware-proven` | structural-only | 0 | `OFFGRID_GENERATOR_REGISTERS.md`; excluded because this is not an established per-field semantic claim. |
| I210 | Quick-charge remaining; unit asserted as seconds | supporting inverters | `lineage-inferred` | unresolved | 1 | `memory/quick-charge-local-control-registers.md`; same-firmware wall-clock capture is still required. |
| I217-I222 | PV4/PV5/PV6 voltage and power | models with detected strings | `lineage-inferred` | current | 6 | Canonical extended definitions; feature-gated, not `hardware-proven`. |
| I223-I231 | PV4/PV5/PV6 daily and lifetime yield | models with detected strings | `lineage-inferred` | current | 6 | Canonical extended definitions; no cloud PV4-6 energy peers. |
| I232 | Smart-load power candidate, W | nominal all | `asserted-unverified` | unresolved | 0 | [`DATA_MAPPING.md` backup-output note](../../docs/DATA_MAPPING.md); never validated on off-grid hardware. |

## Inverter holding-register ledger

Every row is readable via FC03 but exists in potentially writable configuration space.

| Register(s) | Current semantic | Scope | Evidence | Status | Claim count | Durable basis and qualification |
|---|---|---|---|---|---:|---|
| H0-H1 | Model rating bits and FlexBOSS offset bit | inverters | `lineage-inferred` | current | 2 | `DATA_MAPPING.md` model detection. |
| H12-H14 | Inverter wall clock: one 3-register `HOLD_TIME` field, in station-local wall time | the families in the cited dumps (EG4 hybrid, LXP and SNA inverters; GridBOSS) | `portal-correlated` | current | 1 | Each of the 13 portal parameter dumps under [`pylxpweb@9a760c5:docs/inverters/`](https://github.com/joyfulhouse/pylxpweb/tree/9a760c52e9c86eed9fb3ae79279189efcf9030b4/docs/inverters) (pylxpweb v0.10.0b23) names start 12, count 3 as `HOLD_TIME` with a local date-time string. pylxpweb has no local name for these registers, so local reads surface them under the raw `"12"`-`"14"` keys. Read-only in this integration, [#728](https://github.com/joyfulhouse/eg4_web_monitor/issues/728) Phase 0: LOCAL adds `(12, 3)` to `coordinator_local.py` → `_OPTIONAL_PARAMETER_RANGES` as cached evidence only, and `clock_discipline.py` → `EndpointBusClockPort.read_words` takes its own timed read for the disabled-by-default `inverter_clock_offset` sensor. Nothing writes them: the port's `write_words` raises `ClockWriteNotPermitted` and `pylxpweb.clock.CLOCK_WRITE_SCOPE` is empty at `9a760c5` (`verified-against-code`; `tests/test_clock_discipline.py` → `test_clock_write_scope_is_empty_in_this_release` asserts it). No write semantics are established: FC16 acceptance, whether the RTC adopts a written hour, side effects and flash persistence are all unproven. |
| H12-H14 | Byte packing, high byte then low byte: H12 month, year − 2000; H13 hour, day; H14 second, minute | the units in the cited captures (component firmware `FAAB-2727`; `CHAA-0606`) | `inferred` | current on the captured units | 1 | Raw words checked against independently recorded capture times: [`REGISTER_MAP_LIVE_PROBE.md`](../../docs/reference/firmware/re/REGISTER_MAP_LIVE_PROBE.md) records 1050, 3085, 8986 at a probe stamped 2026-04-13 19:26:54 UTC, which decodes to 2026-04-13 12:26:35 station time; [`REGISTER_MAP_FROM_FIRMWARE.md`](../../docs/reference/firmware/re/REGISTER_MAP_FROM_FIRMWARE.md) records H13 = 2829 (0x0B0D, hour 11 with day 13 unchanged) earlier the same day; and [#760 comment 7833299587](https://github.com/joyfulhouse/eg4_web_monitor/issues/760#issuecomment-7833299587). The decode is `verified-against-code` (`pylxpweb@9a760c5:src/pylxpweb/clock/codec.py` → `decode_clock`). The live probe's recommended names for H12 (`firmware_build_number`) and H13 (`hardware_version`, "packed 12.13") are not adopted: under this packing the same words are the probe's own date and time. Bounds still uncaptured: an hour of 13 or later in raw words, and a day, month or year rollover. A passive read across those boundaries, paired with a portal `HOLD_TIME` read, would make the packing `portal-correlated`. |
| H19 | Device-type code | inverter/MID/GridBOSS discovery | `portal-correlated` | current | 1 | Device-type/model table correlation. |
| H21 | Function-enable bitmap | lineage-wide, feature-gated | `lineage-inferred` | current | 1 | `DATA_MAPPING.md` §3; peak shaving is not located here. |
| H21 b7 | Stored and readback-visible but **never consumed — inert as the off-grid AC-charge gate**: the ARM→DSP function mapper enumerates bits 1, 4, 6, 9–13, 15, 16, 19, 23, 26, 30, 31 and skips b7; the charge decision combines the H68–H73 schedule evaluator (runtime bit 23) with battery-control mode, never b7 | decoded CEAA/CCAA off-grid images | `firmware-proven` | current | 1 | [`fw-verify-offgrid-writes` verdicts on #570](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5273044579) (2026-08-12). A negative claim proven by disassembly (legend: negative claims). Confirms the #563 suppression of the off-grid AC Charge switch. Scope: these two lineages' decoded builds only. |
| H22 | PV start voltage (MPPT activation floor), raw 0.1 V; cloud name `HOLD_START_PV_VOLT` returns/accepts already-scaled volts | supported inverters (shipped `pv_start_voltage` control) | `portal-correlated` | current | 1 | Canonical pylxpweb definition, [`inverter_holding.py` address 22 at `ab87902`](https://github.com/joyfulhouse/pylxpweb/blob/ab87902/src/pylxpweb/registers/inverter_holding.py#L167-L177) (90–500 V engineering bounds); the cloud named read/write route is the shipped verified route ([PR #359](https://github.com/joyfulhouse/eg4_web_monitor/pull/359), `CHANGELOG.md`: cloud read fixed, "its write keeps the verified named-parameter cloud route"). Two sub-claims stay `asserted-unverified`: the pylxpweb definition's note that "reg 22 also carries LSP function bits" (no per-family capture — a strong extra reason local scalar writes stay gated), and the shipped spec comment that firmware rejects values below 140 V with error code 3 (`number.py` `pv_start_voltage` spec; no preserved exchange). No write tuple (raw before/after/restore) and no off-grid write evidence exist, and the decoded CEAA-05 and CCAA-xx15 images [have no write handler for it](#registers-that-are-missing-off-grid); the #570 audit routes off-grid/unresolved writes through the named-volts cloud route only. Row added by the #570 sweep (review round 2 — the register was shipped but unledgered). The read-only `reported_pv_start_voltage` diagnostic sensor ([#617](https://github.com/joyfulhouse/eg4_web_monitor/issues/617)) shows the stored value outside the number's 90–500 V display window, flagged `outside_control_range`. A local raw word is divided by ten **without** masking the asserted LSP bits, as in the number. A set high bit would show as an implausible flagged value, and this is a known blind spot. A cloud value is read only as a string, in volts with decimals (`parameter_settings.read_cloud_decimal`; a 12000XP reports `6.5`, [#725](https://github.com/joyfulhouse/eg4_web_monitor/issues/725)), so a raw write seed over a cloud-sourced value is unavailable, never shown as cloud volts. The decode is `verified-against-code` (`reported_settings.py`) and adds no evidence about the semantic. |
| H64 | Legacy charge-power-percent command | all | `lineage-inferred` | current | 1 | Canonical holding definition. H64 is not the PV-charge entity target; H74 is `portal-correlated`. |
| H65 | Discharge power limit, 0-100% | all | `lineage-inferred` | current | 1 | Canonical holding definition. |
| H66 | AC charge power: writable raw 0..100 (≥101 → exception 03) and DSP-propagated, but **no charge-power consumer traceable — semantics NOT verifiable from firmware** | decoded CEAA/CCAA off-grid images | `firmware-proven` | current; semantics unresolved | 1 | [`fw-verify-offgrid-writes` verdicts on #570](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5273044579) (2026-08-12): writer accepts 0..100 only; staging word terminates in transport/default paths in the stripped DSP image. This proves writability and range, **never** the charge-power semantic — do not upgrade the semantic row below from it. pylxpweb permitted the equivalent of raw 0..150 — conflict filed as [pylxpweb #272](https://github.com/joyfulhouse/pylxpweb/issues/272), fixed by [pylxpweb PR #273](https://github.com/joyfulhouse/pylxpweb/pull/273) (max 10 kW, merged to pylxpweb main after `ab87902`). |
| H66 | AC charge power, raw ×100 W / UI kW | EG4 hybrids; not off-grid, LXP open | `portal-correlated` | current | 1 | `DATA_MAPPING.md` raw/UI examples; not percent on hybrids. On off-grid models percent fits better: see [model families](#units-that-differ-between-families). No write evidence is recorded — the grade rests on read/scaling evidence only (PR #569 evidence-claim alignment). |
| H67 | AC-charge stop SOC, including 101 where supported | grid-tied only | `portal-correlated` | current | 1 | `DATA_MAPPING.md` plus `memory/soc-charge-limit-101-top-balance.md`. The decoded CEAA and CCAA off-grid images stop charging on H161 and have no write handler for H67. |
| H68-H73 | AC-charge window 1-3 start/end packed times | control-capable | `portal-correlated` | current | 6 | `DATA_MAPPING.md` schedule table/live named probes. |
| H68 | AC-charge window 1 start, the setting the unit's own display edits as AC charge start time 1: low byte hour (24 h), high byte minute | one 12000XP, 15 kW revision: `EG4_OFFGRID`, H19 type 54, shown in HA as `EG4-15KXP`, firmware string `ceaa-0709` (reporter-stated scope metadata; claim limited to the tested unit) | `hardware-toggle-proven` | current on tested unit | 1 | Reporter capture on [#766](https://github.com/joyfulhouse/eg4_web_monitor/issues/766), integration disabled, FC03 over USB RS485. Editing the time on the unit's display moved raw H68 `0x000F` (15:00) → `0x1E0E` (14:30), and restoring 15:00 returned `0x000F`. Only H68 was read during the display edits, so this is not a complete raw delta. Two repeated hour-only edits moved the low byte between 15 and 14. This proves the display-setting → register binding and the packing on this unit, agreeing with pylxpweb's schedule definition (`SCHEDULE_CONFIGS[ScheduleType.AC_CHARGE]` base 68, `pack_time`). It contradicts pylxpweb's per-register H68 row (`ac_charge_start_hour_1`, 0..23); see [Schedule write evidence boundary](#schedule-write-evidence-boundary). It does not prove what the firmware does with the time. The raw words are quoted in the issue body. The full log was offered but not attached. The local write and its separate grade are under [Schedule write evidence boundary](#schedule-write-evidence-boundary). |
| H74 | Forced/PV-charge-priority power, raw ×100 W / UI kW | EG4 hybrids and [LXP-EU 12K](#units-that-differ-between-families); off-grid units read 0, so their unit is unknown | `portal-correlated` | current | 1 | `DATA_MAPPING.md` identifies H74; durable record lacks the complete toggle-proof tuple. |
| H75 | Forced-charge stop SOC, %; the portal calls it **PV Charge Priority Stop SOC** | 12000XP, SNA PRO-EU; not compared on other families | `portal-correlated` | current | 1 | A 12000XP's portal page shows 50 and its local word is 50 ([#617](https://github.com/joyfulhouse/eg4_web_monitor/issues/617)). An SNA PRO-EU has 101 in both ([#760](https://github.com/joyfulhouse/eg4_web_monitor/issues/760)). Portal key `HOLD_FORCED_CHG_SOC_LIMIT`. Shown read-only as `reported_pv_charge_priority_stop_soc`; nothing writes it, and no write was tested. |
| H76-H81 | Forced-charge window 1-3 packed times | grid-tied | `portal-correlated` | current | 6 | `DATA_MAPPING.md` schedule table. |
| H82 | Forced-discharge power, raw ×100 W / UI kW | EG4 hybrids; [LXP open](#units-that-differ-between-families) | `portal-correlated` | current | 1 | `DATA_MAPPING.md` and the canonical map record raw/UI examples; the durable record lacks a named-action raw before/after pair and restoration. |
| H83 | Forced-discharge SOC stop | grid-tied | `portal-correlated` | current | 1 | `DATA_MAPPING.md` identifies the field; the durable record lacks a complete named-action raw before/after pair and restoration. |
| H84-H89 | Forced-discharge window 1-3 packed times | grid-tied | `portal-correlated` | current | 6 | `DATA_MAPPING.md` schedule table; off-grid writability remains gated. |
| H99 | Charge voltage reference per pylxpweb's canonical definition (`charge_voltage_ref`, raw 0.1 V). The portal returns it as `HOLD_LEAD_ACID_CHARGE_VOLT_REF`, in volts. Exposed only as the read-only, disabled-by-default `register_99_charge_voltage_reference` diagnostic sensor; no control writes it | inverters (sensor created on every inverter; value only where reported) | `asserted-unverified` | current | 0 | [`inverter_holding.py` address 99 at `fe501a3`](https://github.com/joyfulhouse/pylxpweb/blob/fe501a32f485e8f10e4a87f7380408a53a2da302/src/pylxpweb/registers/inverter_holding.py#L782-L792) (pylxpweb v0.10.0b20) states the semantic, and nothing here corroborates it. The register has no local name in `REGISTER_TO_PARAM_KEYS`, so local reads surface it under the raw `"99"` key. The sensor decode is `verified-against-code` (`reported_settings.py` → `decode_reported_setting`; `tests/test_reported_register_settings.py`). The portal's name and unit come from the recordings behind `tests/fixtures/product_baseline/devices/`: portal reads of register 99 alone return `HOLD_LEAD_ACID_CHARGE_VOLT_REF` on an 18kPV and an SNA PRO-EU, and on that SNA PRO-EU ([#760](https://github.com/joyfulhouse/eg4_web_monitor/issues/760)) the portal's `57.4` is the local word 574. pylxpweb's canonical table names it `HOLD_LEAD_ACID_CHARGE_VOLTAGE_REF`, which none of these recordings has, and its `scaling.py` lists the portal's name as ÷100, which the recorded volts contradict (this integration doesn't use that table); the sensor used that name until 2026-12-25 and had no value on cloud-only entries. LOCAL reads it as an optional single-register `(99, 1)` range (`coordinator_local.py` → `_OPTIONAL_PARAMETER_RANGES`) that cannot fail the H100-H103 read. The association with the portal's "Charge Voltage Limitation" ([#626](https://github.com/joyfulhouse/eg4_web_monitor/issues/626)) is **unproven**. The sensor exists so a reporter can compare the two. A matching value would be `portal-correlated` for that unit at most, and could not establish write semantics. Contributes zero claims. |
| H100 | EPS/off-grid voltage cutoff, 0.1 V | voltage-control devices | `lineage-inferred` | current | 1 | Canonical holding definition. |
| H101/H102 | Charge/discharge current limits, A | all | `lineage-inferred` | current | 2 | Canonical definitions; reviewed source contains no controlled capture. |
| H103 | Maximum grid sell-back power, raw ×100 W / UI kW | EG4 hybrids and [LXP 10K and 12K](#units-that-differ-between-families); LXP 3.6K may differ | `portal-correlated` | current | 1 | `DATA_MAPPING.md` raw/UI correlation; not percent. |
| H105 | On-grid discharge SOC cutoff | grid-tied | `lineage-inferred` | current | 1 | Canonical holding definition. |
| H105 | A portal-typed 95 is stored and read back (the 90 was the portal arrow-button hint, copied into pylxpweb and — beta.13, PR #600 round 2 — into the entity) | LXP-LB-US 10K (reporter unit, hybrid) | `portal-correlated` | current on the reported unit | 1 | [#603](https://github.com/joyfulhouse/eg4_web_monitor/issues/603) reporter diagnostics (`HOLD_DISCHG_CUT_OFF_SOC_EOD: 95`) + portal screenshot. Readback proves storage, not semantics. |
| H105 | Write range 0-100% adopted by the entity; 5% stored and read back through the EG4 portal; 0-4% untested | FlexBOSS21 (5% reporter unit); LXP-LB-US 10K (ceiling report) | `inferred` | current on reported units | 1 | The stored-5% observation is `portal-correlated`: [#713](https://github.com/joyfulhouse/eg4_web_monitor/issues/713) reports a portal-set 5% stored on a FlexBOSS21 and returned as `HOLD_DISCHG_CUT_OFF_SOC_EOD: 5` via cloud readback; 0-4% remain untested. Storage does not prove semantics or a firmware floor. [#603](https://github.com/joyfulhouse/eg4_web_monitor/issues/603) reports 101 rejected; 96-100 not individually written. A write-and-readback delta test of 0-4 and 96-100 would settle the bounds. One LXP-LB-EU 12K user [reports](https://github.com/joyfulhouse/eg4_web_monitor/issues/668#issuecomment-6507853454) portal refusal below the off-grid cutoff, equal allowed (`asserted-unverified`, not a verified firmware rule). No client-side cross-field validation is added. Device/portal rejection remains authoritative. |
| H110 | Shared system-function word; individual meanings below | all | `verified-against-code` | structural-only | 0 | [`constants/registers.py::REGISTER_110_PARAM_KEYS`](https://github.com/joyfulhouse/pylxpweb/blob/204b95d/src/pylxpweb/constants/registers.py#L642-L659) and [`REGISTER_TO_PARAM_KEYS[110]`](https://github.com/joyfulhouse/pylxpweb/blob/204b95d/src/pylxpweb/constants/registers.py#L777-L782) define the structure. Never inherit a bit’s grade to the whole word or another family. |
| H116 | Import threshold to start discharge, W | grid-tied; CT required | `portal-correlated` | current | 1 | `DATA_MAPPING.md`; whole watts, not ×100 W. [#628](https://github.com/joyfulhouse/eg4_web_monitor/issues/628) reports the LXP portal accepting 0 W; integration lower bound includes zero only for positively identified LXP. |
| H117 | Start-charge threshold, signed W | LOCAL/HYBRID | `asserted-unverified` | unresolved | 0 | [`DATA_MAPPING.md` H117 note](../../docs/DATA_MAPPING.md#power-control-registers); no cloud name or validated behavior. |
| H120 | Compound charge/discharge-mode control word | supporting inverters | `lineage-inferred` | current | 1 | `DATA_MAPPING.md` compound-field audit assigns half-hour, AC-charge type, discharge type, on-grid EOD type, and generator-charge type subfields; do not decode it as consecutive booleans. |
| H125 | EPS/off-grid discharge SOC cutoff | relevant devices | `lineage-inferred` | current | 1 | Canonical holding definition. |
| H152-H157 | AC-first window 1-3 packed times | `EG4_OFFGRID`/SNA portal page | `portal-correlated` | current | 6 | `DATA_MAPPING.md` schedule table and SNA probe. |
| H158 | AC-charge start voltage, 0.1 V; FC06/FC16 writer enforces raw 384..570 and ≤H159; consumed by the charge state machine | decoded CEAA (12000XP) and CCAA (6000XP) off-grid images | `firmware-proven` | current | 1 | [`fw-verify-offgrid-writes` verdicts on #570](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5273044579) (2026-08-12; image sha256s in the [PR #569 comment](https://github.com/joyfulhouse/eg4_web_monitor/pull/569#issuecomment-5273044416)): ARM writer range checks, charge-state-machine consumers, C28x corroboration. Mapping proof only — no live off-grid write exists; a version-gated local-write upgrade is a recorded candidate on #570, not shipped. |
| H158 | AC-charge start voltage — named cloud write path, storage and restoration | tested FlexBOSS21 and 18kPV units (component firmware unrecorded — scope limited to the tested units) | `hardware-toggle-proven` | current on tested units | 1 | [#570 live sweep, 2026-08-13](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5287046586): cloud named `holdParam` write with raw `remoteRead.valueFrame` decode — FlexBOSS21 raw 400→401→400 (15:11 PT), [18kPV raw 400→401→400 (15:21 PT)](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5287070960), each restored on attempt 1. Proves the name→register write path and storage, **not** charge-logic semantics. |
| H158 | AC-charge start voltage, 0.1 V | other families | `portal-correlated` | current | 1 | Earlier named action and 40→40.5→40 V restoration were recorded as scaled engineering values only; raw words not preserved; target family unrecorded. `memory/cloud-raw-register-write-broken.md`. |
| H159 | AC-charge end voltage, 0.1 V; FC06/FC16 writer enforces raw 480..590 and ≥H158; consumed by the charge state machine | decoded CEAA/CCAA off-grid images | `firmware-proven` | current | 1 | Same [`fw-verify-offgrid-writes` verdicts on #570](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5273044579) and scope caveat as H158: mapping proof only. |
| H159 | AC-charge end voltage — named cloud write path, storage and restoration | tested FlexBOSS21 and 18kPV units (component firmware unrecorded — scope limited to the tested units) | `hardware-toggle-proven` | current on tested units | 1 | [#570 live sweep, 2026-08-13](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5287046586): FlexBOSS21 raw 560→561→560 (15:11 PT); [18kPV raw 590→589→590 (15:21 PT)](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5287070960) — delta downward because 590 is the firmware-proven upper bound. Write path and storage only. |
| H159 | AC-charge end voltage, 0.1 V | other families | `portal-correlated` | current | 1 | `DATA_MAPPING.md` identifies the field; no write tuple in the durable record outside the tested units above. |
| H160 | AC-charge start SOC; FC06/FC16 writer rejects 0 and ≥91 (exception 03) — **raw minimum is 1, not 0** | decoded CEAA/CCAA off-grid images | `firmware-proven` | current | 1 | Same [`fw-verify-offgrid-writes` verdicts on #570](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5273044579). The pylxpweb definition permitted 0 — conflict filed as [pylxpweb #271](https://github.com/joyfulhouse/pylxpweb/issues/271), fixed by [pylxpweb PR #273](https://github.com/joyfulhouse/pylxpweb/pull/273) (min_value 1, merged to pylxpweb main after `ab87902`). |
| H160 | AC-charge start SOC — named cloud write path, storage and restoration | tested FlexBOSS21 and 18kPV units (component firmware unrecorded — scope limited to the tested units) | `hardware-toggle-proven` | current on tested units | 1 | [#570 live sweep, 2026-08-13](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5287046586): FlexBOSS21 raw 5→6→5 (15:11 PT); [18kPV raw 5→6→5 (15:21 PT)](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5287070960). H160=0 was deliberately not attempted (firmware proves it invalid). Write path and storage only. |
| H160 | AC-charge start SOC | other families | `portal-correlated` | current | 1 | Portal/control mapping. |
| H160 | AC-charge start SOC | one 18kPV that reports type code 44 (family `LXP`), firmware fAAB-2727 | `portal-correlated` | current; write untested | 1 | [#728](https://github.com/joyfulhouse/eg4_web_monitor/issues/728): a [local read](https://github.com/joyfulhouse/eg4_web_monitor/issues/728#issuecomment-8000449168) gave 88, and the owner's [portal screenshot](https://github.com/joyfulhouse/eg4_web_monitor/issues/728#issuecomment-8029512304) of 2026-12-24 shows "Start AC Charge SOC(%)" 88. One unit, one value. The portal offers the setting for changing, but nobody has recorded a write. It says nothing about H206-H219, H256-H259 and H269-H274 on this unit ([#859](https://github.com/joyfulhouse/eg4_web_monitor/issues/859)). |
| H161 | AC-charge end SOC; FC06/FC16 writer enforces raw 20..100 and ≥H160; consumed by the charge state machine | decoded CEAA/CCAA off-grid images | `firmware-proven` | current | 1 | Same [`fw-verify-offgrid-writes` verdicts on #570](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5273044579) as H158–H160: mapping proof on the off-grid images only. No live off-grid write exists (the maintainer plant has no off-grid hardware); the targeted retest is recorded on [#570](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5287056672) and deferred until off-grid hardware exists. |
| H161 | AC-charge end SOC mapping; **LOCAL writability unresolved; inert on the tested grid-tied hybrids** | family behavior conflicts across tested grid-tied and off-grid paths | `portal-correlated` | current; write unresolved | 1 | `memory/soc-charge-limit-101-top-balance.md` records inert grid-tied behavior on an 18kPV (cloud write success=True, raw stays 0). The [#570 live sweep, 2026-08-13](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5287046586) reproduced the identical signature on a **second** grid-tied unit (FlexBOSS21: requested 20, success returned, raw stayed 0 on `valueFrame` readback, 15:11–15:12 PT) — [resolved as the pre-documented family quirk, not a write-path fault](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5287056672): pylxpweb's register commentary records reg 161 unused/read-only on grid-tied hybrids, whose AC-charge stop SOC is reg 67. Sibling reg 160 toggled cleanly in the same regime, so the inertness is register-specific, not regime gating. [Contradictions C6/C7](../60-history/open-contradictions.md) preserve the conflict; C6 stays formally open pending off-grid evidence. Do not treat H161 as a safe local write. |
| H169 | On-grid end-of-discharge voltage, 0.1 V | grid-tied voltage regime | `lineage-inferred` | current | 1 | Canonical holding definition. |
| H179 | Shared extended-function word; individual meanings below | all | `verified-against-code` | structural-only | 0 | [`constants/registers.py::REGISTER_TO_PARAM_KEYS[179]`](https://github.com/joyfulhouse/pylxpweb/blob/204b95d/src/pylxpweb/constants/registers.py#L850-L926) defines the structure. Grades are bit- and family-specific. |
| H201 | PV Charge Priority stop voltage, 0.1 V | 12000XP, SNA PRO-EU; not compared on other families | `portal-correlated` | current | 1 | On an SNA PRO-EU a portal read of register 201 alone returns `_12K_HOLD_CHARGE_FIRST_VOLT` = `59.5`, and the local word is 595 ([#760](https://github.com/joyfulhouse/eg4_web_monitor/issues/760)). A 12000XP's portal page shows **PV Charge Priority Stop Volt** 54 and its local word is 540 ([#617](https://github.com/joyfulhouse/eg4_web_monitor/issues/617)). The value alone doesn't single out H201: that unit's H144 and H223 are 540 too. The portal names those `HOLD_FLOATING_VOLTAGE` and `_12K_HOLD_AC_COUPLE_END_VOLT`, so the label belongs to H201 by its name. pylxpweb has no local name for H201. Shown read-only as `reported_pv_charge_priority_stop_voltage`; nothing writes it, and no write was tested. |
| H202 | Stop-discharge voltage, 0.1 V | grid-tied forced-discharge voltage mode | `portal-correlated` | current | 1 | The source preserves raw 400 ↔ cloud 40 V at baseline, but the 40→41.5→40 V action/restoration is recorded only as scaled engineering values; integer register words for the changed and restored states were not preserved; target family unrecorded. [`DATA_MAPPING.md`](../../docs/DATA_MAPPING.md#battery-chargedischarge-control-mode-soc-vs-voltage). |
| H206 | Peak-shaving period-1 power, **0.1 kW** | `EG4_HYBRID` | `portal-correlated` | current | 1 | `memory/live-write-window-findings.md` records raw 41→4.1 kW and family applicability; the durable record lacks a complete named-action raw before/after/restore tuple. |
| H207 | Peak-shaving period-1 SOC, % | `EG4_HYBRID` | `portal-correlated` | current | 1 | Raw/portal correlation in canonical holding map. |
| H208 | Peak-shaving period-1 voltage, 0.1 V | `EG4_HYBRID` | `portal-correlated` | current | 1 | Raw/portal correlation in canonical holding map. |
| H209-H212 | Peak-shaving window 1-2 packed times | `EG4_HYBRID` | `portal-correlated` | current | 4 | `SCHEDULE_TIME_TYPES` records FlexBOSS21 FAAB-2525 01:05 → H211 raw 1281. |
| H218 | Peak-shaving period-2 SOC, % | `EG4_HYBRID` | `portal-correlated` | current | 1 | Raw/portal correlation in canonical holding map. |
| H219 | Peak-shaving period-2 voltage, 0.1 V | `EG4_HYBRID` | `portal-correlated` | current | 1 | Raw/portal correlation in canonical holding map. |
| H227 | System charge SOC limit; the 101 top-balance end is the proven part (0–101 is the pinned library range — the 0 floor is untested) | tested 18kPV | `hardware-toggle-proven` | current on tested unit; cross-family write risk unresolved | 1 | Named System Charge SOC Limit action and raw 80→101→80 restoration; component firmware version unrecorded — scope limited to the tested unit. `memory/soc-charge-limit-101-top-balance.md`. Shipped-path fact (`verified-against-code`): `_create_number_entities` adds `SystemChargeSOCLimitNumber` to the always-on block for every supported inverter reaching it, with no family gate. Routing since the [#570 audit](https://github.com/joyfulhouse/eg4_web_monitor/issues/570) (this change set): the write passes `local_write_blocked_reason` from `_offgrid_cloud_only_reason`, so EG4_OFFGRID and unresolved/UNKNOWN families route CLOUD-ONLY and pure-LOCAL raises; a positively resolved non-off-grid family keeps the local-first route (HYBRID may fall back to cloud; LOCAL has no fallback). Code anchors: `number.py::SystemChargeSOCLimitNumber.async_set_native_value`, `number.py::_offgrid_cloud_only_reason`, `utils.py::async_write_with_cloud_fallback`. Residual risk (`inferred`): the local-first route on resolved non-off-grid families still exceeds the tested-unit evidence scope — do not assume a local write is established on FlexBOSS21, 12kPV, or another untested target. History: escalated on [issue #558](https://github.com/joyfulhouse/eg4_web_monitor/issues/558#issuecomment-5232409553); pre-#570 the write was local-first with no family gate at all. |
| H228 | System charge voltage limit, 0.1 V | voltage-control units | `portal-correlated` | current | 1 | The source preserves raw 595 ↔ cloud 59.5 V at baseline, but the 59.5→59.4→59.5 V action/restoration is recorded only as scaled engineering values; integer register words for the changed and restored states were not preserved; target family unrecorded. `memory/voltage-param-scaling-cloud-vs-local.md`; `memory/cloud-raw-register-write-broken.md`. |
| H231 | Unknown field; historic peak-shaving/high-word label false | tested hybrid | `portal-correlated` | unresolved | 0 | Single-register reads and quantization contradict the old label; no current semantic is counted. |
| H232 | Peak-shaving period-2 power, 0.1 kW | `EG4_HYBRID` | `portal-correlated` | current | 1 | `memory/live-write-window-findings.md`; not H231’s high word. |
| H233 | Shared quick-charge/extended word; individual meanings below | hybrid/LXP local; off-grid boundary below | `verified-against-code` | structural-only | 0 | [`constants/registers.py::REGISTER_TO_PARAM_KEYS[233]`](https://github.com/joyfulhouse/pylxpweb/blob/204b95d/src/pylxpweb/constants/registers.py#L961-L984) defines the structure; semantic grades remain bit- and family-specific. |
| H234 | Quick-charge duration and remaining minutes | paired start | `portal-correlated` | current | 1 | `memory/quick-charge-local-control-registers.md` lacks complete raw before/after and restoration for the paired start. See [separate CCAA evidence](#h234-on-ccaa-firmware). |
| H256-H259 | Generator-charge window 1-2 packed times | hybrid plus off-grid | `portal-correlated` | current | 4 | `DATA_MAPPING.md` schedule table. |
| H269-H274 | Off-grid schedule window 1-3 packed times | `EG4_HYBRID` | `portal-correlated` | current | 6 | `DATA_MAPPING.md` schedule table. |

### H110 safe bit map

| Register bit | Current semantic | Scope | Evidence | Status | Claim count | Durable basis and qualification |
|---|---|---|---|---|---:|---|
| H110 b0 | PV grid-off enable | lineage-wide | `lineage-inferred` | current | 1 | Canonical safe map; no reviewed raw toggle. |
| H110 b1 | Fast Zero Export | grid-tied | `portal-correlated` | current | 1 | Portal UI/key correlation; vendor key `FUNC_RUN_WITHOUT_GRID` is misleading. |
| H110 b2 | Micro-grid enable | lineage-wide | `lineage-inferred` | current | 1 | Canonical safe map. |
| H110 b3 | Shared battery | lineage-wide | `lineage-inferred` | current | 1 | Portal name exists; no complete toggle tuple. |
| H110 b4 | Charge last | lineage-wide | `lineage-inferred` | current | 1 | Canonical safe map. |
| H110 b5 | Function unknown | tested 18kPV disproof; wider applicability unresolved | `asserted-unverified` | unresolved | 0 | The b10 toggle shows b5 stayed set, refuting the historic Take Load Together label without identifying b5's actual function. [pylxpweb #242 live-capture record](https://github.com/joyfulhouse/pylxpweb/issues/242#issuecomment-5152609179). |
| H110 b6 | Function unknown | all | `asserted-unverified` | unresolved | 0 | [`register audit` H110 map](../../docs/audits/2026-08-02-register-race-performance-audit.md); historic buzzer position is refuted below. |
| H110 b7 | Buzzer enable | tested portal scope | `portal-correlated` | current | 1 | Named/raw correlation lacks full toggle tuple. |
| H110 b8 | **Function unknown** | all | `asserted-unverified` | unresolved | 0 | Only the wrong write and firmware ACK were established; it did not control Green Mode. No PVCT/CT semantic is claimed. See [contradiction C5](../60-history/open-contradictions.md) and `memory/issue-476-green-mode-bit14.md`. |
| H110 b9 | Function unknown | all | `asserted-unverified` | unresolved | 0 | [`register audit` H110 map](../../docs/audits/2026-08-02-register-race-performance-audit.md); historic ECO position is refuted below. |
| H110 b10 | Take Load Together | tested 18kPV (`SYNTH10003`) | `hardware-toggle-proven` | current | 1 | Driving EG4 cloud `functionControl` by name from True to False and back moved raw H110 `1056 → 32 → 1056`: a single b10 delta with byte-perfect restoration while b5 stayed set. Component firmware version unrecorded — scope limited to the tested unit. [pylxpweb #242 live-capture record](https://github.com/joyfulhouse/pylxpweb/issues/242#issuecomment-5152609179). Issue #242 also records that `inverter_holding.py:969-976` had tagged the wrong b5 mapping as `# verified`; code annotations may repeat a finding but are not evidence for a hardware grade. |
| H110 b11-b13 | Functions unknown | all | `asserted-unverified` | unresolved | 0 | [`register audit` H110 map](../../docs/audits/2026-08-02-register-race-performance-audit.md); no accepted semantics. |
| H110 b14 | Green/Off-Grid Mode | tested 18kPV hybrid | `hardware-toggle-proven` | current | 1 | Named Green/Off-Grid Mode action and raw 1056→17440→1056 restoration; component firmware version unrecorded — scope limited to the tested unit. `memory/issue-476-green-mode-bit14.md`. |
| H110 b14 | Green/Off-Grid Mode candidate | 12000XP/6000XP | `lineage-inferred` | unresolved | 1 | Unified layout inference only; requires a family-specific controlled behavior-and-restore capture. Shipped-path fact (`verified-against-code`): the `off_grid_mode` row of [`SWITCH_FAMILIES`](../../custom_components/eg4_web_monitor/control_families.py) names every family, for showing the switch and for local writes; the on/off methods of `EG4OffGridModeSwitch` route `PARAM_FUNC_GREEN_EN` through `_execute_local_with_fallback`, so LOCAL/HYBRID can write this unresolved family mapping local-first. Code anchor: [`EG4OffGridModeSwitch`](../../custom_components/eg4_web_monitor/switch.py). Safety conclusion (`inferred`): **do not treat this as a safe local write**; it is a live, un-discharged risk tracked by [issue #558](https://github.com/joyfulhouse/eg4_web_monitor/issues/558#issuecomment-5232105216) and [contradiction C7](../60-history/open-contradictions.md#c7--register-161-writability-read-only-on-flexboss-versus-a-shipped-off-grid-write-entity). |
| H110 b15 | Battery ECO | tested portal scope | `portal-correlated` | current | 1 | [`register audit` H110 map](../../docs/audits/2026-08-02-register-race-performance-audit.md); the durable record lacks a complete named-action, family, and restoration tuple. |

### H179 safe bit map

| Register bit | Current semantic | Scope | Evidence | Status | Claim count | Durable basis and qualification |
|---|---|---|---|---|---:|---|
| H179 b0-b2 | Functions unknown | all | `asserted-unverified` | unresolved | 0 | [`register audit` H179 map](../../docs/audits/2026-08-02-register-race-performance-audit.md); adjacent names are not accepted. |
| H179 b3 | Export PV Only / `FUNC_PV_SELL_TO_GRID_EN` | tested 18kPV and FlexBOSS21 units | `hardware-toggle-proven` | current | 1 | Named Export PV Only action and raw `0x104c→0x1044→0x104c` restoration; component firmware version unrecorded — scope limited to the tested unit. `memory/live-write-window-findings.md`. |
| H179 b4-b6 | Functions unknown | all | `asserted-unverified` | unresolved | 0 | [`register audit` H179 map](../../docs/audits/2026-08-02-register-race-performance-audit.md); no accepted semantics. |
| H179 b7 | Grid peak-shaving enable | tested EG4 hybrid scope | `portal-correlated` | current | 1 | [`DATA_MAPPING.md` H179 map](../../docs/DATA_MAPPING.md); the durable record lacks a complete raw before/after pair and restoration. |
| H179 b8 | Function unknown | all | `asserted-unverified` | unresolved | 0 | [`register audit` H179 map](../../docs/audits/2026-08-02-register-race-performance-audit.md); the generator peak-shaving name is uncorroborated. |
| H179 b9 | Battery charge control: 0 SOC, 1 voltage | tested scope | `portal-correlated` | current | 1 | [`register audit` H179 map](../../docs/audits/2026-08-02-register-race-performance-audit.md) describes the 2026-02-18 toggle, but the durable raw before/after and restoration record is incomplete. |
| H179 b10 | Battery discharge control: 0 SOC, 1 voltage | tested scope | `portal-correlated` | current | 1 | Same durable audit and evidence boundary as b9. |
| H179 b11 | AC coupling function; **LOCAL writability unresolved** | lineage-wide | `lineage-inferred` | current; live write risk unresolved | 1 | Requires a named/raw lockstep toggle. Shipped-path fact (`verified-against-code`): `EG4ACCoupleSwitch._async_set_enabled` routes LOCAL/HYBRID through `_execute_local_with_fallback`; its class contract says a wrong-target write “would still ACK, which no readback can catch.” Code anchors: [`EG4ACCoupleSwitch` wrong-bit ACK contract](../../custom_components/eg4_web_monitor/switch.py#L799) and [`_async_set_enabled`](../../custom_components/eg4_web_monitor/switch.py#L959). Safety conclusion (`inferred`): **do not treat this as a safe local write**; it is a live, un-discharged risk tracked by [issue #558](https://github.com/joyfulhouse/eg4_web_monitor/issues/558) and [contradiction C7](../60-history/open-contradictions.md#c7--register-161-writability-read-only-on-flexboss-versus-a-shipped-off-grid-write-entity). |
| H179 b12-b14 | Functions unknown | all | `asserted-unverified` | unresolved | 0 | [`register audit` H179 map](../../docs/audits/2026-08-02-register-race-performance-audit.md); no accepted semantics. Bit 13 is where `FUNC_SMART_LOAD_ENABLE` is *suspected* but unpinned — Smart Load stays cloud-only. |
| H179 b15 | Grid Always On / `FUNC_ON_GRID_ALWAYS_ON` | toggle-proven FlexBOSS21; family-wide extension rests on the app resolver (no per-model branch; SNA-US 12K / deviceTypeCode 54 membership corroborated by pylxpweb `docs/inverters/SNA12KUS_52XXXXXX68.json` register_blocks) | `hardware-toggle-proven` | current on tested unit; family-wide extension `app-write-path-proven` | 1 | **Toggle-proven 2026-08-12** on FlexBOSS21 SYNTH00003: portal named toggle flipped the local raw reg-179 read 0x1048 → 0x9048 — a single-bit XOR of exactly 0x8000 (bit 15) — and the restore returned 0x1048, verified via both cloud and local reads. That is the ladder's named-action + raw before/after pair + restoration minimum; component firmware version unrecorded, so the proof is scoped to the tested unit. History: originally graded `app-write-path-proven` — the EG4 mobile app `Local12KSetFragment.getBitByFunction` name→bit resolver places `FUNC_ON_GRID_ALWAYS_ON` at H179 b15 (`_179Functions` membership; investigation recorded on [#559](https://github.com/joyfulhouse/eg4_web_monitor/issues/559) / [pylxpweb PR #270](https://github.com/joyfulhouse/pylxpweb/pull/270)), decode validated 4-for-4 against independently confirmed anchors b3 (#135), b7, b9/b10 (#48). That lineage now carries the family-wide extension beyond the tested FlexBOSS21. Mapping shipped in pylxpweb ≥0.9.39b11 ([`constants/registers.py` at `ab87902`](https://github.com/joyfulhouse/pylxpweb/blob/ab87902/src/pylxpweb/constants/registers.py#L935)); the family-wide register-179 contract test guards the pin. |

### H233 safe bit map

| Register bit | Current semantic | Scope | Evidence | Status | Claim count | Durable basis and qualification |
|---|---|---|---|---|---:|---|
| H233 b0 | Quick-charge start enable | FlexBOSS21 local | `portal-correlated` | current | 1 | `memory/quick-charge-local-control-registers.md`; paired start/stop observed, but a complete raw before/after and restoration record is absent. |
| H233 b1 | Battery-backup control, distinct from H21 b0 EPS | tested hybrid scope | `portal-correlated` | current | 1 | [`register audit` H233 map](../../docs/audits/2026-08-02-register-race-performance-audit.md) describes the mapping without a complete durable raw before/after and restoration record. |
| H233 b2-b11 | Functions unknown | all | `asserted-unverified` | unresolved | 0 | [`register audit` H233 map](../../docs/audits/2026-08-02-register-race-performance-audit.md); maintenance/weekly/over-frequency names are not accepted. |
| H233 b12 | Sporadic charge | tested portal scope | `portal-correlated` | current | 1 | [`register audit` H233 map](../../docs/audits/2026-08-02-register-race-performance-audit.md) records Web UI plus raw 0↔4096, but family and restoration fields are incomplete. It is not Quick Charge. |
| H233 b13-b15 | Functions unknown | all | `asserted-unverified` | unresolved | 0 | [`register audit` H233 map](../../docs/audits/2026-08-02-register-race-performance-audit.md); no accepted semantics. |

#### H233 off-grid access boundary

| Claim | Scope | Evidence | Status | Durable basis and qualification |
|---|---|---|---|---|
| The CEAA (12000XP lineage) holding reader/writer jumps H229→H234; an unmatched H233 access returns ILLEGAL DATA ADDRESS. | decoded CEAA image | `firmware-proven` | current | [`fw-verify-offgrid-writes` verdicts on #570](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5273044579) (2026-08-12; image sha256s in the [PR #569 comment](https://github.com/joyfulhouse/eg4_web_monitor/pull/569#issuecomment-5273044416)). Proves the #296 live rejection reports on that lineage. A negative claim proven by disassembly; scoped to the decoded CEAA build. |
| CCAA (6000XP lineage) **implements** the H233 address (reader `0x08030A2E`; writer stores the low 16 bits), but only bits 1–2 are packed toward the DSP and **no bit-0 quick-charge consumer was found** — no proven local quick-charge route exists through H233. See the separate report on [H234 alone](#h234-on-ccaa-firmware). | decoded CCAA image | `firmware-proven` | current; b0 semantics unresolved | Same #570 firmware verdicts. The earlier family-wide "off-grid rejects H233" claim was too broad — it is now lineage-scoped to CEAA. |
| Live LOCAL FC03/FC06 access to H233 returned ILLEGAL DATA ADDRESS. | tested `EG4_OFFGRID` units (#296/#308 reports) | `asserted-unverified` | current | [`DATA_MAPPING.md`](../../docs/DATA_MAPPING.md#extended-function-enable-2-register-233) and [bug postmortems #296/#308](../60-history/bug-postmortems.md) record the rejection; no preserved raw request/exception-response capture exists, so the live reports stay at this grade (the firmware proof above stands on the disassembly, not on them). |
| H233 remains blocked for off-grid quick-charge writes. | current integration | `verified-against-code` | current | [Control gates at `4b05642`](../10-integration/controls-and-writes.md#24-the-h233-exposure-this-makes-visible) |

#### H234 on CCAA firmware

| Claim | Scope | Evidence | Status | Durable basis and qualification |
|---|---|---|---|---|
| The cloud "Start Quick Charge" action changed H234 from raw 0 to 60 and no other register in H0-H399; H233 did not change. This covers the Start action only; countdown and stop are graded below. | one tested 6000XP, firmware `ccaa-1E1515` (the local decode of H7-H10 shows `ccaa-1515`) | `hardware-toggle-proven` | current | Owner's capture, recorded in the [2026-12-09 log entry](../log.md). Capture at `cf458dc`, restoration recorded as H234 = 0 written and read back as 0. |
| A local FC06 write of H234 = 60 while idle is accepted and starts the countdown (read back 60, then 59 a minute later). A local write of 0 stops it. | same unit, over the WiFi dongle | `asserted-unverified` | current | Same log entry. The falling value shows the firmware acted on the write, which a readback alone would not. |
| Local H234 writes move real power. Starting a 5-minute charge took the battery from -648 W (discharging) to +4804 W; writing 10 while it ran restarted the countdown from 10; writing 0 returned it to -699 W. A 2-minute charge ended by itself and the battery returned to -688 W. | same unit, through this integration in LOCAL mode with no cloud | `asserted-unverified` | current | Owner table at `fcb1547` in [the log](../log.md), with the readings. Physical effect was observed, but the action was this integration's write, not a vendor control, so `hardware-toggle-proven` does not apply. |
| The local H7–H10 decode omits the leading version byte. A local suffix match cannot establish the full cloud build, and the owner report does not record H19. | scope of #745 | `verified-against-code` | current | pylxpweb 0.10.0b19 `transports/_register_readers.py` → `decode_firmware_from_registers`. Owner observations in `cf458dc` and `fcb1547` (`llmwiki/log.md`). Type 38 is a conservative [write gate](../10-integration/controls-and-writes.md#24-the-h233-exposure-this-makes-visible). |

## GridBOSS register ledger

| Register(s) | Current semantic | Scope | Evidence | Status | Claim count | Durable basis and qualification |
|---|---|---|---|---|---:|---|
| GB-I1-I9 | Aggregate/L1/L2 grid, UPS, and generator voltages | GridBOSS | `portal-correlated` | current | 9 | `DATA_MAPPING.md` §4 versus `getMidboxRuntime`. |
| GB-I10-I17 | Grid/load/generator/UPS L1/L2 currents | GridBOSS | `portal-correlated` | current | 8 | `DATA_MAPPING.md` §4. |
| GB-I18-I25 | Smart-port 1-4 L1/L2 currents | GridBOSS | `lineage-inferred` | current | 8 | Modbus-only canonical fields. |
| GB-I26-I33 | Grid/load/generator/UPS L1/L2 active power | GridBOSS | `portal-correlated` | current | 8 | Signed W portal correlation. |
| GB-I34-I41 | Smart-port 1-4 L1/L2 active power | GridBOSS | `portal-correlated` | current | 8 | Interpret according to GB-H20 mode. |
| GB-I42-I49 | Daily load/UPS/export/import L1/L2 energy | GridBOSS | `portal-correlated` | current | 8 | 0.1 kWh values. |
| GB-I50-I51 | Asserted generator daily-energy L1/L2 | GridBOSS | `asserted-unverified` | unresolved | 0 | [`DATA_MAPPING.md` generator-energy note](../../docs/DATA_MAPPING.md#daily-energy-registers-10--kwh); current decoder calls them unused/unknown. |
| GB-I52-I59 | Smart-load ports 1-4 L1/L2 daily energy | GridBOSS | `portal-correlated` | current | 8 | `DATA_MAPPING.md` §4. |
| GB-I60-I67 | AC-couple ports 1-4 L1/L2 daily energy | GridBOSS | `portal-correlated` | current | 8 | `DATA_MAPPING.md` §4. |
| GB-I68-I83 | Load/UPS/export/import L1/L2 lifetime-energy U32 pairs | GridBOSS | `portal-correlated` | current | 8 | Low word first. |
| GB-I84-I87 | Asserted generator L1/L2 lifetime-energy U32 pairs | GridBOSS | `asserted-unverified` | unresolved | 0 | [`DATA_MAPPING.md` generator-energy note](../../docs/DATA_MAPPING.md#lifetime-energy-registers-32-bit-pairs-10--kwh); current decoder calls them unused/unknown. |
| GB-I88-I103 | Smart-load ports 1-4 L1/L2 lifetime-energy U32 pairs | GridBOSS | `portal-correlated` | current | 8 | `DATA_MAPPING.md` §4. |
| GB-I104-I119 | AC-couple ports 1-4 L1/L2 lifetime-energy U32 pairs | GridBOSS | `portal-correlated` | current | 8 | Includes I119; I105-I108 are not status. |
| GB-I128/I129/I130 | Phase-lock/grid/generator frequency | GridBOSS | `portal-correlated` | current | 3 | `DATA_MAPPING.md` §4. |
| GB-I134-I253 | Exact mirror of GB-H134-H253 | GridBOSS | `lineage-inferred` | current | 1 | Firmware quirk in canonical map; not independent runtime data. |
| GB-H20 | Four-port 2-bit smart-port-mode packing contract | GridBOSS | `portal-correlated` | current | 1 | Full owner explanation and grade: [GridBOSS register boundary](gridboss.md#smart-port-mode-register-owner). |
| GB-H194-H198, GB-H224-H228 | GridBOSS generator charge settings, SOC/Vbat enable, remote on/off (H225), and warm-up, cool-down and remote auto turn-off times | GridBOSS | `asserted-unverified` | unresolved | 0 | Counts 0 because no setting semantic, local scale, or write request is established. The address → cloud-name labels are graded `portal-correlated` separately at the owner, [GridBOSS generator settings](gridboss.md#generator-settings-and-remote-start-705), which also holds the remaining grades. Local scale rests only on a reporter's table, and the H225 write request is unknown. The integration has read-only raw diagnostics and no write path. |
| GB-H229 b13, GB-H2101 b2 | Port 2 Use Shedding Mode enable; port 2 Smart Load "based on" (1 = SOC/Volt) | one GridBOSS, fw IAAB-1300 | `hardware-toggle-proven` | current | 2 | Portal Shedding Disable → Enable and Time → SOC/Volt on port 2: 229 0x5875 → 0x7875 and 2101 0x3a → 0x3e, every other register in 20 / 229-317 / 2099-2104 unchanged; reverting in the portal restored 0x5875 / 0x3a (dongle reads, 2026-09-29). Proves the portal-field → bit binding, not what the firmware does with the bit. The raw pairs are recorded in the `const/midbox.py` module docstring (smart port options change, not yet at the page pin). |
| GB-H229 b0-b12, b14 | Smart Load enable, Grid Always On, AC Couple enable, shedding enable (ports 1 and 3), 4-bit groups, bit = base + port - 1 | GridBOSS | `portal-correlated` | current | 14 | Cloud range-read names (pylxpweb `docs/inverters/GridBoss_43XXXXXX85.md`) plus live portal/app changes read back without restoring the original state (e.g. Smart Load enable p1/p2 set exactly bits 0/1). `const/midbox.py`. |
| GB-H229 b15 | Port 4 shedding enable | one GridBOSS, fw IAAB-1300 | `portal-correlated` | current | 1 | A Home Assistant write (not a vendor control) set 229 0x3077 → 0xb077 with port 4 in Smart Load, and the portal then showed "Smart Load 4 Use Shedding Mode: Enable"; reverted 0xb077 → 0x3077 (dongle reads, 2026-09-30). Raw pairs in the `const/midbox.py` docstring. Not `hardware-toggle-proven`: the change came from our write, not a portal control. |
| GB-H230-H269 | Smart Load / AC Couple / shedding start-end SOC (lo byte start, hi byte end), start-end voltage (÷10 V), shedding start PV power (÷10 kW) | GridBOSS | `portal-correlated` | current | 40 | Cloud range-read names fix register → field; byte order and PV scale from portal/app changes read back (245 0x5408 → 0x540a on AC start SOC p4 8 → 10; 254 = 4 for portal 0.4 kW), original state not restored. Voltage ÷10 from cloud "54" vs raw 540 only — not change-tested (unit runs SOC control). Raw pairs in the `const/midbox.py` docstring. |
| GB-H270-H317 | Smart Load (270-293) and AC Couple (294-317) time windows, 6 words per port, lo byte hour, hi byte minute | GridBOSS | `portal-correlated` | current | 48 | Cloud range-read names; app changes read back exactly at 282-287 (p3 SL) and 314/315 (p4 AC). Other ports by the same layout. `const/midbox.py`. |
| GB-H2101 b1, b3 | Ports 1 and 3 Smart Load "based on" | GridBOSS | `portal-correlated` | current | 2 | Portal changes set exactly these bits; not reverted. `const/midbox.py`. |
| GB-H2101 b4 | Port 4 Smart Load "based on" (1 = SOC/Volt) | one GridBOSS, fw IAAB-1300 | `hardware-toggle-proven` | current | 1 | With port 4 set to Smart Load (20 0x15 → 0x55), portal SOC/Volt → Time: 2101 0x3e → 0x2e, nothing else in 20 / 229-317 / 2099-2104 changed; reverted in the portal (SOC/Volt, Unused): 2101 0x2e → 0x3e, 20 0x55 → 0x15 (dongle reads, 2026-09-29). An earlier mobile-app "Time+SOC/Volt" choice on port 3 also set b4 (0x22 → 0x32); the app wrote port 4's bit. Raw pairs in the `const/midbox.py` docstring. Positions of `BIT_SMART_LOAD_BASE_ON_TIME_SOC_VOLT_n` and `BIT_MID_INSTALL_POSITION` are unpinned. |

## Individual-battery extended input ledger

For battery index `n`, the documented base is `B = 5002 + 30n`.

| Address | Current semantic | Scope | Evidence | Status | Claim count | Durable basis and qualification |
|---|---|---|---|---|---:|---|
| B+1 | Full capacity, Ah | individual battery | `lineage-inferred` | current | 1 | `DATA_MAPPING.md` §7. |
| B+2 | Charge-voltage reference, 0.1 V | individual battery | `lineage-inferred` | current | 1 | `DATA_MAPPING.md` §7. |
| B+3 | Charge-current limit, 0.1 A | individual battery | `lineage-inferred` | current | 1 | `DATA_MAPPING.md` §7. |
| B+6 | Battery voltage, 0.01 V | individual battery | `lineage-inferred` | current | 1 | `DATA_MAPPING.md` §7. |
| B+7 | Battery current, signed 0.1 A | individual battery | `lineage-inferred` | current | 1 | `DATA_MAPPING.md` §7. |
| B+8 low/high | SOC / SOH, 1% bytes | individual battery | `lineage-inferred` | current | 2 | `DATA_MAPPING.md` §7. |
| B+9 | Cycle count | individual battery | `lineage-inferred` | current | 1 | `DATA_MAPPING.md` §7. |
| B+12/B+13 | Maximum/minimum cell voltage, 0.001 V | individual battery | `lineage-inferred` | current | 2 | `DATA_MAPPING.md` §7. |
| B+14 low/high | Maximum/minimum-temperature cell numbers | individual battery | `portal-correlated` | current | 2 | Live local/cloud capture corrected the old swap. |
| B+15 low/high | Maximum/minimum-voltage cell numbers | individual battery | `portal-correlated` | current | 2 | Same capture as B+14. |
| B5002-B5121 | Four-slot local Modbus ceiling on the captured inverter/dongle path | tested rotating-bank reports | `asserted-unverified` | current; family portability unresolved | 0 | `memory/issue-258-battery-rr-reg96-unreliable.md`: 120 registers = 4×30, explicit 5/6-slot reads returned EMPTY, wrong fifth-slot commit `962af29` reverted by `5e1e20a`. Current code’s four-block read is only `verified-against-code`, not additional hardware proof. More than four packs require rotation accumulation, cloud backfill, or direct BMS transport. |

<!-- counted-ledger:end -->

## Schedule write evidence boundary

These claims elaborate the counted schedule rows; they do not add to the ratio.

| Claim | Family scope | Evidence | Status | Durable basis |
|---|---|---|---|---|
| Each schedule block is consecutive start/end pairs: base/+1 window 1, +2/+3 window 2, and +4/+5 window 3 where configured. | Families per schedule: `control_families.py` → `SCHEDULE_FAMILIES` | `portal-correlated` | current | [`DATA_MAPPING.md` schedule table](../../docs/DATA_MAPPING.md#schedule-time-window-registers-277--295--312) and live named-register probes. |
| Packed time is `hour \| (minute << 8)`; hour low byte, minute high byte. | Schedule families represented by the captured probes | `portal-correlated` | current | FlexBOSS21/SNA probes plus `time.py::_decode_from_cache`; example 01:05 → H211 raw 1281. |
| Current LOCAL/HYBRID schedule writes issue one packed-register call documented as Modbus FC06 through `EG4ScheduleTimeEntity._async_set_value_locked()` and `EG4DataUpdateCoordinator.write_register()` — since the #570 audit review round 5 (part of the PR #600 change set) only on a positively resolved non-off-grid family; off-grid/unresolved families route through that schedule's own cloud write path — writeTime families (Generator/Off-Grid/Peak Shaving, including an off-grid inverter's Generator Charge schedule) use the atomic `write_time_parameter` portal call, classic families (AC Charge/First, Forced Charge/Discharge) use the per-field hour/minute writes (routing corrected in review round 10; an earlier revision said "classic cloud field writes" for all of them) — and a pure-LOCAL install raises. **One exception (#766):** the AC Charge window-1 start (H68) writes locally on a pure-LOCAL entry (`is_local_only()` with no cloud client, last update successful) whose published device data passes `utils.py` → `allows_local_ac_charge_start_1_write`. That pre-check requires an inverter row with no `error` and no `identity_unavailable` (so the config-only static frame is refused), `EG4_OFFGRID` with type 54 and no `family_source`, the stored model string `EG4-15KXP`, and the session-cached firmware `ceaa-0709`. In LOCAL mode the model is the entry's stored discovery result and the firmware is read once per session, so neither is live. The write therefore goes through `EG4DataUpdateCoordinator.write_ac_charge_start_1_verified`. It refuses any value that is not a packed time (low byte hour ≤ 23, high byte minute ≤ 59; `utils.py` → `is_packed_schedule_time`). It resolves the attachment with `ac_charge_start_1_capability`, which mirrors #745's `quick_charge_dongle`: cached gate, live inverter object and serial, transport identity, link state, and the expected owner-issued bus config. Inside the bus transaction it checks that attachment again, then reads the serial, H19, H0-H1 (decoded with `InverterModelInfo.from_registers` → `get_model_name(54)`) and the raw H7-H10 words. The raw words must be `ceaa` case-insensitively for H7-H8, and exactly `0x0700` / `0x0109` for H9 / H10. It checks the attachment once more after the reads. Only then does it send `write_parameters({68: value})`, and it raises if that write is not acknowledged. A failed read raises before any write. With a cloud client the unit keeps the cloud route. Every other schedule register on it keeps the fail-closed routing, and the clear-schedule button stays cloud-only. | Current integration path | `verified-against-code` | current | [`time.py`](../../custom_components/eg4_web_monitor/time.py) → `EG4ScheduleTimeEntity._local_write_proven`, [`utils.py`](../../custom_components/eg4_web_monitor/utils.py) → `ac_charge_start_1_local_allowed`, and [`coordinator.py`](../../custom_components/eg4_web_monitor/coordinator.py) → `write_ac_charge_start_1_verified`, in the #766 change set; tests in `tests/test_issue_766_h68_local_write.py` (real coordinator, fake bus) and `tests/test_time_entities.py` → `TestIssue766LocalH68Write`. No transport wire capture is claimed for the integration's own write. The other schedule rows are `portal-correlated` from CLOUD probes. The only local off-grid schedule write evidence is the one #766 H68 capture below, so the fail-closed routing stands everywhere else (#563's clear-schedule button recorded the same posture first). |
| A local FC06 write of H68 = `0x1E0E` was ACKed and read back `0x1E0E`. The unit's own display then showed 14:30 for 180 s. Writing `0x000F` restored it, confirmed by readback. | the H68 tested unit | `asserted-unverified` | current on tested unit | Reporter statement on [#766](https://github.com/joyfulhouse/eg4_web_monitor/issues/766): one guarded write with automatic restore, read on the front panel by the reporter, no cloud involved. Same grade and reason as the #745 local H234 row in [H234 on CCAA firmware](#h234-on-ccaa-firmware). `hardware-toggle-proven` does not apply, because the action was a Modbus write rather than a vendor control. `portal-correlated` does not apply either, because the legend defines it as the EG4 portal or mobile app exposing the value, and a front panel is neither. The observation still has weight that a readback lacks: if a wrong-but-writable register had taken the write (#476), the display's start time would not have moved. |
| H69-H73 were unchanged across that H68 write. | the H68 tested unit | `asserted-unverified` | current | [#766](https://github.com/joyfulhouse/eg4_web_monitor/issues/766) states it; only H69's word (`0x1E0A`) is quoted. These registers were read, never written, so none of them gains write evidence. |
| The reporter's H69 = `0x1E0A` agreeing with the 10:30 end time HA shows adds no independent evidence. In LOCAL mode HA decodes H69 with this same packing. | LOCAL decode path | `verified-against-code` | current | `time.py` → `decode_schedule_boundary`. Corroboration for H69 needs the unit's display end time, not HA's. |
| The reporter's raw H7-H10 words `0x6563 0x6161 0x0700 0x0109` decode to the string `ceaa-0709`. H7/H8 give byte-swapped ASCII `ceaa`, and the version digits are the high byte of H9 (`07`) and the low byte of H10 (`09`). The decode discards H9's low byte (`00`) and H10's high byte (`01`), so the string does not establish the full build identity. For that reason the #766 live check compares the raw words, not the string. | local firmware decode; #766 live check | `verified-against-code` | current | pylxpweb 0.10.0b20 `transports/_register_readers.py` → `decode_firmware_from_registers`; `coordinator.py` → `write_ac_charge_start_1_verified` and `utils.py` → `H68_TESTED_FIRMWARE_VERSION_WORDS` in the #766 change set. Pinned by `tests/test_issue_766_h68_local_write.py` → `test_reporter_raw_words_decode_to_gated_firmware` and the `lossy-decode-match` case. Whether the unit runs the same build as the decoded CEAA images is not claimed here. |

**Why the #766 exception is H68 on one unit, LOCAL only.** The ladder classifies evidence and decides write access; it does not grade.

- **Rung 1 is not met.** It needs an independent observation that the intended physical state changed and a complete raw before/after delta. The display edits read H68 alone, and the local write was observed only as the stored setting on the front panel. Charging was never observed. On the decoded CEAA images the off-grid charge decision combines the H68-H73 schedule evaluator with battery-control mode (H21 b7 row), so whether a written time changes charging is not shown.
- **Rung 2 is met, and the write is gated as rung 2 requires.** The canonical pylxpweb definition is the schedule table: `constants/registers.py` → `SCHEDULE_CONFIGS[ScheduleType.AC_CHARGE] = ScheduleConfig("HOLD_AC_CHARGE", 68)`, with `constants/scaling.py` → `pack_time` (hour low byte, minute high byte). The independent hardware capture is the display-edit raw pair with restoration in the H68 tested-unit row, which agrees with it. The gate is the pure-LOCAL identity gate with live re-reads described in the routing row above.
- **pylxpweb also carries a conflicting per-register row.** `registers/inverter_holding.py` defines H68 as `ac_charge_start_hour_1`, 0..23 (pylxpweb 0.10.0b20, `fe501a3`). The #766 capture (`0x1E0E` for 14:30) contradicts that row on the tested unit, as the #277 schedule fix had already assumed. The integration writes through the schedule definition, never the per-register row.
- **This is not the #745 case.** #745 diffed H0-H399 around a vendor cloud action and observed a physical effect: battery power moved from -648 W to +4804 W and back to -699 W ([H234 on CCAA firmware](#h234-on-ccaa-firmware)). #766 read only H68 and observed no physical effect. The two share only the shape of the gate: one identity, re-read on the bus before writing.

The scope stops at the evidence:

- H69-H73 share the packing but were only read. Extending by packing is the neighbouring-register inference that the ladder never lets write.
- Type 54 spans SNA12K-US, 12000XP v1/v2 and 6000XP, and nothing here covers other firmware builds. The gate therefore requires the live H0-H1 model decode and the exact raw H7-H10 words, not just the family.
- HYBRID entries already have a working cloud route, and their behaviour is unchanged.

Each of these needs the same capture before it widens: a display edit with raw before/after and restore, per register, per unit.


No raw wire evidence establishes a firmware-level FC16 rejection. The current integration’s single-register FC06 path is `verified-against-code`; the rejection comment remains `asserted-unverified` and is not a hardware claim.

## Keeper notes

### I67 `0x7F` sentinel

| Fact | Evidence | Status | Boundary |
|---|---|---|---|
| I67 is the battery-temperature word. | `portal-correlated` | current | Local I67 and cloud `tBat` feed the same field in current mappings. |
| Raw `0x007f`/127 represents no battery-temperature reading on a no-BMS secondary. | `portal-correlated` | current | Normalize only this field to unknown; do not publish 127 °C or confuse it with register I127. |
| No qualifying induced before/after raw capture is present in the cited durable record. | `asserted-unverified` | unresolved | This is an evidence-inventory absence claim, not code behavior; a code citation cannot prove that no capture exists. |
| pylxpweb normalizes the exact battery-temperature value 127 to `None` on every construction path. | `verified-against-code` | current | [`data.py` at `204b95d`](https://github.com/joyfulhouse/pylxpweb/blob/204b95d/src/pylxpweb/transports/data.py#L62-L70) defines the sentinel; [`__post_init__`](https://github.com/joyfulhouse/pylxpweb/blob/204b95d/src/pylxpweb/transports/data.py#L312-L321) performs the normalization. This code fact does not upgrade the hardware observation. |

### Inverter AC Couple End SOC 101 and 255 (cloud-only, #352/#768)

`_12K_HOLD_AC_COUPLE_{START,END}_SOC` are cloud-only named holdParams with no
pinned register. This note sits outside the counted ledger.

| Fact | Evidence | Status | Boundary |
|---|---|---|---|
| The Luxpower portal's AC Couple End SOC help text reads "In off grid mode, it exits AC couple after SOC reaches End SOC. Set to 101%, allowing the AC Couple bypass to take load after being fully charged". | `portal-correlated` | current for the UI text | [#768](https://github.com/joyfulhouse/eg4_web_monitor/issues/768) screenshot of the `na.luxpowertek.com` working-mode page (Gen Function → AC coupling, help dialog open). Grades the displayed help text only. The text describes off-grid mode; on-grid behaviour at 101 is undocumented. The EG4 portal's handling of 101 is unobserved. |
| The reporter's portal accepted 101: the same screenshot shows 101 in the End SOC input box. | `asserted-unverified` | unresolved | #768 reporter statement. Nothing in the screenshot shows the value was submitted (Set) or read back. It may be typed and unsent. |
| The reporter's unit is an LXP-LB-BR 10kW. | `asserted-unverified` | current as reported | #768 reporter statement. The issue diagnostics carry device type code 44, which `_config_flow/discovery.py` → `DEVICE_TYPE_CODE_LXP_LB` labels "LXP-LB-BR 10K" (a code mapping, not hardware proof), while the cloud model string is `LXP-LB-US 10K` and the local transport model is `LXP-LB-10K`. |
| The cloud stores 101 for End SOC and the firmware keeps AC coupling running after a full charge. | `asserted-unverified` | unresolved | #768 reporter statement. The attached diagnostics hold `end_soc` 100 for that inverter, captured after HA wrote 100, so no getter readback of 101 exists. A submitted portal write of 101, a `get_inverter_ac_couple_soc_limits` readback, and an observed AC-couple state at full SOC would settle it. |
| The portal displays END 255 (with START 100) on units in factory state. | `portal-correlated` | current for the display | The #668 row in [the LXP-LB-EU 12K section](#lxp-lb-eu-12k-ac-charge-evidence-668) records the portal showing start=100, end=255; four factory-state probe dumps cited in pylxpweb `ControlEndpoints.set_inverter_ac_couple_end_soc` read the same pair. |
| END 255 means AC coupling is disabled / never stops. | `inferred` | unresolved | Inferred from 255 appearing only in factory-state dumps paired with START=100. No portal label or help text defines 255, and no behaviour at 255 was observed. 101 and 255 are distinct stored values; neither is a renamed form of the other. |
| The integration writes END 0-101 and displays a stored 101 as 101. 255 reads unknown with `disabled_sentinel: true` and is not writable from the slider. START stays 0-100. No family gate applies. Before sending END 101 or publishing it as an optimistic value, the entity reads the installed pylxpweb version in the executor and refuses 101 unless it is 0.10.0b21 or newer; an unreadable or unparsable version also refuses, with a message saying the version cannot be confirmed. Errors raised by the cloud setter itself propagate unchanged. | `verified-against-code` | current after [PR #770](https://github.com/joyfulhouse/eg4_web_monitor/pull/770) | `const/limits.py` → `AC_COUPLE_END_SOC_MAX`; `number.py` → `ACCoupleSOCNumberBase.native_value`, `ACCoupleSOCNumberBase.async_set_native_value`, `_pylxpweb_end_soc_101_refusal` and `ACCoupleEndSOCNumber`. The library side is [pylxpweb PR #427](https://github.com/joyfulhouse/pylxpweb/pull/427), merged as `873c53c`, whose `ControlEndpoints.set_inverter_ac_couple_end_soc` accepts 0-101 or 255; pylxpweb [0.10.0b21](https://github.com/joyfulhouse/pylxpweb/releases/tag/v0.10.0b21), published 2026-12-18, carries it (`873c53c` is an ancestor of tag `v0.10.0b21`), which is why the gate's minimum is 0.10.0b21. The manifest pin is not part of this change. This grades what the code does, not whether any inverter honours 101. |

### Four-slot individual-battery ceiling

| Fact | Evidence | Status | Boundary |
|---|---|---|---|
| The captured inverter/dongle Modbus path exposes at most four 30-register battery slots, B5002-B5121. | `asserted-unverified` | current; portability unresolved | Durable narrative: `memory/issue-258-battery-rr-reg96-unreliable.md`; the raw capture files are not in this repository. |
| Explicit fifth/sixth-slot probe reads returned EMPTY; the attempted fifth-slot implementation was reverted. | `asserted-unverified` | current | `memory/issue-258-battery-rr-reg96-unreliable.md`; do not restate `DATA_MAPPING.md`’s “max 5” as established hardware fact. |
| Systems with >4 packs may surface more identities through reported firmware rotation. | `asserted-unverified` | unresolved | No endpoint, field, widget, or preserved portal agreement is cited. Rotation is firmware-dependent and its trigger remains unknown; accumulate observed identities by serial, but do not treat slot count as physical pack count. |

## Must-not-regress register claims

These historic claims are excluded from the current-claim denominator. `refuted` is a status; **Evidence** grades the disproof.

| Historic claim | Evidence | Status | Current bounded result | Durable basis |
|---|---|---|---|---|
| H110 b8 is Green/Off-Grid Mode. | `portal-correlated` | refuted | H110 b8 is **UNKNOWN**. The wrong b8 write was ACKed and did not control Green Mode; no PVCT/CT function is claimed. H110 b14 is `hardware-toggle-proven` on the tested 18kPV unit. | [Contradiction C5](../60-history/open-contradictions.md); `memory/issue-476-green-mode-bit14.md`. |
| H110 b5 is Take Load Together. | `hardware-toggle-proven` | refuted | The named Take Load Together control toggled b10 while b5 stayed set throughout; b10 was restored byte-perfectly. | [pylxpweb #242 live-capture record](https://github.com/joyfulhouse/pylxpweb/issues/242#issuecomment-5152609179). |
| H110 b6 is Buzzer. | `portal-correlated` | refuted | Current candidate is b7; b6 is unknown. | Safe register map and portal correlation. |
| H110 b9 is Battery ECO. | `portal-correlated` | refuted | Current candidate is b15; b9 is unknown. | Safe register map and raw correlation. |
| 12000XP/off-grid I123 is generator power. | `firmware-proven` | refuted | It is an ARM-initialization counter modulo 65,536 with nominal ~1 Hz increment. | `OFFGRID_GENERATOR_REGISTERS.md`. |
| Off-grid I124-I126 are generator energy. | `firmware-proven` | refuted | I124 is status/metadata; I125-I126 are one U32 status word. | `OFFGRID_GENERATOR_REGISTERS.md`. |
| Hybrid I131/I132 are L1/L2 apparent power. | `firmware-proven` | refuted | I131 is a sign-split DSP quantity; I132 is an event counter. Exact I131 physical label remains unresolved. | `HYBRID_EPS_REGISTERS.md`. |
| I21/I22 are usable EPS S/T voltage on observed US split-phase hardware. | `firmware-proven` | refuted | Decoded values are not those voltages; exact replacement semantics remain unresolved. | Both EPS firmware analyses. |
| I129/I130 represent only the EPS-load subset. | `firmware-proven` | refuted | They are combined backup-path L1/L2 active power on off-grid firmware. | `OFFGRID_EPS_REGISTERS.md` plus `DATA_MAPPING.md` backup-output comparison. |
| I171/I172-I173 are whole-home consumption. | `portal-correlated` | refuted | They are inverter-served `Eload_day` / `Eload_all`. | `DATA_MAPPING.md` consumption-vs-load-energy section. |
| I32/I48-I49 `Erec` is load energy. | `portal-correlated` | refuted | It is AC/grid charge energy. | `DATA_MAPPING.md` `Erec` correction. |
| GridBOSS I105-I108 carry smart-port status. | `portal-correlated` | refuted | GB-H20 carries mode; GB-I104-I119 are energy words. | [GridBOSS owner note](gridboss.md#smart-port-mode-register-owner). |
| H21 contains grid peak-shaving enable. | `portal-correlated` | refuted | Current correlated enable is H179 b7. | `DATA_MAPPING.md` H179 section. |
| H231 is peak-shaving power or a high word. | `portal-correlated` | refuted | H206/H232 are period-1/period-2 power; H231 meaning is unknown. | `memory/live-write-window-findings.md` and canonical holding map. |
| H103 is a percentage on EG4 hybrids. | `portal-correlated` | refuted for hybrids, and for an [LXP-LB 10K and LXP-EU 12K](#units-that-differ-between-families); open on an LXP 3.6K and off-grid | Raw units are 100 W and portal/UI displays kW. | `DATA_MAPPING.md` H103 raw/UI examples; [#274](https://github.com/joyfulhouse/eg4_web_monitor/issues/274) for the LXP-LB. |
| H66 is a percentage on EG4 hybrids. | `portal-correlated` | refuted for hybrids only; [open off-grid](#units-that-differ-between-families) | Raw units are 100 W and portal/UI displays kW. | `DATA_MAPPING.md` power-control section. |
| I67 raw 127 is 127 °C or means register I127. | `portal-correlated` | refuted | It is the no-temperature sentinel value inside I67. | I67 keeper note above. |
| B+14/B+15 use the old swapped cell-index map. | `portal-correlated` | refuted | B+14 is temperature cell numbers; B+15 is voltage cell numbers. | `DATA_MAPPING.md` live local/cloud capture. |
| H64 is the PV-charge power entity target. | `portal-correlated` | refuted | H64 remains a legacy percent command; current PV-charge power target is H74. | `DATA_MAPPING.md` H64/H74 correction. |

## Peak-shaving current map

| Function | Register | Evidence | Status | Qualification |
|---|---|---|---|---|
| Enable | H179 b7 | `portal-correlated` | current | Complete raw before/after and restoration record is absent. |
| Period-1 power / SOC / voltage | H206 / H207 / H208 | `portal-correlated` | current | H206 is 0.1 kW. |
| Period-2 SOC / voltage / power | H218 / H219 / H232 | `portal-correlated` | current | H231 is not a high word. |
| Two schedule windows | H209-H212 | `portal-correlated` | current | Packed time; family-gated to `EG4_HYBRID`. |

## pylxpweb's consolidated register map

pylxpweb has a wider, machine-readable map: [`register-map.yaml`](https://github.com/joyfulhouse/pylxpweb/blob/b0d667a303463f4246d6961323ac49e8005b79a3/docs/registers/register-map.yaml), summarised in [`REGISTERS.md`](https://github.com/joyfulhouse/pylxpweb/blob/b0d667a303463f4246d6961323ac49e8005b79a3/docs/registers/REGISTERS.md) ([pylxpweb #457](https://github.com/joyfulhouse/pylxpweb/pull/457)). It covers 2,780 register and family pairs, including many this page has no row for, and lists where its sources disagree. Since [pylxpweb #468](https://github.com/joyfulhouse/pylxpweb/pull/468) it also compares the families address by address: [`FAMILIES.md`](https://github.com/joyfulhouse/pylxpweb/blob/b0d667a303463f4246d6961323ac49e8005b79a3/docs/registers/FAMILIES.md), with one row per address in `family-comparison.yaml`.

- **This page still decides.** The map is a place to look first and a list of leads. It has not been reconciled with this page row by row, so a difference between them is an open question, not a correction.
- **Its grades are not this wiki's grades.** It uses live-confirmed, owner-reported, cloud-correlated, vendor-documented and inferred, defined in `REGISTERS.md`. Regrade a claim from its own evidence before adding a row here.
- **It never says that a write is safe.** Its live-confirmed entries come from one 18KPV, one FlexBOSS21 and one GridBOSS. For off-grid and LXP models it has only what owners published.
- **H20 (PV input mode) is unresolved there** and has no counted row here. What is known per model is [below](#h20-per-model).

## What the model families share

The families here are EG4 hybrids (12KPV, 18KPV, FlexBOSS), EG4 off-grid (12000XP, 6000XP) and LXP. The GridBOSS is separate. The tables below are outside the counted ledger. They list only what an agent must know before reusing a register on another model; the full comparison is [`FAMILIES.md`](https://github.com/joyfulhouse/pylxpweb/blob/b0d667a303463f4246d6961323ac49e8005b79a3/docs/registers/FAMILIES.md).

**Rule: a register number may carry over between inverter families. Its unit, range and value names may not.**

| Claim | Evidence | Basis and limits |
|---|---|---|
| No setting was found at a different address on another inverter family. | `inferred` | From the comparison of 460 shared addresses. Only 125 have evidence from an off-grid unit; 171 rest on protocol tables and 94 were not checked. Refuted by one setting that moves. |
| The write handlers line up across the inverter images. 22 of 60 comparable 12000XP registers and 34 of 80 on the 6000XP have the same limits as FAAB-27; shifting the map by one register lowers that to 14-18 % and 21-26 %. | `firmware-proven` | [`FIRMWARE.md`](https://github.com/joyfulhouse/pylxpweb/blob/f634bdfde672148efedb9ddfd77592e66db04430/docs/registers/live/FIRMWARE.md#other-families), images CEAA-05, CCAA-xx15 and FAAB-27. It also shows that most limits differ. |
| Off-grid is not one device. The 12000XP, 6000XP and Luxpower's SNA PRO-EU differ in H67 and H233. | `portal-correlated` | [#760](https://github.com/joyfulhouse/eg4_web_monitor/issues/760), [#659](https://github.com/joyfulhouse/eg4_web_monitor/issues/659) and the [H233 boundary](#h233-off-grid-access-boundary). |

**Limits:** the evidence is one or two firmware versions per model. `FIRMWARE.md` compares one ARM image per family; I171-I173 rest on another 12000XP build (ceaa-0709). There is no LXP image. Nobody has traced what the DSP does with H20 or H66.

### Units that differ between families

| Register | EG4 hybrids | Off-grid | Off-grid evidence |
|---|---|---|---|
| H66, AC charge power | 0.1 kW | Percent fits: the portals of two 12000XPs and an SNA PRO-EU show 100, and the XP images refuse 101 and above. No measured charge power confirms it. Tracked in [#817](https://github.com/joyfulhouse/eg4_web_monitor/issues/817). | `portal-correlated` for the value 100; `inferred` for percent |
| H177, generator input limit | 0.1 kW | 1 W on an SNA PRO-EU: raw 7370, portal 7370. Watts fit the 12000XP too: portals show 5000 and 10000, another unit reads raw 15000. | `portal-correlated` ([#760](https://github.com/joyfulhouse/eg4_web_monitor/issues/760), [dump](https://github.com/joyfulhouse/pylxpweb/blob/b0d667a303463f4246d6961323ac49e8005b79a3/docs/inverters/SNA12KUS_52XXXXXX68.md), [#289](https://github.com/joyfulhouse/eg4_web_monitor/issues/289), [#659](https://github.com/joyfulhouse/eg4_web_monitor/issues/659)) |
| H176, AC input limit | 0.1 kW | 0.1 kW on an SNA PRO-EU. On 12000XPs, raw 240 ([#659](https://github.com/joyfulhouse/eg4_web_monitor/issues/659)) and a portal value of 24 ([#289](https://github.com/joyfulhouse/eg4_web_monitor/issues/289)) fit that, but another portal shows 2400 ([dump](https://github.com/joyfulhouse/pylxpweb/blob/b0d667a303463f4246d6961323ac49e8005b79a3/docs/inverters/SNA12KUS_52XXXXXX68.md)). | `portal-correlated` for the PRO-EU; `inferred` for the 12000XP |
| H115, H134, frequency derating | 0.001 Hz | 0.01 Hz on an SNA PRO-EU: 5020 and 4980 on a 50 Hz grid | `inferred` from the grid frequency |

**LXP-EU 12K and LXP-LB 10K** units follow the hybrid scales in the registers below, not the units in Luxpower's table (`portal-correlated`). The portal dumps ([LXP-EU 12K](https://github.com/joyfulhouse/pylxpweb/blob/b0d667a303463f4246d6961323ac49e8005b79a3/docs/inverters/LXPEU12K_43XXXXXX13.md), [LXP-LB 10K](https://github.com/joyfulhouse/pylxpweb/blob/b0d667a303463f4246d6961323ac49e8005b79a3/docs/inverters/LXPUS810K_43XXXXXX94.md)) and the raw words ([#668](https://github.com/joyfulhouse/eg4_web_monitor/issues/668), [#603](https://github.com/joyfulhouse/eg4_web_monitor/issues/603)) come from the same models, but were not read at the same time:

- H115, H134, H176 and H177 match on both. Examples: 50.25 Hz for raw 50250, and 12 kW for raw 120.
- H74 and H103 match on the 12K: 12 kW for raw 120. H103 also matches on an LXP-LB: 12.1 kW for raw 121 ([#274](https://github.com/joyfulhouse/eg4_web_monitor/issues/274)).
- H66 and H82 are open. The 12K portal shows 5.5 for H66, which fits kW.
- An LXP 3.6K reads 100 in H66, H74, H82 and H103, which fits percent ([#767](https://github.com/joyfulhouse/eg4_web_monitor/issues/767); `inferred`, there is no portal value).

### Values that mean something else

| Register | EG4 hybrids | Off-grid | Off-grid evidence |
|---|---|---|---|
| H20 | PV input mode, 0-7 | See [H20 per model](#h20-per-model) | |
| H21 b7 | AC charge enable, by the portal's name | Stored but not used in the CEAA and CCAA images | `firmware-proven` ([#570](https://github.com/joyfulhouse/eg4_web_monitor/issues/570#issuecomment-5273044579)) |
| H67, H161 | H67 stops AC charging; H161 is inert | H161 stops it | `firmware-proven`, same source |
| H234 | Quick-charge minutes; H233 b0 starts the charge | On a 6000XP, a nonzero H234 alone starts it | [H234 on CCAA](#h234-on-ccaa-firmware) |
| H11, reboot | b7 in the 18KPV table | b5 in the 6000XP table, which is a BMS charge switch on the 18KPV | `asserted-unverified` (protocol tables). **Never offer a reboot bit.** |

Input registers I21, I22, I123-I125, I131 and I132 are reused for other quantities off-grid; the ledger has their rows.

### EPS energy per leg

What I133-I138 hold differs between models ([#852](https://github.com/joyfulhouse/eg4_web_monitor/issues/852)).
`asserted-unverified`, from readings of these units only:

**Real per-leg energy: 12000XP (type code 54, ceaa-0709).** The legs differ and add up to the whole-inverter counter
(I35, I54/I55): today to 0.1 kWh, lifetime to 4 kWh in 7190. Local readings of at least two units:

| Diagnostics | Today L1 + L2, whole | Lifetime L1 + L2, whole |
|---|---|---|
| [#617](https://github.com/joyfulhouse/eg4_web_monitor/issues/617) | 13.5 + 17.5, 31.0 | 2374.9 + 2454.6, 4828.5 |
| [#725](https://github.com/joyfulhouse/eg4_web_monitor/issues/725) | 4.1 + 2.1, 6.1 | 3671.3 + 3522.4, 7190.0 |
| [#730](https://github.com/joyfulhouse/eg4_web_monitor/issues/730) | 1.5 + 1.7, 3.2 | 44.7 + 28.7, 73.4 |

**The whole output on both legs:**

- an 18kPV and a FlexBOSS21 (both FAAB-2727), and an 18kPV with type code 44 (FAAB-2525,
  [#165](https://github.com/joyfulhouse/eg4_web_monitor/issues/165)): L1, L2 and the whole-inverter counter are equal
- an LXP-LB-BR: an owner reports the same for the lifetime values. In their export of 7 December, off-grid from
  17:00 to midnight, EPS Energy counted 5.1 kWh. L1 and L2 power, summed over that time, gave 5.2 kWh together
  (2.2 and 3.0). So the whole-inverter counter is right there, with unequal loads on the legs.

Not known: what other models do, and why L1 and L2 power together exceeded EPS Energy in the daytime hours of that
export. According to the owner, a separate grid-tied inverter was feeding in then. The sensors stay, disabled by default.

### H20 per model

| Model and firmware | Accepted | Names | Evidence |
|---|---|---|---|
| Hybrid, FAAB-27 | 0-7 | No PV, PV1, PV2, PV3, PV1&2, PV1&3, PV2&3, all three | `firmware-proven`: write handler `0x08045D8C`, voltage check `0x0804FC84` |
| 12000XP, CEAA-05 | 0-4; 1 and 2 later become 4 | 0 "DC source input", 3 "Same for 2 MPPTs", 4 "PV1,PV2,independent"; 1 and 2 are "NULL" | `firmware-proven`: write handler `0x080346DA`, menu `0x08008488` |
| 6000XP, CCAA-xx15 | 0-4; 1 and 2 later become 4 | No text in the image. The 12000XP names are only a guess here. | `firmware-proven` for the limit (`0x08039368`); `inferred` for the names |
| LXP-LB-BR, EAAB-2A2B, two units | On one unit the portal set all eight modes, and the low byte followed. The other was only seen at `0x0200`. | The portal lists the eight hybrid names | `portal-correlated` ([#798](https://github.com/joyfulhouse/eg4_web_monitor/issues/798)) |

- All addresses are from [`FIRMWARE.md`](https://github.com/joyfulhouse/pylxpweb/blob/f634bdfde672148efedb9ddfd77592e66db04430/docs/registers/live/FIRMWARE.md#h20-location-encoding-and-meaning).
- **The high byte reads 0** on the hybrid and XP images. On the two LXP-LB-BR units it reads `0x02`. The same two units read a plain 0 on the older EAAB-2728 ([#603](https://github.com/joyfulhouse/eg4_web_monitor/issues/603)), so it came with the update or a setting changed since. What it means is unknown. Do not build a write on it. The select masks it for display only, on this firmware.
- **Unknown:** what each mode does to the PV inputs on an XP. No XP was tested live.
- What the integration allows: [controls](../10-integration/controls-and-writes.md).

### Registers that are missing off-grid

| Claim | Evidence | Basis |
|---|---|---|
| The CEAA-05 and CCAA-xx15 images have no write handler for H16, H22, H67, H115-H118 and H134-H136. H16 and H22 can still be read. | `firmware-proven` | [`FIRMWARE.md`](https://github.com/joyfulhouse/pylxpweb/blob/f634bdfde672148efedb9ddfd77592e66db04430/docs/registers/live/FIRMWARE.md#main-blocks) |
| The 12000XP image ceaa-0709 has no I30, I44-I45 or I171-I173. For I171-I173 the unit answers 0, not an error, while the portal shows a real total. Load Energy is therefore not available for an inverter with a local connection. | `firmware-proven` for the missing cases; `portal-correlated` for the totals | [`OFFGRID_GENERATOR_REGISTERS.md`](../../docs/reference/firmware/OFFGRID_GENERATOR_REGISTERS.md) dispatcher cases; [#818](https://github.com/joyfulhouse/eg4_web_monitor/issues/818) |
| I14 on a 12000XP is not a grid voltage: two units read 2355.3 and 614.5 at the library's scale. Its meaning is unknown. | `asserted-unverified` | [#730](https://github.com/joyfulhouse/eg4_web_monitor/issues/730) diagnostics |

## Source hierarchy

The canonical vocabulary and ladder live in the [llmwiki README](../README.md#evidence-grade-legend). For this ledger, implementation tables and `DATA_MAPPING.md` cannot by themselves establish a hardware semantic. Passing tests establish software consistency only; they never promote a register mapping to `hardware-toggle-proven`.

Detailed derivations remain in [`DATA_MAPPING.md`](../../docs/DATA_MAPPING.md), [`OFFGRID_GENERATOR_REGISTERS.md`](../../docs/reference/firmware/OFFGRID_GENERATOR_REGISTERS.md), [`OFFGRID_EPS_REGISTERS.md`](../../docs/reference/firmware/OFFGRID_EPS_REGISTERS.md), and [`HYBRID_EPS_REGISTERS.md`](../../docs/reference/firmware/HYBRID_EPS_REGISTERS.md), subject to this page’s precedence and grades.

## LXP-LB-EU 12K AC charge evidence (#668)

Scope: the [original report](https://github.com/joyfulhouse/eg4_web_monitor/issues/668),
including its October 14 log and diagnostics, October 20 screenshots, and
[October 21 reporter clarification](https://github.com/joyfulhouse/eg4_web_monitor/issues/668#issuecomment-6314749036).
The attachments were inspected directly; no live writes were performed.

| Observation or claim | Evidence and grade |
|---|---|
| Reported hardware is LXP-LB-EU 12K, firmware `FAAB-2525` / `fAAB-2525` | Issue diagnostics `devices` model/firmware fields; `asserted-unverified` for the physical hardware identity. The local configuration also spells the model `LXP-EU-12K`. |
| H67=4 is rejected, rather than successfully stored and later changed by firmware | Original log at 16:37:29 and 16:37:39: FC06 exception 03, then cloud `REMOTE_SET_ERROR`; HA screenshots show optimistic 4 returning to 100. `asserted-unverified` for hardware rejection (no controlled raw before/after pair). |
| Start SOC is 5; stop SOC is 100 in the diagnostic snapshot | Named parameters `HOLD_AC_CHARGE_START_BATTERY_SOC=5`, `HOLD_AC_CHARGE_SOC_LIMIT=100`; the October 21 app screenshot independently shows Start AC Charge SOC=5. `portal-correlated` for the displayed start value and named read, not a write proof. |
| Stop must exceed start on the reporter's setup | October 21 reporter statement, after reporting rejection of values at or below 5. `asserted-unverified` for the firmware inequality. App screenshot shows AC Battery Charge Level=6 and separate AC Charge End Battery SOC=0; portal screenshot shows Stop AC Charge SOC=8. These are different captures, not a controlled write/restore sequence. |
| H161 is not a second name for this H67 stop setting | Diagnostics carry `HOLD_AC_CHARGE_END_BATTERY_SOC=0` separately; the app displays a separate end-battery field. `portal-correlated` for the distinction; writable semantics on this LXP firmware remain unestablished. |
| AC-couple and system SOC controls are separate | October 21 AC-coupling screenshot displays start=100, end=255 while its HA end entity is blank; diagnostics carry System Charge SOC Limit=101. `portal-correlated` for the displayed distinctions. Do not turn 255 into a writable percentage or discard the distinct 101 sentinel. |
| Discharge-cutoff hints do not establish strict universal inequalities | October 20 screenshots say off-grid cutoff should be **less than or equal to** on-grid, and on-grid **greater than or equal to** off-grid. `portal-correlated` for the UI text, not firmware proof; reporter prose also contradicts itself across comments. |

The software boundary is `verified-against-code` at integration `cb7b6c8`:
`number.py` -> `async_setup_entry` creates `ACChargeStartBatterySOCNumber` (H160,
`HOLD_AC_CHARGE_START_BATTERY_SOC`, stable suffix `ac_charge_start_battery_soc`)
for EG4_OFFGRID and EG4_HYBRID, excluding LXP. It creates the H161 end entity only
for off-grid. The H67 stop control already exists for LXP. Thus the missing LXP
start control is an exposure/evidence gap, not a missing library parameter (#859
later added it for type code 44 with FAAB-27 only, not for this unit), and
adding another end entity would not substitute for H67.

The rejection's start/stop explanation remains reporter-scoped. Tests of routing,
rollback or bounds cannot prove it. Evidence required before expanding control
exposure or enforcing model-specific inequalities is owned by
[open-questions.md](open-questions.md#lxp-ac-charge-acceptance-668).

## SNA PRO-EU 6.5K holding evidence (#760)

Scope: one LuxPower SNA PRO-EU 6.5K, firmware CHAA-0606, H19 16390 (0x4006), on a
local dongle. The sources are the
[original report](https://github.com/joyfulhouse/eg4_web_monitor/issues/760),
the [schedule capture](https://github.com/joyfulhouse/eg4_web_monitor/issues/760#issuecomment-7750889216),
the [beta.4 check](https://github.com/joyfulhouse/eg4_web_monitor/issues/760#issuecomment-7763123445)
and the [H0-H255 dump](https://github.com/joyfulhouse/eg4_web_monitor/issues/760#issuecomment-7833299587).
The dump pairs each local raw word with the portal's single-register remoteRead
and its field names. Every value comes from the reporter. No maintainer read or
write took place. The rows below are outside the counted ledger and change none
of its rows. Library citations are pylxpweb `fe501a3` (0.10.0b20).

| Claim | Evidence | Durable basis and qualification |
|---|---|---|
| H68-H73 hold one packed time per word for AC charge T1-T3 start and end. The low byte is the hour and the high byte is the minute. | `portal-correlated` | Schedule capture: local raw words match the portal remoteRead decoded as hour and minute, and the dump repeats them. This agrees with the existing H68-H73 row and the `DATA_MAPPING.md` caveat that pylxpweb's per-register names for 68-73 are stale. Writing through those names would split one time across two fields. |
| H152-H157 hold the AC First T1-T3 packed times in the same layout | `portal-correlated` | Schedule capture and dump: raw 23/7/0 against the portal SNA page T1 23:00-07:00. This supplies the raw sample the [2026-12-15 review](../../docs/analysis/2026-12-15-inverter-gaps.md) lacked. |
| On this unit, the high byte of H68 and of H152 holds the minute of a packed time | `hardware-toggle-proven` | Schedule capture. Named portal action: AC Charge T1 start and AC First T1 start were both set to 23:05 in one change. Raw H68 and H152 both went from 23 (0x0017) to 1303 (0x0517), read locally and through the portal. Restoring both to 23:00 read back 23 on each. Scope: the tested unit on CHAA-0606, the high byte of these two words only. Both settings changed together to the same value, so the capture cannot say which setting drove which word. No other settings were toggled, and no full-block or H0-H255 dump was taken during the check. This grade does not grant write access. Rung 1 of the README ladder also needs a complete raw before/after delta, a single-control toggle and an independent observation of the physical effect. |
| H68 is AC Charge T1 start and H152 is AC First T1 start | `portal-correlated` | The portal remoteRead names in the schedule capture and the dump (`HOLD_AC_CHARGE_START_HOUR`/`_MINUTE` at H68, `HOLD_AC_FIRST_START_HOUR`/`_MINUTE` at H152). The toggle row above does not establish this pairing. |
| H120 = 154 (0x009A) decodes under pylxpweb's five-subfield layout to the portal's values: b0 `FUNC_HALF_HOUR_AC_CHG_START_EN` 0, b1-3 `BIT_AC_CHARGE_TYPE` 5, b4-5 `BIT_DISCHG_CONTROL_TYPE` 1, b6 `BIT_ON_GRID_EOD_TYPE` 0, b7 `BIT_GENERATOR_CHARGE_TYPE` 1 | `portal-correlated` | The dump and the schedule capture report the same five values. The offsets are `constants/registers.py` → `BIT_FIELD_LAYOUT`. The decode agrees with the hybrid H120 subfield audit; it does not contradict it. What AC charge type 5 means on this firmware is not established. |
| The portal also labels H120 with `FUNC_SNA_BAT_DISCHARGE_CONTROL` true, `FUNC_PHASE_INDEPEND_COMPENSATE_EN` false, `BIT_BAT_CONNECT_SETTING` 0 and `BIT_SMART_LOAD_BASED_ON` 0 | `asserted-unverified` | Dump. pylxpweb's comment on `REGISTER_TO_PARAM_KEYS[120]` documents the first two as legacy names overlapping the AC-charge-type field, so they are not independent settings. pylxpweb gives the last two no bit position. Bits 8-15 read 0, which is consistent with them but locates nothing. |
| H168 holds AC charge current in whole amps (portal `HOLD_AC_CHARGE_BATTERY_CURRENT`) | `portal-correlated` | Dump: local raw 30 matches portal remoteRead 30. The SNA working-mode page in the schedule capture shows 30 A. |
| pylxpweb gives `HOLD_AC_CHARGE_BATTERY_CURRENT` two different scales | `verified-against-code` | `registers/inverter_holding.py` → `INVERTER_HOLDING_REGISTERS` defines address 168 in A, 0-140, with no scale. `constants/scaling.py` → `PARAMETER_SCALING` lists the same name as `SCALE_10`. The H168 row above matches the unscaled definition. Resolve the conflict before any H168 control is built. |
| H66/H67, H150/H151 and H158-H161 match their portal names. H67 equals the AC charge end SOC H161 in both captures. | `portal-correlated` | Schedule capture and dump. H160/H161 changed from 85/90 to 80/85, and H67 from 90 to 85, through a portal change made for normal operation. That change was not captured as a before/after pair, so it is not a toggle record. |
| Local and portal raw words agree for 248 of the 251 words compared | `portal-correlated` | Dump. H0 and H7 returned portal read errors, and H14 is the clock word. |
| The portal labels some words with more than one field map: a whole-word field plus bit fields on H19, H26, H215-H217, H220-H221 and H229, and two bit maps on H21. H218-H219 carry only `FUNC_LSP_*` bits. | `asserted-unverified` | Dump field lists, rechecked word by word. H19 adds `BIT_DEVICE_TYPE_ODM` 0 and `BIT_MACHINE_TYPE` 2 to the type code, with no bit positions given. H21 carries 16 system-function names and 11 `FUNC_LSP_*` names, and the two maps disagree: `FUNC_AC_CHARGE` false and `FUNC_LSP_AC_CHARGE` true. Which map applies to this model is not established, including for the LSP-only words H218-H219, so none of these words binds a field. The reporter's H226 `FUNC_N_PE_CONNECT_INNER_EN` reading is unchecked. |
| The beta.4 build identifies the model, decodes EPS as single-phase, and rejects no frames over about 30 minutes | `asserted-unverified` | Beta.4 check. Consistent with the offline single-phase decoder tests owned by [data semantics §2.1](../10-integration/data-semantics.md#21-the-rule). |

Controls for H19 16390 remain closed. The evidence required to open any of them
is owned by [open-questions.md](open-questions.md#sna-pro-eu-control-evidence-760).
