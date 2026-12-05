"""Find presentations on supported sites using Brave Web Search."""

import json
import os
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import Request

from src.http import fetch_text
from src.parser import ADAPTERS


def search_presentations(topic, limit=5):
    topic = topic.strip()
    if not topic:
        raise ValueError("Enter a search topic.")
    if not 1 <= limit <= 20:
        raise ValueError("Search limit must be between 1 and 20.")

    token = os.environ.get("BRAVE_SEARCH_API_KEY", "").strip()
    if not token:
        raise ValueError("Set BRAVE_SEARCH_API_KEY to use topic search.")

    sites = " OR ".join(f"site:{host}" for host in ADAPTERS)
    query = urlencode({"q": f"{topic} ({sites})", "count": 20})
    request = Request(
        f"https://api.search.brave.com/res/v1/web/search?{query}",
        headers={"Accept": "application/json", "X-Subscription-Token": token},
    )
    payload = json.loads(fetch_text(request, "Brave Search"))
    results = []
    seen = set()
    for item in payload.get("web", {}).get("results", []):
        try:
            parts = urlsplit(item.get("url") or "")
        except ValueError:
            continue
        adapter = ADAPTERS.get(parts.netloc.lower())
        url = urlunsplit((parts.scheme, parts.netloc.lower(), parts.path.rstrip("/"), "", ""))
        if adapter is None or url in seen or not adapter.matches(url):
            continue
        seen.add(url)
        results.append({"title": item.get("title") or url, "url": url})
        if len(results) == limit:
            break
    return results
