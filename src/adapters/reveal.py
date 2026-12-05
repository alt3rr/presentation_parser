"""Extract inline HTML slides from public Reveal.js presentations."""

from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit

from src.http import fetch_document


class RevealPage(HTMLParser):
    def __init__(self, base_url):
        super().__init__()
        self.base_url = base_url
        self.title = ""
        self.slides = []
        self.div_depth = 0
        self.reveal_depth = None
        self.deck_depth = None
        self.sections = []
        self.ignored_tag = None
        self.in_title = False

    def handle_starttag(self, tag, attributes):
        if self.ignored_tag:
            return

        attrs = dict(attributes)
        classes = (attrs.get("class") or "").split()

        if tag in {"script", "style", "template"} or (tag == "aside" and "notes" in classes):
            self.ignored_tag = tag
            return
        if tag == "title":
            self.in_title = True
        if tag == "div":
            self.div_depth += 1
            if self.reveal_depth is None and "reveal" in classes:
                self.reveal_depth = self.div_depth
            elif self.reveal_depth is not None and self.deck_depth is None and "slides" in classes:
                self.deck_depth = self.div_depth
        if self.deck_depth is None:
            return

        if tag == "section":
            parent = self.sections[-1] if self.sections else None
            if parent:
                parent["has_children"] = True
            hidden = "hidden" in attrs or attrs.get("data-visibility") == "hidden"
            self.sections.append({
                "text": [],
                "images": [],
                "has_children": False,
                "hidden": hidden or bool(parent and parent["hidden"]),
            })
        if not self.sections or self.sections[-1]["hidden"]:
            return
        if tag == "img":
            source = attrs.get("data-src") or attrs.get("src")
            if source:
                image = urljoin(self.base_url, source)
                if urlsplit(image).scheme in {"http", "https"}:
                    self.sections[-1]["images"].append(image)

    def handle_endtag(self, tag):
        if self.ignored_tag:
            if tag == self.ignored_tag:
                self.ignored_tag = None
            return
        if tag == "title":
            self.in_title = False
        if tag == "section" and self.sections:
            slide = self.sections.pop()
            if not slide["hidden"] and not slide["has_children"]:
                self.slides.append({
                    "order": len(self.slides) + 1,
                    "content": " ".join(" ".join(slide["text"]).split()),
                    "images": list(dict.fromkeys(slide["images"])),
                })
        if tag == "div":
            if self.div_depth == self.deck_depth:
                self.deck_depth = None
            if self.div_depth == self.reveal_depth:
                self.reveal_depth = None
            self.div_depth -= 1

    def handle_data(self, data):
        if self.ignored_tag:
            return
        if self.in_title:
            self.title += data
        if self.sections and not self.sections[-1]["hidden"]:
            self.sections[-1]["text"].append(data)


def matches(url):
    address = urlsplit(url)
    return address.scheme == "https" and (
        address.netloc.lower() == "revealjs.com"
        or re.fullmatch(r"[a-z0-9][a-z0-9-]*\.github\.io", address.netloc.lower()) is not None
    )


def parse(url):
    if not matches(url):
        raise ValueError("Expected a Reveal.js page on GitHub Pages or revealjs.com.")
    html, final_url = fetch_document(url, "Reveal.js", same_origin=True)
    deck = parse_html(url, final_url, html)
    if deck is None:
        raise ValueError("No inline Reveal.js slides were found on this page.")
    return deck


def parse_html(url, final_url, html):
    page = RevealPage(final_url)
    page.feed(html)
    page.close()
    if not page.slides:
        return None
    return {
        "source_url": url,
        "title": " ".join(page.title.split()) or "Reveal.js",
        "slides": page.slides,
    }
