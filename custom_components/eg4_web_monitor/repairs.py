"""One-use, admin-only confirmation of a pending firmware offer."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import probatio as vol
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry
from homeassistant.helpers.event import async_call_later
from homeassistant.util.hass_dict import HassKey
from pylxpweb.models import ParallelFirmwareWarning

from . import repair_registry as ir
from .const import DOMAIN

_CONFIRM_SECONDS = 600


@dataclass
class PendingUpdate:
    """Keep callbacks out of the issue registry and diagnostics."""

    placeholders: dict[str, str]
    start: Callable[[bool], None]
    expires_at: float
    cancel_timer: Callable[[], None]


_PENDING: HassKey[dict[str, PendingUpdate]] = HassKey(f"{DOMAIN}_firmware_confirm")


@callback
def request_confirmation(
    hass: HomeAssistant,
    entity_id: str,
    warning: ParallelFirmwareWarning,
    start: Callable[[bool], None],
) -> Callable[[], None]:
    """A new request gets a new ID so a stale browser form cannot accept it."""
    issue_id = ir.repair_issue_id(hass, f"parallel_firmware_{uuid4().hex}")
    pending = hass.data.setdefault(_PENDING, {})

    @callback
    def cancel(*_: Any) -> None:
        if request := pending.pop(issue_id, None):
            request.cancel_timer()
            ir.async_delete_issue(hass, DOMAIN, issue_id)

    placeholders = {
        "entity": entity_id,
        "installed": warning.installed_version,
        "target": warning.target_version,
    }
    pending[issue_id] = PendingUpdate(
        placeholders,
        start,
        hass.loop.time() + _CONFIRM_SECONDS,
        async_call_later(hass, _CONFIRM_SECONDS, cancel),
    )
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="parallel_firmware",
        translation_placeholders=placeholders,
    )
    return cancel


class ParallelFirmwareFlow(RepairsFlow):
    """Require an intentional grid choice and acknowledgement on submit."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Never treat init data (which can include the issue ID) as approval."""
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        pending = self.hass.data.get(_PENDING, {})
        request = pending.get(self.issue_id)
        if request is None:
            return self.async_abort(reason="expired")
        # The timer can run late and an already open form outlives its issue.
        issue = issue_registry.async_get(self.hass).async_get_issue(
            DOMAIN, self.issue_id
        )
        if (
            self.hass.loop.time() >= request.expires_at
            or issue is None
            or not issue.active
            or not issue.is_fixable
            or issue.dismissed_version is not None
        ):
            pending.pop(self.issue_id).cancel_timer()
            ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
            return self.async_abort(reason="expired")
        errors: dict[str, str] = {}
        if user_input is not None:
            on_grid = user_input.get("on_grid") is True
            if on_grid == (user_input.get("off_grid") is True):
                errors["base"] = "choose_mode"
            elif user_input.get("acknowledge") is not True:
                errors["base"] = "confirm_risk"
            else:
                pending.pop(self.issue_id).cancel_timer()
                request.start(on_grid)
                return self.async_create_entry(data={})
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(key, default=False): bool
                    for key in ("on_grid", "off_grid", "acknowledge")
                }
            ),
            description_placeholders=request.placeholders,
            errors=errors,
        )


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Create the firmware repair flow."""
    return ParallelFirmwareFlow()
