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
    FirmwareDeviceInfo,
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
        statusText="normal",
        hasRuntimeData=True,
        serverTime=datetime.now(UTC).isoformat(),
        vacr=2400,
        vacs=0,
        vact=0,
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
        "offline",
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
    elif case == "offline":
        rig.runtime.statusText = "Offline"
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


@pytest.mark.parametrize("phase", ["vacs", "vact"])
async def test_off_grid_rejects_voltage_on_other_phases(rig, phase):
    rig.runtime.vacr = rig.runtime.fac = 0
    setattr(rig.runtime, phase, 1200)
    with pytest.raises(HomeAssistantError, match="off-grid"):
        await rig.parallel.run(rig.client, rig.device, WARNING, False)
    assert not rig.calls


@pytest.mark.parametrize("flag,value", [("midbox", True), ("type6", False)])
async def test_inconsistent_device_flags_block_eps_changes(rig, flag, value):
    check = offer(OLD)
    setattr(check.details, flag, value)
    rig.firmware.check_firmware_updates.side_effect = None
    rig.firmware.check_firmware_updates.return_value = check
    with pytest.raises(HomeAssistantError, match="offer"):
        await rig.parallel.run(rig.client, rig.device, WARNING, True)
    assert not rig.calls


def transfer(status, ended=True, stop="12:30"):
    return FirmwareDeviceInfo(
        inverterSn=SN,
        startTime="12:00",
        stopTime=stop,
        standardUpdate=True,
        firmware=NEW,
        firmwareType="PCS",
        updateStatus=status,
        isSendStartUpdate=True,
        isSendEndUpdate=ended,
        packageIndex=0,
        updateRate="100%",
    )


@pytest.mark.parametrize(
    "row",
    [
        transfer("SUCCESS", False, ""),
        transfer("COMPLETE", True, ""),
        transfer("UPLOADING"),
        transfer("unexpected"),
        transfer("FAILED", False, ""),
    ],
)
async def test_inconsistent_status_is_not_idle(rig, row):
    rig.status.deviceInfos.extend([transfer("SUCCESS"), row])
    with pytest.raises(HomeAssistantError, match="eligibility"):
        await rig.parallel.run(rig.client, rig.device, WARNING, True)
    assert not rig.calls


async def test_terminal_history_allows_idle(rig):
    rig.status.deviceInfos.extend([transfer("COMPLETE"), transfer("FAILED")])
    assert await rig.parallel._idle(rig.client)


@pytest.mark.parametrize("failure", [TimeoutError, asyncio.CancelledError])
async def test_uncertain_disable_does_not_clear_marker_on_old_readback(
    hass, rig, failure
):
    rig.control.disable_battery_backup.side_effect = failure
    with pytest.raises(failure):
        await rig.parallel.run(rig.client, rig.device, WARNING, True)
    assert not rig.calls
    assert await rig.parallel.marker.async_load()
    assert "parallel_firmware_recovery" in issue_keys(hass)


async def test_busy_group_blocks_restore_even_if_status_lags(hass, rig):
    def eligibility(_):
        return UpdateEligibilityStatus(
            success=True, msg="parallelGroupUpdating" if rig.calls else "warnParallel"
        )

    rig.firmware.check_update_eligibility.side_effect = eligibility
    with pytest.raises(HomeAssistantError):
        await rig.parallel.run(rig.client, rig.device, WARNING, True)
    assert rig.calls == [False]
    assert await rig.parallel.marker.async_load()
    assert "parallel_firmware_recovery" in issue_keys(hass)


@pytest.mark.parametrize("change", ["grid", "busy", "group_busy", "busy_after_disable"])
async def test_preparation_rechecks_conditions_before_writes(hass, rig, change):
    def read(*_):
        if change == "grid":
            rig.runtime.fac = 0
        elif change == "group_busy":
            rig.firmware.check_update_eligibility.return_value = (
                UpdateEligibilityStatus(success=True, msg="parallelGroupUpdating")
            )
        elif change == "busy" or rig.calls:
            rig.status.receiving = True
        return rig.params

    rig.control.read_parameters.side_effect = read
    with patch("asyncio.sleep", AsyncMock()), pytest.raises(HomeAssistantError):
        await rig.parallel.run(rig.client, rig.device, WARNING, True)
    if change == "busy_after_disable":
        assert rig.calls == [False]
        assert "parallel_firmware_recovery" in issue_keys(hass)
    else:
        assert not rig.calls
        assert not await rig.parallel.marker.async_load()


async def test_disable_timeout_with_confirmed_change_can_restore(hass, rig):
    def disable(_):
        rig.params.parameters["FUNC_EPS_EN"] = False
        raise TimeoutError

    rig.control.disable_battery_backup.side_effect = disable
    with pytest.raises(TimeoutError):
        await rig.parallel.run(rig.client, rig.device, WARNING, True)
    assert rig.calls == [True]
    assert not await rig.parallel.marker.async_load()
    assert not issue_keys(hass)


@pytest.mark.parametrize("change", ["busy", "group_busy"])
async def test_activity_during_final_eps_read_blocks_restore(hass, rig, change):
    def read(*_):
        if "start" in rig.calls:
            if change == "busy":
                rig.status.receiving = True
            else:
                rig.firmware.check_update_eligibility.return_value = (
                    UpdateEligibilityStatus(success=True, msg="parallelGroupUpdating")
                )
        return rig.params

    rig.control.read_parameters.side_effect = read
    with pytest.raises(HomeAssistantError):
        await rig.parallel.run(rig.client, rig.device, WARNING, True)
    assert rig.calls == [False, "start"]
    assert await rig.parallel.marker.async_load()
    assert "parallel_firmware_recovery" in issue_keys(hass)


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


@pytest.mark.parametrize("case", ["timeout", "deleted", "ignored"])
async def test_open_form_requires_current_active_issue(hass, case):
    await repair_registry.async_initialize(hass)
    start = MagicMock()
    cancel = repairs.request_confirmation(hass, "update.test", WARNING, start)
    issue_id = next(iter(hass.data[repairs._PENDING]))
    flow = repairs.ParallelFirmwareFlow()
    flow.hass = hass
    flow.context = {"issue_id": issue_id}
    assert (await flow.async_step_init())["step_id"] == "confirm"
    if case == "deleted":
        ir.async_delete_issue(hass, DOMAIN, issue_id)
    elif case == "ignored":
        ir.async_get(hass).async_ignore(DOMAIN, issue_id, True)
    try:
        # A queued submit can run before a delayed expiry timer.
        now = hass.loop.time() + (601 if case == "timeout" else 0)
        with patch.object(hass.loop, "time", return_value=now):
            result = await flow.async_step_confirm(
                {"on_grid": True, "acknowledge": True}
            )
        assert result.get("reason") == "expired"
        start.assert_not_called()
    finally:
        cancel()
