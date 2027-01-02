# Configuration

Full configuration reference for EG4 Web Monitor.

## Adding a second connection to an existing installation

When you finish adding a cloud plant or local device whose serial already belongs
to an existing installation, setup offers to convert that installation to hybrid.
Confirm to keep its existing entities, settings and options while adding the
complementary connection. Declining leaves the existing installation unchanged.

If the devices overlap several entries or include local devices outside the
matching plant, setup stops automatic conversion. Reconfigure the appropriate
existing installation and resolve duplicates before trying again. Matching uses
known device serials; identical display names do not establish a match.

## Connection Types

The integration supports five ways to reach your inverter equipment. The connection
*type* is derived automatically from what you configure — you do not choose it
upfront.

| Connection type | Description | Default update speed | Internet required |
|---|---|---|---|
| **Cloud API (HTTP)** | Connect via the EG4 or Luxpower cloud service | 120 seconds | Yes |
| **Local Modbus TCP** | Direct RS485 connection via adapter | 5 seconds | No |
| **WiFi dongle** | Direct connection via the inverter's WiFi dongle | 30 seconds | No |
| **Serial Modbus (USB/RS485)** | Direct USB-to-RS485 serial connection | 5 seconds | No |
| **Hybrid** | Local polling + cloud for DST sync & quick charge | Local transport's rate | Yes (cloud features) |

- **Cloud credentials only →** HTTP mode (120 s polling).
- **Local device(s) only →** Local mode (5 s for Modbus TCP and serial, 30 s for
  the WiFi dongle).
- **Both cloud and local →** Hybrid mode (polls at the local transport's rate,
  plus cloud-only features such as DST sync and quick charge).

Every one of these is a default defined in
`custom_components/eg4_web_monitor/const/config_keys.py` and is adjustable in the
integration options.

### Batteries Only (No Inverter — RS485 / Modbus TCP)

Choose **Batteries Only (No Inverter — RS485 / Modbus TCP)** from the initial
setup menu when monitoring standalone EG4 batteries with **no EG4/Luxpower
inverter and no cloud account** (or when adding a dedicated RS485 battery bus
alongside an existing installation).

Provide the RS485-to-Modbus-TCP bridge host, TCP port (default 502), an optional
custom bank name, and a polling interval (default 30 seconds). Leave **Unit IDs**
blank (or enter `auto`) to auto-discover responding packs (units 1–16), or enter
explicit comma-separated addresses from 1 through 247 (broadcast address 0 is
rejected). Options update polling and complete-topology attestation; Reconfigure
updates the endpoint, bank name, and unit list.

Use a dedicated RS485 channel with no other active Modbus master. The integration
reserves that host and port against its inverter polling and discovery clients.
The hardware evidence in [#574](https://github.com/joyfulhouse/eg4_web_monitor/issues/574)
covers Indoor Wall Mount firmware Z02T11 with stable DIP addresses 1, 2 and 3;
garbage or duplicate BMS serial strings returned over RS485 are automatically
rejected while valid serials are surfaced in entity attributes.

A batteries-only entry creates:
- **A standalone Battery Bank device** reporting bank-wide voltage, aggregate
  current, power (W), total & remaining capacity (Ah), capacity-weighted SOC
  (when known for all packs), bank minimum/maximum cell voltage, cell voltage
  delta, maximum temperature, and online battery count.
- **One device per configured battery unit** with pack voltage, current, SOC,
  SOH, capacity, cycle count, temperatures, and per-cell voltage/temperature
  sensors (individual cell and NTC channels are disabled by default and can be
  enabled per entity).

By default, master pack per-unit SOC and remaining capacity remain unknown
unless you explicitly enable **All physical packs on this bus are listed**
(`battery_topology_complete`) in setup, Reconfigure, or Options — which asks
`pylxpweb` to verify register-27 modulo-65536 bank capacity consistency before
exposing reconstructed master SOC and remaining capacity. No battery writes are
available.

When an inverter is also present, these direct devices coexist with
inverter-reported battery devices without duplicating or overwriting inverter
CAN/cloud entities.

### Cloud API (HTTP)

The easiest setup. Uses your EG4 or Luxpower account credentials to communicate
with that company's cloud servers. No additional hardware is needed and it works anywhere with
internet, at the cost of a 120-second default update interval and a dependency on
those servers.

### Local Modbus TCP with a Waveshare RS485 adapter

For faster updates and local-only operation, connect directly to your inverter
using an RS485-to-Ethernet adapter such as the Waveshare RS485 to ETH (B).

#### Hardware

The following is the tested and validated setup. Other RS485 adapters and cables
may work, but this is what we recommend:

- **RS485 to Ethernet adapter** — choose one:
  - **Waveshare 2-CH RS485 to ETH** — 2 channels (~$25)
  - **Waveshare 4-CH RS485 to POE ETH** — 4 channels, PoE (~$45) — best for
    multiple inverters
- **RS485 cable** — 2-wire twisted pair:
  - a spare CAT5/CAT6 pair, or
  - shielded RS485 cable (recommended for long runs)
- **Ferrule crimping tool** — for clean, reliable RS485 terminal connections
- **Ethernet cable** — adapter to network
- **Network switch** — any managed switch works

> The 4-channel PoE version lets you connect multiple inverters or other RS485
> devices (such as energy meters) to a single adapter and powers it over
> Ethernet — no separate power supply needed. For cable runs over 50 feet, use
> shielded cable to reduce interference.

> If your inverter has an auxiliary DC power output, you may be able to power
> the adapter from it instead of a separate supply. Check your inverter's manual
> for the terminals, polarity, voltage and current rating, and confirm the
> voltage is within your adapter's input range, before connecting anything —
> miswiring power into an RS485 or BMS terminal can damage both devices.

#### Wiring

```
EG4 Inverter RS485 Port          Waveshare RS485 to ETH (B)
┌─────────────────────┐          ┌─────────────────────┐
│  RS485-A (Pin 1) ───┼──────────┼── A+ (Terminal)     │
│  RS485-B (Pin 2) ───┼──────────┼── B- (Terminal)     │
│  GND (Pin 3) ───────┼──────────┼── GND (Terminal)    │
└─────────────────────┘          └─────────────────────┘
                                         │
                                         │ Ethernet
                                         ▼
                                   Your Network
```

> On EG4 18kPV inverters, the RS485 port is labeled "BMS/Meter" and is on the
> bottom of the inverter. Use pins 1 (A), 2 (B), and 3 (GND).

#### Waveshare adapter settings

1. Connect the adapter to your network via Ethernet.
2. Open the web configuration at `http://192.168.1.200` (default IP).
3. Configure:
   - **Network:** static IP (e.g. `192.168.1.100`), subnet `255.255.255.0`,
     gateway = your router IP.
   - **Serial port:** baud `19200`, data bits `8`, stop bits `1`, parity `None`.
   - **Working mode:** `TCP Server`, local port `502` (standard Modbus TCP).
   - **Protocol:** `Modbus TCP <--> RTU`. The integration speaks standard
     Modbus TCP, so the adapter must convert it to Modbus RTU for the inverter.
4. Save and restart the adapter.

> **Multi-channel adapters (2-CH / 4-CH):** configure every channel you use,
> and give each one its **own unique static IP** — do not reuse the example
> address above for every channel. Use Waveshare's VirCom tool to find each
> channel's current address. In Home Assistant, add each channel as a separate
> **Local Modbus TCP** device using that channel's IP and port `502`.

#### Home Assistant side

During setup, select **Local Modbus TCP (RS485 adapter)**, then enter the
adapter's IP (e.g. `192.168.1.100`), port `502`, unit ID `1` (default for most
inverters), your inverter's serial number, and inverter family.

### Serial Modbus (USB/RS485)

Connect directly to your inverter using a USB-to-RS485 adapter (FTDI, CH340, or
CP2102-based) plugged into the host running Home Assistant — no network adapter
needed. Wire the RS485 cable to the inverter's Modbus port using the same wiring
as the Waveshare setup above.

During setup, select **Local Device → Serial (USB/RS485)**, choose your serial
port from the dropdown (RS485 adapters are prioritized) or enter a path
manually, and the integration auto-discovers the model and serial number.

> **Docker/HAOS:** you may need to pass the USB device through to your container.
> For Docker, add `--device /dev/ttyUSB0:/dev/ttyUSB0` to your run command. For
> HAOS, USB devices are typically auto-detected.

#### ESPHome serial proxy

Requires Home Assistant 2026.11.0 or newer. An RS485 adapter wired to an ESPHome
device can stand in for a USB adapter. In the manual-entry step, enter the port as
`esphome://<host>:6053`. These ports run on Home Assistant's own Modbus library
(`modbus_connection`) rather than pymodbus, which cannot open them. Home Assistant
ships that library from 2026.9 with its `modbus` integration. These ports also
need ESPHome's client library (`aioesphomeapi`), which this integration does not
install; Home Assistant installs it when its ESPHome integration is set up.
Rolling back means removing the device and adding it
again as a USB serial or Modbus TCP device; there is no setting to switch an
`esphome://` port back to pymodbus. Downgrading the integration (or pylxpweb) to
a version without `esphome://` support leaves such a device unable to connect
until it is re-added as a USB serial or Modbus TCP device.

#### Home Assistant's shared Modbus connections

A device that runs on `modbus_connection` (an `esphome://` port today) uses Home Assistant's shared connection for that link,
so other integrations that use the same Modbus device take turns on one
connection instead of colliding. The connection closes when the last
integration holding it unloads. If another integration already holds the same
device with different link settings (baud rate, parity, stop bits), this
integration logs a warning and keeps its own connection.

A shared connection has one request timeout for every integration on it. Home
Assistant opens it with `modbus_connection`'s 10-second default. With
`modbus-connection` 4.12.0 or newer installed, this integration asks the link
for its own configured timeout and the link uses the longest timeout any
integration asks for. Supported Home Assistant releases include this timeout
negotiation API.

Modbus TCP gateways and USB serial adapters keep using pymodbus and their own
connection, exactly as before.

### WiFi dongle

If your inverter has a WiFi dongle on your local network, connect directly to it
on port 8000. You need the dongle's serial number (on its sticker).

> Some newer dongle firmware versions block port 8000 for security. If the
> connection fails, use the Modbus or Cloud API method instead.

### Hybrid

Combines local polling (Modbus, dongle, or serial) for fast sensor updates with
the Cloud API for cloud-only features. Best for users who want fast local
updates and also need DST auto-sync and quick charge control. Battery data is
available via all local connection types — cloud is not required for battery
monitoring.

## Adding the Integration

1. Go to **Settings → Devices & Services** → **Add Integration**.
2. Search for **EG4 Web Monitor** and select it.
3. Choose a starting point:
   - **Cloud (HTTP):** enter your EG4 or Luxpower credentials (username, password,
     server), select your station, and optionally add a local device to create
     a hybrid connection. Choose the server where you have your account: EG4
     (`monitor.eg4electronics.com`), Luxpower US (`us.luxpowertek.com`), Luxpower EU
     (`eu.luxpowertek.com`), or type another address. It has to start with `https://`,
     because your password would be sent unencrypted otherwise. An entry that already
     uses an `http://` address keeps it.
   - **Local Device:** choose Modbus TCP, WiFi Dongle, or Serial; enter the
     connection details. The model and serial number are auto-detected.

## Reconfiguration

To change settings, open **Settings → Devices & Services**, find **EG4 Web
Monitor**, click the **⋮** menu → **Reconfigure**, and choose:

- **Update Cloud Credentials** — change username, password, server, or station.
- **Change Device IP Address** — choose a configured WiFi dongle or Modbus TCP
  device and enter its new IP address. The integration reads the device serial
  at that address using the existing connection settings. Only a match saves
  the new address. Ports, unit IDs and device identities stay unchanged.
  Serial RS485 devices and dongles missing a stored dongle serial are not offered.
  If two devices have swapped addresses, first give one a temporary unused
  address in your router. The flow will not take an endpoint already in use.
  Loaded entries reload automatically; an entry waiting for setup uses the
  changed address on its next retry or manual reload.
- **Add Local Device** — add a Modbus, dongle, or serial connection (upgrades
  HTTP → Hybrid).
- **Remove Local Device** — remove a local transport.
- **Detach Cloud** — switch from Hybrid to Local-only mode.

Existing automations and dashboards are preserved.

> **Changing stations:** if you switch to a different station/plant, entity IDs
> change to reflect the new station's devices. Automations and dashboard cards
> referencing the old IDs need updating, and history from the old station stays
> but is no longer connected to the new entities. Changing only credentials for
> the same station leaves entity IDs unchanged.

## Configuration Options (Refresh Intervals)

After setup, click **Configure** on the integration to customize:

- **Modbus / Serial Update Interval** — 3–300 seconds (default: 5 seconds).
- **WiFi Dongle Update Interval** — 5–300 seconds (default: 30 seconds; dongle reads take ~8–10 s).
- **HTTP / Cloud Polling Interval** — 60–600 seconds (default: 120 seconds).
- **Parameter Refresh Interval** — how often to sync configuration settings
  (5–1440 minutes). Default: 60 minutes.
- **Data Validation** — toggle canary checks and energy-monotonicity guards on
  incoming local readings. Default: **off** (automatically enabled during setup
  only when a WiFi dongle transport is configured; shown when a local transport
  is present).
- **Modbus Read Block Size** — shown when a local (Modbus/dongle/serial)
  transport is configured. **Conservative** (default) keeps the small grouped
  register reads every dongle and firmware supports; **Fast** reads up to 120
  registers per request (~4 fewer round-trips per poll) for tooling that polls
  at 15 s. Older dongle firmware that only supports ~40-register reads
  automatically latches back to conservative reads without interrupting polling
  (#254).

> Lower sensor intervals give faster updates but increase network/API load. For
> wired local connections, 5 seconds is recommended; the WiFi dongle cannot
> sustain much below its 30-second default; for the cloud API, the 120-second
> default balances responsiveness with server load.

If you change settings directly on the EG4 or Luxpower website (not through Home Assistant),
parameter data such as working-mode switches may take up to the parameter
refresh interval to update. Press the refresh-data button to force an immediate
parameter sync.

### Share this model

**Configure > Share this model** helps us recognize inverter models that the
integration shows with a wrong name or wrong sensors, or doesn't know yet. The entry
appears once the inverter's parameters, type code and firmware version have been read
completely and fit together.

It shows a link to a form on GitHub and the answers that the link fills in: firmware
version, type code, `HOLD_MODEL`, power rating code, the number of PV inputs that the
integration assumes, the connection type, the `pylxpweb` version and, with a cloud
connection, the model name from the portal. You add the model from the sticker and the
number of MPPTs (independent PV inputs).

The integration sends nothing itself. The form is public and needs a GitHub account.
The prefilled answers contain no serial number, password or station name. The model name
is text from the portal, so it is left out if it contains a serial number of your devices
or your station's name, or looks like another serial number or an address. The dialog
shows all answers before you open the link. If you attach a file, check it first.

## Entities and Controls

### Switches

- **Quick Charge** — start/stop battery quick charging. Works in all modes
  (local, hybrid, and cloud) since #251. On the EG4 Off-Grid family, LOCAL
  control requires a detected 6000XP (type 38), matching `ccaa-1515` local
  firmware and a WiFi dongle. HYBRID uses cloud control. After a timeout,
  check the inverter before retrying because the charge may have started.
- **Battery Backup (EPS)** — enable/disable emergency power supply mode.
- **Daylight Saving Time** — enable/disable DST for station time sync.
- **Charge Last** — flip PV surplus to charge the battery last (register 110
  bit 4, all modes; #177).
- **Share Battery** — per-inverter shared-bank toggle for multi-inverter systems
  (register 110 bit 3; disabled by default as a niche feature; #306).
- **Working modes** — AC Charge, PV Charge Priority, Forced Discharge, Peak
  Shaving, Battery Backup Control.
- **Grid sell-back controls** (grid-tied families only — EG4_HYBRID / LXP) —
  **Grid Sell Back** and **Export PV Only** (#135), and **Fast Zero Export**
  (#274). Off-grid XP units have no export to suppress, so these are not created
  there.
  > **EG4 Off-Grid family (12000XP/6000XP):** the **Forced Discharge**,
  > **Peak Shaving**, **Grid Sell Back**, **Export PV Only**, and **Fast Zero
  > Export** switches are not created — these grid-parallel functions are inert
  > on the no-sellback SNA platform (PR #220 / #197 adjudication). If you had
  > them from an earlier version, a Repairs issue explains the removal.

### Selects

- **Operating Mode** — Normal or Standby.
- **Mode** on each GridBOSS smart port device — Unused, Smart Load, or AC Couple.
  Unused is readable but setting it from Home Assistant is blocked for safety.
  See [GridBOSS smart port devices](#gridboss-smart-port-devices).
- **Based On** (Time or SOC/Volt) and the other per-port settings — see
  [Smart port settings](#smart-port-settings).
- **Battery Charge Control** / **Battery Discharge Control** — regulate the battery
  by **SOC** (closed-loop, default) or **Voltage** (open-loop). See
  [Battery control mode](#battery-control-mode-soc-vs-voltage) below.

### Numbers

- System Charge SOC Limit (%)
- AC Charge SOC Limit (%) — grid-tied families only; on the EG4 Off-Grid family
  it is replaced by **AC Charge Start Battery SOC** and **AC Charge End Battery
  SOC** (%) (registers 160/161, enabled by default; #332)
- AC Charge Start Battery SOC (%) — also created on EG4 hybrid inverters
  (FlexBOSS/18kPV family), where register 160 starts grid charging whenever
  battery SOC is below it, alongside AC Charge SOC Limit as the stop
  threshold (writes cap at 90%; #331/#488). 18kPVs that report themselves as a
  Luxpower inverter (type code 44, FAAB-27 firmware) have it too, but changing
  it there needs the cloud (#859)
- On-Grid SOC Cut-Off (%), Off-Grid SOC Cut-Off (%)
- System Charge Voltage Limit (V), AC Charge Start / End Voltage (V),
  On-Grid / Off-Grid Cut-Off Voltage (V) — voltage-mode limits (see below)
- Stop Discharge Voltage (V) — the voltage-regime counterpart of the Forced
  Discharge SOC Limit (register 202; all modes)
- AC Charge Power (0.1 kW increments)
- PV Charge Power
- PV Start Voltage threshold
- Grid Sell Back Power (kW cap) — grid-tied families only (register 103; #135)
- Grid Peak Shaving Power (not on the EG4 Off-Grid family — see the working
  modes note above)
- Grid Peak Shaving Power 2 (kW; the portal's "Grid Peak-Shaving Power 2"),
  Grid Peak Shaving SOC 1 / SOC 2 (%; the portal's "Start Peak-Shaving SOC
  1/2") and Grid Peak Shaving Voltage 1 / Voltage 2 (V; the SOC pair's
  voltage-mode counterparts) — the rest of the daily peak-shaving set,
  same grid-tied families as Grid Peak Shaving Power (#592). The SOC pair is
  gated by the discharge battery-control mode like the cut-offs below and the
  voltage pair by its voltage counterpart; Power 2 is refused while Peak
  Shaving mode is off, exactly like Power 1
- Forced Discharge Power (kW) and Forced Discharge SOC Limit (%) (not on the
  EG4 Off-Grid family)
- Start Discharge Power Threshold (W) — CT-equipped grid-tied inverters, all
  modes; and **Start Charge Power Threshold** (W) — LOCAL/HYBRID only, disabled
  by default (the cloud has no parameter name for it) (#272)
- Quick Charge Duration (minutes) — sets the next start duration on off-grid
  and cloud-only systems. The supported LOCAL 6000XP accepts 1–60 minutes.
  Use Quick Charge Remaining to follow the countdown in whole minutes.
  On supported grid-tied local systems, edits can adjust an active charge.
- Battery Charge Current
- Battery Discharge Current

### Battery control mode (SOC vs Voltage)

Two selects — **Battery Charge Control** and **Battery Discharge Control** — set how
the inverter regulates the battery: by **State of Charge** (closed-loop, the default
and existing behavior) or by **Voltage** (open-loop, for lead-acid or no-BMS packs).
They mirror the inverter's own setting (register 179, bit 9 = charge, bit 10 =
discharge; `0` = SOC, `1` = Voltage), so **changing a select writes to the inverter**
— and the inverter propagates the change to every unit in a parallel group.

To reduce clutter, the limit entities for the **active** mode are enabled by default
and the other mode's limits are created but disabled. (Changing a select only sets
this initial default; Home Assistant keeps any manual enable/disable you make, so
enable any disabled limit yourself if you want it.)

Some EG4 web UI labels differ from the Home Assistant entity names — match them here
(or by the **EG4 param key**, shown on the EG4 cloud *Parameter Read* page):

| EG4 web UI label | Home Assistant entity | Reg | EG4 param key | Enabled by default when |
|---|---|---|---|---|
| — | **Battery Charge Control** (select) | 179·b9 | `FUNC_BAT_CHARGE_CONTROL` | always |
| — | **Battery Discharge Control** (select) | 179·b10 | `FUNC_BAT_DISCHARGE_CONTROL` | always |
| **System Charge Volt Limit(V)** | System Charge Voltage Limit | 228 | `HOLD_SYSTEM_CHARGE_VOLT_LIMIT` | Charge = Voltage |
| **Back Up Volt(V)** | AC Charge End Voltage | 159 | `HOLD_AC_CHARGE_END_BATTERY_VOLTAGE` | Charge = Voltage |
| — | AC Charge Start Voltage | 158 | `HOLD_AC_CHARGE_START_BATTERY_VOLTAGE` | Charge = Voltage |
| — | System Charge SOC Limit | 227 | `HOLD_SYSTEM_CHARGE_SOC_LIMIT` | Charge = SOC |
| — | AC Charge SOC Limit | 67 | `HOLD_AC_CHARGE_SOC_LIMIT` | Charge = SOC |
| — | On-Grid Cut-Off Voltage | 169 | `HOLD_ON_GRID_EOD_VOLTAGE` | Discharge = Voltage |
| — | Off-Grid Cut-Off Voltage | 100 | `HOLD_LEAD_ACID_DISCHARGE_CUT_OFF_VOLT` | Discharge = Voltage |
| — | On-Grid SOC Cut-Off | 105 | `HOLD_DISCHG_CUT_OFF_SOC_EOD` | Discharge = SOC |
| — | Off-Grid SOC Cut-Off | 125 | `HOLD_SOC_LOW_LIMIT_EPS_DISCHG` | Discharge = SOC |

> EG4 web UI labels are filled in where confirmed; **—** means the exact EG4 wording
> isn't mapped yet — cross-reference by param key or register. To contribute a
> confirmed label, open an issue or PR.

**Periodic balancing (Voltage mode):** set **Battery Charge Control** to *Voltage*,
then raise **System Charge Voltage Limit** (the absorption/balance target) and
**AC Charge End Voltage** — EG4's *"Back Up Volt(V)"*, the battery voltage at which
grid/AC charging stops. Both are writable and automatable from Home Assistant.

### Time entities (schedule windows)

Native Home Assistant **time** entities expose the portal's working-mode schedule
windows, so automations can reshape charging/discharging windows instead of
editing them in the EG4 or Luxpower portal. Seven schedule families are supported, each
with up to three windows × (start, end):

| Schedule | Windows | Availability |
|---|---|---|
| **AC Charge** | 3 | all control-capable families (#277) |
| **AC First** | 3 | EG4 Off-Grid (SNA) family only |
| **Forced Charge** | 3 | grid-tied families |
| **Forced Discharge** | 3 | grid-tied families |
| **Peak Shaving** | 2 | EG4_HYBRID family |
| **Generator Charge** | 2 | EG4_HYBRID and EG4 Off-Grid families |
| **Off-Grid** | 3 | EG4_HYBRID family |

Values follow parameter polling, so changes made in the EG4 or Luxpower portal appear in
Home Assistant; LOCAL/HYBRID write the packed register directly while cloud uses
the portal's named parameters. Whether a schedule is *honored* is still governed
by the matching enable switch (e.g. the AC Charge switch, register 21 bit 7).

> **All schedule time entities are created disabled by default** (#312). They
> serve a limited automation use case and add entity noise for most installs.
> Enable the specific windows you automate from **Settings → Devices & Services
> → Entities**. Entities you have already enabled keep their state.

### GridBOSS smart port devices

**Mode is configuration, not load pause/resume.** Issue
[#629](https://github.com/joyfulhouse/eg4_web_monitor/issues/629) reports that
setting a port to **Unused** also clears its separate **Smart Load N Enable**
flag. Returning to **Smart Load** does not restore that flag. The mode select
and status sensor report the configured mode, not whether the load is enabled
or delivering power, so reading them back cannot detect this condition.

Home Assistant rejects **Unused** writes before sending a device command, on
cloud, local, and hybrid connections. The value remains listed so a port
configured as Unused outside Home Assistant can still display its mode. Use
the EG4 or Luxpower portal for Unused configuration.

The separate enable flag is the **Smart Load Enable** switch on the port
device, which exists only with a local connection to the GridBOSS (see
[Smart port settings](#smart-port-settings)). On a cloud-only GridBOSS the
flag is set in the EG4 or Luxpower portal. Selecting **Smart Load** sets only the mode; it
does not turn on Smart Load Enable. This also applies when a port was
configured as Unused in the portal: check its enable flag before expecting it
to deliver power.

On **cloud-only** entries, each Smart Port device offers a read-only **Smart
Load Enable** binary sensor. It is disabled by default; enable it on the port
device to use it in automations. One cloud read per GridBOSS checks all four
flags on the parameter refresh interval, not on every power update. The flag
can therefore lag a portal change by a full interval. A failed read, missing
or invalid flag, or lost cloud runtime makes the affected sensor unavailable,
not off. After a failed request, the next poll at least two minutes later can
retry. Monitor unavailability separately. An enabled flag alone does not
mean the port is in Smart Load mode or delivering power.

**Recovery after an earlier Unused/Smart Load round trip:** check **Smart Load
Enable** for the affected port: the port device's switch with a local
connection, otherwise the EG4 or Luxpower portal. If that load should be running, turn it
back on and check the load's actual power. Merely selecting Smart Load again
does not repair the disabled flag. Replace automations that use Unused/Smart
Load as pause/resume; the Unused step now raises an error. With a local
connection, the Smart Load Enable switch is the replacement: on the unit the
smart port settings were built on, it switched the port's power at once.

Each of a GridBOSS's four smart ports is its own device, "Smart Port N
<GridBOSS serial>", connected via the GridBOSS. Every port device has the
same entities, and the port's mode decides which are enabled and what they
read:

| Entity | Unused | Smart Load | AC Couple |
|---|---|---|---|
| Mode (select) | enabled | enabled | enabled |
| Power, Power L1, Power L2 | disabled | Smart Load values | AC Couple values |
| Current L1, Current L2 ¹ | disabled | Smart Load values | AC Couple values |
| Smart Load Energy Today / Total | disabled | enabled | disabled |
| AC Couple Energy Today / Total | disabled | disabled | enabled |

¹ With a local connection, or on Cloud once the portal reports per-port
current for the GridBOSS.

- Power and current names don't include the mode, so new entities get IDs like
  `sensor.smart_port_1_<serial>_power_l1` whatever the port is set to.
- Energy has one pair of entities per mode, because each mode has its own
  firmware counter; one entity switching counters would corrupt the Energy
  dashboard's statistics.
- An entity that doesn't serve the port's current mode is disabled, and
  re-enabled when the port returns to that mode; the integration then reloads
  about 30 seconds later to add it. The change is made only after two
  consecutive confirmed GridBOSS status reads, or one read that confirms a mode
  you just set with the Mode select. Entities you disable yourself, or that
  Home Assistant's "disable new entities" setting disabled, are never
  re-enabled. An entity you re-enable yourself while its mode is inactive stays
  enabled until the port next returns to that mode.
- After you change a port's mode with the Mode select, the GridBOSS is read on
  every update (instead of once per transport update interval) until a read
  confirms the new mode, for up to 2 minutes. How quickly the GridBOSS applies
  the change itself varies.
- The Energy dashboard flags an energy entity that is disabled. If you add a
  port's energy to the dashboard, add the pair for the mode the port is in.
- The cross-port **Smart Load Power** / **AC Couple Power** totals stay on the
  GridBOSS device.

#### Smart port settings

With a local connection to the GridBOSS (LOCAL, or HYBRID with its dongle
or Modbus adapter configured), each port device also carries the settings the
EG4 or Luxpower portal shows for that port. They are read from and written to the
GridBOSS over the local connection only, so a cloud-only GridBOSS doesn't get
them.

| Setting | Type | Port mode |
|---|---|---|
| Smart Load Enable | switch | Smart Load |
| Grid Always On | switch | Smart Load |
| Power Shedding | switch | Smart Load |
| Based On (Time / SOC/Volt) | select | Smart Load |
| Smart Load Start / End SOC, Start / End Voltage | number | Smart Load |
| Shedding Start PV Power, Shedding Start / End SOC, Start / End Voltage | number | Smart Load |
| Smart Load Start / End Time 1–3 | time | Smart Load |
| AC Couple Enable | switch | AC Couple |
| AC Couple Start / End SOC, Start / End Voltage | number | AC Couple |
| AC Couple Start / End Time 1–3 | time | AC Couple |

- Like the port sensors, a setting for the other mode is disabled while the
  port is in this one, and re-enabled when the port changes mode.
- The SOC and voltage thresholds follow the **Battery Charge Control** /
  **Battery Discharge Control** options, like the inverter's limit controls:
  with SOC selected the voltage thresholds are disabled, and with Voltage the
  SOC thresholds. Smart Load and shedding thresholds follow Battery Discharge
  Control; AC Couple thresholds follow Battery Charge Control. Changing the
  option re-enables the other set. As with mode changes, a threshold you
  disable or re-enable yourself keeps your choice. These options select which
  controls Home Assistant displays; they do not establish which threshold
  the GridBOSS firmware applies. No effectiveness attribute is inferred from
  the inverter's control mode. Which mode the GridBOSS applies is not confirmed:
  in testing, the portal greyed a port's voltage fields while the inverter
  reported voltage control.
- A setting the portal greys out shows **unavailable**:
  - the Smart Load times unless Based On is Time;
  - the shedding settings unless Power Shedding is on.
- A setting also shows unavailable while the GridBOSS's local link is down or
  before its value has first been read.
- On the unit this was built on, turning **Smart Load Enable** on or off
  switched the port's power at once, including with Grid Always On set
  (observed, not documented by EG4).
- The four enables are read on every GridBOSS update (in HYBRID, every update
  that reads the GridBOSS over its dongle). The other settings are read on the
  **parameter refresh interval** (see
  [Configuration Options](#configuration-options-refresh-intervals)), so a
  change made in the portal or app can take that long to show up. A change
  made in Home Assistant shows immediately: each write is read back from the
  GridBOSS, and a value the GridBOSS doesn't keep raises an error.
- The mobile app also offers a combined "Time+SOC/Volt" option that the web
  portal doesn't. It isn't exposed here.

What each setting does is described in the GridBOSS user manual (§8.4 Smart
Load / AC Couple). As the manual describes them:
- A Smart Load port turns on above its start SOC or voltage (inside a time
  window when Based On is Time), and turns off below its end SOC or voltage.
- Power shedding also requires PV power of at least Shedding Start PV Power.
- Grid Always On keeps the port powered whenever the grid is present.

**Upgrading from earlier versions.** The per-port sensors used to sit on the
GridBOSS device, one set per mode (e.g.
`sensor.grid_boss_<serial>_smart_load_1_power_l1`). On the first load after
upgrading they move to their port devices and become that port's sensors,
keeping their entity IDs and history. Where a port had power or current
sensors for both modes, the one for the port's current mode becomes the port
sensor; until a confirmed status read says which mode that is, that port sensor
isn't created yet. If the port status hasn't read as valid for five minutes
(and at least three reads), as on some GridBOSS firmware it never does, the
mode the port's readings are reported under decides instead (Smart Load if
both are). That choice is provisional: when a confirmed status read later shows
the other mode, the two swap back, and the confirmed mode's sensor (with its
history) becomes the port sensor. The other one is left disabled rather than
deleted, and is not touched again: delete it from its entity settings if you don't need its
history. To switch to the new ID format, open the port device and choose ⋮ →
**Recreate entity IDs** (rename the device first if you want the IDs to use
your name). The same fixes a port sensor whose entity ID names the other mode:
a port that only ever had, say, a Smart Load power sensor keeps it when the
port is in AC Couple mode, so the ID still says `smart_load` while the sensor
shows AC Couple power. Its readings and history are right, and the log notes
it at info level once the port's mode is confirmed. Downgrading afterwards re-creates the old
per-mode sensors under new entity IDs without their history.

### Notable sensors

Beyond the standard power/voltage/current/energy sensors, 3.4.0 adds:

- **Operating State** — the operating-mode code decoded into a friendly enum
  (e.g. `Battery → Grid`, `Off-Grid (Battery)`), all modes (#262).
- **Off-Grid** (binary sensor) — whether the inverter is running disconnected
  from the grid, all modes (#262).
- **Fault Code** / **Warning Code** (diagnostic) — per inverter in LOCAL and
  HYBRID modes (the cloud API doesn't carry these fields).
- **Quick Charge Remaining** — the live quick-charge countdown in **seconds**
  (#251).
- **Smart Load Power** / **Grid Load Power** — the off-grid family's GEN-terminal
  split, surfaced in Cloud and Hybrid modes (#222). Smart Load Power also exists
  for other inverters, such as the 18kPV and FlexBOSS (#625). In Hybrid mode it
  comes from the portal about every 5 minutes there. On all inverters with a
  local connection in Hybrid mode, these values show unknown if the portal has had no current data from the inverter
  for 15 minutes.

The **Cloud Status** sensor (formerly "Status") reports the cloud
connection/health string; its entity ID is unchanged.

### Buttons

- **Refresh Data** — force a refresh for devices and batteries.

### Service actions

The integration registers these service actions (callable from **Developer
Tools → Actions** or automations). See each service's fields in the UI (defined
in `services.yaml`).

| Service | Description |
|---|---|
| `eg4_web_monitor.refresh_data` | Force an immediate refresh of all device data, bypassing the polling interval. Optional `entry_id` targets a single config entry (default: all). |
| `eg4_web_monitor.reconcile_history` | Backfill missing energy statistics from the EG4 or Luxpower cloud for gaps in your energy-sensor history (requires cloud/hybrid mode). Accepts `lookback_hours` or an explicit `start_date`/`end_date`, and an optional `entry_id`. |
| `eg4_web_monitor.import_historical_data` | Import plant-level daily energy history (PV yield, consumption, grid import/export, battery charge/discharge) from the EG4 or Luxpower cloud into Home Assistant long-term statistics as external statistics, selectable in the Energy dashboard. Idempotent, bounded to 2 years per call, with a `dry_run` preview. Requires cloud/hybrid mode (#73). See the README for a full walkthrough. |
| `eg4_web_monitor.fetch_events` | Fetch the portal's recent event log (faults, warnings, notices) for one device or a whole config entry, as response data. Requires cloud/hybrid mode. |
| `eg4_web_monitor.capture_evidence` | Return redacted data for a bug report, collected from what is already in memory. It reads and changes nothing on the inverter (#778). |

```yaml
# Force an immediate data refresh
service: eg4_web_monitor.refresh_data
data:
  entry_id: "abc123def456"
```

### Example entity IDs

*This section is the canonical user-facing description of how entity IDs are formed;
the README and the other guides link here rather than restating it.*

Home Assistant builds every entity ID by slugifying **the device name followed by
the entity name** — the integration does not set entity IDs itself. Device names
are `{model} {serial}` for inverters and GridBOSS, `Battery {serial}-{NN}` for
individual batteries, `Battery Bank {serial}`, `Parallel Group {name}`, and
`Station {name}`. Serial numbers are 10-character alphanumeric strings, so they
are not always all digits (e.g. `1234A56789`), and slugification lowercases them.

> **This describes the ID Home Assistant generates for a newly added entity — not
> necessarily the ID in your system.** Once an entity ID is assigned, HA keeps it:
> it does not change when the integration's naming changes. You may also have
> renamed entities yourself. Installations that predate a naming change can
> therefore hold older forms, including IDs with an `eg4_` prefix, indefinitely.
> **Always confirm against your own registry** in **Developer Tools → States**.

```yaml
# Inverter sensors
sensor.18kpv_1234567890_ac_power
sensor.18kpv_1234567890_battery_charge_power
sensor.18kpv_1234567890_state_of_charge
sensor.18kpv_1234567890_daily_energy

# Battery sensors (device name "Battery 1234567890-01")
sensor.battery_1234567890_01_state_of_charge
sensor.battery_1234567890_01_cell_voltage_delta
sensor.battery_1234567890_01_temperature

# Battery bank aggregates (device name "Battery Bank 1234567890")
sensor.battery_bank_1234567890_battery_bank_max_cell_temperature

# GridBOSS sensors (model reports as "Grid Boss", so the slug has an underscore)
sensor.grid_boss_5555555555_grid_power_l1
sensor.grid_boss_5555555555_load_power
select.grid_boss_5555555555_smart_port_1_mode

# Controls
switch.18kpv_1234567890_quick_charge
switch.18kpv_1234567890_battery_backup
select.18kpv_1234567890_operating_mode
number.18kpv_1234567890_system_charge_soc_limit

# Station-level control (device name "Station <your plant name>")
# UNVERIFIED — see the note below
switch.station_my_plant_daylight_saving_time
```

> The station DST switch above is **derived, not captured.** `EG4DSTSwitch`
> (`switch.py:1540`) is the one control that does not inherit the shared base
> classes — it is a direct `CoordinatorEntity` — and it is absent from the registry
> capture the other examples were checked against, so its ID has not been confirmed
> on a live system. It does set `_attr_has_entity_name = True` and return station
> `device_info`, so the slugification rule should apply, but a sound-looking
> derivation is exactly what produced an earlier wrong "correction" in this file.
> Check your own registry before relying on it.

> These are illustrative. Because IDs come from your own device and plant names,
> confirm the real ones in **Developer Tools → States** before using them in
> automations.

> The integration only creates entities for features your equipment actually has,
> so some sensors (generators, unused GridBOSS ports, battery-specific sensors)
> may not appear. This is expected.

For the complete register-to-sensor and API-to-sensor mapping, see
[DATA_MAPPING.md](DATA_MAPPING.md).
