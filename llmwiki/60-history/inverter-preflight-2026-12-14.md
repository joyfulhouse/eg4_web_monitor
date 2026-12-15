---
type: History
title: "Parallel inverter firmware preflight, 14 December 2026"
description: "Firmware changes from 2727 to 2A2B and the parallel installation warning."
canonical-for:
  - "December 2026 parallel inverter firmware review and HA eligibility replay"
sources:
  - resource: docs/production/inverter-preflight-2026-12-14.md
  - resource: custom_components/eg4_web_monitor/update.py
  - resource: https://github.com/joyfulhouse/pylxpweb/blob/79be983fe809db3c58c20027841fde64c70c33d8/src/pylxpweb/models.py
  - resource: https://github.com/joyfulhouse/pylxpweb/blob/79be983fe809db3c58c20027841fde64c70c33d8/src/pylxpweb/devices/_firmware_update_mixin.py
verified-against:
  eg4_web_monitor: 64af6527645c60960e236379c1833c6c09dac39a
  pylxpweb: 79be983fe809db3c58c20027841fde64c70c33d8
last-verified: 2026-12-14
see-also:
  - ../10-integration/controls-and-writes.md
---

# Parallel inverter firmware preflight, 14 December 2026

The [dated evidence record](../../docs/production/inverter-preflight-2026-12-14.md)
contains the vendor change analysis, component filenames, portal references
and offline HA replay. Read it before interpreting the pending updates.

* `portal-correlated` for the 18kPV and FlexBOSS21 offers. HA and
  `standardUpdate/checkUpdates` agree on 2727 to 2A2B. Each
  `standardUpdate/check12KParallelStatus` response carried `warnParallel`.
  The Monitor Center parallel dialog calls for a decision about backup power.
* `verified-against-code` for refusal at these pins. In pylxpweb,
  `models.py` → `UpdateEligibilityStatus.is_allowed` requires `allowToUpdate`.
  In `devices/_firmware_update_mixin.py`,
  `FirmwareUpdateMixin.run_firmware_update_to_completion` returns failure
  before the first start for this warning. In the integration,
  `update.py` → `EG4FirmwareUpdateEntity.async_install` raises on that result.
  See [update entity behavior](../10-integration/controls-and-writes.md#8-firmware-update-entity).
* `asserted-unverified` for physical behavior under the new firmware,
  including grid synchronization and reserve thresholds. The dated record
  reports vendor claims and an offline simulation. No update was performed.
