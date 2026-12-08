"""Today's weather from Open-Meteo (open-meteo.com: free, no account, no key), for the morning briefing and "what's the weather".

Reads: data/weather.json (the place you set: name, country, latitude, longitude).
Writes: data/weather.json when you name a place. Network: one request to api.open-meteo.com per forecast, plus one to
geocoding-api.open-meteo.com the first time a place is named. Both are recorded in the privacy ledger (neo/ledger.py) by the
socket hooks; nothing about you is sent except the place's coordinates. With the internet blocked (offline mode) it says so.
"""

import json
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from neo.core.atomic import write_text_atomic

# WMO weather codes, as Open-Meteo reports them
CODES = {0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "foggy", 48: "foggy with frost",
         51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
         61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow",
         75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers", 82: "violent showers", 85: "snow showers",
         86: "heavy snow showers", 95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with heavy hail"}


class WeatherError(Exception):
    """The weather could not be fetched (offline, unknown place, the service changed)."""


def _get_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "NEO-local-assistant"})
    with urllib.request.urlopen(request, timeout=8) as response:
        return json.loads(response.read().decode("utf-8"))


def _why(exc: Exception) -> str:
    """A reason the owner can act on."""
    reason = getattr(exc, "reason", exc)
    if "CERTIFICATE_VERIFY_FAILED" in str(reason) or reason.__class__.__name__ == "SSLCertVerificationError":
        return ("the weather service's security certificate didn't check out. Check that this computer's date and time are right, "
                "and that no network filter or proxy is intercepting secure connections")
    return "I couldn't reach the weather service. Is the internet on?"


class Weather:
    def __init__(self, path: Path | None, fetch: Callable[[str], dict] | None = None):
        self.path = Path(path) if path else None
        self._fetch = fetch

    def fetch(self, url: str) -> dict:
        return (self._fetch or _get_json)(url)          # looked up at call time, so tests can block the real internet

    def place(self) -> dict | None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if {"name", "latitude", "longitude"} <= set(data) else None
        except (OSError, ValueError, AttributeError, TypeError):
            return None

    def detect_location(self) -> dict:
        """Look up approximate city from IP (one request to ipwho.is, logged in the privacy ledger) and save it.

        A city the owner named themselves is never replaced by this guess: an IP address often points to a nearby city."""
        saved = self.place()
        if saved and saved.get("source") != "ip":
            return saved
        try:
            data = self.fetch("https://ipwho.is/")
        except Exception as exc:
            saved = self.place()
            if saved:
                return saved
            raise WeatherError(_why(exc)) from exc
        city = str(data.get("city") or "").strip()
        if not city or data.get("success") is False:
            saved = self.place()
            if saved:
                return saved
            raise WeatherError("I couldn't detect your city from your network. Tell me once: say, my city is Gurugram")
        place = {"name": city, "country": str(data.get("country") or ""),
                 "latitude": round(float(data.get("latitude", 0.0)), 3),
                 "longitude": round(float(data.get("longitude", 0.0)), 3), "source": "ip"}
        if self.path is not None:
            write_text_atomic(self.path, json.dumps(place))
        return place

    def find_place(self, name: str, save: bool = True) -> dict:
        """Look a city up (one request) and, if `save`, remember it as the owner's city."""
        name = " ".join(str(name).split())[:60]
        candidates = [name]
        if " " in name:
            candidates.append(name.replace(" ", ""))
        results = []
        for cand in candidates:
            try:
                data = self.fetch("https://geocoding-api.open-meteo.com/v1/search?count=1&language=en&format=json&name="
                                  + urllib.parse.quote(cand))
            except Exception as exc:
                raise WeatherError(_why(exc)) from exc
            results = data.get("results") or []
            if results:
                break
        if not results:
            raise WeatherError(f"I couldn't find a place called {name}")
        top = results[0]
        place = {"name": top.get("name", name), "country": top.get("country", ""), "latitude": round(float(top["latitude"]), 3),
                 "longitude": round(float(top["longitude"]), 3), "source": "user"}
        if self.path is not None and save:
            write_text_atomic(self.path, json.dumps(place))
        return place

    def today(self, place: dict) -> tuple[str, str]:
        """(shown, spoken) for today at `place` (one request)."""
        url = ("https://api.open-meteo.com/v1/forecast?timezone=auto&forecast_days=1"
               f"&latitude={place['latitude']}&longitude={place['longitude']}"
               "&current=temperature_2m,apparent_temperature,weather_code"
               "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code")
        try:
            data = self.fetch(url)
            now, day = data["current"], data["daily"]
            temp, feels, code = round(now["temperature_2m"]), round(now["apparent_temperature"]), int(now["weather_code"])
            high, low = round(day["temperature_2m_max"][0]), round(day["temperature_2m_min"][0])
            rain = day.get("precipitation_probability_max", [None])[0]
            day_code = int(day.get("weather_code", [code])[0])
        except WeatherError:
            raise
        except Exception as exc:
            raise WeatherError(_why(exc) if not isinstance(exc, (KeyError, IndexError, TypeError, ValueError))
                               else "the weather service answered in a way I don't understand") from exc
        where = place["name"] + (f", {place['country']}" if place.get("country") else "")
        sky, later = CODES.get(code, "unsettled"), CODES.get(day_code, "")
        rain_text = f" Chance of rain {rain}%." if rain is not None else ""
        shown = (f"Weather for {where} (Open-Meteo):\nNow: {temp}°C, {sky}, feels like {feels}°C\n"
                 f"Today: {low}°C to {high}°C" + (f", {later}" if later and later != sky else "") + "." + rain_text)
        umbrella = " Take an umbrella." if rain is not None and rain >= 50 else ""
        spoken = (f"In {place['name']} it's {temp} degrees and {sky}" + (f", feels like {feels}" if abs(feels - temp) >= 3 else "")
                  + f". Today {low} to {high} degrees." + (f" Chance of rain {rain} percent." if rain else "") + umbrella)
        return shown, spoken

    def tomorrow(self, place: dict) -> tuple[str, str]:
        """(shown, spoken) for tomorrow at `place` (one request)."""
        url = ("https://api.open-meteo.com/v1/forecast?timezone=auto&forecast_days=2"
               f"&latitude={place['latitude']}&longitude={place['longitude']}"
               "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code")
        try:
            day = self.fetch(url)["daily"]
            high, low = round(day["temperature_2m_max"][1]), round(day["temperature_2m_min"][1])
            rain = (day.get("precipitation_probability_max") or [None, None])[1]
            sky = CODES.get(int(day["weather_code"][1]), "unsettled")
        except WeatherError:
            raise
        except Exception as exc:
            raise WeatherError(_why(exc) if not isinstance(exc, (KeyError, IndexError, TypeError, ValueError))
                               else "the weather service answered in a way I don't understand") from exc
        where = place["name"] + (f", {place['country']}" if place.get("country") else "")
        rain_text = f" Chance of rain {rain}%." if rain is not None else ""
        shown = f"Tomorrow in {where} (Open-Meteo):\n{low}°C to {high}°C, {sky}.{rain_text}"
        umbrella = " Take an umbrella." if rain is not None and rain >= 50 else ""
        spoken = (f"Tomorrow in {place['name']}: {sky}, {low} to {high} degrees."
                  + (f" Chance of rain {rain} percent." if rain else " No rain expected.") + umbrella)
        return shown, spoken
