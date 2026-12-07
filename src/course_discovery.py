"""Discover lecture documents via the public MIT OpenCourseWare course index."""

from html.parser import HTMLParser
import re
from urllib.parse import unquote, urldefrag, urljoin, urlsplit
from xml.etree import ElementTree

from src.http import fetch_document
from src.keywords import topic_patterns, topic_terms


BASE = "https://ocw.mit.edu/"
SITEMAP = BASE + "sitemap.xml"
MAX_COURSES = 4
MAX_LECTURE_LISTS = 2
MAX_RESOURCES = 3


class CourseLinks(HTMLParser):
    def __init__(self, base):
        super().__init__()
        self.base = base
        self.links = {}
        self.row_text = None
        self.row_links = {}
        self.anchor = None
        self.label = []

    def handle_starttag(self, tag, attributes):
        if tag == "tr":
            self.row_text = []
            self.row_links = {}
        if tag == "a":
            href = dict(attributes).get("href")
            self.anchor = same_host_url(self.base, href) if href else None
            self.label = []

    def handle_data(self, data):
        if self.row_text is not None:
            self.row_text.append(data)
        if self.anchor:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.anchor:
            links = self.row_links if self.row_text is not None else self.links
            links[self.anchor] = " ".join(self.label)
            self.anchor = None
        if tag == "tr" and self.row_text is not None:
            context = " ".join(self.row_text)
            for url, label in self.row_links.items():
                self.links[url] = f"{label} {context}"
            self.row_text = None


def same_host_url(base, href):
    try:
        url = urldefrag(urljoin(base, href)).url
        address = urlsplit(url)
    except ValueError:
        return None
    if address.scheme == "https" and address.netloc == "ocw.mit.edu":
        return url
    return None


def sitemap_links(url):
    xml, _ = fetch_document(url, "MIT OpenCourseWare", same_origin=True)
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as error:
        raise OSError("MIT OpenCourseWare вернул некорректный sitemap.") from error
    return [
        target for node in root.findall(".//{*}loc")
        if node.text and (target := same_host_url(url, node.text.strip()))
    ]


def page_links(url):
    html, final_url = fetch_document(url, "MIT OpenCourseWare", same_origin=True)
    page = CourseLinks(final_url)
    page.feed(html)
    page.close()
    return page.links


def course_candidates(query):
    patterns = topic_patterns(query)
    words = topic_terms(query)
    courses = []
    for url in sitemap_links(SITEMAP):
        if not urlsplit(url).path.startswith("/courses/") or not url.endswith("/sitemap.xml"):
            continue
        slug = unquote(urlsplit(url).path.split("/")[2]).replace("-", " ")
        score = 4 * sum(bool(pattern.search(slug)) for pattern in patterns)
        score += sum(bool(re.search(rf"\b{re.escape(word)}\b", slug, re.IGNORECASE)) for word in words)
        if score:
            courses.append((score, url))

    for _, course in sorted(courses, key=lambda match: -match[0])[:MAX_COURSES]:
        try:
            pages = sitemap_links(course)
        except OSError:
            continue
        lists = [
            url for url in pages if any(segment in urlsplit(url).path for segment in ("/pages/", "/resources/"))
            and any(word in urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
                    for word in ("lecture-slide", "lecture-note", "lecture-material", "lecture-summary"))
        ]
        lists.sort(key=lambda url: "slide" not in url)
        for listing in lists[:MAX_LECTURE_LISTS]:
            try:
                links = page_links(listing)
            except OSError:
                continue
            resources = [
                (url, label) for url, label in links.items()
                if url != listing and (
                    "/resources/" in url or urlsplit(url).path.lower().endswith((".pdf", ".pptx"))
                )
            ]
            resources.sort(key=lambda item: (
                -sum(bool(pattern.search(item[1])) for pattern in patterns),
                not item[0].lower().endswith((".pdf", ".pptx")),
            ))
            for url, label in resources[:MAX_RESOURCES]:
                if urlsplit(url).path.lower().endswith((".pdf", ".pptx")):
                    yield url
                    continue
                try:
                    links = page_links(url)
                except OSError:
                    continue
                for target in links:
                    if urlsplit(target).path.lower().endswith((".pdf", ".pptx")):
                        yield target
