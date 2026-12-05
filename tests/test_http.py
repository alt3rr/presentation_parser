from email.message import Message
from io import BytesIO
import json
import ssl
from subprocess import CompletedProcess
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from src.http import fetch_document, fetch_with_windows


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
                with (
                    patch("src.http.urlopen", side_effect=error) as open_url,
                    patch("src.http.sleep") as sleep,
                    patch("src.http.WINDOWS", False),
                ):
                    with self.assertRaises(OSError):
                        fetch_document(URL, "Example")
                open_url.assert_called_once()
                sleep.assert_not_called()

    def test_windows_uses_system_client_after_python_certificate_error(self):
        error = URLError(ssl.SSLCertVerificationError("expired"))
        with (
            patch("src.http.WINDOWS", True),
            patch("src.http.shutil.which", return_value="powershell.exe"),
            patch("src.http.urlopen", side_effect=error),
            patch("src.http.fetch_with_windows", return_value=(b"ok", Message(), URL)) as fetch,
        ):
            self.assertEqual(fetch_document(URL, "Example"), ("ok", URL))
        fetch.assert_called_once_with("powershell.exe", URL, 16 * 1024 * 1024, False)

    def test_windows_transport_keeps_same_origin_restriction(self):
        response = {
            "status": 302, "content_type": "", "retry_after": "",
            "location": "https://example.com/another-host",
        }
        process = CompletedProcess([], 0, stdout=json.dumps(response).encode() + b"\n")
        with patch("src.http.subprocess.run", return_value=process) as run:
            with self.assertRaisesRegex(OSError, "outside its permitted HTTPS origin"):
                fetch_with_windows("powershell.exe", URL, 1024, same_origin=True)
        run.assert_called_once()
