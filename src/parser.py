"""Select the presentation adapter for a public URL."""

from html.parser import HTMLParser
import json
import re
from urllib.parse import parse_qsl, urldefrag, urljoin, urlsplit

from src.adapters import pdf, ppt_online, pptx, reveal, speakerdeck, theslide
from src.http import fetch_bytes
from src.ocr import enrich
from src.public_web import fetch_public


PPTX_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
DOCUMENT_TYPES = {PPTX_TYPE, "application/pdf"}
DOCUMENT_EXTENSIONS = (".pdf", ".pptx")
MAX_LINKS = 4
MAX_METADATA = 128 * 1024


def document_link(url):
    address = urlsplit(url)
    if address.path.lower().endswith(DOCUMENT_EXTENSIONS):
        return True
    return any(
        name.lower() in {"file", "filename", "download", "attachment"} and value.lower().endswith(DOCUMENT_EXTENSIONS)
        for name, value in parse_qsl(address.query)
    )


class LinkedDocumentPage(HTMLParser):
    def __init__(self, base_url):
        super().__init__()
        self.base_url = base_url
        self.links = {}
        self.embeds = {}
        self.related = {}
        self.anchor = None
        self.anchor_text = []
        self.metadata = None
        self.metadata_size = 0

    def add_document(self, href, media_type="", filename=""):
        url = self.public_link(href)
        if url and len(self.links) < MAX_LINKS and (
            document_link(url) or media_type.split(";", 1)[0].strip().lower() in DOCUMENT_TYPES
            or filename.lower().endswith(DOCUMENT_EXTENSIONS)
        ):
            self.links[url] = None

    def public_link(self, href):
        if not isinstance(href, str) or not href:
            return None
        try:
            url = urldefrag(urljoin(self.base_url, href)).url
            address = urlsplit(url)
            if address.scheme == "https" and address.hostname and address.username is None and address.port in {None, 443}:
                return url
        except ValueError:
            return None
        return None

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        media_type = attrs.get("type") or ""
        if tag == "script" and media_type.lower() == "application/ld+json":
            self.metadata = []
            self.metadata_size = 0
        if tag == "link" and {"alternate", "enclosure"}.intersection((attrs.get("rel") or "").lower().split()):
            self.add_document(attrs.get("href"), media_type)
        if tag not in {"a", "iframe", "embed", "object"}:
            return
        href = {
            "a": attrs.get("href"), "iframe": attrs.get("data-src") or attrs.get("src"),
            "embed": attrs.get("src"), "object": attrs.get("data"),
        }[tag]
        url = self.public_link(href)
        if not url:
            return
        address = urlsplit(url)
        self.add_document(url, media_type, attrs.get("download") or "")
        supported = url in self.links or speakerdeck.matches(url) or ppt_online.matches(url) or theslide.matches(url)
        if tag != "a" and len(self.embeds) < MAX_LINKS and (
            supported or reveal.matches(url)
            or address.netloc.lower() == urlsplit(self.base_url).netloc.lower()
        ):
            self.embeds[url] = None
        if supported and len(self.links) < MAX_LINKS:
            self.links[url] = None
        if tag == "a" and not supported and address.netloc.lower() == urlsplit(self.base_url).netloc.lower():
            self.anchor = url
            self.anchor_text = []

    def handle_data(self, data):
        if self.metadata is not None:
            self.metadata_size += len(data)
            if self.metadata_size <= MAX_METADATA:
                self.metadata.append(data)
        if self.anchor is not None:
            self.anchor_text.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.metadata is not None:
            if self.metadata_size <= MAX_METADATA:
                self.read_metadata()
            self.metadata = None
        if tag != "a" or self.anchor is None:
            return
        label = " ".join(self.anchor_text)
        path = urlsplit(self.anchor).path
        if len(self.related) < MAX_LINKS and re.search(
            r"slides?|lecture|course.?materials|презентац|слайд|лекци",
            f"{path} {label}", re.IGNORECASE,
        ):
            self.related[self.anchor] = None
        self.anchor = None

    def read_metadata(self):
        try:
            root = json.loads("".join(self.metadata))
        except (ValueError, RecursionError):
            return
        pending = [root]
        while pending and len(self.links) < MAX_LINKS:
            item = pending.pop()
            if isinstance(item, list):
                pending.extend(reversed(item))
            elif isinstance(item, dict):
                media_type = item.get("encodingFormat")
                self.add_document(item.get("contentUrl"), media_type if isinstance(media_type, str) else "")
                pending.extend(reversed(item.values()))


class PresentationNotFound(ValueError):
    def __init__(self, links=(), message="No supported presentation structure was found at this URL.", *, documents=()):
        super().__init__(message)
        self.links = links
        self.documents = tuple(documents)


def parse_presentation(url, *, follow_embeds=True):
    source = urlsplit(url)
    if source.scheme != "https" or not source.netloc:
        raise ValueError("Expected a public HTTPS presentation URL.")

    if source.netloc.lower() == "speakerdeck.com":
        return enrich(speakerdeck.parse(url))
    if reveal.matches(url):
        html, final_url = reveal.fetch_document(url, "Reveal.js", same_origin=True)
        return parse_html_page(url, final_url, html, reveal.fetch_markdown, follow_embeds, known_reveal=True)
    if source.netloc.lower() == "github.com" and source.path.lower().endswith((".pptx", ".pdf")) and "/blob/" in source.path:
        url = "https://raw.githubusercontent.com" + source.path.replace("/blob/", "/", 1)
    if source.netloc.lower() == "upload.wikimedia.org" and source.path.lower().endswith(".pdf"):
        body, headers, final_url = fetch_bytes(url, "Wikimedia Commons", same_origin=True)
    else:
        body, headers, final_url = fetch_public(url)
    if body.startswith(b"PK\x03\x04") or headers.get_content_type() == PPTX_TYPE:
        return pptx.parse_bytes(body, final_url)
    if body.startswith(b"%PDF-") or headers.get_content_type() == "application/pdf":
        return pdf.parse_bytes(body, final_url)
    if headers.get_content_type() in {"text/html", "application/xhtml+xml"} or body[:256].lstrip().lower().startswith(
        (b"<!doctype html", b"<html")
    ):
        html = body.decode(headers.get_content_charset() or "utf-8", errors="replace")
        return parse_html_page(final_url, final_url, html, fetch_public_markdown, follow_embeds)
    raise PresentationNotFound()


def fetch_public_markdown(url):
    body, headers, final_url = fetch_public(url, same_origin=True, max_bytes=1024 * 1024)
    return body.decode(headers.get_content_charset() or "utf-8"), final_url


def parse_html_page(url, final_url, html, load_markdown, follow_embeds, *, known_reveal=False):
    if ppt_online.matches(final_url):
        deck = ppt_online.parse_html(final_url, html)
        if deck is not None:
            return deck
    if theslide.matches(final_url):
        deck = theslide.parse_html(final_url, html)
        if deck is not None:
            return deck
    deck = reveal.parse_html(url, final_url, html, load_markdown=load_markdown)
    if deck is not None:
        if not known_reveal:
            host = urlsplit(final_url).netloc.lower()
            for slide in deck["slides"]:
                slide["images"] = [image for image in slide["images"]
                                   if urlsplit(image).scheme == "https"
                                   and urlsplit(image).netloc.lower() == host]
        return enrich(deck)
    page = LinkedDocumentPage(final_url)
    page.feed(html)
    page.close()
    if follow_embeds:
        for embedded in page.embeds:
            if embedded in {urldefrag(url).url, urldefrag(final_url).url}:
                continue
            try:
                deck = parse_presentation(embedded, follow_embeds=False)
            except (OSError, ValueError):
                continue
            deck["embedded_from"] = url
            return deck
    links = tuple(dict.fromkeys((*page.links, *page.embeds, *page.related)))[:MAX_LINKS]
    if known_reveal:
        raise PresentationNotFound(links, "No inline Reveal.js slides were found on this page.", documents=page.links)
    raise PresentationNotFound(links, documents=page.links)
