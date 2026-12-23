"""Portal writes through the limiter the coordinator installs.

The coordinator, its request limiter, the entities and pylxpweb's client are
the production ones. Only the portal is fake: an HTTP server on this machine
that records what it receives. Tests that mock ``write_parameter`` or use a
client without the limiter cannot see the two disagree.
"""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator
from datetime import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.exceptions import HomeAssistantError
from pylxpweb.endpoints.firmware import FirmwareEndpoints
from pylxpweb.exceptions import LuxpowerAPIError
from pytest_homeassistant.common import MockConfigEntry

import custom_components.eg4_web_monitor.coordinator as coordinator_module
from custom_components.eg4_web_monitor.cloud_requests import CloudRequestLimiter
from custom_components.eg4_web_monitor.const import (
    CONF_CONNECTION_TYPE,
    CONF_DST_SYNC,
    CONF_LIBRARY_DEBUG,
    CONF_LOCAL_TRANSPORTS,
    CONF_PLANT_ID,
    CONNECTION_TYPE_HTTP,
    CONNECTION_TYPE_HYBRID,
    DOMAIN,
)
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.number import (
    ACChargeStartBatterySOCNumber,
    GridSellBackPowerNumber,
)
from custom_components.eg4_web_monitor.select import (
    EG4BatteryChargeControlSelect,
    EG4PVInputModeSelect,
)
from custom_components.eg4_web_monitor.switch import EG4BatteryBackupSwitch
from custom_components.eg4_web_monitor.time import EG4ScheduleTimeEntity
from tests.conftest import (
    PRODUCTION_REQUEST_SIGNATURE,
    LoopbackCloudClient,
    make_real_inverter,
)
from tests.test_select_entities import LOGIN_REPLY
from tests.test_time_entities import _spec

SERIAL = "1234567890"
BASE = "/WManage/web/maintain"
READ = f"{BASE}/remoteRead/read"
WRITE = f"{BASE}/remoteSet/write"
WRITE_TIME = f"{BASE}/remoteSet/writeTime"
FUNCTION = f"{BASE}/remoteSet/functionControl"
LOGIN = "/WManage/api/login"


class Portal:
    """Records requests. ``faults`` are the next replies to control writes."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.faults: list[str] = []
        self.parameters: dict[str, Any] = {"HOLD_PV_INPUT_MODE": "0"}

    async def handle(self, request: web.Request) -> web.StreamResponse:
        form = {key: str(value) for key, value in (await request.post()).items()}
        self.requests.append((request.path, form))
        if request.path == LOGIN:
            return web.json_response(LOGIN_REPLY)
        if request.path == READ:
            return web.json_response(
                {
                    "success": True,
                    "inverterSn": SERIAL,
                    "deviceType": 6,
                    "startRegister": int(form["startRegister"]),
                    "pointNumber": int(form["pointNumber"]),
                    "valueFrame": "",
                    **self.parameters,
                }
            )
        if request.path.startswith(BASE) and self.faults:
            fault = self.faults.pop(0)
            if fault == "expired":
                return web.Response(text="<html>login</html>", content_type="text/html")
            if fault == "unauthorized":
                return web.Response(status=401)
            if fault == "redirect":
                # 307 repeats the POST with its body when it is followed.
                return web.Response(status=307, headers={"Location": request.path})
            return web.json_response({"success": False, "msg": fault})
        return web.json_response({"success": True, "rows": [], "total": 0})

    def writes(self) -> list[tuple[str, dict[str, str]]]:
        return [
            (path, form)
            for path, form in self.requests
            if path.startswith(f"{BASE}/remoteSet/")
        ]

    def written(self) -> list[tuple[str, ...]]:
        """Each write as (endpoint, parameter, value...)."""
        keys = (
            "holdParam",
            "timeParam",
            "functionParam",
            "valueText",
            "hour",
            "minute",
            "enable",
        )
        return [
            (path.rsplit("/", 1)[1], *(form[key] for key in keys if key in form))
            for path, form in self.writes()
        ]

    def logins(self) -> int:
        return sum(path == LOGIN for path, _form in self.requests)


@pytest.fixture
async def portal(socket_enabled: None) -> AsyncIterator[tuple[Portal, str]]:
    fake = Portal()
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", fake.handle)
    server = TestServer(app)
    await server.start_server()
    yield fake, str(server.make_url(""))
    await server.close()


@pytest.fixture
async def make_coordinator(
    hass: Any, portal: tuple[Portal, str], monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Any]:
    """Build the production coordinator, connected to the fake portal."""
    fake, url = portal
    made: list[EG4DataUpdateCoordinator] = []

    async def make(
        connection_type: str = CONNECTION_TYPE_HTTP, family: str = "EG4_HYBRID"
    ) -> EG4DataUpdateCoordinator:
        monkeypatch.setattr(
            coordinator_module,
            "LuxpowerClient",
            lambda **_kwargs: LoopbackCloudClient(url),
        )
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_USERNAME: "user",
                CONF_PASSWORD: "pass",
                CONF_CONNECTION_TYPE: connection_type,
                CONF_PLANT_ID: "12345",
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [],
            },
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        made.append(coordinator)
        coordinator.data = {
            "devices": {
                SERIAL: {
                    "type": "inverter",
                    "model": "Test",
                    "features": {"inverter_family": family},
                }
            },
            "parameters": {SERIAL: {"HOLD_PV_INPUT_MODE": "0"}},
        }
        # The refresh after a write is not under test here.
        monkeypatch.setattr(
            coordinator, "async_refresh_device_parameters", AsyncMock(return_value=True)
        )
        client = coordinator.require_client()
        assert isinstance(client._request.__self__, CloudRequestLimiter)
        client._backoff_config.update(base_delay=0.0, jitter=0.0)
        # Some switches write through pylxpweb's inverter object.
        coordinator._inverter_cache[SERIAL] = make_real_inverter(SERIAL, client=client)
        await client.login()
        fake.requests.clear()
        return coordinator

    yield make
    for coordinator in made:
        await coordinator.require_client().close()
        await coordinator.async_shutdown()


def _device(coordinator: Any) -> dict[str, Any]:
    device: dict[str, Any] = coordinator.data["devices"][SERIAL]
    return device


def _attach(entity: Any, hass: Any) -> Any:
    entity.hass = hass
    entity.entity_id = "test.entity"
    entity.async_write_ha_state = MagicMock()
    return entity


async def _set_pv_input_mode(coordinator: Any, hass: Any) -> None:
    entity = _attach(
        EG4PVInputModeSelect(coordinator, SERIAL, _device(coordinator)), hass
    )
    await entity.async_select_option("PV2")


async def _set_named_number(coordinator: Any, hass: Any) -> None:
    entity = _attach(ACChargeStartBatterySOCNumber(coordinator, SERIAL), hass)
    await entity.async_set_native_value(80)


async def _set_grid_power(coordinator: Any, hass: Any) -> None:
    entity = _attach(GridSellBackPowerNumber(coordinator, SERIAL), hass)
    await entity.async_set_native_value(5.5)


async def _set_function_select(coordinator: Any, hass: Any) -> None:
    entity = _attach(
        EG4BatteryChargeControlSelect(coordinator, SERIAL, _device(coordinator)), hass
    )
    await entity.async_select_option("Voltage")


async def _turn_on_switch(coordinator: Any, hass: Any) -> None:
    entity = _attach(EG4BatteryBackupSwitch(coordinator, SERIAL), hass)
    await entity.async_turn_on()


async def _set_schedule(coordinator: Any, hass: Any) -> None:
    entity = _attach(
        EG4ScheduleTimeEntity(coordinator, SERIAL, _spec("ac_charge"), 1, is_end=False),
        hass,
    )
    await entity.async_set_value(time(5, 30))


# What each control sends. The schedule sends the hour, then the minute.
CONTROLS = [
    pytest.param(
        _set_pv_input_mode, [("write", "HOLD_PV_INPUT_MODE", "2")], id="pv_input_mode"
    ),
    pytest.param(
        _set_named_number,
        [("write", "HOLD_AC_CHARGE_START_BATTERY_SOC", "80")],
        id="number",
    ),
    pytest.param(
        _set_grid_power,
        [("write", "HOLD_FEED_IN_GRID_POWER_PERCENT", "5.5")],
        id="grid_sell_back_power",
    ),
    pytest.param(
        _set_schedule,
        [
            ("write", "HOLD_AC_CHARGE_START_HOUR", "5"),
            ("write", "HOLD_AC_CHARGE_START_MINUTE", "30"),
        ],
        id="schedule_time",
    ),
    pytest.param(
        _set_function_select,
        [("functionControl", "FUNC_BAT_CHARGE_CONTROL", "true")],
        id="function_select",
    ),
    pytest.param(
        _turn_on_switch, [("functionControl", "FUNC_EPS_EN", "true")], id="switch"
    ),
]


@pytest.mark.parametrize(("change", "expected"), CONTROLS)
async def test_cloud_control_reaches_the_portal_once(
    hass, portal, make_coordinator, change, expected
):
    fake, _url = portal
    coordinator = await make_coordinator()

    await change(coordinator, hass)

    assert fake.written() == expected


# PV Input Mode has no fallback (next test). With a local transport, sell back
# power is written by pylxpweb's inverter object, not by this fallback.
FALLBACK_CONTROLS = [
    case
    for case in CONTROLS
    if case.id not in ("pv_input_mode", "grid_sell_back_power")
]


@pytest.mark.parametrize("local", ["link down", "write fails"])
@pytest.mark.parametrize(("change", "expected"), FALLBACK_CONTROLS)
async def test_hybrid_cloud_fallback_reaches_the_portal_once(
    hass, portal, make_coordinator, monkeypatch, change, expected, local
):
    """Only the route decision is stubbed: no local transport is attached."""
    fake, _url = portal
    coordinator = await make_coordinator(CONNECTION_TYPE_HYBRID)
    failing = AsyncMock(side_effect=HomeAssistantError("no acknowledgement"))
    down = local == "link down"
    monkeypatch.setattr(coordinator, "has_local_transport", lambda _serial: True)
    monkeypatch.setattr(coordinator, "is_transport_link_down", lambda _serial: down)
    for method in ("write_named_parameter", "write_register"):
        monkeypatch.setattr(coordinator, method, failing)

    await change(coordinator, hass)

    assert fake.written() == expected
    assert failing.await_count == (0 if down else 1)


async def test_hybrid_pv_input_mode_never_falls_back_to_the_portal(
    hass, portal, make_coordinator, monkeypatch
):
    fake, _url = portal
    coordinator = await make_coordinator(CONNECTION_TYPE_HYBRID)
    monkeypatch.setattr(coordinator, "has_local_transport", lambda _serial: True)
    monkeypatch.setattr(
        coordinator, "has_configured_local_transport", lambda _serial: True
    )
    monkeypatch.setattr(
        coordinator,
        "write_pv_input_mode_verified",
        AsyncMock(side_effect=HomeAssistantError("no acknowledgement")),
    )

    with pytest.raises(HomeAssistantError):
        await _set_pv_input_mode(coordinator, hass)

    assert fake.requests == []


# ── The write itself ─────────────────────────────────────────────────


async def test_schedule_time_api_reaches_the_portal_once(portal, make_coordinator):
    fake, _url = portal
    client = (await make_coordinator()).require_client()

    result = await client.api.control.write_time_parameter(
        SERIAL, "HOLD_GEN_START_TIME_1", 5, 30
    )

    assert result.success
    assert fake.written() == [("writeTime", "HOLD_GEN_START_TIME_1", "5", "30")]


@pytest.mark.parametrize(
    "fault",
    ["DATAFRAME_TIMEOUT", "DEVICE_BUSY", "expired", "unauthorized", "redirect"],
)
async def test_single_attempt_write_is_never_repeated(portal, make_coordinator, fault):
    fake, _url = portal
    client = (await make_coordinator()).require_client()
    fake.faults = [fault]

    with pytest.raises(LuxpowerAPIError):
        await client.api.control.write_parameter(
            SERIAL, "HOLD_PV_INPUT_MODE", "2", single_attempt=True
        )

    # The next reply would be a success, so a repeat would show here.
    assert fake.written() == [("write", "HOLD_PV_INPUT_MODE", "2")]
    assert fake.logins() == 0


@pytest.mark.parametrize(
    ("fault", "logins"),
    [("DATAFRAME_TIMEOUT", 0), ("expired", 1), ("unauthorized", 1), ("redirect", 0)],
)
@pytest.mark.parametrize("call", ["write_parameter", "control_function"])
async def test_ordinary_write_still_recovers(
    portal, make_coordinator, call, fault, logins
):
    """Unchanged: a write that is not single-attempt is sent again."""
    fake, _url = portal
    control = (await make_coordinator()).require_client().api.control
    fake.faults = [fault]

    if call == "write_parameter":
        result = await control.write_parameter(SERIAL, "HOLD_X", "2")
        sent = ("write", "HOLD_X", "2")
    else:
        result = await control.control_function(SERIAL, "FUNC_X", True)
        sent = ("functionControl", "FUNC_X", "true")

    assert result.success
    assert fake.written() == [sent, sent]
    assert fake.logins() == logins


# ── Contract with the installed pylxpweb ─────────────────────────────


async def test_limiter_passes_on_every_option_of_the_installed_client():
    """A pylxpweb release that adds an option fails here, not in a write."""
    seen: list[inspect.BoundArguments] = []

    async def client_request(*args: Any, **kwargs: Any) -> dict[str, Any]:
        seen.append(PRODUCTION_REQUEST_SIGNATURE.bind(None, *args, **kwargs))
        return {}

    limiter = CloudRequestLimiter(client_request, limit=1)
    parameters = list(PRODUCTION_REQUEST_SIGNATURE.parameters.values())[1:]
    assert "single_attempt" in {parameter.name for parameter in parameters}
    sent = {parameter.name: object() for parameter in parameters}
    positional = [p.name for p in parameters if p.kind is not p.KEYWORD_ONLY]

    await limiter.request(
        *(sent[name] for name in positional),
        **{name: value for name, value in sent.items() if name not in positional},
    )
    # Options that are not given stay out, so the client's defaults apply.
    await limiter.request("GET", "/x")

    assert {k: v for k, v in seen[0].arguments.items() if k != "self"} == sent
    assert set(seen[1].arguments) == {"self", "method", "endpoint"}


def test_shared_firmware_status_matches_the_method_it_replaces():
    """The coordinator installs it on the client's firmware endpoint."""
    ours = inspect.signature(
        EG4DataUpdateCoordinator._get_firmware_update_status_shared
    )
    theirs = inspect.signature(FirmwareEndpoints.get_firmware_update_status)

    assert list(ours.parameters.values()) == list(theirs.parameters.values())
