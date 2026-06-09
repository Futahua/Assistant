"""Search provider abstraction with normalized SearchResult output."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str


async def web_search(query: str, config: Any, max_results: int = 5) -> list[SearchResult]:
    """Dispatch to the configured search provider."""
    provider = getattr(config, "agent_search_provider", "duckduckgo")
    if provider == "serpapi":
        return await _search_serpapi(query, config, max_results)
    elif provider == "google_cse":
        return await _search_google_cse(query, config, max_results)
    else:
        return await _search_duckduckgo(query, max_results)


async def _search_duckduckgo(query: str, max_results: int = 5) -> list[SearchResult]:
    """DuckDuckGo Lite API — no API key needed."""
    url = f"https://lite.duckduckgo.com/lite/?q={urllib.parse.quote(query)}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        resp = await asyncio.to_thread(urllib.request.urlopen, req, timeout=10)
        html = resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        logger.warning("DuckDuckGo search failed: %s", e)
        return []

    rows = re.findall(r'<tr[^>]*>.*?<td[^>]*class=[\'"]result-snippet[\'\"][^>]*>(.*?)</td>', html, re.DOTALL)
    links = re.findall(r'<a[^>]*href="((?:https?:)?//[^"]+)"[^>]*>(.*?)</a>', html)
    results = []
    for i in range(min(len(links), len(rows), max_results)):
        raw_url = links[i][0]
        title = re.sub(r'<[^>]+>', '', links[i][1]).strip()
        snippet = re.sub(r'<[^>]+>', '', rows[i]).strip()
        if not title:
            continue
        # Decode DuckDuckGo redirect URLs: //duckduckgo.com/l/?uddg=<encoded_url>
        qs = urllib.parse.urlparse(raw_url).query
        params = urllib.parse.parse_qs(qs)
        url = params.get("uddg", [raw_url])[0] if "uddg" in params else raw_url
        if url.startswith("//"):
            url = "https:" + url
        results.append(SearchResult(title=title, url=url, snippet=snippet))
    return results


async def _search_serpapi(query: str, config: Any, max_results: int = 5) -> list[SearchResult]:
    """SerpAPI search."""
    api_key = getattr(config, "agent_search_api_key", "")
    if not api_key:
        logger.warning("SerpAPI key not configured")
        return []
    params = urllib.parse.urlencode({
        "q": query, "api_key": api_key, "num": min(max_results, 10),
        "engine": "google",
    })
    try:
        req = urllib.request.Request(f"https://serpapi.com/search?{params}")
        resp = await asyncio.to_thread(urllib.request.urlopen, req, timeout=10)
        data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        logger.warning("SerpAPI search failed: %s", e)
        return []
    results = []
    for item in data.get("organic_results", [])[:max_results]:
        results.append(SearchResult(
            title=item.get("title", ""),
            url=item.get("link", ""),
            snippet=item.get("snippet", ""),
        ))
    return results


async def _search_google_cse(query: str, config: Any, max_results: int = 5) -> list[SearchResult]:
    """Google Custom Search API."""
    api_key = getattr(config, "agent_search_api_key", "")
    cse_id = getattr(config, "agent_search_cse_id", "")
    if not api_key or not cse_id:
        logger.warning("Google CSE key or engine ID not configured")
        return []
    params = urllib.parse.urlencode({
        "q": query, "key": api_key, "cx": cse_id, "num": min(max_results, 10),
    })
    try:
        req = urllib.request.Request(f"https://www.googleapis.com/customsearch/v1?{params}")
        resp = await asyncio.to_thread(urllib.request.urlopen, req, timeout=10)
        data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        logger.warning("Google CSE search failed: %s", e)
        return []
    results = []
    for item in data.get("items", [])[:max_results]:
        results.append(SearchResult(
            title=item.get("title", ""),
            url=item.get("link", ""),
            snippet=item.get("snippet", ""),
        ))
    return results
