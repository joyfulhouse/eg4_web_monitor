"""Home Assistant service wrapper for the GitHub Versions & Device Catalog.

Provides offline-first device identification and firmware update checks for
pure-local installations (without cloud credentials), with optional daily
ETag-cached GitHub JSON refreshes over Home Assistant's injected aiohttp
session. Remote refreshes NEVER alter register write allowlists or codecs.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util
from pylxpweb.catalog import (
    CatalogClient,
    CatalogDevice,
    DeviceCatalog,
    FirmwareCheckResult,
)

_LOGGER = logging.getLogger(__name__)

_CATALOG_REFRESH_INTERVAL = timedelta(hours=24)


class CatalogUpdateService:
    """Entry- or hass-scoped catalog service with daily ETag-cached refreshes."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        allow_remote_refresh: bool = True,
        base_url: str | None = None,
    ) -> None:
        self._hass = hass
        self._allow_remote_refresh = allow_remote_refresh
        self._base_url = base_url
        kwargs: dict[str, Any] = {"session": None}
        if base_url is not None:
            kwargs["base_url"] = base_url
        self._client = CatalogClient(**kwargs)
        self._last_refresh_attempt: datetime | None = None

    @property
    def catalog(self) -> DeviceCatalog:
        """Return the current immutable ``DeviceCatalog`` snapshot."""
        return self._client.catalog

    @property
    def allow_remote_refresh(self) -> bool:
        return self._allow_remote_refresh

    async def async_maybe_refresh(self, *, force: bool = False) -> bool:
        """Refresh catalog metadata from GitHub at most once per 24 hours."""
        if not self._allow_remote_refresh:
            return False
        now = dt_util.utcnow()
        if (
            not force
            and self._last_refresh_attempt is not None
            and (now - self._last_refresh_attempt) < _CATALOG_REFRESH_INTERVAL
        ):
            return False
        self._last_refresh_attempt = now
        if self._client._session is None:
            session = async_get_clientsession(self._hass)
            kwargs: dict[str, Any] = {"session": session}
            if self._base_url is not None:
                kwargs["base_url"] = self._base_url
            self._client = CatalogClient(**kwargs)
        try:
            updated = await self._client.refresh()
        except Exception as err:  # noqa: BLE001 - best-effort offline-safe catalog refresh
            _LOGGER.debug(
                "Remote device/firmware catalog refresh skipped (%s: %s); using bundled catalog",
                type(err).__name__,
                err,
            )
            return False
        if updated:
            _LOGGER.info(
                "Updated EG4/Luxpower device & firmware catalog to version %s",
                self._client.catalog.catalog_version,
            )
        return updated

    def resolve_device(
        self,
        *,
        type_code: int | None,
        firmware_version: str | None = None,
        power_rating: int | None = None,
        h0: int | None = None,
        h1: int | None = None,
    ) -> CatalogDevice | None:
        """Resolve a device against the catalog without network I/O."""
        return self._client.catalog.resolve_device(
            type_code=type_code,
            firmware_version=firmware_version,
            power_rating=power_rating,
            h0=h0,
            h1=h1,
        )

    def check_firmware(
        self,
        *,
        firmware_version: str | None,
        type_code: int | None = None,
        channel_id: str | None = None,
        holding_words: dict[int, int] | None = None,
    ) -> FirmwareCheckResult:
        """Check whether the catalog lists a newer offered firmware release."""
        return self._client.catalog.check_firmware_update(
            firmware_version=firmware_version,
            type_code=type_code,
            channel_id=channel_id,
            holding_words=holding_words,
        )
