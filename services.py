from __future__ import annotations

import logging
import time
from typing import Any, Dict

import httpx

logger = logging.getLogger(__name__)

WEATHER_CODES: Dict[int, tuple[str, str]] = {
    0: ("☀️", "Ochiq"),
    1: ("🌤️", "Asosan ochiq"),
    2: ("⛅", "Qisman bulutli"),
    3: ("☁️", "Bulutli"),
    45: ("🌫️", "Tuman"),
    48: ("🌫️", "Qirovli tuman"),
    51: ("🌦️", "Yengil mayda yomg'ir"),
    53: ("🌦️", "Mayda yomg'ir"),
    55: ("🌧️", "Kuchli mayda yomg'ir"),
    61: ("🌧️", "Yengil yomg'ir"),
    63: ("🌧️", "Yomg'ir"),
    65: ("🌧️", "Kuchli yomg'ir"),
    71: ("🌨️", "Yengil qor"),
    73: ("🌨️", "Qor"),
    75: ("❄️", "Kuchli qor"),
    77: ("🌨️", "Qor donalari"),
    80: ("🌦️", "Yengil jala"),
    81: ("🌧️", "Jala"),
    82: ("⛈️", "Kuchli jala"),
    85: ("🌨️", "Qor jalasi"),
    86: ("❄️", "Kuchli qor jalasi"),
    95: ("⛈️", "Momaqaldiroq"),
    96: ("⛈️", "Momaqaldiroq + do'l"),
    99: ("⛈️", "Kuchli momaqaldiroq + do'l"),
}


class StudentServices:
    """Free, keyless weather and USD/UZS rate lookups with small caches."""

    def __init__(self, timezone_name: str) -> None:
        self.timezone_name = timezone_name
        self._client = httpx.AsyncClient(
            timeout=10.0,
            headers={"User-Agent": "TelegramAssistant/1.0"},
        )
        self._weather_cache: Dict[str, tuple[float, Dict[str, Any]]] = {}
        self._rate_cache: tuple[float, Dict[str, Any]] | None = None

    async def close(self) -> None:
        await self._client.aclose()

    async def weather(self, city: str = "Tashkent") -> Dict[str, Any]:
        key = (city or "Tashkent").strip().lower()
        cached = self._weather_cache.get(key)
        if cached and time.time() - cached[0] < 600:
            return cached[1]

        geo_response = await self._client.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": key, "count": 1, "language": "en", "format": "json"},
        )
        geo_response.raise_for_status()
        results = geo_response.json().get("results") or []
        if not results:
            raise ValueError(f"Shahar topilmadi: {city}")

        place = results[0]
        forecast_response = await self._client.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": place["latitude"],
                "longitude": place["longitude"],
                "current": (
                    "temperature_2m,apparent_temperature,relative_humidity_2m,"
                    "weather_code,wind_speed_10m"
                ),
                "timezone": self.timezone_name,
            },
        )
        forecast_response.raise_for_status()
        current = forecast_response.json().get("current") or {}
        code = int(current.get("weather_code", 0))
        emoji, description = WEATHER_CODES.get(code, ("🌡️", f"Kod {code}"))

        data: Dict[str, Any] = {
            "city": place.get("name", city),
            "country": place.get("country", ""),
            "emoji": emoji,
            "description": description,
            "temperature": current.get("temperature_2m"),
            "feels_like": current.get("apparent_temperature"),
            "humidity": current.get("relative_humidity_2m"),
            "wind": current.get("wind_speed_10m"),
            "local_time": current.get("time", "").replace("T", " "),
        }
        self._weather_cache[key] = (time.time(), data)
        return data

    async def usd_uzs(self) -> Dict[str, Any]:
        if self._rate_cache and time.time() - self._rate_cache[0] < 3600:
            return self._rate_cache[1]

        response = await self._client.get("https://open.er-api.com/v6/latest/USD")
        response.raise_for_status()
        payload = response.json()
        if payload.get("result") != "success":
            raise ValueError("Kurs ma'lumoti olinmadi")

        rate = float(payload["rates"]["UZS"])
        data: Dict[str, Any] = {
            "rate": rate,
            "updated": payload.get("time_last_update_utc", ""),
            "provider": "ExchangeRate-API",
        }
        self._rate_cache = (time.time(), data)
        return data
