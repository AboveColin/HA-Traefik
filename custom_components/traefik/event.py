"""An event for each route that appears, disappears, fails or recovers."""

from __future__ import annotations

from traefik import Router

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import TraefikConfigEntry, TraefikCoordinator
from .entity import TraefikEntity
from .route_changes import EVENT_TYPES, RouteChanges


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TraefikConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the event entity from a config entry."""
    async_add_entities([TraefikRouteEvent(entry.runtime_data)])


class TraefikRouteEvent(TraefikEntity, EventEntity):
    """Fires once for every change to a route."""

    _attr_translation_key = "route"
    _attr_event_types = list(EVENT_TYPES)

    def __init__(self, coordinator: TraefikCoordinator) -> None:
        """Set up the event entity."""
        super().__init__(coordinator, "route")
        self._route_changes = RouteChanges(self._routers())

    def _routers(self) -> dict[str, Router]:
        return self.coordinator.data.routers if self.coordinator.data else {}

    @callback
    def _handle_coordinator_update(self) -> None:
        """Fire an event for each change since the previous poll."""
        if self.coordinator.last_update_success:
            for change in self._route_changes.update(self._routers()):
                self._trigger_event(
                    change.event_type,
                    {
                        "route": change.router.name,
                        "hostnames": list(change.router.hostnames),
                        "status": change.router.status,
                    },
                )
                self.async_write_ha_state()
        super()._handle_coordinator_update()
