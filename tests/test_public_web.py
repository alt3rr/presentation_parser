import base64
from email.message import Message
from io import BytesIO
import json
import socket
import ssl
from subprocess import CompletedProcess
from threading import Barrier
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from src.parser import PresentationNotFound, parse_presentation
from src.http import DownloadHTTPError
from src.public_web import fetch_public, public_addresses
from src.web_discovery import bing_candidates, commons_candidates, github_candidates, repository_documents, result_url, web_presentations
from src.keywords import topic_patterns


def powerpoint():
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr("ppt/presentation.xml", """
            <p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
              xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
              <p:sldIdLst><p:sldId r:id="later"/><p:sldId r:id="earlier"/></p:sldIdLst>
            </p:presentation>
        """)
        archive.writestr("ppt/_rels/presentation.xml.rels", """
            <Relationships>
              <Relationship Id="earlier" Target="slides/slide2.xml" Type="officeDocument/slide"/>
              <Relationship Id="later" Target="slides/slide10.xml" Type="officeDocument/slide"/>
            </Relationships>
        """)
        for number, content in [(2, "Second slide"), (10, "First slide")]:
            archive.writestr(f"ppt/slides/slide{number}.xml", f"""
                <slide xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:t>{content}</a:t></slide>
            """)
    return output.getvalue()


class PublicWebTest(unittest.TestCase):
    def test_windows_public_tls_fallback_preserves_request_and_response(self):
        url = "https://course.example.edu/lecture.pdf"
        metadata = {"headers": [["Content-Type", "application/pdf"]], "url": url}
        worker = CompletedProcess([], 0, stdout=json.dumps(metadata).encode() + b"\n%PDF-")
        with (
            patch("src.public_web.sys.platform", "win32"),
            patch("src.public_web.system_tls_context", return_value=None),
            patch("src.public_web.project_python", return_value="project-python"),
            patch("src.public_web.fetch_with_context", side_effect=ssl.SSLCertVerificationError),
            patch("src.public_web.subprocess.run", return_value=worker) as run,
        ):
            content, headers, final_url = fetch_public(url, max_bytes=1024, same_origin=True)
        self.assertEqual(json.loads(run.call_args.kwargs["input"]), [url, 1024, True])
        self.assertEqual((content, headers.get_content_type(), final_url), (b"%PDF-", "application/pdf", url))

    def test_certificate_error_with_system_context_is_not_retried(self):
        with (
            patch("src.public_web.system_tls_context", return_value=object()),
            patch("src.public_web.fetch_with_context", side_effect=ssl.SSLCertVerificationError),
            patch("src.public_web.project_python") as python,
            self.assertRaises(ssl.SSLCertVerificationError),
        ):
            fetch_public("https://course.example.edu/lecture.pdf")
        python.assert_not_called()

    def test_unavailable_host_is_skipped_for_rest_of_search(self):
        limited = "https://limited.example/first.pdf"
        other = "https://other.example/lecture.pdf"
        deck = {"source_url": other, "title": "History", "slides": []}

        for error in (DownloadHTTPError(429, "Too Many Requests"), TimeoutError("slow host")):
            with (
                self.subTest(error=error),
                patch("src.web_discovery.bing_candidates", return_value=[
                    limited, "https://limited.example/second.pdf", other,
                ]),
                patch("src.web_discovery.github_candidates", return_value=[]),
                patch("src.web_discovery.course_candidates", return_value=[]),
                patch("src.web_discovery.commons_candidates", return_value=[]),
                patch("src.web_discovery.parse_presentation", side_effect=[error, deck]) as loader,
            ):
                self.assertEqual(web_presentations("history", 2), [deck])
                self.assertEqual([call.args[0] for call in loader.call_args_list], [limited, other])

    def test_commons_follows_file_page_and_returns_original_pdf(self):
        listing = '<a href="/wiki/File:Lecture.pdf">Lecture</a><a href="/wiki/File:Book_(IA_book).pdf">Book</a>'
        url = "https://upload.wikimedia.org/wikipedia/commons/a/a0/Lecture.pdf"
        detail = f'<a href="{url}?utm_source=commons">Original</a>'
        with patch("src.web_discovery.fetch_document", side_effect=[(listing, ""), (detail, "")]) as fetch:
            self.assertEqual(list(commons_candidates("history")), [url])
        self.assertEqual(fetch.call_count, 2)
    def test_bing_looks_for_direct_pdfs_when_the_first_page_contains_only_html(self):
        website = "https://example.org/history"
        file = "https://course.example.edu/lecture.pdf"
        with patch("src.web_discovery.bing_results", side_effect=[{website: "History"}, {}, {file: "PDF"}]) as search:
            self.assertEqual(bing_candidates("history"), [file, website])
        self.assertIn("filetype:pptx", search.call_args_list[1].args[0])
        self.assertIn("filetype:pdf", search.call_args.args[0])

    def test_link_chains_cannot_starve_other_hosts_or_direct_files(self):
        from src.web_discovery import matching_documents

        pages = [f"https://busy.example/page-{i}" for i in range(10)]
        file = "https://course.example.edu/lecture.pptx"
        deck = {"source_url": file, "title": "History", "slides": []}
        visited = []

        def parse(url):
            visited.append(url)
            if url == file:
                return deck
            raise PresentationNotFound((pages[-1],))

        claimed = set()

        def claim(url):
            if url in claimed:
                return False
            claimed.add(url)
            return True

        with patch("src.web_discovery.parse_presentation", side_effect=parse):
            result = list(matching_documents(
                [*pages[:-1], file], [topic_patterns("history")], claim, lambda: False,
            ))
        self.assertEqual(result, [deck])
        self.assertEqual(len(visited), 4)
    def test_discovers_nested_github_documents_within_same_repository(self):
        prefix = "https://github.com"
        repo = "/teacher/course"
        materials = repo + "/tree/main/materials"
        week = materials + "/week-1"
        file = repo + "/blob/main/materials/week-1/Recursion"
        pages = {
            prefix + repo: f'<a href="{materials}">Materials</a><a href="/elsewhere/course/tree/main/slides">Other</a>',
            prefix + materials: f'<a href="{week}">Week 1</a>',
            prefix + week: f'<a href="{file}.pdf">PDF</a><a href="{file}.pptx">PPTX</a>',
        }
        with patch("src.web_discovery.fetch_document", side_effect=lambda url, *args, **kwargs: (pages[url], url)):
            self.assertEqual(list(repository_documents(repo, topic_patterns("recursion"))), [
                "https://raw.githubusercontent.com/teacher/course/main/materials/week-1/Recursion.pptx",
            ])

    def test_detects_pptx_from_content_and_preserves_manifest_order(self):
        url = "https://course.example.edu/download"
        headers = Message()
        headers["Content-Type"] = "application/octet-stream"
        with patch("src.parser.fetch_public", return_value=(powerpoint(), headers, url)):
            deck = parse_presentation(url)
        self.assertEqual(deck["format"], "pptx")
        self.assertEqual([slide["content"] for slide in deck["slides"]], ["First slide", "Second slide"])

    def test_detects_reveal_on_an_unregistered_host(self):
        url = "https://course.example.edu/lecture"
        headers = Message()
        headers["Content-Type"] = "text/html; charset=utf-8"
        page = b'<div class="reveal"><div class="slides"><section>Recursion</section></div></div>'
        with patch("src.parser.fetch_public", return_value=(page, headers, url)):
            deck = parse_presentation(url)
        self.assertEqual(deck["slides"][0]["content"], "Recursion")

    def test_extracts_only_the_public_transcript_from_ppt_online(self):
        url = "https://ppt-online.org/123"
        headers = Message()
        headers["Content-Type"] = "text/html"
        html = b"""<h1>Introduction to <em>Statistics</em></h1>
        <div id="dump-body"><h2><a href="https://cf4.ppt-online.org/files4/slide/h/example/slide-0.jpg">1.</a> Variables</h2>Discrete<br>Continuous
        <h2><a href="/unused2.jpg">2.</a> Summary</h2>Estimate the mean.</div>
        <h2>Related decks</h2>Other material"""
        with patch("src.parser.fetch_public", return_value=(html, headers, url)) as fetch:
            deck = parse_presentation(url)
        fetch.assert_called_once_with(url)
        self.assertEqual(deck["title"], "Introduction to Statistics")
        self.assertEqual([slide["content"] for slide in deck["slides"]], [
            "Variables\nDiscrete\nContinuous", "Summary\nEstimate the mean.",
        ])
        self.assertEqual(
            deck["slides"][0]["preview_url"], "https://cf4.ppt-online.org/files4/slide/h/example/slide-0.jpg",
        )
        self.assertIsNone(deck["slides"][1]["preview_url"])

    def test_extracts_document_links_from_a_landing_page(self):
        url = "https://course.example.edu/lecture/"
        headers = Message()
        headers["Content-Type"] = "text/html"
        html = b'<a href="lecture.pdf#page=1">Notes</a><a href="javascript:void(0)">Menu</a>'
        with patch("src.parser.fetch_public", return_value=(html, headers, url)):
            with self.assertRaises(PresentationNotFound) as failure:
                parse_presentation(url)
        self.assertEqual(failure.exception.links, ("https://course.example.edu/lecture/lecture.pdf",))

    def test_discovers_public_slide_downloads_without_file_extensions(self):
        root = "https://course.example.edu/lecture/"
        uri = root + "download/24"
        headers = Message()
        headers["Content-Type"] = "text/html"
        html = b"""<html><head>
        <link rel="alternate" href="/print/4" type="application/pdf">
        <script type="application/ld+json">
        {"@graph": [{"encoding": {"encodingFormat": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                                  "contentUrl": "download/24"}}]}
        </script></head><body>
        <a href="/fetch?file=week-1.pptx">Slides</a>
        <a href="/fetch/27" download="week-2.pptx">Slides</a></body></html>"""

        with patch("src.parser.fetch_public", return_value=(html, headers, root)):
            with self.assertRaises(PresentationNotFound) as failure:
                parse_presentation(root)

        self.assertEqual(tuple(failure.exception.documents), (
            "https://course.example.edu/print/4", uri,
            "https://course.example.edu/fetch?file=week-1.pptx", "https://course.example.edu/fetch/27",
        ))

    def test_search_follows_an_extensionless_document_from_page_metadata(self):
        from src.web_discovery import matching_documents

        root = "https://course.example.edu/lecture/"
        uri = root + "get/24"
        headers = Message()
        headers["Content-Type"] = "text/html"
        html = b'<link rel="enclosure" href="get/24" type="application/vnd.openxmlformats-officedocument.presentationml.presentation">'
        with patch("src.parser.fetch_public", side_effect=[(html, headers, root), (powerpoint(), Message(), uri)]) as fetch:
            decks = list(matching_documents(
                [root], [topic_patterns("slide")], lambda url: True, lambda: False,
            ))
        self.assertEqual([item["source_url"] for item in decks], [uri])
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [root, uri])

    def test_private_and_loopback_dns_answers_are_rejected(self):
        answer = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
        with patch("src.public_web.socket.getaddrinfo", return_value=[answer]):
            with self.assertRaisesRegex(ValueError, "public address"):
                public_addresses("untrusted.example")

    def test_web_discovery_skips_documents_that_do_not_support_the_topic(self):
        good = "https://course.example.edu/recursion"
        bad = "https://course.example.edu/another-presentation"
        with (
            patch("src.web_discovery.bing_candidates", return_value=[bad]),
            patch("src.web_discovery.github_candidates", return_value=[good]),
            patch("src.web_discovery.course_candidates", return_value=[]),
            patch("src.web_discovery.commons_candidates", return_value=[]),
            patch("src.web_discovery.parse_presentation", side_effect=lambda url: {
                bad: {"title": "Java sockets", "source_url": bad, "slides": [{"content": "Networking"}]},
                good: {"title": "Course", "source_url": good, "slides": [{"content": "Recursive functions and recursion"}]},
            }[url]),
        ):
            self.assertEqual(web_presentations("recursion", 1)[0]["source_url"], good)

    def test_explicit_lecture_request_needs_format_and_subject(self):
        fish = "https://course.example.edu/fish"
        game = "https://course.example.edu/game"
        math = "https://course.example.edu/numerical-methods"
        coding = "https://course.example.edu/coding"
        fixtures = {
            fish: {"title": "Лекция по теме «Рыбы»", "slides": [{"content": "Лекция по теме «Рыбы»"}]},
            game: {"title": "КВН по математике", "slides": [{"content": "Математика, головоломки и игры"}]},
            math: {"title": "Lecture 1. Computational Mathematics", "slides": [{"content": "Numbers and sets"}]},
            coding: {"title": "Лекция 2. Таблицы в Python", "slides": [
                {"content": "Таблицы в Python"}, {"content": "Импорт данных"},
                {"content": "Справка: https://docs.python.org/3/library/math.html"},
            ]},
        }
        with (
            patch("src.web_discovery.bing_candidates", return_value=[fish, game, coding, math]),
            patch("src.web_discovery.github_candidates", return_value=[]),
            patch("src.web_discovery.course_candidates", return_value=[]),
            patch("src.web_discovery.commons_candidates", return_value=[]),
            patch("src.web_discovery.theslide_candidates", return_value=[]),
            patch("src.web_discovery.parse_presentation", side_effect=lambda url: {
                **fixtures[url], "source_url": url,
            }),
        ):
            decks = web_presentations("math lecture", 3, localized_query="лекция по математике")
        self.assertEqual([deck["source_url"] for deck in decks], [math])

    def test_web_discovery_follows_linked_slide_document(self):
        landing = "https://course.example.edu/lecture"
        url = "https://course.example.edu/slides.pptx"
        deck = {"source_url": url, "title": "Lecture", "slides": [{"content": "Recursion"}]}
        with (
            patch("src.web_discovery.bing_candidates", return_value=[landing]),
            patch("src.web_discovery.github_candidates", return_value=[]),
            patch("src.web_discovery.course_candidates", return_value=[]),
            patch("src.web_discovery.commons_candidates", return_value=[]),
            patch("src.web_discovery.parse_presentation", side_effect=[PresentationNotFound((url,)), deck]) as parse,
        ):
            self.assertEqual(web_presentations("recursion", 1), [deck])
            self.assertEqual([call.args[0] for call in parse.call_args_list], [landing, url])

    def test_expanded_query_keeps_the_original_topic_filter(self):
        url = "https://course.example.edu/lectures/america"
        deck = {"source_url": url, "title": "America", "slides": [{"content": "Early America"}]}
        partial = []

        def remember(candidate):
            partial.append(candidate)
            return True

        with (
            patch("src.web_discovery.bing_candidates", side_effect=[[], [url]]) as bing,
            patch("src.web_discovery.github_candidates", return_value=[]),
            patch("src.web_discovery.course_candidates", return_value=[]),
            patch("src.web_discovery.commons_candidates", return_value=[]),
            patch("src.web_discovery.parse_presentation", return_value=deck),
        ):
            self.assertEqual(web_presentations("history america", 2, on_partial=remember), [])
        self.assertEqual([call.args[0] for call in bing.call_args_list], ["history america", "history america lecture"])
        self.assertEqual(partial, [deck])

    def test_discovers_slides_from_search_result_on_an_unknown_host(self):
        root = "https://course.example.edu/"
        lecture = root + "week-one"
        slides = root + "recursion.pptx"
        search_html = f'<h2><a href="{root}">Department of Computing</a></h2>'
        headers = Message()
        headers["Content-Type"] = "text/html"
        pages = {
            root: (b'<a href="week-one">Lecture materials</a>', headers, root),
            lecture: (b'<a href="recursion.pptx">Download</a>', headers, lecture),
            slides: (powerpoint(), headers, slides),
        }
        with (
            patch("src.web_discovery.fetch_document", return_value=(search_html, "")),
            patch("src.web_discovery.github_candidates", return_value=[]),
            patch("src.web_discovery.course_candidates", return_value=[]),
            patch("src.web_discovery.commons_candidates", return_value=[]),
            patch("src.parser.fetch_public", side_effect=pages.__getitem__) as fetch,
        ):
            decks = web_presentations("recursion", 1)
        self.assertEqual([item["source_url"] for item in decks], [slides])
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [root, lecture, slides])

    def test_agents_overlap_share_candidate_claims_and_isolate_source_errors(self):
        ready = Barrier(3, timeout=3)
        url = "https://course.example.edu/recursion"
        deck = {"source_url": url, "title": "Recursion", "slides": []}

        def find(query):
            ready.wait()
            return [url]

        def unavailable(query):
            ready.wait()
            raise OSError("source unavailable")

        events = []
        with (
            patch("src.web_discovery.bing_candidates", side_effect=unavailable),
            patch("src.web_discovery.github_candidates", side_effect=find),
            patch("src.web_discovery.course_candidates", side_effect=find),
            patch("src.web_discovery.commons_candidates", return_value=[]),
            patch("src.web_discovery.parse_presentation", return_value=deck) as parse,
        ):
            self.assertEqual(web_presentations("recursion", 2, log=events.append), [deck])
        parse.assert_called_once_with(url)
        self.assertTrue(any("source unavailable" in event for event in events))

    def test_extracts_public_repository_pptx_and_decodes_web_result(self):
        data = {"payload": {"blackbirdSearchRoute": {"results": [
            {"public": True, "repo": {"repository": {"owner_login": "teacher", "name": "course"}}},
        ]}}}
        search = f'<script type="application/json" data-target="react-app.embeddedData">{json.dumps(data)}</script>'
        repo = '<a href="/teacher/course/blob/main/Recursion.pptx">Slides</a>'
        with patch("src.web_discovery.fetch_document", side_effect=[(search, ""), (repo, "")]):
            links = list(github_candidates("recursion"))
        url = "https://raw.githubusercontent.com/teacher/course/main/Recursion.pptx"
        self.assertEqual(links, [url])
        destination = base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        self.assertEqual(result_url(f"https://www.bing.com/ck/a?u=a1{destination}"), url)
