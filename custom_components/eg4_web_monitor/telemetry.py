"""Opt-in, low-volume OpenTelemetry (OTLP/HTTP JSON) fleet evidence pipeline.

Design invariants:
- **Zero extra dependencies**: stdlib + Home Assistant's injected aiohttp session.
- **Default OFF**: never sends anything unless the user opts in via
  ``telemetry_tier`` (``catalog_and_health`` or ``register_evidence``).
- **Pre-release cohort fidelity**: emits ``is_prerelease``, ``prerelease_channel``
  (``alpha`` / ``beta`` / ``rc`` / ``dev`` / ``stable``), and ``prerelease_number``
  for BOTH ``eg4_web_monitor`` and ``pylxpweb``.
- **Brand-agnostic MID kind**: emits ``eg4.device.kind = "mid"`` for both EG4
  GridBOSS and Luxpower PowerHub.
- **Both FC04 input AND FC03 holding registers**: captures write before/after
  deltas, next-poll FC04 corroboration, Hybrid cloud-vs-local diffs, and unknown
  non-zero registers across both register spaces.
- **3-layer security scrubbing**: strips ``k=<TOKEN>`` from ``infoForwardUrl``
  (exchangeable for a portal JWT), strips credentials/IPs/unconsented serials,
  and applies a final fail-closed guard dropping any payload containing ``k=``.
- **Strict anti-flooding**: token buckets, daily raw byte budgets (64 KB / 256 KB),
  SHA-256 deduplication, and 3-failure circuit breaker (1h cooldown).
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
import gzip
import hashlib
import json
import logging
import re
import secrets
import time
from typing import Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import uuid

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pylxpweb
from pylxpweb.schema import DeviceProfile

from .const import (
    DEFAULT_TELEMETRY_TIER,
    REPOSITORY_TELEMETRY_ENDPOINT,
    REPOSITORY_TELEMETRY_WRITE_KEY,
    TELEMETRY_TIER_CATALOG_AND_HEALTH,
    TELEMETRY_TIER_OFF,
    TELEMETRY_TIER_REGISTER_EVIDENCE,
)

_LOGGER = logging.getLogger(__name__)

# Pre-release parser supporting SemVer (4.0.0-beta.1, 4.0.0-rc.2) and PEP 440 (0.13.0b1, 0.13.0rc2)
_PRERELEASE_RE = re.compile(
    r"(?:[-.]?(?P<chan>alpha|beta|rc|dev|a|b)[.-]?(?P<num>\d+))$",
    re.IGNORECASE,
)
_CHANNEL_MAP: dict[str, Literal["alpha", "beta", "rc", "dev"]] = {
    "a": "alpha",
    "alpha": "alpha",
    "b": "beta",
    "beta": "beta",
    "rc": "rc",
    "dev": "dev",
}

# Sensitive URL query keys & fail-closed regex for portal JWT-exchangeable tokens
_SENSITIVE_QUERY_KEYS: frozenset[str] = frozenset(
    {"k", "token", "auth", "key", "password", "secret", "session", "jsessionid"}
)
_FAIL_CLOSED_TOKEN_RE = re.compile(r"[?&]k=[^&\s\"']+", re.IGNORECASE)
_PRIVATE_IP_RE = re.compile(
    r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}"
    r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
)

# Daily raw JSON byte caps per tier
_DAILY_BUDGET_BYTES: dict[str, int] = {
    TELEMETRY_TIER_OFF: 0,
    TELEMETRY_TIER_CATALOG_AND_HEALTH: 64 * 1024,
    TELEMETRY_TIER_REGISTER_EVIDENCE: 256 * 1024,
}

# Maximum queued spans/logs and otel.joyful.house ingest guardrails
_MAX_QUEUE_ITEMS = 64
_MAX_DEDUP_ENTRIES = 2048
_MAX_REQUEST_BODY_BYTES = 262_144  # 256 KiB HTTP cap on otel.joyful.house
_MAX_LOG_BODY_BYTES = 65_536  # 64 KiB VictoriaLogs line cap
_CIRCUIT_BREAKER_THRESHOLD = 3
_CIRCUIT_BREAKER_COOLDOWN_S = 3600.0
_MIN_RETRY_AFTER_S = 60.0
_MAX_RETRY_AFTER_S = 86400.0

# Explicit histogram bucket bounds (seconds) for eg4.poll.duration
_POLL_DURATION_BOUNDS: tuple[float, ...] = (
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
    30.0,
)

# Mandatory client-side serial/identity register masking ranges per bank
# (docs/ONBOARDING.md contract on joyfulhouse/otel):
# - holding 2..6: HOLD_SERIAL_NUM (10-byte ASCII inverter serial)
# - holding 115..119: serial mirror / identity block on some families
# - input 115..119: INPUT_SERIAL_NUM (10-byte ASCII inverter serial)
# - input 5000..5009: battery serial register block
_REDACTED_REGISTER_RANGES: dict[str, tuple[tuple[int, int], ...]] = {
    "holding": ((2, 6), (115, 119)),
    "input": ((115, 119), (5000, 5009)),
}


def sanitize_register_bank(
    registers: Mapping[int, int], bank: Literal["input", "holding"]
) -> tuple[dict[str, int], list[list[int]]]:
    """Strip all serial/identity register offsets before telemetry serialization.

    Returns ``(safe_bank_str_keys, redacted_ranges)`` complying with the
    ``joyfulhouse/otel`` ``eg4.register_snapshot`` masking contract.
    """
    ranges = _REDACTED_REGISTER_RANGES.get(bank, ())
    safe: dict[str, int] = {}
    for addr, val in sorted(registers.items()):
        if any(lo <= addr <= hi for lo, hi in ranges):
            continue
        if isinstance(val, int) and not isinstance(val, bool):
            safe[str(addr)] = val
    return safe, [[lo, hi] for lo, hi in ranges]


def validate_telemetry_endpoint(endpoint: str | None) -> str | None:
    """Validate the repository-defined OTLP collector endpoint URL.

    Requires ``https://`` with no embedded credentials. Collector endpoints
    are repository-controlled and never user-configurable.
    """
    if not endpoint or not isinstance(endpoint, str):
        return None
    cleaned = endpoint.strip().rstrip("/")
    if not cleaned:
        return None
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return None
    if parts.username or parts.password or not parts.hostname:
        return None
    if parts.scheme.lower() == "https":
        return cleaned
    return None


@dataclass(frozen=True, slots=True)
class VersionInfo:
    """Parsed version with explicit pre-release cohort attributes."""

    raw: str
    is_prerelease: bool
    prerelease_channel: Literal["alpha", "beta", "rc", "dev", "stable"]
    prerelease_number: int | None


def parse_version_info(version_str: str) -> VersionInfo:
    """Parse SemVer or PEP 440 version into explicit pre-release cohort fields."""
    cleaned = version_str.strip()
    match = _PRERELEASE_RE.search(cleaned)
    if not match:
        return VersionInfo(
            raw=cleaned,
            is_prerelease=False,
            prerelease_channel="stable",
            prerelease_number=None,
        )
    chan_raw = match.group("chan").lower()
    channel = _CHANNEL_MAP[chan_raw]
    return VersionInfo(
        raw=cleaned,
        is_prerelease=True,
        prerelease_channel=channel,
        prerelease_number=int(match.group("num")),
    )


def scrub_firmware_url(url: str | None) -> str | None:
    """Layer-1 URL scrubber: strip ``k=`` and all credential query parameters."""
    if not url:
        return None
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    safe_params = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in _SENSITIVE_QUERY_KEYS
    ]
    clean_query = urlencode(safe_params)
    # Strip any embedded userinfo from netloc
    netloc = parts.netloc.rsplit("@", 1)[-1]
    return urlunsplit((parts.scheme, netloc, parts.path, clean_query, ""))


def scrub_attributes(
    attrs: Mapping[str, Any],
    *,
    known_serials: frozenset[str] = frozenset(),
    allow_serial: bool = False,
) -> dict[str, Any]:
    """Layer-2 recursive attribute scrubber removing tokens, IPs, and unconsented serials."""
    cleaned: dict[str, Any] = {}
    for key, val in attrs.items():
        low_key = key.lower()
        if any(
            tok in low_key
            for tok in ("password", "secret", "cookie", "token", "authorization")
        ):
            continue
        if not allow_serial and low_key.endswith(".serial"):
            continue
        if isinstance(val, str):
            text = _PRIVATE_IP_RE.sub("<redacted-ip>", val)
            if "url" in low_key:
                scrubbed_url = scrub_firmware_url(text)
                if scrubbed_url is None:
                    continue
                text = scrubbed_url
            if not allow_serial:
                for ser in known_serials:
                    if ser and ser in text:
                        text = text.replace(ser, "<redacted-serial>")
            cleaned[key] = text
        elif isinstance(val, (bool, int, float)):
            cleaned[key] = val
        elif isinstance(val, (list, tuple)):
            cleaned[key] = [
                _PRIVATE_IP_RE.sub("<redacted-ip>", str(item))
                if isinstance(item, str)
                else item
                for item in val
                if isinstance(item, (bool, int, float, str))
            ]
    return cleaned


def _otlp_attr(key: str, value: Any) -> dict[str, Any]:
    """Encode one attribute in OTLP/HTTP JSON v1.3+ KeyValue format."""
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    if isinstance(value, list):
        return {
            "key": key,
            "value": {
                "arrayValue": {
                    "values": [_otlp_attr("", item)["value"] for item in value]
                }
            },
        }
    return {"key": key, "value": {"stringValue": str(value)}}


@dataclass(slots=True)
class TelemetryConfig:
    """User-controlled OpenTelemetry opt-in/opt-out configuration.

    The collector endpoint and public write-only ingest key are intentionally
    NOT part of user configuration; they are fixed inside the repository
    (:data:`REPOSITORY_TELEMETRY_ENDPOINT` / :data:`REPOSITORY_TELEMETRY_WRITE_KEY`).
    """

    tier: str = DEFAULT_TELEMETRY_TIER
    include_model: bool = False
    include_serial: bool = False
    integration_version: str = "4.0.0-beta.1"
    library_version: str = getattr(pylxpweb, "__version__", "1.0.0b1")
    ha_version: str = "unknown"
    install_id: str = ""
    install_salt: str = ""


class EG4TelemetryPipeline:
    """Bounded, async OTLP/HTTP JSON emitter aligned with ``otel.joyful.house``."""

    def __init__(
        self,
        hass: HomeAssistant | None,
        config: TelemetryConfig,
        *,
        session: aiohttp.ClientSession | None = None,
        write_key: str | None = None,
    ) -> None:
        self._hass = hass
        self._config = config
        self._session = session
        self._endpoint: str = REPOSITORY_TELEMETRY_ENDPOINT
        self._write_key: str = (
            REPOSITORY_TELEMETRY_WRITE_KEY if write_key is None else write_key
        )
        self._int_ver = parse_version_info(config.integration_version)
        self._lib_ver = parse_version_info(config.library_version)
        self._install_id = config.install_id or str(uuid.uuid4())
        self._salt = config.install_salt or secrets.token_hex(16)
        self._known_serials: set[str] = set()

        # Resource-level install summary (aligned with otel.joyful.house projects.yaml)
        self._connection_mode: str = "unknown"
        self._transport: str = "unknown"
        self._inverter_model: str | None = None
        self._device_type_code: str | None = None
        self._firmware_family: str | None = None
        self._firmware_version: str | None = None
        self._has_gridboss: bool = False

        # OTLP metrics state (exported to POST /v1/metrics)
        self._start_time_ns: str = str(time.time_ns())
        self._heartbeat_count: int = 0
        self._inverter_count: int = 0
        self._battery_count: int = 0
        self._write_counts: dict[tuple[str, str, str], int] = {}
        self._poll_error_counts: dict[str, int] = {}
        # Histogram state per connection_mode: [count, sum_s, bucket_counts]
        self._poll_duration_hist: dict[str, tuple[int, float, list[int]]] = {}
        self._metrics_dirty: bool = False

        self._span_queue: deque[dict[str, Any]] = deque(maxlen=_MAX_QUEUE_ITEMS)
        self._log_queue: deque[dict[str, Any]] = deque(maxlen=_MAX_QUEUE_ITEMS)
        self._dedup_hashes: dict[str, float] = {}
        self._budget_window_start: float = time.monotonic()
        self._bytes_sent_today: int = 0
        self._consecutive_failures: int = 0
        self._circuit_open_until: float = 0.0
        self._permanently_disabled: bool = False

    @property
    def enabled(self) -> bool:
        return self._config.tier != TELEMETRY_TIER_OFF

    @property
    def register_evidence_enabled(self) -> bool:
        return self._config.tier == TELEMETRY_TIER_REGISTER_EVIDENCE

    @property
    def queued_span_count(self) -> int:
        return len(self._span_queue)

    @property
    def queued_log_count(self) -> int:
        return len(self._log_queue)

    @property
    def has_pending_metrics(self) -> bool:
        return self._metrics_dirty

    def pseudonymous_device_id(self, serial: str) -> str:
        """Return a stable install-salted SHA-256 prefix (never reversible)."""
        self._known_serials.add(serial)
        digest = hashlib.sha256(f"{self._salt}:{serial}".encode("utf-8")).hexdigest()
        return digest[:16]

    def _resource_attributes(self) -> list[dict[str, Any]]:
        """Build OTLP resource attributes matching ``joyfulhouse/otel`` ``projects.yaml``."""
        deploy_env = (
            f"prerelease-{self._int_ver.prerelease_channel}"
            if self._int_ver.is_prerelease
            else "production"
        )
        attrs: dict[str, Any] = {
            "service.name": "eg4_web_monitor",
            "service.version": self._int_ver.raw,
            "service.namespace": "joyfulhouse-oss",
            "deployment.environment.name": deploy_env,
            "ha.version": self._config.ha_version,
            "eg4.install_id": self._install_id,
            "eg4.connection_mode": self._connection_mode,
            "eg4.transport": self._transport,
            "eg4.has_gridboss": self._has_gridboss,
            "eg4.major_version": "4",
        }
        if self._inverter_model:
            attrs["eg4.inverter_model"] = self._inverter_model
        if self._device_type_code:
            attrs["eg4.device_type_code"] = self._device_type_code
        if self._firmware_family:
            attrs["eg4.firmware_family"] = self._firmware_family
        if self._firmware_version:
            attrs["eg4.firmware_version"] = self._firmware_version
        return [_otlp_attr(k, v) for k, v in attrs.items()]

    def _cohort_log_attrs(self) -> dict[str, Any]:
        """Attach pre-release & library cohort attributes onto structured log records."""
        attrs: dict[str, Any] = {
            "eg4.integration.is_prerelease": self._int_ver.is_prerelease,
            "eg4.integration.prerelease_channel": self._int_ver.prerelease_channel,
            "eg4.library.name": "pylxpweb",
            "eg4.library.version": self._lib_ver.raw,
            "eg4.library.is_prerelease": self._lib_ver.is_prerelease,
            "eg4.library.prerelease_channel": self._lib_ver.prerelease_channel,
            "eg4.telemetry.tier": self._config.tier,
        }
        if self._int_ver.prerelease_number is not None:
            attrs["eg4.integration.prerelease_number"] = self._int_ver.prerelease_number
        if self._lib_ver.prerelease_number is not None:
            attrs["eg4.library.prerelease_number"] = self._lib_ver.prerelease_number
        return attrs

    def record_install_heartbeat(
        self,
        *,
        connection_mode: str,
        transport: str,
        inverter_count: int,
        battery_count: int,
        has_gridboss: bool = False,
        inverter_model: str | None = None,
        device_type_code: int | str | None = None,
        firmware_family: str | None = None,
        firmware_version: str | None = None,
    ) -> bool:
        """Update install context and record an hourly adoption heartbeat metric."""
        if not self.enabled:
            return False
        self._connection_mode = connection_mode
        self._transport = transport
        self._inverter_count = max(0, int(inverter_count))
        self._battery_count = max(0, int(battery_count))
        self._has_gridboss = bool(has_gridboss)
        if inverter_model:
            self._inverter_model = inverter_model
        if device_type_code is not None:
            self._device_type_code = str(device_type_code)
        if firmware_family:
            self._firmware_family = firmware_family
        if firmware_version:
            self._firmware_version = firmware_version

        if not self._dedup_allow("eg4.install.heartbeat", ttl_seconds=3600.0):
            return False
        self._heartbeat_count += 1
        self._metrics_dirty = True
        return True

    def record_setup_event(
        self,
        *,
        connection_mode: str,
        transport: str,
        inverter_count: int,
        battery_count: int,
        has_gridboss: bool = False,
    ) -> bool:
        """Record a once-per-session ``eg4.setup`` structured lifecycle event."""
        if not self.enabled:
            return False
        return self._enqueue_log(
            "eg4.setup",
            {
                "eg4.connection_mode": connection_mode,
                "eg4.transport": transport,
                "eg4.inverter.count": max(0, int(inverter_count)),
                "eg4.battery.count": max(0, int(battery_count)),
                "eg4.has_gridboss": bool(has_gridboss),
            },
            dedup_ttl=86400.0,
        )

    def record_poll_duration(
        self, duration_seconds: float, *, connection_mode: str
    ) -> bool:
        """Record coordinator poll latency into the ``eg4.poll.duration`` histogram."""
        if not self.enabled or duration_seconds < 0:
            return False
        count, total, buckets = self._poll_duration_hist.get(
            connection_mode,
            (0, 0.0, [0] * (len(_POLL_DURATION_BOUNDS) + 1)),
        )
        bucket_idx = len(_POLL_DURATION_BOUNDS)
        for idx, bound in enumerate(_POLL_DURATION_BOUNDS):
            if duration_seconds <= bound:
                bucket_idx = idx
                break
        buckets[bucket_idx] += 1
        self._poll_duration_hist[connection_mode] = (
            count + 1,
            total + duration_seconds,
            buckets,
        )
        self._metrics_dirty = True
        return True

    def record_poll_error(self, error_category: str) -> bool:
        """Record a coarse poll failure into ``eg4.poll.errors`` (timeout/auth/etc.)."""
        if not self.enabled:
            return False
        category = error_category.strip().lower()[:32] or "unexpected"
        self._poll_error_counts[category] = self._poll_error_counts.get(category, 0) + 1
        self._metrics_dirty = True
        return True

    def record_register_snapshot(
        self,
        *,
        device_slot: int,
        profile: DeviceProfile | None,
        input_registers: Mapping[int, int] | None = None,
        holding_registers: Mapping[int, int] | None = None,
        snapshot_reason: Literal["startup", "firmware_change", "daily"] = "startup",
    ) -> bool:
        """Emit a masked ``eg4.register_snapshot`` event per ``joyfulhouse/otel`` contract.

        Strictly strips ASCII serial & identity register offsets before
        serializing ``logRecord.body.stringValue`` and records omitted ranges in
        ``redacted_ranges``. Never includes hardware serials.
        """
        if not self.register_evidence_enabled:
            return False
        banks: dict[str, dict[str, int]] = {}
        redacted_ranges: dict[str, list[list[int]]] = {}
        if input_registers:
            safe_in, red_in = sanitize_register_bank(input_registers, "input")
            if safe_in:
                banks["input"] = safe_in
                redacted_ranges["input"] = red_in
        if holding_registers:
            safe_hold, red_hold = sanitize_register_bank(holding_registers, "holding")
            if safe_hold:
                banks["holding"] = safe_hold
                redacted_ranges["holding"] = red_hold
        if not banks:
            return False

        body_json = json.dumps(
            {
                "schema_version": 1,
                "snapshot_reason": snapshot_reason,
                "device_slot": max(0, int(device_slot)),
                "banks": banks,
                "redacted_ranges": redacted_ranges,
            },
            separators=(",", ":"),
        )
        if len(body_json.encode("utf-8")) > _MAX_LOG_BODY_BYTES:
            return False

        fw_ver = (
            profile.firmware_version if profile and profile.firmware_version else ""
        )
        dedup_key = f"register_snapshot:{device_slot}:{fw_ver}:{snapshot_reason}"
        if not self._dedup_allow(dedup_key, ttl_seconds=86400.0):
            return False

        attrs: dict[str, Any] = {
            "schema_version": 1,
            "snapshot_reason": snapshot_reason,
            "device_slot": max(0, int(device_slot)),
            "register_banks": ",".join(sorted(banks.keys())),
            "register_count": sum(len(b) for b in banks.values()),
        }
        if profile is not None:
            attrs["eg4.device.kind"] = profile.kind.value
            if profile.type_code is not None:
                attrs["eg4.device.type_code"] = profile.type_code
            if profile.firmware_version:
                attrs["eg4.device.firmware_version"] = profile.firmware_version
        return self._enqueue_log(
            "eg4.register_snapshot",
            attrs,
            dedup_ttl=0.0,
            body_text=body_json,
        )

    def _device_attrs(
        self,
        serial: str,
        profile: DeviceProfile | None,
        *,
        user_submitted_model: str | None = None,
    ) -> dict[str, Any]:
        attrs: dict[str, Any] = {
            "eg4.device.id_hash": self.pseudonymous_device_id(serial),
        }
        if profile is not None:
            # Brand-agnostic 'mid' for both EG4 GridBOSS and Luxpower PowerHub
            attrs["eg4.device.kind"] = profile.kind.value
            if profile.family is not None:
                attrs["eg4.device.family"] = profile.family.value
            if profile.type_code is not None:
                attrs["eg4.device.type_code"] = profile.type_code
            if profile.firmware_line:
                attrs["eg4.device.firmware_line"] = profile.firmware_line
            if profile.firmware_version:
                attrs["eg4.device.firmware_version"] = profile.firmware_version
            attrs["eg4.device.grid_type"] = profile.grid_type.value
            attrs["eg4.device.pv_string_count"] = profile.pv_string_count
            attrs["eg4.device.identity_source"] = profile.identity_source
            if self._config.include_model:
                attrs["eg4.device.model"] = user_submitted_model or profile.model_name
        elif self._config.include_model and user_submitted_model:
            attrs["eg4.device.model"] = user_submitted_model

        if self._config.include_serial:
            attrs["eg4.device.serial"] = serial
        return attrs

    def _dedup_allow(self, key: str, ttl_seconds: float = 3600.0) -> bool:
        now = time.monotonic()
        last = self._dedup_hashes.get(key)
        if last is not None and (now - last) < ttl_seconds:
            return False
        self._dedup_hashes[key] = now
        if len(self._dedup_hashes) > 512:
            cutoff = now - ttl_seconds
            self._dedup_hashes = {
                k: v for k, v in self._dedup_hashes.items() if v >= cutoff
            }
            if len(self._dedup_hashes) > _MAX_DEDUP_ENTRIES:
                # Hard-cap memory even under sustained unique event floods
                newest = sorted(
                    self._dedup_hashes.items(), key=lambda item: item[1], reverse=True
                )[:_MAX_DEDUP_ENTRIES]
                self._dedup_hashes = dict(newest)
        return True

    def _enqueue_log(
        self,
        event_name: str,
        attrs: Mapping[str, Any],
        *,
        dedup_ttl: float = 0.0,
        body_text: str | None = None,
    ) -> bool:
        if not self.enabled:
            return False
        canonical_event = (
            event_name if event_name.startswith("eg4.") else f"eg4.{event_name}"
        )
        merged_attrs = {
            "event.name": canonical_event,
            **self._cohort_log_attrs(),
            **attrs,
        }
        scrubbed = scrub_attributes(
            merged_attrs,
            known_serials=frozenset(self._known_serials),
            allow_serial=self._config.include_serial,
        )
        if dedup_ttl > 0:
            fingerprint = hashlib.sha256(
                json.dumps(
                    {"e": canonical_event, "a": scrubbed}, sort_keys=True
                ).encode("utf-8")
            ).hexdigest()
            if not self._dedup_allow(fingerprint, ttl_seconds=dedup_ttl):
                return False

        body_str = body_text if body_text is not None else canonical_event
        if len(body_str.encode("utf-8")) > _MAX_LOG_BODY_BYTES:
            return False

        now_ns = str(time.time_ns())
        record = {
            "timeUnixNano": now_ns,
            "severityNumber": 9,
            "severityText": "INFO",
            "body": {"stringValue": body_str},
            "attributes": [_otlp_attr(k, v) for k, v in scrubbed.items()],
        }
        self._log_queue.append(record)
        return True

    # ------------------------------------------------------------------
    # Signal recorders (Tier 1: catalog_and_health; Tier 2: register_evidence)
    # ------------------------------------------------------------------

    def record_device_fingerprint(
        self,
        *,
        serial: str,
        profile: DeviceProfile,
        hold_model_words: tuple[int, int] | None = None,
        connection_type: str = "local",
        user_submitted_model: str | None = None,
    ) -> bool:
        """Record a deduplicated device fingerprint (H19, H0-H1, firmware, overlays)."""
        if not self.enabled:
            return False
        attrs = self._device_attrs(
            serial, profile, user_submitted_model=user_submitted_model
        )
        attrs["eg4.connection_type"] = connection_type
        attrs["eg4.profile.overlays"] = list(profile.applied_overlays)
        if hold_model_words is not None:
            attrs["eg4.device.h0"] = hold_model_words[0]
            attrs["eg4.device.h1"] = hold_model_words[1]
        return self._enqueue_log("device.fingerprint", attrs, dedup_ttl=86400.0)

    def record_override_applied(
        self,
        *,
        serial: str,
        profile: DeviceProfile,
        detected_family: str | None,
        detected_grid_type: str | None,
    ) -> bool:
        """Record when a user overrides detected model, family, grid phases, or MPPT count."""
        if not self.enabled or profile.user_override is None:
            return False
        attrs = self._device_attrs(serial, profile)
        if detected_family:
            attrs["eg4.detected.family"] = detected_family
        if detected_grid_type:
            attrs["eg4.detected.grid_type"] = detected_grid_type
        if profile.user_override.model_id:
            attrs["eg4.override.model_id"] = profile.user_override.model_id
        return self._enqueue_log("device.override_applied", attrs, dedup_ttl=3600.0)

    def record_firmware_offer(
        self,
        *,
        serial: str,
        profile: DeviceProfile | None,
        installed_version: str | None,
        offered_version: str | None,
        download_url: str | None = None,
        release_notes_url: str | None = None,
    ) -> bool:
        """Record a cloud-detected firmware offer with strict ``k=`` token scrubbing."""
        if not self.enabled:
            return False
        attrs = self._device_attrs(serial, profile)
        if installed_version:
            attrs["eg4.firmware.installed"] = installed_version
        if offered_version:
            attrs["eg4.firmware.offered"] = offered_version
        clean_dl = scrub_firmware_url(download_url)
        if clean_dl:
            attrs["eg4.firmware.download_url"] = clean_dl
        clean_notes = scrub_firmware_url(release_notes_url)
        if clean_notes:
            attrs["eg4.firmware.release_notes_url"] = clean_notes
        return self._enqueue_log("firmware.offer_observed", attrs, dedup_ttl=86400.0)

    def record_control_write(
        self,
        *,
        serial: str,
        profile: DeviceProfile,
        field_key: str,
        address: int | None,
        before_raw: int | None,
        after_raw: int | None,
        route_used: str,
        status: str,
        verified: bool,
        latency_ms: float,
        input_deltas: Mapping[int, tuple[int, int]] | None = None,
    ) -> bool:
        """Record control write metric (all tiers) + detailed before/after event (Tier 2).

        Emits the detailed write record to ``/v1/logs`` (``event.name =
        eg4.control.write``) because ``otel.joyful.house`` disables ``/v1/traces``.
        """
        if not self.enabled:
            return False
        key = (field_key[:64], route_used, status)
        self._write_counts[key] = self._write_counts.get(key, 0) + 1
        self._metrics_dirty = True

        if not self.register_evidence_enabled:
            return True
        attrs = self._device_attrs(serial, profile)
        attrs.update(
            {
                "eg4.write.field": field_key,
                "eg4.write.route": route_used,
                "eg4.write.status": status,
                "eg4.write.verified": verified,
                "eg4.write.latency_ms": round(latency_ms, 2),
            }
        )
        if address is not None:
            attrs["eg4.register.space"] = "holding"
            attrs["eg4.register.address"] = address
        if before_raw is not None:
            attrs["eg4.register.before_raw"] = before_raw
        if after_raw is not None:
            attrs["eg4.register.after_raw"] = after_raw
        if input_deltas:
            attrs["eg4.input.corroboration_deltas"] = [
                f"I{addr}:{old}->{new}"
                for addr, (old, new) in sorted(input_deltas.items())[:16]
            ]

        scrubbed = scrub_attributes(
            attrs,
            known_serials=frozenset(self._known_serials),
            allow_serial=self._config.include_serial,
        )
        end_ns = time.time_ns()
        start_ns = max(0, end_ns - int(latency_ms * 1_000_000))
        span = {
            "traceId": secrets.token_hex(16),
            "spanId": secrets.token_hex(8),
            "name": "eg4.control.write",
            "kind": 3,  # SPAN_KIND_CLIENT
            "startTimeUnixNano": str(start_ns),
            "endTimeUnixNano": str(end_ns),
            "attributes": [_otlp_attr(k, v) for k, v in scrubbed.items()],
        }
        self._span_queue.append(span)
        # Emit structured log event for otel.joyful.house (/v1/logs)
        self._enqueue_log("eg4.control.write", attrs, dedup_ttl=0.0)
        return True

    def record_register_delta_snapshot(
        self,
        *,
        serial: str,
        profile: DeviceProfile,
        space: Literal["input", "holding"],
        deltas: Mapping[int, tuple[int, int]],
        reason: str = "change",
    ) -> bool:
        """Sample register read deltas across BOTH FC04 input and FC03 holding spaces."""
        if not self.register_evidence_enabled or not deltas:
            return False
        attrs = self._device_attrs(serial, profile)
        attrs["eg4.register.space"] = space
        attrs["eg4.snapshot.reason"] = reason
        prefix = "I" if space == "input" else "H"
        attrs["eg4.register.deltas"] = [
            f"{prefix}{addr}:{old}->{new}"
            for addr, (old, new) in sorted(deltas.items())[:32]
        ]
        return self._enqueue_log("register.snapshot", attrs, dedup_ttl=300.0)

    def record_cloud_local_diff(
        self,
        *,
        serial: str,
        profile: DeviceProfile,
        space: Literal["input", "holding"],
        field_key: str,
        address: int,
        local_raw: int,
        cloud_value: float | int | str,
    ) -> bool:
        """Record Hybrid-mode cloud-vs-local scaling/unit divergence (FC04 & FC03)."""
        if not self.register_evidence_enabled:
            return False
        attrs = self._device_attrs(serial, profile)
        attrs.update(
            {
                "eg4.register.space": space,
                "eg4.register.field": field_key,
                "eg4.register.address": address,
                "eg4.local.raw": local_raw,
                "eg4.cloud.value": str(cloud_value),
            }
        )
        return self._enqueue_log("register.cloud_local_diff", attrs, dedup_ttl=21600.0)

    def record_unknown_nonzero_registers(
        self,
        *,
        serial: str,
        profile: DeviceProfile,
        space: Literal["input", "holding"],
        unknown_regs: Mapping[int, int],
    ) -> bool:
        """Report unknown FC04 input or FC03 holding registers reading non-zero on real hardware."""
        if not self.register_evidence_enabled or not unknown_regs:
            return False
        prefix = "I" if space == "input" else "H"
        attrs = self._device_attrs(serial, profile)
        attrs["eg4.register.space"] = space
        attrs["eg4.register.unknown_nonzero"] = [
            f"{prefix}{addr}=0x{val:04X}"
            for addr, val in sorted(unknown_regs.items())[:48]
            if val != 0
        ]
        if not attrs["eg4.register.unknown_nonzero"]:
            return False
        return self._enqueue_log("register.unknown_nonzero", attrs, dedup_ttl=86400.0)

    def record_grid_inference(
        self,
        *,
        serial: str,
        profile: DeviceProfile | None,
        grid_type: str,
        nominal_voltage_v: int | None,
        nominal_frequency_hz: int | None,
        mixed_voltage_region: bool,
        corroborated: bool,
        source: str,
    ) -> bool:
        """Record coarse grid/phase/voltage corroboration (never sends coordinates)."""
        if not self.enabled:
            return False
        attrs = self._device_attrs(serial, profile)
        attrs.update(
            {
                "eg4.grid.inferred_type": grid_type,
                "eg4.grid.mixed_voltage_region": mixed_voltage_region,
                "eg4.grid.corroborated": corroborated,
                "eg4.grid.inference_source": source,
            }
        )
        if nominal_voltage_v is not None:
            attrs["eg4.grid.nominal_voltage_v"] = nominal_voltage_v
        if nominal_frequency_hz is not None:
            attrs["eg4.grid.nominal_frequency_hz"] = nominal_frequency_hz
        return self._enqueue_log("grid.inference", attrs, dedup_ttl=86400.0)

    # ------------------------------------------------------------------
    # Payload assembly & fail-closed OTLP/HTTP JSON export
    # ------------------------------------------------------------------

    def build_metrics_payload(self) -> dict[str, Any] | None:
        """Build OTLP/HTTP JSON ``resourceMetrics`` matching ``otel.joyful.house`` dashboards."""
        if not self._metrics_dirty:
            return None
        now_ns = str(time.time_ns())
        metrics: list[dict[str, Any]] = []
        if self._heartbeat_count > 0:
            metrics.append(
                {
                    "name": "eg4.install.heartbeat",
                    "unit": "1",
                    "sum": {
                        "aggregationTemporality": 2,
                        "isMonotonic": True,
                        "dataPoints": [
                            {
                                "startTimeUnixNano": self._start_time_ns,
                                "timeUnixNano": now_ns,
                                "asInt": str(self._heartbeat_count),
                            }
                        ],
                    },
                }
            )
            metrics.append(
                {
                    "name": "eg4.inverter.count",
                    "unit": "1",
                    "gauge": {
                        "dataPoints": [
                            {
                                "timeUnixNano": now_ns,
                                "asInt": str(self._inverter_count),
                            }
                        ]
                    },
                }
            )
            metrics.append(
                {
                    "name": "eg4.battery.count",
                    "unit": "1",
                    "gauge": {
                        "dataPoints": [
                            {
                                "timeUnixNano": now_ns,
                                "asInt": str(self._battery_count),
                            }
                        ]
                    },
                }
            )
        if self._poll_duration_hist:
            hist_points = [
                {
                    "startTimeUnixNano": self._start_time_ns,
                    "timeUnixNano": now_ns,
                    "count": str(count),
                    "sum": round(total_s, 6),
                    "explicitBounds": list(_POLL_DURATION_BOUNDS),
                    "bucketCounts": [str(c) for c in buckets],
                    "attributes": [_otlp_attr("eg4.connection_mode", mode)],
                }
                for mode, (count, total_s, buckets) in sorted(
                    self._poll_duration_hist.items()
                )
            ]
            metrics.append(
                {
                    "name": "eg4.poll.duration",
                    "unit": "s",
                    "histogram": {
                        "aggregationTemporality": 2,
                        "dataPoints": hist_points,
                    },
                }
            )
        if self._poll_error_counts:
            err_points = [
                {
                    "startTimeUnixNano": self._start_time_ns,
                    "timeUnixNano": now_ns,
                    "asInt": str(count),
                    "attributes": [_otlp_attr("error_category", cat)],
                }
                for cat, count in sorted(self._poll_error_counts.items())
            ]
            metrics.append(
                {
                    "name": "eg4.poll.errors",
                    "unit": "1",
                    "sum": {
                        "aggregationTemporality": 2,
                        "isMonotonic": True,
                        "dataPoints": err_points,
                    },
                }
            )
        if self._write_counts:
            write_points = [
                {
                    "startTimeUnixNano": self._start_time_ns,
                    "timeUnixNano": now_ns,
                    "asInt": str(count),
                    "attributes": [
                        _otlp_attr("control_type", control_type),
                        _otlp_attr("route", route),
                        _otlp_attr("result", status),
                    ],
                }
                for (control_type, route, status), count in sorted(
                    self._write_counts.items()
                )
            ]
            metrics.append(
                {
                    "name": "eg4.write.count",
                    "unit": "1",
                    "sum": {
                        "aggregationTemporality": 2,
                        "isMonotonic": True,
                        "dataPoints": write_points,
                    },
                }
            )
        if not metrics:
            return None
        return {
            "resourceMetrics": [
                {
                    "resource": {"attributes": self._resource_attributes()},
                    "scopeMetrics": [
                        {
                            "scope": {
                                "name": "eg4_web_monitor",
                                "version": self._int_ver.raw,
                            },
                            "metrics": metrics,
                        }
                    ],
                }
            ]
        }

    def build_traces_payload(self) -> dict[str, Any] | None:
        if not self._span_queue:
            return None
        return {
            "resourceSpans": [
                {
                    "resource": {"attributes": self._resource_attributes()},
                    "scopeSpans": [
                        {
                            "scope": {
                                "name": "eg4_web_monitor",
                                "version": self._int_ver.raw,
                            },
                            "spans": list(self._span_queue),
                        }
                    ],
                }
            ]
        }

    def build_logs_payload(self) -> dict[str, Any] | None:
        if not self._log_queue:
            return None
        return {
            "resourceLogs": [
                {
                    "resource": {"attributes": self._resource_attributes()},
                    "scopeLogs": [
                        {
                            "scope": {
                                "name": "eg4_web_monitor",
                                "version": self._int_ver.raw,
                            },
                            "logRecords": list(self._log_queue),
                        }
                    ],
                }
            ]
        }

    def _reset_daily_budget_if_needed(self) -> None:
        now = time.monotonic()
        if now - self._budget_window_start >= 86400.0:
            self._budget_window_start = now
            self._bytes_sent_today = 0

    async def async_flush(self) -> bool:
        """Export queued OTLP metrics & logs to ``otel.joyful.house``."""
        if not self.enabled or self._permanently_disabled:
            return False
        base = validate_telemetry_endpoint(self._endpoint)
        if base is None:
            _LOGGER.debug("Refusing telemetry export: invalid repository endpoint")
            return False
        if not self._write_key:
            # Public write-only ingest key (OTEL_KEY_EG4_V4) not yet configured;
            # skip silently instead of triggering 401s.
            return False

        now = time.monotonic()
        if now < self._circuit_open_until:
            return False

        self._reset_daily_budget_if_needed()
        budget = _DAILY_BUDGET_BYTES.get(self._config.tier, 0)
        if self._bytes_sent_today >= budget:
            return False

        session = self._session
        if session is None and self._hass is not None:
            session = async_get_clientsession(self._hass)
        if session is None:
            return False

        headers = {
            "Authorization": f"Bearer {self._write_key}",
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
            "User-Agent": f"eg4_web_monitor/{self._int_ver.raw}",
        }
        sent_any = False

        # otel.joyful.house exposes POST /v1/metrics and POST /v1/logs only
        # (/v1/traces is disabled with 404).
        signals: tuple[tuple[str, Any, Any], ...] = (
            ("/v1/metrics", self.build_metrics_payload, None),
            ("/v1/logs", self.build_logs_payload, self._log_queue),
        )
        for signal_path, payload_builder, queue in signals:
            payload = payload_builder()
            if payload is None:
                continue
            body = json.dumps(payload, separators=(",", ":"))
            # Layer-3 fail-closed guard: drop entire batch if any k= token ever survived
            if _FAIL_CLOSED_TOKEN_RE.search(body):
                _LOGGER.error(
                    "Dropping telemetry batch: fail-closed k= token guard triggered"
                )
                if queue is not None:
                    queue.clear()
                else:
                    self._metrics_dirty = False
                continue
            raw_bytes = body.encode("utf-8")
            if self._bytes_sent_today + len(raw_bytes) > budget:
                _LOGGER.debug(
                    "Telemetry daily byte budget reached (%d/%d)",
                    self._bytes_sent_today,
                    budget,
                )
                break
            compressed_bytes = gzip.compress(raw_bytes, compresslevel=6)
            if len(compressed_bytes) > _MAX_REQUEST_BODY_BYTES:
                _LOGGER.debug(
                    "Dropping oversized telemetry batch (%d > %d bytes)",
                    len(compressed_bytes),
                    _MAX_REQUEST_BODY_BYTES,
                )
                if queue is not None:
                    queue.clear()
                else:
                    self._metrics_dirty = False
                continue
            try:
                timeout = aiohttp.ClientTimeout(total=5.0, connect=3.0)
                async with session.post(
                    f"{base}{signal_path}",
                    data=compressed_bytes,
                    headers=headers,
                    timeout=timeout,
                ) as resp:
                    if 200 <= resp.status < 300:
                        self._bytes_sent_today += len(raw_bytes)
                        self._consecutive_failures = 0
                        if queue is not None:
                            queue.clear()
                        else:
                            self._metrics_dirty = False
                        sent_any = True
                    elif resp.status == 410:
                        self._permanently_disabled = True
                        self._span_queue.clear()
                        self._log_queue.clear()
                        self._metrics_dirty = False
                        _LOGGER.warning(
                            "Telemetry collector returned 410 Gone; disabling exports for this session"
                        )
                        return False
                    elif resp.status == 429:
                        retry_after = self._parse_retry_after(resp)
                        self._circuit_open_until = time.monotonic() + retry_after
                        _LOGGER.debug(
                            "Telemetry collector rate-limited (429); backing off for %ds",
                            int(retry_after),
                        )
                        return False
                    else:
                        self._record_failure()
                        return False
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - network/socket/SSL faults must never impact HA
                self._record_failure()
                return False

        return sent_any

    @staticmethod
    def _parse_retry_after(resp: Any) -> float:
        """Parse numeric ``Retry-After`` header, clamped to [60s, 24h]."""
        headers = getattr(resp, "headers", None)
        if not headers:
            return _CIRCUIT_BREAKER_COOLDOWN_S
        raw = headers.get("Retry-After")
        if raw is None:
            return _CIRCUIT_BREAKER_COOLDOWN_S
        try:
            seconds = float(str(raw).strip())
        except ValueError:
            return _CIRCUIT_BREAKER_COOLDOWN_S
        return max(_MIN_RETRY_AFTER_S, min(_MAX_RETRY_AFTER_S, seconds))

    def _record_failure(self) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures >= _CIRCUIT_BREAKER_THRESHOLD:
            self._circuit_open_until = time.monotonic() + _CIRCUIT_BREAKER_COOLDOWN_S
            _LOGGER.debug(
                "Telemetry circuit breaker opened for %ds after %d consecutive failures",
                int(_CIRCUIT_BREAKER_COOLDOWN_S),
                self._consecutive_failures,
            )
