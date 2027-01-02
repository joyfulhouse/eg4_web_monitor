"""Unified local-first ControlWriteEngine for v4.

Enforces the v4 write contract across all entity platforms:
1. Resolve executable ``DeviceProfile`` (baseline + overlays + user override).
2. Authorize write via ``profile.authorize_write(...)`` (risk class + bounds +
   raw-word decode sanity). Refusals and ``WrongDeviceKindError`` HALT and NEVER
   fall back to cloud.
3. Pre-flight idempotency (#887 / H112 ``restarts_device``): skip write when
   the register already holds the target raw word.
4. Execute strictly **local-first** in Hybrid mode with automatic **cloud
   fallback** only on local transport/protocol errors.
5. Targeted 1-2 register readback verification (#738 / #794) when supplied.
6. Unified cache seeding callback.
7. Bounded OTel ``eg4.control.write`` span emission (before/after FC03 delta).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import logging
import time
from typing import TYPE_CHECKING, Any, Literal

from homeassistant.exceptions import HomeAssistantError
from pylxpweb.exceptions import WrongDeviceKindError
from pylxpweb.schema import DeviceProfile, WriteAuthorization

if TYPE_CHECKING:
    from .telemetry import EG4TelemetryPipeline

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class WriteResult:
    """Structured outcome of one ``ControlWriteEngine.execute`` call."""

    status: Literal["ok", "noop", "fallback_cloud", "refused", "failed"]
    route_used: Literal["local", "cloud", "none"]
    field_key: str
    address: int | None
    before_raw: int | None
    after_raw: int | None
    verified: bool
    latency_ms: float
    reason: str = ""
    fallback_error: str | None = None


class ControlWriteEngine:
    """Executes profile-authorized writes with strict local-first Hybrid routing."""

    def __init__(self, *, telemetry: EG4TelemetryPipeline | None = None) -> None:
        self._telemetry = telemetry

    def set_telemetry(self, telemetry: EG4TelemetryPipeline | None) -> None:
        """Attach or detach the optional OTel pipeline."""
        self._telemetry = telemetry

    async def execute(
        self,
        *,
        serial: str,
        profile: DeviceProfile,
        field_key: str,
        value: Any,
        local_write: Callable[[int, int], Awaitable[bool]] | None = None,
        cloud_write: Callable[[], Awaitable[bool]] | None = None,
        read_current_raw: Callable[[int], Awaitable[int | None]] | None = None,
        seed_cache: Callable[[int], None] | None = None,
        allow_opt_in: bool = False,
        force: bool = False,
    ) -> WriteResult:
        """Run the 7-stage local-first write pipeline for ``field_key``."""
        start_ns = time.monotonic_ns()
        has_local = local_write is not None
        has_cloud = cloud_write is not None

        spec = profile.get_field(field_key)
        before_raw: int | None = None
        if spec is not None and read_current_raw is not None:
            try:
                before_raw = await read_current_raw(spec.address)
            except Exception as err:  # noqa: BLE001 - pre-flight read is best-effort
                _LOGGER.debug(
                    "Pre-flight read of H%d for %s (%s) failed: %s",
                    spec.address,
                    field_key,
                    serial,
                    err,
                )

        auth: WriteAuthorization = profile.authorize_write(
            field_key,
            value,
            current_raw=before_raw,
            allow_opt_in=allow_opt_in,
            has_local=has_local,
            has_cloud=has_cloud,
        )
        if not auth.allowed or auth.spec is None:
            res = WriteResult(
                status="refused",
                route_used="none",
                field_key=field_key,
                address=auth.spec.address if auth.spec else None,
                before_raw=before_raw,
                after_raw=before_raw,
                verified=False,
                latency_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
                reason=auth.reason,
            )
            self._emit_span(serial, profile, res)
            raise HomeAssistantError(f"Write refused for {field_key}: {auth.reason}")

        target_spec = auth.spec
        target_raw = target_spec.encode_word(value, before_raw)

        # Stage 3: Pre-flight idempotency (#887 / H112 restarts_device)
        if (
            not force
            and before_raw is not None
            and before_raw == target_raw
            and (auth.requires_idempotency or target_spec.restarts_device)
        ):
            res = WriteResult(
                status="noop",
                route_used="none",
                field_key=field_key,
                address=target_spec.address,
                before_raw=before_raw,
                after_raw=before_raw,
                verified=True,
                latency_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
                reason="Target register already equals requested value (idempotent no-op)",
            )
            self._emit_span(serial, profile, res)
            return res

        # Stage 4: Strictly local-first execution with automatic cloud fallback in Hybrid
        route_used: Literal["local", "cloud", "none"] = "none"
        status: Literal["ok", "noop", "fallback_cloud", "refused", "failed"] = "failed"
        fallback_error: str | None = None

        if auth.route == "local_first" and local_write is not None:
            try:
                ok = await local_write(target_spec.address, target_raw)
                if ok:
                    route_used = "local"
                    status = "ok"
                else:
                    fallback_error = "Local write returned False"
            except WrongDeviceKindError:
                # Hard safety refusal: NEVER fall back to cloud on wrong device kind!
                res = WriteResult(
                    status="refused",
                    route_used="none",
                    field_key=field_key,
                    address=target_spec.address,
                    before_raw=before_raw,
                    after_raw=before_raw,
                    verified=False,
                    latency_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
                    reason="WrongDeviceKindError halted write without cloud fallback",
                )
                self._emit_span(serial, profile, res)
                raise
            except Exception as err:  # noqa: BLE001
                fallback_error = f"{type(err).__name__}: {err}"
                _LOGGER.warning(
                    "Local write of %s (H%d=0x%04X) on %s failed (%s); %s",
                    field_key,
                    target_spec.address,
                    target_raw,
                    serial,
                    fallback_error,
                    "falling back to cloud"
                    if cloud_write is not None
                    else "no cloud fallback",
                )

            if status != "ok":
                if cloud_write is not None and target_spec.cloud_write_supported:
                    ok = await cloud_write()
                    if not ok:
                        res = WriteResult(
                            status="failed",
                            route_used="cloud",
                            field_key=field_key,
                            address=target_spec.address,
                            before_raw=before_raw,
                            after_raw=before_raw,
                            verified=False,
                            latency_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
                            reason="Cloud fallback write returned False",
                            fallback_error=fallback_error,
                        )
                        self._emit_span(serial, profile, res)
                        raise HomeAssistantError(
                            f"Failed writing {field_key}: local ({fallback_error}) and cloud fallback failed"
                        )
                    route_used = "cloud"
                    status = "fallback_cloud"
                else:
                    res = WriteResult(
                        status="failed",
                        route_used="local",
                        field_key=field_key,
                        address=target_spec.address,
                        before_raw=before_raw,
                        after_raw=before_raw,
                        verified=False,
                        latency_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
                        reason=fallback_error or "Local write failed",
                    )
                    self._emit_span(serial, profile, res)
                    raise HomeAssistantError(
                        f"Local write failed for {field_key}: {fallback_error}"
                    )
        elif cloud_write is not None:
            ok = await cloud_write()
            if not ok:
                res = WriteResult(
                    status="failed",
                    route_used="cloud",
                    field_key=field_key,
                    address=target_spec.address,
                    before_raw=before_raw,
                    after_raw=before_raw,
                    verified=False,
                    latency_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
                    reason="Cloud write returned False",
                )
                self._emit_span(serial, profile, res)
                raise HomeAssistantError(f"Cloud write failed for {field_key}")
            route_used = "cloud"
            status = "ok"

        # Stage 5: Targeted 1-register readback verification (#738 / #794)
        after_raw: int | None = target_raw
        verified = False
        if read_current_raw is not None:
            try:
                readback = await read_current_raw(target_spec.address)
                if readback is not None:
                    after_raw = readback
                    verified = readback == target_raw
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug(
                    "Targeted verify readback of H%d for %s (%s) failed: %s",
                    target_spec.address,
                    field_key,
                    serial,
                    err,
                )

        # Stage 6: Unified cache seed
        if seed_cache is not None:
            seed_cache(after_raw if after_raw is not None else target_raw)

        res = WriteResult(
            status=status,
            route_used=route_used,
            field_key=field_key,
            address=target_spec.address,
            before_raw=before_raw,
            after_raw=after_raw,
            verified=verified,
            latency_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
            reason=f"Write {status} via {route_used}",
            fallback_error=fallback_error,
        )
        self._emit_span(serial, profile, res)
        return res

    def _emit_span(
        self,
        serial: str,
        profile: DeviceProfile,
        result: WriteResult,
    ) -> None:
        if self._telemetry is None:
            return
        self._telemetry.record_control_write(
            serial=serial,
            profile=profile,
            field_key=result.field_key,
            address=result.address,
            before_raw=result.before_raw,
            after_raw=result.after_raw,
            route_used=result.route_used,
            status=result.status,
            verified=result.verified,
            latency_ms=result.latency_ms,
        )
