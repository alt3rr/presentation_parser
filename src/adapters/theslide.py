"""Read the public slide transcript from TheSlide presentation pages."""

from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit


HOST = "theslide.ru"
MAX_SLIDES = 300


def matches(url):
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.netloc.lower() == HOST and bool(
        re.fullmatch(r"/[a-z0-9-]+/[a-z0-9_-]+/?", parts.path)
    )


class DeckPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = []
        self.in_title = False
        self.slides = {}
        self.previews = {}
        self.order = None
        self.slide = None
        self.depth = 0
        self.text_depth = None
        self.in_heading = False

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "h1":
            self.in_title = True
        if tag == "div":
            if self.depth:
                self.depth += 1
                if "text" in (attrs.get("class") or "").split():
                    self.text_depth = self.depth
            elif "descrip" in (attrs.get("class") or "").split():
                match = re.fullmatch(r"slide([1-9][0-9]{0,2})", attrs.get("id") or "")
                if match and int(match[1]) <= MAX_SLIDES:
                    self.depth = 1
                    self.order = int(match[1])
                    self.slide = self.slides.setdefault(self.order, [])
        if self.slide is not None:
            if tag == "a" and attrs.get("data-fancybox") == "slides":
                href = attrs.get("href") or ""
                if re.fullmatch(r"/img/(?:thumbs|tmb)/(?:[a-zA-Z0-9/_-]+)\.(?:jpg|jpeg|png|webp)", href):
                    self.previews.setdefault(self.order, href)
            if tag == "h2":
                self.in_heading = True
            if tag == "br" and (self.in_heading or self.text_depth is not None):
                self.slide.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.slide is not None and (self.in_heading or self.text_depth is not None):
            self.slide.append(data)

    def handle_endtag(self, tag):
        if tag == "h1":
            self.in_title = False
        if tag == "h2" and self.in_heading:
            self.in_heading = False
            self.slide.append("\n")
        if tag == "h3" and self.text_depth is not None:
            self.slide.append("\n")
        if tag == "div" and self.depth:
            if self.depth == self.text_depth:
                self.text_depth = None
            self.depth -= 1
            if not self.depth:
                self.slide = None
                self.in_heading = False


def parse_html(url, html):
    page = DeckPage()
    page.feed(html)
    page.close()
    title = " ".join("".join(page.title).split())
    if not title or not page.slides:
        return None
    slides = []
    for order, parts in sorted(page.slides.items()):
        raw = re.sub(r"^\s*Слайд\s+" + str(order) + r"\s*", "", "".join(parts), flags=re.IGNORECASE)
        content = "\n".join(line.strip() for line in raw.splitlines() if line.strip())
        preview = page.previews.get(order)
        slides.append({
            "order": order, "content": content, "images": [],
            "preview_url": urljoin(url, preview) if preview else None,
        })
    return {"source_url": url, "title": title, "format": "theslide", "slides": slides}
