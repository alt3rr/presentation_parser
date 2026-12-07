"""Find reference reading when the presentation search has no usable results."""

from html.parser import HTMLParser
from urllib.parse import unquote, urlencode, urljoin, urlsplit

from src.http import fetch_document
from src.keywords import topic_terms
from src.translation import RUSSIAN


class ArticleResults(HTMLParser):
    def __init__(self, base):
        super().__init__()
        self.base = base
        self.articles = {}

    def handle_starttag(self, tag, attributes):
        if tag != "a":
            return
        attrs = dict(attributes)
        href, title = attrs.get("href"), attrs.get("title")
        if href and title and href.startswith("/wiki/") and "data-serp-pos" in attrs:
            self.articles[urljoin(self.base, href)] = title


def related_articles(topic):
    language = "ru" if RUSSIAN.search(topic) else "en"
    base = f"https://{language}.wikipedia.org"
    query = urlencode({"search": topic, "title": "Special:Search", "ns0": 1})
    html, final_url = fetch_document(f"{base}/w/index.php?{query}", "Wikipedia", same_origin=True)
    path = unquote(urlsplit(final_url).path)
    if path.startswith("/wiki/") and ":" not in path:
        return [{"url": final_url, "title": path.removeprefix("/wiki/").replace("_", " ")}]

    page = ArticleResults(base)
    page.feed(html)
    page.close()
    framing = {"история", "происхождения", "влияние", "history", "origin", "effects"}
    subject = set(topic_terms(topic)) - framing
    return [
        {"url": url, "title": title}
        for url, title in page.articles.items() if subject.intersection(topic_terms(title))
    ][:3]
