# Copyright 2025 The OpenJarvis Authors. Apache-2.0, see third_party/openjarvis/LICENSE.
# Adapted keyless endpoint and result normalization from tools/web_search.py.
"""Read bounded public JSON from fixed endpoints after the caller obtains consent."""
import json
import re
from urllib.parse import quote
import time

import requests

from core.command_control import command_cancelled

WIKIPEDIA = "https://en.wikipedia.org/w/api.php"
CROSSREF = "https://api.crossref.org/works"
OPENALEX = "https://api.openalex.org/works"
_YOU = "https://api.you.com/v1/agents/search"
_GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST = "https://api.open-meteo.com/v1/forecast"


class RateLimited(ValueError):
    """The provider asked the client to stop requesting data."""


def fetch_json(endpoint, params, *, doi=None):
    if endpoint not in (_YOU, _GEOCODE, _FORECAST, WIKIPEDIA, CROSSREF, OPENALEX) or command_cancelled():
        raise ValueError("Unavailable endpoint")
    if doi is not None:
        if endpoint != CROSSREF or not re.fullmatch(r"10\.[0-9]{4,9}/[-._;()/:A-Za-z0-9]{1,180}", doi):
            raise ValueError("Invalid Crossref identifier")
        endpoint += "/" + quote(doi, safe="")
    deadline = time.monotonic() + 12
    with requests.Session() as session:
        session.auth = lambda request: request  # Skip .netrc while honoring system TLS and proxy settings.
        session.headers.update({"Accept": "application/json", "User-Agent": "JARVIS-Desktop/1.0"})
        with session.get(endpoint, params=params, allow_redirects=False, timeout=(3, 5), stream=True) as response:
            if response.status_code == 429:
                raise RateLimited()
            if response.status_code != 200:
                raise ValueError("Service unavailable")
            body = bytearray()
            for chunk in response.iter_content(8192):
                if command_cancelled() or time.monotonic() > deadline or len(body) + len(chunk) > 131072:
                    raise ValueError("Incomplete response")
                body.extend(chunk)
            data = json.loads(body)
            if not isinstance(data, dict) or data.get("error"):
                raise ValueError("Invalid data")
            return data, response.url


def you_search(query):
    payload, _ = fetch_json(_YOU, {"query": query, "count": 3})
    results = payload.get("results")
    if not isinstance(results, dict):
        raise ValueError("Invalid results")
    rows = []
    for section in ("web", "news"):
        items = results.get(section)
        if not isinstance(items, list):
            continue
        for item in items[:3]:
            if not isinstance(item, dict):
                continue
            snippets = item.get("snippets")
            body = ""
            if isinstance(snippets, list):
                body = " ".join(s for s in snippets if isinstance(s, str)).strip()
            rows.append({"title": item.get("title"), "url": item.get("url"),
                         "body": body or item.get("description")})
    return rows
