"""Discover candidate presentations using a public web search result page."""

import base64
import binascii
from html.parser import HTMLParser
import json
import re
from urllib.parse import parse_qs, unquote, urlencode, urldefrag, urlsplit

from src.adapters import reveal, speakerdeck
from src.http import fetch_document
from src.keywords import topic_patterns
from src.parser import parse_presentation


MAX_PROBES = 6
MAX_REPOSITORIES = 3


def result_url(href):
    parsed = urlsplit(href)
    if parsed.hostname == "www.bing.com" and parsed.path == "/ck/a":
        wrapped = parse_qs(parsed.query).get("u", [""])[0]
        if not wrapped.startswith("a1"):
            return None
        payload = wrapped[2:]
        try:
            href = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)).decode("utf-8")
        except (binascii.Error, ValueError):
            return None
        parsed = urlsplit(href)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return None
    return urldefrag(href).url


class SearchResults(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_heading = False
        self.href = None
        self.title = []
        self.items = {}

    def handle_starttag(self, tag, attributes):
        if tag == "h2":
            self.in_heading = True
        elif tag == "a" and self.in_heading:
            self.href = dict(attributes).get("href")
            self.title = []

    def handle_data(self, data):
        if self.href:
            self.title.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href:
            try:
                url = result_url(self.href)
            except ValueError:
                url = None
            if url:
                self.items.setdefault(url, " ".join(" ".join(self.title).split()))
            self.href = None
        elif tag == "h2":
            self.in_heading = False


def presentation_hint(url, title):
    path = urlsplit(url).path.lower()
    label = f"{path} {title.casefold()}"
    return (
        speakerdeck.matches(url)
        or reveal.matches(url)
        or any(hint in label for hint in ("slides", "slide deck", "presentation", "pptx", "презентац", "слайд"))
    )


def bing_candidates(query):
    page = SearchResults()
    query_string = urlencode({"q": f"{query} slides presentation", "setlang": "en-US"})
    html, _ = fetch_document("https://www.bing.com/search?" + query_string, "Web search", same_origin=True)
    page.feed(html)
    page.close()
    return [url for url, title in page.items.items() if presentation_hint(url, title)]


class GitHubPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.payload = None
        self.repositories = []
        self.links = {}

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "script" and attrs.get("data-target") == "react-app.embeddedData":
            self.payload = []
        if tag == "a":
            href = attrs.get("href") or ""
            if re.fullmatch(r"/[\w.-]+/[\w.-]+/blob/[^?#]+\.pptx", href, re.IGNORECASE):
                self.links[href] = None

    def handle_data(self, data):
        if self.payload is not None:
            self.payload.append(data)

    def handle_endtag(self, tag):
        if tag != "script" or self.payload is None:
            return
        try:
            data = json.loads("".join(self.payload))
        except ValueError:
            self.payload = None
            return
        self.payload = None
        payload = data.get("payload", {})
        route = payload.get("blackbirdSearchRoute", payload)
        for item in route.get("results", []):
            repo = item.get("repo", {}).get("repository", {})
            owner, name = repo.get("owner_login", ""), repo.get("name", "")
            if item.get("public") and re.fullmatch(r"[\w.-]+/[\w.-]+", f"{owner}/{name}"):
                self.repositories.append(f"/{owner}/{name}")


def github_candidates(query):
    page = GitHubPage()
    query_string = urlencode({"q": f"{query} slides", "type": "repositories"})
    html, _ = fetch_document("https://github.com/search?" + query_string, "GitHub", same_origin=True)
    page.feed(html)
    page.close()
    patterns = topic_patterns(query)
    for repo in page.repositories[:MAX_REPOSITORIES]:
        try:
            html, _ = fetch_document("https://github.com" + repo, "GitHub", same_origin=True)
        except OSError:
            continue
        repo_page = GitHubPage()
        repo_page.feed(html)
        repo_page.close()
        prefix = repo + "/blob/"
        files = [href for href in repo_page.links if href.startswith(prefix)]
        files.sort(key=lambda href: -sum(
            bool(pattern.search(unquote(href.rsplit("/", 1)[-1]))) for pattern in patterns
        ))
        for href in files:
            yield "https://raw.githubusercontent.com" + repo + "/" + href.removeprefix(prefix)


def web_presentations(query, limit, *, exclude=()):
    discovered = []
    seen = set(exclude)
    attempted = set(exclude)
    errors = []
    patterns = topic_patterns(query)
    for provider in (bing_candidates, github_candidates):
        try:
            probes = 0
            for url in provider(query):
                if url in attempted:
                    continue
                attempted.add(url)
                probes += 1
                try:
                    deck = parse_presentation(url)
                except (OSError, ValueError):
                    pass
                else:
                    filename = unquote(urlsplit(deck["source_url"]).path.rsplit("/", 1)[-1])
                    title = filename if deck.get("format") == "pptx" else deck["title"]
                    text = "\n".join([title, *(slide["content"] for slide in deck["slides"])])
                    hits = sum(bool(pattern.search(text)) for pattern in patterns)
                    if hits and hits * 2 >= len(patterns) and deck["source_url"] not in seen:
                        seen.add(deck["source_url"])
                        discovered.append(deck)
                if len(discovered) >= limit:
                    return discovered
                if probes >= MAX_PROBES:
                    break
        except OSError as error:
            errors.append(str(error))
    if errors and not discovered:
        raise OSError("; ".join(errors))
    return discovered
