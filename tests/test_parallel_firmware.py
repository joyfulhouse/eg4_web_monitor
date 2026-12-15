"""Offline HA Install -> Repairs -> pinned firmware runner, including EPS failures."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.components.update import DATA_COMPONENT
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pylxpweb.devices import HybridInverter
from pylxpweb.models import (
    FirmwareUpdateCheck,
    FirmwareUpdateStatus,
    ParallelFirmwareWarning,
    UpdateEligibilityStatus,
)

from custom_components.eg4_web_monitor import repair_registry, repairs
from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.parallel_firmware import ParallelUpdate
from custom_components.eg4_web_monitor.update import EG4FirmwareUpdateEntity

SN = "TEST000001"
OLD = "fAAB-2727"
NEW = "fAAB-2A2B"
WARNING = ParallelFirmwareWarning(
    serial_number=SN, installed_version=OLD, target_version=NEW
)


def offer(code):
    return FirmwareUpdateCheck(
        success=True,
        details=dict(
            serialNum=SN,
            standard="fAAB",
            deviceType=6,
            firmwareType="PCS",
            fwCodeBeforeUpload=code,
            v1=int(code[-4:-2], 16),
            v2=int(code[-2:], 16),
            v3Value=0,
            lastV1=42,
            lastV2=43,
            m3Version=39,
            pcs1UpdateMatch=True,
            pcs2UpdateMatch=True,
            pcs3UpdateMatch=False,
            needRunStep2=False,
            needRunStep3=False,
            needRunStep4=False,
            needRunStep5=False,
            midbox=False,
            lowVoltBattery=True,
            type6=True,
        ),
    )


@pytest.fixture
async def rig(hass):
    await repair_registry.async_initialize(hass)
    runtime = SimpleNamespace(
        serialNum=SN,
        fwCode=OLD,
        success=True,
        lost=False,
        hasRuntimeData=True,
        serverTime=datetime.now(UTC).isoformat(),
        vacr=2400,
        fac=6000,
    )
    params = SimpleNamespace(
        success=True,
        inverterSn=SN,
        deviceType=6,
        startRegister=21,
        pointNumber=1,
        parameters={"FUNC_EPS_EN": True},
    )
    status = FirmwareUpdateStatus(
        receiving=False, progressing=False, fileReady=False, deviceInfos=[]
    )
    firmware = AsyncMock()
    firmware.get_firmware_update_status.return_value = status
    firmware.check_firmware_updates.side_effect = lambda _: offer(runtime.fwCode)
    firmware.check_update_eligibility.return_value = UpdateEligibilityStatus(
        success=True, msg="warnParallel"
    )
    control = AsyncMock()
    control.read_parameters.return_value = params
    calls = []

    def toggle(enabled):
        def write(sn):
            assert sn == SN
            calls.append(enabled)
            params.parameters["FUNC_EPS_EN"] = enabled
            return SimpleNamespace(success=True)

        return write

    def start(sn, **kwargs):
        assert sn == SN
        calls.append("start")
        runtime.fwCode = NEW
        return True

    control.disable_battery_backup.side_effect = toggle(False)
    control.enable_battery_backup.side_effect = toggle(True)
    firmware.start_firmware_update.side_effect = start
    client = MagicMock()
    client.api.control = client.control = control
    client.api.firmware = client.firmware = firmware
    client.api.devices = client.devices = SimpleNamespace(
        get_inverter_runtime=AsyncMock(return_value=runtime)
    )
    device = HybridInverter(client, SN, "18kPV")
    run = device.run_firmware_update_to_completion

    async def fast(**kwargs):
        return await run(start_grace=0, poll_interval=0, settle_interval=0, **kwargs)

    device.run_firmware_update_to_completion = fast
    coord = MagicMock(plant_id="plant", last_update_success=True)
    coord.async_request_refresh = AsyncMock()
    coord.require_client.return_value = client
    coord._get_device_object.return_value = device
    coord.get_device_info.return_value = None
    coord.async_add_listener.return_value = lambda: None
    coord.data = {
        "devices": {
            SN: {
                "type": "inverter",
                "firmware_version": OLD,
                "firmware_update_info": {"latest_version": NEW},
            }
        }
    }
    entity = EG4FirmwareUpdateEntity(coord, SN)
    entity.entity_id = "update.test_inverter"
    parallel = ParallelUpdate(hass, entity.entity_id, SN)
    return SimpleNamespace(**locals())


def issue_keys(hass):
    return {
        i.translation_key
        for i in ir.async_get(hass).issues.values()
        if i.active and i.domain == DOMAIN
    }


async def test_real_install_pauses_then_admin_repairs_resumes_once(hass, rig):
    assert await async_setup_component(hass, "update", {})
    assert await async_setup_component(hass, "repairs", {})
    await hass.data[DATA_COMPONENT].async_add_entities([rig.entity])
    await hass.async_block_till_done()
    with pytest.raises(HomeAssistantError, match="Repairs"):
        await hass.services.async_call(
            "update", "install", {"entity_id": rig.entity.entity_id}, blocking=True
        )
    assert not rig.calls
    manager = repairs_flow_manager(hass)
    issue_id = next(iter(hass.data[repairs._PENDING]))
    with patch(
        "homeassistant.helpers.integration_platform.LazyIntegrationPlatforms.async_get_platform",
        AsyncMock(return_value=repairs),
    ):
        flow = await manager.async_init(DOMAIN, context={"issue_id": issue_id})
        stale = await manager.async_init(DOMAIN, context={"issue_id": issue_id})
    assert flow["step_id"] == "confirm"
    assert flow["description_placeholders"]["target"] == NEW
    for data, reason in [
        ({}, "choose_mode"),
        ({"off_grid": True, "on_grid": True}, "choose_mode"),
        ({"on_grid": True}, "confirm_risk"),
    ]:
        result = await manager.async_configure(flow["flow_id"], data)
        assert result["errors"]["base"] == reason
        assert not rig.calls
    answer = {"on_grid": True, "acknowledge": True}
    result = await manager.async_configure(flow["flow_id"], answer)
    assert result["type"] == "create_entry"
    task = rig.entity._confirmed_task
    if task:
        await task
    assert rig.calls == [False, "start", True]
    assert not rig.entity.in_progress and not issue_keys(hass)
    assert (await manager.async_configure(stale["flow_id"], answer))[
        "reason"
    ] == "expired"
    assert rig.firmware.start_firmware_update.await_count == 1


@pytest.mark.parametrize("on_grid", [True, False])
async def test_no_unnecessary_backup_changes(rig, on_grid):
    if on_grid:
        rig.params.parameters["FUNC_EPS_EN"] = False
    else:
        rig.runtime.vacr = rig.runtime.fac = 0
    result = await rig.parallel.run(rig.client, rig.device, WARNING, on_grid)
    assert result.success and rig.calls == ["start"]
    if not on_grid:
        rig.control.read_parameters.assert_not_awaited()


@pytest.mark.parametrize(
    "case",
    [
        "busy",
        "new_offer",
        "lost",
        "absent_grid",
        "contradiction",
        "denied",
        "unknown_eps",
        "wrong_device",
    ],
)
async def test_preflight_refusals_never_change_eps_or_start(rig, case):
    if case == "busy":
        rig.status.progressing = True
    elif case == "new_offer":
        rig.runtime.fwCode = NEW
    elif case == "lost":
        rig.runtime.lost = True
    elif case == "absent_grid":
        rig.runtime.fac = 0
    elif case == "denied":
        rig.firmware.check_update_eligibility.return_value = UpdateEligibilityStatus(
            success=True, msg="notAllowedInParallel"
        )
    elif case == "unknown_eps":
        rig.params.parameters.clear()
    elif case == "wrong_device":
        rig.runtime.serialNum = "different"
    with pytest.raises(HomeAssistantError):
        await rig.parallel.run(rig.client, rig.device, WARNING, case != "contradiction")
    assert not rig.calls


async def test_no_start_when_disable_does_not_read_back(rig):
    rig.control.disable_battery_backup.side_effect = None
    rig.control.disable_battery_backup.return_value = SimpleNamespace(success=True)
    with pytest.raises(HomeAssistantError, match="EPS"):
        await rig.parallel.run(rig.client, rig.device, WARNING, True)
    assert not rig.calls


async def test_refused_start_restores_previous_state(rig):
    rig.firmware.start_firmware_update.side_effect = None
    rig.firmware.start_firmware_update.return_value = False
    result = await rig.parallel.run(rig.client, rig.device, WARNING, True)
    assert not result.success and rig.calls == [False, True]


@pytest.mark.parametrize("failure", [TimeoutError, asyncio.CancelledError])
async def test_ambiguous_start_survives_restart_without_blind_write(hass, rig, failure):
    rig.firmware.start_firmware_update.side_effect = failure
    with pytest.raises(failure):
        await rig.parallel.run(rig.client, rig.device, WARNING, True)
    assert rig.calls == [False]
    renewed = ParallelUpdate(hass, rig.entity.entity_id, SN)
    await renewed.check_interruption()
    assert "parallel_firmware_recovery" in issue_keys(hass)
    with pytest.raises(HomeAssistantError):
        await renewed.check_recovery(rig.client)
    rig.params.parameters["FUNC_EPS_EN"] = True
    await renewed.check_recovery(rig.client)
    assert not issue_keys(hass)
    assert rig.calls == [False]


async def test_no_overlapping_installs_within_plant(rig):
    second = EG4FirmwareUpdateEntity(rig.coord, "OTHER")
    async with rig.entity._plant_lock:
        with pytest.raises(HomeAssistantError, match="station"):
            await second.async_install(None, False)
    assert not rig.calls


async def test_stale_grid_telemetry_blocks_disable(rig):
    rig.runtime.serverTime = "2020-01-01 00:00:00"
    with pytest.raises(HomeAssistantError, match="live inverter"):
        await rig.parallel.run(rig.client, rig.device, WARNING, True)
    assert not rig.calls


async def test_failed_restore_preserves_reminder(hass, rig):
    rig.control.enable_battery_backup.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        await rig.parallel.run(rig.client, rig.device, WARNING, True)
    assert rig.calls == [False, "start"]
    assert "parallel_firmware_recovery" in issue_keys(hass)
    assert await rig.parallel.marker.async_load()


async def test_expired_request_cannot_be_submitted(hass):
    await repair_registry.async_initialize(hass)
    start = MagicMock()
    with patch.object(repairs, "async_call_later") as later:
        repairs.request_confirmation(hass, "update.test", WARNING, start)
        request = next(iter(hass.data[repairs._PENDING]))
        assert later.call_args.args[1] == 600
        later.call_args.args[2]()
    assert request not in hass.data[repairs._PENDING]
    assert not issue_keys(hass)
    start.assert_not_called()
