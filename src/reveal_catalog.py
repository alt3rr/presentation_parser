"""Discover linked Reveal.js presentations from a public index page."""

from html.parser import HTMLParser
from pathlib import PurePosixPath
from urllib.parse import urldefrag, urljoin, urlsplit

from src.adapters import reveal
from src.http import fetch_document
from src.ocr import enrich


MAX_LINKED_PAGES = 16


class IndexPage(HTMLParser):
    def __init__(self, base_url):
        super().__init__()
        self.base_url = base_url
        self.host = urlsplit(base_url).netloc.lower()
        self.embeds = {}
        self.links = {}

    def handle_starttag(self, tag, attributes):
        if tag not in {"a", "iframe"}:
            return

        attrs = dict(attributes)
        href = attrs.get("src" if tag == "iframe" else "href")
        if not href:
            return

        url, _ = urldefrag(urljoin(self.base_url, href))
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc.lower() != self.host:
            return
        if PurePosixPath(parts.path).suffix.lower() not in {"", ".htm", ".html"}:
            return

        entries = self.embeds if tag == "iframe" else self.links
        entries[url] = None

    def candidates(self):
        directory = urlsplit(self.base_url).path.rsplit("/", 1)[0] + "/"
        nearby = [url for url in self.links if urlsplit(url).path.startswith(directory)]
        return dict.fromkeys([*self.embeds, *nearby, *self.links])


def discover_site(seed, limit, is_cached):
    if not reveal.matches(seed):
        raise ValueError("Укажи HTTPS-страницу на GitHub Pages или revealjs.com.")
    if not 1 <= limit <= 20:
        raise ValueError("Число презентаций должно быть от 1 до 20.")

    seed = urldefrag(seed).url
    html, final_url = fetch_document(seed, "Reveal.js collection", same_origin=True)
    deck = reveal.parse_html(final_url, final_url, html, load_markdown=reveal.fetch_markdown)
    if deck is not None:
        return ([] if is_cached(final_url) else [enrich(deck)]), []

    page = IndexPage(final_url)
    page.feed(html)
    page.close()

    visited = {seed, final_url}
    decks = []
    errors = []
    checked = 0
    for url in page.candidates():
        if len(decks) >= limit or checked >= MAX_LINKED_PAGES:
            break
        if url in visited or is_cached(url):
            continue
        visited.add(url)
        checked += 1
        try:
            html, final_url = fetch_document(url, "Reveal.js collection", same_origin=True)
        except (OSError, ValueError) as error:
            errors.append({"url": url, "error": str(error)})
            continue
        if final_url != url and (final_url in visited or is_cached(final_url)):
            continue
        visited.add(final_url)
        deck = reveal.parse_html(final_url, final_url, html, load_markdown=reveal.fetch_markdown)
        if deck is not None:
            decks.append(enrich(deck))
    return decks, errors
