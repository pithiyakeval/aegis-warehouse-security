"""The monitored site: its locations and what each one is.

The demo site has four configured locations. This is site configuration, not a
surveyed floor plan or GIS model.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WarehouseLocation:
    code: str          # "Gate A" - the value observations carry
    name: str          # "Main entrance"


DEMO_SITE: tuple[WarehouseLocation, ...] = (
    WarehouseLocation("Gate A", "Main entrance"),
    WarehouseLocation("Gate B", "Vehicle entrance"),
    WarehouseLocation("Zone C", "Grain storage"),
    WarehouseLocation("Zone D", "Boundary area"),
)


def location_codes(site: tuple[WarehouseLocation, ...] = DEMO_SITE) -> tuple[str, ...]:
    return tuple(loc.code for loc in site)


def location_names(site: tuple[WarehouseLocation, ...] = DEMO_SITE) -> dict[str, str]:
    return {loc.code: loc.name for loc in site}
