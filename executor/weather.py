# Copyright 2025 The OpenJarvis Authors. Apache-2.0, see third_party/openjarvis/LICENSE.
# Adapted tools/weather.py for Open-Meteo current estimates and local approvals.
"""Look up an explicit city, without inferring the user's location."""
from datetime import datetime, timezone
import math
import re
import time

import requests

from core.action_policy import ApprovalPreview, check_action
from core.command_control import command_cancelled, cancelled_result
from core.privacy import redact
from executor.public_data import fetch_json as _fetch, _GEOCODE, _FORECAST

_UNITS = {"time": "unixtime", "temperature_2m": "°C", "relative_humidity_2m": "%", "wind_speed_10m": "km/h"}
_HELP = "Give a city and two-letter country code, for example Weather in London, GB."
_LOCATION = re.compile(r"([^\W\d_]+(?:[.'’ -][^\W\d_]+)*)(?:,\s*([A-Za-z]{2}))?")


def _number(row, key, low, high):
    value = row.get(key)
    if type(value) not in (float, int) or not low <= value <= high or not math.isfinite(value):
        raise ValueError("Invalid measurement")
    return value


def _utc_timestamp(value):
    return datetime.fromtimestamp(value, tz=timezone.utc).isoformat(timespec="minutes")


def _structured_conditions(payload):
    current = payload.get("current")
    units = payload.get("current_units")
    if not isinstance(current, dict) or not isinstance(units, dict) or any(units.get(k) != v for k, v in _UNITS.items()):
        raise ValueError("Unexpected weather schema")
    now = time.time()
    return {
        "time": _utc_timestamp(_number(current, "time", now - 3600, now + 300)),
        "temperature": _number(current, "temperature_2m", -110, 70),
        "humidity_percent": _number(current, "relative_humidity_2m", 0, 100),
        "wind_speed": _number(current, "wind_speed_10m", 0, 500),
    }


def weather(location):
    if command_cancelled():
        return cancelled_result()
    location = re.sub(r" (?:right now|now|today)$", "", location, flags=re.I)
    match = _LOCATION.fullmatch(location) if 0 < len(location) <= 80 else None
    if (not match or redact(location) != location or
            re.search(r"\b(?:today|tomorrow|yesterday|then|forecast|password|token|secret)\b", location, re.I)):
        return {"success": False, "status": "clarification_required", "message": _HELP}
    city, country = match.groups()
    params = {"name": city, "count": 10, "language": "en", "format": "json"}
    if country:
        params["countryCode"] = country.upper()
    denied = check_action("weather_lookup", ApprovalPreview(
        f"Send {location} to Open-Meteo for current conditions?",
        f"{_GEOCODE} receives the city and optional country. {_FORECAST} receives the matching city coordinates."))
    if denied is not None:
        return denied
    try:
        lookup, geo_source = _fetch(_GEOCODE, params)
        if command_cancelled():
            return cancelled_result()
        rows = lookup.get("results", [])
        if not isinstance(rows, list):
            raise ValueError("Invalid city list")
        matches = [r for r in rows if isinstance(r, dict) and isinstance(r.get("name"), str)
                   and r["name"].casefold() == city.casefold() and str(r.get("feature_code", "")).startswith("PPL")
                   and re.fullmatch("[A-Z]{2}", str(r.get("country_code", "")))
                   and (not country or r["country_code"] == country.upper())]
        if len(matches) != 1:
            return {"success": False, "status": "clarification_required",
                    "message": "I couldn't identify a unique city. " + _HELP}
        row = matches[0]
        lat = _number(row, "latitude", -90, 90)
        lon = _number(row, "longitude", -180, 180)
        payload, source = _fetch(_FORECAST, {"latitude": lat, "longitude": lon,
            "current": "temperature_2m,relative_humidity_2m,wind_speed_10m", "timezone": "UTC", "timeformat": "unixtime"})
        if command_cancelled():
            return cancelled_result()
        if (abs(_number(payload, "latitude", -90, 90) - lat) > 0.5 or
                abs(_number(payload, "longitude", -180, 180) - lon) > 0.5):
            raise ValueError("Wrong forecast grid")
        data = _structured_conditions(payload)
        return {"success": True, "status": "weather_estimate", "sources": [geo_source, source], "conditions": data,
                "message": f"{city}, {row['country_code']} at {data['time']} — {data['temperature']} °C, "
                           f"{data['humidity_percent']}% humidity, wind {data['wind_speed']} km/h. "
                           f"Open-Meteo model estimate. Location via GeoNames. Source {source}"}
    except (requests.RequestException, ValueError, OverflowError, RecursionError):
        if command_cancelled():
            return cancelled_result()
        return {"success": False, "status": "unavailable",
                "message": "I couldn't verify fresh Open-Meteo data for that city. Try again later."}
