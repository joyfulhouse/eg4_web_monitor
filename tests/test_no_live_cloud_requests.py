"""No test may attempt a live EG4 cloud request — and now it is enforced.

Before enforcement this file's opening claim was aspirational: 33 tests
attempted a request on every run and were merely refused, which the call sites'
broad ``except Exception`` swallowed. ``refuse_real_cloud_requests`` now records
attempts and raises at teardown, so the sentence above is a checked property
rather than an intention. Its exact scope, including the xfail hole, is
documented on that fixture.

Why it mattered: the coordinator builds a REAL ``LuxpowerClient`` for
http/hybrid entries, so a test driving any cloud-touching path reaches
pylxpweb's request layer. The injected aiohttp session belongs to a different
event loop than the test's, every attempt fails, and pylxpweb retries with
exponential backoff — spending wall clock (1+2+4+8+16s) until the caller's
``wait_for`` cancels it. One test cost 55s at ~1% CPU, the full suite 25
minutes, and a release CI run wedged past its job timeout twice. Closing this
at the request boundary is what removes the cost: the backoff sleeps happen
whether or not a socket ever connects, so blocking sockets would not have
helped.

These tests keep both seams closed and were verified to FAIL with the patches
lifted. A wall-clock assertion was deliberately NOT added alongside them: an
unreachable host resolves fast enough on a developer machine that the timing
never trips, so such a test would pass whether or not the guard existed and
would only look like protection.
"""

import inspect
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from pylxpweb.client import LuxpowerClient

from .conftest import (
    PRODUCTION_GET_SESSION_SIGNATURE,
    PRODUCTION_REQUEST_SIGNATURE,
    CloudRequestInTest,
    LoopbackCloudClient,
    recorded_cloud_attempts,
)


def _client() -> LuxpowerClient:
    return LuxpowerClient("user", "password", base_url="https://example.invalid")


def _binding_shape(sig: inspect.Signature) -> list[tuple[str, Any, Any]]:
    """Name, kind and default — what argument binding actually uses.

    Annotations are excluded on purpose: pylxpweb uses postponed evaluation, so
    its annotations are strings while the stand-ins' are objects. Comparing
    those would fail on a cosmetic difference and say nothing about which calls
    bind.
    """
    return [(p.name, p.kind, p.default) for p in sig.parameters.values()]


@pytest.mark.allow_real_cloud_request_path
async def test_request_path_is_refused():
    """The common seam: everything routed through ``_request``."""
    with pytest.raises(CloudRequestInTest, match="real EG4 cloud request path"):
        await _client()._request("POST", "/WManage/api/inverter/getInverterRuntime")


@pytest.mark.allow_real_cloud_request_path
async def test_session_accessor_is_refused():
    """The second seam, and the reason ``_request`` alone is not enough.

    ``endpoints/plants.py`` and ``endpoints/export.py`` take the session from
    ``client._get_session()`` and call ``session.post``/``session.get``
    directly, bypassing ``_request`` entirely. Guarding only ``_request`` would
    leave those free to reach the network.
    """
    with pytest.raises(CloudRequestInTest, match="real EG4 cloud request path"):
        await _client()._get_session()


@pytest.mark.allow_real_cloud_request_path
def test_refusal_matches_production_request_signature():
    """The stand-in must mirror the real ``_request`` signature exactly.

    ``create_autospec(LuxpowerClient)`` derives its spec from whatever is
    patched onto the class, so a stand-in whose signature drifts from
    production silently changes what every autospec-based test accepts.

    Comparing against the signature captured BEFORE patching is what makes
    this a real check: asserting only that some call raises ``TypeError``
    would still pass for a stand-in missing a keyword-only parameter. And
    drift is not hypothetical in one direction — the pylxpweb pin is
    unbounded, so an added parameter that production starts passing would
    make argument binding raise before the attempt is ever recorded, and the
    broad production ``except`` would swallow it.
    """

    assert _binding_shape(inspect.signature(LuxpowerClient._request)) == _binding_shape(
        PRODUCTION_REQUEST_SIGNATURE
    ), (
        "the refusal stand-in no longer mirrors LuxpowerClient._request; "
        "update it to the current production signature"
    )


@pytest.mark.allow_real_cloud_request_path
def test_refusal_matches_production_get_session_shape():
    """The second seam needs the same drift check as the first.

    ``_get_session`` had no signature or coroutine check at all, so a
    stand-in that drifted from production — or stopped being a coroutine —
    would go unnoticed while every autospec-derived double inherited the
    wrong shape.
    """
    assert _binding_shape(inspect.signature(LuxpowerClient._get_session)) == (
        _binding_shape(PRODUCTION_GET_SESSION_SIGNATURE)
    )


@pytest.mark.allow_real_cloud_request_path
def test_refusals_are_still_coroutine_functions():
    """Parameter shape alone would miss an async/sync flip.

    ``create_autospec`` decides between ``AsyncMock`` and ``MagicMock`` from
    this property, so a stand-in that stopped being a coroutine function would
    silently change what every autospec-based double returns, without altering
    a single parameter.
    """
    assert inspect.iscoroutinefunction(LuxpowerClient._request)
    assert inspect.iscoroutinefunction(LuxpowerClient._get_session)


@pytest.fixture
async def two_servers(socket_enabled):
    """A loopback client's own server, and another one on the same address."""
    seen: list[str] = []
    servers = []
    for name in ("own", "other"):

        async def handle(request: web.Request, name: str = name) -> web.Response:
            seen.append(name)
            return web.Response(text=name)

        app = web.Application()
        app.router.add_route("*", "/{path:.*}", handle)
        server = TestServer(app)
        await server.start_server()
        servers.append(server)
    own, other = servers
    client = LoopbackCloudClient(str(own.make_url("")))
    yield client, own, other, seen
    await client.close()
    await own.close()
    await other.close()


@pytest.mark.allow_real_cloud_request_path
async def test_loopback_client_reaches_only_its_own_server(two_servers, dns_lookups):
    """Calls made directly on the session, as plants.py and export.py do.

    The other server shares the address, so the port has to match too. A proxy
    would be the host that is really contacted. The own server is called first
    and last, so a pooled connection and an earlier refusal change nothing.
    """
    client, own, other, seen = two_servers
    session = await client._get_session()
    own_url = own.make_url("/")
    other_url = other.make_url("/")

    async with session.get(own_url) as response:
        assert await response.text() == "own"
    for url, proxy in (
        ("http://example.invalid/", None),
        (f"http://localhost:{own.port}/", None),
        (other_url, None),
        (own_url, other_url),
    ):
        with pytest.raises(CloudRequestInTest, match="real EG4 cloud request path"):
            async with session.get(url, proxy=proxy):
                pass
    async with session.get(own_url) as response:
        assert await response.text() == "own"

    assert seen == ["own", "own"]
    assert dns_lookups == []
    assert recorded_cloud_attempts() == [
        "connect http://example.invalid",
        f"connect http://localhost:{own.port}",
        f"connect http://127.0.0.1:{other.port}",
        f"connect http://127.0.0.1:{own.port} through a proxy",
    ]


@pytest.mark.allow_real_cloud_request_path
async def test_loopback_client_refuses_a_replaced_session():
    """A session without the limit is recorded and refused, not used."""
    client = LoopbackCloudClient("http://127.0.0.1:1")
    async with aiohttp.ClientSession() as session:
        client._session = session
        with pytest.raises(CloudRequestInTest):
            await client._get_session()
        client._session = None

    assert recorded_cloud_attempts() == ["_get_session"]


@pytest.mark.allow_real_cloud_request_path
def test_loopback_client_refuses_another_base_url():
    with pytest.raises(CloudRequestInTest):
        LoopbackCloudClient("https://example.invalid")

    assert recorded_cloud_attempts() == ["client for https://example.invalid"]
