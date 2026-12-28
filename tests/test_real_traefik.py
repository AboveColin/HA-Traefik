"""Home Assistant against a real Traefik, from the setup form to the entities.

These run when the environment has TRAEFIK_BINARY, the path of the program.
Continuous integration takes it from the official image.
"""

from __future__ import annotations

import asyncio
import os
import socket
from collections.abc import AsyncIterator
from pathlib import Path

import aiohttp
import pytest

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.traefik.const import CONF_METRICS_URL, CONF_VERIFY_SSL, DOMAIN

BINARY = os.environ.get("TRAEFIK_BINARY")
pytestmark = pytest.mark.skipif(not BINARY, reason="TRAEFIK_BINARY is not set")

PASSWORD = "wachtw\u00f6\u00f6rd \u20ac"
ROUTES = """
http:
  routers:
    api:
      rule: PathPrefix(`/api`)
      service: api@internal
      middlewares: [login]
    shop:
      rule: Host(`shop.example`)
      service: shop
    broken:
      rule: Host(`broken.example`)
      service: there-is-no-such-service
  middlewares:
    login:
      basicAuth:
        users: ["zoe:$2y$05$AJx5CAgSF/tFZXKF9KgKpuI6tVmJoOIBMjj5r.uCQ381P7OXSTxqC"]  # htpasswd -nbB zoe, with the password above
  services:
    shop:
      loadBalancer:
        servers:
          - url: http://127.0.0.1:9
"""


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def _is_ready(url: str) -> bool:
    try:
        async with aiohttp.ClientSession() as session, session.get(f"{url}/api/version") as response:
            return response.status == 401  # before the routes are there it is 404
    except aiohttp.ClientError:
        return False


@pytest.fixture
async def addresses(socket_enabled: None, tmp_path: Path) -> AsyncIterator[dict[str, str]]:
    """Return the settings for the form, of a Traefik that runs."""
    routes = tmp_path / "routes.yml"
    routes.write_text(ROUTES, encoding="utf-8")
    web, metrics = _free_port(), _free_port()
    process = await asyncio.create_subprocess_exec(
        str(BINARY),
        "--api=true",
        f"--entryPoints.web.address=127.0.0.1:{web}",
        f"--entryPoints.metrics.address=127.0.0.1:{metrics}",
        "--metrics.prometheus=true",
        "--metrics.prometheus.entryPoint=metrics",
        f"--providers.file.filename={routes}",
        "--global.checkNewVersion=false",
        "--global.sendAnonymousUsage=false",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    settings = {CONF_URL: f"http://127.0.0.1:{web}", CONF_METRICS_URL: f"http://127.0.0.1:{metrics}"}
    try:
        async with asyncio.timeout(20):
            while not await _is_ready(settings[CONF_URL]):
                assert process.returncode is None, "Traefik stopped"
                await asyncio.sleep(0.1)
        yield settings
    finally:
        if process.returncode is None:
            process.terminate()
        await process.wait()


async def test_from_the_form_to_the_entities(hass: HomeAssistant, addresses: dict[str, str]) -> None:
    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    login = {**addresses, CONF_USERNAME: "zoe", CONF_VERIFY_SSL: True}

    refused = await hass.config_entries.flow.async_configure(form["flow_id"], {**login, CONF_PASSWORD: "wrong"})
    assert refused["errors"] == {"base": "invalid_auth"}

    added = await hass.config_entries.flow.async_configure(form["flow_id"], {**login, CONF_PASSWORD: PASSWORD})
    await hass.async_block_till_done()
    assert added["type"] is FlowResultType.CREATE_ENTRY
    entry = added["result"]
    assert entry.state is ConfigEntryState.LOADED

    states = {state.entity_id: state.state for state in hass.states.async_all()}
    assert states["sensor.127_0_0_1_http_routers"] == "4"
    assert states["sensor.127_0_0_1_http_router_errors"] == "1"
    assert states["binary_sensor.127_0_0_1_configuration_problem"] == "on"
    assert states["sensor.shop_example_status"] == "enabled"
    assert states["binary_sensor.shop_example_problem"] == "off"
    assert states["binary_sensor.broken_example_problem"] == "on"

    assert await hass.config_entries.async_unload(entry.entry_id)
