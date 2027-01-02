"""Tests for the v4 opt-in OpenTelemetry pipeline (OTLP/HTTP JSON, scrubbing, pre-release)."""

from __future__ import annotations

import gzip
import json
from typing import Any
from unittest.mock import MagicMock

import pytest
from pylxpweb.schema import resolve_profile

from custom_components.eg4_web_monitor.const import (
    REPOSITORY_TELEMETRY_ENDPOINT,
    REPOSITORY_TELEMETRY_WRITE_KEY,
    TELEMETRY_TIER_CATALOG_AND_HEALTH,
    TELEMETRY_TIER_OFF,
    TELEMETRY_TIER_REGISTER_EVIDENCE,
)
from custom_components.eg4_web_monitor.telemetry import (
    EG4TelemetryPipeline,
    TelemetryConfig,
    parse_version_info,
    sanitize_register_bank,
    scrub_firmware_url,
    validate_telemetry_endpoint,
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
        endpoint = REPOSITORY_TELEMETRY_ENDPOINT.rstrip("/")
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
            TelemetryConfig(tier=TELEMETRY_TIER_CATALOG_AND_HEALTH),
            session=ok_session,
            write_key="test-public-write-key",
        )
        pipe.record_device_fingerprint(serial="SN12345678", profile=inv)
        assert await pipe.async_flush() is True
        assert pipe.queued_log_count == 0
        assert ok_calls == [f"{endpoint}/v1/logs"]

        # 3 failures open circuit breaker
        fail_session, fail_calls = _fake_session(500)
        pipe2 = EG4TelemetryPipeline(
            None,
            TelemetryConfig(tier=TELEMETRY_TIER_CATALOG_AND_HEALTH),
            session=fail_session,
            write_key="test-public-write-key",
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
        # Fingerprint + override + grid inference + firmware offer + setup = 5 log events
        assert co.telemetry.queued_log_count == 5
        raw_json = json.dumps(co.telemetry.build_logs_payload())
        assert "SN88888888" not in raw_json
        assert "LEAKED_JWT" not in raw_json
        assert "k=" not in raw_json
        assert "FAAB-2727" in raw_json
        assert "grid.inference" in raw_json

    def test_validate_telemetry_endpoint_and_dedup_hard_cap(self) -> None:
        # Repository endpoint points at otel.joyful.house and has embedded write-only key
        assert REPOSITORY_TELEMETRY_ENDPOINT == "https://otel.joyful.house"
        assert REPOSITORY_TELEMETRY_WRITE_KEY.startswith("jh_eg4_v4_")
        assert (
            validate_telemetry_endpoint(REPOSITORY_TELEMETRY_ENDPOINT)
            == "https://otel.joyful.house"
        )
        assert validate_telemetry_endpoint("http://otel.joyful.house") is None
        assert validate_telemetry_endpoint("http://127.0.0.1:4318") is None
        assert (
            validate_telemetry_endpoint("https://user:pass@otel.joyful.house") is None
        )
        assert validate_telemetry_endpoint("ftp://otel.joyful.house") is None

        # Default config is ON (catalog_and_health) and has no user-editable endpoint
        default_cfg = TelemetryConfig()
        assert default_cfg.tier == TELEMETRY_TIER_CATALOG_AND_HEALTH
        assert not hasattr(default_cfg, "endpoint")

        # Verify _dedup_hashes stays bounded at <= 2048 under unique flood
        pipe = EG4TelemetryPipeline(
            None, TelemetryConfig(tier=TELEMETRY_TIER_CATALOG_AND_HEALTH)
        )
        for idx in range(2500):
            pipe._dedup_allow(f"unique-{idx}", ttl_seconds=3600.0)
        assert len(pipe._dedup_hashes) <= 2048

    @pytest.mark.asyncio
    async def test_flush_gzip_429_retry_after_410_gone_and_repo_endpoint_pinned(
        self,
    ) -> None:
        inv = resolve_profile(type_code=2092, firmware_version="FAAB-2727")
        captured: list[dict[str, Any]] = []

        def _make_session(
            status_code: int, headers: dict[str, str] | None = None
        ) -> Any:
            class _Resp:
                status = status_code

                def __init__(self) -> None:
                    self.headers = headers or {}

                async def __aenter__(self) -> _Resp:
                    return self

                async def __aexit__(self, *args: object) -> None:
                    return None

            session = MagicMock()

            def _post(url: str, **kwargs: Any) -> _Resp:
                captured.append({"url": url, **kwargs})
                return _Resp()

            session.post.side_effect = _post
            return session

        # 1. Empty write key safely no-ops without sending unauthenticated 401 traffic
        noop_session = _make_session(200)
        pipe_nokey = EG4TelemetryPipeline(
            None,
            TelemetryConfig(tier=TELEMETRY_TIER_CATALOG_AND_HEALTH),
            session=noop_session,
            write_key="",
        )
        pipe_nokey.record_device_fingerprint(serial="SN12345678", profile=inv)
        assert await pipe_nokey.async_flush() is False
        assert len(captured) == 0

        # 2. Sends gzip-compressed metrics & logs with Bearer auth and User-Agent
        ok_session = _make_session(200)
        pipe_ok = EG4TelemetryPipeline(
            None,
            TelemetryConfig(
                tier=TELEMETRY_TIER_REGISTER_EVIDENCE,
                integration_version="4.0.0-beta.1",
                ha_version="2026.12.3",
            ),
            session=ok_session,
            write_key="test-eg4-v4-key",
        )
        pipe_ok.record_install_heartbeat(
            connection_mode="hybrid",
            transport="modbus_tcp",
            inverter_count=2,
            battery_count=6,
            has_gridboss=True,
            inverter_model="18kPV",
            device_type_code=2092,
            firmware_family="FAAB",
            firmware_version="FAAB-2727",
        )
        pipe_ok.record_control_write(
            serial="SN12345678",
            profile=inv,
            field_key="ac_charge_soc_limit",
            address=67,
            before_raw=80,
            after_raw=90,
            route_used="local",
            status="ok",
            verified=True,
            latency_ms=42.5,
        )
        pipe_ok.record_poll_duration(0.32, connection_mode="hybrid")
        pipe_ok.record_poll_error("timeout")
        pipe_ok.record_register_snapshot(
            device_slot=0,
            profile=inv,
            input_registers={0: 16, 1: 5120, 115: 0x3132, 116: 0x3334, 119: 0x3930},
            holding_registers={
                0: 1,
                2: 0x3132,
                3: 0x3334,
                6: 0x3930,
                21: 44,
                115: 0x4142,
                233: 2,
            },
            snapshot_reason="startup",
        )
        assert await pipe_ok.async_flush() is True
        # Posts ONLY /v1/metrics and /v1/logs — NEVER /v1/traces (404 on otel.joyful.house)
        urls = [c["url"] for c in captured]
        assert urls == [
            f"{REPOSITORY_TELEMETRY_ENDPOINT}/v1/metrics",
            f"{REPOSITORY_TELEMETRY_ENDPOINT}/v1/logs",
        ]
        for req in captured:
            assert req["headers"]["Authorization"] == "Bearer test-eg4-v4-key"
            assert req["headers"]["User-Agent"] == "eg4_web_monitor/4.0.0-beta.1"
            assert req["headers"]["Content-Encoding"] == "gzip"

        metrics_body = json.loads(gzip.decompress(captured[0]["data"]).decode("utf-8"))
        metric_names = [
            m["name"]
            for m in metrics_body["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]
        ]
        assert metric_names == [
            "eg4.install.heartbeat",
            "eg4.inverter.count",
            "eg4.battery.count",
            "eg4.poll.duration",
            "eg4.poll.errors",
            "eg4.write.count",
        ]
        res_keys = {
            a["key"]
            for a in metrics_body["resourceMetrics"][0]["resource"]["attributes"]
        }
        assert {
            "service.name",
            "service.version",
            "service.namespace",
            "deployment.environment.name",
            "ha.version",
            "eg4.install_id",
            "eg4.connection_mode",
            "eg4.transport",
            "eg4.has_gridboss",
            "eg4.major_version",
            "eg4.inverter_model",
        }.issubset(res_keys)

        logs_body = json.loads(gzip.decompress(captured[1]["data"]).decode("utf-8"))
        assert "resourceLogs" in logs_body
        log_records = logs_body["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
        snap_rec = next(
            r
            for r in log_records
            if any(
                a["key"] == "event.name"
                and a["value"].get("stringValue") == "eg4.register_snapshot"
                for a in r["attributes"]
            )
        )
        snap_body = json.loads(snap_rec["body"]["stringValue"])
        assert snap_body["schema_version"] == 1
        assert snap_body["snapshot_reason"] == "startup"
        assert snap_body["device_slot"] == 0
        # Mandatory client-side serial offset masking verified
        assert "2" not in snap_body["banks"]["holding"]
        assert "3" not in snap_body["banks"]["holding"]
        assert "6" not in snap_body["banks"]["holding"]
        assert "115" not in snap_body["banks"]["holding"]
        assert "115" not in snap_body["banks"]["input"]
        assert "119" not in snap_body["banks"]["input"]
        assert snap_body["banks"]["holding"]["21"] == 44
        assert snap_body["banks"]["input"]["1"] == 5120
        assert [2, 6] in snap_body["redacted_ranges"]["holding"]
        assert [115, 119] in snap_body["redacted_ranges"]["input"]

        safe_h, red_h = sanitize_register_bank({0: 1, 2: 99, 6: 88, 21: 44}, "holding")
        assert safe_h == {"0": 1, "21": 44}
        assert [2, 6] in red_h

        # 3. 429 honors Retry-After and opens backoff window
        rate_session = _make_session(429, headers={"Retry-After": "120"})
        pipe_429 = EG4TelemetryPipeline(
            None,
            TelemetryConfig(tier=TELEMETRY_TIER_CATALOG_AND_HEALTH),
            session=rate_session,
            write_key="test-eg4-v4-key",
        )
        pipe_429.record_device_fingerprint(serial="SN12345678", profile=inv)
        assert await pipe_429.async_flush() is False
        assert pipe_429._circuit_open_until > 0

        # 4. 410 Gone permanently disables session exports & clears queues
        gone_session = _make_session(410)
        pipe_410 = EG4TelemetryPipeline(
            None,
            TelemetryConfig(tier=TELEMETRY_TIER_CATALOG_AND_HEALTH),
            session=gone_session,
            write_key="test-eg4-v4-key",
        )
        pipe_410.record_device_fingerprint(serial="SN12345678", profile=inv)
        assert await pipe_410.async_flush() is False
        assert pipe_410._permanently_disabled is True
        assert pipe_410.queued_log_count == 0
        pipe_410.record_device_fingerprint(serial="SN99999999", profile=inv)
        assert await pipe_410.async_flush() is False
