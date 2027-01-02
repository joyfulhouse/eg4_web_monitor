# EG4 Web Monitor 4.0: requirements from first principles

Author: Opus research architect, one of three independent reports. Date: 2027-01-01.
Code read: `eg4_web_monitor` branch `v4` at `6663874` (3.6.0-beta.3, pin `pylxpweb==0.12.0`); `pylxpweb` branch `v4` at `e1de50c` (0.12.1).
Home Assistant facts were read from the released wheels of 2026.7.0, 2026.8.0, 2026.11.0 and 2026.12.3, not from memory.

Paths: `cc/` = `custom_components/eg4_web_monitor/`, `lib/` = `pylxpweb/src/pylxpweb/`, `wiki/` = `llmwiki/`.

## 0. Summary

### Decisions this report recommends

| # | Question | Recommendation |
|---|---|---|
| 1 | Batteries: separate integration or not? | **One integration (option B), with a library boundary shaped like option C.** A battery-only config entry works without an inverter or an account. Keep the split to a second integration as a later option with written triggers (§1.6). |
| 2 | What identifies a battery? | **A pack record with an opaque, permanent handle and a set of aliases** (serial, RS485 address, inverter slot). The inverter is an attribute of the pack, never part of its identity. |
| 3 | How do 3.6 batteries migrate? | **Freeze the existing unique IDs as the handle instead of rewriting them.** Entity IDs and history stay, and a downgrade to 3.5.1 or later keeps working. |
| 4 | Register maps | **One baseline per device kind plus small, typed overlays** keyed by family, type code, firmware line and firmware version. Everything else is derived from it. |
| 5 | Write permission | **Risk class first, evidence second.** Ordinary, reversible settings are writable unless something speaks against them. Evidence is data in a file, not prose in code. |
| 6 | Agent instructions | **Delete the rule that missing proof means no write**, and the proof ladder behind it. Replace both with one page of policy. |
| 7 | Upgrade | **Keep config entry major version 3, raise the minor version.** No control that works in the last stable version may disappear without a recorded harm or a firmware refusal. |
| 8 | Documentation | Of 240 files: keep and update 127, consolidate 32, archive 25, delete 56 (§2). Fix the errors in §2.1 now, because they mislead 3.6 users. |

### The findings that drive them

1. **Home Assistant no longer merges one device across integrations.** Since 2026.8 a device belongs to exactly one config entry, and identifiers are unique per entry. The integration's minimum is 2026.11 (`hacs.json`), so every 4.0 user is on the new model. This removes the mechanism that option A depends on.
2. **RS485 serial numbers can't be trusted as they are.** On the Z02T11 firmware of #574, both slave packs decode to the *same* non-empty string (`A` plus 15 replacement characters). Code that keys on "serial is not empty" would merge all packs into one.
3. **None of the RS485 requesters I found lacks an EG4 or Luxpower inverter** (#176, #340, #574). They want better data for batteries they already see, not a separate product.
4. **The two data sources complete each other.** RS485 gives cells, firmware and health. The inverter's CAN data and the cloud give the master pack's SOC, current and temperature, which RS485 can't. Only a unified integration can combine them per field.
5. **The master-pack safeguard asks the wrong question.** If the capacity check on register 27 matches, the packs that were read are the packs the master counted. Brute force over 14 realistic pack sizes and up to 31 missing packs found no false match. The `topology_complete` confirmation (pylxpweb#384) can go.
6. **The write block on off-grid inverters began as a documentation finding.** #558 was filed by the wiki effort and says "No evidence that the mapping IS wrong". Today 32 of the 42 controls shown on off-grid models can't be written locally.
7. **The policy is upside down where evidence exists.** H100, H101, H102 and H169 are open on hybrids and LXP with the note "None on any family", and blocked on the 12000XP, where an owner has now shown all four on the inverter's display (#893).
8. **The same policy removed working controls.** An LXP 3.6K owner lost all 35 controls in an update after a month of daily use (#767). They have since supplied all the evidence they were asked for.

### What I could not verify

- Nothing was tested on hardware or in a running Home Assistant. Migration steps come from reading the registry source.
- The RS485 conclusions rest on one public capture (#574) and the decoder.
- §2 was compiled with three read-only audit agents. I re-checked the most consequential claims (§2.7), not every row.

---

## 1. Batteries

### 1.1 The root cause

A battery's identity today is the answer to "which inverter reported it, and how?". It should be the answer to "which object is this?".

| Source | Key today | Where |
|---|---|---|
| Local registers 5002+ | `{inverter}-{serial}`, or `{inverter}-NN` without a serial | `utils.local_battery_key` |
| Cloud | `batteryKey` from the portal, cleaned | `utils.cloud_battery_key` |
| Direct RS485 | `battery_bus_{entry_id}_unit_{unit}` | `cc/battery_bus.py` |
| Entity unique ID | `{inverter}_{battery_key}_{sensor}`, so the inverter serial appears twice | `cc/base_entity.py:811` |
| Library object | `{inverter}_bat{index}` | `Battery.from_transport_data` |

Four of the five contain the inverter, and one contains a config entry. None is the battery alone.

### 1.2 Layers that exist only because of this key

| Layer | Size | What it works around |
|---|---|---|
| `cc/battery_migration.py` (#252) | 244 lines | Cloud and local derive different keys for one pack |
| `cc/battery_moves.py` (#836) | 155 lines | A moved pack becomes a new device; only a notice is possible |
| `_merge_round_robin_batteries`, `cc/coordinator_local.py` | about 315 lines | Slots rotate (4 per read), serials come late, slots shift (#302) |
| `_apply_battery_carry_forward`, `_resolve_cloud_battery_key`, hybrid overlay, `cc/coordinator_http.py` | 3 mechanisms | Match three keys for one pack |
| `cc/battery_bus.py` and its config flow | 348 lines plus flow | A parallel world with its own sensor keys and names |
| Battery part of `cc/device_removal.py`, `cc/entry_overlap.py` | part of 647 lines | Decide whether a key is stale or only absent |

### 1.3 Why it breaks, case by case

**(a) A pack moves to another inverter (#836).**
The new inverter yields a new device identifier and new unique IDs. Home Assistant sees a new battery. The old device stays, unavailable, with the history.
`battery_moves.py` needs five confirming reads, both inverters in the same entry, and then can only tell the owner. The owner in #836 moved the pack back later, so they now have two histories for one pack.
With battery sharing on, two inverters can report the same pack at the same time. So "the inverter of this battery" isn't always one inverter, and a key can't hold it.

**(b) Direct RS485 (#176, #574).**
- The identity contains the config entry ID. Removing and re-adding the entry creates new devices. Home Assistant restores deleted devices by identifier, so the restore never matches.
- RS485 is a separate entry with separate sensor keys: `voltage` and `soc` against `battery_real_voltage` and `battery_rsoc`. The same pack appears twice with no link.
- On #574's system the inverter's battery page is empty, so RS485 is the only local source. The packs still have no link to the inverter's battery bank.
- More than four packs aren't the problem on RS485. They are on the inverter path, which shows four slots per read and rotates.
- Two reporters looked for it under *Add device → Modbus TCP*, where it isn't (#340, #574).
- The library accepts USB serial through `unit_factory`; the config flow offers only a TCP bridge.

**(c) Cloud, local and hybrid.**
The three modes know different facts. The cloud knows serials early. Local reads learn them one page at a time, or never. `battery_migration.py` renames after the fact, must wait for a restart if entities are live, and **deletes the duplicate's history** when both exist. Each new source needs another pairwise migration: three sources make three pairs, four make six.

**(d) Master and slave packs (pylxpweb#384).**
RS485 gives each slave's own values. The master answers with *bank* totals for capacity and no usable per-pack SOC, current or temperature. The library can rebuild them by subtracting the slaves, but only after the caller promises the inventory is complete. The integration never promises that, so the values stay hidden.

I ran the library decoder on the register values published in #574:

| Case | Result |
|---|---|
| `topology_complete=False` | `not_attested`, no SOC |
| `True`, both slaves read | `reconstructed`, 60 %, 167.0 Ah |
| `True`, one slave missing | `full_capacity_mismatch`, nothing shown |

The third row matters. Register 27 holds the bank's full capacity, modulo 65 536 raw steps. A missing pack can hide only if the missing capacity is an exact multiple of the wrap: 16 384 Ah (1 Ah or 0.5 Ah steps) or 3 276.8 Ah (0.1 Ah steps). Over 14 realistic pack sizes and up to 31 missing packs, no combination reaches one.
So **a match on register 27 already shows that the packs read are the packs the master counted**. A pack that the master doesn't know isn't in the total either, so it doesn't distort the result. This assumes one master per bus. Replace the user's promise with the check, and keep the outcome in diagnostics.

Two more facts from the same data:
- `serial_number` of both slaves decodes to `A` + 15 × U+FFFD. It is 16 characters long, not empty, and identical.
- Slave registers 45-46 look like an unsynchronised clock (both about 1 808 hours behind the capture). That is a guess from two samples. They are not a fingerprint.

### 1.4 What Home Assistant allows now

These facts decide between A, B and C. Source: `helpers/device_registry.py`, `helpers/entity_registry.py`, `config_entries.py`.

| Fact | Consequence |
|---|---|
| One device has one config entry and one subentry (since 2026.8; 2026.7 has no such field) | Two integrations can't share a device |
| Identifiers are unique per entry. The same identifier in two entries gives two devices | The old "same identifiers merge" method is gone |
| Within one entry, `identifiers` is a set. `async_get_or_create` matches any member and merges the rest | It is an alias table. Use it as one |
| `via_device_id` can point to a device of another entry and can change at any time. The `via_device` tuple is deprecated (2027.8) | "Connected to" can follow a battery that moves |
| `ChildDeviceInfo` devices can't change their parent | Unsuitable for batteries |
| Entities of several subentries on one device are deprecated (2027.8) | An RS485 bus must be a data source of the entry, not a subentry that owns devices |
| An entity can attach itself to another integration's device through `device_entry` | The only cross-integration link left. Still separate unique IDs, history and lifecycle |
| Moving a device to another entry removes entities still linked to the old entry | Move entities first, then the device |
| Entity unique IDs are global per integration and platform | Two entries can't both own `battery_X_soc` |
| Deleted devices and entities are restored by identifier and unique ID for 30 days | Stable identity makes re-adding lossless |
| A higher *minor* entry version still loads in older code; a higher *major* version doesn't | Stay on major version 3 |

### 1.5 Options A, B and C

**A: separate integration `eg4_battery`, linked across integrations.**
Best possible form under the current rules:

```python
# In eg4_battery, for a pack that eg4_web_monitor also knows
device = find_device(identifiers={("eg4_web_monitor", f"{inverter}-{serial}")})
entity.device_entry = device          # no device_info allowed
entity.unique_id = f"{serial}_cell_1_voltage"    # platform: eg4_battery
```

What fails:
- Existing pack entities stay in `eg4_web_monitor`. Fresher SOC from RS485 becomes a *second* SOC sensor, with a second history. Nothing can override the first.
- If the inverter entry removes its device, the battery entity loses its device link.
- The order in which the two load matters, and so does every pair of versions. The `pylxpweb` pin must match in both.
- A gateway that carries inverter and battery traffic needs one owner. `cc/endpoint_bus.py` is private to this integration. Home Assistant's `async_get_unit` shares a link across integrations, but this integration uses it only for ESPHome and explicit cases (`cc/ha_modbus.py`).
- Two HACS repositories, two issue trackers, two setups for one battery stack.

**B: unified integration, identity without the inverter.** Described in §1.7.

**C: separate library, later a separate integration.**
The library half is right: `lib/battery_protocols/` has no I/O and `BatteryModbusTransport` barely touches inverter code. A separate *package* today would only add a third release to coordinate. The integration half has the problems of A.

| Criterion | A | B | C |
|---|---|---|---|
| One device per physical pack | No | **Yes** | No, once split |
| RS485 improves existing sensors, same history | No | **Yes** | No, once split |
| Master pack filled from CAN or cloud | Only through a private API | **Yes, per field** | As A |
| Pack moves between inverters | Yes for its own entities; the inverter's copies break as today | **Yes** | As A |
| Works without an inverter | Yes | **Yes**, battery-only entry | Yes |
| Existing users' dashboards | New entity IDs for RS485 data | **Unchanged** | As A |
| Shared gateway | Unsolved | **Solved by the existing bus owner** | Unsolved |
| Codebase isolation | Best | Needs an enforced import boundary | Best |
| Other battery brands later | Best | Awkward under the EG4 name | Best |
| Maintenance | Two repositories | **One** | Two or three |

### 1.6 Recommendation, and the answer to the "split mind"

> "maybe this is actually a separate integration where we pull just the EG4 batteries but allow it to work seamlessly with our integrations"

"Separate" and "seamless" exclude each other since Home Assistant 2026.8. The instinct behind the idea is still right, and it is met at two other seams:

- **For the user**, battery-only is a *kind of config entry*: no account, no inverter, no plant.
- **For the code**, batteries are a *library subpackage* that doesn't know inverters exist. A test enforces it: nothing under `pylxpweb.batteries` may import `pylxpweb.devices.inverters` or the inverter registers.

Split it out later if **any** of these becomes true:
1. A second battery brand without a shared protocol is requested *and* someone can test it. (Hanchu packs already arrive through the inverter; that doesn't count.)
2. At least a handful of users run battery-only entries. Diagnostics can count entry kinds in submitted reports; today the number of known requesters is zero.
3. The integration is submitted to Home Assistant core, where a device-type split is usual.

### 1.7 Design

#### Pack record

```python
@dataclass(slots=True)
class PackRecord:
    handle: str                 # permanent, opaque, prefix of every unique ID
    aliases: set[PackAlias]     # everything this pack is known by
    reporters: dict[str, datetime]   # inverter serial or bus ID -> last good read
    parent: str | None          # primary reporter, drives via_device_id
    bound_by: Literal["serial", "user", "migration", "slot"]

PackAlias = (
    SerialAlias(serial)                    # only if it passes the quality check
  | BusAlias(bus_id, unit)                 # bus_id is a UUID of the connection
  | SlotAlias(inverter, position)          # last resort, scoped to the inverter
)
```

Store the records with `homeassistant.helpers.storage.Store`, **one file for the whole integration**, each record with its entry ID. Not in `entry.data`, because the update listener reloads on any data change. One shared file has two more benefits: an entry can see that another entry already owns a serial, and the records of a removed entry can stay for 30 days, as long as Home Assistant keeps the deleted devices. That makes remove-and-re-add lossless. If the file is lost, rebuild it from the device registry: each device's identifiers hold the aliases, and its entities' unique IDs start with the handle.

Rules:
1. **The handle never changes and nobody parses it.** New packs get `battery_{serial}`, or `battery_{uuid4}` without a usable serial. Migrated packs keep their 3.6 prefix.
2. Any alias finds the record. A newly learned alias is added to it. This is the whole of cloud, local and hybrid switching.
3. Two records that turn out to share a serial are duplicates. Go to a repair (§1.9), never to an automatic deletion.
4. A slot alias doesn't identify a pack on a different inverter.

#### Serial quality check

Applied in the library, once, to every source:

```python
def usable_serial(raw: str | None, same_read: Sequence[str | None]) -> str | None:
    s = (raw or "").strip("\x00 \t")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_\-]{9,31}", s):    # ASCII, 10 to 32 characters
        return None
    if re.fullmatch(r"Battery_ID_\d+", s, re.IGNORECASE) or len(set(s)) < 3:
        return None
    return s if same_read.count(raw) == 1 else None    # two packs, one serial: trust neither
```

It rejects the Z02T11 string, blanks, `0xFF` fills and the `Battery_ID_NN` placeholder. I ran it on those cases and it behaves as described. The committed fixtures hold only placeholder serials, so **whether it accepts every real serial is untested**. Collect the shapes of real battery serials (length and character classes, not the serials) through diagnostics in a beta first. A rejected serial falls back to its slot, with a log line that gives the reason.

#### Device registry

| Device | Identifiers | `via_device_id` | Other |
|---|---|---|---|
| Inverter | `(DOMAIN, "{inverter}")` | as today | unchanged |
| Battery bank | `(DOMAIN, "{inverter}_battery_bank")` | inverter | unchanged |
| Battery bus | `(DOMAIN, "battery_bus_{bus_id}")` | none | new, diagnostics only: last answer, silent units, reconstruction outcome |
| Pack, serial known | `(DOMAIN, "battery_{serial}")` + 3.6 identifier + bus alias | bank of the primary reporter, else the bus | `serial_number`, `model`, `sw_version` |
| Pack, no serial | `(DOMAIN, "battery_{uuid}")` + slot or bus alias | as above | name by position |

Example for a pack seen by CAN and RS485 after migration:

```python
identifiers = {
    (DOMAIN, "battery_AB12345678"),          # canonical
    (DOMAIN, "1234567890-AB12345678"),       # 3.6 identifier, keeps downgrade working
    (DOMAIN, "battery_bus_7f3c…_unit_2"),    # RS485 address, confirmed by the owner
}
via_device_id = bank_of("1234567890").id     # an attribute; follows the pack
```

#### Entity registry

| Case | Unique ID |
|---|---|
| Migrated pack | `1234567890_1234567890-AB12345678_battery_rsoc` (unchanged) |
| New pack | `battery_AB12345678_battery_rsoc` |
| Migrated RS485 entry | `battery_bus_{entry_id}_unit_2_soc` (unchanged) |

One sensor vocabulary for all sources: the inverter-fed keys, which have the longest history. RS485 adds what is missing: 16 cell voltages, protection, warning and balancing flags, designed capacity, firmware. Cell sensors are disabled by default.

#### Data sources

RS485 becomes a transport `battery_rs485` of the entry, next to `modbus_tcp`, `wifi_dongle` and `serial`. It has its own coordinator, interval and failure state, so a silent battery bus never makes an inverter unavailable. Traffic goes through the existing bus owner (`cc/endpoint_bus.py`).

Precedence per field *group*, so that voltage, current and power always come from the same read:

| Group | RS485 slave | Inverter 5002+ | RS485 master | Cloud |
|---|---:|---:|---:|---:|
| Cell voltages, flags, firmware | 1 | – | 1 | – |
| Min and max cell voltage | 1 | 2 | 1 | 3 |
| Voltage, current, power | 1 | 2 | voltage only, as a last resort | 3 |
| SOC, remaining capacity | 1 | 2 | 3, when register 27 matches | 4 |
| Temperatures, cycle count | 1 | 2 | – | 3 |
| State of health, full capacity | 1 | 2 | 1 | 3 |

The master pack fills itself this way: its cells come from RS485, its SOC, current, temperature and cycles from the inverter or the cloud.

- A source counts as fresh for three of its own intervals, at least 60 seconds.
- Switch down at once when a source goes stale. Switch back up after three good reads. This stops flapping.
- For counters (cycles), don't switch if the sources disagree by more than one. Log it.
- Missing stays missing. `BatteryData` uses `0.0` for unknown voltage and temperature today; make those fields nullable first, or a merge will prefer a false zero.
- Diagnostics show the chosen source per group. No extra entity.

#### Linking RS485 units to packs

Serial equality links automatically. On firmware without a serial, the integration compares and the owner confirms:

| Evidence | Weight |
|---|---|
| Cycle count equal (both above 0) | strong |
| Min and max cell voltage within 3 mV **and** same cell numbers, in 3 reads | strong |
| SOC within 1 % while the packs differ by more than 2 % | medium |
| Remaining capacity within 1 % | medium |
| Current sign and size | weak, the samples aren't simultaneous |

Suggest a link only for a one-to-one match that is clearly better than the next one. Never link silently on values alone: packs in parallel are meant to look alike. The thresholds are proposals and need one real system with both sources to tune them. #574's system has no local inverter data to compare with.

The confirmed link is stored as a `BusAlias`. DIP-switch addresses survived power cycles in #574. If a bound unit's cycle count falls, or jumps by more than a few, ask again: the packs may have been swapped.

### 1.8 User flows

**First setup with an inverter.** No change. Packs appear when the inverter or the cloud reports them.

**Add RS485 to an existing system.** *Configure → Add battery connection*:
1. Connection: TCP gateway, USB adapter, ESPHome, or a gateway that is already in use.
2. Warning: "Connect to a free battery RS485 port. Don't share the cable between battery and inverter." A forum user reports that polling the battery's RS485 port stopped their inverter's battery communication ([DIY Solar Forum](https://diysolarforum.com/threads/125618/); one report, not verified).
3. Scan addresses 1-16, read-only. Show what answered: address, voltage, SOC, cells. Replace today's free-text "1,2,3".
4. Match table: "Unit 2 looks like *Battery AB12345678* (same cycle count, same cell values)". The owner confirms, changes it, or chooses "new battery".

**Battery only.** *Add integration → What do you want to connect?* offers "Batteries only (RS485)". The entry holds a bus and packs, no account.

**A battery in the wrong form.** *Add device → Modbus TCP* fails at a battery today. If register 19 can't be read but the battery map answers, say: "This is a battery, not an inverter. Set it up as a battery?" This is where #340 and #574 got stuck.

**A pack moves between inverters in one entry.** Nothing to do. After five confirming reads (the rule `battery_moves.py` uses now), `via_device_id` changes and the activity log gets one line. Entities, history, area and name stay.

**A pack moves to another entry.** Home Assistant has one owner per device, so this needs consent. Repair: "Battery AB12345678 now reports under *Cabin*. Move it there with its history?" On confirmation: entities first (`async_update_entity(config_entry_id=…)`), then the device (`new_config_entry_id=…`). Until then, the new entry doesn't create duplicates.

**Battery sharing.** One device. `via_device_id` stays with the primary reporter while it reports at all. The others are listed in diagnostics.

### 1.9 Migration from 3.6

**Principle: nothing the owner sees changes on the day of the upgrade.**

I compared two ways:

| | Rewrite unique IDs to `battery_{serial}_…` | **Freeze old IDs as the handle** |
|---|---|---|
| Entity IDs, history | Kept, if every rename succeeds | Kept, nothing is renamed |
| Downgrade | 3.6 creates new entities next to the old ones | **3.6 finds its own IDs and identifiers** |
| Partial failure | Mixed registry | No registry write that matters |
| Cost | Neater IDs | Two ID shapes, forever |

The only cost is cosmetic, because nobody parses a handle. Freeze.

Steps, before any entity loads, each repeatable:

1. Read all battery devices of the entry from the device registry.
2. Make one record per device. The handle is the common prefix of its entities' unique IDs. Aliases come from its identifiers: `{inv}-{serial}` gives a serial, `{inv}-NN` a slot.
3. Add `(DOMAIN, "battery_{serial}")` to the identifiers and keep the old one.
4. Group records by serial. For groups of two or more (#836, or sharing), make the one that reported last the active record. Create a repair for the others. Delete nothing.
5. Save the store, then set minor version 2. Run steps 1 to 4 on every start, not only on the version change, because 3.6 may have created devices during a downgrade.

**Repair "This battery has two histories"** (#836). Choices: *Continue the older one* (the active record takes over that handle; the newer entities are removed after confirmation) or *Keep the current one*. Long-term statistics of the two can be joined: `cc/services.py:395` already imports statistics. Short-term states can't. Offer the join as a later step, after a test with overlapping hours.

**Existing battery-bus entries** keep working as battery-only entries with their IDs. If a station entry exists, a repair offers "Add this battery connection to *Home*". It runs the match step, moves entities, then the device, then removes the empty entry. For a pack that the inverter already reports, the inverter-fed entities stay and only the additional RS485 sensors move.

**Downgrade.** 3.5.1, 3.5.2 and 3.6 all use entry version 3, and their `async_migrate_entry` returns `True` for it, so an entry at 3.2 loads. 3.5.0 uses version 2 and can't load it; that is already so today. Two things don't survive: a pack that moved *after* the upgrade gets a second device again, and an RS485 connection inside a station entry is ignored by 3.6. To be tested: 3.6's `device_removal.py` walks over all identifiers of a device and will now see aliases that it doesn't know.

### 1.10 What can be deleted afterwards

`battery_migration.py`, `battery_moves.py`, the cloud key matching, the serial handling inside the round-robin merge, and the separate battery sensor definitions. The round-robin reader shrinks to "collect pages, emit observations with a serial". Carry-forward stays, as a property of the record instead of three separate mechanisms.

### 1.11 Acceptance tests

| # | Test | Passes if |
|---|---|---|
| 1 | Cloud → hybrid → local → cloud, 8 packs, rotating pages | The registry is identical at the end |
| 2 | Move one pack A → B → A | One device, `via_device_id` changed twice, no new entity |
| 3 | Two inverters report one pack | One device, two reporters |
| 4 | Z02T11 registers from #574 | Three packs, no shared serial, SOC of the master 60 % |
| 5 | The same with one slave silent | The master's SOC is unknown, nothing else changes |
| 6 | RS485 bus offline | Inverter and CAN values stay available |
| 7 | Migrate recorded 3.6 registries: plain, #252 duplicates, #836 duplicates, positional keys, battery-bus entry | No entity ID changes, no device deleted |
| 8 | 4.0 → 3.6 → 4.0 on those registries | Same |
| 9 | Remove an entry and add it again within 30 days | Entities return with their IDs, for packs with a serial |
| 10 | Battery-only entry with the cloud blocked | Sets up and updates |
| 11 | Import test | `pylxpweb.batteries` imports no inverter module |

---

## 2. Documentation audit

Checked on 2027-01-01 against the two `v4` heads. Every tracked document has one row with its disposition, the specific errors and the action.

### 2.1 Fix now, before 4.0

These can cause harm, leak data or mislead current users. None needs the redesign.

| # | Where | Problem |
|---|---|---|
| 1 | `pylxpweb/docs/USAGE_GUIDE.md:410`; docstring in `lib/devices/inverters/base.py:2264-2267` | The example writes a raw number to register 21, which holds 16 on/off functions. On a local connection the guide's value switches off normal operation, EPS and AC charge |
| 2 | `pylxpweb/docs/PARAMETER_REFERENCE.md:205`, `docs/api/LUXPOWER_API.md:855` | Standby is described backwards. True means normal operation (`lib/endpoints/control.py:912`) |
| 3 | `pylxpweb/.devcontainer/devcontainer.json:3`, `docs/COLLECT_DEVICE_DATA.md:31-43` | Contributors get Python 3.12 and so an old collector, whose `--sanitize` left serial numbers in the files |
| 4 | `lib/cli/README.md:145-149` | Recommends `--no-sanitize` in a guide for public uploads |
| 5 | `pylxpweb/docs/api/`, `docs/luxpower-api.yaml` | An account ID, an account name and a plant ID that look real. Locations in §2.6. Deleting them doesn't clean the git history |
| 6 | `docs/CONFIGURATION.md:275`, `docs/DATA_MAPPING.md:2729` | Say that data validation is on by default. It is off (`cc/coordinator.py:933`) |
| 7 | `examples/automations/battery_management.yaml:79` | Sends 3000 to a control in kW with a maximum of 15 |
| 8 | Daylight-saving automation, published in four places | Never switches summer time on in the US: it waits for 02:00, which doesn't exist that day |
| 9 | `README.md:279-303`, `INSTALL.md` method 2, `docs/TROUBLESHOOTING.md:242-244` | AC Couple switch called cloud-only; install steps don't fit the release zip; wrong poll intervals |
| 10 | `AGENTS.md:405-427` | Orders agents to push without being asked |

### 2.2 Totals and order

| Scope | Files | KEEP & UPDATE | CONSOLIDATE | ARCHIVE/TOMBSTONE | DELETE |
|---|---:|---:|---:|---:|---:|
| Integration: `docs/`, examples, tooling, templates (§2.3) | 116 | 40 | 5 | 18 | 53 |
| Integration: wiki and root files (§2.4) | 52 | 40 | 7 | 5 | 0 |
| Library (§2.6) | 72 | 47 | 20 | 2 | 3 |
| **Total** | **240** | **127** | **32** | **25** | **56** |

"KEEP & UPDATE" often means a large cut: for the wiki, I recommend about a quarter of today's 14 719 lines.

Order, because tests and links depend on each other:
1. Rescue first. `REGISTER_MAP_LIVE_PROBE.md` and the live columns of `REGISTER_MAP_FROM_FIRMWARE.md` are real readings in a folder marked invalid, and no other copy is committed.
2. Change `scripts/firmware_re_analysis.py:26`, which still writes into `docs/reference/firmware_re/`. Then delete that tree.
3. Repoint wiki links in the same change as each move. `tests/test_llmwiki_okf.py` fails on a broken one.
4. Don't move files that tests read: `docs/DEVELOPMENT.md` and `.github/WORKFLOWS.md` here; `docs/luxpower-api.yaml`, `.github/WORKFLOWS.md` and the dumps in `docs/inverters/` in the library.
5. Two API specifications describe the same portal: `docs/api/openapi.yaml` here and `docs/luxpower-api.yaml` in the library. Keep one, in the library.

To stop the drift: generate register, property and entity-ID tables from code, and test them. Nearly every error below is a hand-copied fact that the code later changed.

### 2.3 Integration: `docs/`, examples, tooling and templates

Checked 2027-01-01 against branch `v4` at `6663874` (3.6.0-beta.3, pin `pylxpweb==0.12.0`) and pylxpweb 0.12.1. 116 tracked files, one row each (release-evidence JSON grouped, every filename listed). `docs/v4/`, root docs and `llmwiki/` are excluded.

Conventions: `cc/` = `custom_components/eg4_web_monitor/`, `lib/` = `pylxpweb/src/pylxpweb/`. "Baseline" = `tests/fixtures/product_baseline/snapshots/*.json`, which lists every entity ID generated on a fresh install; existing registries can still hold older `eg4_`-prefixed IDs. "Historical" = a dated record, judged on whether it misleads today. ARCHIVE/TOMBSTONE = keep the path (something links to it), add a one-line status banner. Inbound links were found by grepping README, AGENTS, CHANGELOG, INSTALL, docs, llmwiki, code, tests, scripts and workflows.

Deletion constraint that applies throughout: `tests/test_llmwiki_okf.py:122-131` fails if a relative link in `llmwiki/` does not resolve. Files marked **[wiki link]** need that link repointed in the same change. `resource:` front-matter entries are not checked by that test, and some already point at missing files (see notes under `docs/claude/`).

#### Top findings

1. **Seven of the eight example automations do not work on a new install.** Five use only entity IDs that do not exist in the baseline (`battery_management`, `battery_charge_control_weather`, `grid_management`, `load_management`, `solar_optimization`), `battery_cell_balancing` has an action block inside `condition:` (by HA's syntax rules, not run), and the DST example is item 2. `battery_management.yaml:79` also writes `3000` to AC Charge Power, a kW entity with max 15 (`cc/const/limits.py:28`).
2. **The DST automation never turns DST on.** It fires at 02:00, which does not exist on the US spring-forward Sunday, and then requires `weekday() == 6`. It is published in four places: `examples/automations/daylight_saving_time.yaml:15`, `docs/PLANT_API_DOCUMENTATION.md:293`, `docs/claude/DST_AUTOMATION_IMPLEMENTATION.md:118`, `docs/claude/IMPLEMENTATION_SUMMARY.md:69`. The integration already has a DST sync option, on by default (`cc/coordinator.py:638`).
3. **CONFIGURATION.md says Data Validation is on by default for every connection type (L275-276).** It defaults to off and is shown only with a local transport (`cc/coordinator.py:933-935`, `cc/_config_flow/options.py:587-593`). DATA_MAPPING.md:2729 repeats the error. Users think spike protection is active when it is not.
4. **CONFIGURATION.md's "canonical" entity-ID examples are wrong in 6 places** (L694, 696, 699, 701, 709, 713), including the Smart Port mode select, which moved to its own device. AGENTS.md carries the same stale select example.
5. **The setup, reconfigure and options sections of CONFIGURATION.md do not match the UI.** Labels differ, Modbus setup does not ask for serial or family, the dongle form does require serials, poll-interval fields are misnamed, and network scan is undocumented in README, CONFIGURATION and TROUBLESHOOTING.
6. **TROUBLESHOOTING.md:242-244 gives wrong poll intervals** (cloud 30 s; really 120 s, and dongle 30 s). bug_report.yml sends reporters to this file.
7. **DATA_MAPPING.md, the register source of truth named by AGENTS.md, presents dead code as the live cloud path** (§1, §6, §10, §14, §15.4: `INVERTER_RUNTIME_FIELD_MAPPING`, `DIVIDE_BY_10_SENSORS`, and so on). It also has the sign of `parallel_battery_power` reversed (L2579-2595) and wrong control limits. Its register address and scale tables are correct.
8. **The portal API docs give scales that are 10x off** for bus voltage, BMS current limits and GridBOSS RMS currents (`docs/api/README.md:385-388`, `openapi.yaml:42, 2239, 2353, 2391, 2703`). The library divides all three by 10.
9. **The invalid firmware RE output is stored twice (two trees of 10 files, about 285 KB each).** Nine of ten files are byte-identical; `00_SUMMARY.md` differs only in paths and one sentence. `scripts/firmware_re_analysis.py:26` still writes into the `firmware_re/` copy. Two files in the tree hold live register readings that `llmwiki/40-hardware/registers.md:295` cites, so the tree cannot simply be removed.
10. **Two firmware docs exist twice, and the top-level FIRMWARE_BINARY_ANALYSIS.md lacks the correction banner.** A reader landing there is told offset 0x404-0x2936 is "the canonical register map" (§4), which the other copy retracts.
11. **`docs/claude/` is 13,737 lines of Nov 2025 to May 2026 session output, almost all superseded.** Several files state rules or IDs that are now false in an authoritative voice: "NEVER use `client.api.*`" (more than 30 calls in `cc/`) and "Zero entity ID changes".
12. **Contributor docs drift:** WORKFLOWS.md claims CI on push to `main` and omits the Platinum tier; the sprint commands call a `/triage` command and a `sprint` formula that are not in the repo; the bug form has no option for serial RS485, battery bridge or LXP models.

#### Privacy

No live serials, plant names, private IPs, emails or dongle serials were found in scope. The repo's own scanner (`tests/test_no_live_identifiers.py::_scan_repository`, run read-only with pytest stubbed) returned 0 findings over all tracked text. Its audited-digest registries cover known values only, so I also ran a pattern scan; the hits were synthetic serials, documentation-range IPs and vendor servers. Serial-number registers in both live-probe files decode to synthetic values.

Low-severity locations:
- Maintainer home-directory path (OS username): `.claude/commands/sprint.md:118-119`, `docs/claude/CODE_REVIEW_PYLXPWEB.md:6`, `docs/claude/plans/2026-02-16-grid-type-fix.md` (13 places from L42), `docs/claude/plans/2026-02-22-cloud-emulator-impl.md` (20 places from L261).
- Maintainer name as actor: `.beads/interactions.jsonl`, all records.
- Maintainer-specific household and third-party PV entities: `examples/dashboards/eg4_solar_monitor.yaml:50, 309-345, 393-405`.
- Out of scope but noticed: `.remote-dev/transcripts/` has a committed 13-line terminal transcript with no secrets in the part I read. It has no purpose in the repo.

#### docs/

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| README.md | 38 | KEEP & UPDATE | Accurate. All links resolve and the warning about both RE trees is right. Omits `analysis/`, `audits/`, `plans/`, `production/` and `llmwiki/`. Linked from llmwiki repo-map. | Regenerate the index after the cleanup below. |
| ARCHITECTURE.md | 105 | KEEP & UPDATE | Mixins and order (`cc/coordinator.py:481-491`), 120/5/30 s intervals and the 2-hour session are right. Wrong: "voluptuous schema builders" (`cc/_config_flow/schemas.py` uses `probatio`); "a single config entry maps to one station/plant" (battery-bridge entries have none: `async_step_battery_bridge`, `cc/battery_bus.py`). Device hierarchy omits the Battery Bank and per-port Smart Port devices (`cc/smart_port_devices.py`). No mention of `endpoint_bus.py`, `control_families.py` or `clock_discipline.py`. Linked from AGENTS, README, llmwiki. | Rewrite as part of v4. |
| CONFIGURATION.md | 740 | KEEP & UPDATE | (a) L275-276 Data Validation default and scope: see top finding 3; auto-enabled only when a dongle is configured (`cc/_config_flow/__init__.py:1914-1920`). (b) L270-272 "Sensor Update Interval 5-300 s": the real fields are Modbus 3-300, WiFi Dongle 5-300, HTTP/Cloud 60-600 (`cc/const/config_keys.py`, `options.py` `async_step_settings`). (c) L154-165, L227-236 setup labels do not exist; real ones are "Connect Cloud Account", "Skip — Local Only", "Direct battery bridge (RS485 / Modbus TCP)", "Modbus TCP (Manual Entry)", "WiFi Dongle (Manual Entry)", "USB Serial (RS485 adapter)", "Scan Network (Auto-Discover)" (`cc/strings.json`). Modbus form has only host, port and unit ID (`schemas.py:101-125`); dongle form requires both serials (`schemas.py:128-155`). (d) L241-256 reconfigure menu: "Detach Cloud" and "Add/Remove Local Device" are not labels; Change Grid Type and Add Cloud Credentials missing. (e) L29/L35/L219 call Quick Charge cloud-only, L318 says it works in all modes. (f) L694, 696, 699, 701, 709, 713 entity IDs absent from baseline; correct suffixes are `battery_power`, `yield`, `relative_soc`, `max_cell_temperature`, `select.smart_port_1_<serial>_mode`, `eps_battery_backup`. (g) L717-729 marks the DST switch unverified; baseline confirms `switch.station_<name>_daylight_saving_time`. (h) Undocumented controls: Off Grid Mode, AC Couple, Smart Load and Grid Always On switches; PV Input Mode select; AC Couple and Smart Load numbers; the two Clear Schedule buttons; schedule-active and Dongle Connectivity binary sensors. Correct: interval table, unit ID range, schedule families, 5 services. | Fix a-g now (they affect 3.6 users), h in v4. Generate entity-ID examples from baseline in a test so they cannot drift. |
| TROUBLESHOOTING.md | 352 | KEEP & UPDATE | L242-244 intervals: real defaults HTTP 120 s (60-600), dongle 30 s (5-300), Modbus/serial 5 s (3-300); battery details also come locally. L250-251 says Quick Charge needs internet, contradicting CONFIGURATION:318. Rest matches the code checked. Linked by `bug_report.yml:146`, AGENTS, README, INSTALL. | Fix the two FAQ answers. Keep the path and the "Sharing Diagnostics Publicly" heading. |
| DATA_MAPPING.md | 2756 | KEEP & UPDATE | Register tables verified by script: all input, GridBOSS and battery-offset rows match library address, name and scale. Wrong: dead mapping path (§1 L98-102, §6 L1404-1517, §10 L1883, §14 L2105-2112, §15.4 L2171-2196; the live path is `_map_device_properties`, `cc/coordinator_mixins.py:1379`, which applies no scaling). L2579-2580, 2593-2595 battery sign reversed (`cc/coordinator_local.py:2901-2911`; contradicts own L1754). L2228-2231 `consumption_power` omits battery (`lib/devices/inverters/_runtime_properties.py:739-772`). L2158 regs 46-47 key contradicts own L421. L712 AC charge power "W 0-15000" is kW 0-15, 10 off-grid (`limits.py:27-36`); L887-888 current 0-140 is 0-250 (`limits.py:76-77`); L713/L1126 SOC max 100 is 101 (`limits.py:99-100`); L711 lists a number entity for reg 65 that does not exist; L1908 "reg 4" is reg 98. L158 `battery_charge_power` has no sensor definition. L1623 "max 5 batteries" vs 4 register slots (`lib/registers/battery.py:40`; L1610 is right). L2729 validation default. L2735 spike limit 72 kWh is 108 or 1.5 x rated kW (`lib/validation.py`). §14 key counts: 43/12/23/89/83/32 are now 82/38/34/161/79/31. §13 counts date from v3.2.0-beta.32. L33 "55 schemas" is 64. L2046-2050, L2661-2668 describe an AC-couple PV option that is commented out in `options.py`. Stale line refs at the `switch.py` and `coordinator_mixins.py` citations. Cited by `cc/const/sensors/inverter.py:753`, `cc/coordinator_mappings.py:1345`, AGENTS, llmwiki, a test comment. | Generate the register tables from the library; delete §13/§14 counts and the dead-dict sections (and the dicts); fix the sign and limits now. |
| DEVELOPMENT.md | 108 | KEEP & UPDATE | Accurate: runners, validators, `prek.toml`, constraints files and snapshot paths exist. `tests/test_quality_runners.py:185` reads it. Unverified: the 3.14.2 patch floor. | No change needed beyond v4 wording. Do not delete or move without editing that test. |
| PLANT_API_DOCUMENTATION.md | 374 | CONSOLIDATE into docs/api/README.md | Pre-library design doc presented as API reference. L152 `eg4_inverter_api/client.py` does not exist; the methods shipped in `lib/endpoints/plants.py:93, 326, 382`, yet the implementation checklist is still open. Proposed number/select/binary_sensor station entities and the service `eg4_web_monitor.set_dst` (L284) never existed. L277 and others: `*.eg4_station_*` should be `*.station_<name>_*`. L61 "minutes" contradicts its own example. L289-322 is the broken DST automation. | Rescue the plant-edit form fields and the timezone/continent/region enum tables. Repoint AGENTS.md:26, docs/README, llmwiki repo-map, then delete. |
| BATTERY_CURRENT_CONTROL.md | 395 | CONSOLIDATE into CONFIGURATION.md | Range 0-250 A is right (`limits.py:76-77`). L334 `pv_power` is `pv_total_power`; L335 `load_power` is not created on a fresh 18kPV, so the template errors. Worked example has 13 kW leaving a 12 kW inverter. Omits that on off-grid models H101/H102 writes are cloud-only (`cc/number.py`, `_offgrid_cloud_only_reason`), so local-only XP owners get an error. Links the broken weather example. Linked from docs/README, llmwiki repo-map:137 and pylxpweb `docs/PARAMETER_REFERENCE.md:475`. Unverified: "resets to default (200A)". | Keep a short section with the off-grid limitation; repoint the three links. |

#### docs/analysis/

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| 2026-12-15-inverter-gaps.md | 98 | ARCHIVE/TOMBSTONE | Historical, accurate for its stated commits (3.5.2-beta.2, b18). The decision line ("Ship the consumer gate before adopting the decoder") is done: `is_supported_control_model` is at `cc/utils.py:450`, and the pin is 0.12.0. Cited code symbols that I checked still exist. Issue dispositions were not re-checked. **[wiki link]** ×2. | Add "implemented in 3.5.2" banner. Its unmet evidence requests are useful v4 input. |
| manual-model-selection-v1.md | 77 | KEEP & UPDATE | Accurate: record shape (`cc/model_selection.py:85-89, 217`), labels (`strings.json:466-501`), diagnostics key (`diagnostics.py:415`), test file. Linked from README:114. **[wiki link]** | Move user steps into CONFIGURATION.md, where the feature is not described. |

#### docs/api/

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| README.md | 503 | KEEP & UPDATE | Endpoint set (44) equals the library's; cache TTLs, retry and firmware-guard values match. Wrong: L385 `vBus1/2` ÷100 is ÷10 (`lib/constants/scaling.py:66-68`); L387 `maxChgCurr/maxDischgCurr` ÷100 is ÷10 (`scaling.py:74-85`); L388 MidBox RMS currents ÷100 are ÷10 (`lib/transports/data.py:2278`; baseline GridBOSS raw 32 gives 3.2 A). L389's "exception" therefore is not one. Names only the EG4 base URL. Unverified: 1E1515 re-confirmation status. | Fix the three rows. |
| openapi.yaml | 3617 | KEEP & UPDATE | 44 paths, 64 schemas; field sets match the library models except `MidboxRuntime.lost` missing and three extra `_12K…` fields on `InverterRuntime`. Same scale errors at L42, L2239, L2353, L2391, L2703. Cited by `cc/utils.py:1171` and `tests/test_last_event.py` (comments, not parsed) and by llmwiki. | Fix scales; derive descriptions from the library constants if possible. |
| PORTAL_ENDPOINTS.md | 441 | KEEP & UPDATE | Dated 2026-07-15 crawl. Counts are internally consistent. Says 41 endpoints map to the spec, which now has 44. The `·` symbol in the Live column has no legend. Portal content unverifiable from here. Linked by llmwiki. | Add legend and "snapshot" label. |

#### docs/audits/

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| 2026-08-02-register-race-performance-audit.md | 1408 | ARCHIVE/TOMBSTONE | Status is stale: L5-6 "no PRs merged", and L203-216, L1405 "DEP-01 through DEP-06 remain runtime gaps". pylxpweb #260-#263 are merged (`b5be6a6`, `34fe0cf`, `3681d07`, `d91b2ea`) and adopted from 0.9.39b7 (CHANGELOG:715); the integration side shipped in 3.5.1-beta.6 (CHANGELOG:717). I did not check every finding's fix individually. Most-cited doc in the wiki: **[wiki link]** ×20+ (registers.md, open-questions.md), one to an anchor. | Keep path and headings. Add an outcome banner; do not edit the findings. |
| 2026-10-13-gridboss-unused-mode-629.md | 119 | ARCHIVE/TOMBSTONE | Fix still in place (`cc/select.py:860-874`). "There is no GridBOSS per-port enable entity" is no longer true: `cc/binary_sensor.py:134` and `switch.smart_port_N_<serial>_smart_load_enable` in baseline. **[wiki link]** | Add a one-line note about the enable entities. |

#### docs/claude/

Session output, mostly Nov 2025. "Inbound: none" means nothing outside `docs/claude/` links to it.

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| CLAUDE_CODE_SUGGESTIONS.md | 882 | DELETE | Advice on one person's Claude setup (2025-11-18). Proposes edits to CLAUDE.md, which is now only an import of AGENTS.md. Inbound: none. | Nothing to rescue. |
| CODE_REVIEW_PYLXPWEB.md | 458 | DELETE | Reviews a cloud-only 2025 codebase: cites `coordinator.py:450-1651` and `config_flow.py:36-201`, now split into mixins and a shim. Lists imports and calls that moved. Privacy note above (L6). Inbound: none. | Nothing to rescue. |
| COMMAND_REFERENCE.md | 561 | DELETE | Documents commands (`/quality-check`, `/git:feature`, `/skill:qa-agent` and others) that live in a home directory. The repo's `.claude/commands/` has only three sprint files. Inbound: none. | Nothing to rescue. |
| DEVICE_OBJECTS_ANALYSIS.md | 390 | DELETE | "Device objects: EXPERIMENTAL", "raw API: recommended". The integration has used `Station`/device objects since 3.0. `eg4_{model}_{serial}` entity-ID pattern is wrong. Inbound: none. | Nothing to rescue. |
| DEVICE_OBJECTS_DESIGN_PRINCIPLES.md | 536 | DELETE | Titled "MUST FOLLOW": "NEVER use `client.api.*`… THERE ARE NO EXCEPTIONS". `cc/` has more than 30 `client.api.` calls, e.g. `parallel_firmware.py:53-106`. Quoted by llmwiki open-contradictions.md:95 (`resource:`, not a link). | Record the real rule (facade first, `client.api` where no facade) in ARCHITECTURE.md, close the contradiction entry, delete. |
| DEVICE_OBJECTS_REFACTOR_PLAN.md | 637 | DELETE | Plan completed in 3.0. L499-512 entity-ID patterns wrong. Mentioned in llmwiki/log.md:3094 as historical text. | Nothing to rescue. |
| DST_AUTOMATION_IMPLEMENTATION.md | 301 | DELETE | `eg4_inverter_api/client.py`, `const.py` and `samples/` do not exist; `eg4_station_` IDs wrong; broken DST automation at L118 and L143. | Nothing to rescue. |
| FINAL_VALIDATION_REPORT.md | 369 | DELETE | L148-155 claims `unique_id = {serial}_{data_type}_{sensor_key}` and "Zero entity ID changes"; the shapes are `{serial}_{sensor_key}` (AGENTS.md), and CHANGELOG 3.0.0 lists entity-ID changes as breaking. L320 cites REFACTORING_SUMMARY.md, which does not exist. llmwiki carries a stale-source warning about it in three pages (text and `resource:`, not links). | Delete together with the three wiki warnings. |
| GITHUB_ISSUES_TO_CREATE.md | 652 | DELETE | Header says "TO BE CREATED", footer says created (#8-#15). All eight requested methods exist (`lib/devices/inverters/base.py:2987, 3321, 3383, 3430, 3860, 4552, 4580, 4718`; `lib/devices/station.py:1226`). Issue state on GitHub not checked. | Nothing to rescue. |
| IMPLEMENTATION_SUMMARY.md | 107 | DELETE | Lists 2 station sensors; there are at least 6 plus API counters. Says GET for a POST endpoint (`openapi.yaml:115`). Broken DST automation L69, wrong ID L78. Link to `docs/DST_AUTOMATION_IMPLEMENTATION.md` is dead. | Nothing to rescue. |
| LIBRARY_MISSING_METHODS.md | 304 | DELETE | Checklist of methods to look for in pylxpweb 0.2.2; all now exist (see above). | Nothing to rescue. |
| MAINTAINABILITY_ASSESSMENT.md | 893 | DELETE | Describes v3.0.0-beta.7: 9,415 lines in 14 files and a 2,410-line `const.py`. Now about 56,000 lines in 72 files, `const/` is a package, and `DongleStatusMixin` is gone. Inbound: none (the wiki cites a different, missing file, see notes). | Nothing to rescue. |
| PHASE1_IMPLEMENTATION.md | 288 | DELETE | Changes to `~/.claude/` and to sections of CLAUDE.md that no longer exist. | Nothing to rescue. |
| PHASE2_IMPLEMENTATION.md | 670 | DELETE | Same; commands are not in the repo. | Nothing to rescue. |
| PHASE3_IMPLEMENTATION.md | 782 | DELETE | Same; subagent skills are not in the repo. Inbound: none. | Nothing to rescue. |
| PYLXPWEB_MISSING_ABSTRACTIONS.md | 377 | DELETE | Claims the library has no device abstractions or extraction (2025-11-19); `Station`, `BaseInverter`, `BatteryBank` and `MIDDevice` exist. Inbound: none. | Nothing to rescue. |
| PYLXPWEB_REFACTORING_ANALYSIS.md | 591 | DELETE | Feasibility study for adopting pylxpweb 0.1.0. Done. Inbound: none. | Nothing to rescue. |
| PYLXPWEB_REFACTOR_ANALYSIS.md | 959 | DELETE | Same subject for 0.2.2; describes the deleted `eg4_inverter_api/`. Inbound: none. | Nothing to rescue. |
| REFACTORING_BLOCKER.md | 289 | DELETE | "BLOCKED" on methods that exist and a branch that shipped. Inbound: none. | Nothing to rescue. |
| REFACTORING_STATUS.md | 227 | DELETE | "IN PROGRESS - Verification Phase" for a completed refactor. | Nothing to rescue. |
| RELEASE_v3.0.0.md | 304 | DELETE | Duplicates CHANGELOG:1683 with a different date (Jan 8 vs 2026-01-07). Says v3.1.0 is "in development"; lists three configurable brands while `cc/const/brand.py` defines only EG4 (L34). Includes a forum-post draft. Inbound: none. | Nothing unique; the entity-ID renames are in the CHANGELOG. |

Notes: some wiki and test references point at `docs/claude/` files that are not in the repo: `MODE_COMPARISON_REPORT.md`, `baseline-*.md` and `entity-comparison.md` (llmwiki open-contradictions.md:9, 70-76; `tests/test_mode_parity.py:6`), and `MAINTAINABILITY_FINDINGS.md` (llmwiki glossary.md:51, what-this-project-is.md:110). Claims graded from them have no checkable source. docs/README.md:37 links the `claude/` directory; remove that line if it goes.

#### docs/claude/plans/ and docs/plans/

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| claude/plans/2026-02-16-data-validation-fixes-design.md | 53 | DELETE | Shipped differently: bank count canary is `> 20`, not `> BATTERY_MAX_COUNT` (`lib/transports/data.py:1592`), and BATTERY_MAX_COUNT is 4, not "currently 5" (`lib/registers/battery.py:40`). Always-on monotonicity did ship (`lib/devices/base.py:787`). Inbound: none. | Nothing to rescue; the docstring holds the rationale. |
| claude/plans/2026-02-16-grid-type-fix-design.md | 82 | DELETE | Shipped: `NON_THREE_PHASE_SENSORS` (`cc/const/device_types.py:186`), mismatch detection gone. Inbound: none. | Nothing to rescue. |
| claude/plans/2026-02-16-grid-type-fix.md | 489 | DELETE | Step-by-step agent plan for the above, never marked done. Privacy note above. Inbound: none. | Nothing to rescue. |
| claude/plans/2026-02-22-cloud-emulator-design.md | 593 | CONSOLIDATE into llmwiki/40-hardware/dongle-emulation.md plus one protocol reference | "Design approved", but nothing was built: no `lib/cloud/`, no `CloudEmitter` in either repo. HA-side scope overlaps the newer wiki page; I did not compare every requirement. Frame formats, heartbeat bytes and write-whitelist reasoning are packet-capture-based and unique with the scratchpad file. Inbound: none outside plans. | Rescue protocol details and the write-safety rules. |
| claude/plans/2026-02-22-cloud-emulator-impl.md | 1683 | DELETE | "BLOCKED — awaiting traffic capture"; the design doc says the capture was done on 2026-02-24. Code listings for modules that do not exist. Links the design doc at a wrong path. Privacy note above. Inbound: none. | Nothing to rescue. |
| claude/plans/2026-02-22-pv-config-entities-design.md | 51 | DELETE | Shipped. `PVStartVoltageNumber` no longer exists (table-driven, `cc/number.py:3517`); `EG4PVInputModeSelect` now extends `EG4BaseSelect` (`cc/select.py:297`). Range 140-500 V is right (`limits.py:14-15`). Inbound: none. | Nothing to rescue. |
| claude/plans/2026-03-01-issue-triage-design.md | 71 | DELETE | Shipped, then changed: `claude.yml` and the `@claude` follow-up were removed (WORKFLOWS.md, "Removed workflows"). Inbound: none. | Nothing to rescue. |
| claude/plans/2026-05-31-issue-232-bms-status-design.md | 138 | DELETE | Shipped ("pending pylxpweb release" is stale). Says no `binary_sensor.py`; the platform exists now. Keys and register 95 bits are right (`cc/coordinator_mappings.py:1632-1635`) and DATA_MAPPING:1704 documents them. Inbound: none. | Rescue the two-inverter live confirmation of reg 95 = 0x03 into llmwiki registers.md if missing there. |
| plans/2026-06-08-battery-control-mode-soc-vs-voltage.md | 94 | DELETE | Shipped; still says "Pending: commit". Names changed: `CONF_CHARGE_CONTROL_MODE` (`cc/const/config_keys.py:30`), one `EG4VoltageNumber` table class (`cc/number.py:3545`) instead of five. The planned reconfigure-menu pickers do not exist; the options flow has them. Inbound: none. | Nothing to rescue; the decivolt handling is documented at `cc/number.py:443`. |

#### docs/production/

Dated release evidence for 3.5.1 and 3.5.2. None is read by tests or scripts.

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| acquisition-evidence-validation-2026-10-25.json, beta21-2026-10-23.json, candidate-deployment-2026-10-25.json, candidate-soak-progress-2026-10-25.json, candidate-soak-progress-2026-10-25-late.json, diagnostics-privacy-validation-2026-10-25.json, final-release-preparation-2026-10-23.json, hybrid-energy-fallback-validation-2026-10-28.json, pylxpweb-b14-publication-2026-10-25.json, release-preflight-2026-10-25.json (10 files) | 83, 167, 125, 93, 178, 45, 117, 72, 79, 224 | ARCHIVE/TOMBSTONE | Point-in-time records of 3.5.1-beta.21/b13/b14. Nothing in them claims to be current. Measured values are unverifiable from the repo. All are **[wiki link]** (final-release-readiness, diagnostics-repairs, release-process, log). | Leave in place, or move as one group with the wiki links. Stop adding evidence here in v4; attach it to the GitHub release. |
| daily-energy-provenance-observation-2026-11-11.json, diagnostics-privacy-production-check-2026-11-11.json, production-acceptance-observation-2026-11-11.json (3 files) | 538, 111, 3108 | DELETE | Same capture, for #666, #697 and #694. They recommend acceptance against beta.22; 3.5.1 final shipped 2026-12-09 (CHANGELOG:433). No inbound link except from one to another. | First copy `findings`, `interpretation` and `retained_gaps` into llmwiki final-release-readiness, which does not cite them. |
| final-release-acceptance-plan-2026-10-23.md | 158 | ARCHIVE/TOMBSTONE | Status stale: "candidate deployed… longer acceptance pending" for a release that shipped 2026-12-09. **[wiki link]** ×2. | Banner with the outcome. |
| inverter-preflight-2026-12-14.md | 122 | ARCHIVE/TOMBSTONE | Historical, and already notes the later Repairs flow. README anchor it links (`#updating-parallel-inverters`, README:56) exists. Vendor changelog content unverified. **[wiki link]**; also in CHANGELOG and inverter-gaps. | Keep: the 2727 to 2A2B change table matters for v4 schedule design. |

#### docs/reference/

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| FIRMWARE_BINARY_ANALYSIS.md | 247 | DELETE | Uncorrected duplicate. `diff` against `firmware/FIRMWARE_BINARY_ANALYSIS.md`: that copy has one extra 23-line corrections block after L6; all other lines are identical. So this copy still says "No standard ARM vector table", "87.3% different" and "canonical register map" (§4), all retracted there. Inbound: llmwiki repo-map (as a glob). | `firmware/` copy is canonical. Nothing to rescue. |
| FIRMWARE_OTA_PROTOCOL.md | 364 | DELETE | Byte-identical to `firmware/FIRMWARE_OTA_PROTOCOL.md`. Inbound: llmwiki dongle-emulation.md:20 (`resource:`, not link-checked). | Repoint that line, delete. |
| MODBUS_DOCS.md | 24 | CONSOLIDATE into SCALING_VALIDATION.md | Registers 81/82 ÷10 is right (`lib/registers/inverter_input.py:782-798`). Same table is already in SCALING_VALIDATION. Only unique item is the PDF URL (not fetched). Undated, written about one user's system. | Move the URL. |
| SCALING_VALIDATION.md | 134 | KEEP & UPDATE | L11, L76-78, L133 `transports/register_maps.py` does not exist; registers are in `lib/registers/*.py`. L90 "SCALE_1000: energy (kWh)": energy is ÷10 in the library tables. L87 `SCALE_1` is `SCALE_NONE`. L88 puts frequency under ÷10, L109 under ÷100 (right). L134 mapping is in `coordinator_mappings.py`, not `sensor.py`. The `create_transport("modbus", …)` example matches the current signature. | Fix paths; point to the library tables instead of restating scales. |

#### docs/reference/firmware/

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| FIRMWARE_ACQUISITION.md | 266 | KEEP & UPDATE | Canonical method doc. Script names, `--base 0x08005000` default and `CHUNK_HEADER_SIZE` match `scripts/`. L102 links `extracted/` and L101 names `captures/`, both gitignored and absent, so the link is dead. Portal endpoints and hashes unverified. Cited by many llmwiki pages (**[wiki link]**). | Mark local-only paths as such. |
| FIRMWARE_BINARY_ANALYSIS.md | 270 | KEEP & UPDATE | Canonical copy. The corrections banner contradicts the body, which was left unchanged (Memory Map, "87.3%", §4). | Apply the four corrections in the text, drop the banner. |
| FIRMWARE_OTA_PROTOCOL.md | 364 | KEEP & UPDATE | Canonical copy. L181-182 calls all 771 bytes "raw firmware binary data"; FIRMWARE_ACQUISITION §2 shows 1 prefix + 768 data + 2 checksum. L288 describes the `.bin` output as raw firmware; it is still framed. File inventory lists files not in the repo. | Correct the chunk layout and link ACQUISITION §2. |
| HYBRID_EPS_REGISTERS.md | 300 | KEEP & UPDATE | §5 L204 "Exposed today" and L222 "Suggested handling" are done: `HYBRID_EXCLUDED_SENSORS` (`cc/const/device_types.py:284`) removes both per-leg sensors. Cited at `device_types.py:283`. §8 inputs are gitignored. Firmware addresses unverified. **[wiki link]** | Mark §5 as shipped. |
| OFFGRID_EPS_REGISTERS.md | 284 | KEEP & UPDATE | Accurate where checkable: S/T voltages still in `THREE_PHASE_ONLY_SENSORS`. Firmware addresses unverified. **[wiki link]** | None. |
| OFFGRID_GENERATOR_REGISTERS.md | 364 | KEEP & UPDATE | Accurate where checkable: its conclusion is implemented as `OFFGRID_EXCLUDED_SENSORS`. Cited at `cc/const/device_types.py:241` and `tests/test_issue_544_offgrid_generator.py:5`. Firmware addresses unverified. **[wiki link]** | None. Path must stay or the code comment changes. |

#### docs/reference/firmware/re/ (canonical copy of the invalid tree)

`diff -rq` between the two trees: only `00_SUMMARY.md` differs. Its three differences are relative link paths, the "Duplicate tree" paragraph's wording, and one extra sentence in `firmware_re/` ("Two stacked errors…"). The other nine files are byte-identical (same md5). llmwiki links only into `firmware/re/`, so that copy is canonical.

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| 00_SUMMARY.md | 312 | ARCHIVE/TOMBSTONE | Banner is right about the OTA-derived files but overbroad. "Every file… produced from firmware images that still carried OTA framing" is false for `REGISTER_MAP_LIVE_PROBE.md` (pymodbus probe) and, by its own header, `LCD_DWIN_ANALYSIS.md` (separate LCD package). It names `live_register_dump.json` and `live_register_probe_full.json` as the valid evidence; neither is committed (gitignored), so the two .md maps are the only surviving copies. **[wiki link]** (firmware-re.md:34). | Keep as the single tombstone. Correct the scope sentence. |
| 01_register_map.md | 132 | DELETE | Hex dump of mis-framed code labelled as a register map. | None to rescue. |
| 02_config_metadata.md | 71 | DELETE | Interprets C28x code bytes as config fields, little-endian. | None to rescue. |
| 03_firmware_comparison.md | 110 | DELETE | Positional diff; the edit-aware figure is 96.9% similar (FIRMWARE_ACQUISITION §3). | None to rescue. |
| 04_dsp_structure_18kpv.md | 195 | DELETE | "LRETR: 0 occurrences"; correct byte order gives 112. | None to rescue. |
| 04_dsp_structure_flexboss.md | 206 | DELETE | Same error. | None to rescue. |
| 05_checksum_scheme.md | 1242 | DELETE | Table of checksums over mis-split blocks (769+2 instead of 1+768+2). Regenerable by script. | None to rescue. |
| LCD_DWIN_ANALYSIS.md | 1977 | ARCHIVE/TOMBSTONE | §4 cross-reference with pylxpweb is wrong today: calls reg 92 `grid_voltage_l1`; the library has `bms_status_7` at 92 (`lib/registers/inverter_input.py:865`). 34 of 99 rows are self-reported mismatches, so "VP address = Modbus register" (§8.6) is not established. LCD page and VP listings unverified. Inbound: generator script only. | Move out of the invalid tree, or keep with its own banner. Do not cite §4. |
| REGISTER_MAP_FROM_FIRMWARE.md | 787 | ARCHIVE/TOMBSTONE | Register names come from pylxpweb, not firmware (own text). But its live-dump value columns are real readings, and registers.md:295 uses H13 from it as evidence. **[wiki link]** | Move the live-value tables next to the live probe, then delete the rest. |
| REGISTER_MAP_LIVE_PROBE.md | 1162 | KEEP & UPDATE | Valid hardware evidence (2026-04-13, fAAB-2727) stored in an "invalid" directory. "Known in pylxpweb" counts (91 holding, 243 input) describe the library of that date. Serials are synthetic. **[wiki link]** (registers.md:22, 295). | Move to `docs/reference/` under a name that says live probe; label the counts as dated. |

#### docs/reference/firmware_re/ (duplicate)

Before deleting, change `scripts/firmware_re_analysis.py:26` (`OUT_DIR`) and the docstrings in `scripts/extract_firmware_registers.py:7` and `scripts/parse_dwin_lcd_firmware.py:14`, and drop the `.gitignore` whitelist lines. llmwiki mentions in firmware-re.md:33, repo-map:149 and superseded-claims.md:199-206 are text, not links, but need editing.

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| 00_SUMMARY.md | 313 | DELETE | Same tombstone with other link paths, see above. Same overbroad sentence. | None to rescue. |
| 01_register_map.md | 132 | DELETE | Byte-identical to `firmware/re/`. | None. |
| 02_config_metadata.md | 71 | DELETE | Byte-identical. | None. |
| 03_firmware_comparison.md | 110 | DELETE | Byte-identical. | None. |
| 04_dsp_structure_18kpv.md | 195 | DELETE | Byte-identical. | None. |
| 04_dsp_structure_flexboss.md | 206 | DELETE | Byte-identical. | None. |
| 05_checksum_scheme.md | 1242 | DELETE | Byte-identical. | None. |
| LCD_DWIN_ANALYSIS.md | 1977 | DELETE | Byte-identical. | None. |
| REGISTER_MAP_FROM_FIRMWARE.md | 787 | DELETE | Byte-identical. | None. |
| REGISTER_MAP_LIVE_PROBE.md | 1162 | DELETE | Byte-identical. | None. |

#### examples/

IDs compared with the baseline by exact suffix. An install that predates the naming changes may still have some `eg4_` IDs. Schema problems marked (HA rule) come from Home Assistant's documented syntax; I did not load the files into HA.

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| README.md | 252 | KEEP & UPDATE | L10-16 tree omits `battery_charge_control_weather.yaml`. L110 `battery_soc`, L156 `battery_backup`, L165 battery `state_of_charge` do not exist. L178 "Filter for `eg4_`" finds nothing on a new install. Says cell voltages are unavailable; the battery bridge exposes them. Inbound: none (docs/README links the directory). | Rewrite the ID section. |
| automations/battery_cell_balancing.yaml | 200 | KEEP & UPDATE | All 14 IDs valid, 101% limit valid (`limits.py:240`). L50-52 puts `choose:` inside `condition:`, which HA rejects (HA rule). | Move the `choose` to `action`. |
| automations/battery_charge_control_weather.yaml | 403 | KEEP & UPDATE | 30 references, 0 valid: `eg4_` prefix (L53), `pv_power` (L109) is `pv_total_power`, `soc` is `state_of_charge`. Linked from BATTERY_CURRENT_CONTROL. | Rewrite IDs. |
| automations/battery_management.yaml | 79 | KEEP & UPDATE | No valid IDs (L10 `battery_soc`, `battery_1_*`). L79 sends 3000 to a kW entity with max 15. | Rewrite; value 3. |
| automations/daylight_saving_time.yaml | 94 | DELETE | IDs valid. L15 and L27: see top finding 2. HA's time trigger skips the missing 02:00 and fires next on Monday. Redundant with the built-in DST sync. | If kept, fire at 03:00. Point README to the DST sync option. |
| automations/grid_export_clipping.yaml | 69 | KEEP & UPDATE | All 4 integration IDs valid. L7 `sensor.grid_power` is the author's own template, not explained. | Add a comment or the template. |
| automations/grid_management.yaml | 104 | KEEP & UPDATE | 16 references, 0 valid. `grid_charge` is `ac_charge_mode`, `feed_in_grid` is `grid_sell_back`, `daily_*` are `grid_import`, `grid_export`, `yield`, `consumption`. L68-69 `numeric_state` with no threshold (HA rule). Sign of `grid_power` is right. | Rewrite. |
| automations/load_management.yaml | 191 | KEEP & UPDATE | 0 valid. Smart load switches are `switch.smart_port_N_<serial>_smart_load_enable` (local and hybrid only in baseline). `weekly_load_consumption` and attributes `max_value` and `average` do not exist. Tells users to build an off-grid template although `binary_sensor.<inverter>_off_grid` exists. L131-133 bare `numeric_state`. | Rewrite. |
| automations/solar_optimization.yaml | 145 | KEEP & UPDATE | 0 valid: `pv_power` (L10), `battery_soc`, `daily_pv_generation`, `battery_low_soc_limit` (now `on_grid_soc_cut_off`). | Rewrite. |
| dashboards/battery_details.yaml | 204 | KEEP & UPDATE | 18 references use `sensor.flexboss21_battery_<sn>_01_*` (L33, L61); generated form is `sensor.battery_<sn>_01_*`, as its own header says. 11 others valid. | Fix the prefix. |
| dashboards/eg4_solar_monitor.yaml | 894 | KEEP & UPDATE | About 57 references with the wrong `18kpv_battery_` prefix; L142 `_status` is `_cloud_status` on new installs; about 50 valid. Contains one household's other devices (privacy list). | Strip the personal cards, fix IDs, or delete in favour of energy_overview. |
| dashboards/energy_overview.yaml | 161 | KEEP & UPDATE | Accurate: all 29 references valid. Comments use a different placeholder serial. | Use one placeholder. |

A test that checks example IDs against the baseline would have caught every row above.

#### scratchpad/

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| firmware/PACKET_STRUCTURE_ANALYSIS.md | 1193 | CONSOLIDATE into a new docs/reference/ cloud-protocol page | Dongle-to-cloud framing from dongle firmware v2.10 and two captures (2026-02-24). Tracked although `.gitignore:159` ignores the directory. Internally layered: earlier sections say "no heartbeat echo", §13 item 9 corrects it. "Implications for CloudEmitter" refers to a class never built. Protocol content unverified. Inbound: none. | Merge the §13 resolutions with the emulator design's protocol section, then delete. |

#### .beads/

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| README.md | 81 | KEEP & UPDATE | Generated boilerplate. L36 says issues are stored in `.beads/issues.jsonl`; that file is not tracked and has no git history. L27 `--status done` differs from the `closed` status AGENTS.md's workflow uses. | Replace with three lines on where the issue data really lives. |
| config.yaml | 62 | KEEP & UPDATE | All settings commented out; describes a SQLite/daemon version of bd. Local `bd` is 1.5.1, whose help lists Dolt settings. | Regenerate. |
| metadata.json | 4 | KEEP & UPDATE | Names `beads.db` and `issues.jsonl`; neither is in the repo. | Regenerate with config.yaml. |
| interactions.jsonl | 8 | DELETE | Eight status-change records from April and July 2026. Unverified whether bd reads it. | None to rescue. |
| .gitignore | 44 | KEEP & UPDATE | Accurate for the older layout; its closing note says issues.jsonl is tracked. | Regenerate. |

AGENTS.md makes `bd` mandatory, but a fresh clone contains no issue data. I did not run `bd` against the repo, to avoid changing state.

#### .claude/commands/

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| sprint-loop.md | 101 | KEEP & UPDATE | L45 runs `/triage`, not in the repo. L52 pours a `sprint` formula, not in the repo (no tracked formula files). Steps numbered 1, 2, 2, 3. | Commit the missing pieces or delete all three commands together. |
| sprint-plan.md | 136 | KEEP & UPDATE | L73 `config_flow/` is `_config_flow/` (AGENTS.md warns that `config_flow/` is not the package). L64 writes plans to `docs/plans/`. L134 `/triage` missing. | Fix path; choose one home for plans. |
| sprint.md | 121 | KEEP & UPDATE | L62 "3-reviewer gate" lists four. L27 formula missing. Quality gates omit the three tier validators AGENTS.md requires. L118-119 absolute home paths. | Point to AGENTS.md's gates; use a relative path. |

#### .github/

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| WORKFLOWS.md | 207 | KEEP & UPDATE | L12 "Push to `main` or `develop`": push runs on `develop` only (`quality-validation.yml:3-7`). Flow diagram says Bronze 10 jobs, now 11 (`bronze-requirements-resolve`), and omits Platinum (4 jobs plus summary). L204-205 list HA validation and HACS validation as future work; both exist (`home-assistant-validation.yml:20, 39`). L207 Dependabot: present for actions only (`.github/dependabot.yml`). Omits that `issue-triage.yml:61-66` runs Claude and needs `ANTHROPIC_API_KEY`, next to text saying AI is off CI. Correct: removed-workflow list, unused OAuth token claim, minimum/latest matrix. `tests/test_quality_runners.py:186` reads it. llmwiki repo-map names it; release-process.md's citations are to pylxpweb's file of the same name. | Fix these lines. Do not delete without editing that test. |
| workflows/README.md | 5 | DELETE | Says the directory "contains the consolidated quality validation workflow"; it has five workflows. Only a pointer. Inbound: none. | Nothing to rescue. |
| ISSUE_TEMPLATE/bug_report.yml | 170 | KEEP & UPDATE | Connection modes omit USB serial RS485 and the battery bridge. Models omit LXP-EU, LXP-LB-BR (both in README:153-154) and SNA PRO. L112 example `sensor.eg4_12000xp_…` is the old prefix; the L114 placeholder is valid. Form text about log checks matches `issue-log-validation.yml`. L146 depends on TROUBLESHOOTING.md. | Update the lists. |
| ISSUE_TEMPLATE/config.yml | 11 | KEEP & UPDATE | Two forum links match `issue-triage.yml`. Unverified: the Discord link is a channel URL, which normally needs membership. | Use an invite link. |
| ISSUE_TEMPLATE/feature_request.yml | 51 | KEEP & UPDATE | Model list has the same gaps. | Same lists as the bug form. |

#### Not verified

- Firmware addresses, hashes and protocol claims in `docs/reference/firmware/`, `LCD_DWIN_ANALYSIS.md` and the scratchpad file (images and captures are not in the repo), portal content in `PORTAL_ENDPOINTS.md`, vendor changelog text, and measured values in `docs/production/`.
- Home Assistant behaviour for the example YAML was read from HA's source (`util/dt.py`, for the 02:00 trigger) or its documented syntax, not run.
- GitHub state of any issue or PR, and external URLs.
- "resets to default (200A)" in BATTERY_CURRENT_CONTROL.md, and the 1E1515 note in the API README.
- For the long `docs/claude/` analyses, the 1408-line audit and the emulator implementation plan I read the headers, status sections and selected parts, then checked the claims cited above; I did not verify every code excerpt in them.

### 2.4 Integration: `llmwiki/` and root files

Scope: 47 files in `llmwiki/` (14,719 lines, 1.23 MB) plus root `README.md`, `INSTALL.md`, `AGENTS.md`, `CLAUDE.md`, `CHANGELOG.md`. Checked against eg4_web_monitor `6663874` (branch v4, 3.6.0-beta.3, pins `pylxpweb==0.12.0`), pylxpweb `e1de50c` (0.12.1) and GitHub on 2027-01-01. Paths are relative to `eg4_web_monitor/` unless they start with `pylxpweb/`; code paths without a directory are in `custom_components/eg4_web_monitor/`.

Legend: "pin" = `verified-against:` commit. "Anchor" = `file.py:123` citation. "Anchors wrong" = the cited line sits in a different symbol today than at the pin. `#893` = hardware report of 2027-01-01 from one EG4-15KXP/12000XP on ceaa-0709. `unverified` = I did not or could not check it.

#### Top findings

1. **The wiki's evidence rules are what blocks local writes in code.** `number.py:344-361` cites "the llmwiki keeper" and "the llmwiki ledger" as the reason to route every off-grid number write to the cloud, or to raise on a local-only install. `tests/test_offgrid_write_routing.py:20,557` pins it. Result in `control_families.py`: off-grid units are shown 24 numbers and 3 schedules, and none has a family-wide local write (only exception: H68 on the one unit of #766, `time.py`).
2. **The standard is not applied evenly.** The same file gives off-grid units seven local switches, three of them with no write on record in their own evidence text (`battery_backup`, `share_battery`, `forced_chg_en`). The block follows entity type, not evidence or risk.
3. **#893 already has the missing evidence, and the wiki's rules would still grade most of it as the weakest grade.** It covers 11 of the 24 blocked numbers, all 3 blocked schedules, the Smart Load switch and PV input mode. Its Tier A rows (Modbus write, LCD shows the value, restored) fall under `registers.md:478`, which grades exactly that `asserted-unverified` because "a front panel is neither" vendor control nor portal.
4. **No page is verified against 3.6.0 or pylxpweb 0.12.** All 38 pages with a pin are behind HEAD; 16 are still on `9f6d6e2` (2026-08-08, 265 commits back) and 15 on library `204b95d` (597 back). `_conventions.md:59` tells writers to use `9f6d6e2` by default.
5. **Line anchors are mostly wrong.** controls-and-writes 71 of 89, entities 69 of 84, auth-and-session 45 of 53, write-paths 36 of 48, data-flow 25 of 32. An agent that follows them reads the wrong code.
6. **AGENTS.md forces pushes** ("NEVER stop before pushing", "YOU must push", `:425-426`). That contradicts normal commit/push consent and read-only tasks.
7. **Writing one fact costs five steps** (`AGENTS.md:76-98`: owner, grade, pin, falsification grep, log entry). `log.md` is 3,394 lines, and still has no entry for 3.6.0-beta.2/beta.3, the 0.12.0 pin, #885 or #878.
8. **180 citations of 43 `memory/*.md` files that nobody outside one machine can open**, across 16 wiki pages and AGENTS.md. `_conventions.md:137` calls them durable. Beads IDs (`eg4-…`) have the same problem in firmware-re and dongle-emulation.
9. **All 12 contradictions are marked UNRESOLVED and the adjudication log is empty**, though code, issues or releases have since settled most of them. C10 is used to forbid availability changes (`entities-identity-availability.md:283-287`).
10. **User-facing errors:** README `:279-303` says the AC Couple switch is cloud-only and absent in local mode (false, `switch.py:970-992`), and `:15` links to a dashboard file that doesn't exist. INSTALL's manual steps don't match the layout of the release zip.
11. **Inventories miss the newest modules.** architecture.md, repo-map.md and AGENTS.md's source map do not list `control_families.py`, `battery_bus.py`, `battery_moves.py`, `clock_discipline.py`, `evidence.py` and about 20 others. `control_families.py` is the file that decides writes.
12. **Closed issues are cited as live blockers:** #558, #549, #570, #668, #691, #693, #694, #697, #702, pylxpweb #344, #345, #363, #396.

#### Root files

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `README.md` | 558 | KEEP & UPDATE | `:15` links `dashboards/eg4_solar_monitor.yaml`; the file is `examples/dashboards/eg4_solar_monitor.yaml`. `:279-303` says AC Couple is cloud-only and absent in local mode: true for the SOC numbers, false for the switch (`switch.py:770,970-992`, H179 b11; `control_families.py` `ac_couple` has local write for every family). `:449-454` omits `capture_evidence` (`services.yaml:128`). `:85-86` names only the EG4 portal; Luxpower is supported (`:21`). No mention of the direct RS485 battery bridge, sharing a model, clock offset, smart load or generator charge. `:9,:485` "Platinum" is self-declared (`manifest.json`; no `quality_scale.yaml`). Accurate: poll defaults, 12 languages, HA 2026.11.0. | Fix the above. **CI reads it:** `.github/workflows/quality-validation.yml:103-108,388-396,703-716` greps headings and `eg4_web_monitor.refresh_data`. |
| `INSTALL.md` | 83 | KEEP & UPDATE | `:8-9` lists only monitor.eg4electronics.com as cloud account, while `:45-47` lists Luxpower. Method 2 says to copy `custom_components/eg4_web_monitor` from the release: true for the source archive, false for `eg4_web_monitor.zip`, which `release.yml` builds from inside the component directory (files at zip root). Rest accurate. | Tell users to unzip the asset into `config/custom_components/eg4_web_monitor/`. |
| `AGENTS.md` | 427 | KEEP & UPDATE (rewrite, about 120 lines) | "Why this file is short" heads a 23 KB file; `:45-206` (162 lines) is wiki process. `:208-228` source map omits `control_families.py`, `endpoint_bus.py`, `battery_bus.py`, `battery_moves.py`, `battery_migration.py`, `control_discovery.py`, `clock_discipline.py`, `evidence.py`, `smart_port_*.py`. `:232-235` branch list omits `reconfigure_address` and `reconfigure_phase`. `:72` cites #558 as "a live local write": closed 2026-08-13. `:129` loophole "five times", `_conventions.md` says three; `:14` "39 defects", `llmwiki/README.md:45` says 38. `:292,:339` cite memory files outside the repo. `:365-396` describes a parent workspace that isn't in the repo. Accurate: mixin list and MRO (`coordinator.py:481-491`), config-flow shim, no `async_step_reconfigure_plant`, unique-ID shapes, test patch target, quality-gate commands. | Keep: source map, unique-ID rules, gates, coding conventions. Cut wiki process to about 10 lines. Delete Docker and Landing the Plane. Add the v4 write policy (§3.2, §3.3). `CLAUDE.md` imports it; code comments cite `CLAUDE.md` (`__init__.py:885`, `tests/test_offgrid_registers.py:735`, `tests/test_register_contract_harness.py:1338,1437`). |
| `CLAUDE.md` | 6 | KEEP & UPDATE (no change needed) | Accurate. | None. |
| `CHANGELOG.md` | 1747 | KEEP & UPDATE | Versions and dates match GitHub releases. 306 KB, 80 release headings. No inaccuracy found in the parts I read (head and headings); older entries `unverified`. Three wiki pages cite it by line number and all three now hit other text (`errors.md:84`, `schemas-and-scaling.md:130`, `endpoints.md:153`). | Keep 3.5.x and later here, move older sections to `docs/archive/`. Linked from README; release.yml does not read it. |

#### llmwiki root

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `llmwiki/README.md` | 431 | KEEP & UPDATE (rewrite) | `:247` describes an "Always-on controls" `entities.extend([...])` block with no family gate. It doesn't exist: `number.py:774` uses `control_shown(NUMBER_FAMILIES[key], …)`. `:331,:383` repeat it. `:332,:343-353` H117 on off-grid: no longer created there (`control_families.py` `start_charge_power_threshold` shown = grid-tied). `:402` #558 "tracked": closed. `:214-216` "nothing implements it": partly stale, `number.py:344-365` applies the ledger to numbers. `:326-334,:380-387` hand-kept tables duplicate registers.md. Pin d8e2027, 227 behind. | Replace nine grades plus four rungs with one short scale and the risk-based write policy. Drop the write-surface tables. |
| `llmwiki/_conventions.md` | 254 | KEEP & UPDATE | `:59` default pin `9f6d6e2` is the direct cause of stale pins. `:137` lists out-of-repo memory files as durable. `:238` asks for symbols, and allows line numbers only when pinned; about 700 anchors exist, many at pins that no longer match or can't be fetched. `:57,:101` want a `canonical-for` list; `open-questions.md:5`, `probing-playbook.md` and every 20-* and 50-* page use a scalar. | Pin to a release, ban line anchors, drop the memory rule. The required keys are enforced by `tests/test_llmwiki_okf.py`, so change both together. |
| `llmwiki/index.md` | 37 | KEEP & UPDATE | Accurate catalogue. | Follow page moves. Read by `tests/test_llmwiki_okf.py`. |
| `llmwiki/log.md` | 3394 | CONSOLIDATE (into git history and CHANGELOG) | 234 entries (187 ingest, 39 lint, 4 repin, 3 build, 1 query), newest 2026-12-31 (#853). No entry for 3.6.0-beta.2/beta.3, pylxpweb 0.12.0, #885 (a61ab7b edited diagnostics-repairs.md without one) or #878/#889 (dd97a7a). Ignores its own "Keep entries short". 11 entries of 2026-08-29/30 are review rounds of PR #600. I read the first 420 lines and all headings; older bodies `unverified`. | Cut to the last release cycle, then stop requiring entries. The file must stay or the test must change (`tests/test_llmwiki_okf.py:104`). Its links are checked too, so moving pages breaks old entries. |

#### 00-orientation

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `llmwiki/00-orientation/index.md` | 7 | KEEP & UPDATE | Accurate. | Follow page moves. Test reads it. |
| `llmwiki/00-orientation/what-this-project-is.md` | 118 | KEEP & UPDATE | `:110,:112` cite `docs/claude/MAINTAINABILITY_FINDINGS.md`: not in the tree or in history (only `MAINTAINABILITY_ASSESSMENT.md`). "Two physical routes" omits the direct RS485 battery bridge (`battery_bus.py`). Pin 9f6d6e2. Otherwise accurate. | Fix, re-pin. |
| `llmwiki/00-orientation/repo-map.md` | 173 | CONSOLIDATE (into architecture.md) | `:43` CI compiles a missing `const.py` (#549): closed 2026-08-13, CI compiles the tree. `:44` "fourteen" reconfigure steps: 17. `:56` "67" test files: 149 tracked `.py` files. `:58` "31" scripts: 32. Module tables omit `control_families.py`, `battery_bus.py`, `battery_moves.py`, `clock_discipline.py`, `evidence.py`, `smart_port_*.py`, `reported_settings.py`. `:90-101` omits `const/midbox.py`. No `docs/analysis`, `docs/production`, `docs/v4`. | One module inventory, generated or tested. Inbound links from 9 wiki files. |
| `llmwiki/00-orientation/glossary.md` | 89 | KEEP & UPDATE | `:51,:89` cite the same missing file. `:65` restates the ladder and is stricter than README (needs an independent physical effect); cites #558 as open. Pin 9f6d6e2/204b95d, anchors at `:62`. | Delete `:65`, keep the vocabulary. |

#### 10-integration

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `llmwiki/10-integration/index.md` | 11 | KEEP & UPDATE | Accurate. | Follow page moves. Test reads it. |
| `llmwiki/10-integration/architecture.md` | 391 | KEEP & UPDATE | "Canonical module inventory" omits about 22 modules, including `battery_bus.py`, `evidence.py`, `clock_discipline.py`, `parallel_firmware.py`, `reported_settings.py`, `model_selection.py`, `smart_port_devices.py`, `generator_charge.py`, `repairs.py`. `:276` `PLATFORMS_FIRST`/`PLATFORMS_REST`: now `SENSOR_PLATFORM`/`OTHER_PLATFORMS` (`__init__.py:115-116`). `:107` omits `capture_evidence`. `:141` omits `EG4ClearScheduleButton` (`button.py:488`). `:143` names 1 of 3 binary-sensor classes (`binary_sensor.py:134,201,248`). `:188` `coordinator.py:250-260` → `:481-491`. `:52,:65` omit entry type `battery_bus`. Correct: 8 mixins, 3-strike tolerance (`coordinator.py:1210`), all cited methods. | Update, absorb repo-map, drop `:58`. |
| `llmwiki/10-integration/config-flow.md` | 451 | KEEP & UPDATE | `:290-295` says the options flow has only `async_step_init`: `options.py` has 13 steps (battery_bus, options_menu, share_model, model_*, settings, control_mode_skipped…). §6.1 "Complete reconfigure step list" omits `reconfigure_phase` (`_config_flow/__init__.py:1271`) and `reconfigure_phase_type` (`:1290`). `:93-100` omits `battery.py`. `:411` omits the #878 `control_mode_skipped` confirmation. `:49` says pin 9f6d6e2, front matter c411499. Anchors `:86,:87,:118` off. Correct: mode derivation, unique-ID formats, VERSION 3, 60→90 s bump, battery bridge section. | Update; list steps by grep, not by hand. |
| `llmwiki/10-integration/controls-and-writes.md` | 796 | KEEP & UPDATE (rewrite to about a quarter) | 71 of 89 anchors wrong (e.g. router cited at `utils.py:185-270`, starts at `:144`; `QUICK_CHARGE_OPTIMISTIC_TTL` cited at `switch.py:448`, is at `:373`). `:95` body pins e146d91/ab87902, front matter 1a2c24e/c78ab7e. `:260` contradicts itself on a bit-level switch gate. `:761` Smart Load "has no pinned bit": #893 shows H179 b13 (1536→9728→1536) on ceaa-0709. Correct: seven locally writable off-grid switches; no family-wide local off-grid number or schedule. | Describe the router, `control_families.py` and the v4 policy; generate the per-control table. |
| `llmwiki/10-integration/data-flow-by-mode.md` | 500 | KEEP & UPDATE | `:448` `_compute_update_interval` doesn't exist (`_get_active_transport_intervals`, `coordinator.py:2003`). `:385` overlay tables at 446/483: now 667/704. 25 of 32 anchors wrong. `:400-407` won't say where whole-home consumption comes from, because of C4; the code decides it. Correct: HYBRID delegation, 60 s retry, link-down threshold 3, #738 open. | Update, move the #738/#765/#790 narratives to their issues. |
| `llmwiki/10-integration/data-semantics.md` | 1583 | KEEP & UPDATE (split) | Front matter `:98-103,:115-116,:150` and body: citations "licensed until it merges" for #771, #776, #777, #780, #783, #792, #801; all merged 2026-12-18 to 2026-12-25 and never re-pinned. Pin `0b7cbb6` isn't in repo history (squashed PR head). `:168` body pins differ from the front matter. `:987` pylxpweb #396 "separately tracked": closed 2026-12-12. `~:1222-1242` lifetime consumption "CONTESTED": code decides (GridBOSS CT for groups, balance per inverter, load-side counters for the 12000XP, #776). No word on 0.12.0's cloud bank refresh (#885). Correct: every symbol checked, battery rules (serial key, 6 h eviction, `@pos{N}`), canary 150/500/2000 A, `DELTA_FLOAT_TOLERANCE`. | Split into energy counters, batteries, absent values. Drop 60 lines of pin comments. |
| `llmwiki/10-integration/diagnostics-repairs.md` | 511 | KEEP & UPDATE | §4 lists 15 issue keys, `strings.json` has 24 (missing five `model_label_*`, three `parallel_firmware*`, `pv3_sensors_removed`). `:448` "Fifteen" exception keys: 19. `:111` #691 and `:229` #697 open: both closed. Pin `9ba73a8` isn't in history. Edited 2026-12-29 with stamp 2026-12-12. The #505 gap it names is closed: library commit 008b86c is in v0.11.0 and later. Correct: redaction keys, host allowlist, 15 min/6 h/24 h windows, `:386` text on #885. | Generate both key lists from `strings.json`. |
| `llmwiki/10-integration/entities-identity-availability.md` | 595 | KEEP & UPDATE | 69 of 84 anchors wrong, 5 unresolved. `:85-114` class tree omits `EG4SmartPortSensor`, `EG4RegistrySyncedEntity`, `EG4CloudSmartLoadEnable`, `EG4ScheduleActiveBinarySensor`, `EG4ClearScheduleButton`, generator-charge and smart-port-option entities. `:207` "22 `def available`": 34. `:374` waits for #571: merged 2026-08-13. `:44` HA 2025.11.2: minimum is 2026.11.0. `:47-49` garbled front-matter comment. Battery identity is **correct** (`:507,:552`, `utils.py:964,997`; direct bridge `:582-595`, `battery_bus.py`), but `:552` doesn't say the unique ID contains the inverter serial, so a battery moved to another inverter becomes a second device (#836, `battery_moves.py`). | Update; state the v4 battery identity decision here. |

#### 20-pylxpweb

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `llmwiki/20-pylxpweb/index.md` | 9 | KEEP & UPDATE | Accurate. | Shrink with the chapter. Test reads it. |
| `llmwiki/20-pylxpweb/api-surface.md` | 215 | CONSOLIDATE (into pylxpweb's own docs) | Factory signatures omit `register_observer` (`pylxpweb/src/pylxpweb/transports/factory.py:368-377,450-462,528-539`). 23 of 52 anchors wrong; pin 204b95d, 597 commits back. Constructor, namespaces, `ConnectionType` and default ports correct. | Keep a link and the version here. Inbound: `_conventions.md`. |
| `llmwiki/20-pylxpweb/models-and-scaling.md` | 106 | KEEP & UPDATE | Everything I checked is accurate: two `_missing_` enums (`models.py:1210,1225`), `CLOUD_WRITE_DIV10_REGISTERS` = {202,66,74,82,103} (`constants/registers.py:976`). 28 of 50 anchors wrong. Edited 2026-12-22 with stamp 2026-08-08. | Re-pin to 0.12.x; symbols instead of lines. |
| `llmwiki/20-pylxpweb/release-and-pinning.md` | 47 | CONSOLIDATE (into release-process.md) | Accurate, sends readers to `manifest.json`. Pin `c336cb5` isn't in history. | Merge. |
| `llmwiki/20-pylxpweb/transports.md` | 157 | KEEP & UPDATE | Says `BatteryModbusTransport.__init__` has no `unit_factory`: it does (`battery_modbus.py:183-196`, with `backend` and `topology_complete`). pylxpweb #363 closed 2026-12-18. Pin `af613d7` isn't in history. 18 of 57 anchors wrong. "#350 open" correct. | Update, delete the "Historical transport comparison". |
| `llmwiki/20-pylxpweb/write-paths.md` | 89 | CONSOLIDATE (into controls-and-writes.md, library part into pylxpweb docs) | `:26,:80` cite `http.py:423-494`; the file has 488 lines, the function is at `:413-488`. "Disputed mapping" row blocks nothing (`DISPUTED_WRITE_BLOCKED_PARAMS = frozenset()`, `constants/registers.py:867`). Omits `check_parameters_fit`/`WrongDeviceKindError` (`http.py:444`). 36 of 48 anchors wrong. | One write-path description. |

#### 30-portal-api

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `llmwiki/30-portal-api/index.md` | 8 | KEEP & UPDATE | Accurate. | Test reads it. |
| `llmwiki/30-portal-api/auth-and-session.md` | 140 | KEEP & UPDATE | Checked content accurate; 45 of 53 anchors wrong. Omits that the client raises on a cross-origin redirect (`client.py:101-148`). About a third is a generic credential-incident procedure. | Re-pin, cut the generic part. |
| `llmwiki/30-portal-api/endpoints.md` | 163 | KEEP & UPDATE | 44 paths and 64 schemas match code. `:44` `PlantsEndpoints` → `PlantEndpoints`. `:159,:163` cite `pylxpweb/samples/*.json`: not in the repo (only three files in `tests/samples/`). `:153` `CHANGELOG.md:556` is now a blank line. | Fix. Overlaps `docs/api/` (OpenAPI), which AGENTS names as the source; choose one. |
| `llmwiki/30-portal-api/errors.md` | 153 | KEEP & UPDATE | `apiBlocked` now raises the subclass `LuxpowerAPIBlockedError`; page names only the parent. Hierarchy omits `LuxpowerAPIBlockedError`, `LuxpowerSessionClosedError`, `WrongDeviceKindError`. `:84` `CHANGELOG.md:166` now points at another fix. Edited 2026-12-09 with stamp 2026-08-08. Correct: transient fragments, 3 retries, 1/60 s backoff, TTLs, no 429 handling. | Update, cut `:82-88`. |
| `llmwiki/30-portal-api/schemas-and-scaling.md` | 222 | KEEP & UPDATE | "Captured proof" values cite `samples/energy.json`, not in the repo; the committed sample has zeros there, so the proof isn't reproducible. `:130` `CHANGELOG.md:30` is now a release heading. Cites `ReadParametersResponse`; the class is `ParameterReadResponse` (`models.py:1047`). Its list of wrong library docstrings is still right (`endpoints/devices.py:206,225,235-236,266,301`). | Fix the five docstrings in pylxpweb, then delete those rows. |

#### 40-hardware

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `llmwiki/40-hardware/index.md` | 10 | KEEP & UPDATE | Accurate. | Test reads it. |
| `llmwiki/40-hardware/registers.md` | 734 | KEEP & UPDATE (generate from one machine-readable map) | **Counts accurate:** 461 rows, 45 proven, 280 portal, 134 lineage, 2 inferred. `:348` "no family gate": stale (`control_families.py`). `:374,:388` #558 tracked: closed; `:388` links `switch.py#L799/#L959`, now `:810/:970`. `:389` b12-b14 "unknown", `:368,:375` H110 b7/b15 without a toggle, `:313` H99, `:315` H101/H102, `:491-496` H69-H73 "only read", `:598-599` H176/H177, `:657` "No XP was tested live": all overtaken by #893 for ceaa-0709. `:727` two H168 scales: fixed (eedd5b6). #760's 2026-12-23 dumps not ingested. `FIRMWARE.md` links point at pylxpweb PR #454, still a draft. 65 lines of pin comments. | Import #893 and #760. Each register needs family, unit, scale, source and a write decision. **Tests read it:** `tests/test_llmwiki_register_accounting.py`, `tests/test_llmwiki_okf.py`; comments in `number.py:344,364,413` and `const/modbus.py:184` cite it. |
| `llmwiki/40-hardware/open-questions.md` | 117 | KEEP & UPDATE | See the open-questions table. `:79` "Keep #668 open": closed 2026-12-14. `:82-117` "#760" steps 2-4 were supplied 2026-12-23. `canonical-for` is a scalar. | Rewrite as one table, take over what is left of the contradictions. |
| `llmwiki/40-hardware/gridboss.md` | 175 | KEEP & UPDATE | Code claims on #705 hold (generator registers are read-only, no writer). Two `FIRMWARE.md` links go to draft PR #454. Still has a "not yet a merged pin" note for #639. About half is UART4 board detail (firmware facts `unverified`). | Move board detail to firmware-re.md, soften `:175`. |
| `llmwiki/40-hardware/firmware-re.md` | 227 | KEEP & UPDATE | Known-good table links draft PR #454. Evidence sits in beads IDs; tracked `.beads/` holds only config. Edited 2026-12-22 with stamp 2026-08-13. Firmware statements themselves `unverified`. | Merge the FIRMWARE.md PRs first, then cite the merged file. |
| `llmwiki/40-hardware/probing-playbook.md` | 143 | KEEP & UPDATE (rewrite) | `:17,:25` "untested-as-written", "never" executed. It asks for authorizer, probe lead, rollback owner and a tested restore trap (`:37-50`), while owners did #893, #766 and #760 without it. No procedure for a reporter. | Replace with the one-page owner procedure of #893: baseline dump, one change, LCD or portal check, restore. |
| `llmwiki/40-hardware/dongle-emulation.md` | 537 | ARCHIVE/TOMBSTONE | Specification for a feature with no code in either repo. §11 assigns work to named AI models. Evidence only in beads `eg4-asjv`. Nothing in it describes shipped behaviour. | Move to `docs/archive/` or an issue. Inbound: chapter index, log.md. Update the index or the test fails. |

#### 50-operations

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `llmwiki/50-operations/index.md` | 8 | KEEP & UPDATE | Accurate. | Test reads it. |
| `llmwiki/50-operations/dev-environment.md` | 285 | CONSOLIDATE (setup into AGENTS.md or a contributing guide; drop the rest) | Mostly the maintainer's private parent workspace: docker-compose, `eg4-switch-mode.sh` and `compare_ha_vs_cloud.py` are not in the repo. `tests/requirements-test.txt:20-21` → `:29-30`. `:246` cites `HYBRID_EPS_REGISTERS.md:303-304`; the file has 300 lines. Python 3.13 container path is probably stale with HA 2026.11 (`unverified`). uv setup accurate. | Keep the uv setup only. Inbound: probing-playbook, repo-map. |
| `llmwiki/50-operations/issue-pipeline.md` | 172 | KEEP & UPDATE | "eight files under `.github/workflows/`": five workflows plus a README. Templates, log validation, triage and CODEOWNERS accurate. Already records that AGENTS.md's push rule conflicts with consent. Pin 9f6d6e2. | Fix the count, drop the push conflict once AGENTS.md is fixed. |
| `llmwiki/50-operations/quality-gates.md` | 264 | KEEP & UPDATE | Lists `.github/workflows/claude.yml`: removed in f642dce (#543). Names `tests/test_plant_api.py`, `tests/test_api_client.py`, `tests/test_coordinator_platinum.py`: none exist (the workflow names them too, `quality-validation.yml:773,990-1006`). Requirements lines 20-21 → 29-30. Matrix, triggers and pins 0.15.5/2.3.0 accurate. | Fix page and workflow together. |
| `llmwiki/50-operations/release-process.md` | 99 | KEEP & UPDATE | Matches `release.yml`. Front matter says `last-executed: never`, yet v3.5.2 and 3.6.0-beta.1 to beta.3 shipped. Pin `c336cb5` isn't in history. | Set the real date, absorb release-and-pinning.md. |

#### 60-history

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `llmwiki/60-history/index.md` | 13 | KEEP & UPDATE | Accurate. | Remove archived pages. Test reads it. |
| `llmwiki/60-history/bug-postmortems.md` | 153 | KEEP & UPDATE | The 16 cited symbols and tests I checked exist, or are absent where the page says so. `:93` #471/#472 row: "#558 tracks the identical mechanism" and "#472 asks for the lockstep toggle": both closed, and #893 now gives that toggle for H179 b11 on ceaa-0709 (1536→3584→1536). 46 uses of `asserted-unverified`, on fixed and tested bugs, so the grade tells the reader nothing. Nothing after #629: no #724, #738, #739, #745, #767, #836 or #885. Pin 9f6d6e2. | Drop the grade column, add the later incidents, one line each. |
| `llmwiki/60-history/open-contradictions.md` | 284 | CONSOLIDATE (live items into open-questions.md, decisions into ADRs) | See the contradictions table. `:184` #570 pending: closed 2026-08-30. Adjudication log `:280-284` is empty. Pin e9853eb, 232 behind. | Close C1-C4, C6-C11; move C5, C12 and the rest of C7. Linked from 16 wiki files and AGENTS.md. |
| `llmwiki/60-history/superseded-claims.md` | 279 | KEEP & UPDATE | `:142-143` "a sibling module still tags the wrong bit as `# verified`": stale, the table has bit 10 (`pylxpweb/src/pylxpweb/registers/inverter_holding.py:996-1006`). Repetition of S1-S7: see below. Pin 9f6d6e2. | Fix S3, shorten to one table. |
| `llmwiki/60-history/final-release-readiness-2026-10-23.md` | 370 | ARCHIVE/TOMBSTONE | "Hold final publication": v3.5.2 is out and 3.6.0-beta.3 is current. Closed since: #668, #693, #694, #697, #702, pylxpweb #344, #345, #363, #396. Still open: #619, #666, pylxpweb #189, #350, #384. Pin not in history. | Move out. Fix links in data-semantics.md `:1010` and diagnostics-repairs.md `:112,:228`, and the index. |
| `llmwiki/60-history/inverter-preflight-2026-12-14.md` | 39 | ARCHIVE/TOMBSTONE | Accurate for its date and says so. The refusal it describes has been overtaken: the integration now has a confirmed parallel update (`parallel_firmware.py`, #762). Duplicates `docs/production/inverter-preflight-2026-12-14.md`. | Keep the docs record, drop this copy. Linked from the chapter index. |
| `llmwiki/60-history/maintenance-2026-10-22.md` | 74 | ARCHIVE/TOMBSTONE | Dated snapshot. "Keep #344, #345, #363 open": all closed in December 2026. #350 still open. Upstream PyPI versions of today `unverified`. | Move out, fix the link at transports.md `:55`. |
| `llmwiki/60-history/production-beta21-2026-10-23.md` | 86 | ARCHIVE/TOMBSTONE | Accurate for beta.21. Blocking metadata read is fixed (`diagnostics.py:373` uses the executor). #658 and #659 still open. Describes one household's equipment, without identifiers. | Move out, fix diagnostics-repairs.md `:110`. |

Counts: KEEP & UPDATE 40, CONSOLIDATE 7, ARCHIVE/TOMBSTONE 5, DELETE 0 (52 files: 47 wiki, 5 root). No wiki page can simply be deleted: `tests/test_llmwiki_okf.py` checks the chapter index and every relative link, including those in `log.md`.

#### Contradictions C1-C12 (`llmwiki/60-history/open-contradictions.md`, all recorded UNRESOLVED)

| # | What it says | Actual status | Evidence | What v4 should do |
|---|---|---|---|---|
| C1 | Two unique-ID formats documented | Settled | Code uses `{serial}_{key}`; the old form survives only in `docs/claude/FINAL_VALIDATION_REPORT.md:148,152`, without a warning | Delete that file, close |
| C2 | Entity counts differ between reports | Moot | The cited reports aren't in the repo; the rest are memory files | Close; take counts from the snapshot tests |
| C3 | "Never call `client.api.*`" against code that does | Decided by code | About 30 direct `client.api.*` calls; the rule is in `docs/claude/DEVICE_OBJECTS_DESIGN_PRINCIPLES.md` | Retire that document, choose one write path for v4 |
| C4 | Source of whole-home consumption | Decided by code | Both quotes come from a memory file. CT for groups, balance per inverter, load-side counters for 12000XP (#776) | State the rule in data-semantics.md, close |
| C5 | Meaning of H110 b8 | Still unknown, harmless | Placeholder, not writable (`pylxpweb/src/pylxpweb/constants/registers.py:792-794`); not in #893 | Move to open questions |
| C6 | H161 inert or live | Answered: depends on family | Inert on 18kPV and FlexBOSS21 (#570); used in CEAA/CCAA firmware; live through the portal on the SNA PRO-EU (#760) | Resolve; store per family |
| C7 | Local H161 write on off-grid | Contradiction gone, fact open | No local route since #569/#600 (`control_families.py` `ac_charge_end_battery_soc`). #893 lists H160/H161 as not tested | Close; ask the #893 reporter for H160/H161 |
| C8 | Number of PV strings per model | Mostly resolved | `_features.py` `DEVICE_TYPE_CODE_PV_STRING_COUNT`, `POWER_RATING_PV_STRING_COUNT`; `utils.py:736`; LXP-LB-BR = 2 (#853). Fallback of 3 for 6000XP and some LXP | Close; list the unknown models as open questions |
| C9 | Line numbers disagree | Confirmed across the wiki | See Top finding 5 | Ban anchors, close |
| C10 | When is a control available after a link loss | Code has one behaviour; the quoted counter-claim isn't in `docs/audits/` | `base_entity.py:763-765`, batteries `:851-864`, bank `:926-947` | One ADR, close; remove the "needs C10 adjudication" block |
| C11 | Off-grid Forced Discharge widget | Resolved | #317 closed 2026-07-04; row excludes off-grid | Close |
| C12 | Number of clients a dongle accepts | Open, low stakes | `dongle.py:589` "single client slot"; firmware reading says 2 | Move to open questions |

#### Open questions (`llmwiki/40-hardware/open-questions.md`)

| Question | Status now | Evidence |
|---|---|---|
| OTA image checksum | Open | No new evidence found |
| Firmware images for 6000XP (C28x) and 12kPV | Open | No new evidence found |
| H110 b14 (Green/Off-grid) on XP | **Answered for 12000XP ceaa-0709**, open for 6000XP | #893: 128→16512→128 |
| H110 unknown bits | **Partly answered:** b0 PV Grid Off, b7 buzzer, b15 ECO; b3 Battery Shared only inferred. b5, b6, b8, b9, b11-b13 open | #893 |
| H179 unknown bits | **Partly answered:** b11 AC Couple, b12 PV Arc, b13 Smart Load, b14 RSD (inverted), b15 Grid Always On. b0-b2, b4-b6, b8 open | #893 |
| H233 on off-grid | Open | #893: not tested |
| H66 percent or kW on off-grid | Open | #817 open |
| H20 PV input mode | **Answered for 12000XP** (0, 3, 4). LXP-LB-BR high byte 0x02 and 6000XP open | #893 |
| Off-grid generator power source | Open | I123 is a counter there (#544) |
| I124-I126, I153 | Open | No new evidence found |
| I210 | Open | #824 open |
| GridBOSS smart-port threshold effect | Open | #670 open |
| GridBOSS UART4 | Open | Firmware only |
| GridBOSS generator remote start | Open | #705 open; request name unknown |
| Secondary: GridBOSS load base, I21/I22/I131, generator energy, I60-I63 names, I69-I70 reset | Open | #658 open |
| #668 LXP AC-charge stop evidence (`:78-80`) | **Section obsolete** | #668 closed 2026-12-14 |
| #760 SNA PRO-EU checklist (`:82-117`) | **Largely supplied** for CHAA-0606 | #760 comment of 2026-12-23; H168 scale conflict fixed. Control decision still open |

#### #893 against the controls that are blocked today

| Control (off-grid, no local write in `control_families.py`) | #893 |
|---|---|
| `battery_charge_current` H101, `battery_discharge_current` H102, `system_charge_soc_limit` H227, `system_charge_volt_limit` H228, `off_grid_cutoff_voltage` H100, `on_grid_cutoff_voltage` H169, `ac_charge_start_voltage` H158, `ac_charge_end_voltage` H159, `smart_load_start_volt` H213, `smart_load_end_volt` H214, `smart_load_start_pv_power` H217 | Written over Modbus, seen on the LCD, restored |
| Schedules `ac_charge` H68-H73, `ac_first` H152-H157 | Same |
| Schedule `gen_charge` H256-H259, switch `smart_load` H179 b13, select `pv_input_mode` H20 | Changed on the LCD, found in the dump, restored over Modbus |
| `ac_charge_start_battery_soc` H160, `ac_charge_end_battery_soc` H161, `ac_charge_power` H66, `on_grid_soc_cutoff` H105, `quick_charge` H233/H234 | Listed as not tested |
| `off_grid_soc_cutoff` H125, `pv_charge_power` H74, `pv_start_voltage` H22, `stop_discharge_voltage` H202, AC Couple and Smart Load SOC numbers | Not mentioned |

Limits: one unit, one firmware, the owner's own report. EPS voltage/frequency reject values that aren't LCD options, and every write to H112 restarts the inverter; those two deserve a real guard.

#### Superseded claims S1-S7: still repeated?

| Claim | Repeated in llmwiki, README or AGENTS.md? |
|---|---|
| S1 unique-ID format | No. Only in `docs/claude/FINAL_VALIDATION_REPORT.md:148,152` |
| S2 green mode on b8 | No. All mentions (`llmwiki/README.md:338`, `registers.md:369,541`) call it refuted |
| S3 take load together on b5 | No. `registers.md:366,542` call it refuted |
| S4 `docs/reference/firmware/re/` artefacts ("do not cite them") | **Yes, still used as a source:** `registers.md:22-23` and the H12-H14 row `:295` cite two of these files for raw words. `firmware-re.md:35` allows only the live-probe JSON files |
| S5 `# verified` comments | No repetition found |
| S6 fifth battery slot | No. `registers.md:532` and `data-semantics.md:1296` call it refuted |
| S7 `maxChgCurr` | No. `data-semantics.md:708` and `schemas-and-scaling.md:56` have the right scale |

#### Does the wiki follow its own conventions?

| Rule | Finding |
|---|---|
| Pin matches what was checked | 38 of 38 pages are behind HEAD. Pins in four pages' current front matter aren't in repo history (`0b7cbb6`, `9ba73a8`, `c336cb5`, `af613d7`; `c336cb5` in three pages), so `git show <pin>:<path>` (`AGENTS.md:138`) fails in a clone |
| `last-verified` moves with a check | 8 pages have a recent date but kept the August pin (`9f6d6e2`): what-this-project-is, repo-map, architecture, data-flow-by-mode, open-questions, dev-environment, quality-gates, bug-postmortems. 10 pages were edited in December without a new date (`_conventions.md:60` allows that, `AGENTS.md:85-86` asks for a refresh): README, controls-and-writes, diagnostics-repairs, entities, models-and-scaling, write-paths, errors, firmware-re, gridboss, open-questions |
| Durable sources only | 180 citations of 43 `memory/*.md` names; most in data-semantics (38), registers (26), open-contradictions (18), glossary (16), data-flow (14) |
| Symbols, not lines | About 700 line anchors |
| No status in knowledge pages | Broken by issue states in registers, glossary, README, open-questions and data-semantics |
| One fact, one owner | The write-gating rule is stated in README, glossary, controls-and-writes, data-semantics, registers, probing-playbook, errors and AGENTS.md |
| A log entry per change | Missing for the last two releases (see log.md) |
| OKF test passes | `unverified`: pytest wasn't available in my environment |

#### Privacy

No real serial, e-mail, IP, MAC address or home path in the 52 files (pattern scan; values that matched are GitHub comment IDs, synthetic examples or a zero placeholder). Serial-shaped examples at `AGENTS.md:270-271,300-301` and `endpoints.md:155` are synthetic. Public GitHub usernames of reporters appear in several pages. The body of issue #893 itself contains a real serial under "Unit fingerprint": mask it when importing the data.

### 2.5 Instruction text that causes over-guarding

Where a suggested wording or the danger list here differs from §3.2, §3.2 applies.

| File:line | Quote | Effect | Suggested v4 wording |
|---|---|---|---|
| `llmwiki/README.md:209-212` | "a bit at rung 3 or 4 **must be kept** write-inaccessible — no entity, no named-write path, no placeholder key reachable by a write helper. Gating is the only mitigation" | The main source of refusals; applied to every register regardless of what it does | "If a vendor document, the portal or an owner's test gives the register's meaning and unit for a family, ship the write for that family. Block only the registers on the danger list." |
| `llmwiki/README.md:163-169` | "Readback proves storage and transport only… It is never `hardware-proven` — nothing physical was observed." | A successful write, readback and restore counts for nothing | "Write, readback and restore is enough for settings that can be undone. Ask for a visible effect only on the danger list." |
| `llmwiki/README.md:355-358` | "A register's absence from this table is not a clearance." | Unlisted means forbidden | "A register not on the danger list may be written within its documented range." |
| `llmwiki/README.md:362-363` | "Assume it is incomplete now." | Agents re-audit everything before any change | Delete; the register map is generated |
| `llmwiki/README.md:392-393` | "Including them would make essentially the entire control surface a violation" | The wiki admits the rule doesn't fit the product | Delete with the ladder |
| `llmwiki/README.md:157` | "the bit **must be kept** write-inaccessible" (refuted bits) | Reasonable for a refuted meaning | Keep, for refuted bits only |
| `llmwiki/10-integration/controls-and-writes.md:119-125` | "does not tell you how many write mechanisms exist… Do not answer from this page's tables." | The write page refuses to answer questions on writes | "Controls are declared in `control_families.py`; all writes go through one router." |
| `llmwiki/10-integration/controls-and-writes.md:760` | "**A guessed register bit is worse than no local write.**… **Gating is the only mitigation**" | Documented or tested bits are treated as guesses | "Don't write a bit whose meaning nobody has documented. A documented or owner-tested bit isn't a guess." |
| `llmwiki/10-integration/controls-and-writes.md:781-782` | "Don't change the control before #817 has an answer from an owner." | Work waits on an issue with no date | "Unit unknown: show the raw value, name the issue, take the best documented unit." |
| `llmwiki/10-integration/data-semantics.md:1462` | "no local write ships on a bit mapping weaker than toggle-proven without a gate" | Review checklist that blocks every new control | "A new control names its source, its range and its families." |
| `llmwiki/10-integration/entities-identity-availability.md:285-287` | "it needs the C10 adjudication first, not a local judgement call" | Blocks availability fixes on an entry nobody works on | "Controls stay available during a link loss (ADR-n)." |
| `llmwiki/10-integration/architecture.md:58` | "the set of write shapes is not enumerable from this page. Do not reason about write routing from here" | Warning instead of information | Link the router and the table |
| `llmwiki/40-hardware/registers.md:478` | "`hardware-toggle-proven` does not apply, because the action was a Modbus write… a front panel is neither" | A write the owner saw on the inverter's own display gets the lowest grade | "A value written over Modbus and shown on the LCD proves address, unit and write." |
| `llmwiki/40-hardware/registers.md:492,496` | "the neighbouring-register inference that the ladder never lets write"; "per register, per unit" | H69-H73 stayed locked after H68 was proven; #893 had to test each one | "One proven member of a documented block opens the block for the family." |
| `llmwiki/40-hardware/registers.md:374,388` | "**do not treat this as a safe local write**" | Said of switches that ship and work (#352, #472); invites removal | State the source and the tested units |
| `llmwiki/40-hardware/registers.md:656` | "Do not build a write on it." | Fair: meaning of the H20 high byte is unknown | Keep, as a data note |
| `llmwiki/40-hardware/registers.md:617` | "**Never offer a reboot bit.**" | Fair: bit differs between families | Keep, on the danger list |
| `llmwiki/40-hardware/open-questions.md:90-91,106-107` | "must meet rung 1… on this exact firmware before it ships"; "Evidence from CHAA-0606 does not transfer to other firmware" | Each firmware update resets all evidence | "Evidence holds for the family until someone reports a difference." |
| `llmwiki/40-hardware/open-questions.md:103-105` | "Show that the setting changed behavior… Storage alone proves nothing" | Owners must run load tests for a limit value | Danger list only |
| `llmwiki/40-hardware/open-questions.md:80,116` | "No new live test is authorized by this evidence checklist." | A wiki page acting as an approval body | Delete. Owners decide about their own systems |
| `llmwiki/40-hardware/probing-playbook.md:29` | "An ACK, readback, or stored delta never unlocks a named local write path." | Same rule, third copy | Delete |
| `llmwiki/40-hardware/probing-playbook.md:106,127` | "Writes are not a discovery shortcut."; "a semantically unproven bit must be inaccessible to named writes" | Same rule, fourth copy | One sentence that links the policy |
| `llmwiki/40-hardware/gridboss.md:175` | "No integration path may write H225… cloud-only, disabled by default and confirmation-gated… with no optimistic state" | Starting a generator is a real hazard, but the text also bans a tested write | "Generator start is on the danger list: opt-in, with confirmation, after one owner test." |
| `llmwiki/00-orientation/glossary.md:65` | "All four are required… An unproven bit **must** then be treated as write-inaccessible" | Stricter copy of the ladder | Delete |
| `llmwiki/30-portal-api/errors.md:86` | "A name-to-register or bit mapping requires an independent delta test against the intended behavior" | Write policy on an error-handling page | Delete |
| `AGENTS.md:127-129` | "Never coin a grade, weaken one locally, or carve out an exception: that loophole regrew five times" | Agents may not use judgement even when evidence is good | "Use judgement. Say what the source is." |
| `AGENTS.md:134-136` | "Never grade `hardware-proven` from source code, a README, or a `# verified` comment." | Fair for evidence, but used to dismiss vendor tables | "Vendor documents and working third-party integrations count as sources." |
| `AGENTS.md:154-157` | "**A readback proves storage and transport, never semantics.**… (#476, #558)" | In the context of every agent session; one wrong bit became the rule for all registers | "Check new bit mappings against a vendor source or an owner toggle once (#476)." |
| `AGENTS.md:89-98` | "A promotion or downgrade is never a local edit — grep… across `llmwiki/`"; "**Record it.** Add an entry at the **top** of `llmwiki/log.md`" | Over-documentation; each change touches several files | "Update the page that owns the fact in the same PR. No log." |
| `AGENTS.md:121-123,152-153` | "Completeness claims… This repo's most expensive documentation defects are all this shape." | Pages hedge instead of answering | "Generate lists from code, or test them." |
| `AGENTS.md:405-427` | "NEVER stop before pushing… NEVER say "ready to push when you are" - YOU must push" | Tells agents to push without being asked | "Commit or push only when asked." |
| `number.py:344-361` (code) | "LOCAL Modbus writes remain hardware-UNVERIFIED on the off-grid family… the returned reason is raised instead of silently writing" | The wiki policy as code; 24 numbers | Take it from per-register data, default allow within range |

**Proposed danger list** (default refuse or confirm): reboot/reset bits (H11), model and system type (H0, H112), grid code and protection limits, EPS voltage/frequency (H90/H91, LCD options only), generator start (H225), battery type and lithium protocol, writes to an unidentified family. The grouping is my proposal; only H11, H112, H90/H91 and H0 side effects are backed by sources above (registers.md `:617`, #893).

### 2.6 Library: `pylxpweb`

Scope: 72 documentation files in `/home/omnigent/workspace/pylxpweb` (branch v4, HEAD e1de50c, library 0.12.1). Checked 2027-01-01 against `src/pylxpweb`. Paths are relative to that repo; `eg4:` means `/home/omnigent/workspace/eg4_web_monitor`. "unverified" marks anything not checked.

Dispositions: KEEP & UPDATE 47, CONSOLIDATE 20, ARCHIVE/TOMBSTONE 2, DELETE 3.

#### Top findings

1. **Standby is documented backwards.** `docs/PARAMETER_REFERENCE.md:205` says `FUNC_SET_TO_STANDBY` True = standby. The code says True = normal, False = standby (`endpoints/control.py:912-913`, `:936-937`; `devices/inverters/base.py:2851`). `docs/api/LUXPOWER_API.md:855` has the same inversion. Following either one shuts down an inverter that should run. `docs/luxpower-api.yaml:785,983,1083` has it right.
2. **An example overwrites the function bit field.** `docs/USAGE_GUIDE.md:410` shows `write_parameters({21: 90})  # Set SOC limit to 90%`. Register 21 is the function-enable bit field; raw 90 sets bits 1, 3, 4, 6 and clears the rest, including power-on (bit 9), EPS (0) and AC charge (7). In cloud mode the call fails safely (`base.py:2279-2299`). On a local transport nothing stops it (`base.py:2268-2274` to `transports/_register_data.py:1780-1826`). `docs/api/LUXPOWER_API.md:815-817` repeats the idea (`data=21:90`), with a warning at `:796`.
3. **The Codespaces path gives contributors an old, leaking collector.** `.devcontainer/devcontainer.json:3` uses Python 3.12; the package needs 3.13 (`pyproject.toml:9`). Per PyPI metadata, pip on 3.12 picks 0.9.40. `CHANGELOG.md` (0.11.0) says `--sanitize` up to 0.10.0 left serial numbers in the files. `docs/COLLECT_DEVICE_DATA.md:31-43` sends users there, while `:143` tells them to use a version newer than 0.10.0.
4. **The README control and error examples all fail.** `README.md:165-168` calls four client methods that don't exist; `:174` imports three exception names that don't exist (`exceptions.py:10,14,18`); `:178` calls a fifth missing method.
5. **Scaling is wrong by 10x in five documents, and energy by 1000x in one.** Inverter voltages and all currents are ÷10 (`constants/scaling.py:49-85,192`; GridBOSS currents `transports/data.py:2277-2285`). ÷100 is claimed in `CLAUDE.md:48,52`, `README.md:197`, `docs/SCALING_GUIDE.md:56,88-90`, `docs/api/LUXPOWER_API.md:457-483,1276-1277` and `docs/luxpower-api.yaml:41-42,555-556,2445-2763`. `docs/SCALING_GUIDE.md:32-33` gives 0.009 kWh where the function returns 9.0.
6. **PROPERTY_REFERENCE promises 0 where the code returns None.** 91 of 147 documented properties have a wrong type or default; about 310 real properties are missing. The sample at `:72` (`if inverter.eps_power > 0`) raises TypeError on missing data.
7. **USAGE_GUIDE control, error and property samples are broken** (`:361-384`, `:405`, `:417`, `:552-556`). The obvious fix for `:384`, `set_standby_mode(OperatingMode.NORMAL)`, would put the inverter in standby: the argument is a bool (`base.py:2824`) and every enum member is truthy.
8. **Two documents describe a release flow that doesn't exist.** `CLAUDE.md:481-490` (tag trigger, `publish.yml`) and `docs/DEVELOPMENT.md:32-34` (tag and push). `release.yml:3-5` runs only on a published GitHub release. `CLAUDE.md:619-632` and `.github/WORKFLOWS.md:21` are right.
9. **CLAUDE.md is frozen between v0.3.5 and v0.6.5**, with conflicting test counts, a package tree missing 11 modules and packages, and wrong scaling. AI contributors read it first. 41 stale claims are listed below.
10. **The diagnostics tool in the docs can't be run as written.** `utils/README.md:480,490,493,496,552` uses a `pylxpweb-diagnostics` command that `pyproject.toml:61-63` doesn't define. `docs/samples/README.md:45-53` says `pip install pylxpweb`, then `python -m utils.collect_diagnostics`, which is not in the package.
11. **`src/pylxpweb/cli/README.md:145-149` recommends `--no-sanitize`** for a new model, in a guide that tells people to attach the ZIP to a public issue.
12. **Nothing checks the generated register docs.** Both generators report "up to date" today, but no CI job or test runs them. A change to the register tables can make the docs stale unnoticed.

#### Register map: how it is made and used

| Artifact | Written by | Inputs | Read by |
|---|---|---|---|
| `docs/registers/register-map.yaml` (whole file) | `scripts/consolidate_register_map.py` | Files of PRs #449, #450, #452, #454 at pinned commits (`git show`), the live tables (holding, input, GridBOSS), hand `OVERRIDES` and `FIRMWARE` | `compare_register_families.py`; people; code comments. No runtime code, no test |
| `docs/registers/REGISTERS.md` (coverage block only) | same script | same | Cited by `constants/registers.py:146,605`, `constants/scaling.py:19`, `endpoints/control.py:147`, `eg4:.../utils.py:381`, `eg4:.../const/device_types.py:241,283` |
| `docs/registers/family-comparison.yaml` (whole file) | `scripts/compare_register_families.py` | the register map plus hand `JUDGED` entries | people; eg4 llmwiki |
| `docs/registers/FAMILIES.md` (families and gridboss blocks only) | same script | same | Cited by `constants/registers.py:146,178,887,1768`, `constants/scaling.py:19`, `device_kind.py:49`, `registers/inverter_input.py:16`, `registers/inverter_holding.py:8`, `devices/inverters/hybrid.py:83,96,349`, `devices/inverters/base.py:3325,3366,3387,3413`, `docs/luxpower-api.yaml:759` |

- Both scripts passed `--check` ("up to date"). Everything outside the marked blocks is written by hand.
- A fresh clone must first run `git fetch origin refs/pull/{449,450,452,454}/head` (`scripts/consolidate_register_map.py:15-16`). The "Rebuilding" sections don't say so.
- Size: 1535 map entries; the library defines 143 input, 155 holding, 92 GridBOSS and 21 battery registers.
- Spot check, 13 registers that agree: H16, H21 (bits), H64, H65, H67, H105, H110, H116, H125, H158, H227, H233 (bits), H234.
- Registers that differ from the library: H26, H59, H66, H74, H90, H101, H102, H103, H176, H177, H179 bit 3, H202. REGISTERS.md lists them as library corrections, so the docs are open about it. H20 is unresolved in the map; the library allows 0-7.
- The map calls itself "research; not a safe basis for generating controls or polling plans". A v4 that generates code from it must settle those differences first.

#### Root

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `README.md` | 285 | KEEP & UPDATE | `:165-168`: `client.set_quick_charge`, `set_charge_soc_limit`, `set_operating_mode`, `read_parameters` don't exist. `:174`: `AuthenticationError`, `ConnectionError`, `APIError` don't exist (`exceptions.py:10,14,18`). `:178`: `client.get_inverter_runtime` doesn't exist. `:197`: current ÷100; real ÷10. `:200`: temperature "Direct" omits cell temperatures, ÷10 (`scaling.py:197`). `:230`: `uv run mypy` has no target and `[tool.mypy]` has no `files`; CI passes `--strict src/pylxpweb/` (not run). `:36`: newer LXP models missing. Transport section, Python version and Quick Start accurate. | Use `client.api.control.start_quick_charge(sn)`, `client.api.control.set_system_charge_soc_limit(sn, percent)`, `inverter.set_operating_mode(OperatingMode.STANDBY)`, `client.api.control.read_parameters(sn, start_register, point_number)`, `client.api.devices.get_inverter_runtime(sn)`. Fix the exceptions and scales. Run the code blocks in a test. |
| `CLAUDE.md` | 705 | KEEP & UPDATE | See the separate table. | Rewrite. Drop status, history and counts; link to DEVICE_TYPES, WORKFLOWS and `scaling.py` instead of copying them. |
| `INSTALL.md` | 41 | KEEP & UPDATE | Accurate. Doesn't mention the extras `modbus-connection`, `esphome`, `parse`. | Add the extras, or fold into README. |
| `CHANGELOG.md` | 4105 | KEEP & UPDATE | Top entries accurate. 114 of 217 tags have no section, among them stable 0.9.39 and 0.9.40, most of 0.5.x-0.9.x and 0.9.36b15-b28. "Version History Summary" (`:4015-4044`) ends at v0.3.23. `:3688`, `:3897-3900` name files that aren't in the repo. Read by people and the release process. | Delete the summary. Add one note that older gaps are covered by GitHub releases. Move pre-0.10 entries to an archive file if size matters. |

#### CLAUDE.md, one row per stale claim

| Line | Claim | Reality | Evidence |
|---|---|---|---|
| 3 | Last updated 2026-02-05 | Edited since, e.g. the release section | `CLAUDE.md:619-632` |
| 4 | Version 0.6.5 | 0.12.1 | `pyproject.toml` |
| 17 | 288+ tests, >81 % coverage | 3775 test functions in `tests/unit` (149 files), 84 in `tests/integration`; coverage not measured, CI floor is 80 % | `pyproject.toml:175` |
| 48 | Inverter voltage ÷100 (5100 = 51.00 V) | ÷10 (510.0 V); contradicts `:203` | `constants/scaling.py:49-75` |
| 52 | Current ÷100 | ÷10 | `constants/scaling.py:84,192`; `transports/data.py:2277-2285` |
| 70-78 | Type code table | Missing 20 (GEN-LB-EU), 2060 (LXP-LB-EU 12K), 16390 (SNA PRO-EU, no family) | `devices/inverters/_features.py:147`; `constants/registers.py:1640-1657` |
| 88 | Split phase: SNA only | Hybrids and codes 44 and 2060 too | `_features.py`, family defaults |
| 111 | `AuthenticationError`, `ConnectionError` | `LuxpowerAuthError`, `LuxpowerConnectionError` | `exceptions.py:10,14` |
| 115 | Coverage "currently >81 %" | Not measured; stale figure | `pyproject.toml:175` |
| 142 | "Key Endpoints (Complete List)" | About 10 listed; the source has 43 path strings plus 2 locale paths | `src/pylxpweb/endpoints/` |
| 168-182 | Energy read every 30 s, about 487 calls per hour | Energy is cached 5 minutes | `devices/inverters/base.py:220` |
| 177 | Registers 240-367 | 240-366 (127 registers) | `constants/devices.py:44` |
| 214 | Properties handle None "with sensible defaults" | Most return None | `_mid_runtime_properties.py:267`, `base.py` |
| 218-222 | About 40, 50, 20, 10 and 12 properties | About 155, 164, 53, 43 and 29 | counted by introspection |
| 295 | No Home Assistant entities for BatteryBank | The integration creates them | `eg4:custom_components/eg4_web_monitor/sensor.py:661-706` |
| 318 | `unit/` (288 tests) | 3775 | counted |
| 317-328 | Test tree | Missing battery_protocols, cli, clock, devices, endpoints, regression, scanner, transports | `tests/unit/` |
| 331 | Samples copied from `research/` | Not in the repo | `.gitignore` |
| 352-353 | Absolute paths of one maintainer's machine | Don't exist for others; expose a username | the lines themselves |
| 357-358 | `config*/` folders and `scripts/eg4-switch-mode.sh` | Not in this repo | `scripts/` |
| 364, 370 | `../python/pylxpweb/...` | Assumes the same private layout | the lines themselves |
| 400 | `vBat` ÷10 "(cV to V)" | ÷10 is decivolts; factor right, unit wrong | `constants/scaling.py:65` |
| 403 | `todayYielding` "Direct (kWh)" | ÷10; contradicts `:56` and `:404` | `constants/scaling.py:131` |
| 406-409 | `RegisterField(...)`, `__post_init__` sets little-endian | No such class | no match in `src` |
| 423-434 | `research/` reference tree | Not in the repo | `.gitignore` |
| 438-469 | Package tree | Missing transports, registers, battery_protocols, clock, cli, scanner, device_kind, provenance, parameter_freshness, validation, constants/fault_codes | `src/pylxpweb/` |
| 442 | `docs/claude/` gitignored | Ignored, but four files are tracked | `.gitignore:71`; `git ls-files` |
| 464-466 | 550+ tests (492 + 58) | 3775 + 84 | counted |
| 467 | `research/` in the tree | Not in the repo | `.gitignore` |
| 476 | CI: pull requests only | Also `workflow_dispatch` | `.github/workflows/ci.yml:8-9` |
| 477 | Integration tests follow unit tests | Only on manual dispatch with `run_live_tests`; `test-ha-pymodbus` is missing | `ci.yml:97,146` |
| 479 | Integration skips Dependabot PRs | It skips every PR | `ci.yml:146` |
| 481-484 | `release.yml` runs on tags and creates releases | Runs when a GitHub release is published | `release.yml:3-5` |
| 486-490 | `publish.yml` | No such file | `.github/workflows/` |
| 510 | Implementation status v0.3.5 | 0.12.1 | `pyproject.toml` |
| 517 | Families "SNA, PV Series, LXP-EU" | EG4_OFFGRID, EG4_HYBRID, LXP; the old names are deprecated | `_features.py`, `_DEPRECATED_FAMILY_NAMES` |
| 523 | 550 tests, 80.67 % | See line 17 | counted |
| 528-554 | "Recent Changes (2025-11-22)" | Over a year old | `CHANGELOG.md` |
| 563-565 | Branch main, v0.3.5 released | 0.12.1 | `pyproject.toml` |
| 571 | "No BatteryBank HA entities" | See line 295 | same |
| 608 | Store notes in `docs/claude/` (gitignored) | See line 442 | same |

Accurate and worth keeping: `:60-67`, `:80`, `:187-190` (backoff 1 s to 60 s matches `constants/api.py:27-30`), `:196-209`, `:304-311`, `:492-495` (Dependabot), `:619-632` (release), `:634-670`.

#### docs/ guides and references

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `docs/README.md` | 52 | KEEP & UPDATE | `:11` "~150 properties"; about 444 exist. `:26` calls LUXPOWER_API the "complete endpoint catalog"; it has 17 of 43 paths. Index omits HOME_ASSISTANT_COMPATIBILITY, ENERGY_CONSUMER_HARNESS, ENERGY_PROVENANCE, DEVELOPMENT, design/, LUXPOWER_MODELS and the docs/api sub-pages. | Rebuild the index after the consolidations. |
| `docs/USAGE_GUIDE.md` | 665 | KEEP & UPDATE | `:410` finding 2. `:361-367` `on_grid_soc`/`off_grid_soc`: real `on_grid_limit`/`off_grid_limit` (`base.py:2889-2890`), and this is the discharge cutoff. `:370` `get_battery_soc_limits()`: real property `battery_soc_limits` (`base.py:2864`). `:381-384` finding 7. `:405` `count=`: real `point_number`. `:417,427` `LuxpowerAuthenticationError`: real `LuxpowerAuthError`. `:197` `bank.soh`, `:231-234` cell number names (`battery.py:613-628`), `:237` `battery.current_capacity` (real `remaining_capacity`, `battery.py:633`) don't exist. `:510` "returns 0": None. `:533-536` cache times: devices use 30 s, 5 min, 30 s and 1 h (`base.py:200-235`), the client 20 s, 20 s, 60 s and 2 min (`client.py:243-251`). `:552-556` three properties don't exist. `:659` announced guide never came. `:450` unverified. | Rewrite the control section on the named setters and remove raw register writes. Add a scaling table and the SOC notes from PARAMETER_REFERENCE. Test the code blocks. |
| `docs/PROPERTY_REFERENCE.md` | 659 | KEEP & UPDATE | 147 properties documented, 91 with a wrong type or default (BaseInverter 43, MIDDevice 36, Battery 6, BatteryBank 6). `:47` power_factor is `float \| None`. `:521` status is `str \| None`. `:436-439`, `:451`, `:492` name properties that don't exist. `:612-619` "Returns 0, not None" is false. `:147-151` correct. Linked from README and docs/README. | Generate it from the classes (name, type, docstring, scale) and check it in CI. |
| `docs/PARAMETER_REFERENCE.md` | 502 | CONSOLIDATE into `docs/registers/REGISTERS.md` and `docs/USAGE_GUIDE.md` | `:205` finding 1. `:15-16` paths don't exist (real `remoteRead/read`, `remoteSet/write`). `:20-25` `paramIds` body: real `inverterSn`, `startRegister`, `pointNumber` (`control.py:152-154`). `:62,91,112,159,367` `client.write_parameter`, `:184,195` `control_function_parameter`, `:251-268,380-383` `param_ids=`: no such calls. `:373,409,425` `.get()` on a Pydantic model. `:215,221,227` `FUNC_MICROGRID_MODE`, `FUNC_BAT_LOCK_MODE`, `FUNC_POWER_LIMIT_MODE` appear nowhere else. `:122` 0-100 (library 0-101). `:320` contradicts `:105`. `:50,79` 0-250 A, library maximum 140. `:442` 5 min, client 60 s. `:472-476` dead links. From integration v2.2.7. | Fix `:205` now. Rescue first: `:41` (family note), `:131-132` (SOC limits with evidence), `:153`, `:170`, `:177` (units by family). Leave a stub: README:213 and `docs/samples/README.md:125` link here. |
| `docs/SCALING_GUIDE.md` | 619 | CONSOLIDATE into `docs/USAGE_GUIDE.md` | `:32-33,130-139,307-308,469-472` energy 1000x too small; the guide's own `test_energy_scaling` fails. `:88-90` bus voltage ÷100: real ÷10 (`scaling.py:67-68`). `:56` "most currents" ÷100. `:402` `scale_battery_value("vBat", 530)` returns 530.0, not 53.0. `:417,526` `get_scaling_for_field` is private (`scaling.py:404`). `:535,563` `constants.py` lines 1186-1637: now `constants/scaling.py`. `:565-566` paths not in the repo. | Keep one short table, generated from `scaling.py`. Rescue pitfall 2 (battery current ÷10). Repoint README:203,214. |
| `docs/DEVICE_TYPES.md` | 572 | KEEP & UPDATE | `:24-35` lacks code 16390. `:80` "Code: 54" omits 38 and 2102. `:409` comment uses a deprecated name; result is EG4_OFFGRID. `:419-422` `from_raw(0x90AC1)` returns 0, False, "None", not 12, True, "EG4" (run). `:510` LXP split phase "No": codes 44 and 2060 have it. `:517` off-grid peak shaving "Yes": False in `_features.py`. `:142` 18KPV firmware EAAB is probably a mistake (`docs/inverters/LUXPOWER_MODELS.md:107`). `:248,380` "13 devices", 12 rows. `:272-300` no rating table for codes 44 and 2060. Otherwise accurate. | Fix these and generate the code table from `DEVICE_TYPE_CODE_TO_FAMILY`. This should be the only model table. |
| `docs/COLLECT_DEVICE_DATA.md` | 352 | KEEP & UPDATE | `:31-43` finding 3, and the command there lacks `--sanitize`. `:68` "Python 3.12.0, you're good to go": 3.13 needed. `:240-269` opens a blank issue, which `ISSUE_TEMPLATE/config.yml` disables. `:335-338` "do NOT contain your home address" is not true without `--sanitize` (see `:345`). `:176` sample shows 0.3.18. `--no-api` undocumented. Cited by `cli/collect_device_data.py:22,1093`, devcontainer, `device_sample.yml:73`. | Fix before promoting it. Put `--sanitize` in every command, link `device_sample.yml`, absorb `docs/samples/README.md`. |
| `docs/BATTERY_RS485_PROTOCOLS.md` | 443 | KEEP & UPDATE | Registers and scales match `battery_protocols/eg4_master.py` and `eg4_slave.py`. `:30,68,73,208-221` "device info empty": Z02T11 units return firmware at 117-119 (`eg4_slave.py:8-19,68-73`). `:84-89` and `:403-404,431-432` use different function addresses. Not covered: `unit_factory`/`modbus_connection`, and the detection rule (`detection.py:14-37`). `:365-367` still true (`eg4:.../battery_bus.py:105-106`). | Correct the device info rows and add the two gaps. |
| `docs/DEVELOPMENT.md` | 34 | KEEP & UPDATE | `:32-34` finding 8; no mention of the merge-commit rule. `:23` `uv run mypy` without a target. | Replace the release text with a link to WORKFLOWS.md. |
| `docs/HOME_ASSISTANT_COMPATIBILITY.md` | 92 | KEEP & UPDATE | Accurate. Table matches the CI matrix (`ci.yml:104`) and `pyproject.toml:38-49`; minimum matches `eg4:hacs.json`. The pins of each HA release were not re-fetched (unverified). Linked from README:74. | Update the table together with the CI matrix; add to the index. |
| `docs/MODBUS_HOST_OWNERSHIP.md` | 149 | KEEP & UPDATE | Accurate where checked: timing names (`transports/timing.py:57-63`), `RequestSettler` and the 5 s release limit (`_modbus_client.py:58,397`), test file. Claims about tmodbus and serialx internals unverified. Linked from README:92, docs/README:20. | No change needed now. |
| `docs/ENERGY_PROVENANCE.md` | 98 | KEEP & UPDATE | API part accurate (`provenance.py:12-60`; `base.py:1812`; `parallel_group.py:280`). `:95-98` says the integration must still adopt it and no release is implied: it is released and used (`eg4:.../energy_provenance.py`, `coordinator_mixins.py:3276-3310`). No inbound links. | Update the closing section, add to the index, absorb the harness page. |
| `docs/ENERGY_CONSUMER_HARNESS.md` | 46 | CONSOLIDATE into `docs/ENERGY_PROVENANCE.md` | Options match `scripts/check_energy_consumer.py:189-191`. `:31-41` describes the integration as on the legacy timestamp; it now has its own adapter. Whether `--audit-legacy` still passes or fails was not run (needs Home Assistant). Linked only from eg4 llmwiki `data-semantics.md:854`. | Keep three lines in ENERGY_PROVENANCE; update the llmwiki link. |
| `docs/luxpower-api.yaml` | 3794 | KEEP & UPDATE | Control section (`:738-1133`) accurate and maintained. Wrong: `:41-42,555-556,683-684` ÷100; `:2445-2505,2621,2669,2739-2763` field scales (2418 would be 24 V); `:78,2559-2603` energy in Wh: 0.1 kWh units (`scaling.py:131`). Missing paths: `inverterChart/monthColumn`, `inverterChart/monthColumnParallel`, `plant/list`, `remoteSet/bitParamControl`, `remoteSet/writeTime`. `:14-17` hosts differ from README:45-50 (which set is right: unverified). Eight schemas have no Pydantic model of the same name. **Read by `tests/unit/endpoints/test_event_list_docs.py:21`, so the path must not move.** | Fix scales, add the five paths, make it the single API reference. Overlaps with `eg4:docs/api/openapi.yaml` (44 endpoints), which says bus voltage ÷100: merge them into one spec here. |
| `docs/lsp-api-addendum.yaml` | 470 | CONSOLIDATE into `docs/luxpower-api.yaml` | Its header says it should be merged there. None of its 7 endpoints is in `src`. Responses unverified. Linked from docs/README:35. | Move under a tag "not used by the library". Nothing else to rescue. |
| `docs/gridboss-firmware-addendum.yaml` | 542 | KEEP & UPDATE | Describes a separate firmware server; no code uses it beyond passing on `infoForwardUrl` (`models.py:1294,1600`). Version list stamped September 2025; server behaviour unverified. Linked from docs/README:33 and `luxpower-api.yaml:3096`. | Rename to say "firmware portal". Remove the name at `:249,447`. |

#### docs/api

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `docs/api/LUXPOWER_API.md` | 1513 | CONSOLIDATE into `docs/luxpower-api.yaml` | 17 of 43 paths. `:457,460,463,474,479,483,717-726,1276-1290` voltages and currents ÷100: real ÷10. `:642` battery current ÷100: real ÷10. `:512-530` `eToday`, `gridSellToday`: real `todayYielding` etc. (`models.py:625`). `:590-601` battery fields: real `totalVoltage`, `batMaxCellVoltage`, `cycleCnt`. `:682-709` flat `gridVoltageL1`: real nested `midboxData` (`models.py:1040`). `:291` `devices`: real `rows` (`models.py:441`). `:760`, `:810`, `:844` request bodies are invented: real `control.py:152-154,239-243,504-508`. `:855` finding 1. `:979-998` reads the version as decimal; it is hex (v1 = 33 is 0x21, `models.py:1564`). `:658` battery 5 min, client 60 s. `:1024-1026,1505-1506` paths not in the repo. Stamped November 2025. | Replace with a short page that links to the YAML. Rescue first: the host table (`:38-48`), firmware update steps and warnings (`:1120-1266`). Repoint README:211, docs/README:26,52, utils/README:634, docs/samples/README:184. |
| `docs/api/inverter_overview_list.md` | 410 | CONSOLIDATE into `docs/luxpower-api.yaml` | Parameters and scales are right (vBat ÷10, energy ÷10). `:205-211` codes 4, 5 and 7: only 6 and 9 have evidence (`constants/api.py:20-21`), and FlexBOSS21 reports 6 in test data. No inbound links. Method exists (`plants.py:492`). | The path is already in the YAML. Move the GridBOSS note (`:398`), then remove. |
| `docs/api/locale_endpoints.md` | 214 | CONSOLIDATE into `docs/luxpower-api.yaml` | Matches `plants.py:184,200` and `constants/locations.py:161`. `:135` calls a POST endpoint GET; `:214` cites the old `constants.py`; `:206` names a file not in the repo. No inbound links. | Move the continent and region table (`:152-159`), then remove. |
| `docs/api/plant_list_viewer.md` | 406 | CONSOLIDATE into `docs/luxpower-api.yaml` | `:5,19,205` `client.get_plant_details`: real `client.api.plants.get_plant_details`. `:114` offset "in minutes (-800 = -8 hours)": the code parses it as HHMM (`station.py:16`, `parse_hhmm_timezone`). `:376-388` "potential enhancements" outdated. No inbound links. | Move `targetPlantId`, sort fields and the HHMM fact, then remove. |
| `docs/api/plant_overview_endpoint.md` | 386 | CONSOLIDATE into `docs/luxpower-api.yaml` | Scales right. `:319-339` proposes a method that exists (`plants.py:439`). `:208` `powerRating` "in kW": the same page shows 6 for an 18KPV; it is a code. No inbound links. Personal data, see below. | Move the field list, then remove. |

#### docs/claude

`docs/claude/` is in `.gitignore:71`, yet these four files are tracked.

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `docs/claude/2026-02-24-register-parity-design.md` | 262 | ARCHIVE/TOMBSTONE | Implemented: `constants/fault_codes.py`, `registers/scheduling.py`, PV4-6, H179, H233. `:92` H179 bit 3 "battery wakeup" conflicts with the register map (PV sell to grid). Weekly schedule endpoints (`:159-173`) are also in `registers/scheduling.py` and `eg4:docs/api/PORTAL_ENDPOINTS.md`. No inbound links. | Mark "implemented, superseded by docs/registers/", move to an archive folder. |
| `docs/claude/2026-02-24-register-parity-plan.md` | 1699 | DELETE | Step-by-step plan, done; all five test files it names exist. Contains a maintainer's local paths. No inbound links. | Nothing to rescue. |
| `docs/claude/2026-03-02-battery-protocol-design.md` | 244 | ARCHIVE/TOMBSTONE | Protocol package and transport exist. Not built as designed: `pylon.py`, `from_direct_batteries()` and the priority chain in `read_battery()` (`:129-149`) are not in `src`. Linked only from its plan. | Add a note on what was not built; archive. Replace the LAN address. |
| `docs/claude/2026-03-02-battery-protocol-plan.md` | 1580 | DELETE | Done. Links to `docs/plans/...`, which doesn't exist. Contains a private LAN address. No inbound links. | Nothing to rescue. |

#### docs/design

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `docs/design/device-families.md` | 308 | KEEP & UPDATE | `:3` "proposal, no code changes" and `:11` "does not enforce it": `device_kind.py` exists and is enforced (`transports/protocol.py:762`, `hybrid.py:425`, `http.py:444`). `:142-146,160` outdated for the same reason. `:60` DEVICE_TYPES now says bit 3. `:169` the two tables were fixed (`discovery.py:72-92`). `:178,284` `SUPPORTED_INVERTER_MODELS` is gone. `:217` `firmware_line()` still not built. Cited by `device_kind.py:11`. | Mark each proposal as done or open. Valuable input for v4. |

#### docs/registers

All four are inputs or outputs of the two scripts; don't delete or move them without changing the scripts.

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `docs/registers/REGISTERS.md` | 159 | KEEP & UPDATE | `:137-139` corrections describe 0.10.0b24. The H68-H73 descriptions are fixed in 0.12.1; most other rows are still open. `:157-159` omits the `git fetch` step. | Re-check the table against 0.12.1, add the fetch step, run `--check` in CI. |
| `docs/registers/FAMILIES.md` | 172 | KEEP & UPDATE | `:110` "9 inverters": now 10. `:170` omits the `git fetch` step. Otherwise accurate. | Fix both. |
| `docs/registers/register-map.yaml` | 20606 | KEEP & UPDATE | Generated; current. Battery input registers 5006 and 5007 have no scale, the library uses ÷10. | Never edit by hand. |
| `docs/registers/family-comparison.yaml` | 2826 | KEEP & UPDATE | Generated; current (471 rows). | Never edit by hand. |

#### docs/inverters

`tests/unit/devices/inverters/test_parameter_freshness.py:34` and the regression files in `tests/unit/regression/devices/` read from this folder. Markdown twins were compared in memory with `utils/json_to_markdown.py`: the register tables are identical, only 3-4 header lines differ.

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `docs/inverters/README.md` | 157 | KEEP & UPDATE | `:55-56` 12000XP "0-274, 488 parameters": the file has 429. Not listed: 12KPV_43, FlexBOSS18_51, FlexBOSS21_52, GridBoss_44, GridBoss_52. Caveats are good. | Fix and complete the list. |
| `docs/inverters/LUXPOWER_MODELS.md` | 114 | KEEP & UPDATE | Accurate against `_features.py`; checked there 2026-12-23. The integration does handle PV3 on a 12000XP (`eg4:.../__init__.py:994-1002,1583`). Linked from `device_sample.yml:10`. | No change needed. |
| Data, 11 files: `12KPV_43XXXXXX39.json`, `FlexBOSS18_51xxxxxx93.json`, `FlexBOSS21_45XXXXXX59.json`, `FlexBOSS21_52XXXXXX78.json`, `GridBoss_43XXXXXX85.json`, `GridBoss_44xxxxxx64.json`, `GridBoss_52XXXXXX23.json`, `LXPLBEU12K_44XXXXXX01.json`, `LXPUS810K_43XXXXXX94.json`, `SNA12KUS_52XXXXXX68.json`, `modbus/LXPLBEU12K_44XXXXXX01_modbus.json` | 5051, 5051, 5048, 5051, 5873, 5876, 5876, 5680, 5051, 4100, 730 | KEEP & UPDATE | Dumps from December 2025 to December 2026; serials masked. Read by tests: 12KPV_43, FlexBOSS18_51, FlexBOSS21_52, GridBoss_52, LXPUS810K_43, SNA12KUS_52. | Keep unchanged as evidence. Tests need the exact names. |
| Markdown without a JSON, 4 files: `18KPV_example.md`, `GridBoss_example.md`, `LXPEU12K_43XXXXXX13.md`, `LXPEU12K_51XXXXXX57.md` | 264, 295, 256, 256 | KEEP & UPDATE | Only copy of this data. Tests read `18KPV_example.md` and `LXPEU12K_43XXXXXX13.md`. | Keep unchanged. |
| Markdown twins, 10 files: `12KPV_43XXXXXX39.md`, `FlexBOSS18_51xxxxxx93.md`, `FlexBOSS21_45XXXXXX59.md`, `FlexBOSS21_52XXXXXX78.md`, `GridBoss_43XXXXXX85.md`, `GridBoss_44xxxxxx64.md`, `GridBoss_52XXXXXX23.md`, `LXPLBEU12K_44XXXXXX01.md`, `LXPUS810K_43XXXXXX94.md`, `SNA12KUS_52XXXXXX68.md` | 256, 256, 256, 256, 286, 286, 286, 289, 258, 215 | CONSOLIDATE into the JSON of the same name | Duplicates of the JSON. Linked from `docs/registers/FAMILIES.md:58,70` (SNA12KUS), `eg4:.../const/midbox.py:32` (GridBoss_43) and eg4 llmwiki pages. | Low priority. First move the warning notes (GridBOSS, LXPUS810K, SNA12KUS) and the pylxpweb version to `docs/inverters/README.md`, and repoint the links. |

#### docs/samples

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `docs/samples/README.md` | 198 | CONSOLIDATE into `docs/COLLECT_DEVICE_DATA.md` | `:24-31` promises 367 registers, 74 runtime fields and 14 battery fields; the JSON has 2 parameters and no batteries. `:45-53` finding 10. `:124` H150 "Grid charge enable": not checked. A second contribution guide next to COLLECT_DEVICE_DATA. | Rescue the probe description (`:33-35`) and the region request (`:104`). |
| `docs/samples/EG4_18KPV_with_GridBOSS_diagnostic.json` | 55 | DELETE | Hand-made stub: register 21 is 65535, the battery list is empty. No test or script reads it. | Nothing to rescue. |
| `docs/samples/battery_probe_20260225_054219.txt` | 49 | KEEP & UPDATE | Real probe log, serials masked. Only its README mentions it. | Move next to the battery protocol doc and link it there. |

#### Tools, CI and templates

| File | Lines | Disposition | Specific inaccuracies / evidence | Action |
|---|---|---|---|---|
| `utils/README.md` | 638 | KEEP & UPDATE | `:480,490,493,496,552` finding 10. `:22` Python 3.11+: 3.13. `:463-464` `pip install` doesn't install `utils`. `:364-371` `research/` paths and "typical workflow" write to `docs/registers/`, which now holds the generated map; dumps go to `docs/inverters/`. `:632` GitHub link has the placeholder owner. `:621-624` announces tools that exist. Not documented: `dump_power_diagnostics.py`, `read_bus_voltages.py`, `read_firmware_registers.py`, `validate_transports.py`. Options of `map_registers.py` are correct. Cited by `collect_diagnostics.py:318,371`. | Cut to about 100 lines. Point users to `pylxpweb-collect`. |
| `src/pylxpweb/cli/README.md` | 168 | KEEP & UPDATE | `:145-149` finding 11. `:102-131` lacks `--use-ssl`, `--no-ssl`, `--battery-probe`, `--battery-delay`, `--battery-iterations`. `:28` "Modbus TCP (Default)": the tool asks. Doesn't cover `pylxpweb-collect`. Privacy part accurate for 0.12.1. No inbound links. | Remove the `--no-sanitize` example, add the options, link from README. |
| `.github/WORKFLOWS.md` | 387 | KEEP & UPDATE | `:11` "four jobs": five (`ci.yml:25,53,97,141,199`). `:15-16` integration runs after unit tests and skips Dependabot: manual dispatch only (`ci.yml:146`). Release part matches `release.yml` where compared. **Read by `tests/unit/test_release_workflow.py:1344,2481,2491`.** | Fix the CI part; keep the wording the tests look for. |
| `.github/ISSUE_TEMPLATE/bug_report.yml` | 93 | KEEP & UPDATE | Version placeholder 0.9.22. No Modbus serial or hybrid transport, no LXP models. | Add them. |
| `.github/ISSUE_TEMPLATE/feature_request.yml` | 51 | KEEP & UPDATE | No LXP models. | Add them. |
| `.github/ISSUE_TEMPLATE/device_sample.yml` | 83 | KEEP & UPDATE | Accurate. The integration links to it (`eg4:.../device_sample.py:27`), so field ids and name must stay. | No change needed. |
| `.github/ISSUE_TEMPLATE/config.yml` | 11 | KEEP & UPDATE | Accurate. | No change needed. |
| `.devcontainer/devcontainer.json` | 26 | KEEP & UPDATE | `:3` Python 3.12, finding 3. | Use 3.13 and pin `pylxpweb>=0.11.0`, so it fails instead of installing an old version. |

#### Privacy, by location only

| Location | Kind |
|---|---|
| `docs/api/plant_overview_endpoint.md:93-94` | Account id and account name that look real |
| `docs/api/LUXPOWER_API.md:1114`; `docs/luxpower-api.yaml:1437,1480,1531` | The same account id |
| `docs/api/inverter_overview_list.md:52,75,115,256`; `docs/api/plant_list_viewer.md:57,74,75,167`; `docs/api/plant_overview_endpoint.md:58`; `docs/luxpower-api.yaml:2168,3266,3350,3746` | A plant id that looks real |
| `docs/api/inverter_overview_list.md:272` | First 7 digits of what looks like a real serial |
| `docs/luxpower-api.yaml:3489` | Dongle-shaped value, not the usual placeholder; not known to be real |
| `docs/lsp-api-addendum.yaml:57` | Plant id; not known to be real |
| `docs/claude/2026-03-02-battery-protocol-design.md:118,123,188`; `docs/claude/2026-03-02-battery-protocol-plan.md:962,973,980,985,1079,1301-1303,1449` | Private LAN address |
| `CLAUDE.md:352-353`; 33 lines of `docs/claude/2026-02-24-register-parity-plan.md` (first `:152`, last `:1656`) | Local path with a username |
| `docs/gridboss-firmware-addendum.yaml:249,447` | The same username |
| `docs/gridboss-firmware-addendum.yaml:282` | Public address of a vendor server |

- No unmasked device serial was found in `docs/inverters` or `docs/samples`. That was a pattern search, not a full read.
- Outside this scope: ten scripts in `scripts/` and `utils/dump_power_diagnostics.py` contain a private LAN address. `.remote-dev/transcripts/` holds a tracked 5-line session transcript; the pattern search found nothing in it.
- Removing these from the files doesn't remove them from git history.

#### Code problems noticed while checking the docs

- `devices/inverters/base.py:2264-2267`: the docstring recommends `write_parameters({21: 512})`, which also clears every other function bit.
- `constants/__init__.py`: `__all__` lists `SCALE_MID_CURRENT` (`:682`), but the package never imports it from `constants/devices.py:25`, so `from pylxpweb.constants import *` fails.
- `utils/collect_diagnostics.py` writes a fixed `"pylxpweb_version": "0.2.2"` into every file.

#### Not verified

- Live portal behaviour, including everything only seen in a response sample; the LSP and firmware portal endpoints; the host lists.
- Test coverage, and whether `uv run mypy` without a target fails (not run).
- Home Assistant dependency pins, tmodbus and serialx internals, and `--audit-legacy` of the energy harness.
- `docs/USAGE_GUIDE.md:450`, `docs/samples/README.md:124`, and the release steps in WORKFLOWS.md beyond the trigger and the first checks.

### 2.7 What I re-checked myself

The tables above come from three read-only audit agents. I confirmed these points in the files:
- `firmware/re/` and `firmware_re/` differ only in `00_SUMMARY.md`; `FIRMWARE_OTA_PROTOCOL.md` is identical in both places; the top-level `FIRMWARE_BINARY_ANALYSIS.md` has no line that the corrected copy lacks.
- No link outside `docs/claude/` leads to a file there, except the folder link in `docs/README.md:37`. The wiki names three of its existing files as text or `resource:`.
- Rows 1, 2, 6, 7 and 10 of §2.1. Of row 3 the Python version, not what pip installs there. Of row 8 the copy in `examples/`. Of row 9 the README's AC Couple statement.
- About ten quotes in §2.5, and the register numbers that #893 is matched with.

The other rows are the agents' findings with their own evidence. Each list ends with what was not verified.

---

## 3. Requirements critique

### 3.1 Register map: baseline plus overlays

#### What exists today

| Fact | Evidence |
|---|---|
| The library doesn't hold four family tables. It holds one table that ignores families | All 155 holding definitions are tagged for all models; 152 are marked writable (`lib/registers/inverter_holding.py`) |
| The same knowledge is repeated in at least ten structures | `REGISTER_TO_PARAM_KEYS` (86), `PARAM_KEY_TO_REGISTER` (159), `_NAMES_WITHOUT_DEFINITION` (20), `_DEFINED_WITHOUT_NAME` (33), two tables for H110, `BIT_FIELD_LAYOUT`, `MULTI_BIT_FIELDS`, two ÷10 tables, `constants/scaling.py`, `transports/_field_mappings.py` |
| They disagree | 53 registers and 16 bits (pylxpweb#484) |
| Real family differences sit in `if` statements and in the integration | Units of H176/H177, H115/H134, H66 (pylxpweb#463); limits missing in seven setters (#473); `cc/number.py`, `cc/select.py`, `cc/utils.py` |
| An unidentified inverter is treated in three ways | No family: decoded as `EG4_HYBRID` (`lib/transports/_register_data.py:1352, 1392, 1610`). `UNKNOWN`: decoded as nothing (`device-families.md` §4). Controls: nothing allowed |

So the complaint "duplicated tables" is right, and "four families" is the wrong fix for it. The project's own analysis (`pylxpweb/docs/design/device-families.md`) supports one baseline:
- No holding register is known to have moved to another address on another inverter family. It says this is weaker for LXP, where the evidence is mostly vendor tables.
- **No register difference follows the line between hybrid and LXP.** The same firmware, FAAB-2525, runs on both sides of it.
- Most differences follow the *firmware line* (FAAB, CEAA, CCAA, EAAB, CHAA). Power limits follow the type code. Sell-back follows the family.
- The GridBOSS reuses 74 input and 51 holding addresses for other things. That is a second baseline, not an overlay.

The known inverter differences fill 17 table rows there, plus a list of 51 inputs that the 12000XP doesn't have. That is the size of the overlay problem: small.

#### Requirements

**R1. One baseline per device kind.** Kinds are inverter and GridBOSS. `lib/device_kind.py` already exists and refuses writes with the other kind's names, so build on it. Batteries are a third, separate map.

**R2. A row defines a setting once.**

```python
@dataclass(frozen=True, slots=True)
class Setting:
    key: str                  # "ac_charge_end_soc"; the only name the integration uses
    address: int
    bits: tuple[int, int] | None       # first bit, width
    codec: Codec              # Number(scale, unit) | PackedTime | Flag(inverted) | Choice({raw: option})
    limits: Limits | None     # in the user's unit
    portal: PortalName | None # parameter name and its own scale
    risk: Risk                # ROUTINE | DISRUPTIVE | INSTALLER, see 3.2
    source: str               # where the meaning comes from
```

**R3. An overlay may do four things:** `replace` named fields, `absent`, `narrow` limits, `add`. It names its scope and its reason.

```python
OVERLAYS = (
    Overlay(family=OFFGRID, rows={
        "ac_charge_stop_soc": Replace(address=161),        # H67 on hybrids
        "max_generator_input": Replace(codec=Number(1, "W")),   # 0.1 kW on hybrids
    }, reason="FAMILIES.md; #893"),
    Overlay(line="CEAA", rows={
        "quick_charge": Absent(),                          # H233 is refused
        "generator_power": Absent(),                       # I123 counts seconds there
    }, reason="firmware trace CEAA-05; #296, #544"),
    Overlay(line="CHAA", rows={
        "frequency_limit_h115": Replace(codec=Number(0.01, "Hz")),   # 0.001 Hz on hybrids
    }, reason="#760"),
)
```
The setting names are examples. The facts behind them are from `device-families.md`, #760 and #893.

**R4. Resolve from general to specific:** kind → family → type code → firmware line → firmware version. The last one wins. The result is a frozen `DeviceProfile`, built once and rebuilt when the firmware changes.

**R5. Derive everything else** from the baseline: local name tables, portal tables, bit layouts, read plans, limits, docs. Aliases that outside users rely on stay as one alias column.

**R6. The integration never sees a register number.** It asks the profile for a key. Today `cc/number.py`, `cc/time.py`, `cc/select.py`, `cc/switch.py` and `cc/coordinator.py` handle addresses.

**R7. Nothing in the tables silently guesses.** An unknown inverter resolves to the plain baseline with `family=UNKNOWN`. That one answer serves decoding and controls.

**R8. Don't generate code from `register-map.yaml`.** It is 20 606 lines of merged research, calls itself "not a safe basis for generating controls", disagrees with the library on 12 entries and needs four pull requests that are still open drafts to rebuild. Keep it as the evidence archive and run its `--check` in CI. The baseline cites it.

#### How to get there without a regression

1. Write the baseline from today's definitions. Generate the ten old structures from it and assert that they are **equal** to the current ones. Every difference goes in a list with a decision (pylxpweb#484 is that list).
2. For every recorded device (`docs/inverters/*.json`, the integration's `product_baseline` snapshots), assert that the resolved profile decodes to the same values as 0.12.1.
3. Move one family difference at a time from an `if` into an overlay.
4. Delete the old structures.

### 3.2 Writable settings: what went wrong

#### The chain of events

| Step | What happened | Reasonable? |
|---|---|---|
| #476 | The Off-Grid switch wrote the wrong bit of H110. The write was confirmed, and the feature never moved | A real bug |
| Lesson | "A readback can't detect a wrong address" | True |
| Rule | "A bit at rung 3 or 4 **must be kept** write-inaccessible… Gating is the only mitigation" (`wiki/README.md:209-212`) | Too broad: one wrong bit became a rule for every register |
| #558 | The wiki effort files an issue against a working control: "No evidence that the mapping IS wrong — only that the stated safety argument does not hold" | No user reported harm |
| #570, #600 | The blocked set is *derived*: every off-grid number without a local test in the wiki ledger | Missing paperwork became missing function |
| 3.5.2-beta.4 | Controls close for units whose type code isn't known | Removed 35 working controls from one owner (#767) |

`AGENTS.md:69` says "The code is never changed to make a wiki claim true". `cc/number.py:362-374` does the opposite: a register is protected "when the llmwiki ledger … records NO local off-grid delta-test for it".

#### What the policy does today

Counted from `cc/control_families.py` (65 rows):

| | Count |
|---|---:|
| Controls shown on off-grid models | 42 |
| … of which can't be written locally | **32** (24 numbers, 3 schedules, 2 switches, 2 buttons, 1 select) |
| … of those, now covered by #893 | **18** |
| Controls with a local write on hybrid or LXP | 53 |

It isn't a consistent safety rule either:
- The off-grid switches for forced charge and battery backup write locally, with the evidence "None on any family" and "No write on record". Numbers with better evidence are blocked. The line follows the entity type, not the risk.
- Operating mode, which takes the inverter into standby, writes locally on every family with "No test on record". The AC charge current (H168) was proven on two firmware lines (#760, #893) and isn't offered as a control at all.
- The single exception, H68 on one unit, needs about 100 lines and re-reads serial, type, model and firmware before each write (`cc/coordinator.py:2366-2470`). #893 offers about 60 settings the same way. That doesn't scale.
- The wiki itself says that applying its rule fully would "make essentially the entire control surface a violation" (`wiki/README.md:392`), and that no list of the write paths "has survived a review round" (`:236`).

Cloud-only isn't the safe choice it is taken for. It sends the same value to the same inverter through a server, and local-only owners get an error.

#### New policy

**P1. Risk decides first.**

| Class | Meaning | Examples |
|---|---|---|
| ROUTINE | Reversible, bounded, no interruption. The owner changes it on the display in normal use | SOC and voltage limits, charge and discharge current, charge power, schedules, peak shaving, smart load, AC couple thresholds, generator charge limits |
| DISRUPTIVE | Can drop loads, restart the inverter or start a machine | Operating mode (H21 bit 9), PV input mode (H20), system type (H112, every write restarts), EPS voltage and frequency (H90/H91), off-grid mode, generator start on the GridBOSS (H225) |
| INSTALLER | Protection, grid code, battery chemistry, identity | Grid limits and trip times, battery type (H0), N-PE (H226), reset bits (H11), factory and firmware |

**P2. Evidence decides second,** per setting and profile:

| | Proven here | Expected (baseline, nothing against it) | Meaning or unit disputed | Refused or refuted |
|---|---|---|---|---|
| ROUTINE | write | **write** | read only, with the issue number | absent |
| DISRUPTIVE | write | off by default, owner enables it | read only | absent |
| INSTALLER | read only | read only | read only | absent |

Examples of "disputed": H66 on off-grid models (percent or kW, #817), the high byte of H20 on LXP-LB-BR (#798). Examples of "refused": H233 on CEAA.

**P3. Every write passes the same checks,** in one function in the library, `device.write(key, value)`:
1. The value is inside the limits.
2. Read the current raw value. If it doesn't decode to a legal value of this setting, refuse. This catches a wrong unit or address: a schedule word that decodes to 47:81 isn't a schedule.
3. Bits are changed by read-modify-write under the bus lock.
4. Write, read back, report the route.

**P4. Let hybrid mode prove the mapping by itself.** With both connections, the local raw value and the portal value of the same setting can be compared on the owner's own unit. If a non-zero value agrees, and agrees again after it has changed, address and unit are confirmed for that profile. Record it in diagnostics. This replaces most hand-collected tables. It would probably have caught #476: with green mode on, the portal says true while the local bit 8 says false.

**P5. Evidence is data.**

```toml
# evidence/EG4_OFFGRID-54-CEAA.toml
[[unit]]
model = "EG4-15KXP"; type_code = 54; firmware = "ceaa-0709"; source = "eg4_web_monitor#893"

[unit.settings]
ac_charge_schedule       = { registers = "H68-H73",   how = "modbus+display" }
charge_current_limit     = { registers = "H101",      how = "modbus+display" }
system_type              = { registers = "H112",      how = "display+modbus", note = "every write restarts the inverter" }
```
A test checks each line against the baseline. New proof is a data change, which is what the reporter of #893 asked for: "one line in a table and not new code". Leave the serial number out; the issue body contains one.

**P6. Evidence covers the firmware line and type code,** not one unit and not one firmware version, until a report says otherwise. The image decides what a register means, and owners update.

**P7. Unknown models aren't locked.**
- Keep the last family that was detected. In #767 the entry still held `EG4_HYBRID` while the code dropped the controls.
- If there is none, offer: "This model isn't known yet. Enable basic controls?" It opens ROUTINE settings only, with P3, and shows how to send a report.
- Recognise type code 0 by the combination of H0/H1 and firmware. #767 supplies it: H0/H1 = 6822/1, AAAA-221D. Five settings have daily use over weeks, and forced discharge down to the SOC limit shows in the power graph.

**P8. No silent loss.** A release test compares the capability table of the last stable version with the candidate. Each control that disappears needs a recorded harm or a firmware refusal, and a line in the changelog. Without it the build fails.

**What risk remains.** Under P2, a wrong address on an untested model can change a different setting. The checks reduce that; they don't remove it. ROUTINE holds only settings that the owner can already change on the display, and P3 step 2 rejects many wrong addresses. Limits still matter: battery voltage and current limits need the battery's range, not only the register's. A wrong single bit passes step 2. So new **bit** mappings need one vendor source or one owner toggle before they ship, which is the actual lesson of #476.

#### First unlocks under this policy

| Setting | Registers | Models | Basis |
|---|---|---|---|
| AC charge schedule, all windows | H68-H73 | CEAA; also CHAA | #893, #760 |
| AC first schedule | H152-H157 | CEAA | #893 |
| Generator charge schedule | H256-H259 | CEAA | #893 |
| Charge and discharge current | H101, H102 | CEAA | #893 |
| Cut-off voltages | H100, H169 | CEAA | #893 |
| AC charge start and stop voltage | H158, H159 | CEAA | #893 |
| System charge limits | H227, H228 | CEAA | #893 |
| Smart load voltages and PV power, switch | H213, H214, H217, H179 bit 13 | CEAA | #893. The three numbers need library definitions first; today they exist only as cloud calls |
| AC charge current, a new control | H168 | CEAA, CHAA | #893, #760 (current measured by the BMS) |
| AC charge stop SOC | H161 | CHAA | #760 (charging stopped at the set value). #893 didn't test it on CEAA |
| The five settings of #767 | H105, H21 bit 10, H83, H84, H85 | AAAA-221D | #767. The end time itself was never reached in the recorded days. Registers are the library's mapping; the issue names the settings |

### 3.3 The instructions that cause it

The full list of 32 quotes with replacement text is in §2.5. The pattern behind them:

1. **Absence of proof is treated as proof of danger.** "A register's absence from this table is not a clearance."
2. **The bar was written for firmware researchers and applied to owners.** Showing a value on the inverter's own display counts as the lowest grade, because "a front panel is neither" vendor control nor portal (`wiki/40-hardware/registers.md:478`).
3. **Evidence expires.** "Evidence from CHAA-0606 does not transfer to other firmware" (`open-questions.md:106`).
4. **The rule exists in eight places,** each a little stricter.
5. **Writing things down costs more than fixing them.** Five steps per fact, nine grades, four rungs, a 3 394-line log. In the write page, 71 of 89 line references point to other code.
6. **The documentation gained authority over the product.** "No new live test is authorized by this evidence checklist."

**Replacement for AGENTS.md** (about 120 lines in total, from 427):

```markdown
## Changing settings that write to an inverter
- The library decides what may be written: risk class, then evidence. Don't add a second gate in the integration.
- ROUTINE settings are writable unless the meaning is disputed or the firmware refuses them. "Nobody tested this" is not a reason to block.
- A new bit mapping needs one source: a vendor document, the portal, or one owner toggle.
- Never remove a working control without a recorded harm or a firmware refusal.
- An owner's report with before, after and restored values is evidence. Add it to evidence/ and thank them.

## Docs
- Update the page that owns the fact, in the same pull request. No log entry, no grades, no line numbers.
- Commit and push only when the user asks.
```

Keep from the old text: the test and tooling section, unique-ID rules, coding conventions, and "a refuted bit stays blocked".

### 3.4 Upgrade from 3.6 to 4.0

**Rule: an owner who changes nothing sees nothing change.**

| Area | What happens | Visible? |
|---|---|---|
| Config entry | Version 3.2; 3.5.1 and later can still load it | No |
| Inverter, GridBOSS, station entities | Same unique IDs. A snapshot test over all recorded devices proves it | No |
| Batteries | Handles and aliases (§1.9) | No. Repairs appear only for duplicates |
| Battery-bus entries | Keep working; a repair offers to join them to a station | Optional |
| Controls | More of them on off-grid and unknown models. DISRUPTIVE ones that exist today stay enabled; new ones start disabled | Yes, in the changelog |
| Writes that were cloud-only | Go local first, as on hybrids | In the log and as a `last_write_route` diagnostic |
| Settings | Same options. `allow_basic_controls` for unknown models is new | Only for those |
| Version 1 and 2 entries | Keep the existing migration. Fix the unused `family` key as `device-families.md` proposes: store the type code after two equal reads | No |

Breaking changes worth making, because they fix something: none for entity IDs. For library users, the old tables (`REGISTER_TO_PARAM_KEYS` and its relatives) stay importable with a deprecation warning for one minor version.

What 4.0 should **not** contain: renamed entities for neatness, a new domain, a second HACS repository, a YAML-generated register map, or a rewrite of the coordinator at the same time.

#### Order of work

| Step | Content | Gate to the next step |
|---|---|---|
| 0 | 3.6.x: fix the errors of §2.1. Add the #893 and #767 evidence. Decide the type-code-0 rule | The #767 owner can leave beta.3 |
| 1 | Library: baseline, overlays, profile. Old tables generated | Equality tests pass (§3.1) |
| 2 | Library: one `write()` with risk and evidence | Capability comparison shows no loss |
| 3 | Integration: use profiles; delete `control_families.py` and register numbers | Entity snapshots equal |
| 4 | Library: `pylxpweb.batteries` with serial check, nullable values, register 27 check | Tests 4, 5 and 11 of §1.11 |
| 5 | Integration: pack records and migration | Tests 1-3 and 7-9 |
| 6 | RS485 as a source, match step, battery-only entry, wrong-form hint | Tests 6 and 10; one owner with both sources confirms the match step |
| 7 | Documentation cleanup, with the v4 text | Link test passes |
| 8 | Beta, release | Upgrade and downgrade tried on recorded 3.5.2 and 3.6 registries |

Steps 1-3 and 4-5 don't depend on each other. Each step can ship as a 3.x beta, which is safer than one large 4.0 switch.

## 4. Risks

| Risk | Likelihood | Effect | Mitigation |
|---|---|---|---|
| The serial check rejects a real serial format | Medium | That pack falls back to its slot, as in 3.6 | Collect serial shapes in a beta; the handle doesn't change |
| Wrong RS485 match confirmed by the owner | Low | Two packs swap values | Show the compared values; allow undo; ask again when the cycle count jumps |
| A ROUTINE write hits a wrong address on an untested model | Low | A different setting changes | P3, P4, limits; report link in the error |
| RS485 polling disturbs the battery's link to the inverter | Unknown; one forum report | Inverter loses battery data | Warning in the flow, slow default interval, free port only |
| Home Assistant changes the registry again | Low in the near term | Migration code breaks | Only non-deprecated calls: `via_device_id`, `new_identifiers`, `new_config_entry_id` |
| 3.6 misreads aliased devices after a downgrade | Unknown | A device looks removable | Test 8 in §1.11 |

## 5. Open questions for the maintainer

1. **Type code 0 (#767):** may H0/H1 plus firmware identify a model? I recommend yes. The reporter supplied the last item, registers H125-H249, on 2027-01-01.
2. **#836 duplicates:** is "keep the current one, offer the older one" the right default? The alternative is to continue the older history automatically.
3. **Reach of #893:** apply it to all CEAA 12000XP units (my recommendation), or only to ceaa-0709?
4. **Battery-only entry under the EG4 name:** acceptable, or is a different title wanted in the add dialog?
5. **Wiki:** keep `llmwiki/` at about a quarter of its size, or move its facts into the register baseline and `docs/` and close it? I recommend keeping hardware and portal knowledge, and dropping process, log and grades.

## 6. Method and limits

- I read the code, the issues named here with their comments, and the Home Assistant wheels. I ran four small read-only scripts: battery decoding and the register-27 search, register table counts, control policy counts, and the serial check.
- Nothing was tested on hardware, in Home Assistant, or with a real registry file. No test suite was run.
- I read `device-families.md` as the project's own analysis and did not repeat its firmware traces.
- #893 and #767 are each one owner's report. I took their values as stated.
- The web search found no HACS integration that reads EG4 batteries over RS485. There is an ESPHome component, [RAR/esphome-eg4-bms](https://github.com/RAR/esphome-eg4-bms). A search can miss things.
- No code, existing document or git state was changed. Only this file was added.
