"""HTTP fetch + content extraction without browser launch."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)


async def extract_url(url: str, max_chars: int = 5000) -> str:
    """Fetch a URL and return its content as text.

    Content-Type detection (deterministic, no heuristics):
      text/html       -> markdown conversion
      application/json -> formatted JSON text
      text/plain      -> raw text
      application/xml -> raw XML text
      application/pdf -> unsupported format
      everything else -> unsupported format
    """
    req = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0 (compatible; RoketBot/1.0)"}
    )
    try:
        resp = await asyncio.to_thread(urllib.request.urlopen, req, timeout=15)
    except Exception as e:
        return f"extract error: {e}"

    content_type = resp.headers.get("Content-Type", "").lower().split(";")[0].strip()
    raw = resp.read()

    if content_type == "text/html":
        text = raw.decode("utf-8", errors="replace")
        return html_to_markdown(text, max_chars)
    elif content_type == "application/json":
        try:
            parsed = json.loads(raw)
            return json.dumps(parsed, indent=2, ensure_ascii=False)[:max_chars]
        except json.JSONDecodeError:
            return raw.decode("utf-8", errors="replace")[:max_chars]
    elif content_type == "text/plain":
        return raw.decode("utf-8", errors="replace")[:max_chars]
    elif content_type in ("application/xml", "text/xml"):
        return raw.decode("utf-8", errors="replace")[:max_chars]
    elif content_type == "application/pdf":
        return "unsupported format: PDF extraction is not available"
    else:
        return f"unsupported format: {content_type}"


def html_to_markdown(html: str, max_chars: int = 5000) -> str:
    """Convert HTML to plain text / lightweight markdown."""
    try:
        import html2text
        converter = html2text.HTML2Text()
        converter.body_width = 0
        converter.ignore_links = False
        converter.ignore_images = True
        text = converter.handle(html)
    except ImportError:
        text = _strip_html(html)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > max_chars:
        text = text[:max_chars] + "\n[...truncated]"
    return text


def _strip_html(html: str) -> str:
    """Fallback tag-stripping when html2text is not installed."""
    text = re.sub(r"<script[^>]*>.*?</script>", "", html, flags=re.DOTALL)
    text = re.sub(r"<style[^>]*>.*?</style>", "", text, flags=re.DOTALL)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p>", "\n\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(h[1-6]|div|li)>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"&[a-zA-Z]+;", lambda m: {
        "&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"',
        "&apos;": "'", "&nbsp;": " ",
    }.get(m.group(0), " "), text)
    return text
