"""Select the presentation adapter for a public URL."""

from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlsplit

from src.adapters import pdf, pptx, reveal, speakerdeck
from src.ocr import enrich
from src.public_web import fetch_public


PPTX_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
MAX_LINKS = 4


class LinkedDocumentPage(HTMLParser):
    def __init__(self, base_url):
        super().__init__()
        self.base_url = base_url
        self.links = {}

    def handle_starttag(self, tag, attributes):
        if tag not in {"a", "iframe"} or len(self.links) >= MAX_LINKS:
            return
        href = dict(attributes).get("src" if tag == "iframe" else "href")
        if not href:
            return
        try:
            url = urldefrag(urljoin(self.base_url, href)).url
            address = urlsplit(url)
        except ValueError:
            return
        if address.scheme == "https" and (
            address.path.lower().endswith((".pdf", ".pptx"))
            or speakerdeck.matches(url)
            or tag == "iframe" and reveal.matches(url)
        ):
            self.links[url] = None


class PresentationNotFound(ValueError):
    def __init__(self, links=()):
        super().__init__("No supported presentation structure was found at this URL.")
        self.links = links


def parse_presentation(url):
    source = urlsplit(url)
    if source.scheme != "https" or not source.netloc:
        raise ValueError("Expected a public HTTPS presentation URL.")

    if source.netloc.lower() == "speakerdeck.com":
        return enrich(speakerdeck.parse(url))
    if reveal.matches(url):
        return enrich(reveal.parse(url))
    if source.netloc.lower() == "github.com" and source.path.lower().endswith((".pptx", ".pdf")) and "/blob/" in source.path:
        url = "https://raw.githubusercontent.com" + source.path.replace("/blob/", "/", 1)
    body, headers, final_url = fetch_public(url)
    if body.startswith(b"PK\x03\x04") or headers.get_content_type() == PPTX_TYPE:
        return pptx.parse_bytes(body, final_url)
    if body.startswith(b"%PDF-") or headers.get_content_type() == "application/pdf":
        return pdf.parse_bytes(body, final_url)
    if headers.get_content_type() in {"text/html", "application/xhtml+xml"}:
        html = body.decode(headers.get_content_charset() or "utf-8", errors="replace")
        deck = reveal.parse_html(final_url, final_url, html)
        if deck is not None:
            host = urlsplit(final_url).netloc.lower()
            for slide in deck["slides"]:
                slide["images"] = [image for image in slide["images"]
                                   if urlsplit(image).scheme == "https"
                                   and urlsplit(image).netloc.lower() == host]
            return enrich(deck)
        page = LinkedDocumentPage(final_url)
        page.feed(html)
        page.close()
        raise PresentationNotFound(tuple(page.links))
    raise PresentationNotFound()
