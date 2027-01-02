# Server0 Hardware, Portal & OTA Capture Corroboration Report

> **Provenance:** Read-only corroboration conducted by sibling Codex session on `server0` against production Home Assistant snapshots, saved live-bus raw reads, reassembled dongle OTA packet captures (18kPV and FlexBOSS21), and EG4/Luxpower portal release history records (173 distinct viewer rows). All device serials, host addresses, credentials, and signed download URLs are omitted or masked.

## 1. S3 — Reassembled Local OTA Packet Captures (3,392 Frames)

Across **both** reassembled OTA captures (18kPV and FlexBOSS21), **3,392 of 3,392** request and reply frames validate identically:

| Property | Verified Wire Format |
|---|---|
| **Outer frame CRC** | Standard Modbus CRC-16 (poly `0xA001`, init `0xFFFF`), serialized **little-endian** as the final 2 bytes (`frame[-2:]`), computed over **`bytes[20:-2]`** (no separate payload-only header CRC exists). |
| **Function codes** | `0x21` (`OTA_PREPARE` / init), `0x22` (`OTA_DATA` / chunk), `0x23` (`OTA_FINISH` / verify & apply). |
| **Init frame (`0x21`) body at byte 32 (10 bytes)** | Req: `tag` (4B ASCII: `EAA1` App, `a2ea` 18kPV Para375, `A2EA` FlexBOSS21 Para075) + `chunk_count` (`uint16 LE`) + `portal_crc32` (`uint32 LE`). Reply: `0x41` (App) or `0x01` (Para) + `0x01 0x00`. |
| **Data frame (`0x22`) subheader at byte 32** | Req: `seq16LE` (2B, **1-indexed `1..chunk_count`**) + `image_type` (1B: `0x42` = App, `0x02` = Para) + `length16LE` (2B, **includes the 4-byte address**) + `address32LE` (4B) + `chunk_bytes`. Reply: `status8` (`0` = NAK/retry) + `seq16LE`. |
| **Finish frame (`0x23`) body at byte 32 (7 bytes)** | Req: `0x02` (1B) + `chunk_count` (`uint16 LE`) + `portal_crc32` (`uint32 LE`), identically `b"\x02" + init_body[4:]`. Reply: `0x01`. |
| **Protocol version** | `1` on request frames, `5` on reply frames. |
| **Clean App payload size** | `351,646` bytes (including the `EAA1` header, 462 chunks). Legacy `.bin` dumps stored on disk previously included outer transport framing bytes. |

Implemented and verified in [`pylxpweb/src/pylxpweb/ota/frames.py`](file:///home/omnigent/workspace/pylxpweb/src/pylxpweb/ota/frames.py) and [`pylxpweb/tests/unit/ota/test_ota_frames.py`](file:///home/omnigent/workspace/pylxpweb/tests/unit/ota/test_ota_frames.py).

## 2. S2 — Portal `0x21` Init Digest & 173-Record Release History

### `0x21` Init Frame 4-Byte Digest
All three captured `0x21` init digests match the EG4/Luxpower portal's unsigned **`crc32` integer serialized little-endian**, byte for byte:

| Firmware Component | Portal Row | Portal Unsigned `crc32` | `0x21` Wire Bytes (LE) |
|---|---|---|---|
| FAAB-2727 App | `#252` | `0x3725146e` | `6e 14 25 37` |
| FAAB-2727 Para375 | `#254` | `0x3d816bd4` | `d4 6b 81 3d` |
| FAAB-2727 Para075 | `#253` | `0x9634087f` | `7f 08 34 96` |

No standalone CRC algorithm over the stripped clean image matched those 4 bytes — the digest MUST be supplied from the portal/catalog `portal_crc32` field.

### Critical Encryption Finding (`checkUpdates` vs `appLocalUpdate`)
- **18kPV & FlexBOSS21** device `checkUpdates` report **`encryptedFirmware=false`**, and all 11 inspected `appLocalUpdate` file rows report `encryptedFirmware=false`.
- **GridBOSS (`POWER_HUB` / `IAAB-1600`)** device `checkUpdates` reports **`encryptedFirmware=true`**, even though file record `#195` (`preENC`) reports `encryptedFirmware=false`! Accordingly, `firmware_releases.json` marks `IAAB-1600` as `"encrypted": "yes"` so `LocalOTAUpdater` refuses unencrypted local OTA push to GridBOSS/PowerHub.

### Portal Release History (173 Distinct Viewer Records)
- **Latest published EG4 changelog codes** (note: published release notes, not per-device rollout offers, and no `encryptedFirmware` column):
  - `EG4_FAAB-2A2B` (`2026-12-08`) — 18kPV / FlexBOSS21 / FlexBOSS18
  - `EG4_IAAB-16xx` (`2025-09-29`) — GridBOSS / PowerHub (`IAAB-1600` active in production)
  - `EG4_ceaa-0709` (`2026-03-02`) — `SNA_US_12K` (12000XP)
  - `EG4_ceaa-1E1515` (`2026-07-06`) — `SNA_US_6000` (literal `ceaa` prefix in changelog; `DEFAULT` channel code for 6000XP is `ccaa-1E1515`)
  - `CHAA-0606` — `SNA3_6K_EU` (`DEFAULT` channel only)
- **Important findings:**
  - Current `appLocalUpdate` rows `#188/#189` for `CEAA` list `05+07` (whereas the newer published changelog has `ceaa-0709`).
  - **No `EAAB` `fwCode`** appears in any EG4 portal row (confirms `EAAB-2A2B` is Luxpower LXP-LB-BR lineage, not EG4).
  - Production HA latest offers remain `fAAB-2727` / `FAAB-2727` (18kPV, FlexBOSS21) and `IAAB-1600` (GridBOSS).

Catalog synchronized in [`pylxpweb/src/pylxpweb/catalog/firmware_releases.json`](file:///home/omnigent/workspace/pylxpweb/src/pylxpweb/catalog/firmware_releases.json).

## 3. S1 — Production HA & Live-Bus Register Corroboration

- **Production firmware:** Both 18kPV and FlexBOSS21 run `FAAB-2727`; GridBOSS runs `IAAB-1600`.
- **Production HA live register corroboration (2027-01-01 17:05 PST):**

| Register | 18kPV (`FAAB-2727`) | FlexBOSS21 (`FAAB-2727`) | Notes |
|---|---:|---:|---|
| `I123` | `0 W` | `0 W` | Real generator power on FAAB hybrids (masked on CEAA) |
| `I124` | `0.1 kWh` | `0.1 kWh` | Derived word `1` on both (masked on CEAA/CCAA) |
| `I125/I126` | `19,520.2 kWh` | `9,663.4 kWh` | Words `64130/2` and `31098/1` (real u32 LE total on FAAB) |
| `I131/I132` | `0 / 0 VA` | `0 / 0 VA` | Masked in `family:eg4_hybrid` overlay |
| `I193/I194` | `unknown` | `unknown` | Apr 13 2026 direct probe recorded `0` on both |
| `I210` | `idle, 0 min` | `idle, 0 min` | Apr 13 2026 direct probe recorded `0` on both |
| `H179` | `0x1048` | `0x1048` | Reconstructed across all 16 flags (bits 3, 6, 12 set) |

- **GridBOSS (`mid`, `IAAB-1600`):**
  - `H19 = 50` (confirmed MID type code from Dec 21 saved read).
  - `GB-H224` & `GB-H225` exposed in diagnostics only as `GEN_VOLT_SOC_ENABLE_RAW = 0` and `GEN_REMOTE_CTRL_RAW = 0` (matching Dec 21 individual reads; confirms danger-register guard on `GB-H225` and baseline MID isolation).
  - Energy counters verified live: import `90.1 / 45,173.6 kWh`, export `0 / 26,227.3 kWh`, UPS `74.7 / 52,994.4 kWh`, load `0 / 10,736.7 kWh`, AC couple 1 `0.4 / 32,699.9 kWh`.
