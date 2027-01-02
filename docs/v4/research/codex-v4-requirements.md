# EG4 Web Monitor 4.0 requirements and register architecture

**Research recommendation · 1 January 2027 · Codex**

Scope covers the Home Assistant integration and its Python library. This report specifies the design and migration. All policy, API, schema and release examples below are proposals unless identified as current behavior.

[Decisions](#1-decision-record) · [Map evidence](#2-what-the-map-actually-supports) · [Hardware reports](#3-field-evidence-and-decisions-for-the-first-release) · [Instruction and code audit](#4-audit-of-the-rules-that-produced-the-current-behavior) · [Replacement text](#43-proposed-replacement-text-for-agent-instructions) · [Schema](#5-proposed-executable-schema-and-resolution-contract) · [Write transaction](#6-one-write-transaction-for-every-caller) · [Upgrade](#7-upgrade-contract-from-36x) · [Batteries](#8-battery-population-and-association) · [Delivery](#9-verification-priorities-and-phased-delivery)

## 1. Decision record

1. **Publish one executable inverter schema in pylxpweb.** Describe physical words once, split them into fields, then bind logical settings, source-specific codecs and operations to those fields. Apply sparse, evidence-linked differences. GridBOSS has its own schema. A family is one input to resolution. It is a poor proxy for either device identity or access.
2. **Inherit reviewed ordinary settings, including write access.** Once a setting has a common definition, a reversible operation, a valid domain and an applicable route, a positively identified inverter inherits it unless a specific conflict applies. No per-model positive list. Unclassified legacy fields need a one-time decision. Blindly adopting `writable=True` would expose reboot and ambiguous controls.
3. **Make a refusal as small as the problem.** Specify the device selector, operation, route, field, mask or value, reason, evidence and condition for lifting it. Preserve reads, other routes with independent contracts, unrelated bits and unrelated settings. Require stronger evidence for a genuinely disputed mapping or dangerous action. Machine-check that legitimate writes still work after every restriction.
4. **Migrate in place.** Ship 4.0 on HA config-entry major 3, preferably with a backward-readable minor 2. Keep existing IDs, stored options, statistics and recorder series. A new library contract warrants pylxpweb 1.0.0 and an exact manifest pin. No hardware changes at upgrade. Treat silent changes of unit, target, topology or command semantics as breaking changes even when all IDs survive.
5. **Start with the reports that expose the design defect.** Resolve #767 and #760 without impersonating another family, enable the common XP schedules and bounded settings supported by #766/#893, close H112 across all paths, then retire duplicate gates. Keep the existing domain for battery inventory and association.

### Sources and reproducibility

All paths below use these exact roots, with line numbers relative to the inspected checkouts. H followed by a number denotes a holding register, I an input, B the inverter battery block, and b a zero-based bit.

| Prefix | Root and revision |
|---|---|
| `E/` | [`/home/omnigent/workspace/eg4_web_monitor/`, v4, 6663874b](https://github.com/joyfulhouse/eg4_web_monitor/tree/6663874b05edff73092a1ec89a10319c5e914044) |
| `HA/` | `E/custom_components/eg4_web_monitor/` |
| `W/` | `E/llmwiki/` |
| `P/` | [`/home/omnigent/workspace/pylxpweb/`, v4, e1de50c0](https://github.com/joyfulhouse/pylxpweb/tree/e1de50c0236fa29d6f2bd4643c7a35dce31d6566) |
| `L/` | `P/src/pylxpweb/` |
| `D/` | `P/docs/registers/` |

`HA/manifest.json` is **3.6.0-beta.3** and requires **pylxpweb==0.12.0** ([d9e93677](https://github.com/joyfulhouse/pylxpweb/tree/d9e9367726938964441da353d68c70ea8453f2f5)). P is **0.12.1**. The intervening changes concern CLI/redaction, release metadata, lock and tests. The relevant register and device runtime sources match the pin. Repeat the compatibility inventory against the final 3.6.x release before shipping.

Method included source and test inspection, tag comparison, parsing both YAML artifacts, and reading the issue bodies and discussion linked below. Hardware results are attributed to their reporters. I did not operate an inverter, inspect private captures, execute the product suites or rehearse a live HA upgrade. In particular #893 offers supporting logs and photos on request. Its posted table is valuable primary testimony with different strengths per row. The proposed tests are release criteria. References to hardware issues below use E for the integration and P for the library.

## 2. What the map actually supports

### 2.1 Quantitative case for a shared layout

`D/REGISTERS.md` and `D/register-map.yaml` are a research ledger. `D/FAMILIES.md` and `D/family-comparison.yaml` separate **location, encoding and meaning**. Keep these axes. Add presence, effective behavior, access by route, bounds and consequences as separate claims. `P/scripts/consolidate_register_map.py` (`OVERRIDES`) and `P/scripts/compare_register_families.py` (`JUDGED`) already represent human judgments. Keep their reproducibility checks and trace decisions to them. `P/docs/design/device-families.md:31–45,66–124` provides a useful starting point.

| Inspection of checked-in data | Finding | Implication |
|---|---|---|
| Consolidated rows | 1,535 rows (89 live-confirmed, 6 owner-reported, 406 cloud-correlated, 592 vendor-documented, 442 inferred). Expanding spans and taking the best grade per space, family and word gives 2,780 pairs in `coverage`, including 94 live-confirmed, 6 owner-reported and 1,159 inferred | One row can cover multiple families. Counting rows as independent tests exaggerates coverage |
| Access column, counted once per row | 594 R, 554 RW-documented, 367 unverified, 8 RW-recorded, 8 RW-traced, 4 refused | These describe source evidence. Direct generation from them would both overgrant and overblock |
| Comparison by starting address | 471 rows, comprising 259 H, 194 I and 18 B | Multiword starts and missing comparisons matter to the denominator |
| Hybrid → off-grid, H | 248 comparable starts of 259. Location counts 103 supported, 102 documented, 35 inferred, 7 open, 0 differs, 1 absent. Encoding differs at 4 and is open at 22. Meaning differs at 6 and is open at 13 | Very strong case for sharing positions. Missing comparisons are unknown. The absence at H233 concerns CEAA |
| Hybrid → LXP, H | 259 starts, location 9 supported, 199 documented, 51 inferred. Encoding differs at 1 and is open at 11 | Retain firmware- and field-specific differences even within a type code |
| Off-grid inputs | 7 reused and 51 absent positions in the comparison | A read plan also needs overrides and valid-missing handling |
| Firmware checks, `D/FAMILIES.md:105–118` | Only 22/60 comparable XP 12000 and 34/80 XP 6000 write limits match FAAB-27. Shifted comparisons align worse | A common address does not settle an endpoint, scale or maximum |

These counts reflect only the observations recorded in the ledger. They are neither a reliability estimate nor a reason to copy all hybrid interpretations into a new profile.

### 2.2 Current sources of truth and where they diverge

| Path and symbol | Current responsibility and v4 disposition |
|---|---|
| `L/registers/__init__.py`, `L/registers/inverter_holding.py:59–106,1035–1043,1868ff` | Frozen `HoldingRegisterDefinition` already has address, stable `canonical_name` (“Once published, MUST NOT change.”), `api_param_key`, `ha_entity_key`, bit position/width, word width, sign, divisor, engineering bounds, unit, `models` and `writable`. Reuse the definitions as import material and generate the BY_NAME, BY_ADDRESS, BY_API_KEY, BY_ENTITY_KEY indexes and `registers_for_model` compatibility view. `models=ALL` and default `writable=True` are particularly weak permissions. H112 currently looks like an ordinary 0–3 setting |
| `L/registers/inverter_input.py:31,103,1650ff`, `transports/_canonical_reader.py`, `_field_mappings.py`, `_register_readers.py` | Share the same schema primitives for input spans, endian order, valid sentinels, quality and applicability. `RegisterDefinition` and ALL express the current decoder's reach. Derive block reads, including holes and unsupported zero-filled inputs |
| `L/registers/gridboss.py`, `L/device_kind.py:40–147` | GridBOSS input definitions include contextual meanings around I105–108. Complete a separate GridBOSS holding schema from MIDBOX definitions. Dispatch by kind **before** lookup. `D/FAMILIES.md:100ff` counts 51 conflicts at H20, H224–242, H244–254, H256–261, H264 and H268–280. Similar low addresses and portal labels grant no cross-kind inheritance |
| `L/registers/battery.py`, `scheduling.py` | B5002–5121 gives four 30-word slots on the observed inverter path. H500–723 weekly patterns are reserved/research. Avoid polling or enabling them merely because templates exist. H606 is a concrete collision in #893 |
| `L/constants/registers.py:56–139,610–756,867,925–976,1759ff` | `SCHEDULE_CONFIGS`, `REGISTER_TO_PARAM_KEYS`, `BIT_FIELD_LAYOUT`, `MULTI_BIT_FIELDS`, `WEB_PARAM_TO_HOLD_REGISTER`, `PARAM_ALIASES`, address constants, read/write scale sets and family copies all expose overlapping views. Generate views from one compiled schema. `MULTI_BIT_FIELDS` is a legacy MIDBOX alias. `DISPUTED_WRITE_BLOCKED_PARAMS` is empty |
| `L/constants/scaling.py:289ff`, `L/_portal_scale.py`, `L/endpoints/control.py:393ff` | Keep pure codecs. Replace `PARAMETER_SCALING`, family-blind `portal_divisor` and lookup by local name in `_resolve_named_write` with route-specific bindings. The latter already refuses several packed, bit and signed shapes. A cloud write needs its own operation. Audit H99/H144 ÷100 vs ÷10, H90 ÷10 and H91 ÷100 vs whole units, and H198 ÷10 vs amps before selecting codecs |
| `L/devices/inverters/base.py:2510ff` | `_cloud_param_key` indexes a name list by bit. A list of fields is unsafe for compound H120. Resolve by explicit `(space,address,lsb,width)` and operation. Local `FUNC_*` placeholders never become writable aliases |
| `HA/const/modbus.py:302–430`, `parameter_settings.py:42–169,240–334`, `L/parameter_freshness.py:54–140` | `SCHEDULE_TIME_TYPES`, alias seeding, H116 handling and `parameter_register(key, source)` demonstrate why canonicalization needs source and provenance. HA should consume the library's resolved binding and preserve freshness per source, observation and field |

**The actual state of [pylxpweb #484](https://github.com/joyfulhouse/pylxpweb/issues/484).** `_register_to_param_keys()` already builds most of the local name view from the typed table. `get_register_to_param_mapping` copies the inverter mapping per family and handles MIDBOX separately. `P/tests/unit/test_register_names.py:140–179` preserves the discrepancies deliberately. The work left is semantic adjudication and compatibility, beyond deduplication.

| Exception in `L/constants/registers.py` | Complete scope | Migration |
|---|---|---|
| `_NAMES_WITHOUT_DEFINITION`, 20 | H152–157, 209–212, 256–259, 269–274 | Generate typed packed fields from templates. Preserve old local aliases and distinct cloud read parts and write commands |
| `_DEFINED_WITHOUT_NAME`, 33 | H9, 10, 59–62, 90, 91, 99, 112, 118, 119, 144–149, 151, 162–168, 176, 177, 194–198 | Classify each as identity/block, unambiguous scalar, disputed meaning, absent or restricted operation. Promote H168 in A where applicable. H9–10 belong to firmware identity. H112 must retain its hazard regardless of alias, including `HOLD_SYSTEM_TYPE` and `HOLD_SET_MASTER_OR_SLAVE`. Its omission from the named table currently stops a simple local name lookup. I found no dedicated HA System Type control. Keep old numeric result keys in the compatibility adapter |
| `_OTHER_BIT_NAMES`, 16 | H179 b0–6,8,11–15 and H233 b2,3,10 | Store explicit width, polarity, aliases, unresolved holes and scope. H179 b3 battery wakeup vs PV sell are incompatible intents. b11 AC coupling and b15 Grid Always On have evidence. Preserve unnamed bits on every read-modify-write |

Give all **53 + 16** entries stable disposition IDs with old read shape, accepted legacy names, new field/operation, reason, release and tests. Generate a diff in CI. A read alias can survive even when a write is ambiguous. A misleading former write name must return a typed migration error, never silently perform a different action. Preserve published names as versioned aliases or deprecated API surfaces. Do not add a second manually maintained write table.

[**pylxpweb #463**](https://github.com/joyfulhouse/pylxpweb/issues/463) adds a correction queue. H26 may be grid-connect high voltage (2520) instead of ten schedule flags. H59–62 may mean command type, active %, reactive % and PF (0/100/100/1000). Require independent named deltas for those conflicting meanings. H90/91 and H176/177 have new XP evidence below. H179 b3 is PV sell on tested hybrids, with a competing label elsewhere. Treat H101/102 250 A readings as evidence against a universal 140 A maximum. Keep I19's proposed signed PF transform `(1000 − x) / 1000` for x > 1000 as a candidate until paired local/portal evidence distinguishes it from the current ÷1000. A definition correction and a public key rename are separate decisions.

## 3. Field evidence and decisions for the first release

### 3.1 Identity is a separate question from what a register does

`L/devices/inverters/_features.py:147–164,284–359,438–488,612–747` maps 54/38/2102 to EG4_OFFGRID, 2092/10284 to EG4_HYBRID and 12/20/44/2060 to LXP. `InverterModelInfo.from_registers` uses H0 bits 5–7 and the extension in H1 b8. Interpret rating with H19 (e.g. 54 and rating 7 → 15 kW). `InverterFeatures.from_family` can substitute a representative code. It is unsuitable as identity evidence. `L/device_kind.py:device_kind_from_type_code` already recognizes 16390 as an inverter without a control family, 50 as GridBOSS and 0 or an unlisted value as unknown.

| Report and observation | Concrete v4 outcome |
|---|---|
| [E #767](https://github.com/joyfulhouse/eg4_web_monitor/issues/767), UK LXP 3.6K, v3.5.2-beta.4. **35 unavailable** controls despite readings. H19 repeatedly 0, H0=6822, H1=1, `HOLD_MODEL=0x00011AA6`, AAAA-221D. Stored hybrid and cloud model text did not resolve it | Approve a narrowly matched **inverter identity** rule on that observed tuple plus coherent serial/endpoint, including an actual successful H19 read. Never map zero globally. Use single-phase and applicable ordinary settings. Restore H105, H21 b10, H83 and H84/85 through the shared forced-discharge template. Keep disputed power units scoped. Inventory all 35 previous IDs and dispositions. The rule needs maintainer review. The observations do not validate all 35 |
| [#767 discharge history](https://github.com/joyfulhouse/eg4_web_monitor/issues/767#issuecomment-8094999138) and [1 Jan dump](https://github.com/joyfulhouse/eg4_web_monitor/issues/767#issuecomment-8282205264) | 12 Dec, enabled at 15:58, 2,916 W by 16:02, down to 380 W by 16:32 at 55% SOC. Consistent with the stop, insufficient to separate enable from 16:00 or test 19:00. H125–249 now read cleanly, including H227=101, H228=595 and H233=4. Remove the missing-dump blocker. H233=4 alone proves no bit operation |
| [E #760](https://github.com/joyfulhouse/eg4_web_monitor/issues/760), SNA PRO-EU 6.5K, 16390/0x4006, H0=6885, H1=1, CHAA-0606 | Use existing inverter-kind detection with single-phase EPS from I20, avoiding split-phase I127 assumptions. Enable common settings and AC charge current H168 in whole A. No wholesale XP behavior. [Portal experiment](https://github.com/joyfulhouse/eg4_web_monitor/issues/760#issuecomment-8011479541) isolated 30→20→30 with BMS ~30→20→31 A. Strong meaning and portal proof. A local forward write would rely on common scalar transport and the matching binding. H161 **and** H67 moved 100→95→100. Active word unresolved, expose the named portal operation only where supported. H160=95 rejected |
| [E #612](https://github.com/joyfulhouse/eg4_web_monitor/issues/612#issuecomment-8054227840), GEN-LB-EU, ACAB-0C0A | Historical regression. Code 20 already maps to LXP and has simulated coverage in `E/tests/test_released_family_discovery.py`. Keep this fixture, seek owner acceptance without demanding a write, and avoid adding another special case |
| [E #859](https://github.com/joyfulhouse/eg4_web_monitor/issues/859), type 44, 18kPV, FAAB-2727 | H160=88 matches portal. Current special case shows start SOC and routes cloud. Adopt a capability for this application. H206–219, H232, H256–259 and H269–274 give plausible layouts, some factory values. Use schedule capabilities per function, verify presence with named data or model evidence. Avoid enabling a grid transition on zeros alone |
| [#859, 31 Dec BR report](https://github.com/joyfulhouse/eg4_web_monitor/issues/859#issuecomment-8251312523) | Distinct peak, AC, priority, discharge and off-grid times corroborate H209–212, 68–73, 76–81, 84–89, 269–274 on that unit. No generator menu, H370–375 a Smart Load candidate. Keep BR and FAAB observations distinct even with code 44. Request only missing correlations for disputed capabilities |

For both #767 and #760 keep the evidence of a *physical inverter* independent from which optional features it has. If no profile resolves a particular disputed field, expose raw diagnostics and a reason for that field. A new unrecognized device kind still requires identification before any device write.

### 3.2 What [E #766](https://github.com/joyfulhouse/eg4_web_monitor/issues/766) and [E #893](https://github.com/joyfulhouse/eg4_web_monitor/issues/893) change

Same reported unit, EG4-15KXP (12000XP 15 kW revision), LCD `0009-82E1`, H19=54, CEAA-0709, H7–10 `6563 6161 0700 0109` hex from #766. USB/FTDI RS485, 19200 8N1, unit 1, sole Modbus RTU client, cloud off. In #766 the LCD and FC06 agree on H68 15→7694→15. Cloud was unusable as a workaround. #893 expands coverage after baseline dumps through H767. The fingerprint records where the observation came from. It need not become a condition on every ordinary setting.

Counting **rows and distinct addresses in the register column**, expanding paired words and excluding incidental mentions in notes, yields 31 A rows / 38 addresses, 27 B / 18 and 2 C / 2. Thus **56 distinct A/B addresses**. Several bits share a word, some tests are partial, and there are hazards among them. A = test value written over FC06, LCD and restore reported subject to exceptions. B = LCD change, diff, restore over Modbus subject to exceptions. C = observation. A supports forward local storage and association, B supports a binding and often a reverse write. Neither proves all values, physical action, cloud units or all firmware. Preserve the three source tiers independently of wiki grades.

**Tier A disposition.** “Enable” below means include in the ordinary operation contract with the bounds, dependencies and transport checks in Sections 5–6. New HA controls still need a deliberate product decision. Units below are local.

| Field(s) | Reported evidence | Proposed decision |
|---|---|---|
| H68–73 AC Charge and H152–157 AC First | All 3 start/end pairs in each block. H68 15→15118 (14:59) and 7694 (14:30), H69 7690→7946. H152 19→275. Windows 2/3 exercise nonzero times | Enable all applicable boundaries from two shared templates, including local in a hybrid entry. Retire the single H68 path after parity |
| H158/159 AC voltage start/end | 510→520, 540→530, 0.1 V | Enable together with start ≤ end and XP bounds. Mode controls effect and LCD visibility |
| H168 AC current, H101/102 charge/discharge limits | 20→23, 60→59, 70→69, whole A | Enable as distinct settings. H168 has independent #760 support. Apply rated/policy caps |
| H228 system charge V, H99 lead-acid reference, H227 system SOC | 568→567, 544→545, 0.1 V. 101→99→101 % | Enable bounded system limits. Treat 101 as a supported special value where documented. H99 requires chemistry and dependent-setting checks. Battery type can move it |
| H100 discharge cutoff, H169 on-grid EOD, H162 warning, H254 recovery | 470→469, 480→479, 510→511, 50→52, 0.1 V | Enable bounded cutoff settings. H254 is a delta. Keep the reported H169 ≤ H158 − 2 V rule scoped as a protective policy. Verify bounds and relationships for additional warning/recovery UI |
| H198 generator A, H196/197 generator SOC, H177 max generator input | 30→31 A, 20→21 and 100→99 %, 15000→14900 **W** | Generator capability and ordered SOC required. H177 whole W overrides hybrid 100 W units. Enforce equipment limits |
| H217 Start PV Power, H213/214 Smart Load V, H222/223 AC Couple V | 5→6 in 0.1 kW, 540→541 / 480→481 and 500→501 / 540→541 in 0.1 V | Bind to the correct mode and capability. Smart Load and AC Couple have opposite threshold directions. Avoid generic ascending sort |
| H119 CT offset, H176 max grid input | 20→21 W, 240→239 in 0.1 kW | Capture CT calibration separately from ordinary power limits. Positive sample leaves sign/range open. Handle possible H176=65535 sentinel separately |
| H12/13/14 clock | Month/year−2000, hour/day, second/minute in high/low bytes. H12 unchanged, H13 readback only, H14 LCD time. Clock intentionally updated | Clock service owns coherent time, zone and rollover. No three independent sliders, no upgrade replay |

**Tier B and C disposition.** Differences observed on the LCD are meaningful even where the write action remains specialized.

| Tier and field | Evidence | Proposed decision |
|---|---|---|
| B H20 | 4 independent → 3 same for two MPPTs and 0 DC source → 4 | Use the XP names on the observed variant. Keep PV wiring changes guarded separately |
| B H21 b9, b12 | Normal 897→385 standby, loads stayed powered. ISO 897→4993 | Treat b9 as an operating action. Never promise power isolation. Gate b12 as a protection setting |
| B H110 b14,15,7,0,3 | Green 128→16512, ECO →32896, buzzer →0, PV Grid Off →129. Shared battery →136 changed with system type | Green, ECO and buzzer support specific masks. b0 requires operating context. b3 is confounded here, use independent evidence for it. Preserve b8 |
| B H606 | Buzzer ExCfg 0→1, later 0, restore output missing | Explicit CEAA collision with proposed weekly layout. Quarantine just the conflicting mapping until resolved |
| B H120 b1–3, b4, b7 | AC basis raw enum 0 disabled, 1 time, 2 voltage, 3 SOC, 4 voltage+time, 5 SOC+time. 136→152 for discharge SOC, 136→8 for generator voltage | Enable the six-value AC selector with mask 0x000E. Keep b5 intact on a b4-only operation. b7 can also change with battery type. Do not expose 6/7 on this evidence |
| B H237 | 0→11 for 1.1 min generator cooldown | Encode tenths of a minute. Apply generator and duration limits |
| B H90, H91, H146 | 240→230 corresponds to 230/115 V. Menu first values 240,230,220,208,127,200. 60→50 Hz, 61 rejected. 0 APL→1 UPS | Whole-value enum codecs for this line. Use exact labels including 208/120 and 127/220. EPS electrical changes require explicit installer intent |
| B H179 b12,14,13,15,11 | Baseline 1536 → 5632 arc, 17920 RSD, 9728 Smart Load, 34304 Grid Always On, 3584 AC Couple | b14 is **inverted**, 1 disables RSD. Keep arc/RSD protection actions out of ordinary toggles. Use b11/13/15 through explicit masks and compatible modes. A Smart Load bit is now a candidate where HA assumed cloud-only |
| B H112 | 0→1→0. System Type, every write reportedly restarts the inverter, even unchanged | **Forbid normal writes, same-value writes, restore, automation, automatic retry and bulk inclusion.** Record restart on this lineage. Apply a precautionary inverter-wide restriction to this one address pending positive contrary evidence |
| B H178, H246 high, H247 low | Fan1/2 low/high, Fan4 high, Fan5 low. Byte = 2 × speed + slope flag, LCD step 5%. Fan3 unseen | Preserve untouched byte and slope, constrain thermal settings independently. No inferred Fan3 control |
| B H256–259 | Generator periods 1 and 2, words computed from photographed times, including 01:01 and 22:58 | Corroborates existing generator template. Enable ordinary boundary storage when generator scheduling applies. No inference that a generator actually started |
| C H226 b4 and H0 b9:8 | N-PE set on and left on. Lithium/lead/no battery via LCD moved H99, H120, H147, H204. Those related words restored, H0 never written over Modbus | Bonding and chemistry require commissioning workflows. Exclude both from everyday writes. Invalidate all dependent cached settings on observed change |

**Explicit gaps.** #893 did not test H160/161, H66, H105, H117, H233/234, Generator Boost, Gen Quick Charge Start, Lithium Type, PV Arc Fault Clear or Set Composed Phase. No proof there of H110 b8, H179 b9/10 independence, EPS wiring suitability or a cloud write endpoint. Ask for the offered redacted logs as corroboration for specific disputed fields. Avoid requiring another capture per schedule boundary or per customer.

### 3.3 Where the overlay really matters

| Setting | Decision and evidence threshold |
|---|---|
| H20 PV mode | [E #798](https://github.com/joyfulhouse/eg4_web_monitor/issues/798) on BR EAAB-2A2B has portal 0–7, words 0x0200–0207. Local 0 ACKed while 512 remained. [Changing parallel phases](https://github.com/joyfulhouse/eg4_web_monitor/issues/798#issuecomment-8203386236) retained 0x02. Decode low byte **only** on a known variant, preserve and show the raw high byte, refuse that local operation until the vendor's write encoding is settled. No speculative masked update. Keep established eight-value whole-word FAAB-27 and compatible hybrid routes with live checks. An explicit, validated portal route can stand independently |
| H20 XP | [E #815](https://github.com/joyfulhouse/eg4_web_monitor/issues/815), `W/40-hardware/registers.md:646–658` and #893 support CEAA menu 0,3,4. Firmware normalizes 1/2 to 4 and rejects 5+. CCAA limits alone do not prove labels. Keep current CEAA 0/3 display support and clarify the label for 4 as independent inputs. Require a validated variant, wiring/installer guidance and deliberate choice before any XP write. Never auto-select or replay. GB H20 is two bits per smart port |
| H67 / H161 and H160 | [P #474 follow-up](https://github.com/joyfulhouse/pylxpweb/issues/474#issuecomment-8048191266). Model one `ac_charge.stop_soc` with alternate targets. Hybrids H67 (including supported 101 special semantics), H161 can ACK ineffectively. Decoded CEAA/CCAA use H161 and lack an H67 writer. H160 is start. For these XP lines enable H160 bounded and ordered, use named end SOC via portal where available, hold **only local stop** for the [requested single isolated H161 check](https://github.com/joyfulhouse/pylxpweb/issues/474#issuecomment-8052654113) linking it to the independent named setting, or an explicit review accepting the traced consumer for those builds. Never try H67 on failure. CHAA remains paired/ambiguous. No writing both |
| H66, H74, H82, H103 | [E #817](https://github.com/joyfulhouse/eg4_web_monitor/issues/817). H66 hybrid 100 W steps. XP raw 100 renders 10 kW locally, unknown via cloud. Percent plausible from 0–100 acceptance and portal, still unproved. Withhold the incorrectly dimensioned operation **on both routes**, give raw diagnostics, seek an independent unit label or measured response. Treat H74/82/103 separately per capability and unit. Preserve verified kW variants. LXP 3.6K evidence cannot settle all three. H64 is a different legacy command |
| H110 | Block unnamed/refuted b8 including placeholder and raw bit paths. A prior Green write ACKed on the wrong bit (#476). Keep Green b14, ECO b15 and buzzer b7 separate. b5/b6/b9 must not reacquire refuted labels. Ensure firmware reversion is visible. A disputed bit need not freeze a word where safe masked writes are possible |
| H179 b9/b10 | [E #809](https://github.com/joyfulhouse/eg4_web_monitor/issues/809) traces equal storage in one `FAAB-27xx_20260330_App` image. Equal zero dumps prove little. On matched linked firmware, treat changes as a single regime, reject mixed requests, disclose effects on both IDs, read both back. Where independent behavior is known preserve both. Else report observed pairing, preflight intent and refresh both. Never globally force linkage from this image |
| H233 / H234 | `W/40-hardware/registers.md:402–418`. Mask H233 absent on affected CEAA and split reads around it. CCAA implements H233 but only b1–2 were traced toward DSP, no established b0 quick command. Keep the live-checked type 38 `ccaa-1515` / `ccaa-1e1515` LOCAL dongle start via H234 (1–60 minutes, zero stop), never a preference write there. Preserve eligible H233 b0 operations on other profiles. CHAA and unknown variants require their own quick-action contract. Presence of H234 supplies no permission to start |
| Other concrete exceptions | `W/40-hardware/registers.md:535–559,660–666`. CEAA-05/CCAA-xx15 lack writers at H16,22,67,115–118,134–136. Readability can survive (16/22). H21 b7 can be stored yet inert on XP. H117 lacks validated behavior/cloud name and H231 is unknown. Keep those exact gaps. CHAA H115/134 appear 0.01 Hz vs hybrid 0.001 Hz. Separate CT, export, parallel and grid-transition capabilities |
| Inputs | Mask counter I123 and status I124–126 on off-grid from generator power/energy. Avoid fake EPS S/T at I21/22 and apparent power at I131/132 on affected hybrids. Preserve applicable off-grid I129/130 backup-path readings. CEAA-0709 lacks I30, I44–45, I171–173 and can answer zeros. Publish unavailable/source-qualified load energy or a compatible independent reading. Never reinterpret Erec as load or invent LTS zeros |

**Already fixed vs still open.** In `L/devices/inverters/hybrid.py:91,134,928`, `_ac_charge_stop_register` participates in `get_ac_charge_settings` and `get_ac_charge_soc_limits`. The #474 quick-status missing H233 path now raises `LuxpowerDeviceError`, missing H234 can give `quickChargeMinute=None` while legacy remaining seconds can still be zero. Unify `BaseInverter.ac_charge_soc_limit` and `set_ac_charge_soc_limit` (`base.py:3860–3900`), `HybridInverter.set_ac_charge` and `set_ac_charge_soc_limits` (`hybrid.py:204,966`) with the **same** chosen setting as the getters. Reject an unresolved operation before changing any member. A successful response with missing values must carry missing quality. Preserve false and true zero.

## 4. Audit of the rules that produced the current behavior

### 4.1 Written instructions

Quotations here are from the files at the revisions above. A historical grade, a hardware finding and a runtime access rule serve different purposes.

| Location | Exact wording or rule and consequence |
|---|---|
| `E/AGENTS.md:23,47–69,127–136,152–157,361` | “To grade a claim, go to `llmwiki/README.md`.” “The wiki follows the code. The code is never changed to make a wiki claim true.” “Never coin a grade, weaken one locally, or carve out an exception” and “A readback proves storage and transport, never semantics.” Keep those evidence principles. “Prefer capability/family gates over model-name substring matching.” encourages the family shortcut. **No direct blanket write ban here**. The delegation to the ladder is consequential |
| `P/CLAUDE.md:70–80,575` | “Never assume that a decode or a write range from one family holds for another, and treat the GridBOSS as its own register set.” “Conservative defaults for unknown models, graceful degradation.” This points agents to FAMILIES and gives no ordinary inheritance default. Keep the separate kind rule |
| `W/README.md:78–79,99–189` | Routes changes through the keeper and ladder. Firmware scope metadata, negative claims, the `refuted` status, distinctions among hardware toggle, app write binding and portal correlation, and the wrong-bit warning are valuable. Preserve the explicit block on a refuted bit with no replacement. A disproof is scoped to the disproved claim |
| `W/README.md:191–221` | “The ladder **classifies evidence and decides write access**.” Rung 1 needs independent physical change plus complete delta and restore. Rung 2 requires a canonical definition plus capture or an anchored official-client write binding and a gate. Rung 3 “A canonical definition alone” → “Read-only diagnostics”. Rung 4 “A vendor or third-party table” → “Nothing. It is a family-specific hypothesis”. The binding text says “a bit at rung 3 or 4 **must be kept** write-inaccessible — no entity, no named-write path, no placeholder key reachable by a write helper.” The page also admits “nothing implements it.” **This is the primary policy conflict** |
| `W/README.md:241–259,261–298,300–358,369–410` | “Anything the keeper grades below rung 2, or does not carry a row for at all, is a write standing on an unproven mapping.” The always-on numbers description “every inverter, with no family gate” conflicts with current discovery. The hand cache flags b11, H161, b14, H227, H117, H233, H66/74, and makes judgments about omitted portal-correlated operations. Keep the call-path search advice. Replace the cached permission inventory with a generated comparison |
| `W/40-hardware/registers.md:149,305–338,348,357–390,402–418` | Per-claim grades and `structural-only` entries distinguish where evidence is thin. H101/102 are described as lineage-inferred, H227 as cross-family risk, H110 b14 and H179 b11 have weak XP evidence in the old ledger. Add #893 scoped evidence without claiming complete validation. Preserve H233 absence and H234 command semantics |
| `W/40-hardware/registers.md:477–496` | “H69-H73 share the packing but were only read.” “Each of these needs the same capture before it widens: a display edit with raw before/after and restore, per register, per unit.” This explicitly turns #766 into one gate per boundary × unit × route. #893 supersedes that test gap for this unit. The H68 0–23 conflict at line 487 references an older pin. Current `inverter_holding.py:569–614` documents packed words but retains old names |
| `W/40-hardware/registers.md:535–559,576–606,646–670,722–734` | “Rule: a register number may carry over between inverter families. Its unit, range and value names may not.” “Controls for H19 16390 remain closed.” Keep the refutations and concrete differences. Refresh “No XP was tested live” for the new LCD evidence, without claiming electrical behavior. The duplicate H168 SCALE_10 entry reported at line 727 is absent from the inspected `PARAMETER_SCALING`. H168's local name exclusion is still real |
| `W/40-hardware/open-questions.md:29,37–42,61,69–75,85–107` | Good scoped questions on H110/179/233 and LXP H160. For SNA it demands “Support would need a dedicated read-only profile first.” and “A control must meet rung 1 of the README write-access ladder on this exact firmware before it ships:” followed by field binding, full H0–255 dumps, restoration, independent effect and exact scope. This overrules even rung 2. Update H168 from #760, preserve the end-SOC question |
| `D/REGISTERS.md:7–13,45,64–67,74–97,127–133` | “Use it for reference. Do not generate controls or polling plans from it: no entry says that a write is safe.” “A packed word takes the grade of its weakest field.” “Every H20 entry keeps `status: unresolved` and `access: refused`.” Correct cautions for research aggregation. Keep field grades and distinguish research status from current scoped HA routes, including the separate GridBOSS H20 and unestablished H225 behavior |
| `D/FAMILIES.md:30–38` | Rule 1 allows inferred location. Rule 2 excludes “any power, current or frequency setting.” Rule 3 “**Meaning** is never inherited for modes or bit fields.” Rule 4 “**An inherited label never permits a write.**” Rule 5 requires a trace or corroborated nonzero reading to change a label. Rule 6 “But if one line is `open`, `absent` or `differs`, the others may not inherit the hybrid decode until they are checked.” The last spreads a conflict across CEAA, CCAA and CHAA. Keep rule 7 “Nothing is inherited to or from a GridBOSS.” |

The practical failure is a mismatch. The wiki requires re-proof for ordinary shared fields, while several paths can send an unclassified write. Correct both in the same change set. One central rule must answer the product question and leave the evidence grade intact.

### 4.2 Where code implements or bypasses the rules

The failure chain is **observation → guessed or unknown family → missing discovery row → no control target → refusal or unavailable entity**. A second chain, **known off-grid → no local permission → cloud or error**, applies even when the local binding is ordinary. Fixing one platform or just `CONTROL_CAPABLE_FAMILIES` leaves both chains elsewhere.

| Path and line anchors in HA/ unless noted | Mechanism and change |
|---|---|
| `_config_flow/discovery.py:138ff`, `coordinator_mappings.py:2057–2110,2186–2275`, `coordinator_local.py:2331–2357,2644` | `_get_model_from_device_type` still defaults unlisted codes to a hybrid transport family, with a specific UNKNOWN result for 16390. Fallbacks mark `family_source="configured"` or `"model_fallback"`, static records `identity_unavailable`. Never infer authority from old display/configuration defaults |
| `L/devices/inverters/base.py:5503ff`, `HA/coordinator_mixins.py:1002ff` | `detect_features` distinguishes missing H19 from an actual zero. `_cached_h19_identity` rejects 0, 0xffff and 50 for inverter family promotion. `detect_inverter_features` can recover on a later positive read but cannot solve a persistent zero. Preserve explicit zero and combine independent identity facts |
| `utils.py:435–496` | `is_supported_control_model` rejects unknown family, any truthy `family_source` and, if code is present, a non-int or code→family mismatch. Missing code key with known family can pass. `control_target` returns None on failure or a family/code tuple, treating GB separately. `is_offgrid_family` returns False on missing identity, `is_positively_non_offgrid_family` also returns False. Avoid using either answer to authorize the inverse |
| `control_families.py:7–12,30–53,514–533` | “A device with an unknown family has no controls and no local writes, and so does every family that a row does not name.” `_known_family` calls the helper above. `control_shown` returns False **before** `shown_with` can help, despite its docstring promising “whatever its family.” `local_write_allowed` is membership in `row.local_write`. Replace both with resolved operation descriptors, even for known kind / unknown family |
| `control_families.py:57–114,120–328,331–464,467–511` | `SCHEDULE_FAMILIES` and `NUMBER_FAMILIES` give **zero** local permissions to OFFGRID, even for controls shown there. Line 57 says “No schedule row allows a local off-grid write (#558, #570).” Line 121 says “No row allows a local off-grid write.” The latter explanation claiming only H234 was tested is outdated after #766/#893. AC First has an empty local set. `SWITCH_FAMILIES` already includes OFFGRID locally for AC Couple, battery backup, Green, charge last, forced charge enable, share battery and Grid Always On. `SELECT_FAMILIES` records `local_write` descriptively. The write paths ignore that column. `BUTTON_FAMILIES` adds separate gating. Retain real capability exclusions like no export or inactive AC master |
| `control_discovery.py:45,177–251`, `base_entity.py:1022–1063,1100ff` | `control_capability_signature` and `setup_control_entity_discovery` add and deactivate. `EG4OptimisticEntity._require_control_supported` checks discovery flag, non-null captured target and equality. `_control_device_available` is intentionally independent of transient local errors. Preserve the stale-call guard, bind it to device generation and operation version. Retain registry rows when invalid |
| `model_selection.py:1,21–50,63–182,185–255,260–344` | “Entry-scoped display labels. Never feed these values back into discovery.” `model_labels` v1, `observe` requires a complete live observation including positive non-50 H19 and firmware. `overlaps`, `status`, `presentation` and `watch_labels` invalidate changed/retired/shared labels and raise repairs. Good separation. This cannot unlock #767. Keep saved labels and reset capability, distinguish observation conflicts from labels |
| `utils.py:533–739,740–829,842ff` | Firmware and model helpers such as `is_type_44_with_faab_27`, `FIRMWARE_RULES`, `apply_firmware_rules`, `uses_h233_quick_charge`, `allows_local_ac_charge_start_1_write`, `ac_charge_start_1_local_allowed`, `uses_h234_quick_charge` and suppression notices encode exceptions in different places. H233 also uses firmware and an XP model regex. Move operative facts to versioned selectors, keep HA repairs and presentation |
| `number.py:330–427,613–731,758–854` | `EG4BaseNumberEntity._stable_control_unique_id` attaches a family row. `_create_number_entities.add` uses `control_shown` even for previously “always-on” numbers. `_offgrid_cloud_only_reason` says “EG4_OFFGRID is in no row.” Its own comment acknowledges H158–161 firmware mapping yet defers change. `local_write_blocked_reason` disables local dispatch. Both `_write_parameter` and `_write_voltage_register` must resolve the same permission. Preserve `is_control_effective` and `_warn_if_ineffective` for dormant settings. `flag_offgrid_control_suppression` reports old keys. Replace with operation preflight |
| `number.py:898–1171,1172–1326,1473–1634,1640–1937` | H227, H66, H74, peak floors, H67, H160 (type 44 FAAB exception) and H161 use that reason. `QuickChargeDurationNumber` mixes restored preference with live H234 adjustment on eligible devices. Split preference from start/adjust and avoid changing a running command as a side effect |
| `number.py:1972–2101,2220–2529,2530–2871,2872–3375,3377–3672` | `_write_cloud_named_parameter` and the old `_pylxpweb_end_soc_101_refusal` version check (0.10.0b21 minimum), AC Couple SOC and Smart Load cloud stores, grid sell-back, H116, forced discharge, current, cutoff, voltage specs and system limits all need one domain and route decision. `StartChargePowerNumber` H117 at 2846 gates then writes raw, no cloud. H222/223 voltage evidence does not locate AC Couple SOC. Remove wheel-version heuristics once pin contracts cover them |
| `switch.py:97,119–304,386–405,408–652` | `_local_params_can_carry` probes name availability, outer `is_supported_control_model` and row `control_shown` double-gate. `EG4InverterSwitch._local_write_blocked_reason` repeats permission. Quick Charge has a separate CCAA dongle exception. A map key is insufficient evidence of an accessory |
| `switch.py:653–1058,1059–1231,1250ff,1516–1555,1663ff`, `base_entity.py:1934,2055ff` | Cloud store availability, AC Couple b11 with both routes, Smart Load cloud only, backup, Green, `_WORKING_MODE_PARAMETERS` and `_execute_switch_action` can call concrete inverter methods or closures, including transport-first subclass overrides. Trace through `_execute_local_with_fallback`. Keep station DST separate. Avoid showing a phantom accessory as OFF solely because the word reads zero |
| `time.py:81–87,217–273,347ff,436–545,613–663`, `button.py:207,488ff` | `_schedule_supported`, `offgrid_schedule_devices`, `schedule_register_locks` and `EG4ScheduleTimeEntity._async_set_value_locked` repeat capability, availability and blocked-route logic. One exception bypasses the row only for H68, pure LOCAL. `coordinator.py:2365–2467` checks live serial, H19, model words and raw firmware on owned endpoint. It compares serial to the target, without hardcoding the reporter's serial. Reuse transaction quality for all boundaries. Preflight whole clear operations separately, including cloud actions |
| `select.py:77–85,102–151,169–296,297–385,551,616–782` | Discovery consults rows. Operating mode directly calls `inverter.set_operating_mode`. PV has partial CEAA display labels already, `_refuse_off_grid` on **both** routes, unknown-word checks and own single-attempt portal path. `utils.py:300–406` and `coordinator.py:2469ff` permit verified local dongle paths on hybrids and identified LXP FAAB-27xx. A configured local route suppresses cloud fallback. Preserve that intent by operation |
| `select.py:785–960,961–1090`, `_config_flow/options.py:400–450,668–814`, `coordinator.py:2907–3044` | GB smart-port mode writes separately. Battery regime selects can write individual bits, options can apply a pair over multiple eligible inverters with partial failure handling. Require identical linked-bit policy, live comparison, per-device outcomes and refresh on both paths |
| `coordinator_local.py:673,729–876`, `sensor.py:778–820` | `_read_modbus_parameters` constructs family ranges for AC First, peak, generator, off-grid and H160. H233 is still in the plan. Countdown reporting also has its own checks. One cannot unlock entities without corresponding reads, freshness and block splitting |
| `utils.py:144–284`, `coordinator.py:198,2189,2290–2364,2603–2807` | `async_write_with_cloud_fallback` requires `control_target`. The docstring at 179–184 says “not attempting the write is the only safe policy until it is hardware-confirmed.” A blocked reason skips local then tries cloud or raises. HYBRID can fall back on local error except detected wrong kind or changed target, and can seed local forms. `_write_with_local_transport`, `_refuse_other_device_type` and `_inverter_register_write` add lease/identity checks. With no expected code the last guard rejects only GB. The closure awaits `write_parameters` without consuming its boolean. Check named, raw, register and MIDBOX paths alike |
| `L/device_kind.py:check_parameters_fit`, `L/transports/protocol.py:762–828`, `dongle.py:2371–2490`, `hybrid.py:360–430` | Kind checks apply to conflicting named transport requests, allow UNKNOWN and miss raw/direct API. Protocol rejects placeholders and missing read-modify-write bases but is no universal range/permission validator. Dongle named-write retries and diagnostic-only readback mismatches, and HybridTransport's own fallback, can undermine a single-attempt action. Authorize once and control retries end to end |

### 4.3 Proposed replacement text for agent instructions

The following passages are intended for a coordinated future change. No existing instruction file is changed by this report.

**`E/AGENTS.md` — replace line 361 and cross-reference beside lines 58 and 154**

> Resolve register reads, entity eligibility and writes through the pinned pylxpweb schema and operation policy. Use observed device kind and the capabilities required by that operation. A confirmed inverter with unknown family inherits ordinary baseline settings. Display labels, configured fallback families and representative codes cannot authorize hardware. Preserve the evidence grades in the wiki. When adding a guard, state the exact field, affected selectors and routes, contrary evidence, release condition and a test showing that a neighboring valid operation remains usable. Trace entity, options, service, background and direct-library paths. A readback proves storage and transport, never semantics.

**`W/README.md` — replace the permission columns and binding consequence at 191–221, update 247, 254–259 and 300–410**

> The evidence ladder describes what was observed. Grade each claim about location, encoding, meaning, effect, accepted values and route separately. Preserve the existing grades, negative evidence and restoration requirements. Rung 1 adds independent behavior, rung 2 corroborates a binding, rung 3 describes an implementation and rung 4 records a source hypothesis. No rung by itself grants or removes runtime access.
>
> A reviewed ordinary baseline operation inherits across applicable inverters, including its write contract. Missing unit-specific observations stay visible as uncertainty. Add a scoped exception for a conflict, absent handler, incompatible unit or enum, unsafe side effect or unmet dependency. Keep unknown and refuted targets unreachable as writes. Preserve unrelated bits. An unresolved dispute about one field does not demote its word, schedule, sibling family or device. Ask for an independent effect when the claim is about effect. Use the generated operation matrix and call-path tests for current access. A missing wiki row is a documentation gap.

**`P/CLAUDE.md` — replace the register paragraph at 80 and feature rule at 575**

> Define an inverter field once in the executable baseline. Generate local names, portal bindings, masks, validation and documentation from the same declaration. Inherit its reviewed access and domain unless evidence identifies a concrete exception. Record the smallest selector and property that differs, its source, and a counterexample test for unaffected cases. Keep evidence grades independent. Never infer safe access from a name, ACK, default value or raw storage alone. Resolve device kind before family. Unknown inverter family leaves common operations available. Unknown or conflicting device kind suspends device writes pending identification. GridBOSS uses an independent schema. All public write paths must enforce the resolved operation.

**`D/FAMILIES.md` — replace rules 1–7 at 30–38**

> 1. Inverter positions, encodings, meanings and ordinary operations come from the reviewed inverter baseline. Record inherited claims as inferred where appropriate. Inheritance never raises a grade.
> 2. Apply a difference to the exact property it changes. A scale change leaves location intact. An absent writer can leave a reader. A repurposed bit masks its old meaning.
> 3. A baseline setting with a complete write contract remains writable on applicable devices. Research labels alone cannot create operations. Use the resolved safe domain and explicitly model disputed variants.
> 4. A conflict affects matching devices and genuinely indistinguishable candidates for that field. Other lines keep their own contracts. Do not generalize by adjacent address, marketing name or zero value.
> 5. Record firmware traces, independent observations, restoration and uncertainty. Retain contrary evidence when superseding a claim. A trace proves only the code path traced.
> 6. Side effects, protection settings and ambiguous commands require explicit policy. Report why a restriction exists and what would lift it.
> 7. Nothing is inherited to or from a GridBOSS.

**Companion edits.** Replace `W/40-hardware/registers.md:483–496,583,733–734` with “#766 and #893 establish scoped observations of the shared schedule format. Resolve applicable windows from the baseline and capability overlays. A family disagreement limits the affected field and route. Code 16390 identifies an inverter. Track unresolved CHAA behavior per setting.” In `W/40-hardware/open-questions.md:85–107` replace the global entry condition with “Use the capture sequence below to resolve disputed behavior. For CHAA, H168 has an isolated named delta and independent current response. Establish which of H67/H161 is effective before a local end-SOC operation.” In `D/REGISTERS.md:7–13,64,96` add “These research grades and refusals describe this dataset. Consult the executable schema's generated operation matrix for versioned device and route policy. The weakest-field convention applies to the aggregate research grade only.”

## 5. Proposed executable schema and resolution contract

### 5.1 Ownership and types

Put the source under `L/registers/schema/`, e.g. `inverter.yaml` (including input and schedule templates), `gridboss.yaml`, `battery.yaml`, `overlays/*.yaml` and a normalized `evidence.yaml` linking to durable claims. Use one authoring representation. Compile at build time to frozen, versioned Python data in the wheel, with deterministic ordering and a digest. No network lookup, runtime wiki parsing, hand-edited generated module or second definition in HA. Keep research YAML upstream as evidence only. A pure compiler can emit a reviewable Markdown device × operation × route matrix and the legacy lookup views from the same resolved objects.

**Illustrative Python contract** for `L/registers/schema_types.py` and `L/registers/resolve.py`. Type strings below stand for closed enums or validated references in the full schema. Each immutable tuple is populated by the compiler or a fresh observation.

```python
from dataclasses import dataclass
from decimal import Decimal

@dataclass(frozen=True, slots=True)
class Identity:
    kind: str                     # inverter, gridboss, unknown, conflict
    serial: str
    endpoint_id: str              # includes unit ID or cloud plant/device
    generation: int
    h19: int | None               # zero is data
    model_words: tuple[int, int] | None
    fw_words: tuple[int, int, int, int] | None
    app_build: str | None
    family: str | None
    capabilities: tuple[tuple[str, str], ...]  # yes, no, unknown + source in trace

@dataclass(frozen=True, slots=True)
class Field:
    id: str                       # immutable physical field ID
    kind: str
    space: str                    # holding, input, battery
    address: int
    words: int
    lsb: int
    width: int
    word_order: str
    local_codec: str              # sign, exact factor, unit, enum, polarity, sentinels
    access: str                   # ro, setting, command, reserved, disputed
    effects: tuple[str, ...]
    evidence: tuple[str, ...]

@dataclass(frozen=True, slots=True)
class Binding:
    operation: str                # stable semantic ID
    fields: tuple[str, ...]       # can be empty for a cloud-only operation
    route: str                    # rtu, tcp, dongle, portal
    read_keys: tuple[str, ...]
    write_keys: tuple[str, ...]
    codec: str                    # route-specific, including portal read vs write
    protocol: str                 # word, masked, named, functionControl, writeTime ...
    requires: tuple[str, ...]
    domain: str                   # references bounds, step, enum and predicates
    verify: str
    replay: str

@dataclass(frozen=True, slots=True)
class Decision:
    operation: str
    readable: bool
    present: str
    binding: Binding | None       # selected write, absent on denial
    allowed_values: tuple[str, ...]
    limits: tuple[Decimal, Decimal, Decimal] | None
    reason: str
    applied_rules: tuple[str, ...]
    evidence: tuple[str, ...]
    generation: int
    schema_digest: str

@dataclass(frozen=True, slots=True)
class WriteResult:
    operation: str
    route: str | None
    outcome: str
    sent_count: int
    completed: tuple[str, ...]
    verification: str
    reason: str | None
```

Applications submit a semantic operation and can inspect the decision. The execution plan remains internal. A physical field describes storage. A binding connects the requested intent to a route. HA owns platform, translation, icon, default enablement, availability display, repairs and **existing identity suffixes**, keyed by stable operation. It never computes an address or a conversion. Use one-to-many bindings for split reads and a single selected target per write. Keep separate normalized operations for functions with similar names, e.g. AC Couple voltage, SOC, and enable.

**Illustrative source excerpts**. Compact declarations expand to the types above. References such as `xp_volts` and `local_word` are reusable typed constraints and route templates. The example shows policy decisions, without asserting that every CEAA build has been exercised.

```yaml
schema_version: 1
kind: inverter
address_base: 0
fields:
  - id: ac_charge_battery_current
    holding: 168
    codec: {type: uint16, unit: A, factor: [1, 1]}
    access: setting
    requires: [ac_charge_current]
    domain: {min: 0, max: 140, step: 1, basis: common_client_limit}
    routes:
      local: {write: local_word, aliases: [HOLD_AC_CHARGE_BATTERY_CURRENT]}
      portal: {read: HOLD_AC_CHARGE_BATTERY_CURRENT, write: HOLD_AC_CHARGE_BATTERY_CURRENT, codec: whole_amp}
    evidence: [P484, E760_delta, E893_A]
  - id: ac_charge_start_voltage
    holding: 158
    codec: {type: uint16, unit: V, factor: [1, 10]}
    access: setting
    domain: common_charge_start_voltage
    requires: [ac_charge_voltage]
    constraints: [start_le_end]
    routes: {local: local_word, portal: ac_start_battery_voltage}
  - id: green
    holding: 110
    bits: {lsb: 14, width: 1}
    access: setting
    codec: boolean
    routes: {local: masked, portal: FUNC_GREEN_EN}
  - id: reserved_110_8
    holding: 110
    bits: {lsb: 8, width: 1}
    access: reserved
    evidence: [E476_refuted]
  - id: system_type
    holding: 112
    access: command
    effects: [possible_restart_even_if_unchanged]
    ordinary_write: deny
    evidence: [E893_B_restart]
templates:
  - {id: ac_charge, base: 68, windows: 3, codec: packed_hm, portal: classic}
  - {id: ac_first, base: 152, windows: 3, codec: packed_hm, portal: classic}
  - {id: gen_charge, base: 256, windows: 2, codec: packed_hm, portal: write_time}
overlays:
  - id: xp_volts
    match: {firmware_line: [CEAA, CCAA]}
    patch:
      ac_charge_start_voltage: {raw: [384, 570], constraints_add: [start_le_end]}
      ac_charge_end_voltage: {raw: [480, 590]}
      ac_charge.stop_soc: {field: ac_charge_end_soc, local_write: pending_P474}
    evidence: [E570_xp_handlers, P474]
  - id: ceaa_absence
    match: {firmware_line: CEAA}
    absent: [{space: holding, address: 233}]
    evidence: [E570_ceaa_dispatch]
  - id: ceaa_lcd
    match: {h19: 54, rating_code: 7, fw_words: [0x6563, 0x6161, 0x0700, 0x0109]}
    patch:
      ac_basis: {bits: {lsb: 1, width: 3}, enum: {0: disabled, 1: time, 2: volts, 3: soc, 4: volts_time, 5: soc_time}}
      generator_input_limit: {local_codec: whole_watt}
      pv_input: {enum: {0: dc_source, 3: shared, 4: independent}, write: wiring_guard}
      weekly_606: {repurposed_as: buzzer_excfg, write: unresolved}
    evidence: [E766_identity, E893_A, E893_B]
```

**Example of identity and capability deltas**. Use the raw model pair as additional evidence on the old zero-code device. Keep missing, invalid and observed zero separate. The special tuple permits a kind decision. Its individual setting contracts still come from the schema. Scope CHAA end-SOC ambiguity to that intent. Keep an explicit profile status for pending maintainer decisions so draft rules never silently activate.

```yaml
identity_rules:
  - id: old_lxp_aaaa_221d
    status: proposed
    match: {h19_read: success, h19: 0, model_words: [6822, 1], app_build: AAAA-221D}
    require: [observed_serial_matches_endpoint, no_kind_conflict]
    establish: {kind: inverter, phase: single_phase}
    capabilities_add: [grid_connected, forced_discharge]
    evidence: [E767_identity, E767_history, E767_dump]
  - id: sna_pro_eu
    match: {h19: 16390}
    establish: {kind: inverter, phase: single_phase}
    evidence: [E760_eps]
overlays:
  - id: chaa_0606
    match: {kind: inverter, h19: 16390, app_build: CHAA-0606}
    capabilities_add: [ac_charge_current, ac_charge_schedule, ac_first]
    patch:
      ac_charge.stop_soc: {local_write: unresolved_mirror, portal: named_end_soc}
      ac_charge.power: {unit: unresolved, write: deny}
    evidence: [E760_dump, E760_delta, E817]
```

Selectors above demonstrate explicit known capabilities. An implementation should distinguish supported grid operation from whether the grid happens to be up right now. Calibrate this profile against the named schedule data in `W/40-hardware/registers.md:720–730` and recheck current mode before dispatch.

Record evidence with `id, source_url_or_commit, observed_at, selector, route, claim_axis, grade, tier, before, action, after, restore, independent_observation, counterevidence, reviewer, review_condition`. Keep multiple claims for an address. Scope evidence narrowly even when product policy makes an explicit, broader engineering inference. E.g. “restart observed on CEAA-0709” and “deny ordinary H112 on inverters” should be separate rows. Record redacted fingerprints and avoid collecting account, endpoint or raw serial in shared fixtures.

### 5.2 Compilation and precedence

1. **Validate statically.** Unclassified is a build error for a released control. Inputs are never writable. Reject invalid spans, signed/unsigned overflow, impossible enum values, empty domains, overlapping writable bits, duplicate aliases within a route/context, writable placeholders, dangling evidence, unknown selectors and references. Contextual unions require mutually exclusive discriminators. Enforce one writer per intent on each resolved route. Reject ranges crossing a reserved command or absent member.
2. **Identify from observations.** Keep source, read-success, timestamp, session generation and raw words distinct from formatted firmware, display model and cached guesses. Bind local reads to serial, physical bus/port and unit, and portal reads to account/plant/device association. Corroborate a known target when observations conflict. Invalidate on reconnect to a changed identity, firmware/topology changes, reconfiguration or replacement. Never synthesize evidence from a fallback. Do not make four firmware words mandatory for operations that do not depend on firmware.
3. **Resolve kind, then capabilities.** Unknown kind or contradiction permits passive identity/diagnostic reads only. Support explicit kind evidence such as 16390 or the exact #767 rule. Unknown *family* on an established inverter uses the baseline. A new inverter with no optional feature facts gets common functions. Positive accessory requirements can be met by type facts, vendor named functions, observed topology or a reviewed profile. A zero/default, responsive word, missing optional block or one timeout is insufficient to infer a feature or permanent absence. A missing optional capability affects only its consumers.
4. **Apply differences by property.** Baseline → capability masks → family → H19 and rating/model → firmware line/application → exact build or compound identity. Represent predicates explicitly, never match a user label or naked version substring. Disjoint patches compose. Require explicit supersession for incompatible changes, reject equal-specificity conflicts and incomparable intersecting selectors in CI. Absence, repurposing, refutations and hazard exclusions are sticky unless an explicit reviewed supersession addresses the same claim. A more specific enum cannot accidentally re-enable a disabled writer.
5. **If a discriminator is missing**, compare the still-plausible variants for that operation. Identical binding, unit, semantics and side effects can use their common value domain. A known divergent meaning, missing implementation or incompatible unit withholds only the disputed operation or route until resolved. A completely unrelated line’s unresolved research question is irrelevant. Never shrink all settings to the weakest family. Emit match and rejection traces for diagnostics.
6. **Project consistently.** `resolve(identity) → DeviceProfile`, `profile.describe(operation)`, `profile.read_plan(consumers)`, `plan_write(operation, value, context) → Decision` and `execute(plan) → WriteResult`. Cache immutable profile by schema digest and observed generation. Bind each pending plan to serial, endpoint, generation, field masks, current dependencies, route and digest. A plan is short-lived and revalidated at execution. Per-source observations keep raw, decoded, units, quality, observed time, last good sample and pending request separate.

### 5.3 What is writable by default

| Class | Default after identity and operation resolution | Examples |
|---|---|---|
| Common, reversible typed setting | **Allow** on each bound route, within effective domain. Same result when family is missing. No new firmware whitelist or physical test per customer | Whole-amp H101/102, bounded SOC cutoffs H105/125 for applicable grid/EPS roles, H227, ordinary supported charge voltages, packed AC schedule boundaries, known isolated booleans |
| Feature-dependent ordinary setting | **Allow** when the named capability is present. Omit on proven absence. Suppress only this operation when capability is truly unknown | H168, AC First, gen schedule, H179 b11 AC Couple, export, peak shaving. Avoid assuming an accessory from the holding word alone |
| Route difference | Select supported operation. A named cloud-only field requires a valid portal binding. A local-only setting remains available with cloud enabled | AC Couple SOC has no located local word. H117 has no credible cloud equivalent. A portal label cannot rescue uncertain units |
| Variant or contested meaning | Use exact resolved variant, intersect compatible bounds, otherwise give a scoped reason. Keep safe read projection if available | H20, H66, H67/161, H179 b3, H120 b4/b5 |
| Command or high consequence | Require explicit operation, deliberately selected effect, single attempt, appropriate live checks. Block where no safe workflow exists | Quick start/stop, standby, time, grid transitions, installer settings, protection, bonding, chemistry. No ordinary H112 operation |
| Absent, read-only, refuted or reserved | No writer including raw, alias, direct portal, bulk and restore. Suppress absent reads. Isolate reserved bits while preserving adjacent settings | CEAA H233, H110 b8, firmware, identity, unsupported counters, ambiguous H606 |

An ordinary **newly reviewed baseline** requires a stable meaning and engineering unit, field ownership, typed codec, safe domain, documented write mechanism and a reasoned review of conflicts/side effects. Evidence can combine existing validated behavior, documentation, a traced binding, representative observations and established common layout. The admission decision is made once for the field or template. Existing production settings should start with their working routes and domains, with specific known problems carved out and explained. Research-only fields and blanket legacy defaults cannot silently acquire controls. Physical confirmation is appropriate for distinguishing inert from active commands, electrical consequences and disputed consumer behavior. Independent UI correlation suffices to establish a stored setting when that is the claim.

### 5.4 Translation, bounds and examples

Normalize engineering values by exact rational multiplication (`engineering = raw × numerator / denominator`). The research YAML uses multiplication and the existing Python scale uses a divisor. Store integer ticks or Decimal throughout, reject off-step, nonfinite, invalid bool-as-int, overflow and invalid sentinel writes. Never round an unsafe request into range. Resolve read formatting and write serialization independently. `L/constants/registers.py:952,976` presently has a peak-specific local scale set and a cloud write ÷10 set {202,66,74,82,103}. Replace them with codecs **on the binding**. For a confirmed hybrid H66 raw 55 → 5.5 kW → portal `"5.5"` or local 55. An XP raw 100 cannot reuse that inference.

[**P #473**](https://github.com/joyfulhouse/pylxpweb/issues/473) names seven setters whose lower checks leave upper bounds open. Cross-check against `HA/const/limits.py:76–78,221–227,239–297`. Resolve the same domain in HA and every SDK setter, including aliases and cloud. Store **representable**, **documented**, **observed**, **firmware enforced**, **product policy** and **user/equipment** bounds separately. An accepted sample establishes inclusion. The endpoint can lie beyond it. Intersect applicable hard constraints, policy and configured safety caps. For dynamic limits distinguish permissible configuration from instantaneous BMS throttling. Stale required safety facts block only affected changes.

| Method location in `L/devices/inverters/` | Current evidence and proposed policy |
|---|---|
| `hybrid.py:1491,1525`, `set_charge_current_limit` H101 and `set_discharge_current_limit` H102 | Vendor tables 0–140 A, HA and another setter up to 250 A, hybrid 250 observed. Use 1 A ticks. Preserve qualified larger profiles up to the supported policy limit. Use a provisional 140 A ceiling for otherwise compatible profiles, lowered by known device/battery limits. Neither number proves a universal safe maximum |
| `hybrid.py:1799`, `set_off_grid_cutoff_voltage` H100 | Vendor 40–50 V hybrid, 40–52 XP/LXP vs HA 40–58. Use evidenced scoped limits, common overlap 40–50 where unresolved and applicable, 0.1 V. Preserve wider verified profiles |
| `hybrid.py:1752`, `set_on_grid_cutoff_voltage` H169 | Vendor 40–56 V vs HA 40–58. Begin with 40–56 where applicable and the scoped #893 2 V separation. Validate both sides of any dependent edit |
| `hybrid.py:1843`, `set_start_discharge_power` H116 | 50 W vendor lower, no sourced universal upper. Use HA 10,000 W as an explicit policy ceiling, bounded by applicable equipment. Support reported LXP zero where meaningful. Mask XP lines without writer |
| `hybrid.py:1611`, `set_system_charge_volt_limit` H228 | LXP table 40–59.5 V. Other tables lack a source. HA 40–64 V is a client guard. Keep qualified current configurations, require chemistry/rated voltage constraints, record CEAA 56.8→56.7 V without extrapolating a maximum. No automatic setpoint correction |
| `base.py:4955`, `set_quick_charge_minute` H234 | Separate stored HA preference 1–1440 from actual device command. On tested CCAA 1–60 is a product limit and 0 a distinct stop. Other routes need their own bounded command. Do not send preference on setup |

For H158 the library currently lists 38.4–52 V, the traced XP raw domain is 384–570, FAAB-27 400–570. H159 XP raw 480–590. Keep existing whole-volt HA front ends at 39–57 and 48–59 on XP unless a precision change is explicitly migrated. Require H158 ≤ H159. XP H160 1–90, H161 20–100 ≥ H160 (`W/40-hardware/registers.md:326–337`). Read live counterpart before changing either. Never apply 101 or disabled 255 universally. H105's 0–100 client range includes untested 0–4. Represent policy uncertainty visibly. A preexisting setting outside a new write domain remains readable and unchanged.

### 5.5 Schedule and packed-field contract

| Operation | Local starts and count | Portal binding |
|---|---|---|
| AC Charge / AC First / forced charge / forced discharge | H68 / H152 / H76 / H84, 3 windows each | `HOLD_AC_CHARGE` / `HOLD_AC_FIRST` / `HOLD_FORCED_CHARGE` / `HOLD_FORCED_DISCHARGE`. Classic START/END and HOUR/MINUTE with suffixes empty, `_1`, `_2` |
| Peak shaving | H209, 2 windows | Read `LSP_HOLD_DIS_CHG_POWER_TIME_37` through `_44`. Write `HOLD_PEAK_SHAVING` composite times |
| Generator / off-grid | H256 / H269, 2 / 3 windows | `HOLD_GEN` / `HOLD_OFF_GRID`, numbered from 1. Like peak, `writeTime` is one composite call per boundary |

Expand `address = base + 2 × (window − 1) + is_end`. Local word `hour + 256 × minute` validates hour 0–23, minute 0–59. Preserve one-based HA windows, overnight windows and existing minute precision. Require explicit semantics for clearing or equal boundaries. `HOLD_AC_CHARGE_START_HOUR_1` can mean **a packed H68 word locally** and **the H70 start hour in cloud window 2**. Namespace keys by kind, operation, direction, route and representation, using `L/parameter_freshness.py:103 parameter_register` as a regression seed. Never write the minute to the next physical word.

For H120 AC basis, using mask 0x000E, 136 (0x0088) → 138 (0x008A) for logical 5. Preserve b0, b4–5, b6, b7 and all high bits. Existing `inverter_holding.py` allows 0–7 structurally. The observed CEAA enum has six choices. b4 toggling does not prove b5 belongs to that toggle. For the #893 H110 baseline 128, enabling b14 yields 16512 with b7 unchanged. Test again starting with b8 set. Avoid whole-word rewrites of volatile, write-one-to-clear or command bits unless a documented safe method owns the full write.

## 6. One write transaction for every caller

**Contract.** The library resolves and enforces device semantics. HA supplies target context, a connection policy, the shared endpoint lease, user intent and presentation. Public setters, aliases, named and raw transports, CLI, `client.api.control`, schedule clear, options, background flows and GridBOSS calls must converge before encoding. Support a validated raw compatibility path only when the complete word, intended fields, route, and effects can be proven from the request and fresh state. Reject opaque words involving unresolved or command positions. Keep mechanical send primitives internal. No administrator flag that turns all guards off.

1. Resolve the semantic operation and all affected addresses or portal commands. Preflight every member before sending the first. Validate finite values, enums, polarity, precision, bounds, relationships, mode, accessories, dependencies and effect class. Include existing installer permissions where relevant. Reject conflicting duplicates and any block crossing a forbidden field, even if the submitted value equals existing data.
2. Select one already-configured route. Local-only entries never depend on credentials. In hybrid, prefer eligible local for ordinary settings and allow an independently bound portal operation if local is unavailable **before dispatch** and both target the same serial and meaning. A semantic refusal, identity conflict, untrusted unit, explicit route prohibition or ambiguous delivery cannot be overridden by fallback. Honor established action-specific routing, including H20 no fallback. Portal-only entries can use authoritative portal identity and per-field capability without an impossible local prerequisite.
3. Acquire a logical device/operation lock shared across cloud and local writers and sorted sibling address locks for compound edits. Reuse `HA/endpoint_bus.py` ownership and transaction scope and `HA/coordinator.py:_CONTROL_TRANSACTION_LOCKS`. Establish one lock order and never hold a local lease across portal network I/O. Recheck identity and required profile facts at the last safe moment inside the local lease or immediately before portal dispatch. Reject changed generation, wrong endpoint/unit, replaced serial or incompatible kind. Revalidate after waits. Do not require gratuitous identity reads on each telemetry poll.
4. Read a fresh base for a masked or dependent update using the same transaction. Compute `new = (old & (~mask & 0xffff)) | ((value << lsb) & mask)` after validation. Merge multiple intents for one word into one legal mask. Preserve unknown neighbors. Empty or stale base is an error. Consider documented atomic mask support only when endpoint evidence exists. FC06 read-modify-write cannot guarantee atomicity against a different master. Require sole ownership locally and detect intervening changes where possible.
5. Send once with a deadline. Propagate false results, protocol exceptions, wrong echo, packet loss, cancellation and partial cloud writes. Disallow hidden retries in both adapters for non-idempotent commands. Distinguish `not_sent`, `rejected`, `acknowledged`, `stored`, `effect_observed`, `partial` and `outcome_unknown`. Ambiguous attempts prompt a refresh and visible, actionable status. No blind rollback, replay or second route. For a split classic hour/minute failure refresh both components. Report the completed prefix on batch or multi-device failures.
6. Verify an uncached value with a route-specific settle window. Compare target and preserved bits, allowing only declared normalization, live counters or side effects. Record separate success of storage and observed downstream effect. Invalidate dependent fields, e.g. H179 b9/10, H120, chemistry and port mode. Update aliases with provenance. A predicted value with an expiry is never independent verification. Preserve bounded optimistic UX for ordinary writes, abandon predictions on refusal/uncertainty and show the real value on reversion.
7. Expose stable reason codes, affected operation, matching overlay IDs and schema version in redacted diagnostics. Examples include `unknown_kind`, `identity_conflict`, `capability_missing`, `unit_unresolved`, `absent_field`, `restart_hazard`, `unsupported_route`, `peer_stale` and `ambiguous_delivery`. Translate in HA. Reserve Repairs for actionable persistent cases. No logging credentials, addresses, full serials or raw unredacted dumps.

**Examples of observable decisions**

| Request | Expected outcome |
|---|---|
| #760, family UNKNOWN, kind inverter, CHAA-0606 and AC current 20 A | Allow H168 raw 20 on a coherent active local route. The reviewed common writer and unit claim justify the decision. Label direct local hardware evidence as outstanding for that model |
| Same target, local AC stop 95% | The unit is known, binding is ambiguous. Return `unresolved_mirror`, send zero words. A separately requested named portal operation can use the verified binding |
| CEAA-0709 on hybrid connection, AC Charge 2 start 03:01 | Target H70, word 259, one local write. Avoid the colliding local H68 key. A lost response gives `outcome_unknown` and a refresh, no portal resend |
| Same target, request to restore H111–113 including unchanged H112 | Reject the whole batch during preflight with `restart_hazard`, send zero words |
| Same target, Green on with H110=384 | Preserve b7 and b8, issue H110=16768 (0x4180) through an approved masked operation. Reject an explicit b8 change |
| Unknown serial, stale configured hybrid, current H19=50 | No inverter operation, regardless of cloud availability. Resolve the endpoint mismatch before GB control |

**HA presentation.** Compute discovery, readability, control eligibility, actual availability, enabled-by-default and executable-now separately. Replace `ControlFamilies` with a small HA descriptor referencing a library operation and legacy key. Use a capability-change listener for late registration and deactivation. If a UI platform cannot express read-only, retain existing registry identity unavailable with a reason and expose a diagnostic reading where useful. Avoid working-looking controls whose every service call will fail. Preserve the service guard against stale calls, including options and automations. Distinguish legitimate dormant settings (can store now, action depends on mode) from inert flags (no effective operation). No automatic mode flips to make a threshold take effect.

**Polling.** Derive required and optional ranges from actual consumers. Split at absent spans and endpoint limits. Cache negative capability evidence at the correct scope, distinguish transient failures from durable negatives and retry unknown identity on successful subsequent polls. A missing optional block should neither poison unrelated readings nor force a retry loop. Budget bus time per endpoint, honor existing polling and cloud throttles, and compare call counts and latency to the 3.6.x fixtures.

## 7. Upgrade contract from 3.6.x

### 7.1 Separate version numbers

| Version | Proposed contract |
|---|---|
| Integration release | `4.0.0`. Preserve `eg4_web_monitor` domain, public services, keys, platforms, entry identities, options, device identifiers and statistics |
| HA entry | `EG4ConfigFlow.VERSION = 3`, explicitly set `MINOR_VERSION = 2` for additive canonicalization. Current `HA/_config_flow/__init__.py:144–154` sets 3 and inherits minor 1. Do not couple release major to storage major |
| Library | Use an optional additive 0.13.x bridge for shadow comparisons on 3.6.x, preserving 0.12 API. Ship breaking typed results, route authorization and raw API changes in **1.0.0**. Pin `pylxpweb==1.0.0` exactly in 4.0.0 after publishing and testing the wheel. No floating version or silent substitutions |
| Schema | Version the data format and operation contract independently, e.g. `schema_version=1` and a generated digest. Test installed wheel vs HA descriptor set, required IDs, bounds, mask and capabilities. A missing or incompatible contract yields a clear setup/repair error before writes. Never fall back to the prior raw implementation |

[HA Core 2026.12.3, `config_entries.py`](https://github.com/home-assistant/core/blob/2026.12.3/homeassistant/config_entries.py#L1279-L1334) skips the handler for matching major/minor and rejects a higher entry major before an older integration can migrate it. The same distinction applies to the inspected [2026.11.0 implementation](https://github.com/home-assistant/core/blob/2026.11.0/homeassistant/config_entries.py). The #767 reporter could return to 3.5.2-beta.3, while 3.5.0 refused entry major 3. A minor change keeps the rollback option because 3.6.x accepts major 3 in its handler. **Prove actual backward readability** against supported Core versions and the last 3.6.x wheel. If the change cannot stay additive, retain 3.1 and normalize in memory for 4.0 until the bridge ships.

### 7.2 Automated, idempotent entry migration

Current `HA/__init__.py:515–629` stages v1→2 via `migrate_legacy_entry` and v2→3 via canonical cloud ownership. It rejects >3 and returns early for ==3. `_select_cloud_migration_owner` prefers an existing canonical owner then creation time/entry ID as applicable. A loser raises `duplicate_cloud_entry_{entry_id}` and remains untouched. `HA/_config_flow/helpers.py:97–142,233–271,300–403` owns key shape, legacy conversion, `store_type_codes` and `correct_stored_inverter_families`. `HA/coordinator.py:319–360` still supports flat hybrid storage that the v1 helper does not convert.

The flow's `_derive_connection_type` describes actual cloud/local composition. Preserve existing transport selections on an offline upgrade. Keep `HA/_config_flow/schemas.py:75–349` (credentials, TCP, dongle, serial, grid type), `_config_flow/serial_ports.py:54,96` (port enumeration and selectors) and `_config_flow/discovery.py:540–568` UI defaults outside migration. A missing USB adapter at startup or a split-phase form default must never replace the saved device or observed phase layout.

**Representative target data**, using synthetic identifiers. Preserve additional fields verbatim. `options` stays separate. Cloud credentials remain in the current entry data for HTTP/HYBRID only, never in logs or migration reports.

```yaml
version: 3
minor_version: 2
unique_id: local_west_roof
data:
  connection_type: local
  local_transports:
    - transport_type: modbus_serial
      serial: SYNTH00001
      serial_port: /dev/serial/by-id/example
      serial_baudrate: 19200
      serial_parity: N
      serial_stopbits: 1
      unit_id: 1
      model: EG4-15KXP
      inverter_family: EG4_OFFGRID
      device_type_code: 54
      firmware_version: ceaa-0709
      is_gridboss: false
      grid_type: split_phase
  verify_ssl: true
  dst_sync: false
options:
  data_validation: false
  parameter_refresh_interval: 60
  modbus_update_interval: 5
```

1. **Inventory without I/O to hardware.** Snapshot in memory the entry version/minor, entry ID, unique ID, data/options, registry identities, ownership, relevant per-entry stores and statistic IDs. Compute a deterministic dry-run diff and report counts/reasons with secrets redacted. No reauth, device scan, hardware setting write, service replay, reload loop, delete/re-add or new cloud connection as part of migration. An offline station is a valid upgrade case.
2. **One shared pure normalizer.** Call it from `async_migrate_entry` (replace the ==3 shortcut with minor handling), setup before first refresh/listeners, create/reconfigure/hybrid conversion and repair. A matching 3.2 entry can still contain stale legacy data after downgrade. Keep future-major refusal. Treat a newer unknown minor as read-compatible only if documented and never stamp it backwards. Idempotence means the second pass produces no diff, no reload and no extra registry updates.
3. **Normalize transports.** Prefer nonempty `local_transports`. For v1 flat modbus/dongle apply existing helper semantics and preserve original entry UID. For a legacy flat hybrid lacking the array, derive it using `_entry_transport_dicts` semantics, retaining cloud mode and flat fields as backward-compatible shadow data for the rollback window. A conflicting array vs flat physical target requires a repair, never silent reassignment. Keep TCP host/port/unit, dongle host/port/serial, serial port/baud/parity/stop bits/unit, physical serial casing, grid type, parallel metadata, firmware, is_gridboss and unknown fields. Never turn a missing serial into a guessed target. `HA/_config_flow/discovery.py:571ff build_device_config` is the shape reference.
4. **Preserve ownership.** HTTP and HYBRID share `{username}_{str(plant_id)}`. Maintain existing canonical 3.x IDs and plant strings including meaningful leading zeros. Only apply canonicalization to actual legacy cloud owners. Do not derive a local UID again from a mutable station name. Preserve existing `local_{normalized_station_name}`, `modbus_{serial}` or `dongle_{serial}` where present. A local entry with old cloud keys stays local. Battery bridge `connection_type=battery_bus` remains separate with `battery_bus_{host}_{port}`, configured units and interval (`_config_flow/battery.py:27–94`). Validate overlap and endpoint conflicts before mutation. Preserve the losing entry and surface a targeted Repair. Never combine accounts by serial alone.
5. **Preserve options and intent.** `HA/_config_flow/__init__.py:991ff,1825–1871,2035–2096` builds entries and reconfigures. Copy unmapped values and explicit False/zero. At 2088 the current falsy validation check can replace deliberate False. Use membership, default only missing keys. Keep `model_labels` records {version: 1, catalog, h19, rating, firmware}, cloud serials, SSL, DST, validation, intervals in their existing units, energy options, debugging and control preferences. `HA/__init__.py:1397–1467` applies family corrections and HTTP minimum defaults. Consolidate them without altering deliberate valid preferences. Stored facts inform bootstrap only. Never apply saved regime, quick charge or clock settings as migration actions.
6. **Commit once.** Validate the full prospective entry and ownership with no await between final owner check and `hass.config_entries.async_update_entry(entry, data=..., options=..., unique_id=..., version=3, minor_version=2)`. Skip unchanged entries. On conflict or malformed conversion leave original untouched and emit a narrowly scoped Repair. Keep registry adaptation independent of the entry version. HA provides no transaction spanning its registries, stores and recorder. Each step must tolerate restart, re-check actual state and resume before platform setup. Store only a small per-entry migration journal if an operation truly spans updates. No copied passwords.
7. **Attach read-only first.** On runtime setup resolve observed identity and capability, compare old/new entity descriptors and resume any late binding when data is authoritative. Do not block all setup waiting for an optional device. A stale config or reused address cannot arm writes. Ensure preexisting background sync is scheduled only under its normal policy after setup and never as part of migration.

### 7.3 Entity and device identity is a published ABI

Preserve `(domain, platform, unique_id)` exactly for every existing 3.6.x entity. Also preserve registry row ID, **entity_id**, device UUID, config-entry membership, area, labels, user name, icon, hidden/disabled preferences, unit preferences and relationships. Keep new operation names out of existing UIDs. Capture the actual rendered IDs from fixtures.

| Platform or scope | Existing identity to preserve | Source in HA/ |
|---|---|---|
| Device, per-battery and bank sensors | `{serial}_{sensor_key}`, `{serial}_{battery_key}_{sensor_key}`, `{serial}_battery_bank_{sensor_key}`. Parent serial may appear twice by design | `base_entity.py:550,811,900` |
| Inverter numbers and times | `{serial.lower()}_{entity_key}`. Time key `{spec.key}_{start_or_end}_time_{window}`, one-based. E.g. `synth00001_ac_charge_start_time_1` | `base_entity.py:1061–1063`, `number.py:317ff`, `time.py:382–385` |
| Switches and selects | **Original case** `{serial}_{entity_key}`, e.g. `SYNTH00001_operating_mode`, `{serial}_pv_input_mode` and each battery select suffix. Keep both even when physically linked | `utils.py:1142–1158`, `base_entity.py:1568`, `select.py:185,349,806,985` |
| Station, binary and update | `station_{plant_id}_{sensor_key}`, `station_{plant_id}_dst`, `{serial}_off_grid`, `{serial}_{spec.key}_schedule_active`, `{serial}_firmware_update` | `sensor.py:1482`, `switch.py:1592`, `binary_sensor.py:218,281`, `update.py:77` |
| Buttons | Device, battery, station and parallel `..._refresh_data` including legacy `parallel_group_refresh_data`. `{serial}_clear_{spec.key}_schedule` | `button.py:268–272,385,458,528` |
| GridBOSS smart port | `{serial}_smart_port{n}_{suffix}`, including mode. Device identifier `{serial}_smart_port_{n}` has an extra underscore | `smart_port_devices.py:105–107`, `coordinator_mappings.py:960–962`, `select.py:806` |
| Device registry | `(DOMAIN, serial)`, `station_{plant_id}`, `parallel_group_{name.lower()}` or existing local group key, `battery_key`, `{serial}_battery_bank`, port identifiers. Preserve `via_device` and device-owner sets | `utils.py:1120ff`, `coordinator_mixins.py:4763,4804,4861,4896,4913` |
| Dedicated battery bus | `battery_bus_{entry_id}_unit_{unit}` and `{that_identity}_{description.key}` | `battery_bus.py:314–315` |

**Handle older leftovers without destructive sweeps.** `HA/control_discovery.py:71–168 _migrate_model_prefixed_unique_ids` handles number/time model prefixes and can remove duplicates. `HA/__init__.py:702–1212,1495–1645` includes numeric battery deletion, `power_output`→`output_power`, parallel migration, deprecated suffix deletion, family cleanup including late resolution, and port adoption. Neither static first refresh nor a new capability mask is sufficient cause to delete a row.

- For 3.6.x current IDs use an identity adapter with **zero renames**. Match old versions only by exact platform, owner, physical identity and documented suffix. Where an unambiguous obsolete key must change, use registry `async_update_entity(..., new_unique_id=...)` before loading, preserving `entity_id` and registry UUID. Prefer an existing canonical row. For a one-to-one device identifier update use `async_update_device` on the existing UUID. Do not mutate a live entity out from underneath its object.
- For duplicate identities, foreign ownership, many-to-one merges, competing histories, group ambiguity or delayed evidence, defer only the contested registration. Preserve both records, disable dangerous actions, expose a Repair with affected IDs, never auto-delete or create `_2` duplicates. Keep ambiguous legacy mappings until the next authoritative poll or safe reload. Retire the recurring purge listener. Preserve the useful unique-member checks in `_migrate_parallel_group_registry_entries` and per-port migration safeguards.
- Reuse the existing family-specific HA suffix when the internal logical operation changes target, e.g. hybrid `ac_charge_soc_limit` vs XP `ac_charge_end_battery_soc`. Preserve service names, schema, select option strings where semantically valid, units and time formats. Provide explicit validation errors and a repair mapping for corrected dangerous choices. Never bind an old automation to a different electrical action.

### 7.4 Recorder, LTS, rollback and shim retirement

1. **Preserve both identity systems.** Entity-backed recorder and statistics follow the existing `entity_id`, including renamed ones. Preserve device class, state class, unit dimension and native units, counter basis, source, rounding, reset/day boundary and Energy Dashboard references. `HA/services.py:339ff` uses entity IDs in `reconcile_history`. `HA/history_import.py:262,447ff` uses external `{DOMAIN}:plant_{plant_slug}_{spec.key}`. Preserve slug algorithm, source, metadata, markers, timezone and any pending migration state. Never run its clear/rebuild branches at 767/872 on upgrade. No recorder SQL surgery, import, purge or reset.
2. **Restore before publishing.** Retain `HA/base_entity.py:_guard_total_increasing` (318), `_EG4RestoredSensor` (452), `HA/consumption_continuity.py:restored_continuity`, `next_continuity`, `eg4_consumption_continuity` and existing PV-string lifetime and clock stores keyed by `entry_id`. Verify small dips, true resets, missing blocks, source switches and DST boundaries. No synthetic zero, double addition or recovered total published as a brand-new series.
3. **Handle real incompatibility honestly.** If the canonical unit changes but the dimension and semantics match, convert at the HA adapter to the old unit. For a different physical quantity (possible H66 percent vs kW, or a repurposed input), keep the old registry row and historical series, stop publishing misleading states and create a distinct explicit replacement when established. Give affected users a Repair listing entities and safe automation changes. No migration can promise continued operation of commands that targeted the wrong electrical function. Zero breakage means no avoidable loss, no silent retargeting and an auditable exception list.
4. **Never remove to upgrade.** `HA/__init__.py:1766–1836 async_remove_entry` calls `recorder.purge_entities` with `keep_days=0` when available, removes registry ownership and deletes PV and clock stores. This is an explicit deletion path with history risk. Its comments do not establish what every recorder backend does to LTS. Use in-place updates, unload/reload and restart. Keep explicit user deletion separate and consider a future opt-in destructive purge.
5. **Recovery.** Publish the supported Core range and exact previous integration/wheel pair. Before rollout test a restorable HA backup including config entries, registries, restore states, custom stores and recorder (separate snapshot for external DB). A schema/pin mismatch, unexpected registry delta, duplicate commands or counter discontinuity halts promotion. On a recoverable failure keep old readable data, discard pending writes, resume idempotent reconciliation on next setup. For rollback restore the previous integration and dependency together, restart and verify the unchanged entry IDs. Where incompatible store changes or damage occurred, restore the consistent backup set. A database restore can lose post-backup data and cannot undo hardware actions. No automatic hardware rollback.
6. **Retire in order.** First move legacy storage parsing behind the single normalizer. Remove flat-transport and single-device fallbacks (`HA/coordinator.py:319–360,591–635` and `coordinator_local.py:3726ff`) after flat hybrid, legacy local and downgrade fixtures pass. Then remove per-platform exceptions, stale version tests (e.g. `number.py:2071`), raw/name fallback calls, H68-only branching, duplicate scales, family maps and runtime cleanup sweeps **after** semantic and safety equivalents pass. Keep essential migration readers for skipped releases and stable ID aliases. Deprecate obsolete Python names in the bridge, remove unsafe write entry points at the major boundary and document replacements. No permanently active dual writer.

## 8. Battery population and association

**Keep one HA domain for 4.0.** Support a station/inverter entry with BMS telemetry and the existing optional dedicated `battery_bus` entry. A separately installable integration makes ownership, inventory and history migration harder before the association model is settled. Keep protocol adapters modular so a future standalone provider can share the same identity contract.

- **Population** answers which batteries have actually been observed. Track serial, source, parent, slot/unit, timestamp, discovery completeness, health, carried-forward age and a stable internal inventory ID. Neither the four visible B slots nor the latest round-robin page represents an installation count. Distinguish absent rows (`BatteryData.is_absent` / `HA/utils.py:battery_row_is_absent`), degraded telemetry, slow rotation and a successful complete negative observation. Never count both a bank aggregate and its modules as separate production.
- **Association** links observations to a physical battery and bank over time. Prefer unique durable BMS serial and consistent parent/topology. A placeholder, a slot, a bridge unit number, a matching SOC or one disappearance cannot establish identity across sources. Explicitly model shared packs, competing parents, confidence and user-confirmed links. Deduplicate readings by source/freshness per quantity and avoid two pollers fighting for one endpoint. A direct bus may be valuable even without an inverter.
- **Protect published identity.** `HA/utils.py:964–1082` gives `{inv}-NN` placeholders or `{inv}-{serial}` and prefers the existing cloud batteryKey, with a divergence warning. Preserve these HA keys via aliases when associations change. `coordinator.py:2101ff` guards active keys. `battery_migration.py:44,94,175,220` can rename a sole match in place, defer live rows and backfill customizations, but also remove a duplicate. Use the non-destructive collision policy above. `battery_moves.py:24,40–79,118ff` requires five good observations and a Repair. Never automatically merge histories on a move.
- **Removal is a distinct operation.** Keep `device_removal.py:118–119,180,245–307,336,406ff` completeness and parent checks, 15-minute device and six-hour battery absence windows (`coordinator_mixins.py:484`), and explicit device removal. Carried data and failed reads do not advance proof of absence. Dedicated bridge setup in `_config_flow/battery.py` requires distinct explicit units and endpoint reservation. If ownership is later split, require an intentional handover, tested registry/statistic continuity and a single active bus owner before enabling the new provider.

## 9. Verification, priorities and phased delivery

### 9.1 Regression and acceptance matrix

Start from `E/tests/product_baseline_harness.py`, `E/tests/test_product_baseline.py`, `P/tests/unit/regression/`, `P/tests/unit/test_register_contract.py`, `test_register_names.py` and recorded schedule tests. Freeze the 3.6.x × 0.12.0 behavior with both happy and rejected requests. Simulated fixtures establish compatibility, never a hardware grade. Add redacted issue fixtures with provenance and an explicitly reviewed expected-difference file. Capture **intended operation, actual wire request, call count, route, decoded value, freshness and resulting state**. A helper returning True alone is insufficient.

| Test group | Required passing cases |
|---|---|
| Identity and discovery | Split `E/tests/test_control_families.py:280,286` expectations into known kind/unknown family, unknown kind, and old hint without live evidence. Extend `test_issue_767_h19_identity.py`, `test_released_family_discovery.py`, `test_model_write_safety.py` and `test_control_discovery.py`. Exact #767 tuple recovers supported settings. Near-miss and timeout do not identify it. #760 H168 works, H67/H161 stays scoped. #612 code 20 persists. Type 44 FAAB and EAAB differ. Changing labels grants nothing |
| Positive route coverage | Replace blanket negative assertions in `test_offgrid_write_routing.py` and `test_issue_766_h68_local_write.py` with parameterized positive and negative cases. CEAA RTU H68–73, H152–157, H101/102, H158/159 and bounded H168 pass without cloud. Test pure LOCAL, LOCAL+HTTP, HTTP, TCP, RTU and dongle under their supported capabilities. Include neighboring safe writes on every guard test |
| Kind and field isolation | Extend `test_wrong_device_write.py` and `test_pv_input_mode_verified_write.py`. Cross-kind H20 and H224–280 conflicts, unknown endpoint, stale serial, changed firmware during await, absent H233, H112 unchanged and in batch, H110 b8 and placeholders send **zero** packets via every public path. H110 b14 and unrelated schedules still work |
| Codec and scope | Compile every profile and representative missing discriminators. Check all 53+16 dispositions, collision rejection, exact masks, H120 enum 0–5 preserves siblings and rejects 6/7 on CEAA, inverted RSD, H176 vs H177, sentinel 101/255, signed samples, H66 ambiguity, I123 and missing I171–173. Round-trip all 1,440 times, invalid hour/minute, midnight and overnight. Check portal/local alias collision and peak `_37–44` |
| Bounds and effects | Every #473 setter and alias at min, max, adjacent invalid ticks, unsafe relation, float, invalid bool and overflow, local and portal. #474 getter/property/setter parity including missing status. Linked vs independent H179. Preference updates cause no CCAA start. b7 inert XP remains suppressed. #893 storage separate from power confirmation |
| Concurrency and failures | `test_coordinator_write_helpers.py` and `test_battery_control_mode.py` plus fake transports. Concurrent bit edits and schedule clear, changed owner during lease, NAK, false result, lost ACK, wrong echo, cancellation, partial split write, timeout after dispatch, cloud lag, stale seed and firmware reversion. Exactly one attempt where required, no unintended second route, no leaked lease or false success |
| Upgrade fixtures | Load populated 3.6.x snapshots plus v1, v2, 3.1, 3.2, future major, flat hybrid, mixed local buses, cloud-only, battery bus, conflicting accounts, duplicate UIDs, disabled and renamed entities, custom labels, multiple plants, parallel groups and ports. Include `test_parallel_group_registry_migration.py`. Upgrade twice, crash between updates, restart offline then reconnect, reconfigure and switch modes, downgrade to 3.6.x, upgrade again |
| Recorder and batteries | Seed a real test recorder with user-renamed sensor, hourly LTS rows, external imports, consumption continuity and a counter reset. Compare metadata, entity IDs, registry UUIDs, pre-upgrade rows and next sums after restart. Simulate rotation, >4 batteries, zero/partial records, placeholders, moving/shared pack and dedicated-bus overlap. No fabricated zeros, new duplicate series, purge or unrequested removal |

### 9.2 Phases and exit criteria

| Phase | Work and explicit exit |
|---|---|
| 0 · Baseline and immediate hazards | Freeze current pin, platform/route/ID snapshots, fixture evidence and call-path inventory. Correct instruction precedence. Address H112 and cross-kind paths first. Exit when every production control has a disposition and every known hazard has a negative test |
| 1 · Library schema and shadow reads | Compile common H/I definitions, kind-separated GB/B blocks, schedules, aliases and overlays. Reconcile #484 and record #463 conflicts. Dual-decode the **same captured input** offline with zero extra polls. Exit on reproducible generation and zero unexplained decode, availability or identity differences |
| 2 · Operation planner | Add bounded validators, one execution path, result semantics, freshness, locks and route policy. Compare legacy and planned requests without shadow sending. Deliver #473/#474 and XP schedule/number paths, #767 identity and #760 H168. Exit on positive coverage and no accessible bypasses, including direct SDK |
| 3 · HA adoption and migration | Pin candidate wheel, consume profiles in polls, entity descriptors, options, actions and services. Stage the additive entry migration, safe registry and history handling, battery association and redacted diagnostics. Exit on automated upgrade/rollback/re-upgrade with no unexpected registry, recorder or command delta |
| 4 · Beta cohorts | Exercise representative HYBRID, local-only RTU/dongle/TCP, cloud-only, CEAA, CCAA, CHAA, AAAA, code 20/44, GridBOSS, parallel and dedicated battery users. Seek owner validation on unresolved disputed operations only by consent. Compare request volume, availability, rejections and ambiguous outcomes. Never auto-probe writes. Resolve every unexplained regression before stable |
| 5 · Stable and removal | Publish final library wheel first, run contract tests against the installed artifact, then pin and publish integration with release notes, explicit exceptions and rollback instructions. Remove redundant runtime shims after parity. Retain legacy readers and regression cases. Re-run the migration against the last shipped 3.6.x |

### 9.3 Release checklist

- [ ] One compiled inverter definition per field, separate GridBOSS schema, declarative overlays with provenance, deterministic validation and generated lookup/documentation views.
- [ ] Known inverter with unknown family retains ordinary operations. Unidentified or changed kind cannot write. Every exception states the exact target, reason, scope and release condition.
- [ ] Each shipped operation has a typed reversible codec or explicit command, bounded domain, supported routes, read plan, fresh target check and observable outcome. All #484 differences accounted for.
- [ ] No normal H112 path, no H110 b8 write, no CEAA H233 request, no speculative H20 high-byte or H66 conversion, no cross-kind writes, no silent ambiguous replay.
- [ ] Positive XP and SNA coverage alongside negative safety tests. #767 owner evidence and outstanding maintainer decision recorded. No per-customer register whitelist.
- [ ] Entry migration automatic for unambiguous installations, no device writes, no avoidable UID or registry changes, no deletion, no unrequested history mutation. Every unavoidable compatibility exception explicitly listed with recovery.
- [ ] Registry, LTS, service, source-quality, battery rotation, cold-start, offline recovery, endpoint ownership and rollback verified against released dependencies.
- [ ] Instructions, generated operation matrix, evidence ledger, issue resolutions and installed wheel agree about what is observed, what is inferred and what the product permits.

**Bottom line.** Spend the review effort on the relatively few places where settings change meaning, units, availability or consequence. Make the common case available by construction, and make every exception independently explainable and testable.
