"""Source-backed, limited encyclopedia lookup for Jarvis.

This is NOT comprehensive deep research or a live web-wide search engine.
It retrieves real Wikipedia excerpts and exposes their actual source links.
It never fabricates references or asks an LLM to pretend it accessed pages.
"""
from __future__ import annotations

import json
from urllib.parse import urlparse

import requests

from core.action_policy import ApprovalPreview, check_action
from core.command_control import command_cancelled, cancelled_result
from core.privacy import redact
from core.prompt_evidence import suspicious
from executor.public_data import WIKIPEDIA as _API, fetch_json
from utils.logger import get_logger

logger = get_logger(__name__)
_MAX_RESULTS = 5


def _article_sources(topic: str, limit: int) -> list[dict[str, str]]:
    """Fetch real article intros; reject untrusted/broken source URLs."""
    data, _ = fetch_json(
        _API,
        params={
            "action": "query",
            "generator": "search",
            "gsrsearch": topic,
            "gsrlimit": limit,
            "prop": "extracts|info",
            "exintro": "1",
            "explaintext": "1",
            "exchars": 800,
            "inprop": "url",
            "format": "json",
            "formatversion": "2",
        },
    )
    if not isinstance(data, dict):
        return []
    pages = data.get("query", {})
    if not isinstance(pages, dict) or not isinstance(pages.get("pages"), list):
        return []

    results = []
    seen_urls = set()
    for page in pages["pages"]:
        if not isinstance(page, dict):
            continue
        title = page.get("title")
        url = page.get("fullurl")
        excerpt = page.get("extract")
        if not all(isinstance(item, str) for item in (title, url, excerpt)):
            continue
        if (len(url) > 512 or url in seen_urls or not url.isprintable() or any(char.isspace() for char in url)
                or any(suspicious(v) or redact(v) != v for v in (title, url, excerpt))):
            continue
        try:
            parsed = urlparse(url)
        except ValueError:
            continue
        if parsed.fragment or parsed.query or parsed.params or "\\" in url:
            continue
        if parsed.scheme != "https" or parsed.netloc != "en.wikipedia.org" or not parsed.path.startswith("/wiki/") or parsed.path == "/wiki/":
            continue
        excerpt = " ".join(excerpt.split())[:800]
        if not title.strip() or not excerpt:
            continue
        seen_urls.add(url)
        results.append({
            "title": " ".join(title.split())[:200],
            "url": url,
            "excerpt": excerpt,
        })
        if len(results) == limit:
            break
    return results


class DeepResearchAgent:
    """Retrieves attributable excerpts, avoiding unsupported AI synthesis."""

    def __init__(self, event_bus):
        self._events = event_bus
        self.source_count = 0
        self.denial = None

    def perform_research(self, topic: str, max_steps: int = 3) -> str:
        """Return source-linked excerpts, not invented research findings."""
        self.source_count = 0
        self.denial = None
        topic = topic.strip() if isinstance(topic, str) else ""
        if not topic or len(topic) > 300 or not topic.isprintable() or suspicious(topic) or redact(topic) != topic:
            return "No verified research performed. Provide a topic of 1–300 characters."

        try:
            limit = max(1, min(_MAX_RESULTS, int(max_steps)))
        except (TypeError, ValueError, OverflowError):
            limit = 3
        preview = ApprovalPreview("Send research topic to English Wikipedia", json.dumps(
            {"endpoint": _API, "topic": topic, "maximum_sources": limit}, indent=2, ensure_ascii=True))
        self.denial = check_action("skill:deep_research", preview)
        if self.denial is not None:
            return self.denial["message"]
        try:
            sources = _article_sources(topic, limit)
            if command_cancelled():
                self.denial = cancelled_result()
                return self.denial["message"]
        except (requests.RequestException, ValueError, TypeError) as exc:
            logger.warning("[RESEARCH] Source retrieval unavailable (%s)", type(exc).__name__)
            return (
                "Source retrieval failed. No references were verified, "
                "so Jarvis cannot claim to have researched this topic."
            )

        if not sources:
            return (
                "No attributable encyclopedia excerpts were retrieved. "
                "Jarvis cannot claim that research was completed."
            )

        self.source_count = len(sources)
        lines = [
            f"Limited sourced overview: {topic}",
            "",
            f"Retrieved {self.source_count} Wikipedia article excerpts. "
            "This is NOT a comprehensive web search or independent fact-check.",
            "",
        ]
        for index, source in enumerate(sources, start=1):
            lines.extend([
                f"[{index}] {source['title']}",
                f"Source: {source['url']}",
                f"Excerpt: {source['excerpt']}",
                "",
            ])
        return "\n".join(lines)
