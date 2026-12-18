"""#767: a missing H19 read may recover; an H19 that reads 0 never opens controls.

The LXP 3.6K in #767 (firmware AAAA-221D, dongle, HYBRID) reports
HOLD_DEVICE_TYPE_CODE = 0 in every parameter read, and the config entry was
written at discovery with ``device_type_code: 0``, ``model: "Unknown"`` and the
default register map ``EG4_HYBRID``. These tests replay that identity offline
through the real pylxpweb detection and the HA control gates. Separately, a
detection that ran before H19 was available must be able to recover once a
later parameter read supplies it, using the same evidence a restart would.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from pylxpweb.devices import HybridInverter
from pylxpweb.devices.inverters.base import BaseInverter
from pylxpweb.transports.data import InverterRuntimeData

from custom_components.eg4_web_monitor._config_flow.discovery import (
    _get_model_from_device_type,
)
from custom_components.eg4_web_monitor.coordinator_mappings import (
    _features_from_family,
)
from custom_components.eg4_web_monitor.coordinator_mixins import (
    DeviceProcessingMixin,
    detect_inverter_features,
)
from custom_components.eg4_web_monitor.utils import (
    is_positively_non_offgrid_family,
    is_supported_control_model,
)
from tests.conftest import make_real_inverter
from tests.test_control_discovery import SERIAL, _coordinator_for, _setup_for
from tests.test_hybrid_energy_fallback import coordinator

# Parameter words from the #767 diagnostics (registers 15-19 and HOLD_MODEL).
REPORTED_PARAMETERS = {
    "0": 6822,
    "1": 1,
    "HOLD_COM_ADDR": 1,
    "HOLD_LANGUAGE": 1,
    "HOLD_DEVICE_TYPE_CODE": 0,
    "FUNC_DRMS_EN": True,
    "SNA_HOLD_QUICK_CHARGE_MINUTE": 0,
}


def test_discovery_family_for_code_zero_is_a_default_not_an_identity():
    """The stored EG4_HYBRID came from the unmapped-code default branch."""
    assert _get_model_from_device_type(0) == ("Unknown", "EG4_HYBRID")
    static = _features_from_family("EG4_HYBRID", 0, "single_phase", "Unknown")
    assert static["device_type_code"] == 0
    assert not is_supported_control_model({"features": static})
    assert not is_positively_non_offgrid_family({"features": static})


@pytest.mark.parametrize("platform", ["number", "switch", "select", "time"])
@pytest.mark.parametrize("model", ["LXP 3.6K", "Unknown"])
async def test_h19_zero_keeps_every_control_platform_closed(hass, platform, model):
    """Neither the cloud model name nor a retry turns H19 = 0 into a family."""
    inverter = HybridInverter(SimpleNamespace(), SERIAL, model)
    inverter.parameters = dict(REPORTED_PARAMETERS)
    for _ in range(2):  # a later cycle must not change the outcome
        await detect_inverter_features(inverter)
    assert inverter.model_family.value == "UNKNOWN"
    assert inverter.device_type_code == 0
    features = DeviceProcessingMixin._extract_inverter_features(inverter)
    assert features["inverter_family"] == "UNKNOWN"
    assert "family_source" not in features

    coordinator = _coordinator_for(platform)
    device = {"type": "inverter", "model": model, "features": features}
    coordinator.data["devices"][SERIAL] = device
    assert not is_supported_control_model(device)
    assert not is_positively_non_offgrid_family(device)
    entry = MagicMock(runtime_data=coordinator)
    setup, _ = _setup_for(platform)
    entities: list = []
    await setup(hass, entry, lambda batch, **kwargs: entities.extend(batch))
    assert not entities


@pytest.mark.parametrize(
    ("late_code", "family"),
    [(2092, "EG4_HYBRID"), ("2092", "EG4_HYBRID"), (20, "LXP"), (54, "EG4_OFFGRID")],
)
async def test_detection_without_h19_recovers_from_a_later_read(late_code, family):
    """The first parameter read lost registers 0-124; a later read has H19."""
    inverter = HybridInverter(SimpleNamespace(), SERIAL, "18KPV")
    inverter.parameters = {"HOLD_PTOUSER_START_DISCHARGE": 100}
    await detect_inverter_features(inverter)
    assert inverter.model_family.value == "UNKNOWN"

    inverter.parameters["HOLD_DEVICE_TYPE_CODE"] = late_code
    # The library alone keeps the session-long UNKNOWN cache.
    assert (await inverter.detect_features()).model_family.value == "UNKNOWN"
    await detect_inverter_features(inverter)
    assert inverter.model_family.value == family
    assert inverter.device_type_code == int(late_code)


class _FailingH19Transport:
    """LOCAL creation boundary whose single H19 read times out."""

    serial = SERIAL
    is_connected = True
    inverter_family = None

    async def connect(self) -> None:
        """Already connected."""

    async def read_parameters(self, start: int, count: int) -> dict[int, int]:
        raise TimeoutError("dongle busy")


async def test_local_creation_failure_recovers_from_parameter_cache():
    """A timed-out creation read is not an identification and can be replaced."""
    inverter = await BaseInverter.from_modbus_transport(_FailingH19Transport())
    assert inverter.model_family.value == "UNKNOWN"
    assert inverter._features_detected

    inverter.parameters = {"HOLD_DEVICE_TYPE_CODE": 20}
    await detect_inverter_features(inverter)
    assert inverter.model_family.value == "LXP"
    assert inverter.device_type_code == 20


@pytest.mark.parametrize("late_code", [0, "0", 0xFFFF, 50, -1, None, "x", 2.0, True])
async def test_unusable_h19_never_forces_redetection(late_code):
    """Zero, blank, GridBOSS and malformed values are not inverter identities."""
    inverter = MagicMock(device_type_code=0, serial_number=SERIAL)
    inverter.detect_features = AsyncMock()
    inverter.parameters = {"HOLD_DEVICE_TYPE_CODE": late_code}
    await detect_inverter_features(inverter)
    inverter.detect_features.assert_awaited_once_with()


async def test_existing_identity_is_never_replaced_by_the_cache():
    """Only a detection that had no type code is retried."""
    inverter = HybridInverter(SimpleNamespace(), SERIAL, "SNA PRO-EU")
    inverter.parameters = {"HOLD_DEVICE_TYPE_CODE": 16390}
    await detect_inverter_features(inverter)
    assert inverter.device_type_code == 16390

    inverter.parameters["HOLD_DEVICE_TYPE_CODE"] = 2092
    await detect_inverter_features(inverter)
    assert inverter.device_type_code == 16390
    assert inverter.model_family.value == "UNKNOWN"


async def test_missing_parameters_do_not_force_redetection():
    inverter = MagicMock(device_type_code=0, serial_number=SERIAL, parameters=None)
    inverter.detect_features = AsyncMock()
    await detect_inverter_features(inverter)
    inverter.detect_features.assert_awaited_once_with()


async def test_hybrid_processing_recovers_and_keeps_h19_zero_closed(hass):
    """The HYBRID/cloud processing path uses the recovering detection."""
    coord, _ = coordinator(hass, configured=False)
    inverter = make_real_inverter(
        SERIAL, "LXP 3.6K", runtime=InverterRuntimeData(pv_total_power=62)
    )
    inverter.refresh = AsyncMock()
    inverter.parameters = {"HOLD_PTOUSER_START_DISCHARGE": 100}
    first = await coord._process_inverter_object(inverter)
    assert first["features"]["inverter_family"] == "UNKNOWN"

    inverter.parameters = dict(REPORTED_PARAMETERS)
    zero = await coord._process_inverter_object(inverter)
    assert zero["features"]["inverter_family"] == "UNKNOWN"
    assert not is_supported_control_model(zero)

    inverter.parameters["HOLD_DEVICE_TYPE_CODE"] = 20
    recovered = await coord._process_inverter_object(inverter)
    assert recovered["features"]["inverter_family"] == "LXP"
    assert recovered["features"]["device_type_code"] == 20
    await coord.async_shutdown()
