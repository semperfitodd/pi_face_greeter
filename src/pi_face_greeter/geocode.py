"""Turns the office address into coordinates with OpenStreetMap's Nominatim (free, no key)."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pi_face_greeter.config import StreetAddress
from pi_face_greeter.fetch import request_json

SEARCH_URL = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "pi-face-greeter"
"""Nominatim's usage policy asks every app to name itself."""
HOUSE_NUMBER = re.compile(r"^\s*\d+[a-z]?\s+", re.IGNORECASE)

Fetch = Callable[[str, dict[str, str]], Any]
Precision = Literal["address", "street", "area"]


class AddressNotFoundError(Exception):
    pass


@dataclass(frozen=True)
class Place:
    latitude: float
    longitude: float
    precision: Precision


def _fetch(url: str, params: dict[str, str]) -> Any:
    return request_json(url, params=params, headers={"User-Agent": USER_AGENT})


def searches(address: StreetAddress) -> list[tuple[Precision, dict[str, str]]]:
    """From most to least exact. Many houses aren't on OpenStreetMap yet, but their street or
    town is, and that is close enough for the weather."""
    area = {"city": address.city, "state": address.state, "postalcode": address.zip_code}
    street = HOUSE_NUMBER.sub("", address.street)
    return [
        ("address", {"street": address.street, **area}),
        ("address", {"q": str(address)}),
        ("street", {"street": street, **area}),
        ("street", {"street": street, "city": address.city, "state": address.state}),
        ("area", area),
        ("area", {"postalcode": address.zip_code, "state": address.state}),
        ("area", {"city": address.city, "state": address.state}),
    ]


def locate(address: StreetAddress, fetch: Fetch = _fetch) -> Place:
    for precision, search in searches(address):
        results = fetch(SEARCH_URL, {**search, "format": "jsonv2", "limit": "1"})
        if results:
            latitude, longitude = float(results[0]["lat"]), float(results[0]["lon"])
            return Place(round(latitude, 4), round(longitude, 4), precision)
    raise AddressNotFoundError(f"Not even {address.city}, {address.state} is on the map.")
