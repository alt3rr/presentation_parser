"""Extract inline HTML and Markdown slides from public Reveal.js presentations."""

from html.parser import HTMLParser
import re
from textwrap import dedent
from urllib.parse import urljoin, urlsplit

from src.http import fetch_document


MARKDOWN_IMAGE = re.compile(r"!\[([^\]]*)\]\(<?([^\s)>]+)>?(?:\s+\"[^\"]*\")?\)")


def markdown_slides(source, separators):
    lines = []
    fence = None
    notes = False
    for line in source.splitlines():
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if marker:
            run = marker[1]
            if fence is None:
                fence = run
            elif run.startswith(fence) and line.strip() == run:
                fence = None
        if fence is None and line.strip() in separators:
            yield "\n".join(lines)
            lines = []
            notes = False
        elif fence is None and line.lstrip().startswith("Note:"):
            notes = True
        elif not notes:
            lines.append(line)
    yield "\n".join(lines)


class RevealPage(HTMLParser):
    def __init__(self, base_url, load_markdown):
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
        self.markdown_tag = None
        self.load_markdown = load_markdown
        self.external_sources = {}
        self.warnings = []

    def handle_starttag(self, tag, attributes):
        if self.ignored_tag:
            return

        attrs = dict(attributes)
        classes = (attrs.get("class") or "").split()

        if (
            self.sections and self.sections[-1]["markdown"] and "data-template" in attrs
            and tag in {"script", "textarea", "template"}
        ):
            self.markdown_tag = tag
            self.set_cdata_mode(tag)
            return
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
                "markdown": "data-markdown" in attrs and not attrs["data-markdown"],
                "external_markdown": bool(attrs.get("data-markdown")),
                "markdown_path": attrs.get("data-markdown"),
                "separators": {"---"} | {
                    attrs[key] for key in ("data-separator", "data-separator-vertical")
                    if re.fullmatch(r"[-=*_]{2,12}", attrs.get(key) or "")
                },
                "template": [],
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
        if tag == self.markdown_tag:
            self.markdown_tag = None
            return
        if self.ignored_tag:
            if tag == self.ignored_tag:
                self.ignored_tag = None
            return
        if tag == "title":
            self.in_title = False
        if tag == "section" and self.sections:
            slide = self.sections.pop()
            if not slide["hidden"] and not slide["has_children"]:
                if slide["markdown"] or slide["external_markdown"]:
                    base = self.base_url
                    content = "".join(slide["template"])
                    if slide["external_markdown"]:
                        content, base = self.read_markdown(slide["markdown_path"])
                    for part in markdown_slides(dedent(content), slide["separators"]):
                        if part.strip():
                            self.add_markdown_slide(part, base)
                else:
                    self.add_slide(" ".join(slide["text"]), slide["images"])
        if tag == "div":
            if self.div_depth == self.deck_depth:
                self.deck_depth = None
            if self.div_depth == self.reveal_depth:
                self.reveal_depth = None
            self.div_depth -= 1

    def handle_data(self, data):
        if self.markdown_tag is not None:
            self.sections[-1]["template"].append(data)
            return
        if self.ignored_tag:
            return
        if self.in_title:
            self.title += data
        if self.sections and not self.sections[-1]["hidden"]:
            self.sections[-1]["text"].append(data)

    def read_markdown(self, path):
        url = urljoin(self.base_url, path)
        source, target = urlsplit(self.base_url), urlsplit(url)
        if (
            self.load_markdown is None
            or (source.scheme, source.netloc.lower()) != (target.scheme, target.netloc.lower())
            or not target.path.lower().endswith((".md", ".markdown"))
        ):
            return "", url
        if url not in self.external_sources and len(self.external_sources) < 4:
            try:
                self.external_sources[url] = self.load_markdown(url)
            except (OSError, ValueError):
                self.external_sources[url] = ("", url)
                self.warnings.append(f"Не удалось загрузить Markdown: {url}")
        return self.external_sources.get(url, ("", url))

    def add_markdown_slide(self, text, base):
        images = []
        for match in MARKDOWN_IMAGE.finditer(text):
            image = urljoin(base, match[2])
            if urlsplit(image).scheme in {"http", "https"}:
                images.append(image)
        text = MARKDOWN_IMAGE.sub(r"\1", text)
        text = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", text)
        self.add_slide(text, images)

    def add_slide(self, text, images):
        self.slides.append({
            "order": len(self.slides) + 1,
            "content": " ".join(text.split()),
            "images": list(dict.fromkeys(images)),
        })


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
    deck = parse_html(url, final_url, html, load_markdown=fetch_markdown)
    if deck is None:
        raise ValueError("No inline Reveal.js slides were found on this page.")
    return deck


def fetch_markdown(url):
    return fetch_document(url, "Reveal.js Markdown", same_origin=True)


def parse_html(url, final_url, html, *, load_markdown=None):
    page = RevealPage(final_url, load_markdown)
    page.feed(html)
    page.close()
    if not page.slides:
        return None
    deck = {
        "source_url": url,
        "title": " ".join(page.title.split()) or "Reveal.js",
        "slides": page.slides,
    }
    if page.warnings:
        deck["warnings"] = page.warnings
    return deck
