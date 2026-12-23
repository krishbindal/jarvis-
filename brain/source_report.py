# Copyright 2025 The OpenJarvis Authors. Apache-2.0, see third_party/openjarvis/LICENSE.
# Adapted agents/deep_research.py source collection for structured public records.
"""Build a cited source list from bounded public lookups without generated claims."""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import date
import json
import re

import requests

from brain.research_evidence import clean_passage, crossref_abstract, openalex_abstract
from brain.researcher import _article_sources
from core.action_policy import ApprovalPreview, check_action
from core.command_control import command_cancelled, cancelled_result
from core.privacy import redact
from core.prompt_evidence import suspicious
from executor.public_data import CROSSREF, OPENALEX, WIKIPEDIA, fetch_json, RateLimited

_DOI = re.compile(r"10\.[0-9]{4,9}/[-._;()/:A-Za-z0-9]{1,180}")
_ENDPOINTS = {"Wikipedia": WIKIPEDIA, "Crossref": CROSSREF, "OpenAlex": OPENALEX}


def _doi(value):
    if not isinstance(value, str) or len(value) > 300 or redact(value) != value:
        return ""
    value = value.lower().removeprefix("https://doi.org/")
    return value if _DOI.fullmatch(value) and not {"", ".", ".."}.intersection(value.split("/")) else ""


def _clean_title(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 600 or suspicious(value) or redact(value) != value:
        return ""
    text = " ".join(value.split())
    return text if text.isprintable() and "<" not in text and ">" not in text else ""


def _year(row):
    published = row.get("published")
    parts = published.get("date-parts") if isinstance(published, dict) else None
    if isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]:
        return parts[0][0]


def _papers(provider, topic, exact):
    if provider == "Crossref":
        if exact:
            # Crossref's single-record endpoint avoids an expensive filtered search.
            data, _ = fetch_json(CROSSREF, {}, doi=topic)
        else:
            data, _ = fetch_json(CROSSREF, {"rows": 3, "select": "title,DOI,published,publisher,type,abstract",
                                            "query.title": topic})
        message = data.get("message")
        if data.get("status") != "ok" or not isinstance(message, dict):
            raise ValueError("Invalid Crossref response")
        items = [message] if exact else message.get("items")
    else:
        params = {"per_page": 3, "select": "id,display_name,doi,publication_year,type,abstract_inverted_index"}
        params.update({"filter": "doi:" + topic} if exact else {"search": topic})
        data, _ = fetch_json(OPENALEX, params)
        items = data.get("results")
    if not isinstance(items, list):
        raise ValueError("Missing publication list")
    rows = []
    for item in items[:3]:
        if not isinstance(item, dict):
            continue
        if provider == "Crossref":
            titles = item.get("title")
            title = titles[0] if isinstance(titles, list) and titles else None
            identifier, year = _doi(item.get("DOI")), _year(item)
        else:
            title = item.get("display_name")
            identifier, year = _doi(item.get("doi")), item.get("publication_year")
        title = _clean_title(title)
        if not title or not identifier or (exact and identifier != topic):
            continue
        if type(year) is not int or not 1000 <= year <= date.today().year + 1:
            year = None
        row = {"title": title, "year": year, "url": "https://doi.org/" + identifier}
        passage = (crossref_abstract(item.get("abstract")) if provider == "Crossref"
                   else openalex_abstract(item.get("abstract_inverted_index")))
        if passage:
            row.update(excerpt=passage, passage_origin=provider + " abstract")
        rows.append(row)
    return rows


def _collect(provider, topic, exact):
    if command_cancelled():
        return [], "cancelled"
    try:
        rows = _article_sources(topic, 2) if provider == "Wikipedia" else _papers(provider, topic, exact)
        return rows, "retrieved" if rows else "no usable matches"
    except RateLimited:
        return [], "rate limited"
    except (requests.RequestException, ValueError, TypeError, OverflowError, RecursionError):
        return [], "unavailable"


def _extract_sources(results):
    """Group records by canonical link and expose disagreements among indexes."""
    sources = {}
    for provider, rows in results.items():
        for row in rows:
            url = row["url"]
            source = sources.setdefault(url, {**row, "providers": [], "conflict": False})
            if provider not in source["providers"]:
                source["providers"].append(provider)
            if (source["title"].casefold() != row["title"].casefold()
                    or (row.get("year") and source.get("year") and row["year"] != source["year"])):
                source["conflict"] = True
                source.setdefault("differences", []).append({
                    "index": provider, "title": row["title"], "year": row.get("year")
                })
            if source["conflict"]:
                source.pop("excerpt", None)
                source.pop("passage_origin", None)
            elif not source.get("excerpt") and row.get("excerpt"):
                source.update(excerpt=row["excerpt"], passage_origin=row["passage_origin"])
            if row.get("year") and not source.get("year"):
                source["year"] = row["year"]
    return list(sources.values())


def research(topic, *, exact=False):
    if not isinstance(topic, str) or not topic.strip() or len(topic) > 300:
        return {"success": False, "status": "invalid_topic", "message": "Give a topic of 1–300 characters."}
    topic = topic.strip()
    if not topic.isprintable() or suspicious(topic) or redact(topic) != topic:
        return {"success": False, "status": "withheld", "message": "Remove secrets or embedded instructions."}
    if exact:
        topic = _doi(topic)
        if not topic:
            return {"success": False, "status": "invalid_doi", "message": "Supply a valid DOI such as 10.1038/s41467-023-41971-7."}
    providers = {k: v for k, v in _ENDPOINTS.items() if not exact or k != "Wikipedia"}
    preview = ApprovalPreview("Send this " + ("DOI" if exact else "topic") + " to " + ", ".join(providers) + "?",
                              json.dumps({"query": topic, "destinations": providers}, indent=2, ensure_ascii=True))
    denied = check_action("skill:deep_research", preview)
    if denied is not None:
        return denied
    # Preserve Stop across worker threads. Results remain in provider order.
    with ThreadPoolExecutor(max_workers=len(providers), thread_name_prefix="source-lookup") as pool:
        tasks = {key: pool.submit(copy_context().run, _collect, key, topic, exact) for key in providers}
        responses = {key: task.result() for key, task in tasks.items()}
    if command_cancelled():
        return cancelled_result()
    states = {k: state for k, (_, state) in responses.items()}
    sources = _extract_sources({k: rows for k, (rows, _) in responses.items()})
    detail = " • ".join(f"{k} — {state}" for k, state in states.items())
    if not sources:
        return {"success": False, "status": "no_verified_sources", "source_count": 0, "providers": states,
                "message": "No attributable records were retrieved. " + detail}
    conflict = any(row["conflict"] for row in sources)
    both = exact and len(sources[0]["providers"]) == 2
    if exact:
        status = "metadata_conflict" if conflict else "doi_matched" if both else "doi_partial"
        summary = ("The indexes returned conflicting metadata." if conflict else
                   "Both indexes matched the DOI." if both else "Only one index matched the DOI.")
    else:
        status = "research_partial" if set(states.values()) != {"retrieved"} else "research_sources"
        summary = f"Retrieved {len(sources)} distinct source links."
    lines = [detail]
    for index, source in enumerate(sources, 1):
        title = source["title"]
        year = f" ({source['year']})" if source.get("year") else ""
        label = ", ".join(source["providers"])
        warning = " • metadata differs" if source["conflict"] else ""
        lines.append(f"[{index}] {label}{warning} — {title[:250]}{year}\n{source['url']}")
        if exact:
            for alternate in source.get("differences", []):
                lines.append(f"{alternate['index']} also returned {alternate['title']} ({alternate['year'] or 'year unknown'})")
        excerpt = clean_passage(source.get("excerpt"))
        if excerpt:
            origin = source.get("passage_origin", "Wikipedia intro")
            lines.append(origin + " — " + excerpt[:200] + ("…" if len(excerpt) > 200 else ""))
    if exact and conflict:
        summary += " Passages withheld."
    elif any(clean_passage(row.get("excerpt")) for row in sources):
        summary += " Try Show source 1 or Check claim followed by a statement."
    else:
        summary += " Metadata only. No usable passages."
    return {"success": not (exact and conflict), "status": status, "source_count": len(sources),
            "sources": sources, "providers": states, "output": "\n".join(lines),
            "message": summary + " Claims and full texts remain unchecked."}
