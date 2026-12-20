"""Turns the office address into coordinates with OpenStreetMap's Nominatim (free, no key)."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pi_face_greeter.fetch import request_json

SEARCH_URL = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "pi-face-greeter"
"""Nominatim's usage policy asks every app to name itself."""

Fetch = Callable[[str, dict[str, str]], Any]


class AddressNotFoundError(Exception):
    pass


@dataclass(frozen=True)
class Place:
    latitude: float
    longitude: float


def _fetch(url: str, params: dict[str, str]) -> Any:
    return request_json(url, params=params, headers={"User-Agent": USER_AGENT})


def locate(address: str, fetch: Fetch = _fetch) -> Place:
    results = fetch(SEARCH_URL, {"q": address, "format": "jsonv2", "limit": "1"})
    if not results:
        raise AddressNotFoundError(f"couldn't find {address!r} on the map")
    return Place(round(float(results[0]["lat"]), 4), round(float(results[0]["lon"]), 4))
