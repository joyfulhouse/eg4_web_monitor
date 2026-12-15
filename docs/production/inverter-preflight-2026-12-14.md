# 18kPV and FlexBOSS21 firmware review, 14 December 2026

## What changes from 2727 to 2A2B

The vendor's [release log](https://res.solarcloudsystem.com:8443/resource/findAllTypeInfo)
returned adjacent DEFAULT entries for FAAB-2727 and FAAB-2A2B. Reproduce with
`POST` and form field `firmwareDeviceType=LXP_LB_8_12K`. These are family
release notes. The predictions below have not been verified on upgraded hardware.
No intervening release was listed for this family in the response.

The April 2727 baseline already included the New England profile, Meter485
support for PPL, revised LCD phase labels, parallel charging changes under
uneven PV and fixes for repeated state switching and parallel AC coupling.
The October 2A2B entry reports the following changes.

| Area | Vendor change | What to check |
|---|---|---|
| Forced discharge | The forced-discharge cutoff replaces the on-grid cutoff as the stop condition during forced discharge. | A higher forced limit can preserve more reserve. A lower one may allow a deeper discharge. Compare both thresholds on each unit and verify the active period. |
| Parallel grid settings | Grid connection and protection parameters gain synchronization. | Save each unit's approved grid profile and protection settings first. The notes do not specify which unit wins a conflict or how mixed versions interact. Confirm the upgrade order with EG4 or the installer and compare both units afterward. |
| Charge and discharge recovery | New SOC or voltage offsets delay resumption and reduce repeated switching. | After an off-grid cutoff, discharge resumes above cutoff plus offset. After charge stops, charging resumes below the stop value minus offset. Check defaults and automations that expect immediate recovery. |
| Time periods | AC charging, PV charging and forced discharge gain independent start and stop SOC or voltage values per period. | Check how existing periods and global limits migrate before relying on scheduled operation. A single HA setting may no longer describe all periods. |
| Smart load | Three configurable periods are added. | Verify enabled windows and any overlapping HA schedules. Do not infer a GridBOSS smart-port change from inverter notes. |
| AC coupling | The AC-coupled charge start threshold cannot exceed the system charge limit. | Compare values in the same units. An automation writing them in the wrong order could run into the new constraint. |
| Busbar PCS rating | The ampere setting should persist across restart. | Compare the stored value with the approved system design before and after the restart. |
| LCD | More reliable remote LCD upgrades. | This describes the upgrade process. It does not establish that this offer installs a new LCD image. |

The notes do not describe Modbus address changes, a rollback procedure or
defaults for the new fields. Check existing HA controls against the vendor UI
afterward before allowing unattended schedule or threshold changes.

### Source fingerprints

Retrieved 2026-12-15 UTC. SHA-256 of each UTF-8 `description` as decoded
from the JSON, including whitespace, with the vendor's UTC update date.

| Code | Updated | Description SHA-256 |
|---|---|---|
| FAAB-2727 | 2026-04-02 | `6ff730fb60649a3389d0268c38ae2c0a69f3dc6cfb6b782ace5e6fa8b6625b8b` |
| FAAB-2A2B | 2026-10-27 | `4df7e6b18c9394af4cb0115e2c48c3e0e66a8684b640c8c39e46928b6b11007f` |

## Production preflight

This is the historical beta.1 result. Since beta.3, [the HA flow](../../README.md#updating-parallel-inverters) pauses for an administrator decision in Repairs. No physical transfer was tested.

**Hold the HA install while eligibility returns `warnParallel`.** Both updates
are visible. The offer check and the permission to start are separate.

Read-only sample around 03:50-03:55 UTC on 15 December (evening of 14 December
Pacific). HA 2026.12.2 reported a loaded hybrid entry, a successful coordinator
update, integration manifest 3.5.2-beta.1 and runtime pylxpweb 0.10.0b16.
HA states and the vendor's `standardUpdate/checkUpdates` agreed on both pairs.
The server returned both component matches and no requested steps 2 through 5.
The flags alone cannot predict the number of transfers.

| Model | Installed | Offered | Parameter image selected by EG4 |
|---|---|---|---|
| 18kPV | fAAB-2727 | fAAB-2A2B | `fAAB-xx2B_Para375_20260928.hex` |
| FlexBOSS21 | FAAB-2727 | FAAB-2A2B | `FAAB-xx2B_Para075_20260928.hex` |

Both offers name `FAAB-2Axx_20260928_App.hex`. The parameter files differ
despite matching version suffixes. Preserve the per-device selection.

* Both HA firmware entities were on, idle, unskipped and set to manual update.
  HA advertised install and progress. The HACS integration update is separate.
* Each type-6 device returned `{"success":true,"msg":"warnParallel"}` from
  `standardUpdate/check12KParallelStatus`. The query succeeded. The message
  determines eligibility. Account `remoteUpdate/info` showed no active transfer.
* HA reported EPS battery backup on. The EG4 Monitor Center page
  `/WManage/web/maintain/remoteUpdate` warns in `check12KParallelStatusModal`
  that backup needs manual re-enabling after the on-grid option. Its
  [JavaScript](https://resource.solarcloudsystem.com/WManage/web/js/maintain/remoteUpdate/remoteUpdate.js?v=2.9.1.4)
  (`standardStartUpdateDevice` and the `button[continueType]` handler)
  displays the choice for this response. The on-grid branch requests EPS
  disablement before starting. The off-grid branch assumes a different
  installation. Neither choice was made. Script SHA-256
  `f380e8791368f7a6b89d42bb01bf214523aec2f84e95e64124281c20063437a5`.
  This is a client behavior observation. It cannot establish actual power flow.

## Offline HA service replay

The test used HA 2026.12.2, release commit
`64af6527645c60960e236379c1833c6c09dac39a` and pylxpweb
`79be983fe809db3c58c20027841fde64c70c33d8` (0.10.0b16).
Diagnostics identify installed versions. No production files were compared
byte for byte. The isolated environment used HA's aiohasupervisor 0.11.0.

For each model, register an EG4 firmware entity with HA's update component,
give the coordinator a synthetic station containing a HybridInverter, and use
an in-memory client for runtime, offer, eligibility, status and start calls.
Dispatch the real HA `update.install` service locally with a synthetic entity ID.
Check the start count, released progress flag and coordinator refresh request.

| Simulated responses | Observed on each model |
|---|---|
| Observed offer and `warnParallel` | HA raised "Device not eligible for update (another update may be in progress)" with zero steps. No start call. The offer remained visible. |
| `allowToUpdate`, then 2A2B | One simulated start and successful completion. |
| `allowToUpdate`, then 2A27 with a remaining update, then 2A2B | Two simulated starts and successful completion. |

The last two cases use shortened waits and synthetic status and version
changes. Neither predicts acceptance, order or timing on actual equipment.
The six temporary replay cases and 53 release tests in
`tests/test_update_entities.py` and
`tests/test_coordinator.py::TestFirmwarePollCarryForward` passed.
No production install, service invocation, configuration change, restart
or gateway connection was made. Transfer, recovery and post-restart state
remain untested on this system.

## Before a future maintenance window

Confirm the mixed-model parallel procedure, grid availability, backup
continuity and update order with EG4 or the installer. Do not bypass the
warning by choosing an inapplicable mode. EG4's
[Monitor Center guide](https://eg4electronics.com/wp-content/uploads/2025/06/EG4-Monitor-Center-Firmware-Updates.pdf)
describes an automatic inverter restart. Plan for possible interruption,
preserve settings and arrange a way to verify backup independently of HA.
After any separately authorized update, verify both component versions on
each unit, EPS availability, grid protection, schedules, limits, fault codes
and fresh telemetry before returning to unattended operation.

Follow-up `eg4-jbv` tracks surfacing the specific parallel warning in HA.
A generic suggestion that an update may be running can mislead an operator
into retrying. Preserve the stop until the required operator decision is resolved.
