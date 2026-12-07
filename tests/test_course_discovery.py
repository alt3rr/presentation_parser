import unittest
from unittest.mock import patch

from src.course_discovery import course_candidates


class CourseDiscoveryTest(unittest.TestCase):
    def test_selects_lecture_from_an_open_course_by_its_row_context(self):
        base = "https://ocw.mit.edu/"
        course = base + "courses/introduction-to-python/"
        lecture_list = course + "resources/lecture-slides/"
        lecture = course + "resources/lecture-8/"
        unrelated = course + "resources/lecture-1/"
        pdf = course + "lecture-8.pdf"
        sitemap = '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' \
                  f"<sitemap><loc>{course}sitemap.xml</loc></sitemap></sitemapindex>"
        pages = f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>{lecture_list}</loc></url></urlset>'
        listing = f"""
            <tr><td>Introduction</td><td><a href="{unrelated}">PDF</a></td></tr>
            <tr><td>Python object-oriented programming</td><td><a href="{lecture}">PDF</a></td></tr>
        """
        documents = {
            base + "sitemap.xml": sitemap,
            course + "sitemap.xml": pages,
            lecture_list: listing,
            lecture: f'<a href="{pdf}">Download</a>',
        }

        def fetch(url, source, *, same_origin):
            self.assertTrue(same_origin)
            return documents[url], url

        with patch("src.course_discovery.fetch_document", side_effect=fetch) as loader:
            self.assertEqual(next(course_candidates("Python OOP")), pdf)
        self.assertEqual(loader.call_args.args[0], lecture)
