"""Events for routes that appear, disappear, fail or recover."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock

from pytest_homeassistant_custom_component.common import MockConfigEntry
from traefik import Router
from traefik.exceptions import TraefikConnectionError

from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from custom_components.traefik.const import DOMAIN


async def _events_after_polls(
    hass: HomeAssistant, entry: MockConfigEntry, client: AsyncMock, polls: list
) -> list[tuple[str, str]]:
    """Poll once per item and return the (type, route) of every event."""
    entity_id = er.async_get(hass).async_get_entity_id("event", DOMAIN, f"{entry.entry_id}_route")
    seen: list[tuple[str, str]] = []

    @callback
    def record(event: Event) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        if event.data["entity_id"] != entity_id or new.state == "unavailable":
            return
        if (old.state, old.attributes) != (new.state, new.attributes) and "route" in new.attributes:
            if old.state != "unavailable":
                seen.append((new.attributes["event_type"], new.attributes["route"]))

    hass.bus.async_listen("state_changed", record)
    for routers in polls:
        client.list_routers.side_effect = routers if isinstance(routers, Exception) else None
        client.list_routers.return_value = routers
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    return seen


async def test_a_route_that_fails_and_recovers(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_client: AsyncMock, router: Router
) -> None:
    broken = replace(router, status="disabled")
    assert await _events_after_polls(
        hass, setup_integration, mock_client, [[router], [broken], [broken], [router]]
    ) == [("route_error", router.name), ("route_recovered", router.name)]


async def test_a_route_is_removed_after_two_polls_and_can_come_back(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_client: AsyncMock, router: Router
) -> None:
    assert await _events_after_polls(
        hass, setup_integration, mock_client, [[], [], [], [router]]
    ) == [("route_removed", router.name), ("route_added", router.name)]


async def test_a_restart_of_traefik_is_not_a_removal(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_client: AsyncMock, router: Router
) -> None:
    down = TraefikConnectionError("down")
    assert await _events_after_polls(
        hass, setup_integration, mock_client, [down, [], [router], [], [router]]
    ) == []


async def test_two_changes_in_one_poll_are_two_events(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_client: AsyncMock, router: Router
) -> None:
    first, second = replace(router, name="a@file"), replace(router, name="b@file", status="disabled")
    assert await _events_after_polls(
        hass, setup_integration, mock_client, [[router, first, second]]
    ) == [("route_added", "a@file"), ("route_added", "b@file"), ("route_error", "b@file")]
