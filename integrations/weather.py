"""Credential-free current weather fallback for a named city in a public research query."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import re
from urllib.parse import urlencode

from .adapter_support import http_request, json_response
from .sdk import IntegrationError

GEOCODING = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"
_CITY = r"([^\W\d_]+(?:[ '\-׳’][^\W\d_]+){0,4}?)"
_RAIN = re.compile(r"(?:האם )?(?:ירד|יורד) (?:היום גשם ב" + _CITY + r"|גשם היום ב" + _CITY
                   + r"|גשם ב" + _CITY + r" היום)[?.!]?")
_PATTERNS = {
    "he": re.compile(r"(?:מה |איך )?(?:תחזית )?(?:ה)?מזג (?:ה)?אוו?יר (?:היום |עכשיו )?ב" + _CITY
                     + r"(?: (?:היום|עכשיו|כרגע))?[?.!]?"),
    "en": re.compile(r"(?:(?:what(?: is|'s)|how is) (?:the )?)?(?:current )?weather(?: forecast)?"
                     r"(?: like)? (?:in|for) " + _CITY + r"(?: (?:today|right now|now))?[?.!]?", re.I),
}


def location(provider, query):
    if getattr(provider, "search_provider", None) == "duckduckgo" and provider.discover_sources:
        rain = _RAIN.fullmatch(query.strip())
        if rain:
            city = next(value for value in rain.groups() if value)
            if 2 <= len(city) <= 80:
                return city, "he"
        for language, pattern in _PATTERNS.items():
            match = pattern.fullmatch(query.strip())
            if match and 2 <= len(match[1]) <= 80:
                return match[1], language
    return None


def geocoding_url(city, language):
    return GEOCODING + "?" + urlencode({"name": city, "count": 1, "language": language})


def _number(value, low, high):
    if type(value) not in (float, int) or not low <= value <= high:
        raise ValueError
    return value


async def read(place, capability, transport, activity, *, query=""):
    city, language = place

    async def get(url, host, stage):
        if activity:
            activity(stage, host)
        response = await http_request(transport, replace(capability, destinations=(host,), max_bytes=16_384),
                                      "GET", url, headers={"Accept": "application/json"})
        if response.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            raise ValueError
        return json_response(response), response.body

    try:
        geo, _ = await get(geocoding_url(city, language), "geocoding-api.open-meteo.com", "search")
        row = geo["results"][0]
        # Geocoding also returns prefix matches. Only report weather for an exact city match.
        if row["name"].casefold() != city.casefold():
            raise ValueError
        country = row["country_code"]
        if not re.fullmatch("[A-Z]{2}", country):
            raise ValueError
        rain = bool(_RAIN.fullmatch(query.strip()))
        url = FORECAST + "?" + urlencode({
            "latitude": _number(row["latitude"], -90, 90), "longitude": _number(row["longitude"], -180, 180),
            "current": "temperature_2m", "daily": "temperature_2m_min,temperature_2m_max",
            **({"hourly": "rain"} if rain else {}),
            "timezone": "auto", "forecast_days": 1,
        })
        data, raw = await get(url, "api.open-meteo.com", "fetch")
        current, daily = data["current"], data["daily"]
        when = datetime.fromisoformat(current["time"])
        offset = _number(data.get("utc_offset_seconds", 0), -12 * 3600, 14 * 3600)
        local_day = (datetime.now(timezone.utc) + timedelta(seconds=offset)).date()
        if (when.date() != local_day or daily["time"] != [when.date().isoformat()] or data["current_units"]["temperature_2m"] != "°C"
                or any(data["daily_units"][field] != "°C" for field in ("temperature_2m_min", "temperature_2m_max"))):
            raise ValueError
        temperature = _number(current["temperature_2m"], -110, 80)
        low = _number(daily["temperature_2m_min"][0], -110, 80)
        high = _number(daily["temperature_2m_max"][0], low, 80)
        if rain:
            hourly = data["hourly"]
            times = hourly["time"]
            amounts = hourly["rain"]
            if data["hourly_units"]["rain"] != "mm" or len(times) != len(amounts):
                raise ValueError
            # Each timestamp covers the preceding hour. Midnight belongs to yesterday.
            completed = [when.replace(hour=h, minute=0, second=0, microsecond=0).isoformat(timespec="minutes")
                         for h in range(1, when.hour + 1)]
            if times[1:1 + len(completed)] != completed:
                raise ValueError
            rain_mm = sum(_number(value, 0, 2000) for value in amounts[1:1 + len(completed)])
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        raise IntegrationError("weather_unavailable", "Open-Meteo could not resolve the city or return its forecast.") from None
    label = f"{city} ({country})"
    stamp = when.isoformat(sep=" ", timespec="minutes")
    if rain:
        answer = "כן" if rain_mm else "לא"
        text = (f"{answer}, לפי אומדן Open-Meteo לשעות שהסתיימו. ב{label} הצטברו {rain_mm:g} מ״מ גשם מחצות עד "
                f"{when.hour:02}:00 בתאריך {when.date()}."
                if when.hour else f"ב{label} טרם הסתיימה שעה מלאה בתאריך {when.date()}.")
    elif language == "he":
        text = f"ב{label}, בשעה {stamp} לפי הזמן המקומי, הטמפרטורה היא {temperature:g}°C. התחזית להיום היא מינימום {low:g}°C ומקסימום {high:g}°C."
    else:
        text = f"In {label} at {stamp} local time, the temperature is {temperature:g}°C. Today's forecast low is {low:g}°C and high is {high:g}°C."
    return {"title": f"Open-Meteo · {label}", "url": url, "text": text, "truncated": False,
            "retrieved_at": datetime.now(timezone.utc).isoformat(), "sha256": hashlib.sha256(raw).hexdigest()}
