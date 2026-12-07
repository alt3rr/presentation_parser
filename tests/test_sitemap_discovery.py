from email.message import Message
from unittest import TestCase
from unittest.mock import patch

from src.sitemap_discovery import sitemap_entries
from src.web_discovery import web_presentations


class SitemapDiscoveryTest(TestCase):
    def test_discovers_and_checks_presentation_without_seed_url(self):
        root = "https://theslide.ru/sitemap.xml"
        child = root + "?page=0"
        deck = "https://theslide.ru/ekonomika/dengi-i-inflyatsiya"
        unrelated = "https://theslide.ru/ekonomika/dengi"
        xml = {
            root: f'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                  f'<sitemap><loc>{child}</loc></sitemap>'
                  f'<sitemap><loc>https://unrelated.example/sitemap.xml</loc></sitemap></sitemapindex>',
            child: f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                   f'<url><loc>{unrelated}</loc></url><url><loc>{deck}</loc></url></urlset>',
        }
        html = """
            <h1>Деньги и инфляция</h1>
            <div class="descrip" id="slide1"><h2><a>Слайд 1</a>Деньги и инфляция</h2>
            <div class="text">Рост цен<br>Покупательная способность</div>
            <div class="image"><a data-fancybox="slides" href="/img/thumbs/example-800x.jpg"></a></div>
            <div class="custom"><script>ignore script</script></div></div>
        """
        headers = Message()
        headers["Content-Type"] = "text/html; charset=utf-8"
        sitemap_entries.cache_clear()
        self.addCleanup(sitemap_entries.cache_clear)
        with (
            patch("src.sitemap_discovery.fetch_public",
                  side_effect=lambda url, **_: (xml[url].encode(), Message(), url)) as maps,
            patch("src.parser.fetch_public", return_value=(html.encode(), headers, deck)) as fetch,
            patch("src.web_discovery.bing_candidates", return_value=[]),
            patch("src.web_discovery.github_candidates", return_value=[]),
            patch("src.web_discovery.course_candidates", return_value=[]),
            patch("src.web_discovery.commons_candidates", return_value=[]),
        ):
            first = web_presentations("деньги и инфляция", 1)
            self.assertEqual(web_presentations("деньги и инфляция", 1), first)

        self.assertEqual([call.args[0] for call in maps.call_args_list], [root, child])
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [deck, deck])
        self.assertEqual(first[0]["source_url"], deck)
        self.assertEqual(first[0]["slides"][0]["content"], "Деньги и инфляция\nРост цен\nПокупательная способность")
        self.assertEqual(first[0]["slides"][0]["preview_url"], "https://theslide.ru/img/thumbs/example-800x.jpg")
