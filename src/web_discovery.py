"""Discover candidate presentations using a public web search result page."""

import base64
import binascii
from collections import Counter, deque
from html.parser import HTMLParser
import json
from pathlib import PurePosixPath
import re
from urllib.parse import parse_qs, unquote, urlencode, urldefrag, urlsplit

from src.adapters import reveal, speakerdeck
from src.course_discovery import course_candidates
from src.http import fetch_document
from src.keywords import topic_patterns
from src.parser import PresentationNotFound, parse_presentation


MAX_PROBES = 8
MAX_REPOSITORIES = 3
MAX_TERM_DISTANCE = 120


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
        or path.endswith(".pdf")
        or any(hint in label for hint in (
            "slides", "slide deck", "presentation", "pptx", "lecture", "course", "handout",
            "презентац", "слайд", "лекци",
        ))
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
            if re.fullmatch(r"/[\w.-]+/[\w.-]+/blob/[^?#]+\.(?:pptx|pdf)", href, re.IGNORECASE):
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
    hint = "презентация" if re.search(r"[а-яё]", query, re.IGNORECASE) else "slides"
    query_string = urlencode({"q": f"{query} {hint}", "type": "repositories"})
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
        files.sort(key=lambda href: (
            -sum(bool(pattern.search(unquote(href.rsplit("/", 1)[-1]))) for pattern in patterns),
            href.lower().endswith(".pdf"),
        ))
        seen_stems = set()
        for href in files:
            stem = str(PurePosixPath(href).with_suffix("")).casefold()
            if stem in seen_stems:
                continue
            seen_stems.add(stem)
            yield "https://raw.githubusercontent.com" + repo + "/" + href.removeprefix(prefix)


def document_matches(deck, patterns):
    if not patterns:
        return False
    filename = unquote(urlsplit(deck.get("source_url", "")).path.rsplit("/", 1)[-1])
    title = filename if deck.get("format") == "pptx" else deck.get("title", "")
    threshold = (2 * len(patterns) + 2) // 3
    for text in (title, *(slide["content"] for slide in deck["slides"])):
        positions = sorted(
            (hit.start(), index) for index, pattern in enumerate(patterns) for hit in pattern.finditer(text)
        )
        if len(positions) < threshold:
            continue
        nearby = Counter()
        start = 0
        for offset, group in positions:
            nearby[group] += 1
            while offset - positions[start][0] > MAX_TERM_DISTANCE:
                old_group = positions[start][1]
                nearby[old_group] -= 1
                if nearby[old_group] == 0:
                    del nearby[old_group]
                start += 1
            if len(nearby) >= threshold:
                return True
    return False


def matching_documents(candidates, patterns, attempted, seen, log=None):
    pending = deque()
    candidates = iter(candidates)
    probes = 0
    while probes < MAX_PROBES:
        url = pending.popleft() if pending else next(candidates, None)
        if url is None:
            return
        if url in attempted:
            continue
        attempted.add(url)
        probes += 1
        try:
            deck = parse_presentation(url)
        except PresentationNotFound as error:
            pending.extend(error.links)
            if log is not None and error.links:
                log(f"{urlsplit(url).netloc}: найдены ссылки на документы ({len(error.links)}).")
            continue
        except (OSError, ValueError) as error:
            if log is not None:
                log(f"{urlsplit(url).netloc}: {error}")
            continue
        if deck["source_url"] in seen or deck.get("format") == "pdf" and not deck["presentation_like"]:
            continue
        if document_matches(deck, patterns):
            seen.add(deck["source_url"])
            if log is not None:
                log(f"Подошло: «{deck['title']}» ({urlsplit(deck['source_url']).netloc}).")
            yield deck
        elif log is not None:
            log(f"Пропущено: «{deck['title']}» — недостаточно совпадений по теме.")


def provider_documents(provider, name, query, patterns, attempted, seen, log):
    if log is not None:
        log(f"{name}: ищем по запросу «{query}».")
    try:
        yield from matching_documents(provider(query), patterns, attempted, seen, log)
    except OSError as error:
        if log is not None:
            log(f"{name}: {error}")
        raise


def web_presentations(query, limit, *, exclude=(), localized_query=None, log=None):
    discovered = []
    seen = set(exclude)
    attempted = set(exclude)
    errors = []
    provider_queries = [
        (bing_candidates, "Bing", query), (github_candidates, "GitHub", query),
        (course_candidates, "MIT OpenCourseWare", query),
    ]
    if localized_query and localized_query != query:
        provider_queries.insert(0, (bing_candidates, "Bing", localized_query))
        provider_queries.insert(1, (github_candidates, "GitHub", localized_query))
    providers = deque(
        provider_documents(provider, name, variant, topic_patterns(variant), attempted, seen, log)
        for provider, name, variant in provider_queries
    )
    while providers and len(discovered) < limit:
        stream = providers.popleft()
        try:
            discovered.append(next(stream))
        except StopIteration:
            pass
        except OSError as error:
            errors.append(str(error))
        else:
            providers.append(stream)
    if errors and not discovered:
        raise OSError("; ".join(errors))
    return discovered
