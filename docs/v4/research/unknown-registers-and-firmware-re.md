# v4 research: unknown registers, local OTA and firmware reverse engineering

**Date:** 2027-01-01. **Baselines:** `eg4_web_monitor` `v4` at `6663874`, `pylxpweb` `v4` at `e1de50c`, and the validated firmware trace in `origin/research/register-map-live:docs/registers/live/FIRMWARE.md`.

**Status:** research only. No device was contacted, and no code, existing document or git state was changed.

## 1. Summary

1. **Full local control is mostly blocked by proof, not by missing addresses.** The cloud-only controls for AC Couple SOC, Smart Load and off-grid AC-charge end already have known addresses (H220/H221, H213-H217, H161). What is missing is one recorded test per family that shows the named setting moves that word and the inverter acts on it. 11 items are P0 (section 3).
2. **The OTA frame is no longer a mystery.** The "6-byte hash" in the 0x21 frame is a 4-byte image digest followed by a normal Modbus CRC-16. The "2-byte per-record check" in 0x22 is very likely the same per-frame CRC. The "page" fields are a length and a 32-bit flash address. The first point is proven from recorded frames. The others need one offline check against the two captures on server0.
3. **Local flashing is not ready.** Eight gates are still open (section 4.3). The hardest are image encryption, the commit step, and recovery when a transfer fails. A notify-only catalog has none of these risks.
4. **The Versions & Device Repository is feasible now.** A draft schema and resolver were tested on the recorded identity words of 15 units plus one made-up unit. All 15 resolved to exactly one model, and the made-up one stayed unknown.
5. **Two identity questions are answered.**
   - The version byte missing from local 6000XP strings is the **low byte of H9**, which the library discards.
   - On hybrid firmware, device type 44 is type 2092 with its ODM field at 0. That is why an 18kPV can report 44.
6. **Installed versions are shown wrongly today.** Without a cloud, the `update` entity reports the installed version as the latest. Users see "up to date" when nothing was checked.

### Recommended decisions

| Topic | Recommendation |
|---|---|
| Versions & Device Repository | **Go** for v4.0, metadata and notifications only |
| AC Couple SOC, Smart Load, H161 local control | **Go** after the section 6 checks, per family and firmware |
| Off-grid schedules and numbers | **Go** for firmware `ceaa-0709` once the #893 logs are archived. Other builds need their own record |
| Local firmware push | **No-go** for v4.0. Re-decide after gates G1 to G8 in section 4.3 |
| GridBOSS remote generator start (GB-H225) | **Never** as a guessed local write. It can start a generator |

## 2. Method and limits

- **Sources used:** `FIRMWARE_ACQUISITION.md`, `FIRMWARE_OTA_PROTOCOL.md`, the wiki firmware method, the three worked EPS and generator traces, the validated FAAB-27/CEAA/CCAA/IAAB trace, the pylxpweb register map (1,535 entries), issue #893, the public vendor release feed, and the public `lxp-bridge` source.
- **Not used:** the generated output in `docs/reference/firmware_re/` and `docs/reference/firmware/re/`. Both are refuted.
- **No firmware image or packet capture is in either repository or on this machine.** Statements about image contents come from the validated traces. New results here come from recorded bytes in the documents and from arithmetic on them.

### Checks run for this report

| Check | Result |
|---|---|
| Init-frame CRC on recorded 0x21 frames (18kPV and FlexBOSS21) | Pass on both: 0x2F97 and 0xEC52. Two wrong polynomials and the other byte order fail |
| Segment map + 64 KiB boundary + 768-byte limit → chunk list | Pass: 462 chunks, same size mix as the capture (455, 4, 1, 1, 1) |
| Repo extractor run on a synthetic capture built from the new frame layout | Pass: 462 chunks and 353,026 bytes, as documented |
| Capture checker, negative controls (corrupt frame, missing chunk, other subnet) | All three rejected |
| Portal metadata script against a fake portal | Pass |
| Version-byte rule on units with measured words and a portal string | Pass on two (`ccaa-1E1515`, `ceaa-000709`) |
| H19 field formula | Pass on all eight FAAB/EAAB units |
| Catalog schemas and resolver | Pass, including negative controls |
| Appendix A coverage against the register map | Pass: every flagged address is listed |

The init-frame check compares two frames from one inverter, so the unknown serial cancels out. It proves the polynomial, byte order and position. The start value 0xFFFF is assumed, as in every other frame.

## 3. Register catalog

### 3.1 How to read it

| Priority | Meaning |
|---|---|
| **P0** | Blocks local parity for a control or sensor that ships today, blocks the catalog, or covers a local write that ships without a record |
| **P1** | Blocks a wanted control on one family, or can show or write a wrong value |
| **P2** | Diagnostics, or unknown bits next to words we write |
| **P3** | Completeness only |

Families: **HYB** = EG4_HYBRID, **OFF** = EG4_OFFGRID, **LXP**, **GB** = GridBOSS. Grades in code style are the wiki's or the register map's own. An accepted write or a readback never proves meaning (#476).

Appendix A lists every flagged address (1,704 in five spaces). The tables below group those that need a decision.

### 3.2 Open registers by address space

#### Inverter Holding

| ID | Address | Bit/Width | Families affected | Current status/grade | v4 priority | Existing evidence | Exact RE question |
|---|---|---|---|---|---|---|---|
| H-01 | H220, H221 | word, 1 % | HYB, OFF, LXP | HYB: H220 `live-confirmed`, H221 `cloud-correlated`; OFF/LXP `vendor-documented`. **Cloud-only in the integration** | **P0** | Single-register portal reads name both words on an 18kPV and a FlexBOSS21 (FAAB-2727). The 6000XP table (p.35) and the Lux table (p.37) list the same addresses. `const/modbus.py:136` still calls them unpinned. | When the portal sets Start and End to two different values, do raw H220 and H221 alone change to those values? Does AC coupling then start and stop at them? What do End = 101 and End = 255 do? |
| H-02 | H213-H217 | 5 words: 0.1 V, 0.1 V, 1 %, 1 %, 0.1 kW | HYB, OFF, LXP | HYB `cloud-correlated`; OFF/LXP `vendor-documented`; H213/H214/H217 LCD-read on one 15KXP (#893). **Cloud-only** | **P0** | Portal single reads on FAAB-2727 gave five distinct raw values (540/480/90/60/5). #893 wrote H213, H214 and H217 by FC06 and read them on the LCD. | Same test as H-01 for Smart Load start/end SOC (H215/H216), start/end volts and PV power. Is H217 in 0.1 kW on every family? |
| H-03 | H179 b13 | 1 bit | HYB, OFF, LXP | Wiki: unknown (`asserted-unverified`). OFF: LCD-toggle on one 15KXP (#893, Tier B) | **P0** | The #893 LCD edit of Smart Load enable moved b13. The wiki only suspects b13. | On a hybrid, does the portal Smart Load switch (`FUNC_SMART_LOAD_ENABLE`) move b13 alone, and does the Smart Load output follow? |
| H-04 | H179 b11 | 1 bit | HYB, OFF, LXP | `lineage-inferred`; OFF: LCD-toggle on one 15KXP (#893). **Already written locally** | **P0** | `EG4ACCoupleSwitch` writes b11 locally today although the wiki marks local writability unresolved. #893 gives the first lockstep LCD record. | Does the portal AC Couple switch move b11 alone on FAAB-27, and does AC coupling start and stop? |
| H-05 | H21 b0/b9/b11; H110 b3/b4/b14; H179 b9/b10/b15 | bits | OFF | `lineage-inferred` off-grid. **Written locally without an off-grid record (#825)** | **P0** | #893 adds LCD lockstep for H21 b9, H110 b3 (not isolated), H110 b14 and H179 b15 on ceaa-0709. Nothing yet for H21 b0/b11, H110 b4, H179 b9/b10. On FAAB-27, b9 and b10 are always stored equal (`firmware-proven`). | For each bit on a 12000XP and a 6000XP: does one named LCD or portal toggle move that bit only, and what does the unit do? |
| H-06 | H161 (with H160) | word, 1 % | OFF; HYB inert | OFF `firmware-proven`: the writer takes 20-100 and requires H161 ≥ H160. HYB stays at 0. **Cloud-only** | **P0** | CEAA-05 and CCAA-15 traces show H161 is the active AC-charge stop. No live off-grid write is recorded. | Does a local write of H161 move the charge stop on a 12000XP and a 6000XP? What exception code comes back when H161 < H160? |
| H-07 | H68-H73, H76-H81, H84-H89, H152-H157 | packed hour/minute | OFF, LXP | HYB fine. OFF `vendor-documented`, H68 `owner-reported`. **All off-grid schedules are cloud-only except H68 on one exact unit** | **P0** | #893 wrote H68-H73 and H152-H157 on ceaa-0709 and read them on the LCD. Forced charge (H76-H81) and forced discharge (H84-H89) were not in that set. | Does each off-grid window written locally appear unchanged on the LCD and portal, and does charging start at the window edge? Repeat for the 6000XP. |
| H-08 | H100-H102, H105, H125, H158-H160, H169, H202, H227, H228 | words, 0.1 V / A / % | OFF, LXP | OFF `vendor-documented` or `inferred`. **Cloud-only off-grid numbers** | **P0** | #893 Tier A covers H100-H102, H158, H159, H169, H227, H228. H105, H125 and H202 remain open. The off-grid H160 writer takes 1-90 (`firmware-proven`). H101/H102 read 250 on hybrids against a documented maximum of 140 A. | Which values does the writer accept, and which consumer acts on each? Start with H105, H125 and H202, which have no off-grid evidence. |
| H-09 | H233 b0, H234; I210 | bit + word (min) | OFF (12000XP) | CEAA rejects H233 (`firmware-proven`). On a 6000XP the cloud start moves H234 alone (`hardware-toggle-proven`). **12000XP quick charge is cloud-only** | **P0** | A local H234 write on a ccaa-1E1515 unit moved battery power from -648 W to +4804 W. CEAA goes from H229 straight to H234, so H234 exists there. | On ceaa-0709, does the cloud Start Quick Charge action change H234 alone, and does writing 0 stop it? |
| H-10 | H9 low byte, H10 high byte | 2 of 4 version bytes | all | **Answered for `ccaa` and `ceaa`**: H9 low byte is the first component. The library still drops it | **P0** | 6000XP: H9 = 0x151E, H10 = 0x0115, portal `ccaa-1E1515` ([#745](https://github.com/joyfulhouse/eg4_web_monitor/pull/745#issuecomment-7748343721)). 12000XP: 0x0700, 0x0109, portal `ceaa-000709`. | What do H10 high (00 or 01) and H9 low on four-digit prefixes (00 or 03) mean? The 6000XP test fixture (0x1400, 0x0A0A for `140A0A`) breaks the rule: is it measured? |
| H-11 | H19 with H0-H1 | bit fields | all | H19 layout `firmware-proven` on FAAB-27; other families by arithmetic only | **P0** | FAAB-27 builds H19 as machine << 13, ODM << 9, plus low byte 0x2C or 0x0C from H1 bit 3. So type 44 is type 2092 with ODM = 0, and 2102 is 54 with ODM = 4. | Which H0-H1 rating codes exist per type code? Does ODM = 0 on a US 18kPV mean an unset factory field (#728)? |
| H-12 | H66 | word | OFF, LXP 3.6K | Unit disputed: percent or 0.1 kW (#817) | **P1** | CEAA and CCAA refuse more than 100. A 12000XP and an SNA PRO-EU read 100, and the PRO-EU portal shows 100. Hybrids are 0.1 kW. | What unit does the portal show next to this setting on a 12000XP, a 6000XP and an LXP 3.6K? |
| H-13 | H74, H82, H103 | words | OFF, LXP | Unit disputed: percent or 0.1 kW | **P1** | Hybrids 0.1 kW. An LXP-EU 12K has raw 120 for portal 12. An LXP 3.6K reads 100, which fits percent (#767). Off-grid untested. | Same test as H-12 for forced-charge, forced-discharge and export power. |
| H-14 | H67 | word, 1 % | OFF, LXP | Inactive on CEAA/CCAA (`firmware-proven`), no write handler | **P1** | Off-grid uses H161. An SNA PRO-EU reads the same value in H67 and H161. | Is H67 active on LXP-LB-EU FAAB-2525, and is H160 < H67 enforced there (#668)? |
| H-15 | H160 on type 44 and LXP | word, 1 % | LXP; 18kPV reporting type 44 | `portal-correlated`, write untested (#859) | **P1** | A local read of 88 matched the owner's portal page. CEAA/CCAA reject 0 and ≥ 91. | Does one portal change of AC Charge Start SOC move H160 on this unit, and which limits apply? |
| H-16 | H222, H223, H254 | 0.1 V | HYB, OFF, LXP | HYB `cloud-correlated`; OFF LCD-read on one 15KXP (#893) | **P1** | Portal single reads bind the names (raw 595 in H222, 800 in H223). #893 wrote all three. | Do AC-couple start/end volts and the hysteresis take effect only when H179 b9/b10 select voltage control? |
| H-17 | H20 | low byte enum, high byte unknown | OFF, LXP | Map status `unresolved` | **P1** | Off-grid meanings differ: 0 = DC source, 3 = same for two MPPTs, 4 seen in #893. One LXP-LB-BR (EAAB-2A2B) returns high byte 0x02 (#798). FAAB, CEAA and CCAA always return high byte 0. | What is the high byte on EAAB, and must a local write preserve it? Needs an EAAB image or a second unit. |
| H-18 | H120 | b1-3, b4, b5-6, b7 | all | Compound word; HYB `cloud-correlated`, OFF/LXP `vendor-documented` | **P1** | #893 gives off-grid enum 0-5 in b1-3, discharge control in b4 and generator charge type in b7. Enum 5 explains raw 154 on an SNA PRO-EU. | Does the same b1-3 enum hold on hybrids? Any writer must use read-modify-write on the field. |
| H-19 | H176, H177 | words | all | Unit differs by model | **P1** | H176: 0.1 kW on hybrids, LXP and #893; 65535 may mean no limit. H177: 0.1 kW on hybrids/LXP, watts on off-grid (7370, 15000). | Which model/firmware switch selects the H177 unit, and is 65535 in H176 the no-limit value? |
| H-20 | H12-H14 | packed clock | all | Clock words known; **no local DST register known** | **P1** | #893: FC06 writes of H13 and H14 were accepted on ceaa-0709. The portal DST switch is a station setting. Clock discipline is the current plan (#728). | When the portal DST switch is changed, does any holding register change, or does the portal only rewrite H12-H14? How often does the portal rewrite the clock? |
| H-21 | H275-H280, H337-H352, H370-H375 | 28 words | HYB (new firmware) | `cloud-correlated`, every raw value seen was 0 | **P1** | Portal names bind per-period power, SOC and volt limits plus three Smart Load windows. FAAB-2A2B release notes announce exactly these features. | On FAAB-2A2B, which of these take nonzero values, at what scale, and does older firmware ignore or reject a write? |
| H-22 | H261 and the charge-resume partner | word(s) | HYB, LXP | `inferred` (Lux table only) | **P1** | FAAB-2A2B adds Charge/Discharge Resume SOC and voltage. H261 is listed as discharge recovery. No charge-resume address is known. | Where are the charge-resume values stored? Check unmapped H262, H263 and H265-H267 first. |
| H-23 | H500-H723 | 4 × 56 words | HYB; OFF, LXP inferred | Block `vendor-documented` on HYB; 601/603/606 `unresolved` | **P1** | FAAB-27 treats H556-H611 as the weekly forced-charge block. Writes need eight-register FC16 blocks on the dongle route; the RS485 writer has no handler. On ceaa-0709, H606 is a stand-alone buzzer setting (#893), so the block cannot be assumed off-grid. | Does CEAA or CCAA implement any weekly block? If not, mark it absent off-grid. What are H601 and H603 off-grid? |
| H-24 | H22 | 0.1 V | OFF | No write handler in CEAA-05 and CCAA-15 (`firmware-proven`) | **P2** | A 12000XP reads raw 65 (6.5 V), far below the documented 90-500 V. | Which register holds the real PV start voltage off-grid, or is it fixed? |
| H-25 | H110 b2, b5, b6, b8-b13 | bits | all | Unknown; older labels for b5, b6, b8 and b9 are refuted | **P2** | Vendor table names, unverified: b5-6 CT ratio, b8-9 PVCT type, b11 working mode, b12-13 PVCT ratio. #893 confirms b0, b7, b14 and b15 off-grid. | Which single portal setting moves each bit? |
| H-26 | H179 b0-b2, b4-b6, b8, b12, b14 | bits | all | Unknown in the wiki | **P2** | #893 on ceaa-0709: b12 = PV arc detection, b14 = RSD (1 = disabled). Both are safety functions. | Same bits on hybrids? Do not offer b12 or b14 as ordinary switches. |
| H-27 | H226 | bits | all | HYB `cloud-correlated`, OFF `vendor-documented`, LXP `inferred` | **P2** | AC-couple-on-EPS-port and dark-start bits. FAAB-27 clears b10-b12 on some ODM types. #893 (Tier C): b4 N-PE bond. | Full bit list per family. N-PE bonding is safety-critical: read only. |
| H-28 | H233 b2-b11, b13-b15 | bits | HYB, LXP; OFF absent or partial | Unknown | **P2** | CEAA rejects H233. CCAA passes only b1-b2 to the DSP. | Which portal settings move each bit on FAAB-27? |
| H-29 | H237, H256-H259 | 0.1 min; packed times | all | HYB `cloud-correlated`; OFF confirmed by LCD on one 15KXP (#893) | **P2** | Generator cool-down and start windows. ccaa-1C1212 notes add a 20-minute generator quick start with no known address. | Where is generator quick start, and is it a one-shot command? Treat as hazardous. |
| H-30 | H115, H134 (H135, H136, H193) | 0.001 or 0.01 Hz | all | Scale differs by model; no write handler off-grid for H115/H134-H136 | **P2** | Hybrids, LXP-EU 12K and LXP-LB 10K: 0.001 Hz. SNA PRO-EU: 0.01 Hz. 12000XP reads 0. | Is the scale selected by grid code, model or firmware? Grid-protection values: read only. |
| H-31 | H116-H118, H119 | words | OFF mainly | H116-H118 have no off-grid write handler; H117 has no cloud name | **P2** | #893 wrote and LCD-read H119 (CT power offset). | Do H116/H117 act on any shipped off-grid firmware? |
| H-32 | H59-H62 | 4 words | all | Library and portal names disagree | **P2** | Hybrids read 100 and 1000, which fits power percent and power factor, not the library's mode/PV names. | Which consumer does each word feed in FAAB-27? Then rename in the library. |
| H-33 | H206-H212, H218, H219, H231, H232 | words | all | H207 `live-confirmed`; the time windows `inferred` | **P2** | Names for the peak-shaving windows come from tables only on hybrids. H231 has a reset-record name that does not explain its use. | Does the portal peak-shaving page move H209-H212 as packed times, and what is H231? |
| H-34 | H0 b8-9; H99, H147, H204 | bits + words | OFF | #893 Tier C: battery type 0 none, 1 lead-acid, 2 lithium | **P2** | Changing battery type also moved H99, H120, H147 and H204. | Full list of side effects. Never offer battery type as a simple select. |
| H-35 | H112 | word | all | HYB `live-confirmed`; off-grid LCD lockstep (#893) | **P2** | **Every write restarts the inverter**, even with the same value (#893). | None needed for v4. Keep on the never-write list. |
| H-36 | H11 | bits | all | Sources disagree: reboot at b5 (6000XP table) or b7 (18kPV and Lux) | **P2** | Vendor tables only. | Settle by static trace only. Never probe live. |
| H-37 | H90, H91, H146, H229 (HYB), H230 | words | all | Names bound; library names for H90/H91 differ | **P2** | #893: H90 accepts 240/230/220/208/127/200; H91 50/60; H146 0 = APL, 1 = UPS. H229 is offline timeout on HYB and absent off-grid. | Confirm the H146 enum on hybrids. Fix the library names of H90/H91. |
| H-38 | H178, H246, H247 | byte pairs | all | HYB `cloud-correlated`; OFF LCD-confirmed for four fans (#893) | **P3** | Byte = 2 × speed + slope flag (#893). | Is fan 3 (H246 low byte) present on any XP? |
| H-39 | H26-H62 grid-code limits; H101/H102 range | words | all | Mixed; many graded from one value | **P3** | The library also overlays LSP schedule bits on H26 and others. | No v4 write planned. Read-only diagnostics at most. |
| H-40 | H16, H260, H264, H268-H274, H319, H335, H336, H353, H376 | words | HYB | `cloud-correlated`, mostly zero | **P3** | Portal names exist: off-grid windows (H269-H274), export lock power, meter port reuse and others. | Promote only when a control is requested. H269-H274 (off-grid periods) is the most useful. |
| H-41 | All unmapped holding words (appendix flag U) | 331 HYB / 378 OFF / 367 LXP words | all | No name in any source | **P3** | A portal range read returned no name for them. | Does the FC03 builder store a config field, a constant or nothing? Name only words with a consumer. |
| H-42 | H248-H250, H252 | words | OFF | `inferred` (Lux table), comparison open | **P3** | Watt-node CT ratings and busbar current. | Do they exist on CEAA or CCAA at all? |

#### Inverter Input

| ID | Address | Bit/Width | Families affected | Current status/grade | v4 priority | Existing evidence | Exact RE question |
|---|---|---|---|---|---|---|---|
| I-01 | I17, I27, I121-I123 | words, W/V/Hz | OFF | Generator power off-grid **unknown**; I123 is a seconds counter on ceaa-0709 (`firmware-proven`) | **P1** | I17 and I27 are only candidates. HYB I123 is generator power. | With a generator running, which I-word tracks the LCD generator power on a 12000XP and a 6000XP? |
| I-02 | I124-I126 | status bits | OFF; HYB/LXP are energy | Map `unresolved` off-grid | **P1** | Status words on ceaa-0709, not generator energy. | Which state moves each bit? Suppress generator-energy entities off-grid until answered. |
| I-03 | I153 | word, W | all | Name known; sign unknown | **P1** | Traced on ceaa-0709. Reverse flow not observed. | Is I153 signed when power flows from the AC-couple port outward? |
| I-04 | I171-I173 | 3 words | OFF | Absent on ceaa-0709 (`firmware-proven`), reads 0 (#818) | **P1** | A 12000XP shows 5259.4 kWh in the portal and 0 locally. | Which local word or sum gives the portal value? If none, mark the sensor unavailable, not 0. |
| I-05 | I81, I82, I98 | 0.1 A or 0.01 A | OFF, LXP | HYB 0.1 A; OFF fits 0.1 A on one unit (#659); LXP untested | **P1** | Vendor table says 0.01 A. | On an LXP, compare I81 with the BMS limit shown on the portal. |
| I-06 | I210 | word, s | OFF, LXP | HYB `cloud-correlated`; unit disputed (#824) | **P1** | The seconds annotation conflicts with other source material. | During a known quick-charge session, how fast does I210 fall against wall time? |
| I-07 | I170, I232 and the XP power split | words, W | OFF | I170 `firmware-proven` on one image; smart-load and grid-load power on XP are **cloud-only** | **P1** | The cloud supplies separate smart-load and grid-load power, and an EPS-power subset (#335). | Which local words equal `smartLoadPower`, `gridLoadPower` and the EPS subset on ceaa-0709? |
| I-08 | I13, I14, I21, I22 | words | all | Map `unresolved`; not a phase voltage on the tested units | **P2** | I21/I22 are composite words on ceaa-0709. | Which DSP words feed them on FAAB-27? Keep the entities suppressed. |
| I-09 | I127-I138 | words | HYB, OFF | I131/I132 `unresolved`; per-leg values `inferred` | **P2** | The trace shows I131 directional DSP power and I132 an event counter, not apparent power. #852 covers legs on type 44. | Which units supply true per-leg EPS values, and what do I131/I132 measure? |
| I-10 | I188-I195 | words | OFF, HYB | Mixed; I188/I189 absent on ceaa-0709 | **P2** | A 12000XP reads leg voltages in I193/I194; the 6000XP table calls I193 a power factor. | Does the 6000XP image store leg voltage or power factor in I193? |
| I-11 | I60-I63 | 2 × 32 bits | all | Location known, bit names `lineage-inferred` | **P2** | No controlled observation of single bits. | Match portal event-log codes to raw bits when a fault occurs naturally. Never provoke one. |
| I-12 | I72-I75, I154, I161, I162, I169 | words | HYB | Library says PV/battery current; tables say grid auto-test | **P2** | No live read separates the two. | Does I72 follow PV1 current in daylight? One paired read settles it. |
| I-13 | I64-I70 | words | OFF, LXP | Units not tested on these families; reset rule of I69-I70 unknown | **P3** | HYB 1 °C and 1 s. | Does I69-I70 reset on ARM restart or only on power loss? |
| I-14 | I76, I78, I79, I155-I160, I163-I168, I179, I211-I213, I233-I499 | 286 words | all | No name in any source | **P3** | Same gap in all three families. | Does the FC04 image fill them, and from which source? Start with I233-I260, next to known words. |

#### Battery Input

| ID | Address | Bit/Width | Families affected | Current status/grade | v4 priority | Existing evidence | Exact RE question |
|---|---|---|---|---|---|---|---|
| B-01 | Pack offsets +0, +4, +5, +16 to +24 (I5002 onward) | 30-word block per pack | all | +0, +4, +5, +16, +17 `inferred`; OFF/LXP all `inferred` | **P2** | HYB voltage, current, cycles and cell values are `live-confirmed`. | What is the header word? Are +4/+5 discharge limit and cutoff? Compare with the portal battery page. |
| B-02 | I5002-I5121 slot rotation | 4 slots | all | More than four packs: rotation observed, rules unknown | **P1** | Packs beyond slot 4 are **cloud-only** in practice. Each slot carries its serial. | How long does a full rotation take, what triggers it, and can a read request a given pack? |
| B-03 | I5000, I5001 and gaps I5027-I5031, I5057-I5061, I5087-I5091, I5117-I5121 | 22 words | all | No name | **P2** | Might hold pack count or a rotation index. | Does any of these words change when the packs rotate? |

#### GridBOSS Holding

| ID | Address | Bit/Width | Families affected | Current status/grade | v4 priority | Existing evidence | Exact RE question |
|---|---|---|---|---|---|---|---|
| GH-01 | GB-H225 | word | GridBOSS | Name `cloud-correlated`; request unknown. **Cloud-only, no control** | **P1** | This is Remote Turn On/Off. Writing it can start a generator. pylxpweb deliberately has no setter. | Which portal request does the button send: `remoteSet/write` with the H225 name, or `midbox/genQuickStart` and `genStop`? |
| GH-02 | GB-H224 | word | GridBOSS | Name `cloud-correlated`, raw 0 seen. **Cloud-only** | **P1** | This is Generator SOC/Vbat Enable, **not** remote on/off. | Is it 0/1 or a SOC/voltage selector, and does it start a generator only when the grid is down? |
| GH-03 | GB-H194-H198, GB-H226-H228 | words | GridBOSS | `cloud-correlated` or `inferred`; scale from one reporter (#705). **Cloud-only** | **P1** | pylxpweb has cloud setters for H194-H197 and H228 that the integration does not use. H227 reads 120, unit unknown. | Do local reads follow portal changes 1:1 (×10 for volts)? Is H227 in seconds? |
| GH-04 | GB-H229 | bits | GridBOSS | `cloud-correlated` | **P1** | Smart-port mode and enable bits are separate; changing mode to Unused may leave or clear an enable (#629, #729). | After each mode change, which enable bits does the firmware itself clear? |
| GH-05 | GB-H230-H252 and the start/end SOC and volt pairs | words | GridBOSS | `cloud-correlated`; which regime applies is unknown (#670) | **P1** | The portal greys out voltage fields while the inverter reports voltage control. | Does GridBOSS use SOC or voltage thresholds, and which word selects it? |
| GH-06 | GB-H318, GB-H321 | words | GridBOSS | Map `unresolved`, nonzero, unnamed | **P2** | GB-H321 reads 240, the same as GB-H2099 (busbar PCS rating). FAAB-2A2B notes mention saving that rating across restarts. | Is GB-H321 the saved busbar rating? What is GB-H318? |
| GH-07 | GB-H319, H335, H353, H376; GB-H2032-H2104 | words | GridBOSS | `inferred` or `cloud-correlated` | **P3** | GB-H2032-H2098 mirrors GB-H253-H319. | What are GB-H2101 to GB-H2103? Exclude the mirror from scans. |
| GH-08 | Unmapped GB-H words (flag U) and words inherited from the inverter map | 101 unmapped + inherited | GridBOSS | `inferred`: same value as the inverter default | **P3** | Portal returns no applicable name. | None unless a GridBOSS control needs one. Never write an inherited word. |

#### GridBOSS Input

| ID | Address | Bit/Width | Families affected | Current status/grade | v4 priority | Existing evidence | Exact RE question |
|---|---|---|---|---|---|---|---|
| GI-01 | GB-I50, I51, I84-I87 | 0.1 kWh; 2 × u32 | GridBOSS | `asserted-unverified` (#658). **Generator energy is cloud-only** | **P1** | Cloud has `eGenTodayL1/L2` and `eGenTotalL1/L2`. The positions fit the energy layout around them. | After a generator run, do GB-I50/I51 rise and match the cloud values, and do GB-I84-I87 hold the totals low word first? |
| GI-02 | GB-I0, I120-I127, I131-I133 | 12 words | GridBOSS | No name | **P2** | Next to status and frequency words. | Do any of them change with grid loss, generator start or smart-port mode? |

### 3.3 Cloud-only controls

| Control | Local register | What is missing | Row |
|---|---|---|---|
| AC Couple Start/End SOC | H220, H221 | One recorded change per family | H-01 |
| Smart Load start/end SOC, start/end volts, PV power | H213-H217 | Same | H-02 |
| Smart Load enable | H179 b13 | Hybrid toggle record | H-03 |
| Off-grid AC-charge end SOC | H161 | Live write and observed stop | H-06 |
| All off-grid schedules, except H68 on one exact unit | H68-H89, H152-H157 | 6000XP record; forced charge and discharge on any unit | H-07 |
| Off-grid power, current, voltage and SOC numbers | H66, H74, H100-H102, H105, H125, H158-H160, H169, H202, H227, H228 | Units for H66 and H74; evidence for H105, H125, H202 | H-08, H-12, H-13 |
| Quick charge on 12000XP | H234 alone (candidate) | Cloud-start diff on ceaa firmware | H-09 |
| AC-charge start SOC on an 18kPV that reports type 44 | H160 | Write test | H-15 |
| Clear-schedule buttons | Same schedule words | Nothing new; follows H-07 | H-07 |
| GridBOSS Remote Turn On/Off | **GB-H225** | The portal request. Hazardous | GH-01 |
| GridBOSS Generator SOC/Vbat Enable | **GB-H224** | Meaning of the values | GH-02 |
| GridBOSS generator charge volts, SOC, current and timers | GB-H194-H198, H226-H228 | Local scale; the integration has no control in any mode | GH-03 |
| Daylight saving switch | None known | See section 3.5 | H-20 |
| Firmware install | OTA frames | Section 4 | - |

The request paired "Remote Turn On/Off" with H224/H225. Only **H225** is remote on/off. **H224** is the SOC/Vbat enable.

### 3.4 Cloud-only sensors

| Sensor | Candidate | What is missing | Row |
|---|---|---|---|
| GridBOSS generator energy, today and total, per leg | GB-I50, I51, I84-I87 | One generator run with cloud values beside it | GI-01 |
| Generator power on XP | I17 or I27 | One generator run | I-01 |
| Smart-load and grid-load power on XP | None | Paired read | I-07 |
| EPS load power subset | None | Paired read (#335) | I-07 |
| Load energy on `ceaa-0709` | None: I171-I173 are absent | A replacement word or sum (#818) | I-04 |
| Batteries beyond four packs | Rotating slots | Rotation rule | B-02 |
| Last portal event | I60-I63 hold live fault bits only | Bit names; the history has no local source | I-11 |
| Station, connection and login state | None | Cloud-only by nature | - |

### 3.5 Clock and daylight saving

- H12-H14 hold the inverter clock. No local daylight-saving register is known.
- The portal's DST switch belongs to the station. Whether the portal also changes a register is untested.
- In #893, writes to H13 and H14 were accepted on `ceaa-0709`.
- For v4, keep clock discipline: Home Assistant computes local time and corrects H12-H14. One test is open: note H12-H14 before and after the owner changes the portal DST switch, and watch for 24 hours whether the portal rewrites them. If both write, they will fight.

### 3.6 What issue #893 adds

[#893](https://github.com/joyfulhouse/eg4_web_monitor/issues/893) reports 60 rows on one 15 kW 12000XP with `ceaa-0709`.

| Tier | Method | Registers | Suggested grade |
|---|---|---:|---|
| A | Modbus write, then read on the LCD, then restore | 38 | `asserted-unverified`, as in the #766 precedent |
| B | LCD change, then register diff, then restore | 18 | `hardware-toggle-proven` on that unit, **after** the raw logs are archived |
| C | Diff with side effects or partial isolation | 2 | `asserted-unverified` |

- 23 of 23 bit, time and enum calculations in the issue are consistent.
- The logs, register dumps and photos are not attached. Ask for them before any grade changes.
- The issue shows what is stored and displayed, not that charging or a load followed.
- It does not cover H66, H105, H117, H160, H161, H215, H216, H220, H221, H233 or H234.

## 4. Local OTA and the Versions & Device Repository

### 4.1 The wire format as now understood

OTA uses the normal dongle frame (`A1 1A`, function `C2`). Inside it:

| Frame | Layout | Basis |
|---|---|---|
| 0x21 prepare | `00 21`, serial (10), type ID (4), chunk count (u16), **image digest (4)**, **CRC-16/Modbus (u16)** | CRC **proven** on both units |
| 0x22 data | `00 22`, serial (10), sequence (u16), type byte, **length = data + 4 (u16)**, **flash address (u32)**, data (up to 768), **CRC-16/Modbus (u16)** | Fits every header recorded in our documents. CRC **strongly inferred** |
| 0x22 reply | `00 22`, serial (10), index (u16), status (1), CRC (u16) | Length only. Status meaning unknown |
| 0x23 reset | Named `UpdateReset` in `lxp-bridge`. Not in our documents | Name only |

All integers are little-endian. This replaces four older readings:

| Older reading | New reading |
|---|---|
| "6-byte firmware hash" that differs per inverter | 4-byte digest (equal on both units) + frame CRC (differs, because it covers the serial) |
| "Sub-command 04, page count, page address, 0x08 prefix" | One length field and one 32-bit address. `04 03 00 00 01 08` is length 772, address 0x08010000 |
| "Model-keyed block check" | Frame CRC. It depends on the inverter serial, so on the unit, not the model |
| "Trailer with firmware ID and CRC-16" | The last flash segment: 4 bytes `EAA1` at 0x0807BFFC, then the frame CRC |

The new layout also explains why chunk sizes are irregular. Chunks stop at flash segment ends and at 64 KiB boundaries.

### 4.2 Transport support

| Path | 0x21-0x23 support | Evidence | Next step |
|---|---|---|---|
| Cloud → dongle → inverter | Works | Two captures | - |
| Dongle port 8000, WLAN firmware 1.1 | Likely | Firmware trace: the local server dispatches C1-C4 and forwards C2 | Trace whether C2 forwarding filters function codes |
| Dongle port 8000, WLAN firmware 1.2 | Likely, over TLS-PSK | Same, newer build | Same |
| Ethernet dongle mode | No local listener | Firmware trace | None |
| Direct RS485 | Unknown | The same dispatcher (0x0804212C) serves RS485 and dongle | Trace the RS485 branch for 0x21-0x23 |
| Modbus TCP gateway | Unknown | Some gateways drop non-standard function codes or long frames | Bench test with a simulated slave, never with an inverter |
| ESP32 in place of the dongle | Same as direct RS485 | Depends on the RS485 result | After RS485 is settled |

A 0x22 request is 791 bytes of Modbus data. Normal Modbus RTU stops at 256 bytes, so a generic gateway can fail even if it accepts the function code. At 19,200 baud one full frame takes about 0.41 s on the wire.

### 4.3 Gates before any local flash

| Gate | Blocker | How to close it | Needs |
|---|---|---|---|
| **G1** | Digest algorithm. Known values: App `6e142537`, Para375 `d46b813d`, Para075 `7f083496` | Compare with the portal's `crc32` field and 16 candidate checksums over four views of each image | Portal download (S2) |
| **G2** | 0x22 CRC on every record, and the DSP address format (0x00080000 or 0x08080000) | Run the checker on both captures | Captures (S3) |
| **G3** | Type byte (0x42 for App, 0x02 for DSP) and type IDs (`EAA1`, `a2ea`, `A2EA`) | Compare `tailEncoded` and the last four image bytes across all images | S2, then the 0x21 handler trace |
| **G4** | Commit: what 0x23 does, when the inverter restarts, what happens after a lost link | Trace the handlers. Read the end of each capture | S3 and S4 |
| **G5** | ACK status values, timeouts, retry and resume | Trace; list all status bytes in the captures | S3 and S4 |
| **G6** | The H21 write seen before each upgrade | Read the value from the capture. Likely EPS off or standby | S3 |
| **G7** | Encrypted images. Notes for FAAB-2525, ceaa-0608 and ccaa-1E1515 mention encryption, and the portal has an `encryptedFirmware` field | List the field for every record. Check entropy and the vector table | S2 |
| **G8** | Bootloader (0x08000000-0x0800FFFF) is not in the App image. Image check, rollback and recovery are unknown | Trace the jump and the flags the App leaves. Test on a spare unit | S4, then bench hardware |

Further conditions:

- **Right DSP image.** Para375 is for the 18kPV and Para075 for the FlexBOSS21. 12kPV and FlexBOSS18 are unknown. The IDs `a2ea` and `A2EA` differ only in letter case, so never normalise case.
- **Multi-step upgrades.** The portal model has steps 1 to 5 and separate match flags for three controllers. The 6000XP has a third component, probably `CBAA-1E` (inferred).
- **LCD firmware is separate.** The FAAB-2727 notes name LCD V25 as the matching version. One owner's display stopped working after a bad display update (#728). Local display updates stay out of scope.

### 4.4 Safety design if the gates close

1. **One owner of the link.** Stop all polling and writes on that endpoint. Refuse to start if the portal or the dongle app is active.
2. **Preconditions.** Same checks as the cloud path: fresh data (300 s or less), stable grid, known identity from live H0, H1, H7-H10 and H19, no active fault, adequate battery.
3. **Exact image.** SHA-256 from the catalog, type ID, prefix with letter case, DSP variant, version step and "not encrypted or known to be accepted" must all match.
4. **Parallel systems.** Update one unit at a time. Reuse the existing EPS handling: turn EPS off only on grid, read it back, save a recovery marker, and restore it only after the version is verified. Never leave mixed versions without a visible repair issue.
5. **Transfer.** Strict sequence, one chunk in flight, retry only the chunk without an answer. Stop on an unknown status byte. Do not send the last segment unless all others were acknowledged.
6. **Afterwards.** Wait for restart, re-read the raw version words, compare settings with the backup, then release the link.
7. **Recovery first.** No release before a deliberately interrupted update on a spare unit was recovered with a written procedure. A GridBOSS or the only inverter of a home is not a test unit.

### 4.5 Sourcing and legal boundary

- **Publish:** version numbers, dates, file names, sizes, SHA-256 values, compatibility and short summaries in our own words, with a source link.
- **Do not publish:** vendor binaries, vendor manuals or copied release notes. Keep images and captures out of git, as now.
- **Image source:** the user supplies the file, or downloads it with their own portal login.
- **Open:** the maintainer should read the portal terms on automated downloads. This is not legal advice.

### 4.6 Versions & Device Repository

**Device identity** comes from live words only:

| Field | Source | Note |
|---|---|---|
| Type code | H19 | On hybrid firmware: machine × 8192 + ODM × 512 + 0x2C or 0x0C. The low value follows H1 bit 3 |
| Power rating | H0 bits 5-7, plus 8 if H1 bit 8 is set | Existing library decode |
| Firmware prefix | H7-H8 | Keep letter case |
| App version | H9 **high** byte | |
| DSP version | H10 **low** byte | |
| Third component | H9 **low** byte for `ccaa` and `ceaa` | Dropped today. Other prefixes show 00 or 03 there, meaning unknown |

Recorded identities, all resolved by the test:

| Model | H19 | Rating | Prefix | H9 | H10 |
|---|---:|---:|---|---|---|
| 18kPV | 2092 | 6 | FAAB/fAAB | 2703 | 0127 |
| 18kPV identity reporting type 44 | 44 | 6 | fAAB | 2503 | 0125 |
| 12kPV | 2092 | 2 | EAAB | 2500 | 0025 |
| FlexBOSS21 | 10284 | 8 | FAAB | 2703 | 0125 |
| FlexBOSS18 | 10284 | 9 | FAAB | 2500 | 0025 |
| 12000XP, 15 kW revision | 54 | 7 | ceaa | 0700 | 0109 |
| 12000XP | 2102 | 6 | ceaa | 0700 | 0109 |
| 6000XP (#745) | 38 | 6 | ccaa | 151E | 0115 |
| GridBOSS | 50 | 6 | IAAB | 1600 | 0100 |
| LXP-LB-BR 10K | 44 | 4 | EAAB | 2A03 | 012B |
| LXP-EU 12K | 12 | 6 | FAAB | 2503 | 0125 |
| LXP-LB-EU 12K | 2060 | 8 | FAAB | 2A03 | 012B |
| GEN-LB-EU | 20 | 6 | ACAB | 0C00 | 000A |
| LXP 3.6K | 0 | 5 | AAAA | 2203 | 011D |
| SNA PRO-EU 6.5K | 16390 | 7 | CHAA | 0600 | 0106 |

The second row is filed in the test fixtures as an LXP-LB. Its H0 and H1 are identical to the 18kPV's and its firmware is hybrid, which matches the 18kPV in #728. The maintainer should confirm the label.

**Files**

| File | Content |
|---|---|
| `device_catalog.json` | Match rules, family, capabilities (yes, no or unknown), register overlays with grade and source |
| `firmware_versions.json` | Channels, components, releases, availability, encryption, files with SHA-256 |
| `catalog_manifest.json` | SHA-256 of both files and the lowest integration version that can read them |

Schemas are in Appendix B and example records in Appendix C.

**Rules**

1. Compare versions byte by byte, never as text. `2A` is newer than `27`.
2. Each release has an availability: `announced`, `offered`, `observed` or `withdrawn`. Only `offered` can raise an update. FAAB-2A2B is in the public notes, but the portal did not offer it to EG4 hybrids when last listed (2026-12-21).
3. No match, an ambiguous match, or an installed version newer than the catalog gives **unknown**, never "up to date".
4. Overlays may make a register read-only or absent. A catalog download must **never unlock a write** by itself. Write permission ships in reviewed code.
5. The catalog is bundled with each release. An optional refresh from GitHub sends nothing about the user or the device.
6. Every capability and overlay needs a grade and a source, checked in CI.

**Update entity for local-only users**

- `latest_version` returns the catalog's version, or `None` when unknown.
- Do not advertise the install feature without a working install route. Today it is always advertised.
- Show our summary and a link to the vendor notes.

**Feed coverage.** The public feed works without login but has gaps. It lacks `ceaa-0709`, all EAAB versions and GridBOSS `IAAB-16xx`. A maintainer with a portal login must add the authenticated list (S2).

## 5. Firmware reverse-engineering plan

### 5.1 Tools and images

| Item | Here | Needed |
|---|---|---|
| Firmware images and captures | **None** | From server0 or the portal |
| Portal login | None | Maintainer account, read-only use |
| ARM disassembly | `capstone` and `objdump` available | Enough, with `walk_input_dispatch.py` |
| Ghidra | Not installed. It has no stock C28x module | Optional, ARM only |
| C28x disassembly | None | Decode needed opcodes from TI SPRU430, or use TI's own `dis2000`. Do not use radare2: it decodes C28x wrongly |
| `dpkt` | Available through `uv` | Capture checks |

Do not reuse `firmware_re_analysis.py` or `extract_firmware_registers.py`. They produced the refuted output. The `Ghidra*.java` scripts are mainly for the dongle's ESP32.

`download_inverter_firmware.py` joins all segments into one flat file and drops the addresses. For FAAB-27 App, flat-file addresses after 0x08013900 are therefore wrong. Use the sidecar script in Appendix D, which keeps the segment map.

### 5.2 Gates for every image

An image that fails one gate gives no findings.

1. Record portal record ID, size and SHA-256. Compare with known values.
2. Load each segment at its own address.
3. Detect the processor: 2 bytes per address is C28x, 1 byte is ARM.
4. ARM: valid vector table, then derive the base from a `b .` self-loop handler. Confirm with a second signal, such as RAM-pointer density.
5. C28x: read words high byte first. The first instruction must be a long branch (`LB`) into the image.
6. Positive control: the dispatcher walk must recover I153 and I170.
7. Trace the full chain: producer → conversion → publisher → response. A response slot alone never names a value.
8. A result holds for that image only.

### 5.3 Work per image

| Order | Image | Known state | Questions to answer | Unblocks |
|---|---|---|---|---|
| 1 | **FAAB-27xx App**, record 252, SHA-256 `db890836…f2aa8` | Five segments. Dispatcher 0x0804212C, FC03 0x08042510 (RS485) and 0x08042C58 (dongle), builder 0x0805E73C, writer 0x08044440, FC16 0x08043468, FC04 image 0x20009DBC built by 0x080594D8 | (a) Handlers for 0x21, 0x22 and 0x23: digest, type byte, flash writes, status bytes, commit. (b) Are they reachable from RS485? (c) Consumers of H179 b11/b13, H213-H223. (d) Builder source for each unmapped holding word. (e) Sources for I13, I14, I21, I22, I72-I75, I131, I132, I233-I260 | G1, G3-G6, H-01 to H-04, H-21, H-41, I-08, I-09, I-12, I-14 |
| 2 | **ceaa-07xx** ARM, record 224, base 0x08005000, FC04 start 0x0801DEEC; **CEAA-xx09** DSP, record 225 | Decoded. I153 and I170 recovered | H234 consumer. H161 and H160 consumers. Meaning of H606 and absence of the weekly block. I124-I126 bits. Generator-power source. OTA handlers and the encryption check | H-06, H-09, H-23, I-01, I-02, I-04, I-07, G7 |
| 3 | **ceaa-05xx** ARM, record 188, SHA-256 `d58088bd…3d98` | H20 write 0x080346DA, read 0x08032432 | Diff against ceaa-07. Which registers were added? | Firmware ranges for overlays |
| 4 | **ccaa-xx15xx** ARM, record 262, SHA-256 `12cc321a…144a`, FC04 start 0x08030B78; **CCAA-xxxx15** DSP, record 264; **CBAA-1E**, record 233 | H20 0x08039368 / 0x08036C88. CBAA-1E is 33 KB with no register table | Is CBAA-1E the third component, and which processor runs it? H233 b1-b2. I193 meaning. Encryption check | H-08, H-10, H-28, I-10, G7 |
| 5 | **IAAB-16xx** App, record 195, SHA-256 `39266b0b…e235`; file name ends in `preENC` | H20 write 0x0800FD8C. Base not derived | Derive the base. GB-H224, H225, H228 consumers. Sources of GB-I50, I51, I84-I87. GB-H318, H321. GB-H229 clearing. SOC or voltage selector | GH-01 to GH-07, GI-01, GI-02 |
| 6 | **fAAB-xx27 Para375 and Para075** DSP | C28x, 96.9 % similar. Entry `LB 0x081459` on Para375 | Power-stage check that refuses a wrong image. Flash and commit path. Mode enum behind H20 | G2, G3, DSP choice |
| 7 | **FAAB-2A2B** | Announced. Not in the portal list on 2026-12-21 | Diff against 27: H261-H267, H275-H280, H337-H352, H370-H375, H321 | H-21, H-22, GH-06 |
| 8 | **EAAB-2A2B / EAAB-2525** | **No image found.** Used by the EG4 12kPV and by LXP-LB | H20 high byte 0x02. H67, H74, H82 units | H-13, H-14, H-17, 12kPV support |
| 9 | **CHAA-0606** (SNA PRO-EU) | **No image found** | Full register table. It must not inherit the XP family | SNA PRO-EU profile |

**Getting EAAB and CHAA images.** The five device types in the script come from the EG4 app. The Luxpower app may have a longer list. Read that list from the app package, then query the Luxpower portal with an owner's login. The fallback is a capture of an owner's own update. Do not guess type names against the live portal.

**First result to aim for:** image 1, question (a). It decides whether local flashing can ever be offered.

## 6. Server0 packet: corroboration and acquisition

This section stands alone. Hand it to the agent on server0 as it is.

### 6.1 Rules

- **Read only.** No register writes, no portal setting changes, no firmware install, no restart of Home Assistant or a gateway without the owner's approval.
- Where a test needs a changed setting, **the owner** changes it in the portal, app or LCD and then restores it. The agent only reads.
- Never run two local readers on one dongle or gateway. Prefer the Home Assistant evidence action, which reads nothing new.
- Do not print or store logins. Redact serials to the last four digits. Keep images and captures outside git.
- Report raw words first, then the meaning. Report "not available" plainly.
- Work in a private directory: `W=$(mktemp -d)`. Save the two scripts from Appendix D there. Set `R` to the `eg4_web_monitor` checkout and `P` to the `pylxpweb` checkout.

### 6.2 Tasks without any device access

**S1. Home Assistant evidence.** For each config entry, in Developer Tools > Actions:

1. Run **EG4 Web Monitor: Refresh Data**.
2. Run **EG4 Web Monitor: Capture Evidence** with that entry. Save the response.
3. Download the integration diagnostics for the same entry.

Return the raw words H0, H1, H7-H10, H19, H20, H110, H179, H213-H223, H226, H233, H234, and GB-H194-H198, H224-H229, H318, H321, where the evidence contains them, plus the firmware string the portal shows for each unit.

**S2. Portal images and metadata.** Needs the portal login in `<checkout-root>/python/pylxpweb/.env`.

```bash
cd "$P"
uv run --with python-dotenv python "$R/scripts/download_inverter_firmware.py" --list
uv run --with python-dotenv python "$W/fw_meta.py" "$R/scripts" "$W/fw" LXP_LB_8_12K SNA_US_12K SNA_US_6000 POWER_HUB
```

Return the `list_*.json` files (they hold v1, v2, v3 and `encryptedFirmware`) and the per-record JSON sidecars. Do not return the `.bin` files.

Expected for record 252: 351,646 bytes, last four bytes `EAA1`, and five segments. **Gate G1 closes** if `digest_hits` names one of the three known digests.

**S3. Check the two captures.** Files: `18kpv_firmware_upgrade_complete.pcap` and `flexboss21_firmware_upgrade_complete.pcap`, normally in `docs/reference/firmware/captures/`.

```bash
uv run --no-project --with dpkt python "$W/ota_pcap_check.py" "$R/scripts" "$R"/docs/reference/firmware/captures/*_firmware_upgrade_complete.pcap
```

The checker prints no serials. Return its full output.

| Question | Expected if section 4.1 is right |
|---|---|
| Does the CRC match on every 0x21 and 0x22 frame? | Yes, all. **Any failure refutes the new layout** |
| Chunks | App 462; Para375 373; Para075 371 |
| First and last App address | 0x08010000 and 0x0807BFFC |
| First DSP address | 0x00080000 or 0x08080000. Report which |
| Last four bytes equal the init ID? | Yes |
| H21 value written before the upgrade | Report the word |
| ACK status bytes | Report all values and counts |
| Any 0x23 frame? | Report count and position |

The repo's capture parser only recognises a dongle on a `10.x.x.x` address. Other captures give no frames, and the checker then exits with an error.

**S4. Static analysis.** Follow section 5, image order 1, then 2, then 5. Return instruction addresses and a short trace for each answer, not decompiled code.

### 6.3 Tasks that read a live unit

Do these only if the owner approves the time window, and only for values that S1 did not give.

**S5. Portal register read.** It goes through the cloud, so it does not compete for the local port. Put `LUXPOWER_USERNAME` and `LUXPOWER_PASSWORD` in the environment, never on the command line.

```bash
cd "$P"
uv run --with python-dotenv python utils/map_registers.py --serial-num "$INVERTER" -r 0,23 -r 64,64 -r 176,64 -r 240,41 -r 319,58 --output "$W/inverter_portal.json"
uv run --with python-dotenv python utils/map_registers.py --serial-num "$GRIDBOSS" -r 194,5 -r 224,30 -r 318,4 --output "$W/gridboss_portal.json"
```

**S6. Local read.** Home Assistant must release the gateway first. Use the owner's approved pause and restore steps. Do not use `--no-sanitize`.

```bash
cd "$P"
# Modbus TCP gateway: identity, controls, and the unmapped range next to known words
uv run pylxpweb-modbus-diag --host "$HOST" --transport modbus --input-start 0 --input-count 260 --holding-start 0 --holding-count 380 --output-dir "$W/diag" --no-archive
# WiFi dongle
uv run pylxpweb-modbus-diag --host "$HOST" --transport dongle --serial "$INVERTER" --dongle-serial "$DONGLE" --input-start 0 --input-count 260 --holding-start 0 --holding-count 380 --output-dir "$W/diag" --no-archive
```

**S7. Paired observations.** Each one needs two reads and one portal page or LCD view at the same time.

| # | Owner action or state | Read | Answers |
|---|---|---|---|
| a | Change AC Couple Start, then End SOC, to two different values. Restore | H220-H223, H179 | H-01, H-04 |
| b | Change Smart Load start and end SOC and PV power. Toggle Smart Load. Restore | H213-H217, H179 | H-02, H-03 |
| c | Change battery charge control SOC ↔ Volt once. Restore | H179 b9 and b10 | Are they linked on FAAB-27? |
| d | Normal generator run on a system with a GridBOSS | GB-I50, I51, I84-I87 before and after; cloud `eGenToday*`, `eGenTotal*` | GI-01 |
| e | Same run on an XP | I17, I27, I121-I126 | I-01, I-02 |
| f | Change GridBOSS generator start SOC and warm-up time. Restore | GB-H194-H198, H224-H228 | GH-03 |
| g | Toggle the portal DST switch. Restore | H12-H14, full H0-H380 diff | H-20 |
| h | Daylight, PV1 producing | I1, I7, I72-I75 | I-12 |
| i | 24 hours, no change | H12-H14 once per hour from HA history | Does the portal rewrite the clock? |
| j | Start Quick Charge in the cloud on a 12000XP. Stop it | H233, H234, I210 | H-09, I-06 |

Do not toggle GridBOSS Remote Turn On/Off for this research. To learn its request, the owner can record the browser's network tab the next time they start the generator anyway.

### 6.4 Return format

```text
TASK: S3
STATUS: done | partly done | not possible (reason)
UNIT: model, last 4 of serial, portal firmware string, raw H7-H10
COMMAND: exact command
RAW: words in hex, or script output
RESULT: one sentence
CONFLICTS: anything that disagrees with this report
```

## 7. Corrections to propose

Nothing below was edited. Each needs its own reviewed change.

| Where | Problem | Proposed change |
|---|---|---|
| pylxpweb `decode_firmware_from_registers` | Drops the first component on `ccaa` and `ceaa` | Return all bytes, keep the old string for compatibility |
| `update.py` | Reports the installed version as latest when nothing is known. Always offers install | Return `None`; advertise install only with a route |
| `FIRMWARE_OTA_PROTOCOL.md` | 6-byte hash, page fields, separate trailer, no 0x23 | Replace with section 4.1, after S3 |
| `FIRMWARE_ACQUISITION.md` §2 and wiki `firmware-re.md` | "Model-keyed block checksum" | Per-frame CRC over the unit's serial, after S3 |
| `const/modbus.py:136` and pylxpweb `inverter_holding.py` near line 1233 | AC Couple and Smart Load registers called unpinned | State that the names are bound and the toggle test is open |
| Wiki `registers.md` | H179 b12-b14, H110, H120, H178, H246, H247 | Add #893 results after the logs are archived |
| `product_baseline/devices/6000XP.json` | H9 and H10 do not match the portal string in the same file | Confirm whether the words were measured |
| `download_inverter_firmware.py` | Loses addresses, does not check `crc32` | Write a sidecar with segments and hashes |

**Other v4 reports.** `gemini-neon-v4-requirements.md` section 7.2 lists the per-record check, the final CRC and the 6-byte hash as unknown (its gaps G1 to G3). `opus-v4-requirements.md` keeps the older chunk layout (1 prefix + 768 data + 2 checksum). Section 4.1 here supersedes both, subject to S3. The Gemini gap numbers are not the same as the gate numbers in section 4.3.

## 8. What remains uncertain

- The 0x22 CRC and the DSP address format are not checked on real data frames yet. S3 settles both.
- The third-component rule rests on two units.
- The H19 field meaning is proven for FAAB-27 only. Other families fit by arithmetic.
- #893 is one unit and its logs are not public.
- The portal list may have changed since 2026-12-21. S2 refreshes it.
- No result here shows that an inverter accepts a local firmware transfer.

## Appendix A. Every flagged register

Generated from the pylxpweb register map and family comparison. Each cell shows the weakest grade, then the flags.

- **Grade:** L live-confirmed, O owner-reported, C cloud-correlated, V vendor-documented, I inferred, - none.
- **Flags:** U unmapped, X unresolved, C sources conflict, G graded down (needs a second value), I inferred on that family, O comparison open, D differs from hybrid, A absent.
- **Question:** a row ID from section 3.2, or a general question:

| Code | Question |
|---|---|
| Q-I | Does one read on this family, with a value that is not the default, match the portal or LCD? |
| Q-G | Does a second, different value confirm the scale? |
| Q-C | Which source is right? Trace the consumer or change one named setting |
| Q-O | Does this family use the same address and unit as the hybrids? |
| Q-A | Is the address really absent here (exception code), or only zero? |

GridBOSS has no general U question. See GH-08 and GI-02.

#### Inverter Holding: 706 addresses in 112 rows

| Address | Words | Family: grade+flags | Name in the map | Pri | Question | #893 |
|---|---:|---|---|---|---|---|
| H0 | 1 | OFF:I+DI LXP:I+I | model_low_word | P0 | H-11 | yes |
| H1 | 1 | OFF:I+I LXP:I+I | model_high_word | P0 | H-11 |  |
| H2-6 | 5 | OFF:I+I LXP:I+I | serial_num | P3 | Q-I |  |
| H11 | 1 | OFF:V+CO | reset_setting | P2 | H-36 |  |
| H16 | 1 | OFF:V+C | language | P3 | H-40 |  |
| H17-18 | 2 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | H-41 |  |
| H19 | 1 | OFF:I+I | device_type_code | P0 | H-11 |  |
| H20 | 1 | HYB:L+CX OFF:V+CDX LXP:I+CDIX | pv_input_mode | P1 | H-17 | yes |
| H21 | 1 | OFF:V+CD | function_enable_word_1 | P0 | H-05 | yes |
| H22 | 1 | OFF:V+CO | pv_start_voltage | P2 | H-24 |  |
| H26 | 1 | HYB:C+C OFF:V+C LXP:V+C | grid_connect_voltage_high | P3 | H-39 |  |
| H27-28 | 2 | HYB:C+G | grid_frequency_connection_low, grid_frequency_connection_high | P3 | H-39 |  |
| H30 | 1 | OFF:I+I | grid_volt_limit1_high | P3 | H-39 |  |
| H42-43 | 2 | HYB:C+G | grid_freq_limit1_low, grid_freq_limit1_high | P3 | H-39 |  |
| H46-47 | 2 | HYB:C+G | grid_freq_limit2_low, grid_freq_limit2_high | P3 | H-39 |  |
| H50-51 | 2 | HYB:C+G | grid_freq_limit3_low, grid_freq_limit3_high | P3 | H-39 |  |
| H54 | 1 | OFF:I+IO | max_q_percent_for_qv | P3 | H-39 |  |
| H59-62 | 4 | HYB:C+C OFF:V+C LXP:V+C | reactive_power_command_type, active_power_percent_command … power_factor_command (4 names) | P2 | H-32 |  |
| H64 | 1 | HYB:C+G | charge_power_percent | P3 | Q-G |  |
| H66 | 1 | HYB:C+C OFF:V+CDO LXP:V+CO | ac_charge_power | P1 | H-12 |  |
| H67 | 1 | OFF:V+CD | ac_charge_soc_limit | P1 | H-14 |  |
| H68-69 | 2 | HYB:C+CG OFF:V+C LXP:V+C | ac_charge_window_1_start, ac_charge_window_1_end | P0 | H-07 | yes |
| H70-73 | 4 | HYB:C+C OFF:V+C LXP:V+C | ac_charge_window_2_start, ac_charge_window_2_end … ac_charge_window_3_end (4 names) | P0 | H-07 | yes |
| H74 | 1 | HYB:L+C OFF:V+CO LXP:V+C | forced_charge_power_command | P1 | H-13 |  |
| H76-77 | 2 | HYB:C+G | forced_charge_time_0_start, forced_charge_time_0_end | P0 | H-07 |  |
| H82 | 1 | HYB:L+C OFF:V+CO LXP:V+CO | forced_discharge_power_command | P1 | H-13 |  |
| H84-85 | 2 | HYB:C+G | forced_discharge_time_0_start, forced_discharge_time_0_end | P0 | H-07 |  |
| H90-91 | 2 | HYB:C+C OFF:V+C LXP:V+C | eps_voltage_setting, eps_frequency_setting | P2 | H-37 | yes |
| H98 | 1 | OFF:-+U LXP:-+U | auto_test_start | P3 | H-41 |  |
| H101-102 | 2 | HYB:L+C | charge_current_limit, discharge_current_limit | P0 | H-08 | yes |
| H103 | 1 | HYB:L+C OFF:V+CO LXP:V+C | max_backflow_power_percent | P1 | H-13 |  |
| H104 | 1 | OFF:-+U LXP:-+U | dischg_chg_swcmd | P3 | H-41 |  |
| H110 | 1 | OFF:V+O | system_function_word | P2 | H-25 | yes |
| H111 | 1 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | H-41 |  |
| H112 | 1 | HYB:L+C OFF:V+C LXP:V+C | system_type | P2 | H-35 | yes |
| H113 | 1 | HYB:C+G | set_composed_phase | P3 | Q-G |  |
| H115 | 1 | HYB:C+C OFF:V+CD LXP:V+C | ovf_derate_start_point | P2 | H-30 |  |
| H116 | 1 | OFF:V+CO | ptouser_start_discharge | P2 | H-31 |  |
| H117 | 1 | HYB:I+GI OFF:V+CO | pto_user_startchg | P2 | H-31 |  |
| H118 | 1 | OFF:V+CO | voltage_start_derating | P2 | H-31 |  |
| H120 | 1 | OFF:V+O | control_type_word | P1 | H-18 | yes |
| H121 | 1 | OFF:-+U LXP:I+IO | min_q_percent_for_qv | P3 | H-41 |  |
| H122 | 1 | OFF:I+I LXP:I+I | maintenance_count | P3 | Q-I |  |
| H123 | 1 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | H-41 |  |
| H134 | 1 | HYB:C+C OFF:V+CD LXP:V+C | uvf_derate_start_point | P2 | H-30 |  |
| H135 | 1 | OFF:V+C | end_frequency_underfrequency_res | P2 | H-30 |  |
| H136 | 1 | OFF:V+CO LXP:V+CO | ovf_droop_kof | P2 | H-30 |  |
| H161 | 1 | OFF:V+D | ac_charge_end_soc | P0 | H-06 |  |
| H170 | 1 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | H-41 |  |
| H176 | 1 | HYB:C+C OFF:V+CO LXP:V+C | max_grid_input_power | P1 | H-19 | yes |
| H177 | 1 | HYB:C+C OFF:V+CD LXP:V+C | generator_rated_power | P1 | H-19 | yes |
| H178 | 1 | OFF:I+I LXP:I+I | fan_1_max_speed | P3 | H-38 | yes |
| H179 | 1 | HYB:C+C OFF:V+O LXP:V+O | function_enable_word_2 | P0 | H-04 | yes |
| H193 | 1 | OFF:V+CO LXP:V+CO | uvf_droop_kuf | P2 | H-30 |  |
| H199 | 1 | HYB:I+GI | over_temp_derate_point | P3 | Q-I |  |
| H200 | 1 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | H-41 |  |
| H204 | 1 | HYB:C+G | lead_capacity | P2 | H-34 |  |
| H209-212 | 4 | HYB:I+GI | peak_shaving1_start, peak_shaving1_end … peak_shaving2_end (4 names) | P2 | H-33 |  |
| H225 | 1 | HYB:I+GI OFF:I+I | lcdpassword | P3 | Q-I |  |
| H226 | 1 | LXP:I+I | function_enable_word_3 | P2 | H-27 | yes |
| H227-228 | 2 | OFF:I+I | system_charge_soc_limit, system_charge_volt_limit | P0 | H-08 | yes |
| H229 | 1 | HYB:C+G OFF:I+I LXP:I+I | offline_timeout | P2 | H-37 |  |
| H230 | 1 | OFF:I+IO | meter_configuration | P2 | H-37 |  |
| H231 | 1 | HYB:I+GI OFF:I+IO | un_reset_record_bit_g100 | P2 | H-33 |  |
| H232 | 1 | OFF:I+IO | grid_peak_shaving_power_2 | P2 | H-33 |  |
| H233 | 1 | OFF:I+ACI | function_enable_word_4 | P2 | H-28 |  |
| H234 | 1 | HYB:I+GI OFF:I+DI | quick_charge_minute | P0 | H-09 |  |
| H235-236 | 2 | HYB:I+GI OFF:I+I | no_full_charge_days, float_chg_threshold | P3 | Q-I |  |
| H237 | 1 | OFF:I+I | gen_cool_down_time | P2 | H-29 | yes |
| H238-239 | 2 | OFF:-+U LXP:I+I | dark_start_start, dark_start_end | P3 | H-41 |  |
| H240 | 1 | OFF:-+U LXP:I+IO | dark_start_power | P3 | H-41 |  |
| H241-242 | 2 | HYB:I+GI OFF:I+I | permit_service, uw_npethreshold | P3 | Q-I |  |
| H243 | 1 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | H-41 |  |
| H244-245 | 2 | OFF:I+I | boot_loader_version, chip_flash_size | P3 | Q-I |  |
| H246-247 | 2 | OFF:I+I LXP:I+I | fan_3_max_speed, fan_5_max_speed | P3 | H-38 | yes |
| H248-250 | 3 | OFF:I+IO | watt_node_ct_amps_a, watt_node_ct_amps_b, watt_node_ct_amps_c | P3 | H-42 |  |
| H251 | 1 | OFF:I+I LXP:I+I | watt_node_ct_direction_a | P3 | Q-I |  |
| H252 | 1 | OFF:I+IO | bus_bar_current | P3 | H-42 |  |
| H253 | 1 | OFF:I+I | soc_hysteresis | P3 | Q-I |  |
| H254 | 1 | OFF:I+I | volt_hysteresis | P1 | H-16 | yes |
| H255 | 1 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | H-41 |  |
| H256 | 1 | OFF:I+I LXP:I+I | gen_start_1 | P2 | H-29 | yes |
| H257 | 1 | HYB:C+G OFF:I+I LXP:I+I | gen_end_1 | P2 | H-29 | yes |
| H258-259 | 2 | OFF:I+I LXP:I+I | gen_start_2, gen_end_2 | P2 | H-29 | yes |
| H260 | 1 | OFF:I+I LXP:I+I | bus1_protection_voltage | P3 | H-40 |  |
| H261 | 1 | HYB:I+I OFF:I+I | discharge_recovery | P1 | H-22 |  |
| H262-263 | 2 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | H-41 |  |
| H264 | 1 | OFF:-+U LXP:-+U | active_time | P3 | H-40 |  |
| H265-267 | 3 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | H-41 |  |
| H268 | 1 | OFF:-+U LXP:I+IO | export_lock_power | P3 | H-40 |  |
| H269 | 1 | OFF:-+U LXP:I+I | off_grid_start_1 | P3 | H-40 |  |
| H270 | 1 | HYB:C+G OFF:-+U LXP:I+I | off_grid_end_1 | P3 | H-40 |  |
| H271-274 | 4 | OFF:-+U LXP:I+I | off_grid_start_2, off_grid_end_2 … off_grid_end_3 (4 names) | P3 | H-40 |  |
| H275-280 | 6 | OFF:-+U LXP:-+U | forced_dischg_power_cmd_1, forced_dischg_power_cmd_2 … forced_dischg_soc_limit_2 (6 names) | P1 | H-21 |  |
| H281-318 | 38 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | H-41 |  |
| H319 | 1 | OFF:-+U LXP:-+U | npe_relay_en | P3 | H-40 |  |
| H320-334 | 15 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | H-41 |  |
| H335-336 | 2 | OFF:-+U LXP:-+U | meter_port_reuse_type, normal_ramp_rate | P3 | H-40 |  |
| H337-352 | 16 | OFF:-+U LXP:-+U | forced_chg_power_cmd_1, forced_chg_power_cmd_2 … ac_charge_soc_limit_2 (16 names) | P1 | H-21 |  |
| H353 | 1 | OFF:-+U LXP:-+U | hp_test_1 | P3 | H-40 |  |
| H354-369 | 16 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | H-41 |  |
| H370-375 | 6 | OFF:-+U LXP:-+U | smart_load_start_1, smart_load_end_1 … smart_load_end_3 (6 names) | P1 | H-21 |  |
| H376 | 1 | OFF:-+U LXP:-+U | lithium_type_2 | P3 | H-40 |  |
| H377-499 | 123 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | H-41 |  |
| H500-600 | 101 | HYB:V+C OFF:I+IO LXP:I+IO | weekly_ac_charge, weekly_forced_charge | P1 | H-23 |  |
| H601 | 1 | HYB:V+CX OFF:I+IO LXP:I+IO | weekly_forced_charge | P1 | H-23 |  |
| H602 | 1 | HYB:V+C OFF:I+IO LXP:I+IO | weekly_forced_charge | P1 | H-23 |  |
| H603 | 1 | HYB:V+CX OFF:I+IO LXP:I+IO | weekly_forced_charge | P1 | H-23 |  |
| H604-605 | 2 | HYB:V+C OFF:I+IO LXP:I+IO | weekly_forced_charge | P1 | H-23 |  |
| H606 | 1 | HYB:V+CX OFF:I+IO LXP:I+IO | weekly_forced_charge | P1 | H-23 | yes |
| H607-723 | 117 | HYB:V+C OFF:I+IO LXP:I+IO | weekly_forced_charge, weekly_forced_discharge, weekly_peak_shaving | P1 | H-23 |  |
| H724-849 | 126 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | H-41 |  |

#### Inverter Input: 414 addresses in 53 rows

| Address | Words | Family: grade+flags | Name in the map | Pri | Question | #893 |
|---|---:|---|---|---|---|---|
| I13 | 1 | HYB:I+IX OFF:V+O | dsp_word_meaning_unknown | P2 | I-08 |  |
| I14 | 1 | HYB:I+IX OFF:V+CO | dsp_word_meaning_unknown | P2 | I-08 |  |
| I21-22 | 2 | HYB:I+IX OFF:V+CDX | composite_word_meaning_unknown | P2 | I-08 |  |
| I25 | 1 | OFF:V+D | eps_apparent_power | P3 | Q-O |  |
| I30 | 1 | OFF:V+A | pv3_energy_today | P3 | Q-A |  |
| I44-45 | 2 | OFF:V+A | pv3_energy_total | P3 | Q-A |  |
| I64-67 | 4 | OFF:V+C LXP:V+C | internal_temperature, radiator_temperature_1 … battery_temperature (4 names) | P3 | I-13 |  |
| I68 | 1 | HYB:I+I OFF:I+I LXP:I+I | battery_control_temperature | P3 | I-13 |  |
| I69-70 | 2 | OFF:V+C LXP:V+C | running_time | P3 | I-13 |  |
| I72-75 | 4 | HYB:V+C OFF:V+C LXP:V+C | auto_test_limit, auto_test_default_time … auto_test_trip_time (4 names) | P2 | I-12 |  |
| I76 | 1 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | I-14 |  |
| I78-79 | 2 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | I-14 |  |
| I80 | 1 | HYB:I+GI | bms_battery_type | P3 | Q-I |  |
| I81 | 1 | HYB:L+C OFF:V+C LXP:V+CO | bms_charge_current_limit | P1 | I-05 |  |
| I82 | 1 | HYB:C+C OFF:V+C LXP:V+CO | bms_discharge_current_limit | P1 | I-05 |  |
| I98 | 1 | HYB:L+C OFF:V+C LXP:V+CO | battery_current_bms | P1 | I-05 |  |
| I105 | 1 | HYB:I+GI | bms_fw_update_state | P3 | Q-I |  |
| I107-108 | 2 | HYB:I+GI | battery_voltage_inv_sample, temperature_t1 | P3 | Q-I |  |
| I109-112 | 4 | HYB:I+GI OFF:V+A | temperature_t2, temperature_t3 … temperature_t5 (4 names) | P3 | Q-A |  |
| I113 | 1 | HYB:I+GI | parallel_config | P3 | Q-I |  |
| I114 | 1 | OFF:V+A | on_gridload_power | P3 | Q-A |  |
| I115-120 | 6 | HYB:I+GI | sn_part_1, sn_part_2 … vbus_p (6 names) | P3 | Q-I |  |
| I123 | 1 | OFF:V+CD | arm_seconds_counter | P1 | I-01 |  |
| I124-126 | 3 | HYB:I+GI OFF:V+CDX | status_word_meaning_unknown | P1 | I-02 |  |
| I127-128 | 2 | HYB:I+GI | eps_l1_voltage, eps_l2_voltage | P2 | I-09 |  |
| I131-132 | 2 | HYB:I+CGIX OFF:V+D | directional_dsp_power, persistent_event_counter | P2 | I-09 |  |
| I133-138 | 6 | HYB:I+GI | eps_l1_energy_today, eps_l2_energy_today … eps_l2_energy_total (4 names) | P2 | I-09 |  |
| I139 | 1 | HYB:I+GI OFF:I+AI | qinv | P3 | Q-A |  |
| I140-152 | 13 | HYB:I+GI | afci_curr_ch1, afci_curr_ch2 … afci_max_arc_ch4 (13 names) | P3 | Q-I |  |
| I154 | 1 | HYB:I+GI OFF:V+A | auto_test_trip_value_0 | P2 | I-12 |  |
| I155-160 | 6 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | I-14 |  |
| I161-162 | 2 | HYB:I+GI OFF:V+A | auto_test_trip_value_7, auto_test_trip_time_0 | P2 | I-12 |  |
| I163-168 | 6 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | I-14 |  |
| I169 | 1 | HYB:I+GI OFF:V+A | auto_test_trip_time_7 | P2 | I-12 |  |
| I171-173 | 3 | OFF:V+AC | load_energy_today, load_energy_total | P1 | I-04 |  |
| I174 | 1 | HYB:I+GI | switch_state | P3 | Q-I |  |
| I175 | 1 | HYB:I+GI OFF:I+AI | epsoverloadctrltime | P3 | Q-A |  |
| I176-178 | 3 | HYB:I+I OFF:I+AI | exception_reason1, exception_reason2, chg_dischg_disable_reason | P3 | Q-A |  |
| I179 | 1 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | I-14 |  |
| I180-187 | 8 | HYB:I+GI OFF:V+A | pinv_s, pinv_t … ptouser_t (8 names) | P3 | Q-A |  |
| I188-189 | 2 | HYB:I+GI OFF:V+AC | gen_power_s, gen_power_t | P2 | I-10 |  |
| I190-192 | 3 | HYB:I+GI OFF:V+A | inverter_rms_current_s, inverter_rms_current_t, pf_s | P2 | I-10 |  |
| I193 | 1 | HYB:I+GI OFF:V+CO | grid_l1_voltage | P2 | I-10 |  |
| I194 | 1 | HYB:I+GI OFF:I+IO | grid_l2_voltage | P2 | I-10 |  |
| I195 | 1 | HYB:I+GI OFF:I+I | generator_l1_voltage | P2 | I-10 |  |
| I196-204 | 9 | HYB:I+GI OFF:I+I | generator_l2_voltage, inverter_power_l1 … grid_import_power_l2 (9 names) | P3 | Q-I |  |
| I205 | 1 | HYB:I+GI OFF:I+AI | pf_t | P3 | Q-A |  |
| I206-209 | 4 | HYB:I+I OFF:I+AI | accouple_power_s, accouple_power_t … on_gridload_power_t (4 names) | P3 | Q-A |  |
| I210 | 1 | OFF:I+I | quick_charge_remaining_seconds | P1 | I-06 |  |
| I211-213 | 3 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | I-14 |  |
| I214-231 | 18 | HYB:I+I OFF:I+AI | uw_ntcfor_indc, uw_ntcfor_dcdcl … epv6_all (15 names) | P3 | Q-A |  |
| I232 | 1 | OFF:I+I | smart_load_power | P1 | I-07 |  |
| I233-499 | 267 | HYB:-+U OFF:-+U LXP:-+U | - | P3 | I-14 |  |

#### Battery Input: 47 addresses in 10 rows

| Address | Words | Family: grade+flags | Name in the map | Pri | Question | #893 |
|---|---:|---|---|---|---|---|
| I5000-5001 | 2 | HYB:-+U OFF:-+U LXP:-+U | - | P2 | B-03 |  |
| I5002 | 1 | HYB:I+I OFF:I+I LXP:I+I | battery_status_header | P2 | B-01 |  |
| I5003-5005 | 3 | OFF:I+I LXP:I+I | battery_full_capacity, battery_charge_voltage_ref, battery_charge_current_limit | P2 | B-01 |  |
| I5006-5007 | 2 | HYB:I+I OFF:I+I LXP:I+I | battery_discharge_current_limit, battery_discharge_voltage_cutoff | P2 | B-01 |  |
| I5008-5017 | 10 | OFF:I+I LXP:I+I | battery_voltage, battery_current … battery_packed_word_15 (10 names) | P2 | B-01 |  |
| I5018-5026 | 9 | HYB:I+I OFF:I+I LXP:I+I | battery_firmware_version, battery_serial_number | P2 | B-01 |  |
| I5027-5031 | 5 | HYB:-+U OFF:-+U LXP:-+U | - | P2 | B-03 |  |
| I5057-5061 | 5 | HYB:-+U OFF:-+U LXP:-+U | - | P2 | B-03 |  |
| I5087-5091 | 5 | HYB:-+U OFF:-+U LXP:-+U | - | P2 | B-03 |  |
| I5117-5121 | 5 | HYB:-+U OFF:-+U LXP:-+U | - | P2 | B-03 |  |

#### GridBOSS Holding: 343 addresses in 63 rows

| Address | Words | Family: grade+flags | Name in the map | Pri | Question | #893 |
|---|---:|---|---|---|---|---|
| GB-H0-1 | 2 | GB:I+GI | model_low_word, model_high_word | P3 | Q-I |  |
| GB-H11 | 1 | GB:I+I | energy_record_clr | P3 | Q-I |  |
| GB-H15-16 | 2 | GB:I+GI | com_addr, language | P3 | Q-I |  |
| GB-H17-18 | 2 | GB:-+U | - | P3 | GH-08 |  |
| GB-H21-91 | 71 | GB:I+GI | function_enable_word_1, start_pv_volt … eps_freq_set (71 names) | P3 | Q-I |  |
| GB-H92-95 | 4 | GB:-+U | - | P3 | GH-08 |  |
| GB-H96 | 1 | GB:I+I | delay_time_for_qvcurve | P3 | Q-I |  |
| GB-H97-98 | 2 | GB:-+U | - | P3 | GH-08 |  |
| GB-H99-103 | 5 | GB:I+GI | lead_acid_charge_volt_ref, lead_acid_discharge_cut_off_volt … feed_in_grid_power_percent (5 names) | P3 | Q-I |  |
| GB-H104 | 1 | GB:-+U | - | P3 | GH-08 |  |
| GB-H105-110 | 6 | GB:I+GI | dischg_cut_off_soc_eod, lead_acid_tempr_lower_limit_dischg … system_function_word (6 names) | P3 | Q-I |  |
| GB-H111 | 1 | GB:-+U | - | P3 | GH-08 |  |
| GB-H112-113 | 2 | GB:I+GI | set_master_or_slave, set_composed_phase | P3 | Q-I |  |
| GB-H114 | 1 | GB:-+U | - | P3 | GH-08 |  |
| GB-H115 | 1 | GB:I+I | ovfderate_start_point | P3 | Q-I |  |
| GB-H116 | 1 | GB:I+GI | p_to_user_start_dischg | P3 | Q-I |  |
| GB-H117 | 1 | GB:I+I | pto_user_startchg | P3 | Q-I |  |
| GB-H118-119 | 2 | GB:I+GI | vbat_start_derating, ct_power_offset | P3 | Q-I |  |
| GB-H120 | 1 | GB:I+I | ac_charge_type | P3 | Q-I |  |
| GB-H121 | 1 | GB:-+U | - | P3 | GH-08 |  |
| GB-H122 | 1 | GB:I+GI | maintenance_count | P3 | Q-I |  |
| GB-H123 | 1 | GB:-+U | - | P3 | GH-08 |  |
| GB-H124 | 1 | GB:I+I | ovfderate_end_point | P3 | Q-I |  |
| GB-H125 | 1 | GB:I+GI | soc_low_limit_eps_dischg | P3 | Q-I |  |
| GB-H126-133 | 8 | GB:-+U | - | P3 | GH-08 |  |
| GB-H134-136 | 3 | GB:I+I | uvfderate_start_point, uvfderate_end_point, ovfderate_ratio | P3 | Q-I |  |
| GB-H137 | 1 | GB:I+GI | spec_load_compensate | P3 | Q-I |  |
| GB-H138-143 | 6 | GB:-+U | - | P3 | GH-08 |  |
| GB-H144-146 | 3 | GB:I+GI | floating_voltage, output_configuration, line_mode_input | P3 | Q-I |  |
| GB-H147 | 1 | GB:-+U | - | P3 | GH-08 |  |
| GB-H148-169 | 22 | GB:I+GI | nominal_battery_voltage, equalization_voltage … on_grid_eod_voltage (22 names) | P3 | Q-I |  |
| GB-H170-175 | 6 | GB:-+U | - | P3 | GH-08 |  |
| GB-H176-178 | 3 | GB:I+GI | max_ac_input_power, max_generator_input_power, fan_1_max_speed | P3 | Q-I |  |
| GB-H179-186 | 8 | GB:I+I | function_enable_word_2, afciarc_threshold … vref_filtertime (8 names) | P3 | Q-I |  |
| GB-H187 | 1 | GB:-+U | - | P3 | GH-08 |  |
| GB-H188 | 1 | GB:I+I | q4_qv | P3 | Q-I |  |
| GB-H189 | 1 | GB:-+U | - | P3 | GH-08 |  |
| GB-H190-193 | 4 | GB:I+I | p2_qp, p3_qp … uvfincrease_ratio (4 names) | P3 | Q-I |  |
| GB-H194-198 | 5 | GB:I+GI | off_grid_hold_gen_chg_start_volt, off_grid_hold_gen_chg_end_volt … off_grid_hold_max_gen_chg_bat_curr (5 names) | P1 | GH-03 |  |
| GB-H199-200 | 2 | GB:-+U | - | P3 | GH-08 |  |
| GB-H201-202 | 2 | GB:I+I | chg_first_end_volt, force_dichg_end_volt | P3 | Q-I |  |
| GB-H203-204 | 2 | GB:I+GI | grid_regulation, lead_capacity | P3 | Q-I |  |
| GB-H205-206 | 2 | GB:-+U | - | P3 | GH-08 |  |
| GB-H207-208 | 2 | GB:I+I | grid_peak_shaving_soc, grid_peak_shaving_volt | P3 | Q-I |  |
| GB-H209 | 1 | GB:-+U | - | P3 | GH-08 |  |
| GB-H210 | 1 | GB:I+I | peak_shaving_end_hour | P3 | Q-I |  |
| GB-H211-212 | 2 | GB:-+U | - | P3 | GH-08 |  |
| GB-H213-223 | 11 | GB:I+I | smart_load_on_volt, smart_load_off_volt … accouple_end_volt (11 names) | P3 | Q-I |  |
| GB-H225 | 1 | GB:C+C | gen_remote_ctrl | P1 | GH-01 |  |
| GB-H227 | 1 | GB:C+C | gen_cool_down_time | P1 | GH-03 |  |
| GB-H318 | 1 | GB:I+IX | unnamed | P2 | GH-06 |  |
| GB-H319 | 1 | GB:I+I | npe_relay_en | P3 | GH-07 |  |
| GB-H320 | 1 | GB:-+U | - | P3 | GH-08 |  |
| GB-H321 | 1 | GB:I+IX | unnamed | P2 | GH-06 |  |
| GB-H322-334 | 13 | GB:-+U | - | P3 | GH-08 |  |
| GB-H335 | 1 | GB:I+GI | meter_port_reuse_type | P3 | GH-07 |  |
| GB-H336-352 | 17 | GB:-+U | - | P3 | GH-08 |  |
| GB-H353 | 1 | GB:I+GI | hp_test_1 | P3 | GH-07 |  |
| GB-H354-375 | 22 | GB:-+U | - | P3 | GH-08 |  |
| GB-H376 | 1 | GB:I+GI | lithium_type_2 | P3 | GH-07 |  |
| GB-H377-380 | 4 | GB:-+U | - | P3 | GH-08 |  |
| GB-H2032-2098 | 67 | GB:I+I | mirror_of_h253_h319 | P3 | GH-07 |  |
| GB-H2100 | 1 | GB:-+U | - | P3 | GH-07, GH-08 |  |

#### GridBOSS Input: 194 addresses in 13 rows

| Address | Words | Family: grade+flags | Name in the map | Pri | Question | #893 |
|---|---:|---|---|---|---|---|
| GB-I0 | 1 | GB:-+U | - | P2 | GI-02 |  |
| GB-I10-11 | 2 | GB:I+I | grid_l1_current, grid_l2_current | P3 | Q-I |  |
| GB-I20-25 | 6 | GB:I+I | smart_port2_l1_current, smart_port2_l2_current … smart_port4_l2_current (6 names) | P3 | Q-I |  |
| GB-I36-41 | 6 | GB:I+I | smart_load2_l1_power, smart_load2_l2_power … smart_load4_l2_power (6 names) | P3 | Q-I |  |
| GB-I50-51 | 2 | GB:-+U | - | P1 | GI-01 |  |
| GB-I52-59 | 8 | GB:I+I | smart_load1_energy_today_l1, smart_load1_energy_today_l2 … smart_load4_energy_today_l2 (8 names) | P3 | Q-I |  |
| GB-I62-67 | 6 | GB:I+I | ac_couple2_energy_today_l1, ac_couple2_energy_today_l2 … ac_couple4_energy_today_l2 (6 names) | P3 | Q-I |  |
| GB-I84-87 | 4 | GB:-+U | - | P1 | GI-01 |  |
| GB-I88-103 | 16 | GB:I+I | smart_load1_energy_total_l1, smart_load1_energy_total_l2 … smart_load4_energy_total_l2 (8 names) | P3 | Q-I |  |
| GB-I108-119 | 12 | GB:I+I | ac_couple2_energy_total_l1, ac_couple2_energy_total_l2 … ac_couple4_energy_total_l2 (6 names) | P3 | Q-I |  |
| GB-I120-127 | 8 | GB:-+U | - | P2 | GI-02 |  |
| GB-I131-133 | 3 | GB:-+U | - | P2 | GI-02 |  |
| GB-I134-253 | 120 | GB:I+I | mirror_of_holding_h134_h253 | P3 | Q-I |  |

Battery rows list the first pack slot (I5002-I5026). Slots 2 to 4 repeat it at +30, +60 and +90.

## Appendix B. Catalog schemas

### device_catalog.schema.json

```json
{
 "$schema": "https://json-schema.org/draft/2020-12/schema",
 "title": "device_catalog.json", "type": "object", "additionalProperties": false,
 "required": ["schema_version", "catalog_version", "devices", "overlays"],
 "properties": {
  "schema_version": {"const": 1},
  "catalog_version": {"type": "string", "pattern": "^\\d{4}\\.\\d{2}\\.\\d+$"},
  "devices": {"type": "array", "items": {"$ref": "#/$defs/device"}},
  "overlays": {"type": "array", "items": {"$ref": "#/$defs/overlay"}}
 },
 "$defs": {
  "grade": {"enum": ["hardware-toggle-proven", "firmware-proven", "live-confirmed", "portal-correlated", "cloud-correlated", "owner-reported", "vendor-documented", "lineage-inferred", "inferred", "asserted-unverified"]},
  "evidence": {"type": "object", "additionalProperties": false, "required": ["grade", "sources"],
   "properties": {"grade": {"$ref": "#/$defs/grade"}, "sources": {"type": "array", "minItems": 1, "items": {"type": "string"}}, "scope": {"type": "string"}}},
  "hexbyte": {"type": "string", "pattern": "^[0-9A-F]{2}$"},
  "range": {"type": "object", "additionalProperties": false, "properties": {"min": {"$ref": "#/$defs/hexbyte"}, "max": {"$ref": "#/$defs/hexbyte"}}},
  "match": {"type": "object", "additionalProperties": false, "required": ["type_code", "power_rating", "fw_prefix"],
   "properties": {
    "type_code": {"type": "array", "minItems": 1, "items": {"type": "integer", "minimum": 0, "maximum": 65535}},
    "power_rating": {"type": "array", "minItems": 1, "items": {"type": "integer", "minimum": 0, "maximum": 15}},
    "fw_prefix": {"type": "array", "minItems": 1, "items": {"type": "string", "pattern": "^[A-Za-z]{4}$"}}}},
  "device": {"type": "object", "additionalProperties": false,
   "required": ["id", "vendor", "model", "match", "family", "capabilities", "firmware_channel", "evidence"],
   "properties": {
    "id": {"type": "string", "pattern": "^[a-z0-9-]+$"}, "vendor": {"type": "string"}, "model": {"type": "string"},
    "aliases": {"type": "array", "items": {"type": "string"}}, "match": {"$ref": "#/$defs/match"},
    "family": {"enum": ["EG4_HYBRID", "EG4_OFFGRID", "LXP", "GRIDBOSS", "UNKNOWN"]},
    "rated_kw": {"type": "number"},
    "capabilities": {"type": "object", "additionalProperties": {"enum": ["yes", "no", "unknown"]}},
    "dsp_variant": {"type": ["string", "null"]}, "firmware_channel": {"type": ["string", "null"]},
    "evidence": {"$ref": "#/$defs/evidence"}}},
  "overlay": {"type": "object", "additionalProperties": false, "required": ["id", "applies", "registers"],
   "properties": {
    "id": {"type": "string", "pattern": "^[a-z0-9./-]+$"},
    "applies": {"type": "object", "additionalProperties": false, "properties": {
      "family": {"type": "array", "items": {"type": "string"}}, "device_id": {"type": "array", "items": {"type": "string"}},
      "fw_prefix": {"type": "array", "items": {"type": "string"}},
      "components": {"type": "object", "additionalProperties": {"$ref": "#/$defs/range"}}}},
    "registers": {"type": "array", "minItems": 1, "items": {"type": "object", "additionalProperties": false,
      "required": ["space", "address", "state", "local_write", "evidence"], "properties": {
       "space": {"enum": ["holding", "input", "battery_input"]}, "address": {"type": "integer", "minimum": 0, "maximum": 65535},
       "bits": {"type": "array", "items": {"type": "integer", "minimum": 0, "maximum": 15}},
       "state": {"enum": ["present", "absent", "different", "unknown"]}, "name": {"type": "string"},
       "scale": {"type": "number"}, "unit": {"type": "string"}, "min": {"type": "number"}, "max": {"type": "number"},
       "local_write": {"enum": ["allowed", "gated", "never"]}, "evidence": {"$ref": "#/$defs/evidence"}}}}}}
 }
}
```

### firmware_versions.schema.json

```json
{
 "$schema": "https://json-schema.org/draft/2020-12/schema",
 "title": "firmware_versions.json", "type": "object", "additionalProperties": false,
 "required": ["schema_version", "catalog_version", "channels"],
 "properties": {
  "schema_version": {"const": 1}, "catalog_version": {"type": "string", "pattern": "^\\d{4}\\.\\d{2}\\.\\d+$"},
  "channels": {"type": "array", "items": {"$ref": "#/$defs/channel"}}
 },
 "$defs": {
  "hexbyte": {"type": "string", "pattern": "^[0-9A-F]{2}$"},
  "channel": {"type": "object", "additionalProperties": false, "required": ["id", "prefixes", "components", "releases"],
   "properties": {
    "id": {"type": "string"}, "prefixes": {"type": "array", "minItems": 1, "items": {"type": "string", "pattern": "^[A-Za-z]{4}$"}},
    "components": {"type": "array", "minItems": 2, "maxItems": 3, "items": {"type": "object", "additionalProperties": false,
      "required": ["name", "holding", "byte"], "properties": {"name": {"enum": ["app", "param", "third"]}, "holding": {"enum": [9, 10]}, "byte": {"enum": ["high", "low"]}}}},
    "releases": {"type": "array", "items": {"$ref": "#/$defs/release"}}}},
  "release": {"type": "object", "additionalProperties": false, "required": ["version", "components", "availability", "encrypted", "notes", "files"],
   "properties": {
    "version": {"type": "string"}, "components": {"type": "object", "minProperties": 2, "additionalProperties": {"$ref": "#/$defs/hexbyte"}},
    "released": {"type": "string", "format": "date"},
    "availability": {"type": "array", "minItems": 1, "uniqueItems": true, "items": {"enum": ["announced", "offered", "observed", "withdrawn"]}},
    "encrypted": {"enum": ["yes", "no", "unknown"]},
    "requires": {"type": "object", "additionalProperties": false, "properties": {"lcd": {"type": "string"}, "from_min": {"type": "string"}, "steps": {"type": "integer", "minimum": 1}}},
    "notes": {"type": "object", "additionalProperties": false, "required": ["summary", "source_url"], "properties": {"summary": {"type": "string", "maxLength": 600}, "source_url": {"type": "string", "pattern": "^https://"}}},
    "files": {"type": "array", "items": {"type": "object", "additionalProperties": false, "required": ["role", "name", "size", "sha256", "hash_scope"],
      "properties": {"role": {"enum": ["app", "param", "third", "lcd", "dongle"]}, "name": {"type": "string"}, "portal_record": {"type": "integer"},
       "size": {"type": "integer", "minimum": 1}, "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
       "hash_scope": {"const": "portal segments concatenated in index order"}, "arch": {"enum": ["arm-thumb2", "c28x", "other"]},
       "load_address": {"type": "string", "pattern": "^0x[0-9A-F]{8}$"}, "dsp_variant": {"type": "string"}}}}}}
 }
}
```

## Appendix C. Example records

Both full example files validated against the schemas. This extract shows one record of each kind.

```json
{
 "schema_version": 1,
 "catalog_version": "2027.01.0",
 "devices": [
  {
   "id": "eg4-12000xp-15kw",
   "vendor": "EG4",
   "model": "12000XP (15 kW revision)",
   "aliases": ["EG4-15KXP", "SNA-US 15K"],
   "match": {"type_code": [54], "power_rating": [7], "fw_prefix": ["ceaa", "CEAA"]},
   "family": "EG4_OFFGRID",
   "rated_kw": 15,
   "capabilities": {"h233_quick_charge": "no", "h234_quick_charge": "unknown"},
   "dsp_variant": null,
   "firmware_channel": "ceaa",
   "evidence": {"grade": "owner-reported", "sources": ["#766", "#893"]}
  }
 ],
 "overlays": [
  {
   "id": "fw/ceaa-0709",
   "applies": {"family": ["EG4_OFFGRID"], "fw_prefix": ["ceaa", "CEAA"], "components": {"app": {"min": "07", "max": "07"}, "param": {"min": "09", "max": "09"}}},
   "registers": [
    {
     "space": "holding",
     "address": 233,
     "state": "absent",
     "local_write": "never",
     "evidence": {"grade": "firmware-proven", "sources": ["eg4_web_monitor#570"]}
    },
    {
     "space": "holding",
     "address": 177,
     "state": "different",
     "name": "generator_rated_power",
     "scale": 1,
     "unit": "W",
     "local_write": "gated",
     "evidence": {"grade": "owner-reported", "sources": ["eg4_web_monitor#893"]}
    },
    {
     "space": "input",
     "address": 171,
     "state": "absent",
     "local_write": "never",
     "evidence": {"grade": "firmware-proven", "sources": ["eg4_web_monitor#818"]}
    }
   ]
  }
 ]
}
```

```json
{
 "schema_version": 1,
 "catalog_version": "2027.01.0",
 "channels": [
  {
   "id": "faab",
   "prefixes": ["FAAB", "fAAB"],
   "components": [{"name": "app", "holding": 9, "byte": "high"}, {"name": "param", "holding": 10, "byte": "low"}],
   "releases": [
    {
     "version": "FAAB-2727",
     "components": {"app": "27", "param": "27"},
     "released": "2026-04-02",
     "availability": ["announced", "offered"],
     "encrypted": "no",
     "notes": {
      "summary": "New England grid profile, RS485 bus on the meter port, charging limits with uneven PV.",
      "source_url": "https://res.solarcloudsystem.com:8443/"
     },
     "files": [
      {
       "role": "app",
       "name": "FAAB-27xx_20260330_App",
       "portal_record": 252,
       "size": 351646,
       "sha256": "db8908362a9843fb9610b90dc753878c93526602108cbf023d6eea41993f2aa8",
       "hash_scope": "portal segments concatenated in index order",
       "arch": "arm-thumb2",
       "load_address": "0x08010000"
      }
     ],
     "requires": {"lcd": "V25"}
    },
    {
     "version": "FAAB-2A2B",
     "components": {"app": "2A", "param": "2B"},
     "released": "2026-10-27",
     "availability": ["announced"],
     "encrypted": "unknown",
     "notes": {
      "summary": "Smart-load time windows, per-window limits, charge and discharge resume settings.",
      "source_url": "https://res.solarcloudsystem.com:8443/"
     },
     "files": []
    }
   ]
  },
  {
   "id": "ccaa",
   "prefixes": ["ccaa", "CCAA"],
   "components": [{"name": "third", "holding": 9, "byte": "low"}, {"name": "app", "holding": 9, "byte": "high"}, {"name": "param", "holding": 10, "byte": "low"}],
   "releases": [
    {
     "version": "ccaa-1E1515",
     "components": {"third": "1E", "app": "15", "param": "15"},
     "released": "2026-06-29",
     "availability": ["announced", "offered", "observed"],
     "encrypted": "unknown",
     "notes": {
      "summary": "Bug fixes, including a possible EPS output interruption. Encrypted firmware update support.",
      "source_url": "https://res.solarcloudsystem.com:8443/"
     },
     "files": []
    }
   ]
  }
 ]
}
```

### Reference resolver

```python
"""Reference resolver. Unknown is a valid answer; it is never turned into 'up to date'."""
def identity(h):
    asc = lambda w: chr(w & 255) + chr(w >> 8)
    return {"type_code": h[19], "power_rating": ((h[0] & 0xFF) >> 5) + (8 if h[1] & 0x100 else 0), "fw_prefix": asc(h[7]) + asc(h[8])}

def resolve_device(cat, h):
    me = identity(h)
    hits = [d for d in cat["devices"] if all(me[k] in d["match"][k] for k in me)]
    return hits[0] if len(hits) == 1 else None            # none or ambiguous: unknown

def installed(channel, h):
    return {c["name"]: (h[c["holding"]] >> 8 if c["byte"] == "high" else h[c["holding"]] & 255) for c in channel["components"]}

def latest(fw, device, h, lcd_version=None):
    """Return (state, release). state: 'update', 'current' or 'unknown'."""
    ch = next((c for c in fw["channels"] if device and c["id"] == device["firmware_channel"]), None)
    if not ch: return "unknown", None
    have = installed(ch, h); best = None
    for r in ch["releases"]:
        want = {k: int(v, 16) for k, v in r["components"].items()}
        if set(want) != set(have) or "offered" not in r["availability"] or "withdrawn" in r["availability"]: continue
        if best is None or all(want[k] >= int(best["components"][k], 16) for k in want): best = r
    if best is None: return "unknown", None
    want = {k: int(v, 16) for k, v in best["components"].items()}
    if want == have: return "current", best
    if all(want[k] >= have[k] for k in want): return "update", best
    return "unknown", None                                 # installed is newer or mixed: the catalog is behind
```

## Appendix D. Server0 scripts

Both are read-only towards devices. The first talks to the portal. The second works offline.

### fw_meta.py

```python
"""Wrap the repo downloader and keep what it discards: addresses, portal metadata, hashes.
usage: fw_meta.py REPO_SCRIPTS_DIR OUT_DIR [DEVICE_TYPE ...]
Writes OUT_DIR/<recordId>.json next to the .bin files, and OUT_DIR/list_<type>.json with every list field. Talks to the portal only; never to a device."""
import asyncio, base64, hashlib, json, sys, zlib
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import download_inverter_firmware as d

out = Path(sys.argv[2]); types = sys.argv[3:] or list(d.DEVICE_TYPES)
KNOWN = {"6e142537": "FAAB-2727 App", "d46b813d": "Para375 (18kPV)", "7f083496": "Para075 (FlexBOSS21)"}
T = []
for i in range(256):
    c = i << 24
    for _ in range(8):
        c = ((c << 1) ^ 0x04C11DB7 if c & 0x80000000 else c << 1) & 0xFFFFFFFF
    T.append(c)

def crc_mpeg(b):                       # CRC-32/MPEG-2, the STM32 hardware CRC default
    c = 0xFFFFFFFF
    for x in b:
        c = ((c << 8) & 0xFFFFFFFF) ^ T[(c >> 24) ^ x]
    return c

def words(b, order):
    b = b + b"\xff" * (-len(b) % 4)
    return [int.from_bytes(b[i:i + 4], order) for i in range(0, len(b), 4)]

def candidates(b):
    swapped = b"".join(w.to_bytes(4, "big") for w in words(b, "little"))
    yield "crc32", zlib.crc32(b); yield "crc32-noxor", zlib.crc32(b) ^ 0xFFFFFFFF
    yield "crc32-mpeg2", crc_mpeg(b); yield "crc32-mpeg2-wordswapped(STM32)", crc_mpeg(swapped)
    yield "adler32", zlib.adler32(b); yield "sum8", sum(b) & 0xFFFFFFFF
    for o in ("little", "big"):
        s = sum(words(b, o)) & 0xFFFFFFFF
        yield f"sum32-{o}", s; yield f"negsum32-{o}", -s & 0xFFFFFFFF
    for h in ("md5", "sha1", "sha256"):
        g = hashlib.new(h, b).digest()
        yield h + "-first4", int.from_bytes(g[:4], "big"); yield h + "-last4", int.from_bytes(g[-4:], "big")

orig_list = d._list_firmware
async def keep_list(session, base, kind):
    rows = await orig_list(session, base, kind)
    out.mkdir(parents=True, exist_ok=True); (out / f"list_{kind}.json").write_text(json.dumps(rows, indent=1, default=str))
    return rows
d._list_firmware = keep_list

orig = d._fetch_image
async def keep(session, base, rid):
    meta, chunks, addrs = await orig(session, base, rid)
    if not chunks or set(chunks) - set(addrs):
        print(f"    record {rid}: no data or missing addresses, no sidecar"); return meta, chunks, addrs
    data = {i: base64.b64decode(chunks[i]) for i in sorted(chunks)}
    bpa = 2 if d._classify(chunks, addrs)[0].startswith("C28x") else 1   # bytes per address
    segs = []
    for i, b in data.items():
        if segs and segs[-1]["addr"] + segs[-1]["bytes"] // bpa == addrs[i]: segs[-1]["bytes"] += len(b)
        else: segs.append({"addr": addrs[i], "bytes": len(b)})
    flat = b"".join(data.values()); views = {"all": flat, "without last 4": flat[:-4]}
    base0 = min(addrs.values()); span = max((s["addr"] - base0) * bpa + s["bytes"] for s in segs)
    if span <= 8 << 20:
        for fill in (0xFF, 0x00):
            m = bytearray([fill]) * span
            for i, b in data.items():
                o = (addrs[i] - base0) * bpa; m[o:o + len(b)] = b
            views[f"gaps filled {fill:02x}"] = bytes(m)
    want = dict(KNOWN)
    if isinstance(meta.get("crc32"), str): want[meta["crc32"].lower().removeprefix("0x").zfill(8)] = "portal crc32 field"
    elif isinstance(meta.get("crc32"), int): want[f"{meta['crc32'] & 0xFFFFFFFF:08x}"] = "portal crc32 field"
    hits = sorted({f"{want[k]} = {n} over {v} ({e})" for v, b in views.items() for n, x in candidates(b)
                   for e, k in (("BE", f"{x:08x}"), ("LE", x.to_bytes(4, 'little').hex())) if k in want})
    side = {"recordId": rid, "portal_metadata": meta, "bytes": len(flat), "sha256": hashlib.sha256(flat).hexdigest(),
            "chunks": len(data), "bytes_per_address": bpa, "segments": segs, "last4_hex": flat[-4:].hex(),
            "zlib_crc32": f"{zlib.crc32(flat):08x}", "digest_hits": hits}
    out.mkdir(parents=True, exist_ok=True); (out / f"{rid}.json").write_text(json.dumps(side, indent=1, default=str))
    print(f"    record {rid}: {len(flat):,} B, {len(data)} chunks, last4={flat[-4:]!r}, digest hits: {hits or 'none'}")
    return meta, chunks, addrs
d._fetch_image = keep
sys.exit(asyncio.run(d.run(types, out, False)))
```

### ota_pcap_check.py

```python
"""Check the derived OTA frame format against a real capture. Offline, read-only.
usage: ota_pcap_check.py REPO_SCRIPTS_DIR CAPTURE.pcap [CAPTURE.pcap ...]
Prints no serials. Exit 0 only if every record passes."""
import sys, struct, zlib, contextlib, io
sys.path.insert(0, sys.argv[1])
import extract_firmware_from_pcap as x

def crc(d, c=0xFFFF):
    for b in d:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ (0xA001 if c & 1 else 0)
    return c

bad = 0
for path in sys.argv[2:]:
    with contextlib.redirect_stdout(io.StringIO()):
        frames, _, _ = x.parse_pcap_frames(path)
    seen, passes, h21, acks, others = set(), [], [], {}, {}
    for direction, frame in frames:
        r = x.extract_modbus_data(frame)
        if r is None:
            continue
        fn, md = r
        if fn in (0x21, 0x22, 0x23) or fn & 0x80:
            ok = crc(md[:-2]) == int.from_bytes(md[-2:], "little")
            key = (direction, hex(fn), len(md))
            n, g = others.get(key, (0, 0)); others[key] = (n + 1, g + ok)
            bad += not ok
        if fn == 0x21 and direction == "c2d" and md not in seen:
            seen.add(md); passes.append({"id": md[12:16], "n": struct.unpack_from("<H", md, 16)[0], "dig": md[18:22], "c": {}})
        elif fn == 0x22 and direction == "c2d" and passes:
            seq, typ, ln, addr = struct.unpack_from("<HBHI", md, 12)
            data = md[21:-2]
            if ln != len(data) + 4: bad += 1
            passes[-1]["c"].setdefault(seq, (typ, addr, data))
        elif fn == 0x22 and direction == "d2c":
            acks.setdefault(md[14:-2].hex(), 0); acks[md[14:-2].hex()] += 1
        elif fn in (0x03, 0x06) and len(md) >= 18 and struct.unpack_from("<H", md, 12)[0] == 21 and fn == 0x06:
            h21.append((direction, hex(struct.unpack_from("<H", md, 14)[0])))
    print("==", path.rsplit("/", 1)[-1])
    print("  frames (direction, function, length): (count, CRC ok)", others)
    print("  H21 writes:", h21, " ACK status bytes:", acks)
    if not passes or not any(p["c"] for p in passes):
        print("  FAIL: no OTA pass parsed (the repo parser only recognises a dongle on 10.0.0.0/8)"); bad += 1; continue
    for p in passes:
        c = p["c"]; ids = sorted(c); img = b"".join(c[i][2] for i in ids)
        bad += ids != list(range(1, p["n"] + 1))
        z = zlib.crc32(img); body = zlib.crc32(img[:-4])
        dig = {"LE": int.from_bytes(p["dig"], "little"), "BE": int.from_bytes(p["dig"], "big")}
        hit = [f"{a}/{e}" for a, v in (("crc32(all)", z), ("crc32(all but tail)", body)) for e, d in dig.items() if d == v]
        print(f"  pass id={p['id']!r} announced={p['n']} got={len(ids)} complete={ids == list(range(1, p['n'] + 1))} bytes={len(img)}"
              f" types={sorted({hex(v[0]) for v in c.values()})} first=0x{c[ids[0]][1]:08X} last=0x{c[ids[-1]][1]:08X}"
              f" tail==id:{img[-4:] == p['id']} digest={p['dig'].hex()} digest match: {hit or 'none'}")
sys.exit(bool(bad))
```
