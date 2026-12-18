---
type: Reference
title: "GridBOSS / POWER_HUB UART map"
description: "GridBOSS specifics, including the smart-port mode register and the generator remote-start boundary."
canonical-for:
  - "GridBOSS POWER_HUB UART map"
  - "GridBOSS smart-port mode packing and reported mode-write side effects"
  - "GridBOSS generator settings GB-H194-H198 and GB-H224-H228, and the remote-start control boundary (#705)"
sources:
  - resource: docs/reference/firmware/FIRMWARE_ACQUISITION.md
  - resource: docs/CONFIGURATION.md
  - resource: docs/DATA_MAPPING.md
  - resource: docs/audits/2026-08-02-register-race-performance-audit.md
  - resource: memory/gridboss-powerhub-uart-map.md
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/629
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/issues/705
  - resource: https://github.com/joyfulhouse/eg4_web_monitor/pull/709
  - resource: https://github.com/joyfulhouse/pylxpweb/pull/397
  - resource: docs/api/PORTAL_ENDPOINTS.md
  - resource: "pylxpweb@fe501a3:docs/inverters/GridBoss_43XXXXXX85.md"
  - resource: "pylxpweb@fe501a3:src/pylxpweb/devices/mid_device.py"
verified-against: 9f6d6e2
# The generator section (#705) was checked at eg4_web_monitor cca5e00
# (3.5.2-beta.4) and pylxpweb fe501a3 (v0.10.0b20, the manifest pin).
# Only the reported #629 side-effect section and postmortem link were rechecked
# at 8289d6f4558e1aa8779a0a49e6c21816f337ee29. No firmware/portal grade promotion.
# The GB-H229 pointer in that section is verified against the smart port
# options branch (#639), not yet a merged pin.
last-verified: 2026-12-17
---

# GridBOSS / POWER_HUB UART map

> **Only USART3 is initialized by the reviewed POWER_HUB application image `IAAB-16xx_20250925_APP_preENC.hex`. UART4 contains dormant second-RS485 plumbing, but no DIP switch, GPIO input, or serial-dispatch path can enable it. Its external connector routing is unknown.** Evidence: `firmware-proven` for the image-scoped behavior at the concrete code sites below; `asserted-unverified` for physical connector routing.

## Firmware-visible serial map

| Function | MCU peripheral and pins | Initialization / protocol | Evidence grade | Image and concrete code sites |
|---|---|---|---|---|
| Live dongle/panel RS485 bus | USART3: PD8 TX, PD9 RX, PD10 DE/RE | Initialized once; 19,200 baud, 8N1, half-duplex; RXNE and TC interrupts | `firmware-proven` | `IAAB-16xx_20250925_APP_preENC.hex`: `USART_Init` at `fcn.08023C1A` has one image-wide caller; logical-port-2 ISR `0x0802D555`; PD10 direction function `fcn.08018FC4`. `memory/gridboss-powerhub-uart-map.md`. |
| Dormant second RS485 plumbing | UART4; PD0 behaves as DE | ISR, buffers, and direction plumbing exist; peripheral clock, UART pin init, baud setup, and consumer are absent | `firmware-proven` | Same image: UART4 ISR `0x0802D893`; PD0 direction function `fcn.08018FE8`; RCC helper enumeration at `fcn.080232FE` / `fcn.0802331E` finds no UART4 clock enable. `memory/gridboss-powerhub-uart-map.md`. |
| PARALLEL RJ45 pair | CAN1: PB8/PB9 | CAN bus | `firmware-proven` | Same image: CAN1 setup/dispatch site `fcn.08018726` with real RX0/RX1 handlers. `memory/gridboss-powerhub-uart-map.md`. |
| USART1 and USART2 | Peripheral handlers exist | Never clocked/initialized by the reviewed application | `firmware-proven` | Same image: USART1 ISR `0x0802D5E3`, USART2 ISR `0x0802D671`, plus the RCC helper enumeration above. Presence of a handler does not imply an initialized connector. `memory/gridboss-powerhub-uart-map.md`. |

## Why a DIP cannot enable UART4

| Check | Firmware result | Evidence grade | Image and concrete code sites | Consequence |
|---|---|---|---|---|
| RCC/peripheral-clock tracing | No input-controlled path reaches UART4 clock enable. | `firmware-proven` | `IAAB-16xx_20250925_APP_preENC.hex`: APB2/APB1 RCC helpers `fcn.080232FE` / `fcn.0802331E`; exhaustive callers enable USART3 but not UART4. | UART4 remains unclocked. |
| GPIO-input tracing | No DIP or other input reaches UART4 pin initialization. | `firmware-proven` | Same image: input consumers `fcn.0801EBD0` and `fcn.080279C0` feed telemetry/mode packing, not RCC, `USART_Init`, or UART dispatch. | No firmware-visible switch selects UART4 pins. |
| Baud/init call graph | No input reaches a UART4 baud/configuration call. | `firmware-proven` | Same image: `USART_Init` at `fcn.08023C1A` has one image-wide call, for USART3. | A switch cannot turn the dormant plumbing into 19,200 8N1. |
| Serial dispatch | No input selects a UART4 consumer; application traffic stays on logical port 2/USART3. | `firmware-proven` | Same image: logical-port-2 ISR `0x0802D555`; dormant UART4 ISR `0x0802D893`; input consumers above do not reach port dispatch. | There is no hidden runtime port-selection path. |
| Red DIP blocks are passive 120 Ω termination | Consistent with observed behavior, but firmware cannot prove the PCB component value/function. | `lineage-inferred` | No firmware code site can prove a passive PCB component’s resistance or routing. | Confirm electrically or from the schematic before treating this physical interpretation as fact. |

The function/ISR addresses above are the analysis labels preserved with the identified image. They scope these claims to that artifact; the complete POWER_HUB load base and section map remain unresolved in [`FIRMWARE_ACQUISITION.md`](../../docs/reference/firmware/FIRMWARE_ACQUISITION.md).

“No firmware-visible DIP enable” is stronger and narrower than “the board cannot ever use UART4.” Purpose-built modified firmware could clock and configure the dormant peripheral if the PCB actually routes it, but the stock application does not.

## What firmware cannot answer

| Unknown | Current evidence grade | Evidence required |
|---|---|---|
| Which external connector, test pad, or transceiver—if any—carries UART4 TX/RX/DE | `asserted-unverified` | The reviewed image boundary is recorded in [`FIRMWARE_ACQUISITION.md`](../../docs/reference/firmware/FIRMWARE_ACQUISITION.md); settlement requires PCB continuity, a schematic, or scoped traffic under separately authorized diagnostic firmware. |
| UART4 electrical polarity, termination, and connector pinout | `asserted-unverified` | [`FIRMWARE_ACQUISITION.md`](../../docs/reference/firmware/FIRMWARE_ACQUISITION.md) cannot establish PCB routing; settlement requires schematic/board tracing and electrical measurement. |
| Exact purpose intended by the dormant UART4 code | `asserted-unverified` | The current POWER_HUB artifact list is in [`FIRMWARE_ACQUISITION.md`](../../docs/reference/firmware/FIRMWARE_ACQUISITION.md); settlement requires symbols/design documentation or a reachable consumer in another validated build. |
| Exact MCU/package topology beyond the decoded application behavior | `asserted-unverified` | [`FIRMWARE_ACQUISITION.md`](../../docs/reference/firmware/FIRMWARE_ACQUISITION.md) records only the image family; settlement requires part marking, schematic, and a validated full image/load map. |

Do not use UART4 dormancy to infer an inverter-side UART map. The reviewed finding is specific to GridBOSS/POWER_HUB. The inverter↔dongle external bus is separately documented as 19,200 8N1 half-duplex RS485 in [`CONFIGURATION.md`](../../docs/CONFIGURATION.md), but no reviewed source establishes the inverter ARM MCU’s internal USART pins. Evidence: `lineage-inferred` for the external wiring; `asserted-unverified` for inverter MCU routing.

## Smart-port mode register owner

This section is canonical for the GB-H20 packing and its grade. GridBOSS serial hardware and register semantics remain separate proof questions.

| Port | GB-H20 field | Value `0` | Value `1` | Value `2` | Value `3` | Evidence |
|---:|---|---|---|---|---|---|
| 1 | b0-b1 | Unused | Smart load | AC couple | Reserved/unknown | `portal-correlated` |
| 2 | b2-b3 | Unused | Smart load | AC couple | Reserved/unknown | `portal-correlated` |
| 3 | b4-b5 | Unused | Smart load | AC couple | Reserved/unknown | `portal-correlated` |
| 4 | b6-b7 | Unused | Smart load | AC couple | Reserved/unknown | `portal-correlated` |

The full-word decoding is `mode(port) = (GB-H20 >> (2 × (port - 1))) & 0x3`. It remains `portal-correlated`, not `hardware-toggle-proven`: the durable evidence does not contain the complete named-action, target-family, raw-before/raw-after, and restoration tuple for all four fields. [`DATA_MAPPING.md`](../../docs/DATA_MAPPING.md) owns the implementation derivation; [registers.md](registers.md) owns the register-ledger count.

| Register fact | Evidence grade | Boundary |
|---|---|---|
| GB-H20 packs four 2-bit smart-port modes. | `portal-correlated` | Port 1 uses b0-b1 through port 4 b6-b7; value 3 remains reserved/unknown. |
| GB-I104-I119 are AC-couple lifetime-energy words. | `portal-correlated` | GB-I105-I108 are therefore not the smart-port status source. |
| GB-I18-I25 carry smart-port currents. | `lineage-inferred` | These are Modbus-only in the current map; the UART decode does not independently prove their units/semantics. |

See [registers.md](registers.md) for the family-scoped register ledger and evidence accounting.

## Reported Unused mode side effect (#629)

`asserted-unverified` - [issue #629](https://github.com/joyfulhouse/eg4_web_monitor/issues/629)
reports that writing Unused on a cloud-connected GridBOSS clears the port's
separate Smart Load Enable flag, and returning to Smart Load does not restore
it. The mode and status return to Smart Load despite no load power; explicitly
enabling the load in the portal restores operation. The issue has no raw
before/after register pair, so it does not meet `hardware-toggle-proven`.
The responsible firmware/portal mechanism and local reproduction remain
unestablished; do not infer an enable register address from the mode packing.

The enable flag itself is cataloged independently of the mode packing: the
Smart Load enables are GB-H229 bits 0-3, graded in the
[GridBOSS register ledger](registers.md#gridboss-register-ledger) from portal
and app round trips. With a local transport the integration exposes them as
each port device's Smart Load Enable switch (`smart_port_options.py`). No
capture shows an Unused write clearing that bit, so the #629 report keeps its
grade.

The software root cause, guard, and remaining limitations belong to
[the #629 postmortem](../60-history/bug-postmortems.md#629-mode-verification-misses-independent-enable-state).

## Generator settings and remote start (#705)

The portal's "Grid Boss Generator Charge" panel ([#705](https://github.com/joyfulhouse/eg4_web_monitor/issues/705)) maps to these GridBOSS holding registers. The address-to-name binding comes from cloud range reads, which carry the same names at the same addresses in every GridBOSS dump in pylxpweb `docs/inverters/` at `fe501a3` (three captured units plus the example). A cloud dump shows how the portal decodes a value. It does not show how the GridBOSS stores it locally.

| Register | Cloud parameter name | Portal label |
|---|---|---|
| GB-H194 / H195 | `OFF_GRID_HOLD_GEN_CHG_START_VOLT` / `_END_VOLT` | Charge Start / End Volt |
| GB-H196 / H197 | `OFF_GRID_HOLD_GEN_CHG_START_SOC` / `_END_SOC` | Charge Start / End SOC |
| GB-H198 | `OFF_GRID_HOLD_MAX_GEN_CHG_BAT_CURR` | Batt Charge Current Limit |
| GB-H224 | `MIDBOX_HOLD_GEN_VOLT_SOC_ENABLE` | Generator SOC/Vbat Enable |
| GB-H225 | `MIDBOX_HOLD_GEN_REMOTE_CTRL` | Remote Turn On/Off |
| GB-H226 | `MIDBOX_HOLD_GEN_WARN_UP_TIME`, which shares the word with `FUNC_*` bit names in the dump | Warm Up Time |
| GB-H227 | `MIDBOX_HOLD_GEN_COOL_DOWN_TIME` | Cool Down Time (not on the GridBOSS panel) |
| GB-H228 | `MIDBOX_HOLD_GEN_REMOTE_TURN_OFF_TIME` | Remote Auto Turn off time |

| Claim | Grade | Durable basis and boundary |
|---|---|---|
| The integration exposes these ten registers only as raw words in read-only diagnostics. These are disabled by default, require a configured local transport, and have no writable entity in any mode. | `verified-against-code` | `generator_charge.py` → `create_generator_charge_entities`, `GeneratorChargeRawSensor`; `const/midbox.py` → `MIDBOX_GENERATOR_RAW_FIELDS` at `cca5e00`. HTTP mode never reads these registers (its only GridBOSS holding read is GB-H229 in `_cloud_smart_load_enables`), so cloud-only users get nothing. |
| pylxpweb has bounded cloud setters for H194-H197 and H228. It intentionally has no setter for H225 and no local write map for any of these registers. | `verified-against-code` | pylxpweb `fe501a3` `devices/mid_device.py` → `MIDDevice._set_generator_parameter` and the comment after `set_generator_remote_auto_turn_off_time`; `da810b9` removed the local name map. The integration does not call these setters. |
| Local raw scale is 1:1 for H196-H198, H226 and H228, and ×10 for H194/H195. H224 and H225 follow the portal Off/On state. H227's scale is unknown. | `asserted-unverified` | Only the reporter's portal/LCD versus diagnostic table ([comment 6883268803](https://github.com/joyfulhouse/eg4_web_monitor/issues/705#issuecomment-6883268803)) supports this: start SOC 20 → 25, end SOC 50 → 55, current 60 → 40, warm-up 120 → 90 and auto-off 20 → 5 matched the raw values, and volts 40 / 56 read raw 400 / 560. The GridBOSS panel does not show cool-down, so H227's raw 120 has no portal value to compare against. The H224/H225 diagnostic values were reported as Off/On, not raw words. Nothing here reproduces it, and no H194/H195 change was made. |
| Turning Remote Turn On/Off on in the portal starts the generator. It then runs until the auto turn-off time plus cool-down expires, or until it is toggled off. | `asserted-unverified` | Reporter statements in comments [6883268803](https://github.com/joyfulhouse/eg4_web_monitor/issues/705#issuecomment-6883268803) and [7749963615](https://github.com/joyfulhouse/eg4_web_monitor/issues/705#issuecomment-7749963615). This is evidence of behaviour, not of the request the portal sends. |
| **The portal request behind Remote Turn On/Off is unknown.** | `asserted-unverified` | At least two portal mechanisms are candidates. One is `POST /WManage/web/maintain/remoteSet/write` with `holdParam=MIDBOX_HOLD_GEN_REMOTE_CTRL`: the name is the cloud *read* key for H225, and no captured write uses it. The other is the dedicated `POST /WManage/api/midbox/genQuickStart` (params not extracted), `genStop` (`clientType, serialNum`) and `genStatus` endpoints. These appear in the frontend inventory in [`PORTAL_ENDPOINTS.md`](../../docs/api/PORTAL_ENDPOINTS.md) (source-only, never invoked), are absent from `openapi.yaml`, and have no pylxpweb client. The catalogue lists the `remoteSetMidbox` page route but does not record which page calls these endpoints, so nothing durable connects the toggle to either path. |
| Generator SOC/Vbat Enable gates a grid-down, SOC/voltage-driven start. | `asserted-unverified` | Reporter description in [comment 7749963615](https://github.com/joyfulhouse/eg4_web_monitor/issues/705#issuecomment-7749963615). They report it untested with the grid down, and it overlaps the open #670 threshold-regime question. |

**Control boundary.** Nothing in the integration may write H225 by any path. A cloud remote-start control needs a captured portal request that names the exact endpoint, parameters, and on/off values. Even then, it must be cloud-only, disabled by default, confirmation-gated, and must show state only from a readback (no optimistic state). A local H225 write needs register-level hardware evidence in addition to that. A readback cannot provide this, because a wrong-but-writable register also reads back what was written. The evidence that would settle the request name is listed in [open-questions.md](open-questions.md#required-unresolved-list).

