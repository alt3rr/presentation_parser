"""Discover candidate presentations using a public web search result page."""

import base64
import binascii
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
import json
from pathlib import PurePosixPath
import re
import ssl
from threading import Event, Lock
from urllib.parse import parse_qs, unquote, urlencode, urldefrag, urlsplit

from src.adapters import ppt_online, reveal, speakerdeck, theslide
from src.course_discovery import course_candidates
from src.http import DownloadHTTPError, fetch_document
from src.keywords import LECTURE_LABEL, topic_patterns, wants_lecture
from src.parser import PresentationNotFound, document_link, parse_presentation
from src.relevance import broader_queries, minimum_concepts, topic_window
from src.sitemap_discovery import theslide_candidates
from src.translation import RUSSIAN


MAX_PROBES = 8
MAX_EXPANSION_PROBES = 3
MAX_HTML_PER_HOST = 3
MAX_LINK_DEPTH = 2
MAX_REPOSITORIES = 3
MAX_REPOSITORY_FOLDERS = 5
MAX_REPOSITORY_DEPTH = 2
MATERIAL_FOLDERS = re.compile(r"slides?|lectur|lessons?|presentat|materials?|учеб|лекци|слайд", re.IGNORECASE)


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
        or ppt_online.matches(url)
        or theslide.matches(url)
        or reveal.matches(url)
        or document_link(url)
        or any(hint in label for hint in (
            "slides", "slide deck", "presentation", "pptx", "lecture", "course", "handout",
            "презентац", "слайд", "лекци",
        ))
    )


def bing_results(query):
    page = SearchResults()
    query_string = urlencode({"q": query, "setlang": "ru-RU" if RUSSIAN.search(query) else "en-US"})
    html, _ = fetch_document("https://www.bing.com/search?" + query_string, "Web search", same_origin=True)
    page.feed(html)
    page.close()
    return page.items


def bing_candidates(query):
    format_terms = "слайды презентация" if RUSSIAN.search(query) else "slides presentation"
    results = bing_results(f"{query} {format_terms}")
    documents = [url for url in results if document_link(url)]
    if not documents:
        for extension in ("pptx", "pdf"):
            try:
                file_results = bing_results(f"{query} filetype:{extension}")
            except OSError:
                continue
            documents.extend(url for url in file_results if document_link(url))
            if documents:
                break
    preferred = []
    other = []
    for url, title in results.items():
        (preferred if presentation_hint(url, title) else other).append(url)
    patterns = topic_patterns(query)
    for group in (preferred, other):
        group.sort(key=lambda url: -sum(
            bool(pattern.search(f"{results[url]} {unquote(urlsplit(url).path)}")) for pattern in patterns
        ))
    # Leave room to inspect results whose title doesn't advertise slides.
    prefix = MAX_PROBES // 2
    return list(dict.fromkeys(documents[:2] + preferred[:prefix] + other[:2] + preferred[prefix:] + other[2:]))


class CommonsLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.files = {}
        self.downloads = {}

    def handle_starttag(self, tag, attributes):
        if tag != "a":
            return
        href = dict(attributes).get("href") or ""
        try:
            parts = urlsplit(href)
        except ValueError:
            return
        path = unquote(parts.path)
        if not path.lower().endswith(".pdf"):
            return
        if not parts.netloc and path.startswith("/wiki/File:") and "(IA_" not in path:
            self.files[href] = None
        if parts.scheme == "https" and parts.netloc == "upload.wikimedia.org":
            self.downloads[parts._replace(query="", fragment="").geturl()] = None


def commons_candidates(query):
    params = urlencode({"search": f"{query} presentation filetype:pdf", "title": "Special:Search", "ns6": 1})
    html, _ = fetch_document(
        "https://commons.wikimedia.org/w/index.php?" + params, "Wikimedia Commons", same_origin=True,
    )
    page = CommonsLinks()
    page.feed(html)
    page.close()
    for path in list(page.files)[:5]:
        try:
            html, _ = fetch_document("https://commons.wikimedia.org" + path, "Wikimedia Commons", same_origin=True)
        except OSError:
            continue
        document = CommonsLinks()
        document.feed(html)
        document.close()
        if document.downloads:
            yield next(iter(document.downloads))


class GitHubPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.payload = None
        self.repositories = []
        self.links = {}
        self.folders = {}

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "script" and attrs.get("data-target") == "react-app.embeddedData":
            self.payload = []
        if tag == "a":
            href = attrs.get("href") or ""
            if re.fullmatch(r"/[\w.-]+/[\w.-]+/blob/[^?#]+\.(?:pptx|pdf)", href, re.IGNORECASE):
                self.links[href] = None
            elif re.fullmatch(r"/[\w.-]+/[\w.-]+/tree/[^?#]+", href):
                self.folders[href] = None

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
        yield from repository_documents(repo, patterns)


def repository_documents(repo, patterns):
    remaining = [(repo, 0)]
    seen_pages = {repo}
    seen_stems = set()
    prefix = repo + "/blob/"
    while remaining and len(seen_pages) <= MAX_REPOSITORY_FOLDERS + 1:
        path, depth = remaining.pop(0)
        try:
            html, _ = fetch_document("https://github.com" + path, "GitHub", same_origin=True)
        except OSError:
            continue
        repo_page = GitHubPage()
        repo_page.feed(html)
        repo_page.close()
        files = [href for href in repo_page.links if href.startswith(prefix)]
        files.sort(key=lambda href: (
            -sum(bool(pattern.search(unquote(href.rsplit("/", 1)[-1]))) for pattern in patterns),
            href.lower().endswith(".pdf"),
        ))
        for href in files:
            stem = str(PurePosixPath(href).with_suffix("")).casefold()
            if stem in seen_stems:
                continue
            seen_stems.add(stem)
            yield "https://raw.githubusercontent.com" + repo + "/" + href.removeprefix(prefix)
        if depth >= MAX_REPOSITORY_DEPTH:
            continue
        folders = [
            href for href in repo_page.folders
            if href.startswith(repo + "/tree/")
            and href.count("/") >= 5
            and href not in seen_pages
            and (depth == 0 or href.startswith(path.rstrip("/") + "/"))
        ]
        folders.sort(key=lambda href: (
            not bool(MATERIAL_FOLDERS.search(unquote(href.rsplit("/", 1)[-1]))),
            -sum(bool(pattern.search(unquote(href.rsplit("/", 1)[-1]))) for pattern in patterns),
        ))
        for href in folders[:MAX_REPOSITORY_FOLDERS + 1 - len(seen_pages)]:
            seen_pages.add(href)
            remaining.append((href, depth + 1))


def is_lecture(deck):
    title = deck.get("title", "")
    filename = unquote(urlsplit(deck.get("source_url", "")).path.rsplit("/", 1)[-1]).replace("_", " ")
    if LECTURE_LABEL.search(title) or LECTURE_LABEL.search(filename):
        return True
    return any(LECTURE_LABEL.search(slide["content"][:240]) for slide in deck["slides"][:2])


def document_matches(deck, patterns, *, opening_only=False):
    if not patterns:
        return False
    filename = unquote(urlsplit(deck.get("source_url", "")).path.rsplit("/", 1)[-1])
    title = deck.get("title", "")
    opening = (title, filename, *(slide["content"] for slide in deck["slides"][:2]))
    if any(topic_window(text, patterns)[0] >= minimum_concepts(len(patterns)) for text in opening):
        return True
    if opening_only:
        return False
    matches = 0
    for slide in deck["slides"][2:]:
        if topic_window(slide["content"], patterns)[0] == len(patterns):
            matches += 1
            if matches == 2:
                return True
    return False


def matching_documents(candidates, patterns, claim, stopped, log=None, pause_host=None, on_partial=None,
                       *, probe_limit=MAX_PROBES, lecture=False):
    files = deque()
    related = deque()
    candidates = iter(candidates)
    probes = 0
    html_by_host = Counter()
    capped_hosts = set()
    prefer_seed = True
    while probes < probe_limit and not stopped():
        if files:
            url, depth = files.popleft()
        else:
            seed = next(candidates, None) if prefer_seed or not related else None
            if seed is not None:
                url, depth = seed, 0
            elif related:
                url, depth = related.popleft()
            else:
                return
            prefer_seed = not prefer_seed
        address = urlsplit(url)
        host = address.netloc.lower()
        direct = document_link(url) or theslide.matches(url)
        if not direct and html_by_host[host] >= MAX_HTML_PER_HOST:
            if log is not None and host not in capped_hosts:
                capped_hosts.add(host)
                log(f"{host}: достигнут лимит обхода страниц сайта.")
            continue
        if not claim(url):
            continue
        probes += 1
        if not direct:
            html_by_host[host] += 1
        try:
            deck = parse_presentation(url)
        except PresentationNotFound as error:
            if depth < MAX_LINK_DEPTH:
                documents = [
                    link for link in error.links if link in error.documents or document_link(link)
                ]
                files.extend((link, depth + 1) for link in documents)
                related.extend((link, depth + 1) for link in error.links if link not in documents)
                if log is not None and error.links:
                    log(f"{host}: ссылок на PDF/PPTX — {len(documents)}, на другие страницы — {len(error.links) - len(documents)}.")
            continue
        except (OSError, ValueError) as error:
            if pause_host is not None:
                if isinstance(error, DownloadHTTPError) and error.status == 429:
                    pause_host(host, "ограничение HTTP 429")
                elif isinstance(error, ssl.SSLCertVerificationError):
                    pause_host(host, "ошибка проверки сертификата")
                elif isinstance(error, TimeoutError):
                    pause_host(host, "истекло время ожидания")
            if log is not None:
                log(f"{urlsplit(url).netloc}: {error}")
            continue
        if deck.get("format") == "pdf" and not deck["presentation_like"]:
            if log is not None:
                log(f"Пропущено: «{deck['title']}» — PDF похож на текстовый документ.")
            continue
        if lecture and not is_lecture(deck):
            if log is not None:
                log(f"Пропущено: «{deck['title']}» — формат лекции не подтверждён.")
        elif any(document_matches(deck, variant, opening_only=lecture) for variant in patterns):
            yield deck
        elif on_partial is not None and on_partial(deck):
            continue
        elif log is not None:
            log(f"Пропущено: «{deck['title']}» — недостаточно совпадений по теме.")


def web_presentations(query, limit, *, exclude=(), localized_query=None, log=None, on_partial=None,
                      alternate_queries=()):
    discovered = []
    seen = set(exclude)
    attempted = set(exclude)
    errors = []
    lock = Lock()
    stop = Event()
    paused_hosts = set()
    queries = tuple(dict.fromkeys(filter(None, (localized_query, query))))
    patterns = [topic_patterns(variant) for variant in queries]
    lecture = wants_lecture(localized_query or query)

    def claim(url):
        with lock:
            if stop.is_set() or url in attempted or urlsplit(url).netloc.lower() in paused_hosts:
                return False
            attempted.add(url)
            return True

    def pause_host(host, reason):
        with lock:
            if host in paused_hosts:
                return
            paused_hosts.add(host)
            if log is not None:
                log(f"{host}: {reason}. Пропускаем остальные загрузки с этого хоста в текущем поиске.")

    def run_agent(name, provider, variants, probe_limit=MAX_PROBES):
        def note(message):
            if log is not None:
                with lock:
                    log(f"{name}: {message}")

        def consider(deck):
            with lock:
                if stop.is_set() or not on_partial(deck):
                    return False
                if log is not None:
                    log(f"{name}: близкая по теме презентация «{deck['title']}».")
                return True

        for variant in variants:
            if stop.is_set():
                break
            note(f"ищем по запросу «{variant}».")
            try:
                candidates = provider(variant)
                if isinstance(candidates, list):
                    note(f"ссылок для проверки: {len(candidates)}.")
                for deck in matching_documents(
                    candidates, patterns, claim, stop.is_set, note, pause_host,
                    consider if on_partial is not None else None, probe_limit=probe_limit, lecture=lecture,
                ):
                    with lock:
                        url = deck["source_url"]
                        if stop.is_set() or url in seen:
                            continue
                        seen.add(url)
                        discovered.append(deck)
                        if log is not None:
                            log(f"{name}: принято «{deck['title']}» ({urlsplit(url).netloc}).")
                        if len(discovered) >= limit:
                            stop.set()
            except (OSError, ValueError) as error:
                with lock:
                    errors.append(f"{name}: {error}")
                note(f"ошибка источника: {error}")
        note("проверка завершена.")

    if limit <= 0:
        return []
    russian_query = next((variant for variant in queries if RUSSIAN.search(variant)), None)
    with ThreadPoolExecutor(max_workers=5 if russian_query else 4, thread_name_prefix="discovery") as pool:
        agents = [
            pool.submit(run_agent, "Bing", bing_candidates, queries),
            pool.submit(run_agent, "GitHub", github_candidates, queries),
            pool.submit(run_agent, "MIT OpenCourseWare", course_candidates, (query,)),
            pool.submit(run_agent, "Wikimedia Commons", commons_candidates, queries),
        ]
        if russian_query:
            agents.append(pool.submit(run_agent, "TheSlide", theslide_candidates, (russian_query,)))
        for agent in agents:
            agent.result()
        if on_partial is not None and not discovered:
            broader = alternate_queries or tuple(
                dict.fromkeys(candidate for item in queries for candidate in broader_queries(item))
            )
            if broader:
                run_agent("Bing, расширенный поиск", bing_candidates, broader, MAX_EXPANSION_PROBES)
    if errors and not discovered:
        raise OSError("; ".join(errors))
    return discovered
