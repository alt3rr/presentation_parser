"""Read the slide transcript published on a public PPT Online deck page."""

from html.parser import HTMLParser
import re
from urllib.parse import urlsplit


HOSTS = {"ppt-online.org", "en.ppt-online.org"}
MAX_SLIDES = 300


def matches(url):
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.netloc.lower() in HOSTS and bool(re.fullmatch(r"/[0-9]+/?", parts.path))


class DeckTranscript(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = []
        self.in_title = False
        self.depth = 0
        self.slides = []
        self.previews = {}
        self.slide = None
        self.in_heading = False

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "h1":
            self.in_title = True
        if tag == "div":
            if self.depth or attrs.get("id") == "dump-body":
                self.depth += 1
        if tag == "h2" and self.depth:
            if len(self.slides) >= MAX_SLIDES:
                raise ValueError("Слишком много слайдов в опубликованной расшифровке.")
            self.slide = []
            self.slides.append(self.slide)
            self.in_heading = True
        if tag == "a" and self.in_heading:
            href = attrs.get("href") or ""
            if re.fullmatch(
                r"https://cf[0-9]*\.ppt-online\.org/files[0-9]*/slide/[a-zA-Z0-9/_-]+/slide-[0-9]+\.(?:jpg|jpeg|png|webp)",
                href,
            ):
                self.previews.setdefault(len(self.slides), href)
        if tag == "br" and self.slide is not None:
            self.slide.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.slide is not None:
            self.slide.append(data)

    def handle_endtag(self, tag):
        if tag == "h1":
            self.in_title = False
        if tag == "h2" and self.slide is not None:
            self.in_heading = False
            self.slide.append("\n")
        if tag == "div" and self.depth:
            self.depth -= 1
            if not self.depth:
                self.slide = None
                self.in_heading = False


def parse_html(url, html):
    page = DeckTranscript()
    page.feed(html)
    page.close()
    title = " ".join("".join(page.title).split())
    if not title or not page.slides:
        return None
    slides = []
    for order, parts in enumerate(page.slides, start=1):
        content = re.sub(r"^\s*\d+\.\s*", "", "".join(parts)).strip()
        slides.append({"order": order, "content": content, "images": [], "preview_url": page.previews.get(order)})
    return {"source_url": url, "title": title, "format": "ppt-online", "slides": slides}
