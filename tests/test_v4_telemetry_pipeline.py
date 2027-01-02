"""Tests for the v4 opt-in OpenTelemetry pipeline (OTLP/HTTP JSON, scrubbing, pre-release)."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest
from pylxpweb.schema import resolve_profile

from custom_components.eg4_web_monitor.const import (
    TELEMETRY_TIER_CATALOG_AND_HEALTH,
    TELEMETRY_TIER_OFF,
    TELEMETRY_TIER_REGISTER_EVIDENCE,
)
from custom_components.eg4_web_monitor.telemetry import (
    EG4TelemetryPipeline,
    TelemetryConfig,
    parse_version_info,
    scrub_firmware_url,
)


class TestPrereleaseAndScrubbing:
    @pytest.mark.parametrize(
        ("raw", "is_pre", "chan", "num"),
        [
            ("4.0.0-beta.3", True, "beta", 3),
            ("4.0.0-rc.1", True, "rc", 1),
            ("4.0.0-alpha.2", True, "alpha", 2),
            ("0.13.0b4", True, "beta", 4),
            ("0.13.0rc2", True, "rc", 2),
            ("4.0.0", False, "stable", None),
            ("0.12.1", False, "stable", None),
        ],
    )
    def test_parse_version_info(
        self, raw: str, is_pre: bool, chan: str, num: int | None
    ) -> None:
        info = parse_version_info(raw)
        assert info.is_prerelease is is_pre
        assert info.prerelease_channel == chan
        assert info.prerelease_number == num

    def test_scrub_firmware_url_strips_k_token(self) -> None:
        raw = (
            "https://us.luxpowertek.com/WManage/api/remoteUpdate/download"
            "?file=FAAB-2727.bin&k=SECRET_ENCRYPTED_JWT_TOKEN_12345&version=2727"
        )
        scrubbed = scrub_firmware_url(raw)
        assert scrubbed is not None
        assert "k=" not in scrubbed
        assert "SECRET_ENCRYPTED_JWT_TOKEN_12345" not in scrubbed
        assert "file=FAAB-2727.bin" in scrubbed
        assert "version=2727" in scrubbed


class TestTelemetryPipelineBehavior:
    def test_default_off_records_and_exports_nothing(self) -> None:
        pipe = EG4TelemetryPipeline(None, TelemetryConfig(tier=TELEMETRY_TIER_OFF))
        profile = resolve_profile(type_code=2092, firmware_version="FAAB-2727")
        assert pipe.enabled is False
        assert (
            pipe.record_device_fingerprint(serial="SN12345678", profile=profile)
            is False
        )
        assert pipe.queued_log_count == 0
        assert pipe.queued_span_count == 0

    def test_emits_prerelease_mid_kind_and_both_register_spaces(self) -> None:
        pipe = EG4TelemetryPipeline(
            None,
            TelemetryConfig(
                tier=TELEMETRY_TIER_REGISTER_EVIDENCE,
                integration_version="4.0.0-rc.2",
                library_version="0.13.0b1",
                include_model=True,
                include_serial=False,
            ),
        )
        mid = resolve_profile(type_code=50, firmware_version="IAAB-1600")
        inv = resolve_profile(type_code=2092, firmware_version="FAAB-2727")

        assert pipe.record_device_fingerprint(serial="GB12345678", profile=mid) is True
        assert (
            pipe.record_firmware_offer(
                serial="SN12345678",
                profile=inv,
                installed_version="FAAB-2525",
                offered_version="FAAB-2727",
                download_url="https://example.test/fw?k=TOPSECRET&id=252",
            )
            is True
        )
        assert (
            pipe.record_register_delta_snapshot(
                serial="SN12345678",
                profile=inv,
                space="input",
                deltas={7: (1000, 1250), 17: (500, 450)},
            )
            is True
        )
        assert (
            pipe.record_register_delta_snapshot(
                serial="SN12345678",
                profile=inv,
                space="holding",
                deltas={101: (80, 100)},
            )
            is True
        )
        assert (
            pipe.record_cloud_local_diff(
                serial="SN12345678",
                profile=inv,
                space="input",
                field_key="pv1_power",
                address=7,
                local_raw=1250,
                cloud_value=1250,
            )
            is True
        )
        assert (
            pipe.record_unknown_nonzero_registers(
                serial="SN12345678",
                profile=inv,
                space="input",
                unknown_regs={193: 0x0042, 194: 0},
            )
            is True
        )

        logs_payload = pipe.build_logs_payload()
        assert logs_payload is not None
        raw_json = json.dumps(logs_payload)
        # Pre-release metadata for BOTH integration and library present
        assert '"4.0.0-rc.2"' in raw_json
        assert '"0.13.0b1"' in raw_json
        assert '"rc"' in raw_json
        assert '"beta"' in raw_json
        # Brand-agnostic MID kind
        assert '"mid"' in raw_json
        # Strict privacy: serials & k= token NEVER appear
        assert "SN12345678" not in raw_json
        assert "GB12345678" not in raw_json
        assert "TOPSECRET" not in raw_json
        assert "k=" not in raw_json

    @pytest.mark.asyncio
    async def test_flush_posts_otlp_and_circuit_breaker_opens(self) -> None:
        endpoint = "https://otel.example.test"
        inv = resolve_profile(type_code=2092, firmware_version="FAAB-2727")

        def _fake_session(status_code: int) -> tuple[Any, list[str]]:
            calls: list[str] = []

            class _Resp:
                status = status_code

                async def __aenter__(self) -> _Resp:
                    return self

                async def __aexit__(self, *args: object) -> None:
                    return None

            session = MagicMock()

            def _post(url: str, **kwargs: Any) -> _Resp:
                calls.append(url)
                return _Resp()

            session.post.side_effect = _post
            return session, calls

        ok_session, ok_calls = _fake_session(200)
        pipe = EG4TelemetryPipeline(
            None,
            TelemetryConfig(
                tier=TELEMETRY_TIER_CATALOG_AND_HEALTH,
                endpoint=endpoint,
            ),
            session=ok_session,
        )
        pipe.record_device_fingerprint(serial="SN12345678", profile=inv)
        assert await pipe.async_flush() is True
        assert pipe.queued_log_count == 0
        assert ok_calls == [f"{endpoint}/v1/logs"]

        # 3 failures open circuit breaker
        fail_session, fail_calls = _fake_session(500)
        pipe2 = EG4TelemetryPipeline(
            None,
            TelemetryConfig(
                tier=TELEMETRY_TIER_CATALOG_AND_HEALTH,
                endpoint=endpoint,
            ),
            session=fail_session,
        )
        pipe2.record_device_fingerprint(serial="SN12345678", profile=inv)
        assert await pipe2.async_flush() is False
        assert await pipe2.async_flush() is False
        assert await pipe2.async_flush() is False
        assert len(fail_calls) == 3
        # 4th attempt short-circuits without hitting network
        assert await pipe2.async_flush() is False
        assert len(fail_calls) == 3

    def test_coordinator_post_refresh_records_signals_and_scrubs_secrets(
        self, hass
    ) -> None:
        from pytest_homeassistant.common import MockConfigEntry

        from custom_components.eg4_web_monitor.const import (
            CONF_CONNECTION_TYPE,
            CONF_DEVICE_OVERRIDES,
            CONF_LOCAL_TRANSPORTS,
            CONF_TELEMETRY_TIER,
            CONNECTION_TYPE_LOCAL,
            DOMAIN,
        )
        from custom_components.eg4_web_monitor.coordinator import (
            EG4DataUpdateCoordinator,
        )

        hass.config.country = "BR"
        hass.config.time_zone = "America/Sao_Paulo"
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=3,
            minor_version=2,
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [],
            },
            options={
                CONF_TELEMETRY_TIER: TELEMETRY_TIER_CATALOG_AND_HEALTH,
                CONF_DEVICE_OVERRIDES: {
                    "SN88888888": {"model_id": "eg4_18kpv", "grid_type": "single_phase"}
                },
            },
        )
        entry.add_to_hass(hass)
        co = EG4DataUpdateCoordinator(hass, entry)
        co.data = {
            "devices": {
                "SN88888888": {
                    "type": "inverter",
                    "model": "EG4 18kPV",
                    "firmware_version": "FAAB-2525",
                    "features": {
                        "device_type_code": 2092,
                        "inverter_family": "EG4_HYBRID",
                        "grid_type": "split_phase",
                    },
                    "firmware_update_info": {
                        "latest_version": "FAAB-2727",
                        "download_url": "https://portal.test/fw?k=LEAKED_JWT&id=252",
                        "release_url": "https://res.solarcloudsystem.com:8443/",
                    },
                }
            },
            "parameters": {"SN88888888": {"HOLD_MODEL": 0x00011AA6}},
        }
        # Disable background flush task spawn during synchronous unit test
        co._last_v4_telemetry_flush = 1e18
        co.catalog_service._last_refresh_attempt = None
        co.catalog_service._allow_remote_refresh = False

        co._run_v4_post_refresh(co.data)
        # Fingerprint + override + grid inference + firmware offer = 4 log events
        assert co.telemetry.queued_log_count == 4
        raw_json = json.dumps(co.telemetry.build_logs_payload())
        assert "SN88888888" not in raw_json
        assert "LEAKED_JWT" not in raw_json
        assert "k=" not in raw_json
        assert "FAAB-2727" in raw_json
        assert "grid.inference" in raw_json
