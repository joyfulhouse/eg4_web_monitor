# Manual inverter selection, proposal v1

**Status.** Design only, 2026-12-15. The [gap report](2026-12-15-inverter-gaps.md)
explains the observed devices. This proposal adds no write paths. It gives
owners of unrecognized inverters a reversible label and, where supported by
independent evidence, a limited sensor profile while detection catches up.

## Interaction

1. In Options, choose an inverter belonging to this entry. Show masked serial,
   connection, live raw H19, HOLD_MODEL words when available, firmware, detected
   family, phase source and current selection. Exclude stations, groups,
   batteries, GridBOSS, unavailable identities and overlapping owners.
2. Default to **Automatic**. Offer a curated label list and preview the
   sensors affected. Explain that selecting 6000XP cannot establish split-phase
   decoding, grant XP schedules or enable remote updates. Show conflicts
   alongside the observation. Do not offer writable registers or numeric codes.
3. Confirm **Use for display only** or cancel. Show an explicit read-only
   reason and a single **Return to automatic** action. Never test by sending a
   command. No setting is copied to another inverter, even in a parallel group.

## State and precedence

Store a versioned per-serial map in config entry options. Each value contains
a stable catalog ID, schema version and observed identity at selection
(raw H19, rating field if meaningful, firmware family and revision). The key
is scoped to the entry. Keep raw telemetry, transport map, config model,
family, device registry identifiers, entity IDs and user names intact.
Diagnostics report detected and effective presentation separately, with
serials redacted. Do not store addresses or portal payloads.

| Observation | Presentation | Write eligibility |
|---|---|---|
| Supported live identity | Detected model wins. Retire a matching hint and surface a conflicting one. | Existing exact family and per-control evidence only. |
| Exact read-only profile, such as 0x4006 | Apply the measured single-phase EPS rules automatically. A conflicting selection cannot change validation. | None from the profile. |
| Unknown with a stable identity | Optional label. Allow only sensor subsets independently approved for the observed raw identity. Preserve unknown diagnostics. | None. A hint never supplies a missing capability. |
| Missing or conflicting observation, changed unit or firmware | Suspend the selection, show the reason in Repairs and revert to conservative automatic presentation. | Keep unresolved controls unavailable pending fresh detection. |

Keep the display label out of transport construction, model fallback,
validation ceilings, register addressing, firmware eligibility and the
control feature dictionary. Presentation can restrict sensors, never relax
validation. Derive write decisions from current detected identity, route
and parameter evidence. Check at discovery and again before each dispatch,
including local retries, cloud fallback, schedule clears, queued actions,
service handlers and library setters. A user selection is never a source
of permission. Do not make a known model's existing permissions depend
on the selection either.

## Lifecycle and acceptance

Use a local options update and rediscovery. Invalidate stale presentation
caches, preserve registry identities, and retain historical entities as
unavailable if the presentation no longer supplies them. Do not remove
customizations. Reset on explicit removal, reject unknown schema/catalog
values, and migrate older entries without creating hints. A reload or a
failed refresh must not promote a stored default to a live observation.

Test initial setup, cancel, save, restart, reset, duplicate owners, firmware
change, replacement and late detection for LOCAL, HTTP and HYBRID. Replay
#760, #740, #612, 2102, nearby unmapped variants and missing reads. Compare
the available controls and recorded transport calls before and after each
selection. Require zero added write calls, including a previously enabled
automation during loss of identification. Verify unrelated peers, energy
statistics, validation, translations and redacted diagnostics. Roll back by
ignoring the options key and restoring automatic presentation.
