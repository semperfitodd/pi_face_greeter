"""Current conditions and a two-day forecast from Open-Meteo (free, no API key)."""

import time
from collections.abc import Callable
from typing import Any

from pi_face_greeter.config import Config, OfficeConfig, WeatherConfig
from pi_face_greeter.fetch import request_json

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
CACHE_SECONDS = 600
WHEN = ("now", "today", "tomorrow")

WMO_CODES = {
    0: "clear",
    1: "mostly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "foggy",
    48: "foggy with frost",
    51: "light drizzle",
    53: "drizzle",
    55: "heavy drizzle",
    56: "freezing drizzle",
    57: "heavy freezing drizzle",
    61: "light rain",
    63: "rain",
    65: "heavy rain",
    66: "freezing rain",
    67: "heavy freezing rain",
    71: "light snow",
    73: "snow",
    75: "heavy snow",
    77: "snow grains",
    80: "light showers",
    81: "showers",
    82: "heavy showers",
    85: "snow showers",
    86: "heavy snow showers",
    95: "thunderstorms",
    96: "thunderstorms with hail",
    99: "severe thunderstorms with hail",
}

Fetch = Callable[[str, dict[str, str]], Any]


def describe(code: int) -> str:
    return WMO_CODES.get(code, "unsettled")


class Weather:
    def __init__(
        self,
        config: WeatherConfig,
        office: OfficeConfig,
        fetch: Fetch = lambda url, params: request_json(url, params=params),
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config
        self.office = office
        self._fetch = fetch
        self._monotonic = monotonic
        self._cached: tuple[float, Any] | None = None

    def _forecast(self) -> Any:
        now = self._monotonic()
        if self._cached and now - self._cached[0] < CACHE_SECONDS:
            return self._cached[1]
        fahrenheit = self.config.units == "fahrenheit"
        data = self._fetch(
            FORECAST_URL,
            {
                "latitude": str(self.office.latitude),
                "longitude": str(self.office.longitude),
                "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                "precipitation_probability_max,wind_speed_10m_max",
                "temperature_unit": "fahrenheit" if fahrenheit else "celsius",
                "wind_speed_unit": "mph" if fahrenheit else "kmh",
                "timezone": "auto",
                "forecast_days": "2",
            },
        )
        self._cached = (now, data)
        return data

    def report(self, when: str) -> str:
        """Plain facts for Claude to turn into a spoken answer."""
        data = self._forecast()
        degree = "°F" if self.config.units == "fahrenheit" else "°C"
        speed = "mph" if self.config.units == "fahrenheit" else "km/h"
        if when == "now":
            current = data["current"]
            temperature = round(current["temperature_2m"])
            return (
                f"Now: {describe(current['weather_code'])}, {temperature}{degree} "
                f"(feels like {round(current['apparent_temperature'])}{degree}), "
                f"wind {round(current['wind_speed_10m'])} {speed}."
            )
        daily = data["daily"]
        i = WHEN.index(when) - 1
        return (
            f"{when.title()}: {describe(daily['weather_code'][i])}, "
            f"high {round(daily['temperature_2m_max'][i])}{degree}, "
            f"low {round(daily['temperature_2m_min'][i])}{degree}, "
            f"{daily['precipitation_probability_max'][i]}% chance of precipitation, "
            f"wind up to {round(daily['wind_speed_10m_max'][i])} {speed}."
        )


def build_weather(config: Config) -> Weather | None:
    """Weather for the office, once its address has been located."""
    return Weather(config.weather, config.office) if config.office.located else None
