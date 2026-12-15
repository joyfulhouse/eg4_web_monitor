# Manual inverter model selection v1

Implemented in HA on 2026-12-15. The [gap report](2026-12-15-inverter-gaps.md)
describes the observations. V1 changes the model displayed on an inverter's
device page. No additional sensor subset has independent approval for an
unmapped H19, so the sensor preview always reports unchanged sensors.

## Options

When an eligible inverter exists, choose **Inverter model** in Options.
**Settings** opens the existing polling and battery settings form. The
selector bypasses that form's battery-control submit handler. Battery bus
entries retain their own flow.

Choose a masked inverter, then review connection, H19, available HOLD_MODEL
words, firmware, family, grid type and source, automatic model and saved
label. Automatic is the default. Recognized H19 values and the exact
0x4006 profile have only the automatic choice. For an unmapped code,
select a catalog label, review the preview and choose **Use for display
only** or cancel. Confirmation checks the observation and ownership again.
**Return to automatic** also works for suspended and absent units.

## Evidence and precedence

`model_selection.py::observe` requires a successful coordinator cycle, a
physical inverter with runtime data, a complete library parameter cache
with HOLD_DEVICE_TYPE_CODE matching the published and library codes, and a
firmware family and revision. Static LOCAL frames and failed local endpoints
are marked ineligible. GridBOSS, groups, batteries, invalid serials, link
loss and conflicting evidence cannot supply a label. The picker checks
other registry owners, enabled local claims and peer inventories.

The selector reads existing caches. It adds no transport reads or writes.
Consequently a replacement or firmware change is observable only when the
underlying integration refreshes that evidence. LOCAL caches firmware for
the session. A device whose parameter reads remain incomplete stays
ineligible. HOLD_MODEL words are shown only when available in parameters.
The rating is a field value, never a power ceiling.

| Observation | Result |
|---|---|
| Mapped H19, including 38, 20 and 2102 | Keep automatic presentation. Retire a saved label matching the automatic model, warn on conflict. |
| Exact H19 0x4006 | Keep automatic single-phase EPS handling. No XP permissions. |
| Unmapped H19 and matching identity | Apply the chosen device model label. Raw unknown/fallback diagnostics remain intact. |
| Missing, changed or disputed identity, overlap or invalid record | Suspend the label and issue a masked Repairs warning. Reconcile again on coordinator and entry changes. |

## Persistence and lifecycle

`entry.options["model_labels"][serial]` holds `version` (1), `catalog`,
`h19`, `rating` (nullable) and `firmware` (family and revision together).
Entries without this key stay automatic. No migration or default hint is
needed. Reset removes the record, as do explicit transport removal during
reconfiguration and approved device removal. Removing the last record
removes the option. Unload releases listeners and restores temporary
registry presentation. Roll back by removing the key and reloading.

Label-only changes bypass the normal entry reload. Reconciliation updates
the entry-scoped registry model and the coordinator's device-info view,
invalidating presentation caches. Names, IDs, entity history, statistics,
transport configuration, automatic model, telemetry and capability
dictionaries stay unchanged. No sensor disappears as a result of selection.
Diagnostics include `coordinator.model_presentation` with the automatic
model, effective label, observed H19 and state. Saved serial keys join
the normal alias set even if the inverter is absent.

## Verification boundary

`tests/test_model_selection.py` exercises the HA Options manager, direct
steps, cached LOCAL/HTTP/HYBRID inventories, ownership changes, incomplete
reads, restart, retirement, firmware and identity changes, diagnostic
redaction and control isolation. The model safety and control discovery
suites cover the #760 EPS samples, #740 registry correction and late
control changes. Tests are offline. They do not establish hardware
semantics or audit every existing write route. Discovery, retries,
fallback, services, schedule clears, queued actions and library setters
remain responsible for their own live authorization. Neither a label nor
a successful readback can establish that authorization.
