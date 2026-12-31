# Log

Dated record of what has been done to this wiki and why. This is the OKF v0.2 `log.md`
for the bundle: date groups headed `## YYYY-MM-DD`, **newest first**. Each entry under a
date is a `### <op> | <subject>` heading followed by prose. Within a date, the most recent
entry comes first.

**Reading recent history.** The first entries in the file are the newest:

```
grep -m 5 '^### ' log.md                 # the five most recent operations
grep -E '^##+ ' log.md | head -12        # the same, with their dates
```

**Operations.** `ingest`: a source was read and filed into pages. `query`: a question was
answered from the wiki and the answer was worth keeping. `lint`: a health pass over the
wiki itself. `build`: structural work on the wiki's own scaffolding. `repin`: a page's
`verified-against:` pin moved with no change in its claims.

**Rules.** Add new entries at the top, under today's date heading (create the heading if it
is not already the first one). Never rewrite an entry: a wrong entry gets a later
correcting entry, because the sequence is the value. Refer to other entries by date and
subject, never as "above" or "below". Record what changed and *why it was wrong before*.
The reasoning is the durable part, and several entries exist only because a plausible
answer turned out to be unsound. Keep entries short and link the pages that changed.

## 2026-12-31

### ingest | An LXP-LB-BR has two PV inputs (#853)

Type code 44 alone could not settle this, because an 18kPV with three PV inputs reports it too (#728), and the earlier
diagnostics had no PV power. Two cloud-only units now show PV1 and PV2 producing in daylight with PV3 at 0-0.1 V, the
data sheet lists two MPPTs, and the product code in the serial number differs (`0T`, against `67` on that 18kPV). The
PV3 lifetime yields of 3.0 and 4.5 kWh, against about 5000 kWh for PV1 and PV2, are noise. `utils.py` → `is_lxp_lb_br`
needs type code, firmware and product code together. It has its own answer, as `is_12kpv` does, because
`two_pv_inputs` also selects the consumption formula of a 12000XP. [DATA_MAPPING.md](../docs/DATA_MAPPING.md) has the
rule.

## 2026-12-25

### ingest | 3.6.0-beta.1 on pylxpweb 0.11.0

The pin moves from 0.10.0 to 0.11.0. In 0.11.0 a 12kPV has two PV strings, `detect_features()` tries again after a
failed read of the type code, and the AC charge energy is checked like the other energy counters. The workaround
for #767 stays, and its tests no longer assert the session-long cache of 0.10.0. `InverterEnergyData` has 11
lifetime fields, not 8 ([DATA_MAPPING.md](../docs/DATA_MAPPING.md)). Tested with recorded data and simulated
devices only.

Two limits changed with it. A wrong lifetime total no longer stops the energy values until a restart
(pylxpweb#508), and cloud batteries are dropped after an empty list (pylxpweb#505), so the notice of #836 now also
appears when the old inverter has no battery left. [diagnostics-repairs.md](10-integration/diagnostics-repairs.md)
has the gap that remains.

### ingest | PV Charge Priority stop values are registers 75 and 201 (#617)

An earlier reply in #617 named register 144 as a candidate for the stop voltage, because it held the same number.
That is the floating voltage. The portal's own key for register 201 is `_12K_HOLD_CHARGE_FIRST_VOLT`, and the values of
two units fit. H75 goes from `lineage-inferred` to `portal-correlated` and H201 is new in
[registers.md](40-hardware/registers.md). Both are shown read-only; what a write does is unproven.

### ingest | The portal's name for register 99 (#626)

The read-only register 99 sensor looked for the cloud name in pylxpweb's canonical table, and a test compared the
two, so both agreed and both were wrong. Recorded portal reads return `HOLD_LEAD_ACID_CHARGE_VOLT_REF`. The test now
checks the names against those recordings. The portal also sends decimals (`57.4`, and `6.5` for register 22 of a
12000XP), which the integer parser refused. The H22 and H99 rows of [registers.md](40-hardware/registers.md),
[entities-identity-availability.md](10-integration/entities-identity-availability.md) and
[DATA_MAPPING.md](../docs/DATA_MAPPING.md) are corrected. What register 99 does is still unproven.

## 2026-12-24

### ingest | Options flow without a loaded entry (#876)

The settings step read `runtime_data` directly, so it raised `AttributeError` exactly when an owner may need it:
after a failed setup. [config-flow.md](10-integration/config-flow.md) §9.1 has the new rule. A changed control
mode is refused instead of stored, because the stored value is what the form shows when the live one is unknown.
The first version checked only whether `runtime_data` exists. A review showed that a setup retry can finish while
the form is open, and that a mode the owner never touched could then be written.

### ingest | A 12kPV has two PV inputs

pylxpweb 0.11 sets two PV strings for type code 2092 with power rating 2, which would have left the existing PV3
sensors of a 12kPV behind without a notice. `utils.py` → `is_12kpv` has its own answer instead of joining
`two_pv_inputs`, because that one also selects the consumption formula of a 12000XP (#659). An 18kPV shares the
type code, so a local entry that stores the default model name 18KPV shows PV3 until the first live read, and
afterwards only if the registry still has it. [DATA_MAPPING.md](../docs/DATA_MAPPING.md) has the rule. The two
inputs come from the spec sheet; no 12kPV was read for this.

### ingest | A notice for a battery that moved to another inverter (#836)

`battery_moves.py` compares the battery serial numbers under each inverter. A move needs a read of both that
succeeded since the last count, because a failed or carried-forward read of the old inverter looks the same as a
missing battery. Nothing is renamed: the new device appears with the first read, before anything is confirmed, so
both sets practically always exist, and history is never deleted automatically. The duplicate path of
`battery_migration.py` deletes entities and is not used. While HA runs, the old inverter's last values are carried
for up to 6 hours, and the notice waits for that. [diagnostics-repairs.md](10-integration/diagnostics-repairs.md)
has the rule. Tested with simulated inverters only.

### ingest | No quick-charge status read after a failed poll read (#794)

On a mute dongle the H233/H234 status read waited out a second response timeout right after the poll read had
timed out. It is now skipped until a poll read succeeds; a status read from the cloud still runs.
[data-flow-by-mode.md](10-integration/data-flow-by-mode.md) has the rule. Tested with a simulated transport only.

### ingest | Options flow links to the device sample form

To report a model, an owner had to look up every value by hand. The options menu now offers a link that fills
in the pylxpweb form, so [config-flow.md](10-integration/config-flow.md) names two more steps. A link was
chosen over automatic reporting because the owner sees every value and sends it themselves. The prefill depends
on the field ids of a form in the other repository, and no test here can see a rename there.

### ingest | Writes by register address check the device type (#846)

[controls-and-writes.md](10-integration/controls-and-writes.md) said that PV Input Mode, the schedule times,
Start Charge Power Threshold and the smart port options are written even when an address leads to the wrong
type of device. They now read H19 in the bus turn of the write and refuse. Writes by name outside the
GridBOSS's own registers (H21, H22) still pass, so that part stays. Simulated devices only.

### ingest | A 12000XP's consumption comes from load-side counters (#659)

The energy balance counts conversion and standby losses. Inverter + EPS + import − export − AC charge gives
the portal's `totalUsage` to 0.1 kWh on three 12000XP units: the December diagnostics in #659, and two units in
#730, where one Home Assistant read them locally and through the portal at the same time. Earlier entries
looked at EPS alone, so they found no substitute for the balance. The formula applies only to units recognized
as a 12000XP, because no 6000XP or SNA PRO-EU was compared with the portal.
[data-semantics.md](10-integration/data-semantics.md#433-a-12000xps-consumption-uses-load-side-counters-659)
also has the lifetime offset, which stops Home Assistant from taking the lower value for a meter reset.
Earlier versions of PR #776 decided the offset only once, so a wrong type code at one start, or a parallel group
whose entry changed between LOCAL and HYBRID, added false energy or stood still. The record now has the formula,
and groups keep the balance in both modes. All three units run ceaa-0709 and exported nothing, so the export term
is untested. Not run on hardware.

### ingest | The device page follows the live firmware version (#835)

[architecture.md](10-integration/architecture.md) step 8 wrote the version once, at the end of setup. A local
entry has only its stored version then, so the page went back to the old one at every start. A listener now
corrects it after a live read, and the stored version no longer replaces one that the page already shows.
Tested with simulated devices only.

### ingest | H160 is the AC charge start SOC on an 18kPV with type code 44 (#859)

One owner's local read of H160 and the portal's "Start AC Charge SOC(%)" are both 88, so
[registers.md](40-hardware/registers.md) has a row for that unit. The control's row in `control_families.py`
now has `shown_with`, a feature from `utils.py` → `FIRMWARE_RULES`. It adds a control without allowing a local
write, because no write was recorded there. `no_eps_apparent_power_per_leg` could not be used: the first poll
sets it for every unit with code 44. The parameter read in `coordinator_local.py` has its own family check, and
without a change there the value stayed unknown on entries without the cloud. The portal page shows nothing
about the peak shaving, generator and off-grid schedules, so those stay hidden on code 44.

### ingest | The cloud forms ask for the server (#856)

The address field was filled in with EG4's server, so a Luxpower owner who overlooked it sent their login to
EG4, and an `http://` address was accepted without a warning.
[config-flow.md](10-integration/config-flow.md) said nothing about the server; section 4.0 now does. Checked
with the config flow tests; the form was not opened in a running Home Assistant.

### ingest | EPS energy per leg depends on the model (#852), midnight fix seen live (#779)

[registers.md](40-hardware/registers.md) named I133-I138 as energy per leg on all models. That is right on the
12000XP, where the legs add up to the whole-inverter counter. On two 18kPVs, a FlexBOSS21 and an LXP-LB-BR, each leg
shows the whole output. The changelog of 3.5.2 said this of all inverters checked, because the 12000XP diagnostics
already attached to older issues had not been looked at.
[data-semantics.md](10-integration/data-semantics.md) now records one
midnight on a live system with the #780 fix; until then only simulated inverters had shown that it works.

## 2026-12-23

### ingest | 3.5.2 is the stable release of the 3.5.2 betas, on pylxpweb 0.10.0

New since beta.11: Smart Load Power on hybrid entries (#858), the firmware retry (#850) and the device name of
old local entries. [data-flow-by-mode.md](10-integration/data-flow-by-mode.md) said that only the off-grid
family has the backup-output split; the other families have `smart_load_power`, and that value stood still on
hybrid entries. pylxpweb 0.10.0 refuses a redirect to another server, so the test for #861 now expects no
connection attempt. The upgrade from v3.5.1 and the way back were tested with simulated inverters only. One
hybrid system ran beta.11; nothing newer was tried on hardware.

### ingest | Extra pins in the test constraints

pymodbus 3.17.0 renamed a class that Home Assistant's modbus integration imports, so a fresh test
environment failed until #860 pinned the version that Home Assistant pins.
[quality-gates.md](50-operations/quality-gates.md) named only two of the five extra pins; it now names
all of them and the tests that check them. `docs/DEVELOPMENT.md`, `AGENTS.md` and `tests/run_tests.py`
installed the test requirements without a constraints file, so they missed every pin.
[dev-environment.md](50-operations/dev-environment.md) called the procedure in `docs/DEVELOPMENT.md`
historical; both now give the same commands.

### ingest | 3.5.2-beta.11 ships the family clean-up on pylxpweb 0.10.0b26

#845 had already moved the library pin, so the release change is the integration version, the changelog and
this entry. Visible changes since beta.10: #847 (old local entries, phase step), #840 (PV3 of the 12000XP),
#848 (type code 44 with FAAB-27), #849 (12000XP load energy), #845 (settings that can be unknown), #823 (PV
input mode of the LXP-LB-BR), #826 (firmware version) and #831 (hourly read of local entries). The other
changes leave every snapshot in `tests/fixtures/product_baseline` as it was. Nothing was tried on hardware.

## 2026-12-22

### ingest | Load Energy is not available locally on ceaa-0709 (#818)

I171-I173 are missing in that firmware, but the inverter answers 0, and the integration showed it. The rule
is in `utils.py` → `FIRMWARE_RULES`, and it covers HYBRID too. A test with a real recorder shows why the
portal's total is not used there: after a recorded 0.0, Home Assistant adds all of it to the statistics, even
after a gap. [registers.md](40-hardware/registers.md) said that Load Energy shows 0.0 kWh; corrected.

### ingest | Type code 44 with FAAB-27 has no EPS apparent power per leg (#728)

Some 18kPVs report code 44, so their family is `LXP`, but their FAAB-27 image fills I131 and I132 like every
FAAB-27 hybrid: a directional power and a counter (#548). `utils.py` → `FIRMWARE_RULES` now holds the rules
that need type code and firmware together: this one and the two PV inputs of the 12000XP. The registry cleanup
needs a firmware version from a live read, because nothing refreshes the version in the config entry. For the
same reason a local unit with code 44 gets the two sensors only after its first live read. Not covered:
FAAB-25, which nobody has decoded.

### ingest | A 12000XP has two PV inputs (#821)

`utils.py` → `has_two_pv_inputs` recognizes it by type code 54 or 2102 plus CEAA firmware, and the features
then say `pv_string_count` 2 instead of pylxpweb's fallback of 3. The type code alone is not enough: 54 may
cover other units. The 6000XP (CCAA) keeps PV3, because only its spec sheet says two. The coordinator
remembers the answer for each serial, starting from the config entry, and only a type code and a firmware
version that were both read replace it. While nothing is known PV3 stays, except before the first live read
of a local entry, when it waits.

### ingest | Old local entries store the live type code

A version 1 local entry never had a type code, so its first refresh after every start built the sensors of
every model. `coordinator_local.py` → `_confirm_type_code` now stores the code after a second matching read,
with its family and the firmware version. [data-semantics.md](10-integration/data-semantics.md) §2.1.2 said
that such entries are left alone. They have no phase setting either, and the phase of an existing inverter
could not be changed: Reconfigure has a step for it now.

### ingest | pylxpweb 0.10.0b26 and settings that can be unknown (#827, #833)

pylxpweb now reports a setting that is missing from the portal's answer as missing, not as 0, off or 10 %.
`tests/test_missing_settings.py` covers the seven entities that can therefore show unknown. The library also
refuses a named write for the wrong kind of device, and `utils.py` imports that error instead of looking it
up; [controls-and-writes.md](10-integration/controls-and-writes.md) said the branch has no effect yet. It now
also lists what the guard does not check: writes by register address.

### ingest | Every inverter control is in the table of families

The four selects were the last ones. Their rows decide who gets them; their write paths keep their own
checks, and tests compare the two. [data-semantics.md](10-integration/data-semantics.md),
[architecture.md](10-integration/architecture.md) and [README.md](README.md) no longer speak of controls
without a row, except for GridBOSS.

### ingest | The clear-schedule buttons are in the table of families

Same change as for the schedules, numbers and switches, for the two buttons in `button.py`. Selects are
the only inverter controls left without rows. [data-semantics.md](10-integration/data-semantics.md) and
[architecture.md](10-integration/architecture.md) say so.

### ingest | The families of the inverter switches are in the same table

`is_family_control_supported`, `supports_grid_sellback` and `_supports_eps_battery_backup` are gone; their
rules and reasons are now rows in `control_families.py`. Two of them kept a control when the family was
unknown, and one guessed from the model name, but no such device ever got that far: it gets no controls.
[data-semantics.md](10-integration/data-semantics.md) and [README.md](README.md) still warned that an
unidentified device gets every control, which has been wrong since `is_supported_control_model` fails
closed. [controls-and-writes.md](10-integration/controls-and-writes.md) and
[architecture.md](10-integration/architecture.md) name the new place. No switch or write changed.

### ingest | The families of the numbers are in the same table

`number.py` no longer decides by itself which family gets a number or may write it locally; each number has
a row in `control_families.py`. [data-semantics.md](10-integration/data-semantics.md),
[controls-and-writes.md](10-integration/controls-and-writes.md) and
[architecture.md](10-integration/architecture.md) now point there. No family gained or lost a number or a write.

### ingest | The families of the schedules are in one table

`ScheduleTimeSpec.gate` is gone. `control_families.py` now says which families get a schedule and which
may write it locally; [data-semantics.md](10-integration/data-semantics.md) has it in the gate inventory,
and [controls-and-writes.md](10-integration/controls-and-writes.md) and
[architecture.md](10-integration/architecture.md) name it. No family gained or lost a schedule or a write.

### ingest | The write router stops at pylxpweb's wrong-device error (#827)

[controls-and-writes.md](10-integration/controls-and-writes.md) said that every `HomeAssistantError`
from a local write leads to the cloud write. One no longer does: pylxpweb's refusal of a setting that
belongs to the other kind of device (GridBOSS or inverter), because that setting is wrong on every
route. The page also says what this does not cover: writes that go straight to the cloud, such as the
GridBOSS smart port mode in hybrid mode.

### ingest | LXP-LB-BR on EAAB-2A2B: the select shows H20's low byte as the mode (#798)

`utils.py` → `displayed_pv_input_mode` gives the select a mode for raw 0x0200-0x0207 on type code 44
with firmware EAAB-2A2B, and for nothing else. It is for display only: every write check still uses
`decode_pv_input_mode` on the whole word, so local writes stay refused, and cloud-only entries see
the portal's plain value. The conditions are where this was seen, not a cause: one unit went through
all eight modes and a second one at the site reads 0x0200. In hybrid mode the select keeps an
unrecognized local word until a newer local read, so its mode is shown only while the cached value
agrees; a mode changed in the portal gives unknown, not the old mode.

Follow-up to the 2026-12-22 entry on this site's low byte, which said nothing about other firmware.
The older diagnostics in #603 show the same two units on EAAB-2728 with a plain 0 in H20 and the
same parallel and phase settings. So the firmware update is the likely source of the 0x02, not the
wiring. That is not proven: battery sharing (on to off) and H180 (100 to 0) changed the same way on
both units, and several charge and discharge settings changed too.

### lint | Two 3.5.2-beta.10 statements were too broad

The 2026-12-22 entry on the beta.10 release says the dongle write path has not been tried on
hardware. The reporter of #798 did use an earlier version of it on a real LXP-LB-BR with beta.8
(wrote 0, read back 512). What is untested is beta.10's verified write. The changelog also said
betas up to beta.9 allowed off-grid changes without the limits beta.9 already had: only over a WiFi
dongle or on a cloud-only entry. The changelog is corrected.

### ingest | Constants that nothing used are gone from the module table

[architecture.md](10-integration/architecture.md) listed `ENTITY_PREFIX` as something `const/brand.py`
provides. No code read it: Home Assistant builds the entity IDs. It was removed, with other unused names.

### ingest | The model families share register addresses, not limits, units or names (pylxpweb #468, #454)

The pages said "all" or "supported" for several registers whose evidence came from EG4 hybrids only,
and the refuted-claims table said H66 is not a percentage without naming a family. **On off-grid
models percent fits H66 better**: portals show 100 there and the XP images refuse 101 and above. It
is still open ([#817](https://github.com/joyfulhouse/eg4_web_monitor/issues/817)). I171-I173 were scoped
to all inverters, but the decoded 12000XP image does not have them (nor I30 and I44-I45) and the unit answers 0
([#818](https://github.com/joyfulhouse/eg4_web_monitor/issues/818)).

[registers.md](40-hardware/registers.md#what-the-model-families-share) now has the shared addresses,
the units and value names that differ, H20 per model, and the registers the XP images can't write. It
links to pylxpweb's `FAMILIES.md` for the full lists. The LXP-LB-BR high byte `0x02` is not
fixed for the model: the same two units read 0 on older firmware, so it came with the update or a
setting changed since. LXP-EU 12K units follow the hybrid scales in six registers,
and LXP-LB 10K units in five.
[gridboss.md](40-hardware/gridboss.md#a-separate-register-set) says that the GridBOSS has its own
register set. [firmware-re.md](40-hardware/firmware-re.md) no longer says that no 6000XP image was
decoded. [models-and-scaling.md](20-pylxpweb/models-and-scaling.md) and
[controls-and-writes.md](10-integration/controls-and-writes.md) warn that the library and the AC
charge power control use one unit for every family.

The counted ledger keeps its claims and grades. Outside it, the 6000XP ARM image went to
`firmware-proven` in firmware-re.md, because it has been decoded. Limits: one or two firmware versions
per model, no LXP image, no trace of what the DSP does with H20 or H66, and no XP tested live.

### ingest | H20 on EG4 off-grid inverters: hybrid mode names don't fit the 12000XP, so no writes (#815)

The 2026-12-21 entry let off-grid units take 0, 1, 2 and 4 locally, because Luxpower's protocol
lists them as no PV, PV1, PV2 and two separate inputs. **That was wrong for the 12000XP, and
probably for the 6000XP.** The list is Luxpower's general one and names no XP. Static analysis
(pylxpweb #454 `FIRMWARE.md`) of one 12000XP image (CEAA-05) shows its own menu, indexed by H20: 0
"DC source input", 1 and 2 "NULL", 3 "Same for 2 MPPTs", 4 "PV1,PV2,independent". It and one 6000XP
image (CCAA-xx15) accept 0-4 over Modbus, refuse 5 and above, and have a settings check that turns 1
or 2 into 4, so a readback right after writing 1 or 2 would have matched and then stopped being
true. Cloud-only entries had no per-model limit and could send any of the eight.

`verified-against-code`: `select.py` → `EG4PVInputModeSelect._refuse_off_grid` refuses every change
on the family, local and cloud; `utils.py` → `pv_input_mode_local_refusal` refuses again on the bus.
Names shown: the menu's for CEAA firmware, otherwise only 4, on which that menu and Luxpower's list
for two-input models agree. 4 was read raw on 12000XPs (#730) and an SNA PRO-EU (#760). Limits: one
12000XP and one 6000XP firmware version, no text in the 6000XP image (so its names are inferred),
nothing known about the DSP, no other SNA firmware read (the PRO-EU's included), and no XP was
tested.

### ingest | 3.5.2-beta.10 ships #812, #816 and #819 on pylxpweb 0.10.0b25

#812 had already moved the library pin from 0.10.0b24 to 0.10.0b25 in `manifest.json` and
`tests/requirements-test.txt`, after the published package was verified, so the release change is
the integration version, the changelog and this entry. 0.10.0b25 declares the same `requires_dist`
and `requires_python` as 0.10.0b24. Runtime changes since beta.9 are all in #812, #816 and #819;
#806, #808, #810, #811 and #813 are CI, comments and wiki. Pages that cite an earlier library pin
record what was checked at that pin and are not repinned. Hardware evidence: one 18KPV, H20 written
through the cloud portal only (pylxpweb #454 `LIVE-WRITES.md`). The dongle write path has not been
tried on hardware.

#819 repaired what #812's pin move broke: 0.10.0b25 always passes `single_attempt` to
`client._request`, and the coordinator's `CloudRequestLimiter.request`, which replaces that method,
listed its options and lacked this one. Every portal `write_parameter` raised `TypeError` and sent
nothing. #812's tests missed it because their client had no limiter, or `write_parameter` was
mocked. They now use the limiter, and a test sends every option of the installed `_request` through
it. No published version had the bug.

### ingest | H20 on one LXP-LB-BR site: the low byte is the mode, 0x02 above it is unexplained (#798)

The reporter set all eight modes in the portal and read raw 0x0200-0x0207 back through the integration,
the low digit matching the mode each time (reported in #798; the attached diagnostics show 512 on one
unit and 519 on the other). Both units report type code 44 and firmware EAAB-2A2B, and run in parallel.
This answers what the 2026-12-21 entry left open for the low byte at this site; the report doesn't
say whether both units went through all eight modes. It doesn't explain the 0x02, which stayed
constant, so nothing shows that writing it back unchanged is right, or that other wiring or models
have it. The reporter's two cloud-only units show the portal's decoded value,
which can't tell. Their screenshot of the portal's list for this model reads 0 NO PV, 1 PV1, 2 PV2,
3 PV3, 4 PV1&2, 5 PV1&3, 6 PV2&3, 7 PV1&2&3: the "12K hybrid" list of the three in the 2026-12-21
entry. That ties a list to this model in the portal; it doesn't show what the firmware does with it. Decoding and the local-write refusal are unchanged.

## 2026-12-21

### ingest | H20 writes: Modbus stays refused, LXP needs FAAB-27, portal writes are sent once (#798)

Follow-up to today's entry on H20 reading 512. pylxpweb #453 tried a single-attempt Modbus
write so that Modbus-connected inverters could be allowed. Review showed a buffered frame can
still leave after the call has ended (serial output paused, on both backends), so #453 is an
unmerged draft and Modbus TCP/RS485 stay refused. That replaces "until pylxpweb offers a
single-attempt write" as the condition: it must also not send late.

Local writes now depend on the model (`verified-against-code`: `utils.py` →
`pv_input_mode_local_refusal`). LXP is refused unless the firmware read in the same transaction is
`FAAB-27xx`: static analysis of one FAAB application 0x27 image shows H20 there is exactly 0-7
(pylxpweb #454 `FIRMWARE.md`; that image only). That keeps 18kPVs that report type code 44 (#728,
`fAAB-2727`). Elsewhere on LXP the value's meaning is open: BR units read 512, and three published
lists disagree (two-string, "12K hybrid", three-phase TriP) with nothing tying one to a type code.
US units can't be told from BR ones, because the portal labels a BR unit "LXP-LB-US 10K" too (#798).
Off-grid models accept 0, 1, 2 and 4, the two-string values whose meaning matches the labels.
**Correction to how pylxpweb's `LXPUS810K_43XXXXXX94` capture reads:** its masked serial is the
one in pylxpweb #121, whose owner calls the unit an LXP-LB-BR, so it is not evidence about US
units. Its H20 of 0 is the portal's decoded value, not a raw word. In #798 the portal shows "No PV"
while the raw word is 512, so that 0 says nothing about the layout on its firmware.

**A dongle reply does not identify its request.** pylxpweb 0.10.0b24 resent a request on the same
socket after a mismatched reply, so one stray frame made replies lag, and an H20 reply from one call
could pass for the next call's read or readback (reproduced offline in #812's review). An earlier
version of #812 opened a new connection for each write; review showed that was not enough, because
the lag can start within the call and another transport can keep the old socket open. pylxpweb #465
fixes it at the source: no request is sent on a socket that still owes a reply. This assumes that the
dongle does not answer on a new socket what was asked on the old one, and that no stray arrives for
the same serial, function and register. Neither was checked on hardware.

**Portal writes (cloud-only entries).** pylxpweb repeats a portal write after a transient error by
default, although the first may have been applied. H20 now uses `single_attempt=True`. That call does
not log in again when the portal rejects the session, so an uncached read of H20 comes first: it
renews the session, and its value must be a known mode. It is the portal's decoded value, so on
LXP-LB-BR it can read 0 while the raw word is 512; as before, that does not block a portal write,
because the portal encodes the register itself.

A matching same-lease readback is the only success; a lost acknowledgement or readback raises as
an unknown outcome. There is still no cloud fallback on HYBRID entries. The portal can return raw
register words, but their freshness was shown on one 18kPV with its dongle online, and a dongle
that fails locally is usually the portal's path to the inverter too.

### ingest | pylxpweb's consolidated register map is linked from the keeper

pylxpweb #457 (`42aafa1`) merged two independent register maps and two sets of live, read-only
observations into one graded map. [registers](40-hardware/registers.md) now links it and says how to
use it: as leads, with its own grade vocabulary, and never as proof that a write is safe. No row or
grade on the keeper changed, and the two have not been compared row by row.

### ingest | 3.5.2-beta.9 ships #799, #800, #801 and #802 on pylxpweb 0.10.0b24

The prerelease moves the library pin from 0.10.0b23 to 0.10.0b24 in `manifest.json` and `tests/requirements-test.txt` together. 0.10.0b24 declares the same `requires_dist` and `requires_python` as 0.10.0b23, so no other requirement moved. Its user-visible library fixes are pylxpweb #441 (BMS-derived runtime fields carried from the last accepted runtime when the 80-112 group fails) and #442 (a request racing `LuxpowerClient.close()` raises `LuxpowerSessionClosedError`, a `LuxpowerConnectionError` subclass, so existing connection-error handling covers it). Integration changes since beta.8: #799 (PV Input Mode fails closed, #798), #800 (clock observer families, #728), #801 (DeviceInfo attribute access, #796), #802 (#785/#786 tests and register accounting) and #803 (temporary habluetooth CI pin). Pages that cite "pylxpweb v0.10.0b23 (9a760c5)" record what was checked at that pin and are intentionally not repinned by this release. Nothing was captured on hardware for this release.

### ingest | #796 device infos are built and read by attribute

HA 2026.12 logs a deprecation warning for each mapping-style `DeviceInfo` access, and the
integration used `update()`, `[]` reads and a `[]` write in `coordinator_mixins.py` (#796,
reported by ivanfmartinez). `via_device_link` now returns plain constructor keywords and
`get_device_info` returns a real `DeviceInfo` instead of a dict cast to one. The rule and its
test are recorded in [entities-identity-availability](10-integration/entities-identity-availability.md).

### lint | registers.md accounting is now test-gated (#786)

#786 reported the "Audited result" banner at 348 while the page's own `awk` audit printed
456-457. The 2026-12-18 #766 correction and the #728 H12-H14 rows had already recomputed it:
at `88e1985` the audit prints 459 claims, 45 proven (33 `firmware-proven`, 12
`hardware-toggle-proven`, 277 `portal-correlated`, 135 `lineage-inferred`, 2 `inferred`),
which matches both the banner and the accounting table, so no number changed. What was wrong
is that nothing tied the hand-copied totals to the ledger. The new
`tests/test_llmwiki_register_accounting.py` sums the ledger exactly as the `awk` command does
and fails when the banner or the table drifts. Updated [registers](40-hardware/registers.md).

### ingest | H20 (PV input mode) reads 512 on two LXP-LB-BR units; the select now fails closed (#798)

Issue #798's diagnostics show `HOLD_PV_INPUT_MODE` = 512 (0x0200) read locally from two
LXP-LB units (device type code 44, firmware `EAAB-2A2B`) whose portal shows "No PV". A local
write of 0 was ACKed and read back 512, and pylxpweb's diagnostic-only readback accepted
it. Grade: `asserted-unverified` (issue #798, reporter's diagnostics and log). No source in
this repo or pylxpweb documents a per-model layout for register 20, so H20 stays without a
ledger row and the high byte is **not** decoded or masked: 512 versus "No PV" fits several
layouts, and picking one would be a guess. The PV Input Mode select now fails closed
(`verified-against-code`, `select.py` → `EG4PVInputModeSelect` and `coordinator.py` →
`write_pv_input_mode_verified`). With a local transport configured, H20 is written only
locally, with no cloud fallback, and only over a WiFi dongle. The dongle transport sends each
FC06 once, with no request-level resend (`verified-against-code`: pylxpweb 0.10.0b23
`transports/dongle.py`, `max_retries=0` on writes). The Modbus TCP/serial transports pass
`pymodbus_retries` to pymodbus, which can resend an unacknowledged FC06 within one call
(`verified-against-code`: `transports/modbus.py` → `_dial_pymodbus`). So Modbus-connected
inverters are refused until pylxpweb offers a single-attempt write. Each dongle write re-reads
H20 inside the same endpoint transaction, re-checks the control target after that read,
refuses over an unrecognized word, and judges success by a same-transaction readback rather
than the shared parameter cache. So no cached or displayed value authorizes a write. The
select keeps the last unrecognized local word (from a poll or a write's own read) for display
and early refusal until a newer local read returns a known mode; cloud reads never clear it.
That kept value can lag (a refresh that sampled H20 before a write may install after it), so
it doesn't authorize anything. Cloud-only installs write through the portal, with no seed for
H20. Write routing is owned by [controls and writes](10-integration/controls-and-writes.md).
Per the readback rule in `AGENTS.md`, a matching readback proves storage, not what the inverter
does with the mode.

### ingest | #728 clock observer reads LXP and EG4_OFFGRID inverters too

The Phase 0 observer gated on `is_hybrid_family()`, so an 18kPV reported as family `LXP`
(device type code 44, firmware `fAAB-2727`, local dongle) got `scopes: []` and never
ticked (#728, reported by pjv). The scope is now `clock_discipline.py` → `CLOCK_FAMILIES`:
`EG4_HYBRID`, `LXP` and `EG4_OFFGRID`, derived from the 13 portal parameter dumps under
`pylxpweb@9a760c5:docs/inverters/`. Every inverter dump names start 12, count 3 as
`HOLD_TIME` (codes 2092 and 10284 hybrid, 12 and 44 LXP, 54 off-grid); the GridBOSS dumps
do too, but GridBOSS is not an inverter scope. Codes in those families without a dump
(off-grid 38 and 2102, LXP 20) are admitted at family level, so the clock reading on those
units is unverified until it is compared with the unit's display or the portal. A
missing or `UNKNOWN` family stays excluded. Still observe-only: no write path changed. Updated
[entities-identity-availability](10-integration/entities-identity-availability.md); the H12-H14
rows in [registers](40-hardware/registers.md) make no family-scope claim and are unchanged.

## 2026-12-18

### ingest | 3.5.2-beta.8 ships #792 (#790 dongle reset recovery) on the unchanged pylxpweb 0.10.0b23 pin

The prerelease contains one code change since 3.5.2-beta.7: #792, which forwards the combined input read through the endpoint bus so one dongle reset costs one failed poll again (#790; [data flow by mode](10-integration/data-flow-by-mode.md)). #793 is wiki-only. Besides this entry, the release commit changes only `manifest.json` and `CHANGELOG.md`. The fix is tested offline only; nothing was captured on hardware.

### lint | Five pages cited the deleted transport_serialization.py; the endpoint lock row described a superseded lock (#789)

#582 (`86428c0`) deleted `custom_components/eg4_web_monitor/transport_serialization.py`
and the integration's rebinding of pylxpweb's `_op_lock` to its `EndpointOperationLock`.
Five pages still cited the file. The serious case was the endpoint-lock row in
[controls-and-writes](10-integration/controls-and-writes.md) §3.1. It graded the removed
lock `verified-against-code`, and its symbol was missing at the page's own mainline pin
`1a2c24e`. §3.1 is rewritten against `endpoint_bus.py` at `6689c0a` as per-claim rows:
- which owner methods take a gate turn and which capability calls do not
- the three admission classes set in `_EndpointBusOwner.invoke` (write, poll, ordinary)
- task reentrancy and `transaction()` (`priority=True`), including
  `write_quick_charge_dongle`, which takes it outside `_write_with_local_transport`
- `poll_transaction()`, which hardcodes `poll=True`
- `control_admission()`, a `@contextmanager` over the private `_CONTROL_ADMISSION`
  ContextVar that only `invoke` consults for admission
- the deadline rules, which bind only `deadline=True` acquires (`MAX_ENDPOINT_WAITERS`,
  `ENDPOINT_ACQUIRE_TIMEOUT_SECONDS`, poll-only renewal)
- the battery-bridge exception: `battery_bus.py` runs `BatteryModbusTransport` outside any
  owner and only calls `reserve_external_endpoint`

Caller sets are now `git grep` derivations with their blind spot (no guard limits new
callers). The first version of this entry said `control_admission()`'s two callers wrap
only a post-write readback. That is wrong at `6689c0a`. The clock caller is a hook
(`EndpointBusClockPort.readback_admission`) that has no production caller. The coordinator
caller (`async_refresh_device_parameters`) also runs deferred, from the seed-settle
recheck timer, and not only inline after a write.
The first version also said every local operation passes the owner, which the battery
bridge disproves (#793 review).
`canonical-for:` now names the lock layers on controls-and-writes and the admission order
on [data-flow-by-mode](10-integration/data-flow-by-mode.md), with matching index "Owns:" text.
[architecture](10-integration/architecture.md) §2.2,
[repo-map](00-orientation/repo-map.md),
data-flow-by-mode §3.2 and
[dongle-emulation](40-hardware/dongle-emulation.md) §1 now cite
`endpoint_bus.py` → `physical_endpoint_key`. Each re-pin is scoped to its row. The
repo-map row had also been wrong before the deletion: the module serialized operations
per endpoint and never did payload (de)serialisation. The dongle-emulation row also
cited `coordinator.py` → `_endpoint_operation_lock_for_transport`, which #582 removed too.
data-flow-by-mode §3's admission paragraph now points to controls-and-writes §3.1 for the
deadline and renewal rules instead of restating them. Its old wording ("renew on two
completions") read as unconditional. The rows were rechecked against `fa8b644` (#790 merge);
the new `read_all_input_data` property takes no gate turn, and its forwarder enters `invoke`
in the poll class, so no claim changed.
Two adjacent descriptions of an "endpoint lock" were also brought in line: the
`_write_with_local_transport` row in controls-and-writes §3 and the `coordinator.py` row in
architecture §2.2.
Lint for other #582 deletions: `git show --diff-filter=D 86428c0` lists only
`transport_serialization.py`. A grep of `llmwiki/` for every function, class and
module-level name #582 removed (`_ENDPOINT_OPERATION_LOCKS_DATA`,
`_LOCAL_REGISTER_TRANSPORTS` among them) found no citation except the two above. No code
was changed.

### ingest | #790 combined local input read through the endpoint bus

[Data flow by mode](10-integration/data-flow-by-mode.md) gains the #790 note. From
#582 until this fix, `EndpointBusCapability` did not expose `read_all_input_data`,
so pylxpweb `refresh()` fanned runtime, energy and battery out as three tracked
reads on the endpoint gate. Discussion #746 offered two causes: the endpoint-bus
admission rework, or a slower re-dial. An offline loopback dongle (reset, then 40 s
mute) on v3.5.1 and on v3.5.2-beta.7 (`6689c0a`, pylxpweb 0.10.0b23) supports the
first and not the second: the two extra failures are `EndpointAdmissionError`
raised in the queue, not wire errors. v3.5.0 under the same fake stayed at one
failure per cycle. The same queueing explains a battery bank that never comes back
after link-down, but only on a slow dongle: the runtime read has to outlast the
10 s admission deadline while all three cache clocks are due, so energy and battery
starve every cycle. That condition reproduced offline at 1.5 s per frame; that the
reporter's dongle meets it, and that it stays mute after its reset, are both
`inferred` from the reported log. Nothing was captured on hardware.

Review round 1 added two rules the first version missed. The combined read emits
observer segments even when its `bms_data` group fails, so a raw-snapshot frame
now publishes only if it covers input 80-112. Combined-read support is decided once
when the capability is issued, because a closed capability that hid the method
fell back to the three-read fan-out. The note also records the trade-off of one
longer gate turn and three combined-path deltas from the fan-out. One of them puts
`battery_current` and `bt_temperature` to unknown for a cycle when `bms_data`
fails.

Review round 2 corrected the trade-off note. A queued poll's deadline is renewed
only when another turn completes, so a parameter read queued behind one combined
read that runs past 10 s gets no renewal. The method paragraph now names the
offline harness, which is in PR #792 commit `d503011` and was removed before merge.

### ingest | 3.5.2-beta.7 ships #788 (inverter clock observation) on pylxpweb 0.10.0b23

The prerelease contains one change since 3.5.2-beta.6: #788, Phase 0 of #728. It observes the inverter clock in holding registers 12-14 and never writes it. It moves the pylxpweb pin to 0.10.0b23, which carries the observe-only `pylxpweb.clock` package (pylxpweb #439). Besides this entry, the release commit changes only `manifest.json` and `CHANGELOG.md`; the page-level facts were filed by #788's own log entry on this date.

### ingest | H12-H14 inverter clock keeper rows for #728 Phase 0 (observe only)

The [keeper](40-hardware/registers.md) gains two H12-H14 rows. The `HOLD_TIME`
field claim is `portal-correlated`: all 13 portal parameter dumps in pylxpweb
`docs/inverters/` at `9a760c5` (v0.10.0b23) name start 12, count 3. The byte
packing is `inferred`: raw words were checked against independently recorded
capture times in two firmware-RE probe documents and the #760 CHAA-0606 table.
The live probe document had proposed `firmware_build_number` for H12 and
`hardware_version` ("packed 12.13") for H13. Under the packing those words are
the probe's own date and time, so the rows record those names as not adopted
rather than inheriting them. The packing is not promoted: no raw capture yet
shows an hour of 13 or later, or a date rollover. Accounting goes from 457 to
459 claims; the proven count is unchanged.

The code change is observe only: an optional `(12, 3)` evidence range, timed
reads in `clock_discipline.py` and a disabled-by-default offset sensor, whose
identity and availability rule are filed in
[entities-identity-availability](10-integration/entities-identity-availability.md).
No row claims anything about write semantics. A readback could not establish
them anyway (#476, #558).

### ingest | 3.5.2-beta.6 ships #783, #777 and #769 on the unchanged pylxpweb 0.10.0b22 pin

The prerelease bundles three changes merged after 3.5.2-beta.5: the battery-bridge `master_reconstruction` diagnostics (#783, pylxpweb #384), the unknown-state and partial-block retry fix for missing inverter parameters (#777, #765), and the display-verified local H68 write on one 12000XP 15 kW firmware build (#769, #766). Each was adversarially re-reviewed on its final head and merged with green CI. The pylxpweb pin and the test requirements are unchanged from beta.5, so no library claim in this wiki moves. Besides this entry, the release commit changes only `manifest.json` and `CHANGELOG.md`; the page-level facts were filed by each PR's own log entry on this date.

### ingest | Local H68 write on one 12000XP 15 kW unit (#766)

A reporter captured two things on an `EG4_OFFGRID` 12000XP, 15 kW revision
(shown in HA as `EG4-15KXP`, raw H7-H10 `0x6563 0x6161 0x0700 0x0109`). First, a
display edit of AC charge start time 1 moved raw H68 `0x000F` → `0x1E0E` →
`0x000F`; only H68 was read. Second, one guarded local FC06 write of H68 showed
14:30 on the unit's own display before it was restored. The
[keeper](40-hardware/registers.md) now has an H68 tested-unit row at
`hardware-toggle-proven` for the binding and the packing. The local write is
`asserted-unverified`: it was our write, not a vendor control, and a front panel
is not the portal or app that `portal-correlated` requires.

On the ladder this is rung 2, not rung 1. Rung 1 needs an observed physical
change and a complete raw delta. Here charging was never observed, and the
capture read H68 alone. An earlier revision of this PR called it rung 1 by
treating the stored time as the intended state. That locally weakened the
ladder, and review rejected it. Rung 2 holds: pylxpweb's schedule definition
(`SCHEDULE_CONFIGS` base 68, `pack_time`) agrees with the capture. pylxpweb's
per-register H68 row (`ac_charge_start_hour_1`, 0..23) contradicts it, and the
keeper records that. #745 is not a precedent for the evidence: it diffed H0-H399
and observed battery power move. Only the gate's shape is shared.

The fail-closed schedule routing gained one gated exception, for H68 on a
pure-LOCAL entry ([controls](10-integration/controls-and-writes.md)). A cached
pre-check rejects config-only and errored frames. The write accepts only packed
times. It resolves the attachment the way #745 does, and inside the bus
transaction it re-reads serial, H19, H0-H1 and the raw H7-H10 words. Those are
compared exactly, because the string decode drops two bytes. It rechecks the
attachment after the reads and raises on an unacknowledged write. H69-H73, other
units, other firmware and HYBRID are unchanged. The H69 "matches HA" observation
is recorded as circular, because LOCAL HA decodes it with the same packing.

Rebased onto the 0.10.0b22 pin. Every pylxpweb symbol the #766 rows cite is unchanged
from `fe501a3` to `v0.10.0b22` (`767a08b`), so the pins stand. A one-value
`write_parameters` still reaches `write_register` (FC06) once. The b22 request settler lets
a request keep running after its caller is cancelled, and it never retries.

Correction: the keeper's audited accounting header still read 348 / 41 proven
while its own `awk` command printed 456 / 11 `hardware-toggle-proven` at
`cca5e00`. Rows had been added without the header following. It is recomputed
from the command after this row: 457 claims, 45 proven.

### ingest | Missing parameter state and partial-block retry (#765)

After a restart, a HYBRID 18kPV showed EPS off with no `func_eps_en`
attribute. A later read showed the flag was true. The switch's fallback read
absence as OFF, and two sibling controls defaulted the same way. The
[entities owner](10-integration/entities-identity-availability.md) now records
that absent parameter state reads unknown. The
[data-flow owner](10-integration/data-flow-by-mode.md) records the bounded
targeted retry for a partial block. Previously a partial first read counted as
loaded until the next periodic refresh. Review of PR #777 tightened this.
A read that installed nothing is now a failure even with a block cached, and
a changed block is published at once. Each read now records its own backoff
outcome as it finishes, against the leg pylxpweb actually used. The first
review round cleared by a leg guessed before the read. That guess can be
wrong: the link can drop between the guess and the library's check, or come
back while a queued read waits for the lock. Recording a batch's outcomes
after the fact also let an older failure overwrite a newer success. A
third round found that a cloud read failing before any parameter request
(in authentication) was recorded on the local leg, bypassing the cloud
backoff. A link down both before and after the read now attributes such a
read to the cloud. Cancellation no longer records a failure, and the record
can no longer replace the read's own exception. The entities paragraph now
cites the symbols it grades. Why the block was missing in the report is not established. A
partial read of registers 0-124 is a hypothesis from the code, not proven.
Rebased onto 260ea10 (pylxpweb 0.10.0b22), then e8be518. The library behaviour the
backoff attribution relies on still holds at v0.10.0b22: `_fetch_parameters`
routing, `_cloud_fallback_available`, `transport_link_down`, and
`ControlEndpoints.read_parameters` authenticating before its request. The
data-flow pins now cite that tag.
A fourth round found the pre-read leg gate still treated a down link
without a cloud fallback as cloud, while the record put that skipped read on
the local leg. The gate now applies the same fallback check. Link-recovery
verification keeps its own transport-and-link-up predicate, so a skipped read
cannot discard a pending verification. New tests pin each half of the
link-state guard and the library fallback predicate.

### ingest | Battery-bridge master reconstruction diagnostics (pylxpweb #384)

pylxpweb 0.10.0b22 (`v0.10.0b22`, `767a08b`) reports why the EG4 master's own SOC
and remaining capacity were recovered or withheld. PR #783 copies that outcome and
its missing units into the battery-bridge diagnostics. It still does **not** pass
`topology_complete=True`. The configured unit list is a polling list with a
default of `1,2,3`, and nothing asks the installer to confirm the physical
inventory, so claiming completeness needs a product decision first.

Review of the first draft found a false `verified-against-code` claim: it said
`missing_units` names silent units under both `not_attested` and `no_master`.
The library empties it whenever no master answered. The draft had read the
contract's "whenever a master answered" sentence as covering every outcome. The
[data-semantics](10-integration/data-semantics.md#master-values-and-remaining-acceptance)
claim is corrected. It also now separates a poll that raises (`null`) from one
that returns no units (`no_master`). A test that drives the real library
`read_all()` now locks both outcomes. No master value is un-suppressed.

### repin | Evidence bundle section after the #778 merge

[Diagnostics, Repairs, and device removal](10-integration/diagnostics-repairs.md)
§1.1 was licensed by its PR #778 citation until merge, as the page said. #778
merged as `fb6d0bd`; every cited symbol (`build_evidence`, `_parameter_section`,
`scrub_register_words`, `_trace_daily_publication`, `_handle_coordinator_update`,
`_LOCAL_TRANSPORT_LINK_DOWN_ERROR`) exists there. Claims unchanged; only the
scope note moved.

### ingest | 3.5.2-beta.5 moves the pylxpweb pin to 0.10.0b22

The 3.5.2-beta.5 release PR moves `manifest.json` and `tests/requirements-test.txt` to
pylxpweb 0.10.0b22. This skips 0.10.0b21, which carried only PR #427 (`873c53c`, End
SOC 101 accepted by `set_inverter_ac_couple_end_soc`). With this pin, the #768 version
gate in `number.py` admits End SOC 101.

0.10.0b22 adds the transport work merged after b21:
- #428 (#345): the owned-link release gate is removed in favour of a request settler.
- #430: battery master-reconstruction diagnostics.
- #431: transport timing counters.
- #432: `BatteryModbusTransport(unit_factory=...)`.
- #434 and #435: bound the settler's wait.

#428 raises the floors of the optional `modbus-connection` extra to `tmodbus>=1.1.0` and
`modbus-connection[tmodbus]>=4.12.7`. The manifest does not request that extra.
Home Assistant core's `components/modbus/manifest.json` pins 4.12.7 with tmodbus 1.1.0
at 2026.11.0 and 2026.11.1, and 4.12.8 at 2026.12.2, so the supported minimum meets the
floors.

Two checks ran against this pin:
- **Consumer suite.** Before publication, this repo's full suite at `f61d7fb` passed
  on pylxpweb main `b5885f8`, the source of `v0.10.0b22` (4951 passed, 10 skipped).
  After publication, the full suite on the release tree, rebased on `ad28a83`, passed
  with the PyPI 0.10.0b22 wheel on HA 2026.11.1 (4979 passed, 10 skipped).
- **Publish and smoke.** Release run 50359213476 first ended `UNCERTAIN`. The verifier
  read PyPI about 35 s after the upload, and the remote bytes already matched the sealed
  digests. The runbook rerun of `prepare-pypi` reclassified PyPI as `EXACT_COMPLETE`
  and skipped the publisher. A clean venv then installed the PyPI wheel (sha256
  `cc75bbb2de55f3f0e5a3144c51b9dc26793e24d774c77e9a69071b41bafbf689`; sdist
  `c59db9198c968003c609167caaff3d1333bf7e0871309f45eadee7ff3ec238ca`) and imported
  it from site-packages. Offline, its setter sent 101 and 255 and raised `ValueError` for
  102.

Both are consumer checks under the
[release process](50-operations/release-process.md), not hardware evidence for any
transport or for 101.

The [GridBOSS](40-hardware/gridboss.md) pin comment called 0.10.0b20 "the manifest
pin". It is now scoped to the commit where that was true.

### ingest | Staggered parallel member resets at midnight (#779)

A read-only look at production on 3.5.2-beta.4 found the group's daily
charging and discharging published one mixed-day value at each of three
midnights. HA saw one member's counters at 0 while the other still showed its
previous-day total. That added 10–14 kWh per sensor to the recorder sum each night.
[Data semantics](10-integration/data-semantics.md) assumed missing members were
the only way a group sum could be wrong: `blank_incomplete_group_energy` checks
for `None` and nothing else. The page now records the production observation,
graded `asserted-unverified` against #779. It also records the withholding
rule and its blind spots, graded `verified-against-code`. Review of #780 showed
that a per-counter reference missed rollovers on groups whose members carry
different flows, and forgot a member that reset and then counted up. The rule
therefore tracks resets per member. A second review round found that one
counter stepping down blanked the group, and that a 30-minute bound turned a
misread into a long blackout. A member now resets only when all its sizeable
counters drop, the hold is bounded at 3 minutes, and readings expire after 15
minutes. No reset timezone or reset order is inferred.

### ingest | SNA PRO-EU holding captures and control evidence bar (#760)

Two reporter captures on CHAA-0606 are now in the [register
keeper](40-hardware/registers.md#sna-pro-eu-65k-holding-evidence-760). The
2026-12-15 schedule capture supplies the missing raw H152-H157 sample and the packed
H68-H73 layout. Its portal 23:05 change and restore of H68/H152 meets the
`hardware-toggle-proven` minimum for the minute byte of both words on that unit. It
changed both settings at once, so which setting maps to which word stays
`portal-correlated`. The 2026-12-18 H0-H255 dump binds AC charge current to H168 and
shows that the H120 word decodes under pylxpweb's five-subfield layout. The
[evidence checklist](40-hardware/open-questions.md#sna-pro-eu-control-evidence-760)
explains why 16390 is not mapped to `EG4_OFFGRID` and what each control still needs.
No code changed, and H19 16390 stays read-only.

### ingest | Review of #781: no guessed or seed-derived reported values

The first H99/H22 sensor version accepted an `int` as cloud form. An
acknowledged cloud-fallback write seeds raw 1400 into a cloud-sourced
`HOLD_START_PV_VOLT`, so it showed 1400 V. It also scaled cloud H99 by
an uncaptured convention. The decoder now uses `setting_source`/`read_setting`:
cloud is string-only, superseded or unobserved keys are skipped, and cloud
H99 is unavailable. LOCAL reads H99 as an optional `(99, 1)` range, so a
rejection cannot fail H100-H103 or trigger the #282 retry floor. Updated
[registers](40-hardware/registers.md) and
[entities](10-integration/entities-identity-availability.md).

### ingest | Read-only reported register sensors (#626 H99, #617 H22)

Two disabled diagnostic sensors show holding registers as reported, decoded by
the source of each register's newest read. The [register keeper](40-hardware/registers.md)
gains an `asserted-unverified` H99 row that contributes zero claims. pylxpweb's
`charge_voltage_ref` definition is the only basis for its meaning, and the
portal "Charge Voltage Limitation" association stays unproven. The H22 row now
notes that the stored value is visible outside the number's 90–500 V window
without bit masking. [Entities](10-integration/entities-identity-availability.md)
records that these sensors become unavailable, not unknown, when no value
decodes. Before this, a 65 V reg-22 value was invisible, and LOCAL never read H99.

### ingest | #778 review: raw frame integers bypass aliasing; unavailable is traced

Independent review of #778 reproduced that the first revision ran the raw
register section through serial/plant aliasing before scrubbing it, so a plant
id equal to a block start, count or unit became `PLANT_1`; with plant id `4`
the whole diagnostics download raised. The section now bypasses aliasing and is
scrubbed against the unredacted layout, a bundle failure no longer costs the
download, and the service is admin-only like the download.
[Diagnostics, Repairs, and device removal](10-integration/diagnostics-repairs.md)
§1.1 also gains the `unavailable` trace phase: the first revision's "link-down"
replay fed `None` to a healthy device, but a real LOCAL link-down marks the device
with `error`, HA then never evaluates the value, and nothing was traced. The
second review noted that tracing every coordinator-wide blip would evict the
entries that matter, so only a device-scoped loss is traced.

### ingest | Evidence bundle, capture_evidence service and daily guard trace

Filed the evidence-capture change set into `10-integration/diagnostics-repairs.md`
§1.1 and the services table. Sixteen open threads (#694, #619, #702, #666, #724,
#729, #730, #574, #612, #728, #658, #626, #623, #617, #670, #176) were each asking
reporters for a different slice of the same in-memory state, and two kinds of
evidence had no output at all: the endpoint-bus raw snapshot frames were built but
never surfaced, and the dip guard recorded expirations but not a pinned or
withheld daily value, so the exact #666 failure (a new-day reading pinned to
yesterday) and a #702-shaped republish would have left no trace. The section is
licensed by its PR citation until merge. Raw register words bypass serial
aliasing (a word can equal a numeric plant id) and are scrubbed of ASCII serials
instead; that path inherits the §3.1 collection limit, which the page states.

### ingest | GridBOSS generator remote start: request unknown, no control (#705)

The #705 reporter (18kPV + GridBOSS, HYBRID) mainly needs to start the generator from
Home Assistant. They report that the portal's Remote Turn On/Off does this. The
question was whether a cloud control could ship. It cannot yet. `MIDBOX_HOLD_GEN_REMOTE_CTRL`
is only the cloud *read* key for GB-H225. The frontend catalogue
(`docs/api/PORTAL_ENDPOINTS.md`) also lists dedicated `api/midbox/genQuickStart`,
`genStop` and `genStatus` endpoints, and no capture shows which path the toggle
uses. A control built on the read name would be a guess at a write that starts an
engine. Recorded the registers, the integration's read-only boundary, the
reporter's scale table and behaviour reports (all `asserted-unverified`), and
the safety requirements for any future control in a new owner section of
[gridboss.md](40-hardware/gridboss.md#generator-settings-and-remote-start-705).
Also added a zero-count ledger row in [registers.md](40-hardware/registers.md#gridboss-register-ledger)
and the evidence request in [open-questions.md](40-hardware/open-questions.md#required-unresolved-list).
Cloud read-only exposure was not added: HTTP mode does not read these registers today,
so it would be a new cloud read, not reuse of data already fetched. No code changed.
Review of PR #773 pinned the page to both repositories (it had cited post-9f6d6e2
files and an unpinned pylxpweb). It also graded the address → cloud-name mapping
(`portal-correlated`) separately from the name → portal-label correspondence
(`asserted-unverified`), cited the enforcing symbols for the no-write and
no-cloud-read claims, and copied the `genStatus` method (GET) from the catalogue
exactly.
The #773 re-review then scoped the "never invoked" note to the three generator
endpoints (23 other catalogue READs were live-validated), stated the grep
derivations and blind spots behind the no-write and no-cloud-read claims,
corrected the pylxpweb map history (`4304f1a` added 11 entries, `f138f98`
removed 226, `da810b9` the rest), listed `openapi.yaml` in sources, and called
`GridBoss_example.md` a sanitized example rather than a device dump. The page
is re-pinned to eg4_web_monitor 98b63ca, where those greps ran.

### ingest | pylxpweb 0.10.0b21 carries the AC Couple End SOC 101 change

pylxpweb [v0.10.0b21](https://github.com/joyfulhouse/pylxpweb/releases/tag/v0.10.0b21)
was published on 2026-12-18 and contains PR #427 (`873c53c`). The
[registers](40-hardware/registers.md#inverter-ac-couple-end-soc-101-and-255-cloud-only-352768)
code row said the 0.10.0b21 gate minimum was not yet published; it now cites
the release. The manifest pin still names 0.10.0b20, so HA keeps refusing 101
until a release bumps it.

### lint | AC Couple End SOC code row still described the removed catch (#770 re-review)

The 2026-12-18 lint entry replaced the entity's `ValueError` catch with a
pylxpweb version check, but the keeper note's `verified-against-code` row in
[registers](40-hardware/registers.md#inverter-ac-couple-end-soc-101-and-255-cloud-only-352768)
still said the entity turned the library's rejection into an error, which the
code no longer does. A citation that no longer matches the code is a defect
even when the outcome looks the same. The row now cites
`_pylxpweb_end_soc_101_refusal` and `async_set_native_value`. The same review
moved the gate from "newer than 0.10.0b20" to "0.10.0b21 or newer": under
PEP 440, `0.10.0b20+local`, `0.10.0b20.post1` and `0.10.0b21.dev0` all sort
after 0.10.0b20, so the old comparison admitted builds without the fix.

### lint | Narrow the #768 AC Couple End SOC grades after review

Review of PR #770 found the 2026-12-17 keeper note over-graded two claims.
"The field shows 101 on the reporter's LXP-LB-BR" rode on the help text's
`portal-correlated` grade, but the screenshot shows an input box with no
evidence of submission, and the diagnostics' model strings disagree with the
reporter's model name. Both are now separate `asserted-unverified` rows. The
255 row conflated the portal displaying 255 (`portal-correlated`) with what
255 means, which no portal text defines (`inferred`). See
[registers](40-hardware/registers.md#inverter-ac-couple-end-soc-101-and-255-cloud-only-352768).
The 2026-12-17 ingest entry's "accepts 101" and "portal-set 101 showed as
unknown" overstate the same evidence: the integration now allows and displays
101, but no portal has been shown to store it. The same review replaced a
catch of `ValueError` after the setter call, which also caught pydantic's
post-send response errors and could report a sent write as unsent, with a
pylxpweb version check made before anything is sent or shown.

### ingest | Ignored entries do not own a station for new setup (#725 review)

Review of #775 found that the new early abort, and the older `_create_entry` identity
check, counted `SOURCE_IGNORE` entries, so a user could be told to reconfigure an
entry that cannot be reconfigured. Home Assistant's own unique-ID abort exempts
ignored entries in a user flow. [Config flow](10-integration/config-flow.md) §6.3 and
§7 record the scoped `include_ignored=False`; reconfigure and setup checks are unchanged.

### ingest | Pin pylxpweb for the #738 readback note

Review of PR #774 found the 2026-12-17 readback note in
[Data flow by mode](10-integration/data-flow-by-mode.md) graded pylxpweb
internals while the page pinned only eg4_web_monitor. The page now uses the
two-repository pin, with pylxpweb at fe501a3, and lists the cited library
files in `sources:`. The blind spots had been graded `asserted-unverified`
without an artifact, which was wrong: each mechanic is checked against code.
They are now `verified-against-code`, with their hardware latency effect
stated separately as unmeasured under #738.

## 2026-12-17

### ingest | H19 = 0 stays closed; a detection without H19 can recover (#767)

The #767 LXP 3.6K reads H19 = 0 at discovery and on every parameter read. Its
stored `EG4_HYBRID` is the default register map that discovery stores for unmapped
codes, not an identification. Its controls had come only from the
model-name substring that beta.4 removed. That is not a detection regression, so
no fallback opens controls for it. The fallbacks considered and rejected were the
stored family, the cloud name, the cloud `dtc` field and an LXP assumption.
Separately, pylxpweb's first detection was cached for the session even without an
H19 value, including a missing or `None` value. `detect_inverter_features` now
retries once from fresh H19 (PR #771). See
[data semantics §2.1.3](10-integration/data-semantics.md#213-h19--0-and-the-session-detection-cache-767).

### ingest | AC Couple End SOC accepts 101 (#768)

The Luxpower portal documents End SOC 101 as keeping the AC couple bypass on
after a full charge. The integration capped End at 100 for both writes and
display, so a portal-set 101 showed as unknown and an HA write of 101 was
refused. End is now 0-101; Start stays 0-100 and 255 stays a read-only
sentinel. Writing 101 also needs pylxpweb PR #427 in a release. The keeper
note in [registers](40-hardware/registers.md#inverter-ac-couple-end-soc-101-and-255-cloud-only-352768)
grades the help text `portal-correlated` and the firmware behaviour
`asserted-unverified`: the attached diagnostics never read 101 back.

### ingest | Second dongle via Reconfigure fell into new-setup Finish (#725)

The reporter's "added successfully, then needs a separate integration" was not
the new-setup duplicate check firing on a user who chose Add Integration. Their
video shows Reconfigure → Manage Local Devices → Scan (empty) → Enter Dongle
Manually: the empty-scan menu offered the onboarding steps, which ended at the
new-setup "Device added" menu, and Finish Setup hit the station identity abort.
The 2026-12-15 triage reading ("message belongs to Finish Setup") was right about
the check but not about how the user got there. [Config flow](10-integration/config-flow.md)
§6.3 now owns the corrected routing, the early `station_already_configured` abort
for new setup, and the scan's TCP-sweep blind spot.

### ingest | Control readback admission for #738

[Data flow by mode](10-integration/data-flow-by-mode.md) now records that a
local control call is not complete at its write ACK. It waits for a two-range
parameter readback. Earlier #738 entries covered write and poll alternation
only, and the readback still queued as a poll. The new note grades the scoped
promotion against code, and lists the library lock, frame stalls and
whole-operation turns as hardware-unverified limits.

## 2026-12-15

### ingest | Beta.4 model labels, SNA decoding and parallel recovery

The [Options flow](10-integration/config-flow.md) separates presentation
from write permissions. The [data rules](10-integration/data-semantics.md)
now cover forced redetection and the transport decoder at pylxpweb fe501a3.
A timed-out EPS change cannot establish the original state. Updated
[firmware controls](10-integration/controls-and-writes.md) at d5ce6bf.

### ingest | Bound the CCAA Quick Charge exception (#745)

The 2026-12-14 lock cannot exclude a stop by another controller. A later duration
write could restart charging. [Controls](10-integration/controls-and-writes.md#24-the-h233-exposure-this-makes-visible)
now reserves that command for explicit switch actions and avoids replay on ACK loss.
[Status](10-integration/data-semantics.md) and [evidence](40-hardware/registers.md#h234-on-ccaa-firmware)
separate the one owner's capture from offline checks at `4b05642`.

### ingest | Separate inverter sensor inference from write eligibility (#760, #740)

The #760 samples agree with portal EPS R and contradict a split-phase
interpretation. A fallback profile could previously satisfy a control gate.
Updated the data-semantics owner against `895cbe20` and recorded the separate
runtime versus registry finding in #740. The library decoder needs a future
published version before the pinned integration can accept those frames.

### ingest | Parallel firmware confirmation (#762)

The [firmware entity](10-integration/controls-and-writes.md#8-firmware-update-entity)
now has an operator decision between the standard Install request and the
confirmed runner. Generic busy advice obscured the backup power decision.
The new cloud EPS write path and interruption reminder are covered offline.

## 2026-12-14

### ingest | Parallel inverter firmware preflight

The [2727 to 2A2B review](60-history/inverter-preflight-2026-12-14.md)
separates the portal offer from start eligibility. Replaying the live
parallel warning offline explains why HA can offer an update while refusing
to start it. No transfer or backup change was attempted.

### ingest | CCAA duration adjust serialized with the switch; H234 toggle grade narrowed

Review of PR #745 found that a switch stop could land between the duration number's live check
and its H234 write, which starts the charge again on CCAA. Both now hold the per-serial
quick-charge lock, the switch across its cloud fallback too. A lock cannot stop the inverter's
own countdown, so the number also refuses to write in the last minute and abandons the read and
write after 30 s. A stop from outside Home Assistant between the two is still not detectable.

In [registers](40-hardware/registers.md#h234-on-ccaa-firmware), the `hardware-toggle-proven`
row had claimed start, countdown and stop. Only the vendor Start action meets that grade; the
countdown and stop came from local-client writes, graded in their own rows. Updated
[controls and writes](10-integration/controls-and-writes.md). Exercised with mocks only.

## 2026-12-12

### ingest | Match LOCAL polling groups to endpoint owners (#738)

The registry normalized gateway names while the LOCAL scheduler grouped raw
strings. Two differently cased names could therefore launch competing batches
on one owner. [Data flow](10-integration/data-flow-by-mode.md#32-phase-2-steady-state)
records the shared grouping rule. The reporter's redacted hosts cannot show
whether this particular mismatch occurred there.

### ingest | Verify HYBRID edits after a failed cloud refill (#724)

An outage write can leave only packed local values in the cache. Looking
for cloud strings missed that case and delayed verification until the
normal interval. The [recovery check](10-integration/controls-and-writes.md)
now remembers the acknowledgement separately from the displayed values.

### ingest | Distinguish daily guard decisions from eligibility (#666, #694)

A qualified sample in a coordinator snapshot could not show whether an
entity cleared a baseline. The [daily evidence](10-integration/data-semantics.md#423-daily-energy-diagnostic-evidence-666)
now separates actual clears from initialization and restore previews. The
[download shape](10-integration/diagnostics-repairs.md#1-diagnostics-output-shape)
documents how the device is aliased even as inventory changes.
This is offline software evidence, not a natural midnight observation.

### ingest | Inverter consumption comparisons and recorder replay (#659, #702)

Transport selection hid cached HTTP usage in diagnostics. The [meter comparison](10-integration/data-semantics.md#43-consumption-and-load-are-two-distinct-meters)
keeps receipts separate rather than treating a portal screenshot as a paired
sample. The [outage replay](10-integration/data-semantics.md#424-locally-configured-hybrid-inverter-energy-during-gaps-702)
now checks HA's sum on recovery, not just the displayed state.

### ingest | Daily restore snapshots during unavailability (#666)

An offline LOCAL group replay showed that a restore dump alone could make
an unpublished next-day yield pin recovery. The [daily guard](10-integration/data-semantics.md#422-daily-baselines-follow-conservative-per-field-local-provenance-666)
now previews the restore value without consuming the rollover. This does not
establish device reset time or production behavior.

### ingest | Incomplete parallel energy snapshots (#619)

Lost-member blanking did not cover a live member missing one counter or a
cloud group without its first snapshot. A partial sum or placeholder zero
made HA count a reset and charge the old baseline again on recovery. The
[group rule](10-integration/data-semantics.md#partial-parallel-group-outages-619)
now distinguishes missing readings from membership changes, which remain open.

### ingest | Warn about existing overlapping entries (#730)

Setup checks could prevent new overlaps but missed installations already
claiming the same inverter. Shared registry rows can outlive a configuration
and parallel-group names are not physical identities. The [Repairs warning](10-integration/diagnostics-repairs.md)
therefore compares local configuration with confirmed station membership.

### ingest | Cloud-only Smart Load enable visibility (#729)

A port can report Smart Load mode with its enable flag cleared. The pinned
GridBOSS cloud probe returns separate booleans, so the new [port binary
sensors](10-integration/entities-identity-availability.md) use those fields
without inferring an off state from silence or exposing the local write path.

### ingest | Reconfigure a local device IP address (#733)

The dongle discovery result repeats a supplied serial, so comparing that
result would not verify a changed address. The new [address flow](10-integration/config-flow.md)
reads the serial from the new endpoint and preserves the existing device record.

### ingest | Defer LOCAL secondary banks (#741)

Static bank placeholders registered a device before the first battery count
could suppress it. The [LOCAL startup path](10-integration/data-flow-by-mode.md)
now defers known secondary banks and discovers real banks before their children.
An absent read cannot prove an existing bank is a phantom, so this is not a
registry deletion policy.

### ingest | Warn before uploading diagnostics (#722)

Rechecked the [wrapper](10-integration/diagnostics-repairs.md) against HA
2026.11.1. The timing map covers the integration domain, not just the selected
entry, so the bug form and troubleshooting guide now warn about multiple IDs.

### ingest | Fair local endpoint admission (#738)

Concurrent runtime, energy and battery reads shared a single FIFO deadline
even when the bus progressed. Record the bounded poll renewals and alternating
write turns in [data flow](10-integration/data-flow-by-mode.md). No changes
to wire cancellation, automatic parameter retry or the library pin.

### ingest | Concurrent parameter refresh and mixed aliases (#724)

The generation check in the December 8 entry could count a different fetch
while queued on the library lock. Serialize generation capture with the fetch
per inverter. If metadata is invalidated after a partial refill, overlay both
readable representations of an acknowledged setting, not neither: the two
pre-write copies can agree and still be stale. See the E1 and E2 regressions in
[the real-fetch tests](../tests/test_issue_724_link_down_cloud_params.py).

## 2026-12-09

### ingest | CCAA quick charge confirmed on a 6000XP through the integration

Extended [H234 on CCAA firmware](40-hardware/registers.md#h234-on-ccaa-firmware) with power flow,
natural expiry and the full firmware version, which the entry below lists as not captured.

Same 6000XP, firmware `ccaa-1E1515`. This change set, before it was merged with
3.5.2-beta.1 and still on pylxpweb 0.10.0b15, ran in Home Assistant 2026.11.1 in LOCAL mode
over the WiFi dongle, with no cloud connection. Minutes are H234 as the integration read it.
Battery power is negative when discharging. Sensors lag by up to one poll (about 40 seconds).

| Action | H234 (minutes) | Battery power |
|---|---|---|
| Idle, duration set to 5 | stayed 0 for 100 s | -685 W to -673 W |
| Switch on | 5, 4, 3 | -648 W to +4804 W |
| Duration set to 10 while charging | 10, 9, 8 | +4849 W to +4620 W |
| Switch off | 0 | -699 W |
| 2-minute charge, no stop sent | 2, 1, 0 | +4828 W, then -688 W |

State of charge rose from 63% to 67%. H234 was 0 before and after. HYBRID fallback to the cloud
was not exercised on hardware.

### ingest | Local quick charge through H234 on CCAA firmware (6000XP)

Added [H234 on CCAA firmware](40-hardware/registers.md#h234-on-ccaa-firmware) and corrected
the rows there, in [data semantics](10-integration/data-semantics.md) and in
[controls and writes](10-integration/controls-and-writes.md) that said no off-grid unit had
H234 write evidence or a local quick-charge route. Those rows had looked for the route in H233.

Capture supplied by the owner of one 6000XP (H7-H8 = `ccaa`), all values raw. The local writes
came from a Python client connected directly to the dongle, not from this integration:

- Cloud "Start Quick Charge", diff of H0-H399: H234 0 -> 60, nothing else. H233 unchanged.
- Local write over the WiFi dongle (TranslatedData, FC06) of H234 = 60: the dongle echoed it,
  it read back 60, and it read 59 a minute later.
- Local write of H234 = 0: the charge stopped and it read back 0.

Not captured in this session: the full firmware version, power flow during the locally started charge, and
natural expiry. Nothing here covers CEAA firmware, so its cloud route is unchanged.

### ingest | Prepare 3.5.2-beta.1 release cut

Moved the Unreleased #734 entry into a dated 3.5.2-beta.1 section in
[the changelog](../CHANGELOG.md), added entries for #739 and #725/#726 (whose PRs
carried no changelog text), and advanced the version and the pylxpweb pin to the
published 0.10.0b16 in [the manifest](../custom_components/eg4_web_monitor/manifest.json)
and `tests/requirements-test.txt`. 0.10.0b16 carries pylxpweb #414/#415/#416, the
library halves of #734 and #725 and the parameter-freshness seam for #724.

### ingest | Config-flow discovery family for device type code 38 (#739)

Added §2.1.2 to [data semantics](10-integration/data-semantics.md). §2.1.1
described pylxpweb's discovery as "local discovery", but the config flow kept its
own device-type table and stored `EG4_HYBRID` for code 38 (and 2102 and 20). The
stored family drives the static first refresh, platform setup and setup-time
registry cleanups, so pylxpweb's runtime correction did not reach them. The
section records the derive-from-pylxpweb change and the in-place correction of
stored entries.

### ingest | Prepare 3.5.1 stable release cut

Added a dated 3.5.1 section to [the changelog](../CHANGELOG.md) consolidating the
3.5.1-beta.1 through beta.22 line, retaining every beta section, and advanced only
the version in [the manifest](../custom_components/eg4_web_monitor/manifest.json).
The release code is identical to 3.5.1-beta.22 (main differs only by #716 production
observation records). The pylxpweb 0.10.0b15 pin and the HA 2026.11.0 minimum are
unchanged; stable users on 3.5.0 had no release carrying the #629 Unused-write guard.

## 2026-12-08

### ingest | Per-leg #734 backoff history and parameter-only refusal evidence

The 2026-12-08 entry "Correct #734 backoff scope after adversarial review" kept one failure history
per inverter and let a read that had switched legs wait only the retry floor. The second review of
PR #736 found two problems with that:
- A flapping HYBRID link (failed local reads between drops) reset the capped cloud backoff to two
  minutes.
- Any successful cloud request during Refresh Data, including runtime, cleared a parameter refusal.

[Data flow by mode](10-integration/data-flow-by-mode.md) now records independent cloud and local
legs. [Errors](30-portal-api/errors.md) now scopes refusal and recovery evidence to the
parameter-read endpoint.

### ingest | Correct #734 backoff scope after adversarial review

The 2026-12-08 entry "Back off failed parameter loads and apiBlocked refusals (#734)" described a
missing-parameter-only backoff and an entry-wide refusal state. Review of PR #736 found three gaps:
- the periodic refresh ignored that backoff;
- a sibling's or a local success cleared another inverter's refusal;
- a cloud refusal suppressed recovered HYBRID local reads.

[Data flow by mode](10-integration/data-flow-by-mode.md) now records one per-inverter backoff shared
by both automatic paths, keyed to the read's cloud or local leg.
[Errors](30-portal-api/errors.md) records per-inverter refusal tracking that clears only on that
inverter's own successful cloud read.

### ingest | Back off failed parameter loads and apiBlocked refusals (#734)

Recorded the missing-parameter backoff knob and the refresh-only-after-success rule in
[data flow by mode](10-integration/data-flow-by-mode.md), and the integration's
`apiBlocked` handling in [errors](30-portal-api/errors.md). Before this change, a failed
background parameter load still requested a coordinator refresh. That refresh re-scheduled
the load, so HA's 10 s cooldown replaced the configured interval while parameter reads
were refused (about 51k cloud requests/day reported). The pylxpweb typed
`LuxpowerAPIBlockedError` is unreleased, so the errors page still describes the pinned
library's untyped error.

### ingest | #724 — link-down cloud parameter refill decoded as raw

HYBRID schedule times went unavailable or showed another window's values, and
AC Charge / Forced Charge / Forced Discharge / Grid Sell Back power showed a
tenth of their value, whenever the local link dropped
([#724](https://github.com/joyfulhouse/eg4_web_monitor/issues/724)). The rule
"attached transport ⇒ raw cache" was wrong: pylxpweb keeps the transport
attached on a down link and refills the cache from the cloud. Recorded the
per-value decoding rule as landmine 4a in
[controls-and-writes.md](10-integration/controls-and-writes.md). A first
design inferred each cache's provenance from link-state timing; review of
PR #737 reproduced contended-fetch, queued-waiter, rollback and startup
sequences that published wrong units, so decoding follows each value's type
instead (cloud strings vs local ints). Register 68's local name colliding with
the cloud's window-2 start hour is resolved the same way, not by dropping the
name: pylxpweb 0.10.0b15 still emits it for the local read.
A second review round showed type identifies representation, not freshness:
a #282 partial read can carry a stale packed alias beside fresh cloud fields
of the same setting, so disagreeing representations now decode as unknown,
and write seeds are guarded by representation at every merge point
(`resolve_parameter_seed`) instead of being filtered once when built.
A third round showed per-name seeds still collide (two boundaries sharing a
legacy name) and that an absent alias was taken as confirming a seed. Fixed
at the source: pylxpweb now reports per-setting freshness, and with it the
coordinator drops superseded aliases and tracks those seeds per register
(`parameter_settings.py`); the b15 behaviour remains the fallback.
Round 4: a failed fetch must not be read as the snapshot's last read (the
coordinator now compares library read generations), and a register seed whose
metadata was invalidated takes the cache's existing representation or waits.

## 2026-11-14

### ingest | Config entry ID in diagnostics `setup_times` (#722)

Traced HA 2026.11.0's diagnostics wrapper and recorded that `setup_times` keys
are config entry IDs written outside the integration's `data`, so the
integration cannot redact them. Decision: accepted limitation with reporter
guidance; upstream report drafted, not filed. No code changed. See
[the diagnostics owner](10-integration/diagnostics-repairs.md).

## 2026-11-13

### ingest | Historical import PV yield source (#706)

A user follow-up on #706 showed imported PV yield below Monitor Center on every
day checked while the other five series matched (2026-09-16: 41.6 vs 61.7 kWh).
`history_import.py` read `eInvDay` (inverter output) for the yield series, with PV
strings only as a fallback. Its comment claimed `eInvDay` matched the live
`todayYielding` sensor, but [the data mapping](../docs/DATA_MAPPING.md) already
records `todayYielding` as PV yield, not Einv_day. The user's own numbers balance
only with PV energy (61.7 + 12.5 + 15.6 − 6.2 − 36.4 = 47.2 against 46.9 kWh
consumption). Yield now imports `pv_kwh` only, and the fallback was removed so
inverter output can never be imported under the PV yield label.

## 2026-11-12

### ingest | Prepare 3.5.1-beta.22 release cut

Moved the existing Unreleased notes unchanged into the dated beta.22 section in
[the changelog](../CHANGELOG.md) and advanced only the version in
[the manifest](../custom_components/eg4_web_monitor/manifest.json). The section
records the HA 2026.11.0 minimum and existing pylxpweb 0.10.0b15 requirement;
beta.21 remains the last release for HA 2026.10.x. This separates the release
candidate's notes from future Unreleased work without changing runtime behavior,
dependency pins, or historical compatibility and production evidence.

### repin | Use durable peak-shaving change provenance (#707)

Replaced the pre-rebase branch SHA in [controls and writes](10-integration/controls-and-writes.md),
[registry defaults](10-integration/entities-identity-availability.md), and the November 11
#707 entry with the PR change-set reference. Re-verified the scoped claims on
main `ce50c2509d1cb689a2e90eefc907c1a3a5ae2d7e` plus #707; unrelated pins remain unchanged.
The PR reference survives rebasing and follows the existing pre-merge change-set citations.
Corrected stale direct-library-call examples to the verified `select.py` operating-mode
call; peak-shaving numbers use the shared router rather than the library setter.

## 2026-11-11

### ingest | Unified peak-shaving number routing (#707)

Updated [controls and writes](10-integration/controls-and-writes.md) and
[registry defaults](10-integration/entities-identity-availability.md) against
the [PR #707 change set](https://github.com/joyfulhouse/eg4_web_monitor/pull/707) (`number.py` → `PeakShavingNumber`).
The removed separate PS1 class no longer calls the library setter or disables
the power entity on pure-LOCAL connections. All six rows use the named-parameter
router, with off-grid/unresolved families restricted to cloud writes. Historical
verification pins remain in place for unrelated claims.

### ingest | #713 — H105 portal-stored 5% disproves the 10% floor

Updated the [register keeper](40-hardware/registers.md) from issue #713: a
FlexBOSS21 stores a portal-set 5% and returns it through cloud readback. The
entity range becomes 0-100%; 0-4% remain untested. Preserved the limited evidence
for the ceiling and recorded the October 29 #668 user report about relative
cutoffs (equal allowed) without treating it as a verified firmware rule.
Device/portal rejection stays authoritative; no cross-field validation is added.

### ingest | Require HA 2026.11 and remove the Hassfest workaround

Issue #704 raises the floor to HA 2026.11.0, whose core supplies pyserial.
Updated the [quality-gates owner](50-operations/quality-gates.md) and
[orientation](00-orientation/what-this-project-is.md): the manifest drops that
core dependency, daily validation uses current Hassfest, and the redundant
weekly canary is removed. The official `pytest-homeassistant` replaces the
retired custom-component plugin with matching minimum/latest HA pins.
Historical observations in this log remain dated evidence.

## 2026-11-06

### build | Converted llmwiki to an OKF v0.2 bundle

Made `llmwiki/` a conformant [Open Knowledge Format v0.2](https://github.com/GoogleCloudPlatform/knowledge-catalog/blob/main/okf/SPEC.md)
bundle so OKF tooling can search and validate it. The schema owner is
[`_conventions.md`](_conventions.md). No claim, grade or pin changed.

- **Concept front matter.** Every page gained `type`, `title` and `description`. The
  descriptions are the one-line summaries the catalog already carried. Each `sources:` string
  became a `- resource:` entry with identical text. `canonical-for`, `verified-against`,
  `last-verified`, `see-also`, `runbook-status` and `last-executed` are kept as OKF
  extension keys and remain the wiki's own trust record. No page received `generated:` or
  `verified:` because the authoring agents and the human reviewers were never recorded, and
  inventing actors would grade provenance from nothing.
- **Indexes.** OKF forbids front matter on `index.md` (except `okf_version` at the root) and
  lists entries as `* [Title](url) - description`. The root `index.md` now lists the root
  concepts and the seven chapters. Each chapter gained its own `index.md` holding that
  chapter's catalog rows, with the "Owns" text unchanged. The root index's dropped front
  matter claimed only catalog ownership, last rechecked 2026-10-25. The "where to start, by
  task" table moved into [`README.md`](README.md), which already owned the reading order.
  README's directory table moved into the root index as the chapter descriptions, and the
  `60-history/` description now names its dated records.
- **This log.** Its front matter was dropped (reserved file). Entries were regrouped under
  `## YYYY-MM-DD` headings and reversed to newest first, with entries ordered by date and
  then by original append order. The old `## [date] op | subject` heading became
  `### op | subject`. Thirteen positional phrases ("the entry above", "the previous entry")
  were reworded to name the earlier entry, because reversing the order made them point the
  wrong way. The body text is otherwise byte-identical. `repin` was added to the operation
  vocabulary because two existing entries already used it.
- **Agent docs.** `CLAUDE.md` was merged into `AGENTS.md`, and `CLAUDE.md` now imports it.

## 2026-10-30

### ingest | Record #704 validation follow-ups

Updated the [quality-gates owner](50-operations/quality-gates.md) for the #704
follow-up: removed its duplicate workflow source, documented the HACS digest and
comment setting, and recorded the USB constraint drift guard and its scoped
verification pins.

## 2026-10-29

### ingest | Follow up on serial discovery and Hassfest validation

Updated the [quality-gates owner](50-operations/quality-gates.md) against
`b66e04d` and PR #708: serial discovery now uses HA's USB API, pyserial remains
for pymodbus transport until the supported floor moves, and the weekly moving
Hassfest canary is advisory. The canary was added to the workflow table; the #704
section and workflow table were scoped-reverified at `b66e04d`.

## 2026-10-28

### ingest | Pin Hassfest across the pyserial core transition

Updated the [quality-gates owner](50-operations/quality-gates.md) and
[readiness classification](60-history/final-release-readiness-2026-10-23.md)
for #704. The moving development validator rejected a dependency absent from
our supported stable floor but required for serial enumeration. The workflow
at `9cd541907108bfc28437be44696340f39821fbf0` retains the last successful official
image by immutable digest and its normal rules. Supported HA matrix coverage
remains required; this is not a development-HA compatibility claim. Independent
review approved the bounded approach, with candidate CI still required.

### ingest | HYBRID counters cannot fall back to stale HTTP snapshots

Updated [data semantics](10-integration/data-semantics.md), the
[Repairs owner](10-integration/diagnostics-repairs.md), and
[release readiness](60-history/final-release-readiness-2026-10-23.md)
against `0b7cbb6b15efb5fce05f598bc89cf1f7304e308a`. Real released-library fetches reproduce
#702's 16.6-to-2.6 drop: an old HTTP baseline is tested with the shared local
change clock. The consumer now withholds energy during configured local gaps,
including dependent group and chart/carry paths, while preserving runtime fallback
and independent CT authority. The secondary Repairs address defect came from
owner capabilities hiding connection attributes; UI context now uses configuration.
The [validation record](../docs/production/hybrid-energy-fallback-validation-2026-10-28.json)
keeps software evidence separate from production acceptance. Library #396 remains
open for validation history/publication and MID behavior; no hardware test or
statistics rewrite occurred. Data-flow documentation links to the source-rule owner.

## 2026-10-25

### ingest | Authorized b14 publication and bounded dongle investigation

Recorded [b14 publication and verification](../docs/production/pylxpweb-b14-publication-2026-10-25.json)
after the user authorized the required immutable version-tag rule and prerelease.
The sealed wheel/sdist match both indexes and their source/build attestations;
clean offline installed-wheel recovery passes without network attempts. Integration
source `c336cb58ef6be127c03bd3a4b7ac369c06280192` moves both exact pins after
that gate, with both supported HA suites and quality checks passing.

The [later passive checkpoint](../docs/production/candidate-soak-progress-2026-10-25-late.json)
links a brief GridBOSS local-link flag transition to nine local-only control
availability transitions and their natural restoration. Independent review found
#693's bounded investigation acceptance met with explicit evidence gaps. The
[readiness owner](60-history/final-release-readiness-2026-10-23.md) retains the
stricter fresh-acquisition deployment recovery gate under #694 and lineage
acceptance under #666. Neither a warning/root-cause fix nor new production
acceptance is inferred from software-state recovery.

Refreshed the [release-process owner](50-operations/release-process.md) and
[pin-mechanics owner](20-pylxpweb/release-and-pinning.md) against the same exact
source pins. Their former operative manual-dispatch and minimum-floor instructions
were historical, not the current tag-bound sealed-artifact workflow or exact pin.
Useful provenance lessons remain explicitly historical; current guidance follows
the primary workflow and links the dated execution record.

### ingest | Preserve daily acquisition evidence without asserting production acceptance

Source `ca2bbf0bbf086f2b0d798d5d84dbb451845f5b21` adds detached per-value
daily lineage and aware timestamp serialization. Updated [data semantics](10-integration/data-semantics.md) with
the numeric-source/cache/CT contract and diagnostic-only eligibility limits;
updated [diagnostics](10-integration/diagnostics-repairs.md) with capture versus
acquisition time, alias-safe datetime ordering and the remaining unknown-object
boundary. The prior `<datetime>` observation remains true for its deployed pin
and recorded captures. [Readiness](60-history/final-release-readiness-2026-10-23.md)
retains #693/#694/#666 and separate #697 production gates. No existing capture is
promoted into provenance acceptance, and no deployment or publication is claimed.

### ingest | Diagnostics privacy includes HA's Repairs wrapper

Updated the [diagnostics owner](10-integration/diagnostics-repairs.md) against
`c006150eeef0486db30e2c986dba9415b7e0e644` and linked the
[validation record](../docs/production/diagnostics-privacy-validation-2026-10-25.json)
from release readiness. Payload-only aliasing could not reach HA's earlier
Repairs snapshot. Initialization now migrates stable pseudonymous identities and
nonpersistent serialization omits sensitive UI metadata, while history and
recovery survive. Collision-order and numeric battery-serial regressions exposed
additional defects during implementation and now pass. Supported HA matrix and
quality gates pass; authorized private production acceptance remains separate.

### ingest | Long-outage probe overflow fix and delivery boundary

Updated [transports](20-pylxpweb/transports.md) from the primary merged library
source at `a35cf5f6228363cc5f652420e8d288e35ac92e8a`. Bounding the exponent
preserves probe cadence while preventing arithmetic from permanently blocking
recovery. The [release-readiness owner](60-history/final-release-readiness-2026-10-23.md)
separates the resolved source issue from delivery: the integration and production
still use b13, so an authorized library artifact and reviewed dependency update
remain necessary. The fix does not diagnose the recurring production warnings.

### ingest | Partial candidate soak preserves acceptance gaps

Added the sanitized [partial-soak record](../docs/production/candidate-soak-progress-2026-10-25.json)
and updated the [release-readiness owner](60-history/final-release-readiness-2026-10-23.md).
The observed event prefix supports published availability stability, while recurring
warnings and discarded acquisition timestamps leave transport recovery and contributor
provenance unresolved. The natural midnight and full observation deadline remain
future at the recorded checkpoint; no issue is closed on elapsed-time inference.

### ingest | Separate metadata issue acceptance from new redaction gate

Re-read #691's original acceptance rather than inferring it from the broader
deployment checklist. It requires independent review, green CI and an authorized
download without metadata blocking warnings; those conditions are met. The
[readiness owner](60-history/final-release-readiness-2026-10-23.md) now separates
that resolved scope from #697's pre-existing full-download redaction exposure.
Closing #691 must not imply that #697 or final-release acceptance is complete.

### ingest | Candidate deployed; full-download redaction gap retained

The preceding staging checkpoint used a preliminary check broader than the site's
documented operational inputs. Rechecked the canonical inputs before activation;
the operational preconditions passed. Deployed the exact approved candidate with
one restart and verified all 81 installed files, raw EG4 configuration, registry
identity and initial availability. Inactive countdowns now report zero without
duplicate-ID startup warnings; no new metadata blocking warnings accompanied the
post-restart diagnostics request.

The [diagnostics owner](10-integration/diagnostics-repairs.md) records pre-existing
nested-host and outer-wrapper repair-ID exposure found in both private captures.
Filed #697 with sanitized paths only; no private values were published. The
[readiness owner](60-history/final-release-readiness-2026-10-23.md) retains complete
diagnostics acceptance and the longer-soak/provenance gates. No rollback or final
release publication occurred.

### ingest | Authorized candidate staged; operational gate pending

The user authorized the exact prepared candidate, a fresh private backup, one
Core restart and conditional rollback with one additional restart. Created and
verified the fresh backup and staged all 81 candidate files, preserving ownership
and permissions. The operational gate did not pass, so the active component and
running HA process were left untouched. The [readiness owner](60-history/final-release-readiness-2026-10-23.md)
and linked execution record distinguish authorization and completed preparation
from activation and acceptance. Authorization remains valid; recheck the baseline
and operational preconditions before continuing. No acceptance issue was closed.

### ingest | Release preflight after merged countdown fix

Reconciled the handoff with upstream #695 and retained #692's permitted software
acceptance as resolved. The [readiness owner](60-history/final-release-readiness-2026-10-23.md)
now links fresh authenticated read-only production evidence, with HA version and
installed-source verification, non-known state classifications, recurring dongle
connection failures and retrospective natural-midnight recorder observations.
Numeric resets do not establish acquisition provenance or device reset timezone.
The [diagnostics owner](10-integration/diagnostics-repairs.md) records why datetime
placeholders cannot fill that evidence gap. The proposed scope still holds final
publication for #691/#693/#694/#666 acceptance.

Prepared the exact existing-main runtime archive and recorded its digest in the
unexecuted deployment plan. Updated the latest HA/plugin validation pair together.
No deployment, restart, hardware write, clock change, master reconstruction or
release publication was performed.

## 2026-10-23

### ingest | Final-release defects and acceptance boundaries

Reproduced #692's generic/specialized countdown duplication at startup and late
discovery. The [entity owner](10-integration/entities-identity-availability.md)
records one status-backed producer with stable identity. Also replaced the
shared-Modbus conflict fallback with a transport error preserving HA ownership;
the [transport owner](20-pylxpweb/transports.md) retains #350's independent-connection
scheduling boundary. Both fixes have before/after regressions and real HA
lifecycle/ownership coverage.

Updated the [diagnostics owner](10-integration/diagnostics-repairs.md) to identify
#690 as merged source, and appended the released-dependency compatibility result
to the [maintenance record](60-history/maintenance-2026-10-22.md). The
[readiness report](60-history/final-release-readiness-2026-10-23.md) owns validation
and issue classifications; the linked deployment plan remains unexecuted.
Independent review tightened observation thresholds and disabled/eligible entity
acceptance. Production authentication was unavailable, so no historical smoke-test
count was promoted to current live health, and no deployment, restart, hardware
write or release publication occurred.

### ingest | Diagnostics review corrections

Independent review of #690 found an alias-map race across the new executor
await. Metadata lookup now precedes coordinator capture and alias collection;
a refresh-during-lookup regression protects newly appearing device and battery
identifiers. Removed household security/presence detail from the dated public
evidence; the record retains only that operational preconditions were checked.

### ingest | Authorized beta.21 production smoke test and diagnostics blocking I/O

Recorded the authorized beta.20-to-beta.21 upgrade, unchanged registry/config
identity and settled availability, recurring baseline warnings, and untested
acceptance in [the dated report](60-history/production-beta21-2026-10-23.md).
Added sanitized evidence under `docs/production/`; credentials, raw diagnostics,
serials, and private endpoints remain outside Git. The diagnostics download
exposed synchronous package-metadata I/O; updated
[the owning page](10-integration/diagnostics-repairs.md) with the executor fix
and a thread-identity regression test. The diagnostics source was identical
on beta.20, so this finding is not a newly established beta.21 regression.
No test hardware writes, PR merge, patch deployment, or release publication.

## 2026-10-22

### ingest | #176 master-field offer and beta.21 release preparation

Read the new Wall Mount master-data offer on #176 and rechecked the released b13
master decoder and integration projection. Recorded the testimony in the direct
battery semantics owner without claiming universal firmware absence. Known bank
aggregates are distinct from per-pack readings; SOC/capacity withholding is a
separate conservative consumer policy. No duplicate hardware capture is required.
Prepared integration beta.21 metadata and moved the Unreleased changelog, with
HA 2026.10.0 minimum explicit and the published b13 pin unchanged. Publication
will follow exact-head independent review, required checks, and merge.

### ingest | #658 unused-generator follow-up

Read the new reporter comment posted during maintenance: the generator has not
been used yet, which the reporter offers as the likely explanation for the zero
values. Added the cited operating-history testimony to the existing
[schema evidence owner](30-portal-api/schemas-and-scaling.md#gridboss-generator-energy-658).
It supplies no nonzero measurement and changes no scaling, leg-aggregation or
lifetime acceptance boundary. No runtime change or hardware operation.

### ingest | #666 released provenance consumer adoption

Rechecked the full issue/comments against integration cb7b6c8 and released
pylxpweb v0.10.0b13; comments describing b12 are historical. Updated only the
[daily-energy subsection](10-integration/data-semantics.md#422-daily-baselines-follow-conservative-per-field-local-provenance-666)
for the per-field adapter and its conservative acceptance boundary. Entirely
LOCAL, same-HA-day lineage supplies its earliest acquisition; receipt-only,
unknown, missing and mixed-day evidence cannot expire a guard. Numeric and
lifetime handling remain unchanged. Real-library and HA lifecycle regressions
provide software evidence; device reset timezone and cloud/battery/chart
counter-day uncertainty remain on #666.

Implementation verified at `c3c444392de0fb57baef1fa1be1762d6a97c06b7` on base `b95119b`; full-suite coverage, strict typing and tier gates passed.

### ingest | #612 and #659 released family recognition acceptance

Updated only the family-recognition section of
[data semantics](10-integration/data-semantics.md#211-released-recognition-acceptance-612-recognition-only-for-659)
after reading both full issues/comments and pylxpweb PR #382's released sources.
The installed public dependency now contains the exact code-20 LXP and code-2102
EG4_OFFGRID recognition; earlier b12 blocker comments describe an older pin.
Consumer regressions at `e24fc95` use real installed library detection and local discovery,
the integration feature mapper, and number/switch/select setup, including late
discovery and existing off-grid exclusions. This establishes software discovery
behavior, not hardware control semantics or reporter confirmation. No mapping,
write route, battery/energy implementation, historical statistic, or #659
consumption claim changes.

### ingest | Battery cell precision and remaining #574/#176/#384 acceptance

Read the issue bodies, comments and original attachments, including the October 21
#574 clarification that the battery card retained cell decimals. Updated
[the direct battery semantics owner](10-integration/data-semantics.md#direct-battery-projection)
with the HA presentation fix and regression evidence; native voltage scaling stays
unchanged. The tests exercise existing registry precision, all cell channels,
minimum/maximum values and a user display override. These are software checks,
not new hardware validation. Recorded the balance-field contract gap and the
separate serial/CAN join requirement without promoting attachment table labels
into proven semantics or requesting another dedicated-bus capture.

As of this entry, published [pylxpweb b13](https://github.com/joyfulhouse/pylxpweb/releases/tag/v0.10.0b13)
and [integration beta.20](https://github.com/joyfulhouse/eg4_web_monitor/releases/tag/v3.5.1-beta.20)
meet #384's publication/dependency-update prerequisites. The integration still withholds
master SOC/remaining capacity pending deliberate complete-physical-inventory
opt-in and consumer validation; responding configured units do not prove that
inventory. Other master aggregate fields need separate per-pack evidence.
#574/#176/#384 remain open for unresolved acceptance. No release or hardware
write was performed in this maintenance change.

### ingest | #668 LXP AC-charge start/stop evidence

Read the original log, diagnostics, all comments and screenshots, including the
October 21 clarification. Updated the register keeper with the exact model and
firmware, rejected H67=4 with start SOC=5, distinct H161/AC-couple/H227 values,
and the difference between reporter testimony and write proof. Recorded the
missing LXP H160 exposure and remaining acceptance evidence in open-questions.
Added rejection-specific vendor-app guidance to the control error owner; #673
already owns error normalization/rollback. No hardware grade promotion, register
rerouting, new writable control, sentinel coercion or universal inequality.

### lint | Transport audit ownership and claim scope

Independent Astra review separated the constructor/API fact from unsupported
integration-release testimony and corrected the inherited connect citation.
Moved release versions, upstream state and acceptance tracking to
[the dated history owner](60-history/maintenance-2026-10-22.md), retaining stable
backend/ownership contracts in [transports](20-pylxpweb/transports.md). Added the
catalog entry. This corrects the location described in the earlier ingest entry.

### ingest | Library transport maintenance triggers

Read all current comments on library #189, #344, #345, #350 and #363 and the
upstream release/source evidence. Added a scoped current snapshot to
[transports](20-pylxpweb/transports.md), separating the historical pymodbus-only
description from the released backend and shared-unit seams. Independently
compared the three production connection/pacing/adapter modules in the 4.12.5
and 4.12.6 wheels; byte equality is source evidence, not runtime validation.
The upstream shim/lifecycle release triggers and host/shared-consumer acceptance
remain open. No transport behavior or dependency pin changes.

### ingest | #658 GridBOSS generator-energy evidence boundary

Read the issue body, all three comments, and the October 21 PNG. Recorded the
four zero-valued candidate fields and the reported Day/Total selector in
[the portal schema owner](30-portal-api/schemas-and-scaling.md#gridboss-generator-energy-658).
The earlier audit lacked these field names; the new screenshot still cannot
establish electrical-leg aggregation, scaling, or lifetime semantics. Checked
`MidboxData`, `MIDRuntimePropertiesMixin`, the analytics Total request and the
integration GridBOSS mapping at the section's exact pins. Narrowed the older
energy-scaling table to modeled fields so it does not silently license a divisor
for the new candidates. Linked the existing hardware question and catalog;
recorded precise capture requirements. No runtime change or evidence-grade
promotion; #658 remains open for acceptance evidence.

## 2026-10-20

### ingest | October schema and device ownership migration

PR #682 testing exposed October HA schema typing changes and deprecated device
ownership access. Source commit `9ae5cde` migrates forms/services to `probatio`
and uses singular config-entry ownership for topology and registry cleanup.
Updated [config flow](10-integration/config-flow.md) and
[architecture](10-integration/architecture.md): the old Voluptuous and shared-row
cleanup descriptions no longer describe the supported minimum. Invalid-input
regressions and cross-entry cleanup/topology tests verify software behavior;
no hardware claim is made.

### ingest | Home Assistant support starts at 2026.10.0

At `5e3752e`, HACS and test requirements now require HA 2026.10.0, with
minimum/latest core and plugin pairs for 2026.10.0/2026.10.2 on Python 3.14.
Updated the quality-gates matrix and release-process HACS row; historical
validation records remain historical. Published integration beta.20 keeps
its original requirements. The library follows the new HA compatibility
matrix while retaining standalone Python 3.13 support.

### ingest | Entry-scoped GridBOSS registry compatibility

PR #678 full-matrix validation exposed HA2026.9.4 entry-scoped device identities,
while minimumHA2026.1 retains global/shared records. Updated the data-semantics
owner with the capability-selected topology lookup and matching DeviceInfo guard.
Regressions preserve legacy foreign/shared protection and assert independent
markers for newer per-entry identities. This is software ownership evidence.

### ingest | Partial-group observability and independent CT authority

The group sensor state now exposes total and available member counts plus the
lost-member flag. Real station-pipeline regressions cover outage and recovery
with and without complete independent GridBOSS CT energy: paired CT totals
remain authoritative at20kWh today/2000kWh lifetime while inverter-derived
counters stay unknown during the outage. This does not solve missing-member
cumulative-energy continuity for groups without complete independent CT data.

### ingest | Partial parallel-group runtime availability

Updated `10-integration/data-semantics.md` from commit `e5fa860` and its real
ParallelGroup regression tests. A cloud-lost member no longer blanks live
siblings' runtime measurements. Energy keeps fixed membership and remains
unknown during a partial outage; #619 remains open for that continuity work.

### ingest | Resolve legacy mixed groups and first-read source gaps (#661)

Section 4.3.2 now pins `e4ca3f0f23254ee280669854eaafedef1c3e9f27`.
Positive associations of every known GridBOSS elsewhere can resolve legacy
HTTP/HYBRID groups without treating absence as topology proof. Foreign/shared
registry roles are ignored and never overwritten by the classifier or cached
device information. First MID discovery now persists its role before processing
can fail. Added repeated-reload, partial-association and ownership regressions.

### ingest | Verify LOCAL daily snapshot provenance against pinned library

Rechecked the energy and MID register assembly, data conversion, and device
acceptance paths at pylxpweb `v0.10.0b12` (unchanged in those files at
`0ee50a84ad48a48bd8a8f3233fa98ddcf3bb5f32`). Updated data-semantics section
4.2.2 with the absence of per-field cached energy carry-forward into fresh
snapshots, MID subblock failure behavior, and unchanged scope limits.

### ingest | Scoped LOCAL daily guard expiration (#666)

Added data-semantics section 4.2.2 at `a9bab41`. Accepted LOCAL physical-counter
snapshots now carry acquisition timestamps through mapping; daily baseline
expiration follows sample-day changes instead of publication/access time.
Documented the undated restore policy and kept cloud/aggregate/battery gaps
explicit under issue #666 and library dependency #383. No hardware reset-clock
semantics or cloud freshness claims are inferred from these software tests.

### ingest | Direct battery independent-review corrections

Commit `7bbb0b2` supersedes the initial master reconstruction gate: all master
SOC/remaining capacity is withheld because the real released decoder can add
655.36 Ah at low SOC, even with complete topology. Upstream issue
https://github.com/joyfulhouse/pylxpweb/issues/384 records the reproducer.
Config-flow and identity owners also record complete-poll shutdown draining,
atomic effective polling options, changed-endpoint validation, and explicit
address-removal policy. Regression tests and independent review cover these
software paths; no new hardware validation is claimed.

### ingest | Dedicated direct battery bridge

Recorded the direct battery implementation at `6e5115c` in config-flow,
data-semantics and entities-identity-availability. Updated obsolete discovery
guidance. Identity is explicit entry/unit address; bank aggregate master
fields and incomplete/unreconstructed master SOC remain unknown. Later #574
reporter evidence resolves its earlier passive-capture gate only for the
observed Z02T11 dedicated bus. Broader #176 acceptance remains open.

### ingest | Portal-supported start discharge zero

Issue #628 supplies reporter portal evidence that the LXP start-discharge
threshold accepts 0 W; the 50 W default is not its minimum. Updated the H116
keeper row with that scoped evidence and widened integration validation only
for positively identified LXP inverters. No
new register routing or hardware-semantic proof is claimed.

### ingest | HYBRID measurement entity startup (#653)

Updated data-flow-by-mode from f6abc8c and real HA lifecycle regressions.
Previously registered eligible inverter/bank keys are seeded unknown before
platform setup; first local data no longer needs to create those entities.
Both delayed and hung-read scenarios fail on the baseline and pass with the
change. Poll timing and never-observed sensor discovery are unchanged.

### ingest | Physical-device hybrid conversion

Updated [config flow](10-integration/config-flow.md) from `9ea6c83`: onboarding
now correlates discovered serials with existing entries and offers an in-place
hybrid conversion. Reviewed guards include both directions of partial overlap,
concurrent target changes, identity conflicts, and retained options. The prior
separate unique-ID namespaces alone could not prevent physical duplicate entries.
No hardware capability or register claim changes.

### ingest | Cloud write rejection normalization

Updated [controls and writes](10-integration/controls-and-writes.md) from
`ad79479` and the primary #668 traceback. The router previously allowed
LuxpowerAPIError to escape into HA as an unexpected exception; known library
cloud failures now retain their cause inside HomeAssistantError. Regression
tests reproduce the original failure and assert rejected SOC writes publish
4 then 100 without cache seeding. No register limits or hardware evidence
grades change; #668 remains open for control intent and firmware evidence.

### ingest | Deliberate LOCAL startup measurement placeholders (#653)

Rechecked the static first refresh and documented the observable initial `unknown`
in the data-flow owner and troubleshooting guide. Entity setup must remain
independent of a stalled read; the real-HA regression covers first refresh,
platform forwarding, eventual measurements and a never-completing read. The
separate HYBRID transport-only discovery delay remains explicitly unresolved.

### lint | Correct stale SOC routing and peak-shaving provenance (#606, #609)

Rechecked `number.py` at integration `98ae596` against the register keeper's
H160/H161 family rows and the routing owner's fail-closed policy. Corrected
`docs/DATA_MAPPING.md`: family floors and cloud-only off-grid/unresolved
writes already shipped in PR #600; the old ungated-local-write warning was
false. Firmware proof remains limited to decoded CEAA/CCAA images, and live
cloud toggle evidence remains limited to the tested hybrid units.

Rechecked pylxpweb `80e8221` H208/H219 holding definitions cited by
[`40-hardware/registers.md`](40-hardware/registers.md). Corrected only the
stale `const/limits.py` provenance comment: the library carries the same
40.0-64.0 V maintainer guard since b8. Numeric limits, routing, keeper
ownership and evidence grades are unchanged; no new hardware evidence exists.

### ingest | Persist group consumption authority across restart (#661)

Rechecked section 4.3.2 at `b6cd11019110f79b9fbd60bc8fb8be2c90c67a9a`.
The earlier runtime-only marker did not protect the first poll after reload.
Entry-owned registry group roles now retain CT authority while MID discovery is
missing; legacy unclassified groups in known-GridBOSS entries remain unknown.
Documented confirmed inverter groups, explicit removal/reset, and software
regressions across three connection modes without asserting discovery freshness.

### ingest | GridBOSS consumption source continuity (#661)

Updated data-semantics section 4.3.2 against `ac4174d772c67004a8104ae62c42ffb7f430ac0d`.
The shared overlay no longer substitutes zero for absent CT components or retains
an inverter balance through a gap. HTTP failure and temporary MID discovery loss
are covered alongside LOCAL; prior stale-source guidance described the old code.
Evidence is coordinator regression coverage, not a hardware outage capture.

### ingest | Retain known GridBOSS startup topology (#664)

Updated data-semantics section 4.3.1 against `d889f82feb88e75d4518fd09d5efc8224e8618ad`.
Existing HA registry ownership now seeds the exclusion before first publication;
partial cloud startup no longer prunes that evidence. Documented the explicit
reset via guarded device deletion/reload or LOCAL configuration removal. The
previous entity-lifetime-only explanation left the restart window unresolved.

### ingest | GridBOSS threshold effectiveness remains unproven

Review of PR #639 removed `is_effective` and `active_control_mode` from the
port threshold entities: inverter H179 does not establish the GridBOSS's
active regime, and the reported portal behavior disagreed with that inference.
[Issue #670](https://github.com/joyfulhouse/eg4_web_monitor/issues/670) tracks
the required hardware evidence. The configured control options remain display preferences. The evidence
needed to resolve this now belongs to
[open hardware questions](40-hardware/open-questions.md). No hardware grade
was promoted. The 2026-09-30 entry's "every kind" wording describes the
representative Smart Load tests listed in `const/midbox.py`; it does not
establish a write test for every AC Couple or voltage field.

The same review reproduced a long-running option-read failure overflowing
the exponential backoff before its cap was applied. The retry calculation
now stops doubling at the configured interval, retaining successful blocks
when another block remains unsupported. Regression tests cover both findings.

## 2026-10-14

### ingest | #629 guidance meets the smart port Smart Load Enable switch

Upstream's #629 guard (beta.18/19) told users the integration does not expose
the per-port Smart Load Enable flag and sent recovery to the portal. The smart
port options change (#639) exposes that flag as a switch for a GridBOSS with a
configured local transport. Updated the #629 postmortem pointer in
`60-history/bug-postmortems.md` (was "follow-up work in #638") and added a
GB-H229 cross-reference to the #629 section of `40-hardware/gridboss.md`. No
grade changed: nothing captures an Unused write clearing GB-H229, so the #629
side effect stays `asserted-unverified`. Both pins note that the new sentences
are verified against the #639 branch, not a merged commit. The user-facing
recovery steps (`docs/CONFIGURATION.md`) and the Unused error text in
`select.py` now name the switch when it exists and the portal otherwise.

### ingest | Landed consumption and listener evidence for beta.19

Re-verified data-semantics sections 4.3.1-4.3.2 at mainline `89fe2957f6b2e6c4132ea1c0e979354a02bf1b1e`
for PR #665: effective consumption state class, entry-lifetime latch, first
GridBOSS recognition dispatch, and the separately tracked group CT fallback.
The cited source and lifecycle regression definitions exist at that pin; its
production and test trees equal the independently reviewed combined candidate
`84b39c4`. Only these sections receive the new pin and verification date; other
scoped claims retain their pins. Prior log content is unchanged.

## 2026-10-13

### ingest | Landed select protection and restore evidence for beta.19

Rechecked PR #662's select guard/status/regression claims at mainline
`8289d6f4558e1aa8779a0a49e6c21816f337ee29`, and PR #663's restore eligibility,
regressions and inheritance at `0708cc52d101dfcaff7e1f813c14d51ce6dae717`.
Updated those scoped citations and the consumption upgrade-guidance link to the
beta.19 changelog heading. The GridBOSS reported-side-effect section, its
postmortem link and catalog ownership row were also rechecked; their reporter
and firmware/portal evidence grades are unchanged. Restored the older page-wide
pins beneath explicit scoped verification comments, avoiding an unsupported
claim that unrelated firmware, catalog or historical entries were reverified.
PR #665's final mainline repin remains pending its merge.

### ingest | Consumption evidence after rebasing PR #665

Re-verified the scoped consumption and listener claims at `7b597aa0592665aad2e54f94dd764849f25315c4`
and `363580713692385c5c730da15824d3f1395e5753` after rebasing onto merged PR #663.
The production tree and tests match the independently reviewed combined candidate
`84b39c4`; conflicts preserved both changelog entries and append-only wiki
histories. Updated the owner page to reachable branch pins without modifying
prior log entries.

### ingest | GridBOSS recognition dispatches unchanged inverter listeners (#665)

Updated [data semantics §4.3.1](10-integration/data-semantics.md#431-gridboss-per-inverter-consumption-is-not-a-resetting-meter-648)
against implementation commit `a339e7a`, scoped to the listener-dispatch claim;
other sections keep their prior pins. The previous mocked-coordinator test did
not prove that real scoped dispatch reached unchanged inverters on GridBOSS
arrival. The real coordinator/HA regression now covers arrival, type recognition,
published metadata, disappearance and a subsequent energy drop for both
consumption keys, and checks ordinary notifications remain scoped. The sensor
latch remains entity-local; restart persistence stays separate in #664.

### ingest | Startup topology window in consumption exclusion (#664)

Kimi K3 review of #648 confirmed that the exclusion latch is entity-local and
not persisted. Rechecked the state-class property and LOCAL static startup data
at `883f403`: explicitly configured GridBOSS devices are recognized immediately,
while a missing/unidentified device can delay the exclusion after restart.
Filed #664 with a clear evidence limit: the metadata transition is code-verified,
but production miscount in this exact startup window was not captured. Recorded
this scope in data-semantics rather than presenting late discovery as persistence.

### ingest | Missing GridBOSS CT consumption overlay fallback (#661)

The #648 adversarial review identified a separate group-source fallback.
Rechecked the group balance computation, conditional CT overlay and HTTP
MID-processing catch at `883f403`, then reproduced the helper/entity boundary:
missing CT data leaves approximately 19 -> 17 kWh published as
`total_increasing`. Filed #661 for the coordinator failure-path fix and recorded
the limitation in the owning data-semantics page. This is source-selection
evidence, not a hardware proof or a claim that CT counters normally decrease.

### ingest | GridBOSS per-inverter consumption statistics (#648)

Read issue #648 and the balance implementation, then recorded the metadata fix
at `883f403` in [data-semantics](10-integration/data-semantics.md#431-gridboss-per-inverter-consumption-is-not-a-resetting-meter-648).
A difference of monotonic component counters need not be monotonic. Inverter
daily/lifetime consumption therefore loses statistics eligibility after GridBOSS
discovery, with a latch through missing polls and the effective class passed to
the entity guard. Group and CT meters retain their metadata. The production scan
is issue-reported evidence; the missing AC-coupled term stays unproven. The
existing contested lifetime-source narrative is not resolved by this change.

### ingest | Restore fix evidence after rebasing PR #663

Re-verified the scoped restore eligibility and inheritance claims against
`a63b5328c8d527b857322d8b185b9d8d4f87b7d2` after rebasing onto merged PR #662.
The restore source and tests are unchanged from `3727ff0`; the rebase only adds
the reviewed select guard and preserves both append-only wiki histories.
Updated the two owning pages to the reachable branch code pin; prior log entries
remain unchanged as history.

### ingest | Daily restore eligibility rejects fresh nonnumeric states

Re-verified the restore implementation and actual HA remove/re-add lifecycle tests
at `3727ff07f35d02de5b059e06f3ed1ceaab9c7e2a` and updated only
[data-semantics.md §4.2.1](10-integration/data-semantics.md#421-restart-baseline-restoration-649).
A same-day `last_updated` alone was insufficient: an unavailable publication after
midnight retained yesterday's numeric native payload and incorrectly clamped the
reloaded daily sensor. Daily restoration now also requires a finite numeric display
state as eligibility, while the native payload remains the baseline and lifetime
restoration is unchanged. Recorded the conservative loss of same-day daily dip
protection after a nonnumeric shutdown and linked separate running-entity issue
#666. Lifecycle tests cover all three guarded classes on HA 2026.1.0 and 2026.9.4.
Grade: `verified-against-code`; other page sections retain their existing pins.

### ingest | Restore the energy dip guard across HA restarts (#649)

Read the shared sensor bases, HA native restore lifecycle and sensor mappings.
The original bases discarded their comparison baseline on entity recreation;
first-publication regression tests fail on `5f42769` for all three sensor classes.
Recorded the fix at `447e5ef5d5ed0e24496aa423325a51406905679c` in
[data-semantics.md §4.2.1](10-integration/data-semantics.md#421-restart-baseline-restoration-649),
with the new multiple-inheritance edge in
[entities-identity-availability.md §1](10-integration/entities-identity-availability.md#1-inheritance-graph).
The owner page explains native-unit validation, daily local-date eligibility and
why restoration must seed only the guard rather than publish stale live data.

### ingest | #629 GridBOSS mode write and independent enable state

Read issue #629, integration write/status paths, and the public pinned
pylxpweb control helper. Filed the reported Unused side effect in
[GridBOSS](40-hardware/gridboss.md), graded `asserted-unverified`: no raw
before/after pair supports a hardware-grade promotion. Recorded the software
root cause and pre-write rejection at `c79b772` in
[bug postmortems](60-history/bug-postmortems.md). Updated the index ownership
row and checked mode/Unused claims across the wiki; the existing packing
grades remain unchanged. Mode readback had concealed an independent disabled
flag, so the fix blocks the destructive trigger rather than inferring that
mode convergence proves load enablement. Recovery remains explicit; broader
per-port settings are tracked by #638. Historical postmortem table checks
retain their explicit old pins; the new section has its own newer scope.

### ingest | Assign the smart-port registry-authority rule to its owner

Filed the current rule in [architecture section 4.2](10-integration/architecture.md#42-smart-port-read-identity-and-registry-authority),
beside the registry hygiene passes, and extended its `canonical-for:` and index row.
The earlier 2026-10-13 entry "Superseded cloud records cannot authorize smart-port registry changes" records the defect and fix history; the architecture page owns
the current behavior at mainline `82bd1fbb2f360347bb68d7a448a1985c0e0e3294`.
Explicitly retained the separate provisional-adoption fallback: an unvalidated
record is barred from validated-mode decisions, not from that existing fallback.

Authority still requires complete, valid port statuses in the filter at that pin;
a distinct accepted cloud record alone does not bypass those existing checks.

### ingest | Superseded cloud records cannot authorize smart-port registry changes

PR #642 landed at `82bd1fbb2f360347bb68d7a448a1985c0e0e3294`. Its final review
reproduced a registry deletion with pinned `pylxpweb==0.10.0b10`: after local
port data superseded a cloud record, link-down and a failed cloud fallback
could validate the older record and remove an aggregate entity still in use.
Removing the missing-read timestamp update alone did not fix the defect.

Re-read `coordinator_mixins.py` at the landed commit: `_SmartPortRead` separates
cloud identity from the last served read and its registry authority;
`_smart_port_read_stamp` remembers even an unobserved startup cloud baseline;
`_smart_port_cloud_read_superseded` withholds validation from superseded cloud
replays. A newly accepted distinct cloud record restores authority. Missing
local statuses remain unstamped for the existing unvalidated-adoption fallback.
These claims are `verified-against-code` at the mainline commit above, including
`tests/test_smart_port_devices.py` ->
`TestIssue641.test_superseded_cloud_cannot_authorize_registry_changes`, which
exercises real device refreshes, migration, and the deferred cleanup callback.
The prerelease changelog describes the registry protection. Earlier log entries
remain historical accounts of the preceding implementations.

### ingest | PR #657 post-merge verification completed

Completed the REQUIRED POST-MERGE ACTION recorded on 2026-10-13: re-read the
landed implementation with `git show b6644539588d189e4a2fc671b3730609555037e8:<path>`.
Updated [architecture §3.2](10-integration/architecture.md) for
`ParameterManagementMixin.async_wait_for_missing_parameters`;
[controls and writes §9](10-integration/controls-and-writes.md) for
`control_capability_signature`, `setup_control_entity_discovery` / `_rediscover_controls`,
`_migrate_model_prefixed_unique_ids`, `_backs_loaded_entity`, and the number/switch
route signatures; and [entity lifecycle §6](10-integration/entities-identity-availability.md)
for `_async_setup_entry`, `_INITIAL_PARAMETER_WAIT_SECONDS`, and the bounded wait.
The immutable mainline commit `b6644539588d189e4a2fc671b3730609555037e8` now licenses
only these claims in scoped front-matter notes and inline citations; PR #657 remains
provenance. Refreshed `last-verified: 2026-10-13` with explicit scope, preserving
all unrelated verification pins and dates. No wholesale reverification is claimed.
All earlier log entries remain unchanged.

### lint | PR #657 verification-source notes and release-cut re-pin tracking

Re-verified the added parameter-wait method and setup behavior, and the control-discovery
section, against PR #657 head `63dd93a`. The inline PR citations identified the in-flight
source, but the front matter did not distinguish those claims from the older page pins.
Added scoped verification-source comments to
[`architecture.md`](10-integration/architecture.md),
[`controls-and-writes.md`](10-integration/controls-and-writes.md), and
[`entities-identity-availability.md`](10-integration/entities-identity-availability.md).
Existing pins continue to license the older claims; the inline PR #657 citations license
only the added claims, following the #559 / #600 precedent.

**REQUIRED POST-MERGE ACTION (release cut):** re-verify the PR #657 change-set claims
in those three pages against the mainline merge SHA and re-pin their front matter
accordingly, refreshing `last-verified:` without implying that unrelated older claims
were re-verified. This entry tracks the pending action; merge has not occurred.

## 2026-10-12

### ingest | Smart-port devices: issue #641 follow-ups (LOCAL poll test, cloud read identity, rename hint)

The three non-blocking findings left open by the #632/#640 reviews. (1) The LOCAL forced GridBOSS
poll (`coordinator_local.py` → `_async_update_local_data`, `or serial in awaiting_port_mode`) had
no test: deleting the line kept the suite green. It now has one that drives the real method with
no transport interval elapsed. (2) The read stamp `SMART_PORT_READ_KEY` came from the MID device's
`_last_refresh`, which pylxpweb advances on every accepted cloud refresh, including one answered
by the client's `midbox_runtime` response cache. So one portal payload could count as both reads
`PortSensorEnablement.REQUIRED_READS` asks for. On the cloud path (no transport, or
`transport_link_down` with the cloud fallback serving) an accepted refresh whose payload
(`MidboxRuntime.midboxData`) equals the one already counted keeps its stamp
(`coordinator_mixins.py` → `_smart_port_read_stamp`, `_cloud_payload`, state held per MID device
object); a cloud reading counts again only when the portal returns a new record. Complete local
transport reads still use `_last_refresh`. A healthy transport refresh with any missing port
status falls back to the prior cloud status in pylxpweb and emits no read stamp. The held cloud
payload identity is refreshed, while the validation authority marker stays unset so every
unstamped unvalidated cycle can count toward the existing adoption fallback. Why the
earlier entry was wrong: [2026-09-28] called the stamp "the MID device's last successful refresh"
and treated that as a read, which holds for a register read and not for a cached HTTP response.
Two things issue #641 states did not survive a check against the code. The cache lifetime is not
pylxpweb's 20 s default: `coordinator_http.py` → `_align_client_cache_with_http_interval` sets it
to the HTTP polling interval, and HTTP-only mode ticks at that same interval, so "Cloud sensor
interval below the TTL" is not the trigger. The exposure is HYBRID with a cloud-served GridBOSS
(the coordinator ticks at the local rate) and any extra refresh inside the interval. And the
issue's suggested key, the server timestamp, is unsafe as an identity: whether a midbox payload's
`serverTime` is the request time or the record's time is not established here (no portal capture
pair was taken), so the rule compares the whole payload and does not depend on it. Blind spot:
while the portal serves the same record (dongle offline, `lost`), cloud reads stop being counted,
so the sync does not act on a frozen mirror. (3) A port with a single legacy power/current entry
adopts it whatever the port's mode, so its entity ID can name the other mode. Behaviour unchanged;
the adoption logs a rename hint at info when a validated read already names the mode, and otherwise
marks the entry (`smart_port_named_for`) so the registry sync's first validated active mode logs it
(`smart_port_devices.py` → `_settle_rename_hint`). LOCAL always takes the second route: it adopts
on its static first refresh, before any port status is read. `docs/CONFIGURATION.md` documents it.
No wiki page stated the stamp's source, so no page changed.

### ingest | Durable PR citations and foreign control ownership without legacy entries

Re-verified [PR #657](https://github.com/joyfulhouse/eg4_web_monitor/pull/657)'s implementation.
The earlier `e804788` and `9ebd2b8` implementation pins were superseded by a branch rebase;
main also uses rebase merges, so another branch SHA would not provide durable provenance.
Updated [controls and writes §9](10-integration/controls-and-writes.md),
[architecture §3.2](10-integration/architecture.md) and
[entity lifecycle §6](10-integration/entities-identity-availability.md) to cite the durable
PR artifact and explicitly use its own implementation as the verification target.
Preserved the pages' older verification metadata and all previous log entries.
The foreign stable-ID ownership check now precedes the no-legacy early exit: the
conflicted control is skipped and warned once even on an entry with no legacy matches,
without writing either entry's registry records. Number/time regression cases also
check ordinary no-legacy setup offers all controls without registry writes.

### ingest | Keep stable controls; restore page provenance and pin the added wait method

Re-read [PR #657](https://github.com/joyfulhouse/eg4_web_monitor/pull/657) at
`9ebd2b8a567753125631c2e756fdfd931e7e7e6b`. Corrected [controls and writes §9](10-integration/controls-and-writes.md):
an existing same-entry stable control is always kept untouched; only unloaded legacy entries
are removed, with WARNING logs naming both IDs. The prior plain-stable replacement rule
could remove the working control and promote a user-disabled legacy entry, changing the
target used by automations and losing settings the predicate did not inspect. That policy
is withdrawn; the previous log entry remains as append-only history. No-stable selection
and foreign-entry conflict handling retain their existing rules. Restored both owner pages'
pre-existing page-level verification pins, dates and provenance comments; the re-verified
§9 and [entity lifecycle §6](10-integration/entities-identity-availability.md) claims cite
this implementation pin inline. Added the missing immutable method citation to
[architecture §3.2](10-integration/architecture.md), leaving its older page pin intact.
Confirmed the cited symbols with `git show` at the implementation commit.

### ingest | Control migration ownership and preservation; durable setup evidence

Re-read [PR #657](https://github.com/joyfulhouse/eg4_web_monitor/pull/657)'s implementation at
`e804788d73ed779c13a90fde5d4a4c824bbe2e4f`. Updated [controls and writes §9](10-integration/controls-and-writes.md)
for foreign config-entry conflicts, promotion of plain stable duplicates, preservation of
customised or loaded stable entries, deterministic creation-time ties, and WARNING removal logs.
The earlier rule treated a stable ID anywhere in the registry as this entry's survivor and
could delete its legacy controls; blindly keeping a plain third entry also discarded the
original entity ID. Updated [entity lifecycle §6](10-integration/entities-identity-availability.md)
for measured INFO timeout logging. The prior mutable-branch citations could not verify the
new claims at the pages' declared pins; replaced them with this immutable implementation pin
and checked each cited symbol via `git show`. Refreshed verification metadata while preserving
older sections' historical pins. The 2026-10-05 entry remains as append-only history;
this entry corrects its branch-based provenance and incomplete migration rule.

## 2026-10-05

### ingest | Control setup waits for parameters; legacy control IDs collapse (#656)

Branch `fix/control-setup-order-656`. Two code changes, filed where they are owned:
`10-integration/entities-identity-availability.md` (control platforms are forwarded after a
bounded wait for the first parameter read) and `10-integration/controls-and-writes.md` §9
(the model-prefix migration now keeps one legacy entry and removes the rest);
`10-integration/architecture.md` lists the new mixin method. Wrong before: the §9 row said
ambiguous legacy entries were "left untouched", which on a HYBRID install whose model was
reported two ways meant three entities per control, two of them permanently unavailable
(#656, 80 warnings in the reporter's log). The wait is grounded in #653's recorder data
(37 controls unavailable for 1–20 s at startup after #652), not in a log of the mechanism.

## 2026-10-04

### ingest | Correction: the manifest pins plain pylxpweb, not the modbus-connection extra

The earlier 2026-10-03 entry says the manifest pins `pylxpweb[modbus-connection]==0.10.0b10`. That
was true at e75acca and is no longer: since 401b3b6 the manifest pins plain
`pylxpweb==0.10.0b10`. The extra requires `serialx>=1.8.2`, and Home Assistant's
`package_constraints.txt` pins `serialx==1.7.0` on 2026.5.0 and `serialx==1.8.0` on 2026.6.0, so
the integration's requirements could not install there (the hacs.json floor is 2026.1.0). `modbus`
stays in `after_dependencies`: from 2026.9.0, core's `modbus` manifest pins
`modbus-connection[tmodbus]==4.10.0` and `tmodbus==0.6.2` (serialx arrives transitively), so
`esphome://` serial ports and the shared `async_get_unit` path need Home Assistant 2026.9 or newer.
CI job `bronze-requirements-resolve` resolves the manifest's requirements under each HA minor's
constraints from 2026.1.0. No other `llmwiki/` page claimed the extra pin.

## 2026-10-03

### ingest | pylxpweb 0.10.0b10 Modbus backend seam wired into the integration

The manifest now pins `pylxpweb[modbus-connection]==0.10.0b10` and lists `modbus` under
`after_dependencies`. A stored per-transport `backend` key (absent or null means `auto`) reaches
`TransportConfig.backend`, feature-detected like the read block size (#254). The new
`ha_modbus.py` gives each coordinator a raw-transport factory that injects Home Assistant's
`async_get_unit` (core 2026.9+, feature-detected by import, not version) only when the backend
resolves to `modbus_connection` — `auto` on TCP or a local serial path stays on pymodbus and the
owned link, so the Waveshare transaction-ID workaround still applies there. Units are memoised per
link params and unit ID because every `async_get_unit` call adds a hold released only at entry
unload (`homeassistant/components/modbus/connection.py` at 2026.9.4). Discovery keeps the owned
path: core's config-flow variant is an async context manager and the discovery capability is
created synchronously. Not yet ingested into
[transports](20-pylxpweb/transports.md), which is still verified against `pylxpweb@204b95d`;
its backend/`unit=` rows need a re-verification pass against `v0.10.0b10`, not a local edit.

## 2026-10-02

### ingest | Smart-port devices: cloud current, provisional fallback, foreign targets

Follow-up to PR #632, merged with three review findings still open; fixed by the maintainer.
(5) The PR treated per-port current as Modbus-only, but the cloud carries it: the portal's
`smartLoad{N}L{1,2}RmsCurr` (÷10) maps to pylxpweb `smart_port_N_lX_current` (`transports/data.py`
at `v0.10.0b9`), which `_process_mid_device_object` puts into `smart_load{N}_current_l{1,2}`. So
HTTP-only installs would have had their current entities orphaned. Current sensors are now created
with a local transport or once the data has a per-port current key (`reports_port_currents`), and
adopted regardless of transport. (6) The #195/#248 fallback picked Smart Load whenever both key
families were present, and on that path they always are: pylxpweb's `_get_ac_couple_power` returns
the Smart Load registers as AC Couple power when the status is unreadable, so the readings cannot
separate the modes. A fallback adoption is now marked, and the registry sync's first validated
active mode settles it, swapping the two legacy entries back if it disagrees. (7) The migration
skipped a target held by another config entry but did not report it, so late registration created
an entity with that unique ID, and HA's `async_get_or_create` moved the other entry's registry
entry to this one; such targets are now returned as not-to-create. Why the earlier entries were
wrong: "Modbus-only" came from a code comment, not from the library; and "adoption is final"
assumed the fallback rule was evidence, when on the skip path it is a tie-break. Updated
[architecture §4.1](10-integration/architecture.md) and
[entities §5](10-integration/entities-identity-availability.md).

## 2026-10-01

### ingest | Smart-port devices: review fixes to adoption and the registry sync

Maintainer review of PR #632 found four defects, all confirmed against the code and fixed.
(1) The deferred-adoption listener treated "not in the migration's returned deferred set" as
"adopted", but the migration skips a GridBOSS absent from `coordinator.data`, so one update
without it created the contested sensor fresh and stranded the legacy entry. Port sensors are now
added by one listener (`sensor.py` → `_async_register_port_sensors`) only for a GridBOSS present in
that update and already registered as a device. (2) On #195/#248 firmware no read is ever
validated, so a contested sensor was deferred for good; `serials_resolving_unvalidated` now lets
`resolve_port_mode`'s key-presence rule decide after `UNVALIDATED_READS_BEFORE_FALLBACK` reads and
`UNVALIDATED_SECONDS_BEFORE_FALLBACK`, and `SMART_PORT_READ_KEY` is stamped on unvalidated reads
too so they can be counted. (3) A GridBOSS first reported as `type: gridboss` after setup (LOCAL
config without the flag, or absent) never got port sensors; the same listener adopts and adds them.
(4) The registry sync looked unique IDs up registry-wide and could flip another config entry's
entities; `_apply` now checks the owner. An adversarial review of those fixes then found a setup
race (the first real LOCAL read landing between entry setup's migration and the sensor platform's
setup — the platform now reruns the idempotent migration against the data it builds from), that a
count-only fallback could mis-adopt on a normal unit with three status-less reads (hence the time
bound; adoption is final), a registry scan on every update while a contested port stays unused
(now once per changed read), and the migration superseding this entry's legacy entry when another
config entry held the target. Why the earlier entry was wrong: it said contested power/current "is
now decided only by a validated read", which is exactly what lost those sensors on firmware that
never validates. Updated [architecture §4.1](10-integration/architecture.md) and
[entities §5](10-integration/entities-identity-availability.md) (rows footnoted to this change).

## 2026-09-30

### ingest | Smart port options — live write test (port 4)

Wrote every kind of smart port option from Home Assistant (build `+smartports.11`) on port 4,
set to Smart Load for the test and back to Unused after. Each write read back over the dongle as
expected and was reverted, and the full 20 / 229-317 / 2099-2104 set matched the pre-test read
afterwards. Raw pairs are in the `const/midbox.py` docstring. GB-H229 b15 (port 4 shedding) moves
from `inferred` to `portal-correlated`: our write set it and the portal showed port 4's shedding
enabled. Not `hardware-toggle-proven`, because the change came from our write rather than a vendor
control. New open question: with the FlexBOSS21 reporting voltage control (register 179), the
portal still greyed port 4's Smart Load voltage fields. So the portal's SOC-vs-voltage greying
isn't driven by the inverter regime, and the entities' `is_effective` attribute (which reads
register 179) is unproven as a statement of what the GridBOSS applies. Recorded in
`const/midbox.py`, `docs/CONFIGURATION.md` and `docs/DATA_MAPPING.md`.

## 2026-09-29

### ingest | GridBOSS 2101 b4 pinned — port 4 "based on"

Resolved the open GB-H2101 b4 row with a portal round trip on the live GridBOSS: port 4 set to
Smart Load, based on SOC/Volt → Time cleared only b4 (2101 0x3e → 0x2e), and the revert restored
0x3e with port 4 back to Unused. Graded `hardware-toggle-proven`; the ambiguity came from the
mobile app, whose port 3 "Time+SOC/Volt" choice had also set b4 — the app writing port 4's bit,
consistent with its earlier unreliable readback. The `UNPINNED_BASED_ON_PORTS` guard from the earlier
review-corrections entry is removed; port 4 gets its Based On select like ports 1-3.

### ingest | Smart port options — adversarial review corrections

Two adversarial reviews of the smart port options change found defects the earlier entry "GridBOSS smart port option registers (229-317, 2101)"
recorded as fine. Code: HYBRID writes all failed (`get_local_transport` never searches
`station.all_mid_devices`; the tests mocked that lookup); the verify read came before the
GridBOSS's sub-second revert window, and the write seed's 30 s settle window then hid a revert
or portal change. Evidence: the `hardware-toggle-proven` row cited `const/midbox.py`, which then
held prose, not the raw before/after pair the grade requires — the docstring now records every
raw pair, and the step that changed several ports at once is marked not attributable bit by
bit. Ledger counts were wrong (b13 double-graded in the b0-b14 row; 230-269 counted 36).
Port 4's based-on bit (2101 b4, `inferred`/unresolved) is no longer read or written at all
(`UNPINNED_BASED_ON_PORTS`), rather than shipped with a doc caveat: a wrong-bit write would
read back as written (#476), so no verify could catch it.

### ingest | GridBOSS smart port option registers (229-317, 2101)

Pinned the per-port smart port settings (enables, "based on", SOC / voltage thresholds,
shedding, time windows) on a live GridBOSS (fw IAAB-1300) by making one portal or app change
at a time and diffing dongle reads of 229-317 and 2099-2104. The cloud range read already names
every register, which fixes register → field; the diffs pinned byte order (low byte = start SOC,
= window hour), scales, and bit positions. Only the port 2 shedding / based-on round trip was
restored, so only it meets `hardware-toggle-proven`; the rest is `portal-correlated` or
`inferred`. The mobile app over local WiFi was not a reliable readback (showed port 3 shedding off
while register and portal had it on), so the portal was the reference. Open: port 4's based-on
bit (2101 b4) collides with a mobile-app "Time+SOC/Volt" write on port 3, and the bit positions of
the cloud's `BIT_SMART_LOAD_BASE_ON_TIME_SOC_VOLT_n` are unknown. Added the
[GridBOSS ledger rows](40-hardware/registers.md#gridboss-register-ledger) (footnoted to this
change's `const/midbox.py`, not the page pin); `docs/DATA_MAPPING.md` §5 and
`docs/CONFIGURATION.md` "Smart port settings" describe the shipped entities.

### ingest | Current-HA fixtures and fail-closed required CI summaries

Read `c94b18c` / `d320f5d` and their regression tests. Updated
[quality-gates](50-operations/quality-gates.md): registry fixtures now respect
config-entry-scoped identity, offline Modbus failures are explicit, and the
negative wall-clock test restores time before HA teardown. Required summaries
run even after dependency failure and reject every result other than success;
previously skipped required summaries allowed a merge despite failed coverage.
No socket or timer-cleanup checks were weakened.

Also re-verified the HA-stop row in [architecture](10-integration/architecture.md)
at `a79b8eb`. The first shared-teardown fix entered both the public unload wrapper
and the outer HA-stop wrapper, closing the client twice; the existing session
ordering test caught it. The corrected path calls the inner teardown and keeps
one outer session owner. This corrects the call-site description, not the
terminal-debouncer contract or the previous targeted regression results.

### ingest | HA stop terminally shuts down the refresh producer

Read `d1392ab` and its failing-before/passing-after debouncer regression. Filed
the HA-stop lifecycle in [architecture](10-integration/architecture.md): the
previous handler cancelled the current timer, but a cancelled in-flight refresh
could create another in its `finally` block because the base coordinator and
debouncer had not been marked shut down. HA stop now uses the full unload
teardown. The regression and cancellation tests passed on minimum and current
HA; no hardware claim is involved. Only this lifecycle row was re-verified.

### ingest | Explicit minimum/latest HA CI matrix

Read the CI implementation at `7b0a237` and updated the Python/HA matrix owned by
[quality-gates.md](50-operations/quality-gates.md), plus the setup link/example in
[dev-environment.md](50-operations/dev-environment.md). The former Python 3.13-only
gate could resolve an older HA through the test plugin's exact HA dependency and
skip modern-registry tests. CI now has explicit paired core/plugin constraints,
blocking minimum/latest full-suite and mypy gates, and latest auxiliary jobs.
Mypy follows the interpreter; requirements permit HA's pycares 5.x dependency.
Only these subsections were re-verified; the rest retains its historical pins.
The CI change remains a draft until existing latest-HA failures are resolved;
this entry records the implementation, not a claim that the new gates pass.

## 2026-09-28

### ingest | GridBOSS smart ports become their own devices (breaking)

Each GridBOSS smart port is now a device `(DOMAIN, f"{serial}_smart_port_{n}")` under the
GridBOSS (#630), holding the port's Mode select, mode-neutral power/current sensors that read the
port's current mode, and one energy pair per mode (a single energy entity switching firmware
counters would corrupt HA's long-term statistics: the recorder reads the jump as consumption, a
negative delta, or a meter reset). Entities that don't serve the port's mode are
integration-disabled, only on two consecutive validated reads, and only entities the sync itself
disabled are re-enabled (marked in registry entity options). Setup adopts the old per-mode
registry entries by rewriting unique IDs, before the #217 cleanup (now limited to the cross-port
totals); superseded entries are disabled, never deleted. Agreed with the maintainer as a breaking
change with no opt-out. An opt-in option and a one-time entity-ID rename action were built and
live-tested first, then removed: HA's device page offers ⋮ → "Recreate entity IDs"
(frontend `ha-config-device-page.ts` → `reset_entity_ids` → `regenerateEntityIds`, present in both
the 2026.1 and 2026.9 frontends; renaming a device does not regenerate IDs). Two adversarial
reviews found defects fixed here: energy statistics, adoption deleting or guessing the live entry
(contested power/current is now decided only by a validated read, deferred until then; LOCAL's
first load never has one, and `created_at` is restored on re-created entries and epoch 0 on
migrated registries), cleanup ordering, the #195/#248 skip path, and a sync debounce that counted
coordinator updates instead of GridBOSS reads (reads now carry `SMART_PORT_READ_KEY`, the MID
device's last successful refresh). After a Mode-select write the coordinator reads the GridBOSS
every cycle until a read confirms the mode, and the sync acts on that one confirming read. Live-tested earlier builds
on a HYBRID GridBOSS: adoption of 28 entries, Unused → disable, mode → enable + ~30 s reload.
Updated [entities §5–§6](10-integration/entities-identity-availability.md) and
[architecture §4.1](10-integration/architecture.md) (rows footnoted to this change, not the page
pins), and `docs/DATA_MAPPING.md` §11. Rebased onto `main` after #631 merged (squash `4683d58`);
the §6 parent-link footnote now cites that commit instead of the `fix/via-device-id` branch.

### ingest | via_device → via_device_id parent links (HA 2026.8+)

`DeviceInfoMixin.via_device_link` now links child devices (batteries, battery bank,
parallel-group members) with `via_device_id` on HA ≥ 2026.8.0b0 and keeps `via_device` on
older HA, feature-detected on `device_registry.async_get_device_id_by_identifier`. Found live:
an entity-ID rename from the UI on HA 2026.9 raised on the legacy `via_device` (core-attributed
add) and the entity stayed stateless until reload. Version facts were checked against PyPI
wheels 2026.2.0–2026.9.4, not docs: the helper and `via_device_id` both first appear in
2026.8.0b0 (which also removed `DEVICE_INFO_KEYS`); the raising deprecation first appears in
2026.9.0. Updated [entities §6](10-integration/entities-identity-availability.md) (column was
`via_device`, now "Parent device" plus a version paragraph; cites moved from line numbers to
symbols), [what-this-project-is](00-orientation/what-this-project-is.md) and
[architecture](10-integration/architecture.md), which both said `via_device` unconditionally.

## 2026-09-04

### ingest | v3.5.1-beta.16 release cut — #574 and pylxpweb 0.10.0b9

The release cut includes the #574 standalone-battery discovery fix from `c411499`
and its mainline documentation at `1d09823`. The pylxpweb
[v0.10.0b9](https://github.com/joyfulhouse/pylxpweb/releases/tag/v0.10.0b9) tag is
`f3ced1a` and carries [PR #330](https://github.com/joyfulhouse/pylxpweb/pull/330)
for issue [#329](https://github.com/joyfulhouse/pylxpweb/issues/329). The
[registers keeper](40-hardware/registers.md) is re-pinned to both release inputs;
the pylxpweb delta from `80e8221` to `f3ced1a` changes transport and release files
but no register definitions, so no register claim or evidence grade changed.

### ingest | #574 — holding-only batteries get an explicit discovery error

Source: [#574](https://github.com/joyfulhouse/eg4_web_monitor/issues/574), including
the reporter's EG4 master/slave H0–H41 captures and the failed inverter input-register
serial request. Filed the resulting behavior on
[config-flow](10-integration/config-flow.md): after the inverter serial probe fails,
Modbus TCP discovery checks a complete, plausibility-gated holding-register block using
pylxpweb's battery protocol classifier. A match now tells the user the device is a
battery and points to #176; a non-match preserves the original error. The integration
behavior and both flow mappings are `verified-against-code` at `c411499`; the issue's
hardware observations remain `asserted-unverified` and were not promoted.

## 2026-09-02

### ingest | v3.5.1-beta.15 release cut — #608 and pylxpweb 0.10.0b8

PR [#608](https://github.com/joyfulhouse/eg4_web_monitor/pull/608) merged as
`5092b5b`; companion pylxpweb [#327](https://github.com/joyfulhouse/pylxpweb/pull/327)
merged as `80e8221` and shipped in 0.10.0b8. The
[registers keeper](40-hardware/registers.md) is re-pinned to both commits. The
library delta gives H208/H219 the same 40.0–64.0 V bounds as the integration
(`verified-against-code` at the pinned
[`src/pylxpweb/registers/inverter_holding.py` H208 row](https://github.com/joyfulhouse/pylxpweb/blob/80e82214f72bdcbf3669ad60cf8826883fe9842d/src/pylxpweb/registers/inverter_holding.py#L1534-L1544)
and [H219 row](https://github.com/joyfulhouse/pylxpweb/blob/80e82214f72bdcbf3669ad60cf8826883fe9842d/src/pylxpweb/registers/inverter_holding.py#L1572-L1582)).
Those rows themselves state the bounds are a maintainer-chosen guard with no
firmware/portal bound captured, so the grade attests only that the code carries
the bounds, not that the window is hardware-correct. The peak-shaving register
semantics remain `portal-correlated`, and no evidence grade changed.

### ingest | #592 — the daily Grid Peak Shaving set: five router entities, one local frame

Source: [#592](https://github.com/joyfulhouse/eg4_web_monitor/issues/592) and the
pinned pylxpweb `c78ab7e` (0.10.0b7) tables — `REGISTER_TO_PARAM_KEYS` names
H207/H208/H218/H219/H232 and `LOCAL_PARAM_SCALE_DIV10` covers the three
deci-unit names. The integration exposed 6 of the 11 daily keys; the five
missing ones are now `PeakShavingNumber` spec rows on the router (a local named
write on a positively resolved non-off-grid family, cloud holdParam + readback
otherwise, cloud-only on off-grid/unresolved via `_offgrid_cloud_only_reason`).
Filed on [controls-and-writes](10-integration/controls-and-writes.md): a §0.4
inventory row, the §1 protected-set list extended with 207/208/218/219/232, a
§6 exception for the two voltage rows, and landmine #10 — a DIV_10-scaled name
must be handed engineering units on both paths, because the transport does the
×10 (pre-scaling would land raw ×100) and the cloud readback must compare as a
float (the int-truncating compare read 4 for a 4.5 kW write). Local reads
become one `(206, 7)` frame plus `(218, 2)` and `(232, 1)`, hybrid-gated
(219-221 is the LSP-bypass bitmap on the SNA probe). **No grade moved**: the
[registers keeper](40-hardware/registers.md) already carries all five at
`portal-correlated` and this change set adds no hardware evidence, so the
keeper is untouched. Also corrected: `docs/DATA_MAPPING.md` claimed register
231 holds the peak-shaving power (H231 is unknown; PS1 is H206) — that claim
was already refuted on the keeper and had rotted only in the docs copy.

### repin | Release-cut re-pin — PR #605 merged as 041032f

The #603 fix (two H105 keeper rows, reg 227 floor, contract tests) merged to
mainline as `041032f`; the [registers keeper](40-hardware/registers.md) is re-pinned
to it with `last-verified: 2026-09-02` (its pylxpweb pin moved to `c78ab7e` in the
earlier #603 ingest). Performed in the v3.5.1-beta.14 release change set (pylxpweb
pin 0.10.0b7).

## 2026-09-01

### ingest | #603 — H105 ceiling is 100, not 90; the entity read window must not be tighter than the writers

Source: [#603](https://github.com/joyfulhouse/eg4_web_monitor/issues/603) reporter
diagnostics (LXP-LB-US 10K, hybrid) showing `HOLD_DISCHG_CUT_OFF_SOC_EOD: 95`
stored after a portal-typed value, plus the reporter's statement that 101 is
rejected by the inverter (96–100 were never individually written). The 10–90 range PR #600 round 2 propagated into the
On-Grid SOC Cut-Off entity (advertised, write-validated AND read-windowed) was the
portal's arrow-button hint copied into pylxpweb's canonical H105 definition and
`set_battery_soc_limits`; it blanked the stored 95 to unknown and refused writes
above 90. Filed on [the registers keeper](40-hardware/registers.md) as two H105 rows: the stored-95 observation
(`portal-correlated`, reporter unit only) and the exact 10–100 bound (`inferred`;
both ends unproven). Accounting 346 → 348 claims, 41 proven; keeper pylxpweb pin moved ab87902 → c78ab7e (0.10.0b7; holding-definition deltas in between are H105 (this ingest) plus the PR #273 H66/H160 range fixes the keeper already carried per claim). Library fix widens both
pylxpweb writers and the definition to 100; the entity read window is now the
tolerant 0–100 while the write bounds track the writers. Same-class audit: reg 227
(System Charge SOC Limit) carried an evidence-free 10 floor against a 0–101
library/keeper range — floor set to 0; reg 160's hybrid-side 90 write cap is the
same evidence tier and is now annotated as such in the entity docstring, not
changed. Rule recorded: a read plausibility window must never be tighter than the
widest bound any writer accepts.

## 2026-08-30

### repin | Release-cut re-pin — PR #600 merged as d8e2027

The REQUIRED POST-MERGE ACTION from the #570 sweep rounds is discharged:
PR #600 squash-merged to mainline as `d8e2027` (closes #570). The four pages
carrying per-claim PR #600 citations (README keeper cache, registers keeper,
controls-and-writes, data-semantics) are re-pinned to `d8e2027` with
`last-verified: 2026-08-30`; the inline PR/issue citations remain as
provenance. Performed in the v3.5.1-beta.13 release change set (which bumps
the pylxpweb pin to 0.10.0b5).

### lint | Review round 13 — two stale routing docstrings, two inert regression tests, one missing writeTime routing pin

Five LOW corrections, no behavior changes (Codex gpt-5.6-sol). (1)
`_read_quick_charge_status`'s docstring still described the pre-r5 gate ("EG4_OFFGRID +
HYBRID", H233 "firmware-rejected" family-wide); it now states the fail-closed
unresolved-inclusive predicate (`_quick_charge_prefers_cloud`) and the CEAA-scoped H233
rejection (CCAA implements the register with unproven semantics). (2) `number.py`'s
H160 `verify_register` rationale called grid-tied cloud writes "otherwise untested" —
stale since the #570 live sweep hardware-toggle-proved the named cloud path on
FlexBOSS21 and 18kPV (raw 5→6→5, scope limited to the tested units); the readback
stays justified by sibling H161's acknowledged-but-inert signature on the same units.
(3+4) Two regression tests had gone INERT when round 5's fail-closed routing landed:
their featureless scaffolds resolve as UNKNOWN family, which takes the blocked-local
cloud route, so the mocked local failure / link-down short-circuit they claimed to pin
was never exercised. Both re-scaffolded on EG4_HYBRID and MUTATION-VERIFIED: neutering
the cloud fallback and the link-down short-circuit in
`utils.py::async_write_with_cloud_fallback` turns exactly these tests RED. Lesson: a
routing change that adds an earlier branch can silently strand downstream tests on the
new branch — passing green while pinning nothing. (5) The off-grid schedule routing
class only pinned the classic (ac_charge) cloud leg; a gen_charge case now pins the
writeTime leg — no local FC06 to H256, the atomic `write_time_parameter` call, and no
classic per-field writes — and the class docstring drops the same "classic cloud field
writes" overstatement r10 corrected elsewhere. Citations: PR #600 (issue #570).

## 2026-08-29

### lint | Review round 12 — a fired recheck must stay coordinator-owned

One MED (Codex gpt-5.6-sol; kimi quota-died again). The fired settle-recheck callback
popped its only coordinator-owned cancel handle and then awaited the targeted refresh
unowned — a timer firing just before reload/shutdown left parameter I/O running against
detached transports or a closing cloud session, racing the replacement coordinator. Two
changes, both inside `_schedule_seed_settle_recheck`: the fired callback re-checks the
round-11 closed latch (plus `_background_scheduling_stopped`) AFTER the fire and before
starting any I/O, and the refresh itself now runs through the existing
`BackgroundTaskMixin` ownership convention (`hass.async_create_task` +
`_background_tasks` + `_remove_task_from_set`/`_log_task_exception` done callbacks), so
`_cancel_background_tasks` — which both teardown paths already run AFTER the latch is
set — cancels and awaits it. Two RED-verified tests: a shutdown starting while the
fired refresh is blocked in flight cancels and awaits it (CancelledError observed, task
set drained), and a fired callback that outraces teardown's cancel starts nothing once
the latch is set. Citations: PR #600 (issue #570).

### lint | Review round 11 — teardown latch for the settle recheck; a false name-map rationale corrected against the wheel

Two LOW corrections (Codex gpt-5.6-sol; grok unavailable this round). (1) Both teardown
paths cancel the settle-recheck timers BEFORE awaiting the base-class teardown and
`_schedule_seed_settle_recheck` had no shutdown guard, so an in-flight reconciliation
completing during that await could re-arm a timer whose refresh would then run against
closed transports/cloud session. `_cancel_seed_settle_rechecks()` now also latches
scheduling closed one-way (`_parameter_seed_recheck_closed`; both callers are terminal
for the instance), pinned by a RED-verified test that re-arms mid-`async_shutdown` and
asserts no timer survives and no refresh fires. (2) `number.py`'s H206 cloud-branch
seeding comment justified the kW seed unit with "the local name map never carries this
key" — falsified against the pinned wheel: `constants/registers.py` maps
`206: ["_12K_HOLD_GRID_PEAK_SHAVING_POWER"]` and the transport decode divides by 10
(`LOCAL_PARAM_SCALE_DIV10`), so a local read surfaces kW, same as the cloud string. The
seed VALUE was already correct — kW is what the cache carries on every path — but the
false rationale could have motivated a "fix" seeding raw deci-kW, a 10× state defect.
The comment now states the actual mapping/decode and why kW is the invariant unit. No
wiki page repeated the falsehood (`40-hardware/registers.md` H206 rows already say
0.1 kW raw); no wiki content change this round. Citations: PR #600 (issue #570).

### lint | Review round 10 — earliest-deadline recheck dedup; two stale comment claims corrected against the code they sit beside

Four corrections from the round-10 adversarial pass (Codex gpt-5.6-sol; grok crashed,
kimi pending). (1) The round-9 settle-recheck dedup keyed on the serial alone and kept
whichever deadline scheduled FIRST — so when a later-expiring key's disagreement
scheduled before an earlier-expiring key's, the earlier key's retained seed masked a
genuine external change until the later window ran out. The dedup now keeps the
EARLIEST per-key deadline (`_parameter_seed_recheck_at`; a later-deadline pending
recheck is cancelled and pulled forward), pinned by a staggered-two-key deferred-timer
test. Test-construction note recorded there: patching `time.monotonic` warps asyncio's
loop clock too, so the test backdates the write stamps instead of warping "now".
(2) The HA stop path (`_async_handle_shutdown`) never cancelled the recheck timers —
only `async_shutdown` did — so a pending recheck could fire its targeted refresh after
the transports and cloud session shut down; both teardown paths now share
`_cancel_seed_settle_rechecks()`. (3) The `time.py` local-block routing comment and
this wiki's schedule-write routing row (`40-hardware/registers.md`) both said
off-grid/unresolved schedule writes route through "the classic cloud field writes" —
false for the writeTime families (Generator/Off-Grid/Peak Shaving, which is exactly
what an off-grid inverter's Generator Charge schedule uses): those take the atomic
`write_time_parameter` portal call, and only the classic families (AC Charge/First,
Forced Charge/Discharge) take the per-field hour/minute writes. Both statements now
describe the per-schedule routing. (4) `const/modbus.py`'s H206 keeper comment still
called the raw encoding "presumed deci-kW but unverified … cloud-write-only",
contradicting the family-scoped split the same change set ships (transport-first raw
H206 — hybrid-verified deci-kW, pylxpweb#158 — on resolved non-off-grid families;
cloud-named-parameter-only on off-grid/unresolved). The comment now states the split;
the "never via the local transport name map" clause survives — that part was and is
true (the old name map pointed at reg 231). Citations: PR #600 (issue #570).

### lint | Review round 9 — settle recheck; the compound pin violated the schema it tried to satisfy

Three corrections. (1) A disagreeing post-write read retained the seed but scheduled NO
follow-up read, so a never-propagating cloud write (or an immediate external change)
showed the seeded value until the default HOURLY parameter poll. The retained
disagreement now schedules a one-shot targeted per-device refresh at that key's settle
expiry (`_schedule_seed_settle_recheck` — deduplicated per serial, reusing the existing
targeted refresh, cancelled on shutdown, no new polling loop); the refresh's own
authoritative observation resolves the seed to device truth within ~one settle window,
pinned by a deferred-timer test with no manual reconciliation calls. (2) The
round-8 compound `verified-against:` value ("SHA + PR #600 …") violated
`_conventions.md`'s commit-only front-matter form — machine tooling passes the pin to
`git show` — a fix for a citation defect that itself broke the citation schema. The
four pages' pins are back to bare pre-PR commits; the in-flight change-set claims are
licensed PER CLAIM by their inline PR #600 / issue #570 citations (the r7 form, which
`_conventions.md` permits), and the front-matter comments say exactly that. The
release-cut re-pin stays tracked by the round-7 REQUIRED POST-MERGE ACTION. (3) The
canonical parameter-seeding section (`data-semantics.md` §7) now documents the settle
window, the per-key stamps/confirmation, the settle-expiry recheck, and the
params-first override for active seeds — the convergence contract had lived only in
code comments and the log.

### lint | Review round 8 — settle window keyed per parameter; the pin defect was in the front matter too

Two corrections. (1) The round-7 settle window used the serial-wide NEWEST-write stamp:
writing H102 re-armed H101's stale-read protection, masking a fresh external H101 change,
and repeated sibling writes could extend the mask indefinitely. Each seeded key now runs
on its OWN write stamp, retires on its OWN confirmation (an agreeing observation ends the
protection, so a confirmed key's later external changes stay visible even mid-sibling-
writes), and expires on its own 30 s window — pinned by two new tests (sibling-write
masking and window-extension) alongside the r7 convergence pins, all green. (2) The r7
durable-pin fix landed only in the front-matter COMMENTS while the `verified-against:`
values still named pre-PR commits — the exact citation-does-not-support-claim defect,
one level up. The four edited pages' `verified-against:` values now carry the compound
pin ("<pre-PR SHA> + PR #600 (change-set claims; re-pin to the merge SHA at the release
cut)"), so the machine-read pin itself licenses the PR-#600 claims; the release re-pin
remains tracked by the earlier round-7 entry.

### lint | Review round 7 — cloud-routed writes must CONVERGE, not just route

Three MEDs were one class: every write this PR re-routed through the cloud races the
post-write refresh against portal→dongle→register propagation, and three gaps let the
stale register win — (1) `_reconcile_parameter_read` "confirmed" a seeded key at a
disagreeing fresh observation, so the successful refresh retired the seed at the
PRE-write value and cleared optimism onto it (schedules and every seeded number
reverted for a poll cycle); (2) the number platform's default inverter-first read order
let the pylxpweb attribute (refreshed from the same stale register) shadow the seeded
cache value entirely (the H101/H102/H105/H125 snap-back); (3)
`GridPeakShavingPowerNumber`'s round-6 cloud-named branch never seeded convergence at
all. Fixed as one mechanism, not spot fixes: a new
`PARAMETER_WRITE_SEED_SETTLE` window in the coordinator keeps a seed over a
DISAGREEING fresh observation (agreement still confirms immediately; past the window
fresh reads are authoritative again — pinned RED→GREEN on the real coordinator);
`_read_param_value` now behaves params-first for any key with an active seed
(`has_active_parameter_write_seed`, strict-True so auto-mocked scaffolds keep their
declared order); the H206 cloud branch seeds its acknowledged kW value. The routing
tests now assert `native_value` AFTER every cloud-routed write (grok's point: routing
tests passed without convergence), against an emission-faithful mock that replays the
coordinator contract. The whole rerouted set was swept against the mechanism:
66/74/101/102/105/125/158/159/160/161/169/100/22/202/227/228 and the r5 additions
67/82/83/103/116 ride the router's `local_values` seeding; H206 seeds at its entity;
schedule times seed their alias keys; H117 and QuickChargeDuration write nothing
cloud-side to converge.

Also: H158's advertised off-grid floor is now 39 V (advertising the firmware's 38.4 V
on a whole-volt entity made HA accept a boundary the validation then rejected — every
advertised boundary is writable as-is, boundary-tested both ends for
H66/H158/H159/H160/H161); the last H234 read/write-symmetry comment was corrected
(`_read_quick_charge_status`), completing the r4 sweep; and the change-set pin
comments now cite **PR #600** as the durable artifact (a deleted branch keeps the PR
diff; branch-head language was not durable).

**REQUIRED POST-MERGE ACTION (release cut):** re-pin the PR #600 change-set claims in
`40-hardware/registers.md`, `10-integration/controls-and-writes.md`,
`10-integration/data-semantics.md` and `README.md` front matter to the mainline merge
SHA (#559 precedent). This entry is the tracking record for that action.

### lint | Review round 6 — a "needs no gate" claim must be wheel-verified, not docstring-trusted

The round-5 derivation classified H206 as "cloud-only by construction" by reading the
ENTITY's docstring ("cloud-write-only ... local transport name-writes are never used"),
which the pinned pylxpweb wheel falsifies: `set_grid_peak_shaving_power` is
TRANSPORT-FIRST onto raw H206 (deci-kW) whenever a transport is attached — this wiki's
own README partial inventory had recorded exactly that ("pylxpweb drives
set_grid_peak_shaving_power local-first") while the derivation trusted the code comment
instead. The classic failure: a claim's citation (the entity docstring) did not support
it, and the primary source (the wheel) was one grep away. Fixed by gating the entity
(off-grid/unresolved write the cloud named parameter directly; resolved non-off-grid
keeps the hybrid-verified transport-first method), and the round re-verified EVERY cloud
path the number/time gates rely on against the wheel: `set_battery_soc_limits`, both
battery-current setters, every `_write_named_parameter` consumer (66/74/67/82/83/202),
`set_feed_in_grid_power_kw` and `set_system_charge_soc_limit` go straight to
`client.api.control` — H206's method was the only transport-first one.

Also landed this round: the cloud-routed schedule write now seeds the local-raw cache
under the register's alias keys (without it the post-write refresh re-read the stale
packed register and visibly reverted the entity); firmware bounds reached the remaining
entities family-scoped (H158 38.4–57.0 V, H159 48.0–59.0 V, H161 floor 20 on
off-grid/unresolved; resolved non-off-grid keeps the shipped ranges — cross-register
constraints H158≤H159 and H161≥H160 stay firmware-enforced only, because validating
against a stale cached sibling would produce false rejections); the H117 error no longer
promises a cloud route that does not exist (it names family resolution as the remedy);
and the change-set pin comments switched to branch-head language after two successive
pinned SHAs staled within the review train.

### lint | Review round 5 — one derivation pass over every fail-open `is_offgrid_family` site

Rounds 4 and 5 found the same defect class three times (switch write gate, coordinator
status gate, fail-open creation branch), so this round ran ONE derivation pass over every
`is_offgrid_family(` call site instead of fixing the reported instances alone. Result,
landed in the PR #600 branch:

- **Creation/suppression gates stay fail-open by design** (`number.py`, `switch.py`,
  `time.py` gate table, Repairs flags, off-grid read blocks, off-grid-only
  sensors/buttons): suppression needs positive identification (#259/#219), and the
  off-grid-only surfaces are conservative when they fail open (absence, or read-only).
- **Every write or routing decision now fails closed on
  `is_positively_non_offgrid_family`**: the coordinator's `_quick_charge_prefers_cloud`
  (Grok MED — round 4 moved unresolved-family WRITES to the cloud while the READ side
  still sent the next status poll to the local H233/H234 detail read, reintroducing the
  #296 invisibility bug on exactly the protected population); the fail-open-CREATED
  grid-tied number setters reachable in the first-run window before family resolution
  (Codex MED — H67/H82/H83/H103/H116 route cloud-only, and the RAW H117 write, having no
  cloud path, is refused outright); and the schedule time entities' packed
  `write_register` path (found by the pass, not by a reviewer — the clear-schedule
  button had already declared local off-grid schedule writes unsanctioned while the
  entities still wrote local-first).
- Pages updated: the keeper's schedule-write-boundary row, README's H117 cells,
  controls-and-writes router-parameter row, data-semantics gate table and limits note.
- The remaining fail-open-adjacent write surfaces are the bit-level switch/select
  writes and direct library calls — recorded in `_offgrid_cloud_only_reason`'s
  docstring and C7, deliberately not converted (per-bit mappings, different mechanism,
  tracked risk).

### lint | Review round 4 — quick-charge switch fails closed on unresolved families; firmware bounds reach the entities

Corrections from PR #600 adversarial round 4 (Codex 3 MED + 2 LOW, Grok corroborating):

- **Quick Charge switch, unresolved families**: `_prefers_cloud_control` gated on
  *positive off-grid identification*, so an UNKNOWN/missing family with cloud + local
  transport still ran pylxpweb's local-first paired H233/H234 write. #569's recorded
  rationale ("the fallback works") predates the CCAA firmware verdict: on CCAA the H233
  write is silently ACCEPTED with unproven bit-0 semantics, and a silent ACK never
  triggers a fallback — the #476 mechanism. The predicate now fails closed
  (`not is_positively_non_offgrid_family(...) and has_http_api()`); resolved non-off-grid
  families keep local-first. Keeper H233 boundary row, data-semantics and
  controls-and-writes §2.4 updated to the new routing.
- **Firmware-proven bounds now reach the entities, family-scoped because the evidence
  is**: AC Charge Power (H66) advertises/accepts at most 10 kW on off-grid/unresolved
  (CEAA/CCAA writer rejects raw >100 — the 15 kW ceiling survives only on positively
  resolved non-off-grid families, where it is shipped status quo without firmware proof
  either way); AC Charge Start SOC (H160) floors at 1 on off-grid/unresolved (0 →
  exception 03 — resolved non-off-grid keeps the shipped 0 floor, unverified but not
  disproven). Read windows track the same bounds so out-of-window values read unknown
  instead of tripping HA's out-of-range state error. Boundary tests added both sides.
- **Docstring falsifications**: the QuickChargeDuration class docstring still described
  an unqualified LOCAL/HYBRID live reg-234 adjust, and
  `_read_offgrid_quick_charge_minute` still said the setter "writes reg 234 whenever a
  local transport is configured" — the exact sentence a future "restore read/write
  symmetry" fix would cite to reopen the gated write. Both now state the fail-closed
  family gate explicitly, and the mirror-read helper carries a do-not-restore-symmetry
  warning naming what the symmetry claim would reopen.

### lint | Review round 2 — H22 ledger gap closed, H105 range mismatch, stale evidence claims, change-set pins

Corrections from PR #600 adversarial round 2 (Codex + Grok), all landed in the PR branch
commit `1f39ad1`:

- **H22 was a shipped control with no keeper row** — a violation of the every-claim-graded
  rule that the sweep's own frame derivation used ("no ledger row at all") without filing
  the row it implied. Added the H22 row (`portal-correlated`: canonical pylxpweb definition
  at `ab87902` + the PR #359 verified named-volts cloud route; the reg-22-carries-LSP-bits
  note and the 140 V firmware floor recorded `asserted-unverified`). Accounting 345→346
  counted claims, 41 proven (11.8%). The README partial-inventory line and the code/test
  comments that said "no ledger row" were updated — that phrasing was a fact about a gap,
  not a permanent property.
- **H105 range mismatch surfaced by the sweep routing**: the entity advertised 0–100 while
  the canonical H105 definition and pylxpweb's `set_battery_soc_limits` enforce 10–90, so
  the new off-grid cloud-only route raised a raw ValueError at the boundaries. The entity
  (the outlier) now advertises/validates/reads 10–90; H125 is 0–100 everywhere and
  unchanged. The keeper needed no change — the canonical definition was already right.
- **Stale evidence claims**: `_offgrid_cloud_only_reason`'s rationale still carried the
  pre-sweep H158/H159/H66 wording this same change set's keeper rows had superseded;
  README's write-surface worked example still said pure-LOCAL off-grid drives the local
  H233 path (closed by PR #569); controls-and-writes §1.3 still described the
  QuickChargeDuration error contract without the family gate. All updated — same defect
  class as the round-1 finding: a page or docstring asserting what a sibling document said
  before the same change set falsified it.
- **Change-set pins**: claims describing this PR's own routing were pinned only to
  pre-PR commits. Following the #559 precedent, the affected pages' front matter now
  names the PR #600 branch commit `1f39ad1` for those claims, to be re-pinned to the
  mainline merge SHA at the release cut.

### lint | QuickChargeDuration blind-spot rationale corrected — reg-234 local write was reachable on off-grid

The earlier "#570 off-grid write-evidence sweep" entry (and the `_offgrid_cloud_only_reason` docstring it described) claimed the
QuickChargeDuration live reg-234 adjust could not run on off-grid because it is "gated on a
live local H233 b0 read, which the recorded off-grid boundary itself rejects." A PR #600
adversarial-review finding (Kimi, MED) exposed that as wrong, and code adjudication confirmed
it — wrong twice: (1) on EG4_OFFGRID + HYBRID the active check is **cloud-routed**
(`coordinator_mixins.py` → `_quick_charge_prefers_cloud`, the #296 mitigation), so a
cloud-started charge reports active without any local H233 read standing in the way; (2) the
H233 rejection is CEAA-scoped anyway — the keeper's own CCAA row in this same change set says
the address is implemented there. The local reg-234 write on off-grid HYBRID was therefore
reachable **by design** ("#296 round 2":
`coordinator_mixins.py` → `_read_offgrid_quick_charge_minute` deliberately mirrors reg 234
locally so the number's read and write sides agree), on a register with no off-grid write
evidence (H234 `portal-correlated`). The failure mechanism was the classic one: a
lineage-scoped negative claim quietly generalized to the family.

Fix (same change set): the live-adjust branch now requires
`is_positively_non_offgrid_family`; off-grid/unresolved families take the CLOUD-branch
behavior (store the start preference, applied as the next cloud start's `minute` parameter).
Regression tests in `tests/test_offgrid_write_routing.py`
(`TestQuickChargeDurationOffgridLiveAdjust`). Pages updated: the keeper's H234 row,
[`10-integration/data-semantics.md`](10-integration/data-semantics.md) gate-limits note, and
[`10-integration/controls-and-writes.md`](10-integration/controls-and-writes.md) router
parameter row. The local reg-234 **read** (off-grid HYBRID mirroring) is unchanged — reads
carry no wrong-write hazard.

### ingest | #570 off-grid write-evidence sweep — grades, H161 anomaly, protected-set derivation

Ingested the issue #570 evidence artifacts into the keeper
([`40-hardware/registers.md`](40-hardware/registers.md)): the `fw-verify-offgrid-writes`
firmware verdicts (2026-08-12, CEAA 12000XP + CCAA 6000XP ARM+DSP images — H158–H161
mapping/range checks `firmware-proven`; H66 writable 0..100 but semantics NOT verifiable;
H21 b7 `firmware-proven` inert; H233 CEAA rejection `firmware-proven`, CCAA partial) and
the 2026-08-13 live cloud toggle/restore sweep (FlexBOSS21 + 18kPV: H158/H159/H160
`hardware-toggle-proven` on the tested units; H161 write-inert on a second grid-tied unit
— resolved as the pre-documented family quirk, strengthening C6, not a write-path fault).
Accounting moved 336→345 counted claims, 32→41 proven. Recorded both pylxpweb range
conflicts (H160 min 1 not 0; H66 raw ≤100) as filed (#271/#272) and fixed (pylxpweb PR
#273, merged). Grade rules honored: the toggle proofs are scoped to the tested units
(firmware unrecorded); the firmware proofs are mapping/range proofs and did NOT promote
H66's semantic row or license a local-write upgrade for H158–H161 (recorded as a
version-gated candidate on #570 only).

Falsification sweep: PR #569's shipped cloud-only routing had invalidated the pre-#569
"local-first, ungated" narratives in
[`10-integration/data-semantics.md`](10-integration/data-semantics.md),
[`10-integration/controls-and-writes.md`](10-integration/controls-and-writes.md) §1/§2.4,
the keeper's H233 boundary and H227 shipped-path notes, README's keeper cache, and
[C7](60-history/open-contradictions.md) ("not routed cloud-only") — all updated to the
shipped fail-closed routing, with the pre-#569 exposure preserved as history. C6/C7 stay
open pending a live off-grid H161 write.

Code half of the audit (same change set, tracked on #570): the protected set is now
derived, not enumerated — every scalar holding register the number platform writes through
the local-first router lacks a local off-grid delta-test, so all of them (74, 101, 102,
105, 125, 202, 227, 228, 169, 100, 22, joining 66/158–161) route cloud-only on
EG4_OFFGRID/unresolved families. Blind spots recorded in `_offgrid_cloud_only_reason`'s
docstring: bit-level switch/select writes, schedule `write_register` calls, direct library
calls, and the QuickChargeDuration live-adjust remain outside the gate, with per-bit risk
held by the keeper and C7.

## 2026-08-21

### lint | Single-maintainer release approval policy corrected

Corrected [`50-operations/release-process.md`](50-operations/release-process.md), which still
required a PyPI environment reviewer other than the dispatcher. That rule was stale after
pylxpweb PR #306 and is impossible in a repository with one human maintainer. The current
contract intentionally requires zero reviewers and locks that decision with
`test_binding_releases_merged_pr_with_zero_reviews`; release safety remains enforced by CI,
tag-bound protected environments, disabled admin bypass, OIDC scoping and terminal artifact
verification. GitHub branch protection and environments already required zero approvals, so no
repository setting was weakened.

## 2026-08-14

### lint | Maintainer gateway returned to scrub scope

Corrected the vendor-infrastructure boundary: the deployment's UDM gateway is maintainer
infrastructure, not a generic example. Removed its shell default and documentation literals,
restored its dotted and integer digests, and extended the operational-default regression
check to quoted IP assignments in shell scripts.

### lint | Synthetic script fixtures exempted from identity defaults

The PR merge check exposed that the operational-default rule treated explicitly named
`SYNTHETIC_*` and `DOCUMENTATION_*` constants as live defaults. Narrowed that rule to keep
those safe fixtures while continuing to reject ordinary script identity defaults; the
digest-backed repository scan remains authoritative for audited deployment values.

### lint | Vendor infrastructure excluded from deployment audit

Corrected the prior entry's worktree-reader claim: the guard now reads index blobs so it
audits the exact bytes a commit would contain. Local gitignored vectors prove the committed
digests against the deployment values without republishing them. Vendor cloud hosts, public
cloud addresses, MAC OUIs and generic private gateways remain actionable documentation;
only audited full MACs and deployment-owned identifiers are blocked.

### lint | Identifier scrub restricted to deployment-owned data

Reworked PR #575's regression guard so every audited address, encoded address, serial,
plant, cloud-host and physical-location value is represented only by a SHA-256 digest.
Synthetic mutation fixtures now prove dotted and bare-integer address detection, serial
matching in prose and entity IDs, camel-case plant fields, location matching, worktree
reads, exact path exclusions and the RFC1918 scan-default boundary. Restored generic
private-network examples and public vendor ingestion endpoints, and repaired the probe,
monitor and firmware-capture helper regressions identified by tribunal review.

### lint | Identifier guard narrowed to audited deployment values

Corrected PR #575's overbroad private-address rule: generic RFC1918 examples and the
network-scan fallback are operational fixtures, not deployment identities. The guard now
matches the audited private addresses by integer encoding and the audited plant/cloud
identifiers by digest, with mutation checks proving both the false-positive boundary and
continued detection.

## 2026-08-13

### ingest | Dongle emulation limited to direct local transports

The owner clarified that emulation is available only when a qualifying direct local
transport exists: derived `local` and `hybrid` entries may qualify, while cloud-only,
legacy-unmigrated, empty-local and `wifi_dongle`-only entries do not. Updated
[`40-hardware/dongle-emulation.md`](40-hardware/dongle-emulation.md) with mechanical
configuration/setup checks and HYBRID anti-loopback rules covering second polling, cloud
echo re-ingestion, parsed-value reserialization, duplicate identity and listener feedback.

Port-8000 emulation is now permanently out of scope rather than a deferred phase. C12 remains
an unresolved fact about physical-dongle listener capacity, but is no longer a product gate
for this emulator. Planning item 1 and PR #577's offline-sanitizer scope are unchanged.

### lint | Deployment identities removed from the tracked wiki frame

Replaced deployment-specific identifiers in the affected integration and hardware pages
with stable synthetic identities. The repository guard now derives its text frame from
Git-tracked files and reports only path and category, so future findings cannot disclose
the matched value. Issue `eg4-jhto` and draft PR #575 own the remediation record.

### lint | Dongle-emulation requirements made executable

The first cross-vendor requirements review found that the new dongle-emulation contract
described exclusive bus ownership as a convention, prohibited the synthetic identities its
own tests require, left parser/queue/reconnect/baseline/cutover limits unnamed, and kept the
listener-capacity question outside the contradiction register. Replaced the convention with
a sole raw-transport registry/factory plus static/runtime bypass tests; added explicit
internal policy defaults and boundary behavior; scoped the secret ban to production data;
time-boxed cutover and unknown-write rollback; made performance and capture windows
reproducible; strengthened the affirmative authorization gate; and added C12 to
[`60-history/open-contradictions.md`](60-history/open-contradictions.md).

A primary-source recheck then narrowed C12: pylxpweb enforces and documents conservative
one-client access, while V1.1 firmware is configured for two listener clients. Those may
coexist, so the entry now separates verified client policy, an unverified hardware-limit
claim and firmware-proven configuration, and names the two-independent-client experiment
needed for adjudication.

The convergence review also required a durable sanitized capture summary. Added it and the
complete live-use unresolved set to issue `eg4-asjv`; removed an issue citation that only
contained an early single-client hypothesis; and made parser memory, queue policy,
session-expiry observation, local-only soak and per-field portal parity numerically
testable.

### ingest | Home Assistant-hosted dongle-emulation contract

Added [`40-hardware/dongle-emulation.md`](40-hardware/dongle-emulation.md) as the
canonical phased specification for replacing a physical WLAN dongle with a single-owner
local bus plus optional protocol emitters. Repository, firmware, capture and homelab
investigations supported the bus-owner and offline-engine foundation; a two-vendor design
debate disagreed on whether the first useful surface should be cloud emission or a local
listener. The contract preserves that dissent by separating the single-owner foundation,
live cloud participation, controls and port-8000 compatibility into independently gated
phases. It forbids production identities in repository artifacts and records admission,
duplicate-identity, TLS, legal/ToS, write-semantics and rollback evidence as live-use
blockers rather than assumptions. Issue `eg4-asjv` owns the research record.

### query | WLAN dongle serial-number source

Answered where the dongle gets its serial and filed the durable distinction in
[`40-hardware/firmware-re.md`](40-hardware/firmware-re.md). The application contains the
parameter schema and default `0000000000`, while the unit-specific ten-character value is
read from NVS namespace `device_param`, key `device_sn`, at parameter index 9. It is
separate from both the eFuse MAC and the inverter serial. The application-only listener
patch therefore preserved it. Issue `eg4-vypa` records the evidence without publishing
credential-bearing NVS contents; the exact factory provisioning tool remains unknown.

### ingest | V1.2 Ethernet-listener patch flashed and read back

Reviewed the local-listener patch as a two-byte functional jump change plus regenerated
ESP checksum/hash, then wrote it only to the second dongle's factory application partition.
The pre-write readback matched official `V1.2`; esptool's write verification passed; and an
independent post-write readback matched patched SHA-256 `ab67fc31…922551` byte-for-byte.
Recorded the result and its boundary in
[`40-hardware/firmware-re.md`](40-hardware/firmware-re.md): the adapter could not reset the
unit out of the ROM stub, so boot and port-8000 behavior remain unproven pending a physical
power cycle and live probe. Issue `eg4-vr06` preserves the operation record.

### ingest | Second WLAN dongle factory V1.2 identity

Dumped a second ESP32-D0WD-V3 WLAN dongle read-only and added the specimen to
[`40-hardware/firmware-re.md`](40-hardware/firmware-re.md). Its sole factory application
is `V1.2`; both OTA slots are erased. The 947,680-byte application is byte-identical to
the previously downloaded official `WL_LINK_V1_2.bin` (SHA-256 `325e12b0…fec0f`) and is
not the local-listener-patched artifact. Issue `eg4-gzol` preserves the hardware and
comparison record. The full 8 MiB flash remains uncommitted because its NVS may contain
network credentials.

### ingest | Physical WLAN dongle dump and Ethernet local-listener omission

Dumped an attached ESP32-D0WD-V3 WLAN dongle read-only and decompiled its sole
factory application (`V1.1`, app SHA-256 `bf557329…ae1cc18`). Filed the result in
[`40-hardware/firmware-re.md`](40-hardware/firmware-re.md): the plaintext port-8000
server and `C1`–`C4` response dispatcher are intact, but only Wi-Fi startup calls the
server initializer; Ethernet creates `eth_task` and returns. Compared it with official
`WL_LINK_V1_2`, which repeats the omission while changing the server to TLS-PSK, and
recorded the existing one-jump local-listener patch as untested on hardware. Issue
`eg4-x00j` preserves the evidence record. The full flash was not committed because NVS
may contain network credentials.

## 2026-08-12

### lint | §2.4 QuickCharge row + ≤10% guard + update.py:54

Tribunal round 2 on #571 (codex MEDIUM/LOW, kimi LOW). (1) §2.4's completeness
claim omitted `EG4QuickChargeSwitch` while the §2 frame already counted it as
contract-changing — added the row at `switch.py:525` (`_offgrid_without_cloud`
gate) and reconciled the frame's "§2.4 plus …" hedge so the table alone owns
the 8 contract-changers. (2) `_guard_total_increasing` suppresses dips
`new_val >= 0.9 * last` including exactly 10% — reworded "smaller than 10%" to
"≤10%" with the boundary test cite. (3) Inheritance-tree `EG4FirmwareUpdateEntity`
anchor `update.py:55` → `:54` (class keyword at pin `e42ed86`).

### lint | entities-identity pin e42ed86 — §4 past-tense + page-wide re-cite

Tribunal round 1 on #571: bumping the page pin to a PR-branch SHA (`7641b96`)
falsified §4's present-tense "17 `_attr_entity_id` assignments" claim (grep is
0 since #566) and left in-body `verified-against-code` pins at `9f6d6e2` that
the front matter no longer carried. Re-pinned `verified-against.eg4_web_monitor`
to main-reachable `e42ed86` (`origin/main` at this correction). Rewrote §4 to
past tense for the #566 removals; stated `generate_entity_id` /
`clean_model_name` as **orphans still defined at `e42ed86`**, with deletion
verified at the PR #571 head and landing as the #571 squash. Re-grepped the
whole page and re-numbered drifted cites (inheritance graph, availability
table + 21→22 `def available` frame including `EG4QuickChargeSwitch`, §2.4
overrides, §3 pipeline, §5 unique_id / `generate_unique_id` `:722-738`, §6
DeviceInfo, §7 enabled_default). Rule paid: a pin move is never a local edit.

### lint | generate_entity_id citation after #571 deletion

`10-integration/entities-identity-availability.md` §4.1 still cited
`utils.generate_entity_id` (`utils.py:649-674`) as `verified-against-code` after
PR #571 removed that helper (and its sole feeder `clean_model_name`) as dead code
left from the #550/#566 `_attr_entity_id` cleanup. Reworded to past tense
(removed in #571), re-pinned `verified-against.eg4_web_monitor` `9f6d6e2` →
`7641b96`, refreshed `last-verified` to 2026-08-12, and re-numbered the live
`generate_unique_id` cite (`utils.py:677-693` → `:675-691`). Grep across
`llmwiki/` found no other references; left
`docs/claude/DEVICE_OBJECTS_REFACTOR_PLAN.md` alone (historical).

### lint | registers.md eg4 pin also moved to e146d91 (tribunal blocker)

The earlier release-cut entry re-pinned `registers.md` for pylxpweb only; its
`verified-against.eg4_web_monitor` stayed `9f6d6e2` — pre-#562, where Grid
Always On is cloud-only, contradicting the page's own H179 b15 row. Re-pinned
to `e146d91` and re-checked every eg4 line citation on the page: drifted
anchors re-numbered (`switch.py` L280→282, L477→478, L605→606, L789→799,
L958→959, L1196→1197; `device_types.py` L48→55, tightened from the comment to
the constant), and `number.py` L697/L815, `utils.py` L165/L185,
`base_entity.py` L1543 confirmed unchanged. Claim text of the affected rows
(H110 b14 append-before-gate, H179 b11 ACK contract and routing,
H233 `_prefers_cloud_control` boundary) re-read against the files at
`e146d91`. Stale pre-promotion grade comments in code/tests were also
corrected in the same commit (comment-only): `const/modbus.py`,
`const/working_modes.py`, `switch.py` `_WORKING_MODE_PARAMETERS`, and the
contract harness's `_CONTROL_REGISTER_CONTRACT` entry.

### ingest | H179 b15 promoted to hardware-toggle-proven; #559 pins moved to mainline

Release cut for v3.5.1-beta.11 (pylxpweb 0.9.39b11 on PyPI). Two operations:

1. **Grade promotion.** 2026-08-12 live evidence met the `hardware-toggle-proven`
   minimum: portal named toggle of Grid Always On flipped the local raw reg-179
   read 0x1048 → 0x9048 (single-bit XOR exactly 0x8000 = bit 15), and the restore
   returned 0x1048, verified via both cloud and local reads, on FlexBOSS21
   SYNTH00003. `40-hardware/registers.md` H179 b15 re-graded
   `app-write-path-proven` → `hardware-toggle-proven`, scoped to the tested unit
   (component firmware unrecorded); the app-resolver lineage is retained in the
   row as history and still carries the family-wide extension. Accounting ledger
   re-derived: 27 firmware-proven + 5 hardware-toggle-proven = 32 proven of 336
   (awk reproduction run and matched). `10-integration/controls-and-writes.md`
   §ladder row updated to match. The legend's `app-write-path-proven` rung stays
   defined in README.md (count now 0; other rows may use it later).

2. **Re-pin to mainline.** The #559 pages carried PR-branch SHAs that became
   non-mainline on squash-merge, as their own frontmatter comments predicted.
   `registers.md`: pylxpweb `aafc4e3` → `ab87902` (0.9.39b11 release commit;
   #270 merged as `9c10a07`). `controls-and-writes.md`: eg4 `0e2366f` →
   `e146d91` (PR #562 merge), pylxpweb `aafc4e3` → `ab87902`. Claims re-verified
   at the new pins: `FUNC_ON_GRID_ALWAYS_ON` at reg-179 index 15 confirmed at
   `ab87902` (registers.py:935); between the eg4 pins only
   `coordinator_mappings.py`/`coordinator_mixins.py` changed (the #560 merge),
   shifting `_perform_dst_sync` 4563 → 4559 — re-numbered; every other cited
   line re-checked unchanged.

## 2026-08-11

### lint | H179 b15 re-graded `app-write-path-proven` (new legend grade)

The earlier erratum downgraded the Grid Always On name→bit binding to
`portal-correlated`, but that grade's definition ("exposes it, and it agrees
with our reading") undersells what the evidence is: a binding recovered from
the decompiled **write path** of the official EG4 mobile app
(`Local12KSetFragment.getBitByFunction`), validated 4-for-4 against
independently confirmed anchor bits on the same register, each
`portal-correlated` or better — b3 `hardware-toggle-proven` (#135), b7
`portal-correlated`, b9/b10 `portal-correlated` (#48). The legend had no rung for that class, so the erratum's
grade was the least-wrong available — a legend gap, not an evidence change.
Extended `README.md`'s Proof grades with `app-write-path-proven` (below
`firmware-proven`, above `portal-correlated`; minimum proof: decompiled
official-client write-path binding + ≥3 independently confirmed same-register
anchors (`portal-correlated` or better), naming each anchor and its grade;
explicitly NOT proof the firmware honors the write — wrong-bit writes ACK,
#476) and placed the class at annotation-ladder rung 2 (reads; writes only
with a gate). Re-graded `40-hardware/registers.md` H179 b15 and
`10-integration/controls-and-writes.md` landmine #2 accordingly; accounting
header/table re-derived from the audit command (336 counted claims — the
earlier ingest entry had added the b15 row without updating the 335 total).
Still **not** `hardware-toggle-proven`; #476 caveat unchanged. Durable cites:
#559 / pylxpweb PR #270.

### lint | Erratum: H179 b15 grade was overstated as firmware-proven

The prior ingest entry graded the Grid Always On name→bit binding
`firmware-proven`. That grade requires disassembly of a shipped **inverter
firmware** image. The evidence is the EG4 **mobile app** write-path resolver
(`Local12KSetFragment.getBitByFunction`), which the legend grades
`portal-correlated` ("portal or mobile app exposes it, and it agrees with our
reading"). Corrected `40-hardware/registers.md` and
`10-integration/controls-and-writes.md` landmine #2. Still explicitly **not**
`hardware-toggle-proven`; #476 wrong-bit ACK caveat unchanged. Scratchpad smali
path dropped as a durable source (conventions: working artifacts are not
sources); durable cites are #559 / pylxpweb PR #270.

### ingest | H179 b15 = FUNC_ON_GRID_ALWAYS_ON (GH #559)

Pinned Grid Always On to holding register 179 bit 15 from the EG4 mobile app
`Local12KSetFragment.getBitByFunction` smali resolver (app write-path evidence,
graded `firmware-proven` for the name→bit binding; explicitly **not**
`hardware-toggle-proven`). Validated 4-for-4 against confirmed H179 anchors
b3/b7/b9/b10. Updated `40-hardware/registers.md` (split former b12-b15 unknown
row) and `10-integration/controls-and-writes.md` landmine #2 (local write now
allowed once pylxpweb PR #270 maps the bit). #476 wrong-bit ACK caveat retained.

## 2026-08-09

### lint | Erratum: this log overstated its own review

The earlier review entry was published claiming **"Eight-round adversarial review across three
blocking engines"** — that every page was reviewed by three independent engines over eight
rounds, and that "seven of the eight produced at least one BLOCKER". Three claims, all wrong,
all in the flattering direction:

| Claimed | Actual |
|---|---|
| eight rounds | **ten** |
| three independent engines throughout | three genuine engines in **four** rounds; a substituted third in two; **two engines** in four |
| "seven of the eight produced at least one BLOCKER" | a ratio computed on the wrong denominator, and no sourced per-round severity split was ever held |

The entry has been corrected in place rather than left standing with a later retraction —
a deliberate departure from this log's append-never-rewrite rule, taken because the false
version was a **provenance claim**, and a reader who stops at the entry would have carried
away the inflated one. This erratum is the compensating record: it preserves what the entry
said and why it was wrong, which is what that rule exists to protect.

**How it was caught, and why that matters more than the numbers.** Not by re-reading the
entry. The docs-corrections author opened this log to verify an unrelated fact, and found the
round count disagreed with the maintainer's. Peer review of the log worked exactly as
intended — the log was treated as a claim, not as a record.

**Why this is the worst page in the wiki to over-claim on.** The entire thesis here is that
unearned confidence is the defect: every structural finding in this log is some version of a
statement asserting more coverage than it has. An inflated review count in the wiki's own
provenance entry is that same defect, applied to the wiki's own credibility, and it is the
one page where the over-claim refutes the document making it. Six of the ten rounds ran with
a measurably weaker net; a reader taking the old entry at its word believed every page got
three independent reviews.

**The rule this earns:** claims about *our own process* get graded like claims about the
hardware. This entry is now `asserted-unverified` and says plainly that its detailed record
is not in the repo — because it is not, and the previous version's confident tone was doing
work that no reader-openable source supported.

### lint | The derivation's step-5 discriminator deleted — wrong at two of three call sites

Step 5 of the write-surface derivation told a reader to classify `_execute_switch_action`
callers by the **type** of their `enable_method` argument: a bound callable meant
cloud-routed, a plain string meant a library method the transport may drive local-first.
Checked against the code at `9f6d6e2`, the rule misclassifies two of the three call sites:

- `base_entity.py:1766` passes a plain **string** (`cloud_enable_method: str | None`,
  docstring "Inverter method **name**"), and is the router's own **cloud** leg — cloud by
  construction. The owning page's derivation says to discard this site outright.
- `switch.py:1511` passes a plain **string** from `_WORKING_MODE_METHODS`, on the branch
  guarded `has_http_api() and methods` — the explicitly cloud-only route.
- `switch.py:627` (quick charge) matches the rule. It is the site the rule was read off,
  generalized into a law.

Same root cause as the round's other corrections: **an eg4-side surface feature standing in
for a routing decision that lives entirely inside pylxpweb.** A string/callable split that
separates correctly at one of three sites is exactly the "right by luck" that the same
page's trap table warns about. The rule also contradicted its canonical owner,
[`10-integration/controls-and-writes.md`](10-integration/controls-and-writes.md) § 2.1
("You cannot predict whether a switch-action write goes local by reading eg4. Read the
pylxpweb method."), which is correct — and it contradicted the surrounding text of
[`README.md`](README.md) itself, leaving a reader with two irreconcilable procedures.

Step 5 is now a **pointer** to that page's § 2.3 instead of a second, divergent procedure.
No replacement rule was written: the owner already carries three correct discriminators
(site identity, branch guard, pylxpweb routing policy), and a fourth one living on this
page is what produced the defect.

**Open item — ownership of the runtime-subclass fact.** `20-pylxpweb/write-paths.md` is the
natural long-term owner of "dispatch resolves against the runtime subclass, so
`HybridInverter` can override a base-class routing policy" — currently the third blind spot
in [`README.md`](README.md). Deliberately not moved in this shipping pass: that chapter has
drawn no findings for four consecutive rounds, and reopening it to relocate one fact buys
nothing now. The blind-spot row keeps citing pylxpweb `hybrid.py` directly until a
maintenance session makes the move.

### build | Added `index.md` and `log.md`

Added the two navigation files: [`index.md`](index.md) as the content-oriented catalog an
agent reads first, and this log as the chronological record. [`README.md`](README.md)
remains the owner of conventions and the legend and now points at the index for
navigation, so the catalog is not duplicated.

Seeded the log with the earlier build history, because that history is itself knowledge: it
records which *kinds* of claim have failed here, which is what a future maintainer needs in
order to not repeat them.

### lint | Three frame corrections to the write-path derivation

The most instructive failure of the build. Three consecutive rounds each found a way a
device gets written that the previous round's method **structurally could not see** — not
missing entries within a frame, but a missing frame.

1. A curated list of write paths was replaced by a derivation procedure, after the list
   went wrong three times. Critically, the lists were not *stale*: at the unchanged commit
   they were written against, they were already incomplete. The method was wrong, not the
   upkeep.
2. A grep over the coordinator's write primitives was found blind to writes mediated by the
   library — `_execute_switch_action` resolves a pylxpweb method by name and awaits it,
   touching no coordinator primitive.
3. That, in turn, was blind to entities calling `inverter.<method>()` **directly**, with
   neither the router nor the switch-action helper in the chain; and to background writes
   with no entity at all, such as the hourly DST station-setting sync; and to dispatch
   resolving against a **runtime subclass**, so that verifying a method against the base
   class checks code that never runs.

Two blocking engines independently confirmed an exhaustive count during this arc, and both
were right *within a frame that was itself too narrow*. An exhaustive count over an
incomplete frame reads as rigour and is not.

**Consequence, and the reason this entry matters more than the fixes:** the wiki stopped
claiming to enumerate this surface. [`README.md`](README.md) now publishes the derivation
method and its four proven blind spots, plus a dated inventory labelled incomplete by
default. The blind spots are the durable content; the inventory will rot.

### lint | Register proof ratio recomputed four times: 45 → 27 → 33 → 30 → 31

The share of register claims backed by hardware proof was published, challenged,
recomputed and republished four times. Each move followed a tightened standard rather than
new evidence:

- **45** — the original figure, which counted claims whose only support was a code comment
  or a `# verified` annotation.
- **27** — after excluding source code, READMEs and comments as hardware evidence.
- **33** — after restoring rows whose durable record genuinely contained a named action,
  raw before/after values and restoration, which the previous pass had over-corrected away.
- **30** — after requiring that a "raw pair" mean actual integer register words. Scaled
  engineering values read through a display conversion are evidence, but they are not raw
  captures.
- **31** — after a single row's evidence was found in a durable issue-tracker artifact
  rather than the code comment that repeated it.

The direction of travel is the point: every move was toward a more defensible number, and
none was a defence of the previous one. Per-row grades are owned by
[`40-hardware/registers.md`](40-hardware/registers.md).

### lint | Ten-round adversarial review — a full three-engine tribunal for four of them

Grade: `asserted-unverified`. The round-by-round record is a host-local orchestrator ledger
that is **not published in this repo**, so a reader cannot open it and this entry is not
independently corroborated here. What a reader can reach is the durable residue:
PRs #551–#556, issue #558, and this branch's commit history.

**Ten rounds**, each closed by a binding adjudication. The three-engine roster held for four
of them:

| Rounds | Third engine | Recorded status at the time |
|---|---|---|
| 1–2 | **substituted** — `pi` running `moonshotai/kimi-k3` in place of the kimi harness | explicitly *not* a protocol-clean attestation. Never reached full-diff coverage: round 1 covered two of six branches, round 2 covered two before its OpenRouter key hit a monthly cap (HTTP 403) and died permanently |
| 3–6 | **absent** | two engines only. kimi reported no usable model provider (`sys_list_models`: `source: none`, provider resolution KeyError); pi was past its billing cap. All four rounds recorded as explicitly not protocol-clean |
| 7–10 | **seated** — kimi as a real engine | three genuine engines, which happened only because the maintainer approved its shell prompts interactively |

So: ten rounds, four with a genuine three-engine tribunal, two with a substituted third
engine, four with two engines.

The four two-engine rounds were avoidable, and the reason is the durable part: the provider
report that justified them was **wrong**. kimi ran here as soon as its approval prompts were
answered. A capability report was taken as ground truth without a live dispatch ever being
attempted, and four rounds ran with a measurably weaker net. The rule that earns: a worker is
unavailable only after a dispatch fails, never on a catalog or capability report alone.

Most rounds produced at least one BLOCKER. No per-round severity split is published here,
because the earlier version of this entry stated a ratio it could not source.

The most valuable findings came from the late three-engine rounds, not the early ones. Round 8
is the convergence case: all three engines independently found the same BLOCKER. **Round 9 is
the stronger argument for the third seat, because there the engines disagreed** — one returned
CLEAN, one four BLOCKERs, one a single BLOCKER. Two of them had independently re-derived the
same count of router bypasses and were both right *within a frame that was too narrow*; the
dissenting engine questioned the frame and was correct. A third lens earns its seat by
disagreeing, not by concurring.

The recurring finding was not factual error but **structural**: the same defect class
regrowing in new places after each local fix.

- **The borrowed-grade loophole** — a page granting an evidence grade whose stated minimum
  proof it did not meet — regrew five times in five different places. Patching each
  instance did nothing; the cause was that two structures (the legend and the ladder) both
  named grades, so whichever one faced weaker evidence eventually bent. Fixed structurally:
  the ladder now classifies evidence and decides write access but **names no grade**, and
  the legend is the sole grading authority. [`_conventions.md`](_conventions.md) carries a
  maintenance note declaring any out-of-legend grant a defect by construction.
- **False safety gates** — text asserting a protection the code does not implement — kept
  reappearing after each local fix. The instance found in the glossary was the *fourth*, and
  it was the most dangerous placement: a reader who learns "unproven implies unwritable" in
  the page that defines what grades mean stops looking for the gate everywhere else. The
  sweep that instance prompted found **four more**. All of them now state the required policy
  and name it as unenforced.
- **Completeness claims** ("every X", "only these three") proved false in every instance
  where the set was derived by code rather than maintained by hand.

### build | Wiki created — 33 pages across seven sections

Initial construction of `llmwiki/` as a durable knowledge base for the EG4 Web Monitor
integration and its two-repo system, written for an agent that must not guess.

The motivating defect was **duplication**: an accuracy pass over the repo's own
documentation catalogued dozens of software-accuracy defects, and the dominant cause was
one fact living in three or four documents, being corrected in one, and rotting in the
rest. The wiki's answer is the canonical-source policy — one fact, one owner, everyone else
links. Corrections to the source documents themselves ship separately as PR #557.

Sections: `00-orientation`, `10-integration`, `20-pylxpweb`, `30-portal-api`,
`40-hardware`, `50-operations`, `60-history`, plus [`README.md`](README.md) (legend and
rules) and [`_conventions.md`](_conventions.md) (page template).
