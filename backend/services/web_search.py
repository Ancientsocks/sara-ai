"""Keyless web search for external knowledge.

Uses DuckDuckGo's HTML endpoint, which needs no API key or paid account. Results
are returned as short excerpts with their source URLs so a model can tell
document-derived information apart from web-derived information. Network errors
return a clear failure message and never pretend a search ran.
"""

from __future__ import annotations

import html
import logging
import re
from typing import Any, Dict, List
from urllib.parse import parse_qs, unquote, urlparse

import httpx

logger = logging.getLogger("sara.web_search")

SEARCH_URL = "https://html.duckduckgo.com/html/"
_LINK = re.compile(
    r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
    re.I | re.S,
)
_SNIPPET = re.compile(
    r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>',
    re.I | re.S,
)
_TAGS = re.compile(r"<[^>]+>")


def _clean(value: str) -> str:
    text = html.unescape(_TAGS.sub(" ", value or ""))
    return " ".join(text.split())


def _target_url(href: str) -> str:
    value = html.unescape(href or "").strip()
    if value.startswith("//"):
        value = "https:" + value
    parsed = urlparse(value)
    if "duckduckgo.com" in (parsed.hostname or "") and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg")
        if target:
            return unquote(target[0])
    return value


def parse_results(body: str, max_results: int = 5) -> List[Dict[str, str]]:
    links = list(_LINK.finditer(body or ""))
    snippets = [_clean(match.group(1)) for match in _SNIPPET.finditer(body or "")]
    results: List[Dict[str, str]] = []
    for index, match in enumerate(links[:max_results]):
        title = _clean(match.group(2))
        url = _target_url(match.group(1))
        if not title or not url.startswith(("http://", "https://")):
            continue
        results.append(
            {
                "title": title,
                "url": url,
                "snippet": snippets[index] if index < len(snippets) else "",
            }
        )
    return results


async def search(query: str, *, max_results: int = 5, timeout: float = 8.0) -> Dict[str, Any]:
    """Search the web for ``query`` and return a small result list."""

    clean_query = " ".join((query or "").split())[:300]
    if not clean_query:
        return {"ok": False, "results": [], "message": "The search query was empty."}
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36"
        )
    }
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            response = await client.post(
                SEARCH_URL, data={"q": clean_query}, headers=headers
            )
        if response.status_code >= 400:
            return {
                "ok": False,
                "results": [],
                "message": f"Web search failed (HTTP {response.status_code}).",
            }
        results = parse_results(response.text, max_results=max_results)
        if not results:
            return {
                "ok": False,
                "results": [],
                "message": "Web search returned no results.",
            }
        return {"ok": True, "results": results, "message": ""}
    except Exception as exc:  # noqa: BLE001 - network failures are reported, not raised
        logger.warning("Web search failed: %s", exc)
        return {
            "ok": False,
            "results": [],
            "message": "Web search could not be reached right now.",
        }


def format_results(query: str, payload: Dict[str, Any]) -> str:
    if not payload.get("ok"):
        reason = payload.get("message") or "Web search failed."
        return f"Web search did not run for '{query}'. Reason: {reason}"
    lines = [f"Web search results for '{query}' (DuckDuckGo):"]
    for index, item in enumerate(payload.get("results") or [], start=1):
        snippet = item.get("snippet") or ""
        lines.append(f"{index}. {item.get('title')}\n   {snippet}\n   Source: {item.get('url')}")
    return "\n".join(lines)


# Queries where the user explicitly asks for live web information in text chat.
SEARCH_INTENT = re.compile(
    r"\b("
    r"search\s+(?:online|the\s+web|the\s+internet|for\s+.+\s+online)|"
    r"look\s+(?:it\s+|this\s+)?up\s+online|"
    r"web\s+search|"
    r"google\s+(?:it|this|for)|"
    r"find\s+.+\s+online|"
    r"latest\s+(?:news|information|updates)|"
    r"current\s+(?:information|news|data)|"
    r"recent\s+(?:information|news)"
    r")\b",
    re.I,
)
