import base64
from email.message import Message
from io import BytesIO
import json
import socket
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from src.parser import PresentationNotFound, parse_presentation
from src.public_web import public_addresses
from src.web_discovery import github_candidates, result_url, web_presentations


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

    def test_extracts_document_links_from_a_landing_page(self):
        url = "https://course.example.edu/lecture/"
        headers = Message()
        headers["Content-Type"] = "text/html"
        html = b'<a href="lecture.pdf#page=1">Notes</a><a href="javascript:void(0)">Menu</a>'
        with patch("src.parser.fetch_public", return_value=(html, headers, url)):
            with self.assertRaises(PresentationNotFound) as failure:
                parse_presentation(url)
        self.assertEqual(failure.exception.links, ("https://course.example.edu/lecture/lecture.pdf",))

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
            patch("src.web_discovery.parse_presentation", side_effect=[
                {"title": "Java sockets", "source_url": bad, "slides": [{"content": "Networking"}]},
                {"title": "Course", "source_url": good, "slides": [{"content": "Recursive functions and recursion"}]},
            ]),
        ):
            self.assertEqual(web_presentations("recursion", 1)[0]["source_url"], good)

    def test_web_discovery_follows_linked_slide_document(self):
        landing = "https://course.example.edu/lecture"
        url = "https://course.example.edu/slides.pptx"
        deck = {"source_url": url, "title": "Lecture", "slides": [{"content": "Recursion"}]}
        with (
            patch("src.web_discovery.bing_candidates", return_value=[landing]),
            patch("src.web_discovery.parse_presentation", side_effect=[PresentationNotFound((url,)), deck]) as parse,
        ):
            self.assertEqual(web_presentations("recursion", 1), [deck])
            self.assertEqual([call.args[0] for call in parse.call_args_list], [landing, url])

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
