"""Shared entity bases and the ``DeviceInfo`` both platforms use."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from inspect import signature
from typing import Any

from traefik import Router
from yarl import URL

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo, DeviceRegistry
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import TraefikCoordinator


def instance_device_fields(coordinator: TraefikCoordinator) -> dict[str, Any]:
    """Return the fields of the device describing the instance as a whole."""
    url = coordinator.config_entry.data.get("url", "")
    return {
        "identifiers": {(DOMAIN, coordinator.config_entry.entry_id)},
        "entry_type": DeviceEntryType.SERVICE,
        "manufacturer": MANUFACTURER,
        "model": "Traefik Proxy",
        "name": URL(url).host or DOMAIN,
        "configuration_url": url or None,
        "sw_version": coordinator.data.server.version if coordinator.data else None,
    }


def via_device_fields(domain: str, identifier: str, device_id: str) -> dict[str, Any]:
    """Return the device info field that links a device to its parent.

    Home Assistant 2027.8 removes ``via_device``. Older versions, which this
    integration still supports, do not accept ``via_device_id``.
    """
    if "via_device_id" in signature(DeviceRegistry.async_get_or_create).parameters:
        return {"via_device_id": device_id}
    return {"via_device": (domain, identifier)}


class TraefikEntity(CoordinatorEntity[TraefikCoordinator]):
    """Base for entities describing the instance as a whole."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: TraefikCoordinator, key: str) -> None:
        """Set up the entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(**instance_device_fields(coordinator))


def router_display_name(router: Router | None, name: str) -> str:
    """Include the path for simple Host && Path or PathPrefix rules."""
    if not router or not router.hostnames:
        return name

    hostname = router.hostnames[0]
    parts = [part.strip() for part in router.rule.split("&&")]
    if len(parts) != 2:
        return hostname

    host, path = sorted(parts)  # Host sorts before Path and PathPrefix.
    host_pattern = r'Host\(\s*([`"])' + re.escape(hostname) + r'\1\s*\)'
    if not re.fullmatch(host_pattern, host):
        return hostname
    match = re.fullmatch(
        r'Path(?:Prefix)?\(\s*([`"])(/[A-Za-z0-9._~/-]*)\1\s*\)', path
    )
    if match and match[2] != "/":
        return hostname + match[2]
    return hostname


def router_device_info(coordinator: TraefikCoordinator, name: str) -> DeviceInfo:
    """Return the device describing one router."""
    router = coordinator.data.routers.get(name) if coordinator.data else None
    hostnames = router.hostnames if router else ()
    configuration_url = None
    if hostnames:
        configuration_url = f"{'https' if router and router.tls else 'http'}://{hostnames[0]}"

    return DeviceInfo(
        identifiers={(DOMAIN, f"{coordinator.config_entry.entry_id}_{name}")},
        entry_type=DeviceEntryType.SERVICE,
        manufacturer=MANUFACTURER,
        model="Route",
        name=router_display_name(router, name),
        configuration_url=configuration_url,
        **via_device_fields(
            DOMAIN, coordinator.config_entry.entry_id, coordinator.instance_device_id
        ),
    )


@callback
def async_add_router_entities(
    coordinator: TraefikCoordinator,
    async_add_entities: AddEntitiesCallback,
    factory: Callable[[str], Iterable[Entity]],
) -> None:
    """Add entities per router, now and for routers that appear later.

    With every router tracked, the set is whatever Traefik currently serves,
    so a newly deployed host has to arrive on a poll rather than waiting for
    the user to reload the integration.
    """
    known: set[str] = set()

    @callback
    def _add_new() -> None:
        new = [name for name in coordinator.tracked_routers if name not in known]
        if not new:
            return
        known.update(new)
        async_add_entities(
            entity for name in new for entity in factory(name)
        )

    _add_new()
    coordinator.config_entry.async_on_unload(coordinator.async_add_listener(_add_new))


class TraefikRouterEntity(CoordinatorEntity[TraefikCoordinator]):
    """Base for entities describing one router."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: TraefikCoordinator, name: str, key: str) -> None:
        """Set up the entity."""
        super().__init__(coordinator)
        self._router_name = name
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{name}_{key}"
        self._attr_device_info = router_device_info(coordinator, name)

    @property
    def router(self) -> Router | None:
        """Return this router's latest state, if it is still configured."""
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.routers.get(self._router_name)

    @property
    def available(self) -> bool:
        """A router that vanished from the configuration is unavailable."""
        return super().available and self.router is not None
