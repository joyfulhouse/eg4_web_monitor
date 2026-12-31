"""Local transport coordinator mixin for EG4 Web Monitor integration.

This mixin handles all local transport logic (Modbus TCP, WiFi Dongle,
Modbus Serial) including device discovery, data reading, parallel group
aggregation, and static entity creation.
"""

import asyncio
from builtins import BaseExceptionGroup
from collections.abc import Mapping
import logging
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from pylxpweb.constants import (
    DEVICE_TYPE_CODE_LXP_LB,
    DEVICE_TYPE_CODE_PV_SERIES,
    DEVICE_TYPE_CODE_SNA_PRO_EU,
)
from pylxpweb.devices.inverters.base import BaseInverter
from pylxpweb.exceptions import LuxpowerDeviceError
from . import repair_registry as ir
from ._config_flow.helpers import family_to_store, store_type_codes
from .const import (
    CONF_GRID_TYPE,
    CONF_INCLUDE_AC_COUPLE_PV,
    CONNECTION_TYPE_DONGLE,
    CONNECTION_TYPE_LOCAL,
    CONNECTION_TYPE_MODBUS,
    DEFAULT_INVERTER_FAMILY,
    DEFAULT_MODBUS_PORT,
    DOMAIN,
    GRID_TYPE_SPLIT_PHASE,
    HYBRID_EXCLUDED_SENSORS,
    INVERTER_FAMILY_DEFAULT_MODELS,
    INVERTER_FAMILY_LXP,
    MANUFACTURER,
    PV3_SENSORS,
)
from .coordinator_mixins import (
    BATTERY_CARRY_FORWARD_MAX_AGE,
    _PARAMETER_RETRY_INTERVAL,
    _MixinBase,
    apply_gridboss_to_parallel_group,
    compute_total_inverter_power_kw,
    detect_inverter_features,
    drop_dead_inverter_grid_legs,
    is_transport_link_down,
)
from .bus_eligibility import evaluate_bus_owner_eligibility
from .coordinator_mappings import (
    ALL_INVERTER_SENSOR_KEYS,
    BATTERY_BANK_CORE_KEYS,
    GRIDBOSS_STATIC_ENTITY_KEYS,
    PARALLEL_GROUP_GRIDBOSS_KEYS,
    PARALLEL_GROUP_SENSOR_KEYS,
    _build_battery_bank_sensor_mapping,
    _build_energy_sensor_mapping,
    _build_gridboss_sensor_mapping,
    _build_individual_battery_mapping,
    _build_runtime_sensor_mapping,
    _apply_grid_type_override,
    _build_transport_configs,
    _features_from_family,
    _get_transport_label,
    _supports_three_phase_context,
    alias_common_voltage_sensors,
    blank_incomplete_group_energy,
    compute_bank_charge_rate,
    compute_parallel_group_charge_rate,
    compute_parallel_group_soc,
    group_member_sensors,
)
from .energy_evidence import (
    consumption_evidence,
    local_daily_evidence,
    mapped_daily_evidence,
    aggregate_daily_evidence,
    reconcile_daily_evidence,
)
from .group_day_alignment import GroupDayState, withhold_staggered_daily_resets
from .energy_provenance import (
    consumption_operand_keys,
    local_consumption_basis,
    local_daily_sample_times,
    mapped_daily_sample_times,
    aggregate_daily_sample_times,
)
from .const.midbox import (
    MIDBOX_OPTION_READ_BLOCKS,
    MIDBOX_REG_SMART_PORT_FUNCTIONS,
    decode_midbox_options,
)
from .gridboss_topology import group_consumption_source
from .endpoint_bus import EndpointBusCapability, physical_endpoint_key
from .parameter_settings import freshness_snapshot
from .smart_port_devices import serials_awaiting_port_mode
from .utils import (
    apply_firmware_rules,
    has_lxp_lb_br_serial,
    drop_missing_load_energy,
    battery_row_is_absent,
    is_hybrid_family,
    is_offgrid_family,
    known_firmware_version,
    local_battery_key,
)

_LOGGER = logging.getLogger(__name__)

# Register 99 (charge voltage reference) feeds only the read-only,
# disabled-by-default diagnostic sensor (#626). It is read as its own
# single-register range, NOT widened into (100, 4): a firmware that rejects
# it must not fail the 100-103 controls' read. It is also OPTIONAL — a failed
# read is logged at debug and leaves the parameter read complete, so it
# neither carries a stale "99" forward nor puts the device on the #282 retry
# floor (which would re-read every range every 2 minutes for a register
# nothing writes). The cost is one extra Modbus read per parameter cycle.
# pylxpweb has no local name for register 99, so it surfaces under the raw
# "99" key; pylxpweb's attached-transport read already covers it inside its
# contiguous (0, 125) range in HYBRID.
_REG99_RANGE: tuple[int, int] = (99, 1)
# Holding registers 12-14 are the inverter clock (#728). This cached read is
# EVIDENCE ONLY: the words carry no acquisition time, so the clock-discipline
# policy never uses them (clock_discipline.py takes its own timed reads). It
# is optional for the same reasons as register 99, and like it surfaces under
# the raw "12"/"13"/"14" keys because pylxpweb has no name for them. Nothing in
# the integration writes these registers.
_CLOCK_RANGE: tuple[int, int] = (12, 3)
# PV Charge Priority stop voltage (#617), shown read-only. Not joined with the read
# of register 202: firmware that refuses 201 would take that control's value along.
_REG201_RANGE: tuple[int, int] = (201, 1)
_OPTIONAL_PARAMETER_RANGES: frozenset[tuple[int, int]] = frozenset(
    {_REG99_RANGE, _REG201_RANGE, _CLOCK_RANGE}
)


if TYPE_CHECKING:
    from pylxpweb.transports.data import BatteryData

# Minimum battery serial length to consider valid.  Shorter serials are
# likely truncated register reads from incomplete CAN bus transfers and
# are skipped to avoid creating phantom battery entities.
_MIN_SERIAL_LENGTH = 10

# Individual-battery register slots per atomic read (5002+, 4 slots × 30
# registers fits the FC04 125-register PDU limit; there is no readable 5th
# slot — #170).  More distinct serials than slots means the firmware rotates
# batteries through the fixed slots, so pre-#252 positional keys were
# assigned in an order this session cannot reconstruct.
_BATTERY_SLOTS_PER_PAGE = 4

# A serial-less battery slot must persist this many data-bearing polls before
# its positional fallback entry is exposed.  Gives slow firmware a chance to
# surface the CAN serial first, so the late-battery listener never
# instantiates a positional entity that a serial-based identity is about to
# replace (#252 cold-start sequence).
_NO_SERIAL_EXPOSE_POLLS = 3

# Minimum seconds between retries of failed local-transport attaches
# (eg4-05l).  Long enough that a wedged dongle isn't hammered (each attempt
# costs up to 3 connect timeouts), short enough that the post-restart
# stale-TCP-slot window — typically 1-5 minutes — recovers promptly.
ATTACH_RETRY_INTERVAL_SECONDS = 60.0

_LOCAL_TRANSPORT_LINK_DOWN_ERROR = "Local transport link down"
_LOCAL_DATA_PROCESSING_ERROR = "Local data processing failed"

# GridBOSS smart port option reads (_read_midbox_smart_port_options): each
# block gets one immediate retry, and a full read that lost a block is
# retried this soon instead of waiting out the parameter refresh interval.
_MIDBOX_READ_ATTEMPTS = 2
_MIDBOX_READ_RETRY_DELAY = 0.5
_MIDBOX_OPTION_RETRY_SECONDS = 120.0
_MIDBOX_OPTION_WARN_FAILURES = 3

# A local device that gives no firmware version is asked again this often (#850).
# On every poll, a device that never answers would cost a timeout each time.
FIRMWARE_RETRY_SECONDS = 120.0


def _static_model(config: Mapping[str, Any]) -> str:
    """Return the model to show until the first live poll.

    Entries from version 1 store none. The live poll then names the device after
    its family, so this does too: Home Assistant would otherwise rename
    "18kPV 1234567890" to "Unknown 1234567890" at every start. The power rating
    isn't known yet, so an SNA PRO-EU 6.5K is named without it.
    """
    if model := config.get("model"):
        return str(model)
    if config.get("is_gridboss", False):
        return "GridBOSS"
    if config.get("device_type_code") == DEVICE_TYPE_CODE_SNA_PRO_EU:
        return "SNA PRO-EU"
    family = config.get("inverter_family", DEFAULT_INVERTER_FAMILY)
    return INVERTER_FAMILY_DEFAULT_MODELS.get(family, "18kPV")


async def _local_firmware_version(
    cache: dict[str, str], attempts: dict[str, float], serial: str, transport: Any
) -> str:
    """Read the firmware version of a local device until it answers once.

    pylxpweb returns "" for a failed read. "Unknown" is only the answer for this
    poll then. In the cache it would stay until a reload (#850).
    """
    if serial in cache:
        return cache[serial]
    read = getattr(transport, "read_firmware_version", None)
    if read is None:
        return "Unknown"
    now = time.monotonic()
    last = attempts.get(serial)
    if last is not None and now - last < FIRMWARE_RETRY_SECONDS:
        return "Unknown"
    attempts[serial] = now
    version = await read()
    if known_firmware_version({"firmware_version": version}) is None:
        return "Unknown"
    cache[serial] = version
    return str(version)


def _refresh_6000xp_model(
    registry: dr.DeviceRegistry, entry_id: str, serial: str
) -> None:
    """Correct #740 metadata only on the sole owning entry, preserving user names."""
    device = registry.async_get_device(identifiers={(DOMAIN, serial)})
    if device and device.config_entries == {entry_id} and device.model == "EG4-12KXP":
        registry.async_update_device(device.id, model="EG4-6KXP")


def _stale_parallel_member_error(
    devices: dict[str, Any], member_serials: list[str]
) -> str:
    """Describe why a parallel aggregate cannot be considered fresh."""
    serials = sorted(member_serials)
    if all(
        devices.get(serial, {}).get("error") == _LOCAL_TRANSPORT_LINK_DOWN_ERROR
        for serial in serials
    ):
        reason = _LOCAL_TRANSPORT_LINK_DOWN_ERROR
    else:
        reason = "Stale local data"
    return f"{reason} for member(s): {', '.join(serials)}"


def parameters_hold_cloud_values(params: Any) -> bool:
    """Whether a parameter cache contains values from a cloud read (#724).

    The cloud returns HOLD_* value parameters as strings; pylxpweb's local
    read returns ints for them (its only string values are the deci-scaled
    ``_12K_HOLD_*`` peak-shaving keys, which do not start with ``HOLD_``).
    """
    if not isinstance(params, dict):
        return False
    return any(
        isinstance(value, str) and key.startswith("HOLD_")
        for key, value in params.items()
    )


class _RefreshParameterRead:
    """The parameter registers that this poll's ``refresh()`` read.

    Once an hour ``refresh()`` reads H0-H249, and the entity parameter read
    needs most of the same registers a moment later. Create this before
    ``refresh()``; afterwards it tells which values need no second read.
    """

    def __init__(self, inverter: Any) -> None:
        """Note the last read and the write mark before ``refresh()``."""
        self._inverter = inverter
        self._write_mark = getattr(inverter.transport, "write_mark", None)
        before = freshness_snapshot(inverter)
        self._generation = None if before is None else before.generation
        # A read that is already running, such as the one after a control write,
        # can end during this poll with values from before the write mark.
        reading = getattr(inverter, "_parameters_cache_lock", None)
        if reading is None or reading.locked():
            self._generation = None

    def overwritten(self, bus: EndpointBusCapability) -> bool:
        """Whether a write may have reached the inverter since before ``refresh()``.

        Also true when ``bus`` is not the endpoint that ``refresh()`` used.
        """
        return self._write_mark is None or bus.write_mark != self._write_mark

    def by_register(self, bus: EndpointBusCapability) -> dict[int, dict[str, Any]]:
        """Named values per register, for the registers read in this poll.

        Empty when ``refresh()`` served its cache, read from the cloud, or may
        have been overtaken by a write. A failed range is missing.
        """
        if self._generation is None or self.overwritten(bus):
            return {}
        freshness = freshness_snapshot(self._inverter)
        if (
            freshness is None
            or freshness.generation == self._generation
            or freshness.last_read.source != "local"
        ):
            return {}
        values: dict[int, dict[str, Any]] = {}
        for key in freshness.last_read.keys:
            register = freshness.observation(key).register
            if register is not None:
                values.setdefault(register, {})[key] = self._inverter.parameters[key]
        return values


class LocalTransportMixin(_MixinBase):
    """Mixin handling local transport operations for the coordinator."""

    def _merge_round_robin_batteries(
        self,
        inverter_serial: str,
        transport_batteries: list["BatteryData"],
        reported_count: int | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Merge transport battery slot data into the round-robin cache.

        Some inverter firmware rotates which physical batteries appear in the
        fixed Modbus register slots (5002+) on each CAN bus poll.  This method
        accumulates readings keyed by battery serial so that all batteries
        eventually appear as HA entities.

        Batteries are keyed by their canonical serial-based key (#252) —
        identical to the key the CLOUD path derives for the same battery — so
        mode migrations never duplicate battery devices.  Batteries without a
        CAN serial keep the positional slot key, debounced by
        ``_NO_SERIAL_EXPOSE_POLLS`` so a late-arriving serial claims the
        identity before any positional entity is instantiated.

        Args:
            inverter_serial: Parent inverter serial number.
            transport_batteries: List of BatteryData from current poll.
            reported_count: Battery count from reg 96, when available.  Only
                used as a rotation hint (values > slots-per-page); reg 96 is
                unreliable (#258) so it never gates battery creation here.

        Returns:
            Full battery dict for device_data["batteries"], containing all
            batteries seen so far (not just this poll cycle).
        """
        if inverter_serial not in self._battery_rr_cache:
            self._battery_rr_cache[inverter_serial] = {}
            self._battery_serial_to_key[inverter_serial] = {}
            self._battery_next_index[inverter_serial] = 1

        cache = self._battery_rr_cache[inverter_serial]
        legacy_key_map = self._battery_serial_to_key[inverter_serial]
        fallback_keys = self._battery_fallback_keys.setdefault(inverter_serial, set())
        noserial_polls = self._battery_noserial_polls.setdefault(inverter_serial, {})

        poll_serials: list[str] = []
        poll_slots_skipped = 0
        new_serials: list[str] = []
        key_migrations: dict[str, str] = {}
        # Canonical keys claimed this poll → slot, for duplicate detection.
        keys_this_poll: dict[str, int] = {}
        # Exposure record for the shifted-slot retirement sweep (#302):
        # positional keys re-claimed by a serial-less battery this poll, and
        # every virtual slot the transport served this poll in ANY state
        # (ghost, truncated, serial-less or serial) — a slot absent from the
        # served set is an upstream reservation hole, never a transient.
        positional_keys_this_poll: set[str] = set()
        slots_this_poll: set[int] = set()

        for batt in transport_batteries:
            slots_this_poll.add(batt.battery_index)
            # Skip empty register slots only.  A row keeping live current or
            # temperature after losing its cell block is present-but-degraded
            # and stays in the bank — see battery_row_is_absent (#506).
            if battery_row_is_absent(batt):
                poll_slots_skipped += 1
                _LOGGER.debug(
                    "RR [%s] slot %d: skipped (no CAN data, voltage=%s soc=%s)",
                    inverter_serial,
                    getattr(batt, "battery_index", -1),
                    batt.voltage,
                    batt.soc,
                )
                continue

            slot: int = batt.battery_index
            bat_serial: str = getattr(batt, "serial_number", "") or ""
            if not bat_serial:
                # No serial → positional slot keying (pre-round-robin firmware
                # or battery without CAN serial), debounced: expose only after
                # the slot has reported serial-less data several polls in a
                # row, so a slow-to-arrive serial can claim the identity first
                # (#252 cold start — see _NO_SERIAL_EXPOSE_POLLS).
                seen_polls = noserial_polls.get(slot, 0) + 1
                noserial_polls[slot] = seen_polls
                fallback_key = f"{inverter_serial}-{slot + 1:02d}"
                if seen_polls < _NO_SERIAL_EXPOSE_POLLS:
                    poll_slots_skipped += 1
                    _LOGGER.debug(
                        "RR [%s] slot %d: no serial, holding positional key %s "
                        "(%d/%d polls before exposure)",
                        inverter_serial,
                        slot,
                        fallback_key,
                        seen_polls,
                        _NO_SERIAL_EXPOSE_POLLS,
                    )
                    continue
                fallback_keys.add(fallback_key)
                positional_keys_this_poll.add(fallback_key)
                cache[fallback_key] = _build_individual_battery_mapping(batt)
                _LOGGER.debug(
                    "RR [%s] slot %d: no serial, fallback key %s (V=%.1f SoC=%s)",
                    inverter_serial,
                    slot,
                    fallback_key,
                    batt.voltage or 0.0,
                    batt.soc,
                )
                continue

            # Skip truncated serials from incomplete register reads.
            # e.g. "Batter" or "y_ID_03" instead of "Battery_ID_03".
            # The real battery will appear with its full serial on a
            # future rotation cycle.
            if len(bat_serial) < _MIN_SERIAL_LENGTH:
                poll_slots_skipped += 1
                _LOGGER.debug(
                    "RR [%s] slot %d: skipping truncated serial %r (len=%d < %d)",
                    inverter_serial,
                    slot,
                    bat_serial,
                    len(bat_serial),
                    _MIN_SERIAL_LENGTH,
                )
                continue

            poll_serials.append(bat_serial)

            # Canonical serial-based key — identical to the CLOUD-derived key
            # for the same battery (#252).
            battery_key = local_battery_key(inverter_serial, bat_serial, slot)

            # Same-poll canonical collision (duplicate/misreported serials):
            # two slots claiming one identity means last-write-wins data and
            # unsafe registry migration.  Keep positional disambiguation for
            # the colliding battery and stop trusting migration for this
            # inverter.
            if battery_key in keys_this_poll:
                self._suppress_battery_migration(
                    inverter_serial,
                    f"slots {keys_this_poll[battery_key]} and {slot} both "
                    f"resolve to battery identity {battery_key!r}",
                    level=logging.WARNING,
                )
                collision_key = f"{inverter_serial}-{slot + 1:02d}"
                fallback_keys.add(collision_key)
                positional_keys_this_poll.add(collision_key)
                cache[collision_key] = _build_individual_battery_mapping(batt)
                continue
            keys_this_poll[battery_key] = slot

            # A serial now claims this slot: retire the slot's positional
            # fallback entry — it was the same physical battery read before
            # its serial became available (#252 cold-start P0).  The rr-cache
            # never evicts on its own, so without this the stale positional
            # twin would shadow the serial identity forever (and its presence
            # in the active-key set would permanently block the migration).
            noserial_polls.pop(slot, None)
            slot_fallback_key = f"{inverter_serial}-{slot + 1:02d}"
            if slot_fallback_key in fallback_keys:
                fallback_keys.discard(slot_fallback_key)
                if slot_fallback_key != battery_key:
                    cache.pop(slot_fallback_key, None)
                    # Retirement is authoritative across BOTH sticky layers
                    # (#258 review P1): the carry-forward cache published this
                    # positional key on earlier cycles and would resurrect it
                    # otherwise (a no-serial mapping carries no serial for the
                    # supersede guard to match).
                    self._battery_carry_forward.get(inverter_serial, {}).pop(
                        slot_fallback_key, None
                    )
                    _LOGGER.debug(
                        "RR [%s] slot %d: retired positional fallback %s "
                        "(serial %s now known)",
                        inverter_serial,
                        slot,
                        slot_fallback_key,
                        bat_serial,
                    )

            # On first encounter, also reproduce the legacy positional key the
            # pre-#252 code would have assigned (same first-seen order) so any
            # existing registry entries can be renamed to the canonical key.
            if bat_serial not in legacy_key_map:
                idx = self._battery_next_index[inverter_serial]
                legacy_key_map[bat_serial] = f"{inverter_serial}-{idx:02d}"
                self._battery_next_index[inverter_serial] = idx + 1
                new_serials.append(bat_serial)
                key_migrations[legacy_key_map[bat_serial]] = battery_key

            cache[battery_key] = _build_individual_battery_mapping(batt)
            _LOGGER.debug(
                "RR [%s] slot %d: serial=%s → key=%s (V=%.1f SoC=%d%%)",
                inverter_serial,
                slot,
                bat_serial,
                battery_key,
                batt.voltage or 0.0,
                batt.soc or 0,
            )

        # Shifted-slot positional retirement (#302).  When a positional slot's
        # serial becomes readable, pylxpweb (post pylxpweb#204) evicts its
        # "pos:N" accumulator entry and mints the serial a NEW virtual slot —
        # preserving the old slot as a reservation hole — so the serial's
        # battery_index no longer points at the slot whose positional key was
        # exposed.  The same-slot retirement above then misses the exposed
        # key, leaving a frozen positional twin (until the 6h age bound,
        # #300) and a stale debounce counter that keeps blocking the #252
        # registry migration through active_keys below.
        #
        # BatteryData carries no bank-position metadata that survives the
        # eviction, so the exposed key is matched by ABSENCE instead of by
        # position: the transport serves its full accumulator on every poll,
        # so an exposed positional key that no serial-less battery re-claimed
        # this poll has been evicted upstream — exactly the pos:N entries the
        # arriving serial(s) reconciled.  Gated on new_serials so the swept
        # polls are precisely the reconciliation events; steady-state polls
        # (including transient ghost reads of a still-serial-less battery)
        # keep the pre-#302 behavior.
        if new_serials:
            for stale_key in sorted(fallback_keys - positional_keys_this_poll):
                fallback_keys.discard(stale_key)
                # A placeholder serial (Battery_ID_NN) can canonically claim
                # the very key it was exposed under — never drop a mapping a
                # serial owns as of this poll.
                if stale_key not in keys_this_poll:
                    cache.pop(stale_key, None)
                    self._battery_carry_forward.get(inverter_serial, {}).pop(
                        stale_key, None
                    )
                # INFO once per key (mirrors _suppress_battery_migration): the
                # #252 migration renames first-seen-order legacy keys, which
                # need not match this slot-position fallback, so the retired
                # key's HA device/entities can survive as registry orphans the
                # user has to remove manually.  Flapping-serial repeats DEBUG.
                level = (
                    logging.DEBUG
                    if stale_key in self._battery_shift_retire_logged
                    else logging.INFO
                )
                self._battery_shift_retire_logged.add(stale_key)
                _LOGGER.log(
                    level,
                    "RR [%s]: retired stale positional battery fallback %s — "
                    "its serial became readable at a shifted slot (new "
                    "serial(s): %s). If a battery device/entities keyed %r "
                    "remain in Home Assistant, they are orphaned and can be "
                    "removed from the device page (#302)",
                    inverter_serial,
                    stale_key,
                    new_serials,
                    stale_key,
                )
            # Debounce counters whose slot the transport did not serve AT ALL
            # this poll belong to upstream-evicted reservation holes — pop
            # them (a stale pending counter would otherwise inject a phantom
            # positional key into active_keys below, permanently blocking the
            # one-shot #252 migration).  Slots served in any state — including
            # ghost or truncated reads that skipped the counter increment —
            # keep their debounce progress.
            for stale_slot in [s for s in noserial_polls if s not in slots_this_poll]:
                noserial_polls.pop(stale_slot)

        if key_migrations:
            # Rotation trust guard: with more distinct serials than register
            # slots (or reg 96 reporting more), the firmware rotates batteries
            # through the slots and the pre-#252 positional keys were assigned
            # in an order this session cannot reconstruct — renaming could
            # bind battery X's history to battery Y.  Leave the positional
            # registry rows untouched as orphans; live data still converges on
            # the serial-based keys.
            if (
                len(legacy_key_map) > _BATTERY_SLOTS_PER_PAGE
                or (reported_count or 0) > _BATTERY_SLOTS_PER_PAGE
            ):
                self._suppress_battery_migration(
                    inverter_serial,
                    f"rotating pack ({len(legacy_key_map)} distinct serials "
                    f"seen, reg-96 count {reported_count}); legacy positional "
                    "history is not attributable",
                )
            else:
                # Debounced no-serial slots count as active: their positional
                # key belongs to a live battery even before exposure.
                active_keys = set(cache) | {
                    f"{inverter_serial}-{s + 1:02d}" for s in noserial_polls
                }
                self._register_battery_key_migrations(
                    inverter_serial, key_migrations, active_keys
                )

        _LOGGER.debug(
            "RR [%s] poll summary: %d responded, %d skipped, "
            "%d new serials, %d total cached | "
            "this_poll=%s | all_known=%s",
            inverter_serial,
            len(poll_serials),
            poll_slots_skipped,
            len(new_serials),
            len(cache),
            poll_serials,
            list(legacy_key_map.keys()),
        )

        # Age-based eviction must run on every merge, not only on empty
        # polls: this method returns the full accumulated cache, so once any
        # battery has been seen device_data["batteries"] is never empty and
        # the empty-poll re-serve branch downstream is unreachable.  Without
        # this, a physically removed pack would be re-served with frozen
        # values until restart.  Mirrors the unconditional HYBRID/CLOUD
        # bound in _apply_battery_carry_forward.  Rotating batteries are
        # safe: their mapping is re-stamped whenever their page comes
        # around, well within the bound.
        self._evict_aged_rr_batteries(inverter_serial)

        return dict(cache)

    def _evict_aged_rr_batteries(self, inverter_serial: str) -> None:
        """Evict round-robin cache entries aged past the carry-forward bound.

        An entry whose ``battery_last_seen`` is older than
        BATTERY_CARRY_FORWARD_MAX_AGE is a physically removed pack, not a
        transient — evict it from the rr-cache (and the carry-forward
        layer, which would otherwise resurrect it) so removal converges
        without an HA restart (#258 review).
        """
        cache = self._battery_rr_cache.get(inverter_serial)
        if not cache:
            return
        now = dt_util.utcnow()
        aged = [
            key
            for key, mapping in cache.items()
            if isinstance(
                last_seen := mapping.get("battery_last_seen"),
                datetime,
            )
            and now - dt_util.as_utc(last_seen) > BATTERY_CARRY_FORWARD_MAX_AGE
        ]
        for key in aged:
            cache.pop(key, None)
            self._battery_carry_forward.get(inverter_serial, {}).pop(key, None)
        if aged:
            _LOGGER.info(
                "LOCAL: Evicting %d batteries for %s not seen for "
                "over %s (physically removed or permanently "
                "vanished): %s",
                len(aged),
                inverter_serial,
                BATTERY_CARRY_FORWARD_MAX_AGE,
                aged,
            )

    async def _read_modbus_parameters(
        self,
        transport: EndpointBusCapability,
        device_data: dict[str, Any] | None = None,
        device: Any = None,
        earlier: _RefreshParameterRead | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Read configuration parameters using library's named parameter mapping.

        Uses pylxpweb's read_named_parameters() which maps Modbus registers
        to HTTP API-style parameter names automatically.

        Args:
            transport: ModbusTransport or DongleTransport instance
            device_data: The device's per-cycle data dict (with ``features``)
                for family-gated ranges; None reads the family-agnostic set.
            device: The BaseInverter owning ``transport``, for the link-down
                gate below; None skips the gate (direct-transport callers).
            earlier: What this poll's ``refresh()`` read. Ranges it covers
                completely are not read again.

        Returns:
            Tuple of (parameter dict matching HTTP API format, completeness
            flag). The flag is False when any register range failed or the
            link-down gate skipped the read — returned per call rather than
            stored on the instance because endpoint groups poll concurrently
            via ``asyncio.gather`` and a shared attribute lets one device's
            outcome clobber a sibling's before it is consumed (#282 would
            silently regress on multi-endpoint installs).
        """
        params: dict[str, Any] = {}
        # Link-down gate (pylxpweb#206/#208 parity): these targeted range
        # reads go straight to the raw transport, bypassing
        # BaseInverter.refresh() and its link-down probe rate limit, and
        # Python 3.11's asyncio.wait_for cannot interrupt an in-flight
        # pymodbus read — every range would walk into the dead RS485 link
        # for a multi-minute stall.  Report the skip as INCOMPLETE so the
        # #282 machinery treats it exactly like a failed read: callers
        # carry last-known values forward and keep the device queued for a
        # floored retry.  Link state is (re-)evaluated here AFTER this
        # cycle's refresh() probe ran, so the first cycle after link
        # recovery reads immediately.
        if device is not None and is_transport_link_down(device):
            _LOGGER.debug(
                "Skipping targeted parameter read for %s: local transport "
                "link is down (re-probed by the regular poll cycle)",
                getattr(device, "serial_number", "unknown"),
            )
            return params, False
        failed_ranges: list[str] = []
        # Completeness flag for the caller's sticky carry-forward + throttle
        # re-arm (#282): a partial read must not blank known parameter values
        # or arm the refresh throttle.
        complete = True

        try:
            # AC First schedule windows (152-157, GH #295): consumed only by
            # the EG4_OFFGRID-gated AC First time entities, so the range is
            # family-gated with the SAME fails-closed predicate as the entity
            # gate — non-SNA firmware that NAKs the range would otherwise mark
            # every parameter cycle incomplete and loop the #282 early retry
            # for registers nothing consumes. Evaluated per call (the caller
            # passes the freshly-built per-cycle device_data), so a family
            # detected after the first poll picks the range up on the next
            # parameter cycle. pylxpweb > 0.9.36b21 names these registers
            # HOLD_AC_FIRST_TIME_*; older releases surface the raw
            # "152".."157" keys — the time entities' alias chains handle both.
            ac_first_range: list[tuple[int, int]] = (
                [(152, 6)] if is_offgrid_family(device_data or {}) else []
            )

            # Peak Shaving (209-212), Generator (256-259) and Off-Grid
            # (269-274) schedule windows: consumed by the EG4_HYBRID-gated
            # schedule time entities (Generator is also created on EG4_OFFGRID).
            # Like the AC First (152, 6) read above, the ranges are family-gated
            # with the same fails-closed predicate — non-matching firmware that
            # NAKs them would otherwise mark every parameter cycle incomplete and
            # loop the #282 early retry for registers nothing consumes. Evaluated
            # per call (freshly-built per-cycle device_data). pylxpweb #209 names
            # these registers HOLD_{PEAK_SHAVING,GEN,OFF_GRID}_TIME_*; older
            # releases surface the raw address keys — the alias chains handle both.
            #
            # Generator (256-259) is read on BOTH families: the SNA12K-US probe
            # proves regs 256-259 carry HOLD_GEN_* names, so the NAK-risk
            # rationale for excluding offgrid does not apply, and reading it
            # closes the write-works-but-readback-missing gap for Generator
            # entities on LOCAL-only SNA. Peak Shaving / Off-Grid stay hybrid-only
            # (their params are absent on the SNA probe). The Generator read is
            # kept separate from Off-Grid (two reads, not one 256-274 span) to
            # skip the deliberately-unmapped 260-268 zone (model-dependent
            # HOLD_EXPORT_LOCK_POWER etc., pylxpweb inverter_holding.py) — 9
            # wasted reads avoided per hybrid poll.
            is_hybrid = is_hybrid_family(device_data or {})
            is_offgrid = is_offgrid_family(device_data or {})
            features = (device_data or {}).get("features") or {}
            has_start_soc = (
                is_offgrid or is_hybrid or bool(features.get("type_44_with_faab_27"))
            )
            hybrid_schedule_ranges: list[tuple[int, int]] = []
            if is_hybrid:
                # Daily Grid Peak Shaving block (#592): PS1 power (206,
                # deci-kW — encoding hardware-verified in #328), period-1
                # SOC/voltage floors (207/208) and the two schedule windows
                # (209-212) in ONE contiguous read. Family-gated: the SNA
                # probe shows the PS params absent from the offgrid template.
                hybrid_schedule_ranges.append((206, 7))  # Peak Shaving PS1
            if is_hybrid or is_offgrid:
                hybrid_schedule_ranges.append((256, 4))  # Generator charge
            if is_hybrid:
                hybrid_schedule_ranges.append((269, 6))  # Off-Grid
                # Period-2 SOC/voltage floors (218/219). Deliberately NOT
                # spanned from 206 (213-217 are unmapped) and stops at 219:
                # the SNA off-grid probe co-locates a 48-bit LSP-bypass bitmap
                # onto 219-221 (pylxpweb registers.py, the AC-couple SOC
                # note), which is why this read stays hybrid-gated.
                hybrid_schedule_ranges.append((218, 2))  # Peak Shaving PS2 floors
                # PS2 power (232, deci-kW). Single register: 229-231 are not
                # spanned (231 is an unknown field, never PS1) and 233 is the
                # quick-charge/extended bit word read elsewhere.
                hybrid_schedule_ranges.append((232, 1))  # Peak Shaving PS2 power

            # Read all parameter ranges using library's register-to-name mapping
            # The library handles bit field extraction automatically
            register_ranges = [
                # Inverter clock words (12-14): optional evidence read (#728),
                # see _OPTIONAL_PARAMETER_RANGES above.
                _CLOCK_RANGE,
                (
                    20,
                    3,
                ),  # PV input mode (20), function enable (21), PV start voltage (22)
                # Power settings + AC charge/discharge (64-79, incl. the
                # forced charge schedule 76-81) + forced discharge power/SOC
                # (82-83, GH #207) + the forced discharge schedule windows
                # (84-89, newly covered for GH #295) — one widened read
                # keeps the Modbus budget flat vs separate (82, 2)/(84, 6)
                # reads. Deliberately NOT family-gated: the forced charge
                # (76-81) and forced discharge (84-89) schedule entities are
                # suppressed on EG4_OFFGRID, but the registers sit inside the
                # shared range consumed by ungated controls (64-67, 82-83)
                # and READ fine on the family — only the cloud WRITE is
                # rejected (#295); splitting the range would cost extra
                # Modbus reads for nothing.
                (64, 26),
                # Charge voltage reference (99): its own OPTIONAL range, see
                # _OPTIONAL_PARAMETER_RANGES below (#626 review).
                _REG99_RANGE,
                (
                    100,
                    4,
                ),  # Off-grid cutoff voltage (100), charge/discharge current
                # (101-102), grid sell back power percent (103, GH #135)
                (105, 2),  # On-grid SOC cutoff (105-106)
                (110, 1),  # System function register (bit fields)
                # P_to_user start discharge/charge thresholds (116-117, GH
                # #272). Reg 116 surfaces under pylxpweb's local name-map key
                # (HOLD_PTOUSER_START_DISCHARGE); reg 117 has no name mapping
                # anywhere, so read_named_parameters emits the raw "117" key.
                (116, 2),
                (125, 1),  # Off-grid SOC cutoff (HOLD_SOC_LOW_LIMIT_EPS_DISCHG)
                *ac_first_range,  # (152, 6) on EG4_OFFGRID only (GH #295)
                # AC charge start/stop voltage (158-159); on the families
                # that create the reg-160 AC Charge Start Battery SOC
                # entity (EG4_OFFGRID + EG4_HYBRID — the same gates
                # number.py applies), and on 18kPVs that report type code
                # 44 (#859), the read widens to cover the AC-charge
                # SOC window (160-161, GH #331) — same widen-don't-split
                # rationale as (64, 26): one Modbus read either way. A
                # pure-LOCAL grid-tied unit reads exclusively from this
                # cache, so without the widened read its Start entity would
                # sit at unknown forever (PR #488 review item 1). Both
                # registers surface under pylxpweb's name-map keys
                # (HOLD_AC_CHARGE_{START,END}_BATTERY_SOC; reg 161 named
                # from 0.9.36b28 — older releases emit the raw "161"
                # fallback key, which nothing consumes until the pin bump).
                # Hybrid read evidence is a single FlexBOSS21; a family
                # member whose firmware NAKs reads past 159 would take the
                # working 158-159 voltage params down with the widened read
                # and mark every parameter cycle incomplete (#282 retry
                # loop) — split into (158, 2) + (160, 2) if that report
                # ever arrives.
                (158, 4 if has_start_soc else 2),
                (169, 1),  # On-grid end-of-discharge voltage (HOLD_ONGRID_EOD_VOLTAGE)
                (
                    179,
                    1,
                ),  # Extended functions (FUNC_BAT_CHARGE/DISCHARGE_CONTROL, etc.)
                _REG201_RANGE,
                # Stop discharge voltage (_12K_HOLD_STOP_DISCHG_VOLT, decivolts
                # raw — bead eg4-aa3t). Older pylxpweb without the reg-202 name
                # mapping surfaces this read under the raw key "202" (unused).
                (202, 1),
                (227, 2),  # System charge SOC limit (227) + voltage limit (228)
                # Registers 231-232 were once read here as "grid peak shaving
                # power" — removed (eg4-gfu5): PS1 actually lives at reg 206
                # (231 is an unknown, unnamed register). Reg 206 is read via
                # the family-gated (206, 7) daily peak-shaving frame in
                # hybrid_schedule_ranges above (PS1 power + period-1 SOC /
                # voltage + both schedule windows, #328/#592); PS2 power (232)
                # has its own single-register entry there.
                (233, 1),  # Extended functions 2 (FUNC_BATTERY_BACKUP_CTRL, etc.)
                # Peak Shaving / Generator / Off-Grid schedules — EG4_HYBRID
                # only (209-212, 256-274). See hybrid_schedule_ranges above.
                *hybrid_schedule_ranges,
            ]

            known = earlier.by_register(transport) if earlier else {}

            def is_known(span: tuple[int, int]) -> bool:
                return all(register in known for register in range(span[0], sum(span)))

            # Known ranges come last: a write may go out while the others are
            # read. Then the values from refresh() may be older than the write,
            # and the known ranges are read again too.
            for start, count in sorted(register_ranges, key=is_known):
                if (
                    earlier
                    and is_known((start, count))
                    and not earlier.overwritten(transport)
                ):
                    for register in range(start, start + count):
                        params.update(known[register])
                    continue
                try:
                    named_params = await transport.read_named_parameters(start, count)
                    params.update(named_params)
                except Exception as range_err:
                    if (start, count) in _OPTIONAL_PARAMETER_RANGES:
                        _LOGGER.debug(
                            "Optional param register range %d-%d not read (%s); "
                            "the parameter read stays complete",
                            start,
                            start + count - 1,
                            range_err,
                        )
                        continue
                    failed_ranges.append(f"{start}-{start + count - 1}")
                    _LOGGER.debug(
                        "Failed to read param registers %d-%d: %s",
                        start,
                        start + count - 1,
                        range_err,
                    )

            if failed_ranges:
                complete = False
                _LOGGER.debug(
                    "Parameter read incomplete (register range(s) %s failed); "
                    "keeping last-known values for those parameters and "
                    "retrying early (#282)",
                    ", ".join(failed_ranges),
                )

            _LOGGER.debug("Read %d parameters from Modbus registers", len(params))
            # Debug: log key number entity parameters
            key_params = {
                k: v
                for k, v in params.items()
                if k
                in (
                    "HOLD_CHG_POWER_PERCENT_CMD",  # PV Charge Power (reg 64)
                    "HOLD_DISCHG_POWER_PERCENT_CMD",  # Discharge Power (reg 65)
                    "HOLD_AC_CHARGE_POWER_CMD",  # AC Charge Power (reg 66)
                    "HOLD_AC_CHARGE_SOC_LIMIT",  # AC Charge SOC Limit (reg 67)
                    "HOLD_LEAD_ACID_CHARGE_RATE",  # Charge Current (reg 101)
                    "HOLD_LEAD_ACID_DISCHARGE_RATE",  # Discharge Current (reg 102)
                    "HOLD_DISCHG_CUT_OFF_SOC_EOD",  # On-Grid SOC (reg 105)
                    "HOLD_SOC_LOW_LIMIT_EPS_DISCHG",  # Off-Grid SOC (reg 125)
                    "HOLD_SYSTEM_CHARGE_SOC_LIMIT",  # System Charge SOC (reg 227)
                )
            }
            if key_params:
                _LOGGER.debug("Number entity params: %s", key_params)

        except Exception as err:
            complete = False
            _LOGGER.warning("Failed to read parameters from Modbus: %s", err)

        return params, complete

    async def _read_midbox_block(
        self, transport: EndpointBusCapability, start: int, count: int
    ) -> dict[int, int]:
        """Read a block of GridBOSS holding registers, retrying once.

        The GridBOSS dongle is shared with the cloud connection, and a read
        occasionally fails on a response routed to the cloud request
        instead ("misrouted cloud response"); an immediate retry clears it.
        A result missing any requested register counts as a failure.

        Raises:
            Exception: The last read failure after the retry.
        """
        from pylxpweb.transports.exceptions import TransportReadError

        wanted = range(start, start + count)
        for attempt in range(1, _MIDBOX_READ_ATTEMPTS + 1):
            try:
                raw = await transport.read_parameters(start, count)
                if isinstance(raw, dict) and all(
                    isinstance(raw.get(register), int) for register in wanted
                ):
                    return {register: raw[register] for register in wanted}
                raise TransportReadError(
                    f"GridBOSS read {start}+{count} returned incomplete data"
                )
            except Exception:
                if attempt == _MIDBOX_READ_ATTEMPTS:
                    raise
                await asyncio.sleep(_MIDBOX_READ_RETRY_DELAY)
        raise AssertionError("unreachable")  # pragma: no cover

    async def _read_midbox_smart_port_options(
        self,
        transport: EndpointBusCapability,
        serial: str,
        *,
        poll_functions: bool = True,
    ) -> dict[str, Any]:
        """Read GridBOSS smart port and generator options for the parameter store.

        Returns the decoded cloud-named option values (layout and evidence in
        const/midbox.py) merged over the previous cycle's values.

        Cadence: register 229 — the per-port enables, which switch port
        power immediately — is read on every GridBOSS poll when
        ``poll_functions`` is set; the full option blocks (194-317, 2101)
        on the parameter refresh interval, retried after
        ``_MIDBOX_OPTION_RETRY_SECONDS`` when any block fails. Writes seed
        the store from their own verify read (write_midbox_options).

        A failed block carries its previous values forward (#282: a partial
        read must not blank known parameter values); entities stay on
        last-known state until a read lands, and show unavailable until the
        first one ever does.
        """
        previous = (self.data or {}).get("parameters", {}).get(serial) or {}
        now = time.monotonic()
        deadline = self._midbox_option_next_read.get(serial)
        full_read = deadline is None or now >= deadline
        if full_read:
            blocks = MIDBOX_OPTION_READ_BLOCKS
        elif poll_functions:
            blocks = ((MIDBOX_REG_SMART_PORT_FUNCTIONS, 1),)
        else:
            return dict(previous)

        read_generation = self._parameter_write_generation
        raw: dict[int, int] = {}
        failed = False
        try:
            if not transport.is_connected:
                await transport.connect()
            for start, count in blocks:
                try:
                    raw.update(await self._read_midbox_block(transport, start, count))
                except Exception as err:
                    failed = True
                    _LOGGER.debug(
                        "GridBOSS %s option read %s+%s failed: %s; carrying forward",
                        serial,
                        start,
                        count,
                        err,
                    )
        except Exception as err:
            failed = True
            _LOGGER.debug(
                "GridBOSS %s option read failed: %s; carrying forward", serial, err
            )

        if full_read:
            interval = self._parameter_refresh_interval.total_seconds()
            if failed:
                # Back off (2, 4, 8 … min, capped at the refresh interval) so a
                # block the firmware keeps rejecting doesn't poll forever.
                failures = self._midbox_option_failures.get(serial, 0) + 1
                self._midbox_option_failures[serial] = failures
                delay = min(_MIDBOX_OPTION_RETRY_SECONDS, interval)
                # Stop doubling at the cap: an unbounded exponent eventually
                # overflows even though min() would select the interval.
                for _ in range(failures - 1):
                    if delay >= interval:
                        break
                    delay = min(delay * 2, interval)
                if failures == _MIDBOX_OPTION_WARN_FAILURES:
                    _LOGGER.warning(
                        "GridBOSS %s smart port settings could not be fully read "
                        "%d times in a row; retrying every %.0f s at most",
                        serial,
                        failures,
                        interval,
                    )
            else:
                self._midbox_option_failures.pop(serial, None)
                delay = interval
            self._midbox_option_next_read[serial] = now + delay

        decoded = decode_midbox_options(raw)
        decoded = self._reconcile_parameter_read(
            serial,
            decoded,
            read_complete=False,
            read_generation=read_generation,
            observed_keys=decoded,
        )
        return {**previous, **decoded}

    def _build_local_device_data(
        self,
        inverter: BaseInverter,
        serial: str,
        model: str,
        firmware_version: str,
        connection_type: str,
    ) -> dict[str, Any]:
        """Build device data structure for local transport (Modbus/Dongle).

        Args:
            inverter: BaseInverter with populated transport data
            serial: Device serial number
            model: Device model name
            firmware_version: Firmware version string
            connection_type: CONNECTION_TYPE_MODBUS or CONNECTION_TYPE_DONGLE

        Returns:
            Dictionary with device data, sensors, and features
        """
        runtime = inverter.transport_runtime
        if runtime is None:
            from pylxpweb.transports.exceptions import TransportReadError

            raise TransportReadError(f"No transport runtime data for {serial}")
        features = self._extract_inverter_features(inverter)
        grid_type_override = self._get_device_grid_type(serial)
        if features and grid_type_override:
            _apply_grid_type_override(features, grid_type_override)
        answers = apply_firmware_rules(
            self._firmware_answers, serial, features, firmware_version, inverter.model
        )
        device_data: dict[str, Any] = {
            "type": "inverter",
            "model": model,
            "serial": serial,
            "firmware_version": firmware_version,
            "sensors": _build_runtime_sensor_mapping(
                runtime,
                supports_three_phase=_supports_three_phase_context(features),
            ),
            "batteries": {},
        }

        if energy_data := inverter.transport_energy:
            basis = local_consumption_basis(answers["two_pv_inputs"])
            operands = consumption_operand_keys(basis)
            device_data["consumption_evidence"] = consumption_evidence(energy_data)
            energy_sensors = _build_energy_sensor_mapping(energy_data, basis)
            drop_missing_load_energy(energy_sensors, features)
            device_data["sensors"].update(energy_sensors)
            device_data["consumption_basis"] = basis
            device_data["energy_sample_times"] = local_daily_sample_times(
                energy_sensors, energy_data, consumption_keys=operands
            )
            device_data["energy_evidence"] = local_daily_evidence(
                energy_sensors, energy_data, consumption_keys=operands
            )

        if battery_data := inverter.transport_battery:
            device_data["sensors"].update(
                _build_battery_bank_sensor_mapping(battery_data)
            )
            # Compute battery bank charge/discharge rate from merged sensor data
            compute_bank_charge_rate(device_data["sensors"])

        device_data["sensors"]["firmware_version"] = firmware_version
        device_data["sensors"]["connection_transport"] = _get_transport_label(
            connection_type
        )

        # Add computed sensors from inverter properties (for deprecated code path)
        if (val := inverter.consumption_power) is not None:
            device_data["sensors"]["consumption_power"] = val
        if (val := inverter.total_load_power) is not None:
            device_data["sensors"]["total_load_power"] = val
        if (val := inverter.battery_power) is not None:
            device_data["sensors"]["battery_power"] = val
        if (val := inverter.rectifier_power) is not None:
            device_data["sensors"]["rectifier_power"] = val
        if (val := inverter.power_to_user) is not None:
            device_data["sensors"]["grid_import_power"] = val

        transport = inverter.transport
        if transport and hasattr(transport, "host"):
            device_data["sensors"]["transport_host"] = transport.host

        # Add last_polled timestamp so users can see when data was last fetched
        # (not just when it last changed)
        device_data["sensors"]["last_polled"] = dt_util.utcnow()

        # Extract features for capability-based sensor filtering
        if features:
            device_data["features"] = features
            _LOGGER.debug(
                "%s: Features for %s: %s",
                connection_type.upper(),
                serial,
                features,
            )
            alias_common_voltage_sensors(device_data["sensors"], features)

        # Drop per-inverter grid per-leg voltage when it reads 0/None (regs
        # 193/194 are firmware-zero on EG4 split-phase; real per-leg grid
        # voltage comes from the GridBOSS CTs — issue #243).
        drop_dead_inverter_grid_legs(device_data["sensors"])

        return device_data

    async def _async_update_local_transport_data(
        self,
        transport: EndpointBusCapability,
        serial: str,
        model: str,
        connection_type: str,
    ) -> dict[str, Any]:
        """Fetch data from a single local transport (Modbus or Dongle).

        DEPRECATED: Used by _async_update_modbus_data/_async_update_dongle_data.
        Remove in v4.0 — use CONNECTION_TYPE_LOCAL with local_transports instead.
        Does NOT support GridBOSS devices (only creates BaseInverter).

        Args:
            transport: The transport instance to use
            serial: Device serial number
            model: Device model name
            connection_type: CONNECTION_TYPE_MODBUS or CONNECTION_TYPE_DONGLE

        Returns:
            Dictionary containing device data from registers.
        """
        from pylxpweb.transports.exceptions import (
            TransportConnectionError,
            TransportError,
            TransportReadError,
            TransportTimeoutError,
        )

        transport_name = connection_type.capitalize()

        try:
            _LOGGER.debug("Fetching %s data for inverter %s", transport_name, serial)

            await transport.async_ensure_connected()

            # Create or reuse BaseInverter via factory
            if serial not in self._inverter_cache:
                _LOGGER.debug(
                    "Creating BaseInverter from %s transport for %s",
                    transport_name,
                    serial,
                )
                if connection_type == "dongle":
                    inverter = await BaseInverter.from_dongle_transport(
                        transport, model=model
                    )
                    self._align_inverter_cache_ttls(inverter, "wifi_dongle")
                else:
                    inverter = await BaseInverter.from_modbus_transport(
                        transport, model=model
                    )
                    self._align_inverter_cache_ttls(inverter, "modbus_tcp")
                self._inverter_cache[serial] = inverter
            else:
                inverter = self._inverter_cache[serial]

            include_params = self._local_parameters_loaded
            await inverter.refresh(include_parameters=include_params)

            firmware_version = await _local_firmware_version(
                self._firmware_cache, self._firmware_read_attempts, serial, transport
            )

            if inverter.transport_runtime is None:
                raise TransportReadError(
                    f"Failed to read runtime data from {transport_name}"
                )

            device_data = self._build_local_device_data(
                inverter=inverter,
                serial=serial,
                model=model,
                firmware_version=firmware_version,
                connection_type=connection_type,
            )

            processed: dict[str, Any] = {
                "plant_id": None,
                "devices": {serial: device_data},
                "device_info": {},
                "last_update": dt_util.utcnow(),
                "connection_type": connection_type,
            }

            if include_params:
                parameter_read_generation = self._parameter_write_generation
                param_data, param_read_complete = await self._read_modbus_parameters(
                    transport, device_data, device=inverter
                )
                param_data = self._reconcile_parameter_read(
                    serial,
                    param_data,
                    read_complete=param_read_complete,
                    read_generation=parameter_read_generation,
                    observed_keys=param_data,
                )
                if not param_read_complete:
                    # Sticky carry-forward (#282): keep last-known values for
                    # the failed range(s); only re-read ranges change.
                    previous = (self.data or {}).get("parameters", {}).get(serial) or {}
                    param_data = {**previous, **param_data}
            else:
                param_data = {}
            processed["parameters"] = {serial: param_data}

            if not self._last_available_state:
                _LOGGER.warning(
                    "EG4 %s connection restored for inverter %s", transport_name, serial
                )
                self._last_available_state = True

            runtime = inverter.transport_runtime
            _LOGGER.debug(
                "%s update complete - FW: %s, PV: %.0fW, SOC: %d%%, Rect: %.0fW",
                transport_name,
                firmware_version,
                runtime.pv_total_power,
                runtime.battery_soc,
                runtime.rectifier_power,
            )

            # Schedule deferred parameter load on first successful refresh
            if not self._local_parameters_loaded:
                self._local_parameters_loaded = True
                _LOGGER.info(
                    "%s: First refresh complete. Scheduling background parameter load.",
                    transport_name,
                )
                task = self.hass.async_create_task(
                    self._deferred_local_parameter_load()
                )
                self._background_tasks.add(task)
                task.add_done_callback(self._remove_task_from_set)
                task.add_done_callback(self._log_task_exception)

            return processed

        except TransportConnectionError as e:
            self._log_transport_error(f"{transport_name} connection lost", serial, e)
            raise UpdateFailed(f"{transport_name} connection failed: {e}") from e

        except TransportTimeoutError as e:
            self._log_transport_error(f"{transport_name} timeout", serial, e)
            raise UpdateFailed(f"{transport_name} timeout: {e}") from e

        except (TransportReadError, TransportError) as e:
            self._log_transport_error(f"{transport_name} read error", serial, e)
            raise UpdateFailed(f"{transport_name} read error: {e}") from e

        except Exception as e:
            self._log_transport_error(
                f"Unexpected {transport_name} error", serial, e, log_exception=True
            )
            raise UpdateFailed(f"Unexpected error: {e}") from e

    def _log_transport_error(
        self,
        message: str,
        serial: str,
        error: Exception,
        log_exception: bool = False,
    ) -> None:
        """Log transport error and update availability state."""
        if self._last_available_state:
            _LOGGER.warning("%s for inverter %s: %s", message, serial, error)
            self._last_available_state = False
        if log_exception:
            _LOGGER.exception("%s: %s", message, error)

    async def _async_update_modbus_data(self) -> dict[str, Any]:
        """Fetch data from local Modbus transport.

        DEPRECATED: Used by old CONNECTION_TYPE_MODBUS single-device configs.
        Remove in v4.0 — use CONNECTION_TYPE_LOCAL with local_transports instead.
        Does NOT support GridBOSS devices (only BaseInverter).
        """
        if self._modbus_transport is None:
            raise UpdateFailed("Modbus transport not initialized")
        return await self._async_update_local_transport_data(
            transport=self._modbus_transport,
            serial=self._modbus_serial,
            model=self._modbus_model,
            connection_type=CONNECTION_TYPE_MODBUS,
        )

    async def _async_update_dongle_data(self) -> dict[str, Any]:
        """Fetch data from local WiFi dongle transport.

        DEPRECATED: Used by old CONNECTION_TYPE_DONGLE single-device configs.
        Remove in v4.0 — use CONNECTION_TYPE_LOCAL with local_transports instead.
        Does NOT support GridBOSS devices (only BaseInverter).
        """
        if self._dongle_transport is None:
            raise UpdateFailed("Dongle transport not initialized")
        return await self._async_update_local_transport_data(
            transport=self._dongle_transport,
            serial=self._dongle_serial,
            model=self._dongle_model,
            connection_type=CONNECTION_TYPE_DONGLE,
        )

    async def _process_local_transport_group(
        self,
        configs: list[dict[str, Any]],
        processed: dict[str, Any],
        device_availability: dict[str, bool],
    ) -> None:
        """Process a group of local transport configs that share an endpoint.

        Configs within a group are processed sequentially (they share a
        physical connection), but different groups can run concurrently.

        Args:
            configs: Transport configs sharing the same host:port or serial_port
            processed: Shared output dict (devices, parameters, etc.)
            device_availability: Shared per-device availability tracking
        """

        for config in configs:
            await self._process_single_local_device(
                config,
                processed,
                device_availability,
            )

    def _register_pg_device(self, group_device_id: str, group_name: str) -> None:
        """Pre-register a parallel group in the HA device registry.

        Ensures inverter entities referencing this PG via ``via_device`` do not
        trigger 'non existing via_device' warnings during entity setup.
        """
        device_registry = dr.async_get(self.hass)
        device_registry.async_get_or_create(
            config_entry_id=self.entry.entry_id,
            identifiers={(DOMAIN, group_device_id)},
            name=f"Parallel Group {group_name}",
            manufacturer=MANUFACTURER,
            model="Parallel Group",
        )

    async def _process_single_local_device(
        self,
        config: dict[str, Any],
        processed: dict[str, Any],
        device_availability: dict[str, bool],
    ) -> None:
        """Process a single local transport device config.

        Args:
            config: Transport configuration dict
            processed: Shared output dict
            device_availability: Shared per-device availability tracking
        """
        from pylxpweb.devices import MIDDevice
        from pylxpweb.transports.exceptions import (
            TransportConnectionError,
            TransportError,
            TransportReadError,
            TransportTimeoutError,
        )

        serial = config.get("serial", "")
        transport_type = config.get("transport_type", "modbus_tcp")
        host = config.get("host", "")
        # Serial transport doesn't require host
        if not serial or (not host and transport_type != "modbus_serial"):
            _LOGGER.warning(
                "LOCAL: Skipping invalid config (missing serial or host): %s",
                config,
            )
            return

        unadopted_capability: EndpointBusCapability | None = None
        snapshot_capability: EndpointBusCapability | None = None
        snapshot_context: Any | None = None
        snapshot_succeeded = False
        try:
            family_str = config.get("inverter_family", DEFAULT_INVERTER_FAMILY)

            # Get model from config, or derive from family
            model = config.get("model", "")
            if not model:
                model = INVERTER_FAMILY_DEFAULT_MODELS.get(family_str, "18kPV")

            # Create or reuse transport based on type
            is_gridboss = config.get("is_gridboss", False) or (
                serial in self._mid_device_cache
            )

            needs_creation = (
                serial not in self._mid_device_cache
                and serial not in self._inverter_cache
            )

            if needs_creation:
                configs = _build_transport_configs([config], self._max_input_block_size)
                if not configs:
                    _LOGGER.error(
                        "LOCAL: Unknown transport type '%s' for %s",
                        transport_type,
                        serial,
                    )
                    device_availability[serial] = False
                    return
                created_capability = self._create_bus_capability(configs[0])
                unadopted_capability = created_capability
                await created_capability.async_ensure_connected()

                # Propagate split-phase config for per-leg power fallback
                grid_type = config.get(CONF_GRID_TYPE)
                created_capability.split_phase = grid_type == GRID_TYPE_SPLIT_PHASE

                if is_gridboss:
                    _LOGGER.debug(
                        "LOCAL: Creating GridBOSS/MIDDevice from %s transport for %s",
                        transport_type,
                        serial,
                    )
                    mid_device = await MIDDevice.from_transport(
                        created_capability, model="GridBOSS"
                    )
                    mid_device.validate_data = self._data_validation_enabled
                    self._mid_device_cache[serial] = mid_device
                    unadopted_capability = None
                else:
                    try:
                        _LOGGER.debug(
                            "LOCAL: Creating inverter from %s transport for %s",
                            transport_type,
                            serial,
                        )
                        if transport_type == "wifi_dongle":
                            inverter = await BaseInverter.from_dongle_transport(
                                created_capability, model=model
                            )
                        else:
                            inverter = await BaseInverter.from_modbus_transport(
                                created_capability, model=model
                            )
                        inverter.validate_data = self._data_validation_enabled
                        self._align_inverter_cache_ttls(inverter, transport_type)
                        self._inverter_cache[serial] = inverter
                        unadopted_capability = None
                    except LuxpowerDeviceError as e:
                        if "GridBOSS" in str(e) or "MIDbox" in str(e):
                            _LOGGER.info(
                                "LOCAL: Device %s is a GridBOSS, creating MIDDevice",
                                serial,
                            )
                            mid_device = await MIDDevice.from_transport(
                                created_capability, model="GridBOSS"
                            )
                            mid_device.validate_data = self._data_validation_enabled
                            self._mid_device_cache[serial] = mid_device
                            unadopted_capability = None
                            is_gridboss = True
                        else:
                            raise

            snapshot_device = (
                self._mid_device_cache[serial]
                if is_gridboss
                else self._inverter_cache[serial]
            )
            candidate = getattr(snapshot_device, "transport", None)
            if isinstance(candidate, EndpointBusCapability):
                await candidate.async_ensure_connected()
                snapshot_capability = candidate
                entered_context = candidate.complete_snapshot_refresh()
                await entered_context.__aenter__()
                snapshot_context = entered_context

            # Process based on device type
            if is_gridboss:
                mid_device = self._mid_device_cache[serial]

                transport = mid_device.transport

                await mid_device.refresh()

                firmware_version = await _local_firmware_version(
                    self._firmware_cache,
                    self._firmware_read_attempts,
                    serial,
                    transport,
                )

                if not mid_device.has_data:
                    raise TransportReadError(
                        f"Failed to read runtime data for GridBOSS {serial}"
                    )

                sensors = _build_gridboss_sensor_mapping(mid_device)
                sensors = {k: v for k, v in sensors.items() if v is not None}
                self._filter_unused_smart_port_sensors(sensors, mid_device)
                self._calculate_gridboss_aggregates(sensors)
                sensors["firmware_version"] = firmware_version
                sensors["connection_transport"] = _get_transport_label(
                    "dongle" if transport_type == "wifi_dongle" else "modbus"
                )
                sensors["transport_host"] = host

                device_data: dict[str, Any] = {
                    "type": "gridboss",
                    "model": "GridBOSS",
                    "serial": serial,
                    "firmware_version": firmware_version,
                    "sensors": sensors,
                    "binary_sensors": {},
                    "energy_sample_times": mapped_daily_sample_times(
                        sensors,
                        mid_device.energy_provenance,
                        self._get_mid_device_property_map(),
                    ),
                    "energy_evidence": mapped_daily_evidence(
                        sensors,
                        mid_device.energy_provenance,
                        self._get_mid_device_property_map(),
                    ),
                }

                processed["devices"][serial] = device_data
                device_availability[serial] = True

                # Inside the snapshot refresh: a block read that fails and is
                # retried marks this cycle's raw snapshot incomplete (health
                # metric only; the retried values are used as normal).
                processed["parameters"][
                    serial
                ] = await self._read_midbox_smart_port_options(transport, serial)

                _LOGGER.debug(
                    "LOCAL: Updated GridBOSS %s (%s) - FW: %s, Grid: %sW, Load: %sW",
                    serial,
                    transport_type,
                    firmware_version,
                    sensors.get("grid_power", "N/A"),
                    sensors.get("load_power", "N/A"),
                )
            else:
                inverter = self._inverter_cache[serial]

                transport = inverter.transport

                # Use the per-cycle decision computed in _async_update_local_data
                # (or fall back to the direct check for the deprecated single-
                # device path which doesn't set _include_params_this_cycle).
                include_params = getattr(self, "_include_params_this_cycle", False)
                refresh_read = _RefreshParameterRead(inverter)
                await inverter.refresh(include_parameters=include_params)

                features: dict[str, Any] = {}
                if hasattr(inverter, "detect_features"):
                    # detect_features() reads holding registers and is therefore
                    # throttled to parameter-refresh polls; it persists the
                    # InverterFeatures on the (cached) inverter object.
                    # _extract_inverter_features() just reads that cached state,
                    # so run it on EVERY poll — the sensor mapping/gating and the
                    # voltage alias below need the feature flags on every cycle,
                    # not only on param-refresh cycles.  Previously features were
                    # populated solely on param polls, leaving the aggregate
                    # eps_voltage/grid_voltage alias starved on the common path
                    # so it never fired (issue #243).
                    if include_params:
                        try:
                            await detect_inverter_features(inverter)
                        except Exception as e:
                            _LOGGER.warning(
                                "LOCAL: Could not detect features for %s: %s",
                                serial,
                                e,
                            )
                    features = self._extract_inverter_features(inverter)
                    # Re-apply the user's grid-type override AFTER extraction:
                    # the model-family fallback inside the extractor can flip
                    # phase flags, and without this the override only survived
                    # the static first refresh — the second poll flipped the
                    # features back and churned phase sensors (#219 review).
                    grid_type_override = config.get(CONF_GRID_TYPE)
                    if features.get("device_type_code") == DEVICE_TYPE_CODE_SNA_PRO_EU:
                        model = (
                            inverter.model
                            if inverter.model.startswith("SNA PRO-EU")
                            else "SNA PRO-EU"
                        )
                    elif features and grid_type_override:
                        _apply_grid_type_override(features, grid_type_override)
                    if include_params and features:
                        _LOGGER.debug(
                            "LOCAL: Detected features for %s: family=%s, "
                            "split_phase=%s, three_phase=%s",
                            serial,
                            features.get("inverter_family"),
                            features.get("supports_split_phase"),
                            features.get("supports_three_phase"),
                        )

                firmware_version = await _local_firmware_version(
                    self._firmware_cache,
                    self._firmware_read_attempts,
                    serial,
                    inverter.transport,
                )
                answers = apply_firmware_rules(
                    self._firmware_answers,
                    serial,
                    features,
                    firmware_version,
                    inverter.model,
                )
                await self._confirm_type_code(
                    config,
                    self._endpoint_bus_registry.validate_capability(
                        transport,
                        serial=serial,
                        expected_config=self._expected_bus_config(serial),
                    ),
                    features,
                    firmware_version,
                )

                runtime_data = inverter.transport_runtime
                energy_data = inverter.transport_energy

                if runtime_data is None:
                    raise TransportReadError(
                        f"Failed to read runtime data for {serial}"
                    )

                if (
                    features.get("device_type_code") == 38
                    and model == "EG4-12KXP"
                    and inverter.model == "EG4-6KXP"
                ):
                    model = inverter.model
                    _refresh_6000xp_model(
                        dr.async_get(self.hass), self.entry.entry_id, serial
                    )

                parallel_number = runtime_data.parallel_number or 0
                parallel_master_slave = runtime_data.parallel_master_slave or 0
                parallel_phase = runtime_data.parallel_phase or 0

                if parallel_number == 0:
                    parallel_number = config.get("parallel_number", 0)
                    parallel_master_slave = config.get("parallel_master_slave", 0)
                    parallel_phase = config.get("parallel_phase", 0)

                if parallel_number > 0:
                    _LOGGER.debug(
                        "LOCAL: Parallel config for %s: group=%d, role=%d (from %s)",
                        serial,
                        parallel_number,
                        parallel_master_slave,
                        "runtime"
                        if (runtime_data.parallel_number or 0) > 0
                        else "config",
                    )

                device_data = {
                    "type": "inverter",
                    "model": model,
                    "serial": serial,
                    "firmware_version": firmware_version,
                    "sensors": _build_runtime_sensor_mapping(
                        runtime_data,
                        supports_three_phase=_supports_three_phase_context(features),
                    ),
                    "batteries": {},
                    "features": features,
                    "parallel_number": parallel_number,
                    "parallel_master_slave": parallel_master_slave,
                    "parallel_phase": parallel_phase,
                }

                if energy_data:
                    basis = local_consumption_basis(answers["two_pv_inputs"])
                    operands = consumption_operand_keys(basis)
                    device_data["consumption_evidence"] = consumption_evidence(
                        energy_data
                    )
                    energy_sensors = _build_energy_sensor_mapping(energy_data, basis)
                    drop_missing_load_energy(energy_sensors, features)
                    device_data["sensors"].update(energy_sensors)
                    device_data["consumption_basis"] = basis
                    device_data["energy_sample_times"] = local_daily_sample_times(
                        energy_sensors, energy_data, consumption_keys=operands
                    )
                    device_data["energy_evidence"] = local_daily_evidence(
                        energy_sensors, energy_data, consumption_keys=operands
                    )

                battery_data = inverter.transport_battery
                if battery_data:
                    # Skip battery bank creation when battery_count is 0.
                    # In parallel systems with shared batteries, the secondary
                    # inverter reports battery_count=0 at reg 96 because the
                    # CAN bus is wired only to the primary.  Per-inverter
                    # sensors (battery_voltage, battery_current, state_of_charge)
                    # from runtime registers still report accurate values.
                    # This matches CLOUD path behavior where the API returns
                    # totalNumber=0 for secondary inverters (issue #169).
                    bank_count = battery_data.battery_count or 0

                    if bank_count == 0:
                        if serial not in self._shared_battery_logged:
                            _LOGGER.info(
                                "LOCAL: Skipping battery bank for %s "
                                "(battery_count=0, shared battery secondary)",
                                serial,
                            )
                            self._shared_battery_logged.add(serial)
                    else:
                        device_data["sensors"].update(
                            _build_battery_bank_sensor_mapping(battery_data)
                        )
                        # Compute battery bank charge/discharge rate
                        compute_bank_charge_rate(device_data["sensors"])

                        if (
                            hasattr(battery_data, "batteries")
                            and battery_data.batteries
                        ):
                            # Round-robin merge: some firmware rotates which
                            # physical batteries appear in the fixed register
                            # slots.  Accumulate by battery serial so all
                            # batteries eventually appear as entities.
                            device_data["batteries"] = (
                                self._merge_round_robin_batteries(
                                    serial,
                                    list(battery_data.batteries),
                                    battery_data.battery_count,
                                )
                            )
                            _LOGGER.debug(
                                "LOCAL: %d individual batteries for %s "
                                "(%d this poll, %d cached)",
                                len(device_data["batteries"]),
                                serial,
                                len(battery_data.batteries),
                                len(self._battery_rr_cache.get(serial, {})),
                            )
                if not device_data["batteries"] and (
                    cached_batteries := self._battery_rr_cache.get(serial)
                ):
                    # Individual batteries unavailable this poll — transient
                    # read failure, a cleared transport battery cache, or a
                    # momentary reg 96 = 0 under-report (#258; reg 96 is
                    # unreliable on parallel/rotating systems).  Serve the
                    # round-robin cache so entities stay available rather
                    # than flipping unavailable until the next good read.
                    # A genuine shared-battery secondary never populates the
                    # cache, so this can only re-serve batteries this
                    # inverter itself reported earlier.
                    #
                    # Bounded (#258 review): an entry not read for over
                    # BATTERY_CARRY_FORWARD_MAX_AGE is a physically removed
                    # pack, not a transient — evict it so removal converges
                    # instead of re-serving frozen data until restart.
                    self._evict_aged_rr_batteries(serial)
                    if cached_batteries:
                        device_data["batteries"] = dict(cached_batteries)
                        _LOGGER.debug(
                            "LOCAL: %s serving %d individual batteries "
                            "from cache (no battery data this poll)",
                            serial,
                            len(device_data["batteries"]),
                        )

                device_data["sensors"]["firmware_version"] = firmware_version
                device_data["sensors"]["connection_transport"] = _get_transport_label(
                    "dongle" if transport_type == "wifi_dongle" else "modbus"
                )
                device_data["sensors"]["transport_host"] = host

                # Add computed sensors from inverter properties
                # These use stable library interfaces for consistency
                sensors = device_data["sensors"]

                # Computed power sensors from pylxpweb library
                if (val := inverter.consumption_power) is not None:
                    sensors["consumption_power"] = val
                if (val := inverter.total_load_power) is not None:
                    sensors["total_load_power"] = val
                if (val := inverter.battery_power) is not None:
                    sensors["battery_power"] = val
                if (val := inverter.rectifier_power) is not None:
                    sensors["rectifier_power"] = val
                if (val := inverter.power_to_user) is not None:
                    sensors["grid_import_power"] = val

                # Quick charge status from local registers 233/234 (throttled).
                # Populates the same key the Quick Charge switch + remaining
                # sensor read, so they work in LOCAL-only mode too.
                await self._fetch_quick_charge_status(inverter, device_data)

                # Add last_polled timestamp so users can see when data was last fetched
                # (not just when it last changed)
                sensors["last_polled"] = dt_util.utcnow()

                # Derive phase-neutral aggregate voltages (grid_voltage,
                # eps_voltage) from the R-phase registers for non-three-phase
                # configs.  This active multi-transport poll path builds the
                # sensor dict inline, unlike the deprecated single-device path
                # (_build_local_device_data), so the alias must be applied here
                # too.  Without it, split-phase models (18kPV/FlexBOSS) report
                # "unknown" for the aggregate EPS/grid voltage even though the
                # per-leg L1/L2 sensors populate correctly (issue #243).
                if features:
                    alias_common_voltage_sensors(sensors, features)

                # Drop per-inverter grid per-leg voltage when it reads 0/None.
                # EG4 split-phase firmware leaves regs 193/194 at 0; the real
                # per-leg grid voltage comes from the GridBOSS CTs (#243).
                drop_dead_inverter_grid_legs(sensors)

                _LOGGER.debug(
                    "LOCAL: Computed sensors for %s: consumption=%s, total_load=%s, "
                    "battery=%s, rectifier=%s, grid_import=%s",
                    serial,
                    sensors.get("consumption_power"),
                    sensors.get("total_load_power"),
                    sensors.get("battery_power"),
                    sensors.get("rectifier_power"),
                    sensors.get("grid_import_power"),
                )

                processed["devices"][serial] = device_data
                device_availability[serial] = True

                # Entity-parameter read: due on the hourly cycle for everyone,
                # and on floored retry cycles for devices still pending
                # (#282 P1-A: a device skipped by transport-interval gating or
                # failing before this point must not starve until the next
                # hourly window just because a sibling's success stamped the
                # shared throttle — the cc8d4e2 shared-timestamp bug class).
                # getattr: the deprecated single-device path calls this method
                # without _async_update_local_data's per-cycle pre-compute.
                read_entity_params = getattr(
                    self, "_include_params_this_cycle", False
                ) or (
                    getattr(self, "_param_retry_due", False)
                    and serial in self._param_retry_pending
                )
                param_transport = self._endpoint_bus_registry.validate_capability(
                    inverter.transport,
                    serial=serial,
                    expected_config=self._expected_bus_config(serial),
                )
                if read_entity_params and param_transport:
                    self._param_attempted_this_cycle = True
                    parameter_read_generation = self._parameter_write_generation
                    (
                        param_data,
                        param_read_complete,
                    ) = await self._read_modbus_parameters(
                        param_transport,
                        device_data,
                        device=inverter,
                        earlier=refresh_read,
                    )
                    param_data = self._reconcile_parameter_read(
                        serial,
                        param_data,
                        read_complete=param_read_complete,
                        read_generation=parameter_read_generation,
                        observed_keys=param_data,
                    )
                    if param_read_complete:
                        self._param_completed_this_cycle.add(serial)
                        self._param_retry_pending.discard(serial)
                    else:
                        # Sticky carry-forward (#282): a partial read must
                        # not blank previously-known values — one misrouted
                        # dongle response used to wipe every parameter in
                        # the failed range (e.g. reg-227 System Charge SOC
                        # Limit) until the next hourly refresh.  Merge the
                        # fresh partial read OVER the carried-forward dict
                        # so only successfully re-read ranges change; a
                        # COMPLETE read stays authoritative.  The device
                        # stays queued for a floored retry.
                        previous = processed["parameters"].get(serial) or {}
                        param_data = {**previous, **param_data}
                        self._param_retry_pending.add(serial)
                    processed["parameters"][serial] = param_data
                elif serial not in processed["parameters"]:
                    # No param read this cycle (not due, still pending with no
                    # usable transport, or first refresh) — preserve existing
                    # data or defer (empty dict is safe — switch/number
                    # entities show unknown until background load completes).
                    processed["parameters"][serial] = {}

                _LOGGER.debug(
                    "LOCAL: Updated %s (%s) - FW: %s, PV: %.0fW, SOC: %d%%, Rect: %.0fW",
                    serial,
                    transport_type,
                    firmware_version,
                    runtime_data.pv_total_power,
                    runtime_data.battery_soc,
                    runtime_data.rectifier_power,
                )

                _LOGGER.debug(
                    "LOCAL: Extended sensors for %s: gen_freq=%s, gen_volt=%s, "
                    "grid_l1=%s, grid_l2=%s, eps_l1=%s, eps_l2=%s, out_pwr=%s",
                    serial,
                    getattr(runtime_data, "generator_frequency", None),
                    getattr(runtime_data, "generator_voltage", None),
                    getattr(runtime_data, "grid_l1_voltage", None),
                    getattr(runtime_data, "grid_l2_voltage", None),
                    getattr(runtime_data, "eps_l1_voltage", None),
                    getattr(runtime_data, "eps_l2_voltage", None),
                    getattr(runtime_data, "output_power", None),
                )

            snapshot_succeeded = True

        except (
            TransportConnectionError,
            TransportTimeoutError,
            TransportReadError,
            TransportError,
        ) as e:
            device = self._inverter_cache.get(serial) or self._mid_device_cache.get(
                serial
            )
            if device is not None and is_transport_link_down(device):
                # Link already declared down: the transition logged one
                # warning and raised a Repairs issue — keep the per-cycle
                # noise at debug while the outage lasts (eg4-57g).
                _LOGGER.debug(
                    "LOCAL: %s (%s) still link-down: %s",
                    serial,
                    transport_type,
                    e,
                )
            else:
                _LOGGER.warning(
                    "LOCAL: Failed to update %s (%s): %s",
                    serial,
                    transport_type,
                    e,
                )
            device_availability[serial] = False

        except Exception as e:
            _LOGGER.exception(
                "LOCAL: Unexpected error updating %s (%s): %s",
                serial,
                transport_type,
                e,
            )
            was_published_fresh = device_availability.get(serial) is True
            device_availability[serial] = False
            # The new result was pre-populated with the prior cycle so a
            # skipped transport can carry data forward.  An attempted poll
            # that reaches an unexpected integration/mapping failure is not a
            # skip: those retained measurements are now stale and must stop
            # passing the entity availability contract.  A successful later
            # poll replaces this dictionary and naturally clears the marker.
            # If THIS cycle already published a fresh dict for the serial
            # before the failure, those measurements are current — do not
            # mark them stale (#525 review).
            if (
                not was_published_fresh
                and (device_data := processed.get("devices", {}).get(serial))
                is not None
            ):
                device_data["error"] = _LOCAL_DATA_PROCESSING_ERROR
        finally:
            try:
                if snapshot_context is not None and snapshot_capability is not None:
                    # Coverage gate at publish time (issue #583 review): a
                    # sibling endpoint declared link-down — or a configured
                    # sibling not yet created (first-cycle) — must block this
                    # endpoint's publish; the end-of-cycle recompute alone
                    # would leave a readable fresh frame in an ineligible
                    # entry until the cycle finishes.
                    if not snapshot_succeeded or self._snapshot_coverage_unresolved():
                        snapshot_capability.abort_snapshot_refresh()
                    await snapshot_context.__aexit__(None, None, None)
            finally:
                if unadopted_capability is not None:
                    try:
                        await self._endpoint_bus_registry.async_shutdown_capabilities(
                            (unadopted_capability,)
                        )
                    finally:
                        self._prune_bus_capability_tracking()

    async def _deferred_local_parameter_load(self) -> None:
        """Background task: load parameters and detect features for local devices.

        Runs after the first successful local refresh so that HA setup isn't
        blocked by the heavy holding-register reads (~8 reads per inverter).
        Triggers a coordinator refresh when done so entities pick up the new
        parameter and feature data.

        Uses force=False so that runtime/energy/battery caches (populated by
        the normal poll cycle) are respected — only parameters (never loaded,
        so cache-expired) will actually trigger Modbus reads.  This avoids
        concurrent Modbus access with the regular poll cycle.
        """
        try:
            loaded = 0
            for serial, inverter in self._inverter_cache.items():
                try:
                    # force=False: reuse cached runtime/energy/battery from
                    # the poll cycle, only fetch parameters (holding registers)
                    async with self._parameter_refresh_locks.setdefault(
                        serial, asyncio.Lock()
                    ):
                        await inverter.refresh(force=False, include_parameters=True)
                    if hasattr(inverter, "detect_features"):
                        await detect_inverter_features(inverter)
                    loaded += 1
                    _LOGGER.debug(
                        "LOCAL: Background parameter load complete for %s",
                        serial,
                    )
                except Exception as e:
                    _LOGGER.warning(
                        "LOCAL: Background parameter load failed for %s: %s",
                        serial,
                        e,
                    )

            # Propagate total inverter rated power to GridBOSS devices so
            # their energy delta and power canary thresholds scale correctly.
            detected = (
                inv
                for inv in self._inverter_cache.values()
                if getattr(inv, "_features_detected", False)
            )
            total_kw = compute_total_inverter_power_kw(detected)
            if total_kw > 0:
                for mid in self._mid_device_cache.values():
                    mid.set_max_system_power(total_kw)

            if loaded > 0:
                _LOGGER.info(
                    "LOCAL: Background parameter load finished (%d/%d devices). "
                    "Requesting coordinator refresh.",
                    loaded,
                    len(self._inverter_cache),
                )
                await self.async_request_refresh()
        except Exception as e:
            _LOGGER.error("LOCAL: Background parameter load error: %s", e)

    def _warn_dongle_validation_disabled(self) -> None:
        """Create a Repairs issue if a WiFi dongle is configured without data validation."""
        if not self._has_dongle_transport() or self._data_validation_enabled:
            return
        _LOGGER.warning(
            "WiFi dongle detected but data validation is disabled. "
            "Enable it in Options to prevent corrupt register data."
        )
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            "dongle_validation_disabled",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="dongle_validation_disabled",
        )

    async def _confirm_type_code(
        self,
        config: Mapping[str, Any],
        transport: EndpointBusCapability | None,
        features: Mapping[str, Any],
        firmware: str,
    ) -> None:
        """Read the type code again if the entry stores another one, or no firmware.

        Entries from version 1 store none, so their first refresh does not know
        the family. A single wrong read must not be stored: it would decide
        which entities exist from the next start on. The serial number shows that
        the address still leads to the configured inverter.
        """
        serial = config.get("serial", "")
        code = features.get("device_type_code")
        needs_firmware = bool(
            known_firmware_version({"firmware_version": firmware})
        ) and not known_firmware_version(config)
        if (
            transport is None
            or serial in self._type_code_refused
            or family_to_store(code) is None
            or (code == config.get("device_type_code") and not needs_firmware)
            or self._confirmed_type_codes.get(serial) == (code, firmware)
        ):
            return
        try:
            again = await transport.read_device_type()
            found = await transport.read_serial_number()
        except Exception as err:
            _LOGGER.debug("LOCAL: No second type code read for %s: %s", serial, err)
            return
        if again != code:
            _LOGGER.log(
                logging.DEBUG if serial in self._type_code_doubts else logging.WARNING,
                "LOCAL: Type code of %s read as %s and then %s; not stored",
                serial,
                code,
                again,
            )
            self._type_code_doubts.add(serial)
            return
        # Version 1 entries hold a serial that was typed by hand.
        if found.strip().upper() != serial.strip().upper():
            self._type_code_refused.add(serial)
            _LOGGER.warning(
                "LOCAL: The address of %s leads to %s; its type code is not stored",
                serial,
                found or "a device without a serial number",
            )
            return
        self._confirmed_type_codes[serial] = (again, firmware)
        self._type_codes_to_save = True

    def _save_confirmed_type_codes(self) -> None:
        """Store them for the next start. The running entry is not reloaded."""
        if not self._type_codes_to_save:
            return
        self._type_codes_to_save = False
        self.saved_entry_data = store_type_codes(
            self.entry.data, self._confirmed_type_codes
        )
        _LOGGER.info(
            "LOCAL: Storing the live device type codes: %s", self._confirmed_type_codes
        )
        self.hass.config_entries.async_update_entry(
            self.entry, data=self.saved_entry_data
        )

    def _skip_removed_sensors(
        self, sensors: dict[str, Any], serial: str, keys: frozenset[str]
    ) -> None:
        """Leave out ``keys`` if an earlier live reading removed them.

        An entry whose type code can't be stored would otherwise create them
        again at every start. Such an inverter has its other sensors in the
        registry; a new one has none and gets them all.
        """
        registry = er.async_get(self.hass)

        def known(key: str) -> bool:
            unique_id = f"{serial}_{key}"
            return registry.async_get_entity_id("sensor", DOMAIN, unique_id) is not None

        if known("pv2_power") and not any(known(key) for key in keys):
            for key in keys:
                sensors.pop(key, None)

    def _build_static_local_data(self) -> dict[str, Any]:
        """Build device data from config entry metadata without register reads.

        Used for immediate entity creation during the first coordinator refresh.
        Sensor keys are pre-populated with None values — real values arrive from
        the background refresh that follows.
        """
        processed: dict[str, Any] = {
            "plant_id": None,
            "devices": {},
            "device_info": {},
            "parameters": {},
            "last_update": dt_util.utcnow(),
            "connection_type": CONNECTION_TYPE_LOCAL,
        }

        for config in self._local_transport_configs:
            serial = config.get("serial", "")
            model = config.get("model", "")
            is_gridboss = config.get("is_gridboss", False)
            firmware = config.get("firmware_version", "Unknown")

            if is_gridboss:
                sensor_keys = GRIDBOSS_STATIC_ENTITY_KEYS
                device_type = "gridboss"
            else:
                sensor_keys = ALL_INVERTER_SENSOR_KEYS
                if config.get("parallel_master_slave") == 2:
                    # A secondary may share the primary's bank. Let the first
                    # positive battery count trigger late discovery (#741).
                    sensor_keys = sensor_keys - BATTERY_BANK_CORE_KEYS
                device_type = "inverter"

            # Pre-populate sensors: keys present (for entity creation), values None
            sensors: dict[str, Any] = {k: None for k in sensor_keys}
            # Fill in known metadata from config entry
            sensors["firmware_version"] = firmware
            transport_type = config.get("transport_type", "modbus_tcp")
            sensors["connection_transport"] = _get_transport_label(
                "dongle" if transport_type == "wifi_dongle" else "modbus"
            )
            sensors["transport_host"] = config.get("host", "")

            # Derive feature flags from inverter family and device_type_code so
            # that _should_create_sensor() filters phase-specific sensors correctly
            # even before Modbus-based feature detection runs. The model name is
            # the last-resort family fallback when config stored an UNKNOWN or
            # missing family (issue #219).
            family_str = config.get("inverter_family")
            dtc = config.get("device_type_code")
            grid_type = config.get("grid_type")
            features = (
                _features_from_family(family_str, dtc, grid_type=grid_type, model=model)
                if not is_gridboss
                else {}
            )
            answers = apply_firmware_rules(
                self._firmware_answers, serial, features, firmware, model
            )
            if dtc == DEVICE_TYPE_CODE_LXP_LB or (
                not dtc and features.get("inverter_family") == INVERTER_FAMILY_LXP
            ):
                # The stored version may be older than the last firmware update.
                # These sensors would then be created and removed at every start,
                # so they wait for the first live read.
                features["no_eps_apparent_power_per_leg"] = True
            if dtc and (
                answers["two_pv_inputs"] is None
                or (dtc == DEVICE_TYPE_CODE_LXP_LB and has_lxp_lb_br_serial(serial))
            ):
                # Without a stored firmware version, PV3 waits for the first
                # live read. Sensors created here would stay. The stored version
                # of an LXP-LB-BR can also be wrong, and is not updated.
                features["pv_string_count"] = 2
            elif dtc == DEVICE_TYPE_CODE_PV_SERIES or (
                answers["two_pv_inputs"] is None and not is_gridboss
            ):
                # The stored model of a 12kPV can be 18KPV: that is the default if
                # its rating wasn't read when it was added.
                self._skip_removed_sensors(sensors, serial, PV3_SENSORS)
            if not dtc and not is_gridboss:
                # An off-grid family can hide an 18kPV with type code 44 (#850).
                self._skip_removed_sensors(sensors, serial, HYBRID_EXCLUDED_SENSORS)

            if features.get("family_source") == "model_fallback":
                # Behavior change for legacy UNKNOWN-family entries: the static
                # path used to create ALL sensors for them (including bogus
                # three-phase R/S/T ones that never had data). The fallback now
                # prunes to the model's real profile — surface that loudly so
                # automations referencing the dropped sensors don't break
                # silently (#219 review).
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    f"unknown_family_fallback_{serial}",
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="unknown_family_fallback",
                    translation_placeholders={
                        "serial": str(serial),
                        "model": str(model),
                        "family": str(features.get("inverter_family", "")),
                    },
                )

            device_data: dict[str, Any] = {
                "type": device_type,
                "model": _static_model(config),
                "serial": serial,
                "firmware_version": firmware,
                "identity_unavailable": True,
                "sensors": sensors,
                "batteries": {},
                "features": features,
                "parallel_number": config.get("parallel_number", 0),
                "parallel_master_slave": config.get("parallel_master_slave", 0),
                "parallel_phase": config.get("parallel_phase", 0),
            }

            if is_gridboss:
                device_data["binary_sensors"] = {}

            processed["devices"][serial] = device_data
            processed["parameters"][serial] = {}

        self._add_static_parallel_groups(processed)
        self._warn_dongle_validation_disabled()

        return processed

    def _add_static_parallel_groups(self, processed: dict[str, Any]) -> None:
        """Add parallel group device entries to static data when inferable.

        Groups non-gridboss configs by parallel_number (mirroring the real
        _process_local_parallel_groups logic) so device IDs stay consistent
        across static and real refresh phases.

        Falls back to a device-count heuristic (2+ non-gridboss devices) when
        no parallel_number info is stored in config (e.g., legacy entries).
        """
        # Group non-gridboss configs by parallel_number
        parallel_groups: dict[int, list[dict[str, Any]]] = {}
        non_gridboss_configs: list[dict[str, Any]] = []
        has_gridboss = False

        for config in self._local_transport_configs:
            if config.get("is_gridboss", False):
                has_gridboss = True
                continue
            non_gridboss_configs.append(config)
            pn = config.get("parallel_number", 0)
            if pn > 0:
                parallel_groups.setdefault(pn, []).append(config)

        # Fallback: no parallel_number info but 2+ inverters/devices
        if not parallel_groups and len(non_gridboss_configs) >= 2:
            parallel_groups[1] = non_gridboss_configs

        if not parallel_groups:
            return

        for group_index, (_, group_configs) in enumerate(
            sorted(parallel_groups.items())
        ):
            group_name = chr(ord("A") + group_index)

            # Find master (parallel_master_slave == 1) or use first serial
            first_serial = group_configs[0].get("serial", "")
            for cfg in group_configs:
                if cfg.get("parallel_master_slave", 0) == 1:
                    first_serial = cfg.get("serial", "")
                    break

            # Use group name as device ID for consistency with cloud API.
            # Cloud API identifies groups by parallelGroup name ("A", "B").
            # Using the name instead of a device serial ensures entity IDs
            # remain stable across LOCAL/HYBRID/cloud mode transitions.
            group_device_id = f"parallel_group_{group_name.lower()}"

            sensor_keys = PARALLEL_GROUP_SENSOR_KEYS
            if has_gridboss:
                sensor_keys = sensor_keys | PARALLEL_GROUP_GRIDBOSS_KEYS

            processed["devices"][group_device_id] = {
                "type": "parallel_group",
                "name": f"Parallel Group {group_name}",
                "group_name": group_name,
                "first_device_serial": first_serial,
                "member_count": len(group_configs),
                "member_serials": [c.get("serial", "") for c in group_configs],
                "sensors": {k: None for k in sensor_keys},
            }

            self._register_pg_device(group_device_id, group_name)

            _LOGGER.debug(
                "LOCAL: Static parallel group %s created with %d members "
                "(device_id=%s, %d sensor keys)",
                group_name,
                len(group_configs),
                group_device_id,
                len(sensor_keys),
            )

    async def _async_update_local_data(self) -> dict[str, Any]:
        """Fetch data from multiple local transports (Modbus + Dongle mix).

        LOCAL mode allows configuring multiple inverters with different transport
        types in a single config entry, without any cloud credentials.

        Transports on different endpoints (host:port or serial port) are polled
        concurrently via asyncio.gather. Transports sharing the same endpoint
        are processed sequentially to avoid contention on the shared connection.

        Individual device failures are isolated - one device failing doesn't
        break others. Only if ALL devices fail does this method raise
        UpdateFailed.

        Returns:
            Dictionary containing data from all local devices.

        Raises:
            UpdateFailed: If no transports configured or ALL devices failed.
        """
        if not self._local_transport_configs:
            raise UpdateFailed("No local transports configured")

        # Phase 1: Return static data for immediate entity creation.
        # Real data follows from the background refresh scheduled below.
        if not self._local_static_phase_done:
            self._local_static_phase_done = True
            _LOGGER.info(
                "LOCAL: Returning static device data for %d devices "
                "(real data follows via background refresh)",
                len(self._local_transport_configs),
            )
            # Schedule an immediate follow-up refresh to load real register data.
            # Queue the real register read after this static first pass.
            task = self.hass.async_create_task(self.async_request_refresh())
            self._background_tasks.add(task)
            task.add_done_callback(self._remove_task_from_set)
            task.add_done_callback(self._log_task_exception)
            return self._build_static_local_data()

        # Phase 2+: Normal register read path
        # Build processed data structure
        processed: dict[str, Any] = {
            "plant_id": None,  # No plant for LOCAL mode
            "devices": {},
            "device_info": {},
            "parameters": {},
            "last_update": dt_util.utcnow(),
            "connection_type": CONNECTION_TYPE_LOCAL,
        }

        # Pre-populate with cached data from previous update so that
        # skipped transports (interval not elapsed) retain prior values.
        if self.data:
            processed["devices"].update(self.data.get("devices", {}))
            processed["parameters"].update(self.data.get("parameters", {}))

        # Track per-device availability for partial failure handling
        device_availability: dict[str, bool] = {}

        # Partition configs: only poll transports whose interval has elapsed.
        # Skipped devices retain cached data from the pre-population above.
        # Pre-compute which interval gates should poll this tick so each gate
        # fires once, not once per device or concrete transport type.  TCP and
        # serial both normalize to the shared Modbus gate; its one decision is
        # applied to both, preventing stable-order starvation (eg4-mkxg).
        poll_gates_seen: set[str] = set()
        pollable_gates: set[str] = set()
        for config in self._local_transport_configs:
            tt = config.get("transport_type", "modbus_tcp")
            gate_key = self._poll_gate_key(tt)
            if gate_key not in poll_gates_seen:
                poll_gates_seen.add(gate_key)
                # Pass the first concrete representative for compatibility
                # with instrumentation that observes transport names; the
                # gate method normalizes it internally to ``gate_key``.
                if self._should_poll_transport(tt):
                    pollable_gates.add(gate_key)

        # Pre-compute parameter refresh decision once for the entire poll cycle
        # so every device sees the same answer.  Stored as instance attr because
        # _process_single_local_device reads it without a parameter change.
        self._include_params_this_cycle = (
            self._local_parameters_loaded and self._should_refresh_parameters()
        )
        # Per-device parameter retry (#282 P1-A): on a param-due cycle every
        # inverter must either COMPLETE its targeted param read or land in
        # _param_retry_pending (transport-interval skips, pre-param failures,
        # and partial reads all qualify).  Pending devices retry on later
        # cycles — gated by the 2-minute attempt floor — without re-reading
        # healthy siblings, and drain individually on their own success.
        # This closes the shared-timestamp hole (cc8d4e2 bug class): a device
        # whose transport was not due on the stamp cycle no longer starves
        # until the next hourly window.
        attempt = self._last_parameter_attempt
        self._param_retry_due = (
            self._local_parameters_loaded
            and bool(self._param_retry_pending)
            and (
                attempt is None
                or dt_util.utcnow() - attempt >= _PARAMETER_RETRY_INTERVAL
            )
        )
        self._param_completed_this_cycle = set()
        self._param_attempted_this_cycle = False

        # A GridBOSS whose smart port mode was just written is read every cycle
        # until a read confirms the mode, not once per transport interval.
        awaiting_port_mode = serials_awaiting_port_mode(self)
        configs_to_poll: list[dict[str, Any]] = []
        for config in self._local_transport_configs:
            transport_type = config.get("transport_type", "modbus_tcp")
            serial = config.get("serial", "")
            if (
                self._poll_gate_key(transport_type) in pollable_gates
                or serial in awaiting_port_mode
            ):
                configs_to_poll.append(config)
            else:
                if serial:
                    device_availability[serial] = True
                _LOGGER.debug(
                    "LOCAL: Skipping %s device %s (interval not elapsed)",
                    transport_type,
                    serial,
                )

        if not configs_to_poll and processed["devices"]:
            # All transports skipped but we have cached data — return it
            return processed

        # Group transports by connection endpoint so that devices sharing
        # the same physical connection are polled sequentially, while
        # independent endpoints are polled concurrently.
        endpoint_groups: dict[object, list[dict[str, Any]]] = {}
        for config in configs_to_poll:
            try:
                key = physical_endpoint_key(
                    config.get("transport_type", "modbus_tcp"),
                    host=config.get("host"),
                    port=config.get("port", DEFAULT_MODBUS_PORT),
                    serial_port=config.get("serial_port"),
                )
            except (TypeError, ValueError, OverflowError):
                # Leave bad records to the per-device failure path, not the whole poll.
                key = None
            endpoint_groups.setdefault(key, []).append(config)

        # Process groups concurrently — devices within each group sequentially
        if len(endpoint_groups) > 1:
            _LOGGER.debug(
                "LOCAL: Polling %d endpoint groups concurrently",
                len(endpoint_groups),
            )
            results = await asyncio.gather(
                *(
                    self._process_local_transport_group(
                        group,
                        processed,
                        device_availability,
                    )
                    for group in endpoint_groups.values()
                ),
                return_exceptions=True,
            )
            # Log any unexpected exceptions from gather
            for result in results:
                if isinstance(result, Exception):
                    _LOGGER.exception(
                        "LOCAL: Unexpected error in transport group: %s",
                        result,
                    )
        else:
            # Single group — process directly without gather overhead
            for group in endpoint_groups.values():
                await self._process_local_transport_group(
                    group,
                    processed,
                    device_availability,
                )

        # Mark link-down devices (error key -> entities unavailable) and
        # sync their Repairs issues.  Runs BEFORE the all-failed check so a
        # full-outage cycle still raises/clears the issues (eg4-57g).
        self._sync_transport_link_state(processed)
        self._save_confirmed_type_codes()

        # A failed endpoint can retain the previous device dict while a
        # sibling succeeds. Its identity cannot support a display selection.
        for serial, available in device_availability.items():
            if not available and serial in processed["devices"]:
                processed["devices"][serial] = {
                    **processed["devices"][serial],
                    "identity_unavailable": True,
                }

        # Check if we got any device data
        successful_devices = sum(1 for v in device_availability.values() if v)
        total_devices = len(self._local_transport_configs)

        if successful_devices == 0:
            # Silver tier logging: Log when all devices become unavailable
            if self._last_available_state:
                _LOGGER.warning(
                    "LOCAL: All %d devices unavailable",
                    total_devices,
                )
                self._last_available_state = False
            # Full outage raises BEFORE _process_local_parallel_groups()
            # runs, so the carried-forward PG entries would otherwise keep
            # passing entity availability and serve the stale aggregate
            # during the wrapper's suppressed-failure window (cached data
            # returned, last_update_success still True) — eg4-57g review r2.
            self._error_mark_stale_parallel_groups(processed)
            raise UpdateFailed(f"All {total_devices} local transports failed to update")

        # Silver tier logging: Log when service becomes available again
        if not self._last_available_state:
            _LOGGER.warning(
                "LOCAL: Connection restored - %d/%d devices available",
                successful_devices,
                total_devices,
            )
            self._last_available_state = True

        # Log partial failure if some devices failed
        if successful_devices < total_devices:
            _LOGGER.warning(
                "LOCAL: Partial update - %d/%d devices updated successfully",
                successful_devices,
                total_devices,
            )
        else:
            _LOGGER.debug(
                "LOCAL: Successfully updated all %d devices",
                total_devices,
            )

        for device_data in processed["devices"].values():
            reconcile_daily_evidence(device_data)

        # Process local parallel groups from device config
        await self._process_local_parallel_groups(processed)

        # Parameter throttle bookkeeping (#282 P1-A).  A DUE cycle stamps the
        # hourly throttle REGARDLESS of per-device outcomes — healthy devices
        # stay on the hourly cadence — and every inverter that did not
        # complete its targeted read this cycle (transport-interval skip,
        # pre-param failure, or partial read) is queued in
        # _param_retry_pending for floored per-device retries that do not
        # re-read healthy siblings.
        if self._include_params_this_cycle and successful_devices > 0:
            self._last_parameter_attempt = dt_util.utcnow()
            self._last_parameter_refresh = dt_util.utcnow()
            expected_param_serials = {
                cfg["serial"]
                for cfg in self._local_transport_configs
                if cfg.get("serial")
                and not cfg.get("is_gridboss", False)
                and cfg.get("serial") not in self._mid_device_cache
            }
            missed = expected_param_serials - self._param_completed_this_cycle
            self._param_retry_pending |= missed
            if missed:
                _LOGGER.debug(
                    "Parameter read pending for %s this cycle; keeping "
                    "last-known values and retrying within ~%d minutes",
                    sorted(missed),
                    int(_PARAMETER_RETRY_INTERVAL.total_seconds() // 60),
                )
        elif self._param_retry_due and self._param_attempted_this_cycle:
            # A retry cycle that actually attempted reads re-arms the floor;
            # cycles where the pending device's transport was not pollable
            # leave the floor untouched so the next pollable cycle retries.
            self._last_parameter_attempt = dt_util.utcnow()
            if not self._param_retry_pending:
                _LOGGER.info(
                    "Parameter retries complete; all devices back on the "
                    "hourly schedule"
                )

        # On first successful refresh, schedule background parameter +
        # feature detection load so that switch/number entities and
        # capability-based sensor filtering become available on the
        # next coordinator cycle without blocking HA setup.
        if not self._local_parameters_loaded and successful_devices > 0:
            self._local_parameters_loaded = True
            _LOGGER.info(
                "LOCAL: First refresh complete (%d/%d devices). "
                "Scheduling background parameter load.",
                successful_devices,
                total_devices,
            )
            task = self.hass.async_create_task(self._deferred_local_parameter_load())
            self._background_tasks.add(task)
            task.add_done_callback(self._remove_task_from_set)
            task.add_done_callback(self._log_task_exception)

        return processed

    async def _process_local_parallel_groups(self, processed: dict[str, Any]) -> None:
        """Create local parallel groups from devices sharing the same parallel_number.

        In LOCAL mode, we don't have the cloud API to tell us about parallel groups.
        Instead, we read the parallel configuration from each device's registers
        (either from config or at runtime) and group devices with the same
        parallel_number together.

        This method creates aggregate "parallel_group_X" device entries with
        combined power/energy sensors calculated from the member devices.

        Args:
            processed: The processed data dict to update with parallel group entries.
        """
        # Group devices by their parallel_number from device_data (includes runtime reads)
        parallel_groups: dict[int, list[tuple[str, dict[str, Any]]]] = {}

        for serial, device_data in processed.get("devices", {}).items():
            # Skip non-inverter devices (GridBOSS, parallel groups themselves)
            if device_data.get("type") != "inverter":
                continue

            parallel_number = device_data.get("parallel_number", 0)
            if parallel_number == 0:
                # Standalone device, not in a parallel group
                continue

            if parallel_number not in parallel_groups:
                parallel_groups[parallel_number] = []

            parallel_groups[parallel_number].append((serial, device_data))

        if not parallel_groups:
            _LOGGER.debug("LOCAL: No parallel groups detected")
            return

        _LOGGER.debug(
            "LOCAL: Processing %d parallel groups: %s",
            len(parallel_groups),
            list(parallel_groups.keys()),
        )

        # Process each parallel group
        # Use enumerate to get sequential names (A, B, C...) regardless of parallel_number value
        for group_index, (parallel_number, group_devices) in enumerate(
            parallel_groups.items()
        ):
            # Group name: 'A' for first group, 'B' for second, etc.
            group_name = chr(ord("A") + group_index)

            # Find the master device (parallel_master_slave == 1)
            # If no master found, use the first device
            master_serial = None
            for serial, device_data in group_devices:
                if device_data.get("parallel_master_slave", 0) == 1:
                    master_serial = serial
                    break
            if master_serial is None:
                master_serial = group_devices[0][0]

            first_serial = master_serial

            # Members whose device data is error-marked (link-down from
            # _sync_transport_link_state, or an integration-side processing
            # failure retained from _process_single_local_device).
            # Their carried-forward sensors are STALE: an aggregate mixing
            # stale and fresh members is wrong in both directions, so the
            # group is error-marked below — honest unavailability beats a
            # quietly wrong total (eg4-57g review; eg4-06er.2).
            stale_members = sorted(
                member_serial
                for member_serial, member_data in group_devices
                if "error" in member_data
            )

            # Collect sensor data from all devices in the group
            group_sensors: dict[str, Any] = {}
            device_count = 0

            # Power sensors to sum (battery handled separately as parallel_battery_*)
            # Note: PV string sensors (pv1/2/3) excluded — per-inverter detail
            # is not useful at group level; pv_total_power covers the aggregate.
            power_sensors = [
                "pv_total_power",
                "grid_power",
                "grid_import_power",
                "grid_export_power",
                "consumption_power",
                "eps_power",
                "battery_power",
                "ac_power",  # Inverter output power (matches HTTP mode)
                "output_power",  # Split-phase total output
            ]

            # Energy sensors to sum
            energy_sensors = [
                "yield",
                "charging",
                "discharging",
                "grid_import",
                "grid_export",
                "consumption",
                "yield_lifetime",
                "charging_lifetime",
                "discharging_lifetime",
                "grid_import_lifetime",
                "grid_export_lifetime",
                "consumption_lifetime",
            ]

            # Battery voltage is averaged; SOC uses compute_parallel_group_soc
            total_battery_voltage = 0.0
            voltage_count = 0

            for serial, device_data in group_devices:
                device_count += 1
                device_sensors = group_member_sensors(device_data)

                # Sum power sensors
                for sensor_key in power_sensors:
                    value = device_sensors.get(sensor_key)
                    if value is not None:
                        group_sensors[sensor_key] = group_sensors.get(
                            sensor_key, 0.0
                        ) + float(value)

                # Sum energy sensors
                for sensor_key in energy_sensors:
                    value = device_sensors.get(sensor_key)
                    if value is not None:
                        group_sensors[sensor_key] = group_sensors.get(
                            sensor_key, 0.0
                        ) + float(value)

                # Collect voltage for averaging
                voltage = device_sensors.get("battery_voltage")
                if voltage is not None:
                    total_battery_voltage += float(voltage)
                    voltage_count += 1

                _LOGGER.debug(
                    "LOCAL: Parallel group %s member %s: "
                    "battery_power=%s, pv=%s, soc=%s",
                    group_name,
                    serial,
                    device_sensors.get("battery_power"),
                    device_sensors.get("pv_total_power"),
                    device_sensors.get("state_of_charge"),
                )

            # Remap summed battery_power to parallel_battery_power for consistency
            # with cloud mode (which uses _process_parallel_group_object).
            # battery_power: positive = charging, negative = discharging
            net_power = group_sensors.pop("battery_power", 0.0)
            group_sensors["parallel_battery_power"] = net_power

            _LOGGER.debug(
                "LOCAL: Parallel group %s battery aggregation: "
                "net=%.1f (positive=charging)",
                group_name,
                net_power,
            )

            # Same rule as the cloud/hybrid path (pylxpweb ParallelGroup.battery_soc):
            # SOC weighted by capacity when every member reports capacity,
            # otherwise a simple average of valid member SOC readings (#725).
            group_soc = compute_parallel_group_soc(
                data.get("sensors", {}) for _, data in group_devices
            )
            if group_soc is not None:
                group_sensors["parallel_battery_soc"] = group_soc

            if voltage_count > 0:
                group_sensors["parallel_battery_voltage"] = round(
                    total_battery_voltage / voltage_count, 1
                )

            # Aggregate battery_bank_current from member inverters.
            # Secondaries with battery_count=0 have no battery_bank_* sensors,
            # so they naturally contribute nothing to the sum.
            total_battery_current = 0.0
            has_battery_current = False
            for _, dd in group_devices:
                bat_current = dd.get("sensors", {}).get("battery_bank_current")
                if bat_current is not None:
                    total_battery_current += float(bat_current)
                    has_battery_current = True
            if has_battery_current:
                group_sensors["parallel_battery_current"] = total_battery_current

            # Sum battery_bank_count from all member devices.
            # Use battery_bank_count from sensors (from Modbus register 96 or cloud batParallelNum)
            # rather than counting batteries dict entries, which may be empty if CAN bus
            # communication with battery BMS isn't established (common with LXP-EU devices)
            total_batteries = 0
            for _, dd in group_devices:
                ds = dd.get("sensors", {})
                bat_count = ds.get("battery_bank_count")
                if bat_count is not None and bat_count > 0:
                    total_batteries += bat_count
            group_sensors["parallel_battery_count"] = total_batteries

            # Sum max/current capacity from inverter battery bank sensors
            total_max_cap = 0.0
            total_cur_cap = 0.0
            for _, dd in group_devices:
                ds = dd.get("sensors", {})
                max_cap = ds.get("battery_bank_max_capacity")
                if max_cap is not None:
                    total_max_cap += float(max_cap)
                cur_cap = ds.get("battery_bank_current_capacity")
                if cur_cap is not None:
                    total_cur_cap += float(cur_cap)
            if total_max_cap > 0:
                group_sensors["parallel_battery_max_capacity"] = total_max_cap
            if total_cur_cap > 0:
                group_sensors["parallel_battery_current_capacity"] = total_cur_cap

            # Compute parallel group charge/discharge C-rates (%/h)
            compute_parallel_group_charge_rate(group_sensors)

            blank_incomplete_group_energy(
                group_sensors, [group_member_sensors(data) for _, data in group_devices]
            )
            if not stale_members:
                # A group with an error-marked member is not published, so its
                # carried values must not become rollover history (#779). A
                # GridBOSS error, checked below, leaves member counters valid.
                withhold_staggered_daily_resets(
                    self._group_day_states.setdefault(
                        f"parallel_group_{group_name.lower()}", GroupDayState()
                    ),
                    group_sensors,
                    {serial: data.get("sensors", {}) for serial, data in group_devices},
                )
            group_sample_times = aggregate_daily_sample_times(
                group_sensors, (data for _, data in group_devices)
            )
            group_evidence = aggregate_daily_evidence(
                group_sensors, (data for _, data in group_devices)
            )

            # Override grid/load power, energy, and voltage with MID device
            # (GridBOSS) data if available.  The MID device has grid CTs and is
            # the authoritative source for grid interaction — inverters don't
            # see the actual grid import/export.
            has_mid_device = False
            mid_serial = None
            for serial, device_data in processed.get("devices", {}).items():
                if device_data.get("type") != "gridboss":
                    continue
                has_mid_device = True
                mid_serial = serial
                # The GridBOSS CTs are authoritative contributors to the
                # group's grid/consumption values — any stale/error-marked
                # GridBOSS taints the aggregate the same way an inverter
                # member does.
                if "error" in device_data and serial not in stale_members:
                    stale_members.append(serial)
                gb_sensors = device_data.get("sensors", {})

                # Apply the canonical GridBOSS workflow to the parallel group.
                # The MID device has grid CTs and is the authoritative source
                # for grid interaction — inverters don't see actual grid
                # import/export, so LOCAL recomputes consumption_power from the
                # energy balance (recompute_consumption=True).  Shared with the
                # HTTP/HYBRID path so the overlay/AC-couple sequence cannot
                # diverge.  AC-couple PV inclusion is configurable via options.
                include_ac_couple = self.entry.options.get(
                    CONF_INCLUDE_AC_COUPLE_PV,
                    self.entry.data.get(CONF_INCLUDE_AC_COUPLE_PV, False),
                )
                apply_gridboss_to_parallel_group(
                    group_sensors,
                    gb_sensors,
                    group_name,
                    include_ac_couple=include_ac_couple,
                    recompute_consumption=True,
                    pg_sample_times=group_sample_times,
                    gb_sample_times=device_data.get("energy_sample_times", {}),
                    pg_evidence=group_evidence,
                    gb_evidence=device_data.get("energy_evidence", {}),
                )

                break  # Only one MID device per system

            # Fallback: copy grid voltage from master inverter when no MID
            # device is present.  MID devices provide authoritative grid
            # voltage via the overlay above; inverter regs 193-194 return 0
            # on 18kPV/FlexBOSS firmware so the overlay is preferred.
            if not has_mid_device:
                for serial, dd in group_devices:
                    if serial == first_serial:
                        master_sensors = dd.get("sensors", {})
                        for vkey in ("grid_voltage_l1", "grid_voltage_l2"):
                            val = master_sensors.get(vkey)
                            if val is not None:
                                group_sensors[vkey] = val
                        break

            group_device_id = f"parallel_group_{group_name.lower()}"

            if stale_members:
                # Don't claim a fresh poll for an aggregate built from stale
                # members — carry the previous stamp forward (if any) so it
                # reflects the last genuinely fresh aggregate.
                prev_stamp = (
                    processed["devices"]
                    .get(group_device_id, {})
                    .get("sensors", {})
                    .get("parallel_group_last_polled")
                )
                if prev_stamp is not None:
                    group_sensors["parallel_group_last_polled"] = prev_stamp
            else:
                group_sensors["parallel_group_last_polled"] = dt_util.utcnow()

            # Create groups even with 1 inverter if parallel_number > 0,
            # since this indicates the inverter is configured for parallel
            # operation (e.g., single inverter + GridBOSS setup).
            pg_device_data: dict[str, Any] = {
                "type": "parallel_group",
                "name": f"Parallel Group {group_name}",
                "group_name": group_name,
                "first_device_serial": first_serial,
                "member_count": device_count,
                "member_serials": [serial for serial, _ in group_devices],
                "sensors": group_sensors,
                "energy_sample_times": group_sample_times,
                "energy_evidence": group_evidence,
            }
            previous_group = (
                (self.data or {}).get("devices", {}).get(group_device_id, {})
            )
            source = group_consumption_source(
                self,
                group_device_id,
                has_mid=has_mid_device,
                mid_serial=mid_serial,
                previous_source=previous_group.get("consumption_source"),
            )
            pg_device_data["consumption_source"] = source
            if source != "inverter" and not has_mid_device:
                group_sensors["consumption"] = None
                group_sensors["consumption_lifetime"] = None

            if stale_members:
                # Error key -> all PG sensor entities go unavailable
                # (base_entity availability contract), exactly like the
                # stale members themselves.
                pg_device_data["error"] = _stale_parallel_member_error(
                    processed["devices"], stale_members
                )
            reconcile_daily_evidence(pg_device_data)
            processed["devices"][group_device_id] = pg_device_data

            self._register_pg_device(group_device_id, group_name)

            _LOGGER.info(
                "LOCAL: Created parallel group %s with %d devices: %s sensors",
                group_name,
                device_count,
                len(group_sensors),
            )

    async def _attach_local_transports_to_station(self) -> None:
        """Attach local transports to HTTP-discovered station devices.

        This method enables hybrid mode by connecting local transports
        (Modbus TCP, WiFi Dongle, or Modbus Serial) to devices discovered
        via HTTP API. After attachment, devices will use local transport
        for data fetching with automatic fallback to HTTP on failure.

        Every transport uses pylxpweb's public injected-factory seam, so the
        Station connects and retains only owner-issued capabilities.
        """
        if self.station is None or not self._local_transport_configs:
            return

        _LOGGER.info(
            "Attaching %d local transport(s) to station devices",
            len(self._local_transport_configs),
        )

        # Convert stored config dicts to TransportConfig objects
        configs = _build_transport_configs(
            self._local_transport_configs, self._max_input_block_size
        )
        if not configs:
            _LOGGER.warning("No valid transport configs to attach")
            return

        try:
            result = await self._attach_owned_transports(configs)

            _LOGGER.info(
                "Local transport attachment complete: %d matched, %d unmatched, %d failed",
                result.matched,
                result.unmatched,
                result.failed,
            )

            if result.unmatched_serials:
                _LOGGER.warning(
                    "No devices found for serials: %s",
                    ", ".join(result.unmatched_serials),
                )

            if result.failed_serials:
                _LOGGER.warning(
                    "Failed to connect transports for serials: %s",
                    ", ".join(result.failed_serials),
                )

            self._local_transports_attached = True

            # Track failed serials for bounded retry on later update cycles
            # (eg4-05l): a transient connect failure at boot — commonly the
            # dongle's single TCP slot still held by the previous HA session —
            # must not park the device on cloud data until a manual reload.
            self._failed_attach_serials = set(result.failed_serials)
            configured_serials = {c.serial for c in configs}
            for serial in sorted(self._failed_attach_serials & configured_serials):
                cfg = next(c for c in configs if c.serial == serial)
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    f"transport_attach_failed_{serial}",
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="transport_attach_failed",
                    translation_placeholders={
                        "serial": str(serial),
                        "host": str(getattr(cfg, "host", "?")),
                    },
                )
            # Clear stale issues for serials that attached this time (a
            # reload after a degraded run must not leave ghost repairs).
            for cfg in configs:
                if cfg.serial not in self._failed_attach_serials:
                    ir.async_delete_issue(
                        self.hass, DOMAIN, f"transport_attach_failed_{cfg.serial}"
                    )
                    ir.async_delete_issue(
                        self.hass, DOMAIN, f"serial_attach_failed_{cfg.serial}"
                    )

            # Configure devices that received a transport.
            #
            # NOTE: We intentionally do NOT await inverter.refresh() here.
            # asyncio.wait_for() with Python 3.11 does NOT interrupt in-flight
            # pymodbus reads — it waits for the inner task to finish before
            # raising TimeoutError. On HA restart, the Waveshare gateway has
            # stale RS485 responses buffered from the previous session, causing
            # reads to fail for 3–5 minutes. A blocking refresh here hangs
            # async_config_entry_first_refresh() for that entire duration,
            # causing HA's setup timeout to fire and cancel entity setup.
            # Instead, a background task drains the buffer after setup returns.
            modbus_inverters = self._configure_attached_devices()
            if modbus_inverters:
                task = self.hass.async_create_task(
                    self._drain_modbus_buffers(modbus_inverters)
                )
                self._background_tasks.add(task)
                task.add_done_callback(self._remove_task_from_set)
                task.add_done_callback(self._log_task_exception)

            # Log hybrid mode status
            if self.station.is_hybrid_mode:
                _LOGGER.info(
                    "Station is now in hybrid mode with %d local transport(s) attached",
                    result.matched,
                )

            self._warn_dongle_validation_disabled()

        except Exception as err:
            _LOGGER.error("Failed to attach local transports: %s", err)
            # Don't mark as attached so we can retry on next update
            self._local_transports_attached = False

    def _configure_attached_devices(self) -> list[Any]:
        """Propagate validation/cache/grid-type settings to attached devices.

        Idempotent — safe to re-run after an attach retry succeeds. Returns
        the modbus_tcp inverters; the CALLER decides whether to schedule a
        Waveshare buffer drain (only the initial attach does — re-draining a
        healthy, already-polling bus would disturb it).
        """
        modbus_inverters: list[Any] = []
        if self.station is None:
            return modbus_inverters
        validation_enabled = self._data_validation_enabled
        for inverter in self.station.all_inverters:
            transport = inverter.transport
            if transport is not None:
                inverter.validate_data = validation_enabled
                # Propagate split-phase config for per-leg power fallback
                grid_type = self._get_device_grid_type(inverter.serial_number)
                if isinstance(transport, EndpointBusCapability):
                    transport.split_phase = grid_type == GRID_TYPE_SPLIT_PHASE
                tt = getattr(transport, "transport_type", "modbus_tcp")
                self._align_inverter_cache_ttls(inverter, tt)
                if tt == "modbus_tcp":
                    modbus_inverters.append(inverter)

        # Propagate validation to MID devices.  set_max_system_power()
        # cannot be called here because inverter features have not been
        # detected yet — it runs later in _deferred_local_parameter_load().
        for mid in self.station.all_mid_devices:
            if mid.transport is not None:
                mid.validate_data = validation_enabled
        return modbus_inverters

    async def _attach_owned_transports(self, configs: list[Any]) -> Any:
        """Attach owner capabilities and discard every unadopted attempt."""
        assert self.station is not None
        created: set[EndpointBusCapability] = set()

        def create(config: Any) -> EndpointBusCapability:
            capability = self._create_bus_capability(config)
            created.add(capability)
            return capability

        try:
            return await self.station.attach_local_transports(
                configs,
                transport_factory=create,
            )
        finally:
            devices = [*self.station.all_inverters, *self.station.all_mid_devices]
            adopted = {
                transport
                for device in devices
                if isinstance(
                    (transport := getattr(device, "transport", None)),
                    EndpointBusCapability,
                )
            }
            unadopted = created - adopted
            if unadopted:
                try:
                    await self._endpoint_bus_registry.async_shutdown_capabilities(
                        unadopted
                    )
                finally:
                    self._prune_bus_capability_tracking()

    async def _maybe_retry_failed_attaches(self) -> None:
        """Retry local-transport attaches that failed at setup (eg4-05l).

        A transient connect failure at boot — commonly the dongle's single
        TCP slot still held by the previous HA session — used to park the
        device on cloud data until a manual reload. Retry the failed serials
        with a bounded interval; on success, configure the device, clear its
        Repairs issue, and resume local polling.
        """
        if not self._failed_attach_serials or self.station is None:
            return
        now = time.monotonic()
        if (
            self._last_attach_retry is not None
            and now - self._last_attach_retry < ATTACH_RETRY_INTERVAL_SECONDS
        ):
            return
        self._last_attach_retry = now

        retry_dicts = [
            c
            for c in self._local_transport_configs
            if str(c.get("serial")) in self._failed_attach_serials
        ]
        configs = _build_transport_configs(retry_dicts, self._max_input_block_size)
        if not configs:
            self._failed_attach_serials = set()
            return
        _LOGGER.debug(
            "Retrying local transport attach for: %s",
            sorted(self._failed_attach_serials),
        )
        try:
            result = await self._attach_owned_transports(configs)
        except Exception as err:
            _LOGGER.debug("Local transport attach retry failed: %s", err)
            return

        still_failed = set(result.failed_serials) | set(result.unmatched_serials)
        recovered = {c.serial for c in configs} - still_failed
        if not recovered:
            return
        self._failed_attach_serials -= recovered
        for serial in sorted(recovered):
            ir.async_delete_issue(
                self.hass, DOMAIN, f"transport_attach_failed_{serial}"
            )
            ir.async_delete_issue(self.hass, DOMAIN, f"serial_attach_failed_{serial}")
            _LOGGER.info(
                "Local transport attached for %s after retry — resuming local polling",
                serial,
            )
        modbus_inverters = self._configure_attached_devices()
        # A freshly-recovered Modbus transport needs the same Waveshare
        # stale-buffer drain the initial attach schedules (review MEDIUM) —
        # but ONLY for the recovered serials; re-draining a healthy,
        # already-polling bus would disturb it. The drain and the param
        # reload below share the bus, so they run in ONE ordered task.
        recovered_modbus = [
            inv for inv in modbus_inverters if str(inv.serial_number) in recovered
        ]
        task = self.hass.async_create_task(
            self._finish_attach_recovery(recovered_modbus, sorted(recovered))
        )
        self._background_tasks.add(task)
        task.add_done_callback(self._remove_task_from_set)
        task.add_done_callback(self._log_task_exception)

    async def _finish_attach_recovery(
        self, recovered_modbus: list[Any], recovered_serials: list[str]
    ) -> None:
        """Drain recovered Modbus buffers, then reload parameters via transport.

        The parameter caches for recovered serials were cloud-populated
        (kW-scaled) while the transport was down; once the transport is
        attached, ``_params_are_local_raw()`` treats the cache as raw, so the
        stale kW values would display ÷10 (12 kW as 1.2) until the next
        scheduled refresh (codex r2 MEDIUM). Reloading through the transport
        replaces them with raw register values within seconds. Runs in the
        background after the Waveshare drain so the two never interleave on
        the same bus.

        If the reload FAILS, the pre-blank leaves the caches empty, and #497
        made that visible: switches flagged ``requires_known_state`` (Charge
        Last, Share Battery, Grid Always On) read unavailable on an empty
        cache rather than a fake OFF. Waiting the full parameter interval to
        recover would be an hour of unavailable controls, so a failed reload
        now re-arms an early parameter refresh — see the retry note below.
        """
        if recovered_modbus:
            await self._drain_modbus_buffers(recovered_modbus)
        reload_failed = False
        for serial in recovered_serials:
            # Pre-blank BOTH caches before the reload: pylxpweb swallows
            # parameter-read failures inside refresh() and returns with the
            # old (cloud-kW) dict intact, so success must be proven by
            # repopulation — the absence of an exception proves nothing
            # (codex r4). Unknown beats wrong-by-10x in the meantime.
            #
            # Setting ``parameters = None`` also deliberately defeats
            # pylxpweb's #282 sticky carry-forward (``if failed_ranges and
            # self.parameters:``) for this one read — that guard exists to
            # protect last-known values, and here the last-known values are
            # exactly the mis-scaled ones being discarded. Keeping the
            # pre-blank is the point; what follows bounds its cost.
            inverter = self.get_inverter_object(serial)
            if inverter is not None:
                inverter.parameters = None
            if self.data and serial in self.data.get("parameters", {}):
                self.data["parameters"][serial] = {}
            try:
                if not await self._refresh_device_parameters(serial):
                    # A falsy return is a silent no-op reload (unknown serial,
                    # no data to write into, empty payload) — indistinguishable
                    # from a raised failure as far as the blanked cache is
                    # concerned, so it must count too (#485 contract).
                    reload_failed = True
                    _LOGGER.debug(
                        "Parameter reload after attach recovery updated "
                        "nothing for %s; scheduling an early retry",
                        serial,
                    )
            except Exception as err:
                reload_failed = True
                _LOGGER.warning(
                    "Parameter reload after attach recovery failed for %s: %s",
                    serial,
                    err,
                )

        if reload_failed:
            # Re-arm the parameter refresh instead of serving blanked caches
            # for the rest of the interval. Clearing the REFRESH stamp (not
            # the ATTEMPT stamp) reuses the #282 machinery exactly as the
            # partial-read path does: _should_refresh_parameters() then reports
            # due on the next update cycle, still floored by
            # _PARAMETER_RETRY_INTERVAL, so a persistently dead transport
            # retries every couple of minutes rather than every ~20-30 s poll.
            # Coordinator-wide rather than per-serial because that is what the
            # stamp is — a single timestamp, not a per-device map; the cost of
            # re-reading the other inverters early is one parameter cycle.
            self._last_parameter_refresh = None
            _LOGGER.debug(
                "Attach-recovery parameter reload incomplete; parameter "
                "refresh re-armed (floored at ~%d minutes)",
                int(_PARAMETER_RETRY_INTERVAL.total_seconds() // 60),
            )

    def _tracked_local_devices(self) -> dict[str, Any]:
        """Return serial → device for every station- or cache-tracked device."""
        devices: dict[str, Any] = {}
        if self.station is not None:
            # HYBRID: the station owns all devices (caches mirror it).
            for inv in self.station.all_inverters:
                devices[str(inv.serial_number)] = inv
            for mid in self.station.all_mid_devices:
                devices[str(mid.serial_number)] = mid
        else:
            # LOCAL: devices live in the coordinator caches.
            devices.update(self._inverter_cache)
            devices.update(self._mid_device_cache)
        return devices

    def _snapshot_coverage_unresolved(self) -> bool:
        """Whether entry-wide direct coverage is not positively intact.

        Evaluated at snapshot-context exit (issue #583 review rounds 1-2):
        the entry-wide coverage recompute (``_sync_transport_link_state`` →
        ``set_snapshot_coverage``) runs only at the END of an update cycle,
        so without this gate a healthy endpoint could publish a fresh frame
        while the entry was already ineligible — violating
        "transport/coverage remained valid" atomicity.

        A frame publishes only while EVERY configured direct serial is
        tracked, transport-attached, and not link-down.  A configured device
        that has not been created/attached yet blocks publication too (codex
        round-2 MED): during the FIRST poll a sibling connection can still
        fail, so coverage is unresolved until all configured endpoints
        resolve — multi-endpoint entries publish from the first cycle where
        every device exists, at the cost of at most the boot cycle's frames.
        Single-endpoint entries are unaffected (the device is cached before
        its own context exits).  The end-of-cycle eligibility recompute
        remains the authoritative fail-closed check.

        Contract for coverage loss discovered AFTER a publish (adjudicated
        codex round-4): issue #583 scopes "transport/coverage remained
        valid" to ONE owner refresh — validity is required through publish
        time, which this gate enforces.  A sibling link-down detected after
        a frame published retro-invalidates at the end-of-cycle coverage
        sync (lookup removed, stores cleared), bounding the exposure to one
        update cycle.  The window is irreducible, not a defect: a staged
        end-of-cycle commit would merely move the boundary — a link that
        dies right after the commit leaves the committed frame readable for
        one detection latency all the same — while adding a second retained
        frame per unit against the spec's O(1)/single-readable-frame
        requirement.
        """
        devices = self._tracked_local_devices()
        for config in self._local_transport_configs:
            serial = str(config.get("serial") or "")
            if not serial:
                continue
            device = devices.get(serial)
            if device is None:
                return True
            if getattr(device, "transport", None) is None or is_transport_link_down(
                device
            ):
                return True
        return False

    def _sync_transport_link_state(self, processed: dict[str, Any] | None) -> None:
        """Sync Repairs issues and device error keys with transport link state.

        Called each update cycle from BOTH paths (eg4-57g):

        - LOCAL passes the processed data dict — there is no cloud to fall
          back to, so a link-down device gets an ``"error"`` key and its
          entities go unavailable instead of frozen-fresh (base_entity
          ``available`` checks for the key).
        - HYBRID passes ``None`` — link-down devices keep serving
          cloud-fallback data, so only the Repairs issues are synced.

        Error-key scope (deliberate): the key is honored by MEASUREMENT
        entities — EG4BaseSensor, EG4BaseBatterySensor, and
        EG4BatteryBankEntity — because frozen measurements are the bug.
        Control-entity availability (numbers, switches, selects, update
        entities) is intentionally unchanged: those are setpoints, not
        live readings, and this matches the never-attached degraded
        precedent (transport_attach_failed devices also keep their
        controls).  Parallel groups whose members are error-marked get
        error-marked too in _process_local_parallel_groups, which runs
        after this method.

        One-shot semantics: the issue is created once per down transition
        (tracked in ``_link_down_notified``) and deleted on recovery.  The
        healthy-path delete is an idempotent registry no-op, which also
        clears stale issues left behind by a restart mid-outage.
        """
        devices = self._tracked_local_devices()

        for serial, device in devices.items():
            transport = getattr(device, "transport", None)
            if transport is None:
                continue
            if is_transport_link_down(device):
                if processed is not None:
                    device_data = processed.get("devices", {}).get(serial)
                    if device_data is not None:
                        device_data["error"] = _LOCAL_TRANSPORT_LINK_DOWN_ERROR
                if serial in self._link_down_notified:
                    continue
                self._link_down_notified.add(serial)
                config = next(
                    (
                        item
                        for item in self._local_transport_configs
                        if item.get("serial") == serial
                    ),
                    {},
                )
                # Owner capabilities intentionally hide connection details.
                # Repairs can use configuration while diagnostics omit this UI context.
                host = (
                    config.get("host")
                    or config.get("serial_port")
                    or getattr(transport, "host", None)
                    or getattr(transport, "port", "?")
                )
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    f"transport_link_down_{serial}",
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="transport_link_down",
                    translation_placeholders={
                        "serial": str(serial),
                        "host": str(host),
                    },
                )
            else:
                if serial in self._link_down_notified:
                    self._link_down_notified.discard(serial)
                    _LOGGER.info(
                        "Local transport link restored for %s — clearing Repairs issue",
                        serial,
                    )
                ir.async_delete_issue(
                    self.hass, DOMAIN, f"transport_link_down_{serial}"
                )
                if getattr(self, "_last_parameter_refresh", None) is not None and (
                    parameters_hold_cloud_values(
                        (self.data or {}).get("parameters", {}).get(serial)
                    )
                ):
                    # The link is up but the published parameters still
                    # include an outage's cloud refill (#724). Make the
                    # parameter refresh due so they are re-read locally on the
                    # next cycle (still floored by _PARAMETER_RETRY_INTERVAL)
                    # rather than at the next hourly poll.
                    self._last_parameter_refresh = None
                    _LOGGER.debug(
                        "Local link up for %s with cloud-sourced parameters "
                        "cached; re-arming a local parameter refresh",
                        serial,
                    )

        available_serials = {
            serial
            for serial, device in devices.items()
            if getattr(device, "transport", None) is not None
            and not is_transport_link_down(device)
        }
        self._bus_owner_eligibility = evaluate_bus_owner_eligibility(
            connection_type=self.connection_type,
            local_transports=self._local_transport_configs,
            available_serials=available_serials,
        )
        try:
            self._endpoint_bus_registry.set_snapshot_coverage(
                self._bus_capabilities,
                enabled=bool(getattr(self._bus_owner_eligibility, "eligible", False)),
            )
        except BaseExceptionGroup:
            # A rejected coverage-loss observer detach must not abort the
            # whole update cycle (kimi round-1): the owner already dropped
            # the retained store/lookup before the detach attempt, and the
            # pending-detach marker retries on the next coverage change or
            # shutdown.  Unreachable with the pinned wheel (its
            # set_register_observer cannot raise) — consistency hardening.
            _LOGGER.debug(
                "Snapshot coverage sync detach rejected; retry pending",
                exc_info=True,
            )

    def _error_mark_stale_parallel_groups(self, processed: dict[str, Any]) -> None:
        """Error-mark carried-forward parallel groups on a full-outage cycle.

        On a full LOCAL outage the ``successful_devices == 0`` branch raises
        UpdateFailed BEFORE ``_process_local_parallel_groups()`` runs, so
        the carried-forward PG entries never get the partial-path marking —
        their sensors would keep passing entity availability and serve the
        stale aggregate while the coordinator wrapper suppresses the first
        UpdateFailed cycles.  Apply the same rule the partial path uses: a
        group is tainted when any of its members — or the GridBOSS CT
        contributor — is error-marked, whether from a declared link outage
        or an unexpected processing failure.  A transient typed transport
        failure below the link-down threshold has no mark and leaves the
        groups alone, matching the member entities (which also keep serving
        cached values during that bounded retry window).
        The carried ``parallel_group_last_polled`` stamp is left untouched
        (no fresh-poll claim is ever made on this path).

        DEPENDENCY: like the device-level marks from
        ``_sync_transport_link_state``, this mark becomes visible through
        the coordinator's RETAINED data only because the carry-forward in
        ``_async_update_local_data`` shares dict references with
        ``self.data`` (``processed["devices"].update(self.data...)``).
        If that carry-forward ever becomes a deep copy, both marks break
        together — the suppressed-failure window would silently serve
        stale data as available again.
        """
        devices: dict[str, Any] = processed.get("devices", {})
        error_serials = {
            serial
            for serial, device_data in devices.items()
            if device_data.get("type") in ("inverter", "gridboss")
            and "error" in device_data
        }
        if not error_serials:
            return
        gridboss_down = [
            serial
            for serial in error_serials
            if devices[serial].get("type") == "gridboss"
        ]
        for device_data in devices.values():
            if device_data.get("type") != "parallel_group" or "error" in device_data:
                continue
            members = device_data.get("member_serials") or []
            stale = set(members) & error_serials
            # GridBOSS CTs contribute to every group (partial-path parity).
            stale.update(gridboss_down)
            if stale:
                device_data["error"] = _stale_parallel_member_error(
                    devices, list(stale)
                )

    async def _drain_modbus_buffers(self, inverters: list[Any]) -> None:
        """Background task: drain stale Waveshare RS485 buffer after HA restart.

        On restart, the Waveshare RS485-to-Ethernet gateway may have buffered
        stale responses from the previous HA session. These stale responses
        arrive at pymodbus as mismatched TID/function-code errors, causing
        read failures until the buffer is consumed.

        asyncio.wait_for() does NOT interrupt in-flight pymodbus reads in
        Python 3.11, so this cannot block setup. Instead, it runs as a
        background task that drains the buffer after setup returns — reads
        fail quickly via pymodbus's own per-read timeout, consuming one
        stale response per attempt until the buffer is empty.

        The per-read timeout * retries * register groups determines the
        maximum drain time (typically <60 s for a Waveshare with a few
        stale frames). Failures are expected and ignored; the regular poll
        cycle will populate _transport_runtime once reads succeed.
        """
        await asyncio.sleep(2)  # Let setup and first static refresh complete
        for inverter in inverters:
            try:
                _LOGGER.debug(
                    "Draining Modbus buffer for %s after restart",
                    inverter.serial_number,
                )
                await inverter.refresh(force=True)
                _LOGGER.debug(
                    "Modbus buffer drained successfully for %s",
                    inverter.serial_number,
                )
            except Exception as err:
                _LOGGER.debug(
                    "Modbus buffer drain failed for %s (expected on restart): %s",
                    inverter.serial_number,
                    err,
                )

    def get_local_transport(self, serial: str | None = None) -> Any | None:
        """Get the Modbus or Dongle transport for local register operations.

        Args:
            serial: Optional device serial. Required for LOCAL/HYBRID modes
                    with multiple devices attached via local_transports config.

        Returns:
            ModbusTransport, DongleTransport, or None if using HTTP-only mode.
        """
        # Check for transport attached to Station device (HYBRID with local_transports)
        if serial and self.station:
            inverter = self.get_inverter_object(serial)
            transport = inverter.transport if inverter else None
            if transport:
                return transport

        # Check LOCAL mode inverter cache
        if serial and self.connection_type == CONNECTION_TYPE_LOCAL:
            inverter = self._inverter_cache.get(serial)
            transport = inverter.transport if inverter else None
            if transport:
                return transport

        # Check MID device cache (GridBOSS devices in LOCAL/HYBRID mode)
        if serial:
            mid_device = self._mid_device_cache.get(serial)
            transport = mid_device.transport if mid_device else None
            if transport:
                return transport

        # Deprecated single-device modes (MODBUS, DONGLE, old HYBRID format)
        if self._modbus_transport:
            return self._modbus_transport
        if self._dongle_transport:
            return self._dongle_transport
        return None

    def has_local_transport(self, serial: str | None = None) -> bool:
        """Check if local Modbus or Dongle transport is available for a device.

        Args:
            serial: Device serial to check. Required for accurate check in
                    LOCAL/HYBRID modes with multiple devices.

        Returns:
            True if local transport is available for the specified device.
        """
        if serial:
            return self.get_local_transport(serial) is not None
        # Fallback for no serial: check deprecated single-transport fields
        return self._modbus_transport is not None or self._dongle_transport is not None

    def has_configured_local_transport(self, serial: str) -> bool:
        """Whether a per-device local transport is CONFIGURED for this serial.

        Config-based and stable from setup, unlike ``has_local_transport()``
        which reflects the live attachment state. Setup-time gates that must
        not flip across the failed-attach-then-recover window (eg4-05l) use
        this: a configured HYBRID transport makes the parameter cache
        local-raw as soon as the attach succeeds, even if that happens after
        the entity platforms were set up.

        Args:
            serial: Device serial to check.

        Returns:
            True if CONF_LOCAL_TRANSPORTS contains an entry for the serial.
        """
        return any(c.get("serial") == serial for c in self._local_transport_configs)

    def has_local_register_path(self, serial: str) -> bool:
        """Whether ANY config-based local register path exists for this serial.

        The reg-117 class of controls (no cloud parameter name — raw register
        access only, GH #272) must be created wherever local register access
        can be served. That is:

        - local-only modes (:meth:`is_local_only`);
        - a per-serial ``CONF_LOCAL_TRANSPORTS`` entry (modern HYBRID format);
        - the DEPRECATED flat single-transport format (pre-v3.2 MODBUS /
          DONGLE / HYBRID entries), whose global transport is constructed
          directly from entry data in ``__init__`` — config-based and stable
          from setup, exactly the property
          :meth:`has_configured_local_transport` pins (codex P2 on PR #284:
          that method checks only ``CONF_LOCAL_TRANSPORTS``, so flat-HYBRID
          entries silently lost the reg-117 entity). The flat format has a
          single inverter, so the global transport IS this serial's
          transport — the same equivalence :meth:`get_local_transport`
          already applies for writes.

        Flat-HYBRID caveat: the legacy global transport serves WRITES (via
        the :meth:`get_local_transport` fallback), but such entries populate
        the parameter cache from the cloud, so raw-key reads stay unknown
        until the entry is migrated to ``CONF_LOCAL_TRANSPORTS``.

        Args:
            serial: Device serial to check.

        Returns:
            True if a local register path (modern or legacy) exists.
        """
        return (
            self.is_local_only()
            or self.has_configured_local_transport(serial)
            or self._modbus_transport is not None
            or self._dongle_transport is not None
        )

    def is_local_only(self) -> bool:
        """Check if using local-only connection (Modbus, Dongle, or Local multi-device).

        Returns:
            True if Modbus, Dongle, or Local mode without HTTP fallback.
        """
        return self.connection_type in (
            CONNECTION_TYPE_MODBUS,
            CONNECTION_TYPE_DONGLE,
            CONNECTION_TYPE_LOCAL,
        )
