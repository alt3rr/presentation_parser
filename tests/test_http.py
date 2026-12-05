from email.message import Message
from io import BytesIO
import ssl
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from src.http import fetch_document


URL = "https://speakerdeck.com/author/example"


class Response(BytesIO):
    headers = Message()

    def geturl(self):
        return URL


def failure(code, retry_after=None):
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return HTTPError(URL, code, "Test failure", headers, None)


class HttpTest(unittest.TestCase):
    def test_retries_timeout_and_rate_limit_then_reads_response(self):
        with (
            patch("src.http.urlopen", side_effect=[TimeoutError(), failure(429, "4"), Response(b"ok")]) as open_url,
            patch("src.http.sleep") as sleep,
        ):
            self.assertEqual(fetch_document(URL, "Example"), ("ok", URL))
        self.assertEqual(open_url.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 4])

    def test_stops_after_three_attempts(self):
        with patch("src.http.urlopen", side_effect=[failure(503), failure(503), failure(503)]) as open_url:
            with patch("src.http.sleep") as sleep:
                with self.assertRaisesRegex(OSError, "HTTP 503"):
                    fetch_document(URL, "Example")
        self.assertEqual(open_url.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_does_not_retry_permanent_errors_or_long_retry_after(self):
        failures = [
            failure(404),
            failure(429, "60"),
            URLError(ssl.SSLCertVerificationError("expired")),
        ]
        for error in failures:
            with self.subTest(error=error):
                with patch("src.http.urlopen", side_effect=error) as open_url, patch("src.http.sleep") as sleep:
                    with self.assertRaises(OSError):
                        fetch_document(URL, "Example")
                open_url.assert_called_once()
                sleep.assert_not_called()
