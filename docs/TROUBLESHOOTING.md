# Troubleshooting

Common problems with EG4 Web Monitor and how to resolve them.

## Measurement sensors show unknown after a LOCAL restart

LOCAL mode creates measurement sensors from configured device metadata before
reading the gateway. Their first state can be `unknown`; the first successful
Modbus snapshot supplies the measurements. This is intentional: a slow or
unresponsive gateway must not prevent Home Assistant from creating the sensors.
A restart does not restore an old measurement as if it were a fresh reading.

If the state persists, inspect the integration's connection diagnostics and debug
log for transport failures. Reloading repeatedly does not make a stalled gateway
respond sooner. In HYBRID mode, cloud measurements and transport-only measurements
can arrive at different times. Previously registered inverter and battery-bank
measurement sensors are created during setup when the inverter still has a local
transport and its current capabilities permit the sensor. They show `unknown`
until data arrives. New transport-only sensors are discovered after their first
local snapshot. This does not accelerate gateway polling; a failed later refresh
can still make measurements unavailable.


## HYBRID energy becomes unknown during a local outage

For an inverter configured with a local transport, daily and lifetime energy
counters use the local energy snapshot. When that snapshot is missing, including
a failed attachment or recovery that has restored runtime but not energy yet,
the counters show `unknown`. This also withholds inverter-derived parallel-group
energy when a locally configured member lacks energy. Complete independent
GridBOSS CT consumption remains available. Power and SOC may continue through
cloud fallback, and devices configured only for cloud keep their cloud counters.

This prevents an older cloud counter from appearing as a meter reset and
inflating Home Assistant statistics when the local value returns (#702).
Counters resume after an accepted local energy snapshot; genuine daily resets
retain their existing handling. The source rule does not diagnose or fix a
gateway outage, and missing local measurements are not replaced by cloud energy.

Previously inflated statistics are not repaired automatically. Review affected
series in Home Assistant's Developer Tools > Statistics, retain a backup, and
correct only adjustments supported by recorded evidence. Do not repeatedly
restart HA or disable validation to address a transport outage.

## Common Issues

### Inverter Consumption changes after adding a local connection

Cloud-only inverter Consumption uses the portal's usage counters. A local
connection uses a balance of five energy counters, which includes the
inverter's losses. These can differ even if the connection is healthy.
Compare the same inverter and period, not a parallel group, station card, or
a different meter such as Load Energy.

A 12000XP with a local connection uses its load-side counters instead, which
matched the portal (#659). If it had a local connection before that change, its
**Consumption (Lifetime)** stays higher than the portal by a fixed amount, so
that the Energy dashboard doesn't record a meter reset. It grows like the
portal's number from then on.

Download diagnostics while the difference is visible. Under
`coordinator.data.devices.<inverter alias>.consumption_evidence`, compare:

- `http_cache.todayUsage` and `http_cache.totalUsage`: the last accepted
  inverter response, in **tenths of a kWh**. Divide by ten to compare with HA.
- `transport`: daily and lifetime inputs in **kWh**, including load, EPS,
  inverter output and AC charge for comparison. A zero is a reading; `null`
  is not.

Check each `acquired_at`, including individual PV components. This is the
receipt time, not when the inverter measured energy. The cloud cache can be
hours older or absent in HYBRID. Missing or different times cannot establish
a simultaneous comparison; even matching receipts do not prove the meters
measure the same loads. Downloading diagnostics does not refresh either
source. Share only the relevant redacted fields, not credentials or a full
unreviewed download. Do not switch modes to force a sample.

### Multiple EG4 entries claim the same device

If two enabled entries cover the same inverter or GridBOSS, Home Assistant
may ignore duplicate entities. A parallel group from a single dongle can
show just that inverter's readings. This warning does not prove a fault in
the SOC calculation or a dongle connection failure.

1. Back up Home Assistant. In **Settings > System > Repairs**, note the
   affected serials, entry titles and final six characters of each entry ID.
2. In **Settings > Devices & services > EG4 Web Monitor**, compare the
   entries and their devices. Check which entity IDs your dashboards and
   automations use before changing anything. Do not edit the registry.
3. Aim for one entry per station. For cloud and local access together, use
   **Reconfigure > Manage Local Devices** on the cloud entry once the local
   devices are no longer claimed elsewhere. Use **Save & Close**, then
   verify both the device list and the affected readings. If another entry
   still owns a serial or you are unsure how to preserve history, stop and
   ask for help with redacted diagnostics rather than deleting entries.

The warning does not move devices or select an owner. Disabling an entry
excludes it from this warning but does not release its serial for adding
to another entry. Cloud membership is checked when the station loads, not
inferred from old registry associations. This is one installation-wide
warning: ignoring it also hides updates to the list of conflicts while the
warning remains dismissed. Resolve all conflicts to clear it.

### A battery is there twice after you moved it to another inverter

A battery's device and entities carry the serial number of its inverter. If a battery now reports through another
inverter, it gets a second device there, and the old one stops updating. Home Assistant can't merge the two histories,
so the integration keeps both and shows a notice under **Settings > System > Repairs**.

- **Update** automations and dashboards that still use the old entities.
- **Keep the old history:** leave the old device as it is and ignore the notice.
- **Remove it:** open the old device and select **Delete**. It can take up to 12 hours after the move until this works,
  and a restart, a reload or a failed read starts the wait again (see
  [below](#frequently-asked-questions)).

The notice appears after five good reads in a row in which the new inverter reports the battery's serial number and the
old one doesn't. That takes a few minutes, or up to an hour if the entry uses only the cloud. After a move while Home
Assistant is running, the integration keeps the last values under the old inverter for about 6 hours first, so restart
Home Assistant if you don't want to wait.

If the entry has a local connection and the cloud, always restart Home Assistant after the move. Without a restart, the
battery may not appear under the new inverter, and there is no notice
([#885](https://github.com/joyfulhouse/eg4_web_monitor/issues/885)).

There is no notice for batteries without a serial number of their own, and if the inverters belong to different entries.
If the old inverter has no battery left at all but the portal goes on reporting a battery count for it, an entry with a
cloud connection may not show one either. The old battery's last values can then stay for longer than 6 hours, and
**Delete** can be refused for longer than 12 hours.

### "Cannot connect to EG4 Web Monitor"

**Possible causes:** internet down, the EG4 or Luxpower server temporarily
unavailable, a wrong server, or a firewall blocking the server. EG4 owners use
`monitor.eg4electronics.com`. Luxpower owners use their own server, for example
`us.luxpowertek.com` or `eu.luxpowertek.com`.

**Fixes:**

1. Check your internet connection.
2. Try opening your server in a browser.
3. Confirm your firewall allows HTTPS to that server.
4. Wait a few minutes — the integration retries automatically.

### "Invalid username or password"

1. Verify your credentials in the EG4 or Luxpower app or website. Luxpower
   owners: also check that **Server** is the one where you have your account.
2. Log out and back in to the app.
3. Check for extra spaces in your username or password.
4. If you recently changed your password, use **Reconfigure** to update it.

### "No solar stations/plants found"

**Possible causes:** the account has no stations configured yet, or stations have
not finished syncing to the cloud.

**Fixes:**

1. Confirm the station is visible in the EG4 or Luxpower app.
2. Make sure your inverter is online and uploading data.
3. Wait 5–10 minutes for new stations to sync.
4. Contact EG4 or Luxpower support if stations never appear in the app.

### "Entities show as unavailable"

**Possible causes:** internet lost, cloud session expired, or the inverter is
offline.

**Fixes:**

1. Check Home Assistant's internet connection.
2. Wait 2–5 minutes — the integration reconnects automatically.
3. Confirm the inverter is online in the EG4 or Luxpower app.
4. Use the **Refresh Data** button to force a reconnection.
5. If the problem persists, reload the integration.

### "Some sensors are missing"

This is usually normal — the integration only creates sensors for features your
equipment supports. For example, GridBOSS sensors appear only with a GridBOSS
device, battery sensors only for connected banks, generator sensors only with a
generator. GridBOSS smart-port sensors exist for all four ports, but are disabled
while they don't serve the port's mode (see
[GridBOSS smart port devices](CONFIGURATION.md#gridboss-smart-port-devices)).

To verify, check which sensors appear in the EG4 or Luxpower app, confirm the
feature physically exists, and enable debug logging to inspect the data the API
returns.

### XP family (6000XP/12000XP) control notes

EG4's off-grid XP family runs different firmware from the hybrid
(FlexBOSS/18kPV/12kPV) line, and several controls behave differently there
(reported and portal-verified on a 12000XP v2, issue #289):

- **AC Charge Mode controls charging from the grid, not grid passthrough.**
  Turning the switch off stops the battery from charging off AC power; the
  inverter can still power your loads from the grid (bypass). There is no
  switch that cuts grid passthrough — that is inherent to the XP topology.
- **Off Grid Mode may self-revert.** XP v2 firmware accepts the write and
  then clears the bit again within about 10 seconds (vendor behavior — the
  EG4 portal does not offer this toggle for XP v2 either). The switch in
  Home Assistant reflects the device's real state after the next refresh,
  so it turning itself off means the firmware rejected the mode, not that
  the write failed.
- **The Battery Backup Mode switch is hidden on this family.** Enabling
  that working mode is rejected outright ("failed to enable working mode"
  on a 12000XP v2) and EG4's own portal exposes no working-mode toggle for
  these units, so the switch is not created on EG4's off-grid family
  (which also includes the SNA-US models). The **EPS Battery Backup**
  switch is *not* hidden — it is confirmed live and working on off-grid
  family hardware (SNA-US reference unit). The grid-tied-only controls
  (Peak Shaving, Forced Discharge, Grid Sell Back, Export PV Only, Fast
  Zero Export) remain hidden as before, since they act on grid-parallel
  export this hardware doesn't perform.
- **Charge Last sticks but may have no visible effect** on XP firmware; it
  flips PV surplus priority, which mostly matters on exporting (grid-tied)
  systems.

### Local mode connectivity

If a Modbus, serial, or WiFi dongle connection fails, double-check wiring and
adapter settings (see [CONFIGURATION.md](CONFIGURATION.md)). Some newer WiFi
dongle firmware blocks port 8000 — fall back to Modbus or Cloud API. For maximum
reliability, use **Local Modbus TCP** with a Waveshare RS485 adapter: fastest
updates (5 seconds) and fully offline.

#### "Connected to the Modbus gateway, but the device did not return a valid response"

The TCP connection to the RS485-to-Ethernet gateway succeeded, but no valid reply
came back for the configured Unit ID, so the address and port are not the
problem. Check that:

1. The Unit ID matches the inverter's RS485 address (default 1).
2. RS485 A/B are not swapped and the ground wiring is correct.
3. No other Modbus master is polling the same gateway or RS485 bus. Modbus RTU
   allows one master per bus. Another master, such as Solar Assistant, a second
   integration, or a script, collides with this integration's requests. Some
   gateways also forward that master's replies to every TCP client. With
   pymodbus debug logging on, those replies appear as
   `request ask for id=1 but got id=0, Skipping.` (#719). Stop the other
   master, or give each master its own RS485 port or gateway channel.

## Frequently Asked Questions

**How often does data update?** Cloud API: 30s; local Modbus/dongle/serial: 5s;
hybrid: 5s for sensors with cloud API for battery details. Intervals are
configurable in the integration options (5–300s for sensors).

**Can I monitor multiple installations?** Yes — add the integration once per
station and select a different station each time.

**Will it work if my internet goes down?** Cloud API: no. Local Modbus/serial/WiFi
dongle: yes. Hybrid: sensor and battery data work locally, but cloud features
(DST sync, quick charge) need internet.

**Does it control my inverter?** Yes, for supported features: quick charge,
battery backup (EPS), operating mode, SOC and voltage limits, AC/PV charge power,
charge/discharge currents, grid sell-back, and schedule windows. Cloud mode sends
commands through the EG4 or Luxpower cloud API; local modes write registers directly; hybrid
writes locally and falls back to the cloud when the local link is down.

**Is it secure?** With an `https://` server address (required for new entries), the connection to the EG4 or
Luxpower server is encrypted, and its certificate is checked unless you turn that off. The
only cloud server the integration is set up to contact is the one that you chose. Home
Assistant stores your username and password in its own configuration folder without encrypting
them, so anyone who can read that folder or an unencrypted backup can read them.

**What if my EG4 or Luxpower password changes?** Home Assistant detects the auth failure and
prompts you to re-enter credentials through the UI — no need to delete and re-add
the integration.

**Why do the EPS Energy sensors for L1 and L2 show the same value?** Some inverters report the
energy of their whole EPS output on both legs. Use **EPS Energy** or **EPS Energy Lifetime**
there, and don't add L1 and L2: that counts the energy twice. We saw this on two 18kPVs, a
FlexBOSS21 and an LXP-LB-BR. On a 12000XP, each sensor shows its own leg, and together they give
the total. We have no readings from other models. The sensors are disabled by default (#852).

**How do I remove a device that is no longer part of my system?** Open its device
page (**Settings → Devices & Services → EG4 Web Monitor → the device**) and choose
**Delete** from the three-dot menu. Removal is only allowed for devices the
integration has not reported for a while — an inverter removed from your station
or configuration, a battery module no longer present, or leftovers from older
versions. Because a single poll can under-report what is really connected
(battery slots rotate, cloud responses omit modules), deletion requires the
device to have been continuously absent for an observation window of updates
that were verified complete: 15 minutes for inverters, GridBOSS units,
parallel groups, and the station; 6 hours for battery modules and battery
banks. The window counts only complete observed time — it restarts after a
Home Assistant restart, an integration reload, a stretch of failed updates,
or any cycle where the cloud device list or a battery fetch silently failed
(so a live device is never aged toward deletion off a table that only looked
empty). For a physically removed battery module the practical wait is about
12 hours: battery tracking keeps a missing module visible for its first 6
hours of absence, and the deletion window starts once it stops being
reported. A device already gone before the current session started — one this
running instance has never once observed — is held to the 6-hour window
whatever its type, since its class cannot be confirmed. A device that is
still being reported is always refused (its entities would immediately
recreate it), as is any deletion while an update is failing or is being served
from cache. A degraded inverter (link down, or not yet reporting its
batteries) blocks deletion of its own battery modules only — a healthy
inverter's modules still age out normally — and the safe direction is always
to refuse.

## Enabling Debug Logging

Add the following to `configuration.yaml` and restart Home Assistant:

```yaml
logger:
  default: warning
  logs:
    custom_components.eg4_web_monitor: debug
```

Then check **Settings → System → Logs**.

## Capturing Evidence for a Report

Many reports need the same facts: what the inverter's registers held, whether a
setting came from the local connection or the portal, when parameters were last
read, and what a daily energy counter did around an outage or midnight. The
**Capture evidence** action collects them in one redacted bundle.

1. Open **Developer tools > Actions** and choose **EG4 Web Monitor: Capture Evidence**.
2. Select the EG4 entry and run the action, then copy the response.
3. Attach the response, or a diagnostics download, which contains the same bundle
   under `evidence`.

The bundle is built from data the integration already holds. It never reads from
or writes to a device or the portal, so it is safe to call from an automation,
for example a few minutes before and after local midnight. Raw register frames
appear only for local connections, and the energy guard trace covers the time
since the integration was last loaded. The action requires an administrator account. Serials are replaced with aliases such as
`SN_1`, and register words that contain a serial are blanked. Check the file
before posting it publicly, as described below.

## Sharing Diagnostics Publicly

Downloaded diagnostics redact hosts, serials, credentials and repair IDs inside
the integration's `data` section. Home Assistant itself writes the outer
wrapper, which the integration cannot redact. In particular `setup_times` is
keyed by config entry IDs, potentially including other entries of this integration.
These are stable identifiers, not credentials. The wrapper also lists installed custom components and
Home Assistant environment details. The downloaded file name contains the entry
ID too. Before attaching a file to a public issue, open it, look through the
wrapper sections, and replace any entry ID keys under `setup_times` with distinct
aliases. Rename the file too if you do not want the entry ID published.

## Getting Help

If you are still stuck, open an issue at
<https://github.com/joyfulhouse/eg4_web_monitor/issues> with logs and
reproduction steps. Include your Home Assistant version, EG4 equipment model(s),
error messages, and the steps to reproduce.
