"""Differences between the routes of two polls."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from traefik import Router

ROUTE_ADDED = "route_added"
ROUTE_REMOVED = "route_removed"
ROUTE_ERROR = "route_error"
ROUTE_RECOVERED = "route_recovered"
EVENT_TYPES = (ROUTE_ADDED, ROUTE_REMOVED, ROUTE_ERROR, ROUTE_RECOVERED)


@dataclass(frozen=True)
class RouteChange:
    """One change, with the last known state of the route."""

    event_type: str
    router: Router


def _has_error(router: Router) -> bool:
    return bool(router.status) and not router.enabled


class RouteChanges:
    """Remembers the routes and reports what changed.

    A route counts as removed when two polls in a row do not list it. Traefik
    serves an incomplete list for a moment after a restart, while its providers
    still load, and that is not a removal.
    """

    def __init__(self, routers: Mapping[str, Router]) -> None:
        """Start from the routes that exist now, without reporting them."""
        self._known = dict(routers)
        self._missing_once: set[str] = set()

    def update(self, routers: Mapping[str, Router]) -> list[RouteChange]:
        """Return the changes since the previous call."""
        changes: list[RouteChange] = []
        for name, router in routers.items():
            before = self._known.get(name)
            if before is None:
                changes.append(RouteChange(ROUTE_ADDED, router))
            had_error = before is not None and _has_error(before)
            if _has_error(router) and not had_error:
                changes.append(RouteChange(ROUTE_ERROR, router))
            elif had_error and not _has_error(router):
                changes.append(RouteChange(ROUTE_RECOVERED, router))
            self._known[name] = router

        missing = set(self._known) - set(routers)
        for name in sorted(missing & self._missing_once):
            changes.append(RouteChange(ROUTE_REMOVED, self._known.pop(name)))
        self._missing_once = missing - self._missing_once
        return changes
