"""Load web responses with consistent error messages."""

from datetime import datetime, timezone
from email.message import Message
from email.utils import parsedate_to_datetime
import json
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener, urlopen


RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
RETRY_DELAYS = (1, 2)
MAX_RETRY_WAIT = 10
MAX_DOCUMENT_BYTES = 16 * 1024 * 1024
WINDOWS = sys.platform == "win32"
WINDOWS_FETCH = Path(__file__).with_name("windows_fetch.ps1")


class DownloadHTTPError(OSError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class SameOriginRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        source = urlsplit(req.full_url)
        destination = urlsplit(newurl)
        if (source.scheme, source.netloc.lower()) != (destination.scheme, destination.netloc.lower()):
            raise OSError("Presentation redirected to a different origin.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_text(url, source_name):
    return fetch_document(url, source_name)[0]


def fetch_document(url, source_name, *, same_origin=False):
    data, headers, final_url = fetch_bytes(url, source_name, same_origin=same_origin)
    return data.decode(headers.get_content_charset() or "utf-8"), final_url


def fetch_bytes(url, source_name, *, same_origin=False, max_bytes=MAX_DOCUMENT_BYTES):
    open_url = build_opener(SameOriginRedirect()).open if same_origin else urlopen
    windows_client = None
    for fallback in (*RETRY_DELAYS, None):
        delay = fallback
        try:
            try:
                if windows_client is None:
                    with open_url(url, timeout=20) as response:
                        data = response.read(max_bytes + 1)
                        if len(data) > max_bytes:
                            raise OSError("Response exceeded size limit.")
                        return data, response.headers, response.geturl()
            except URLError as error:
                if WINDOWS and isinstance(error.reason, ssl.SSLCertVerificationError):
                    windows_client = shutil.which("powershell.exe")
                if windows_client is None:
                    raise
            return fetch_with_windows(windows_client, url, max_bytes, same_origin)
        except HTTPError as error:
            error.close()
            if error.code == 404:
                raise OSError(f"{source_name} page was not found (HTTP 404).") from error
            if error.code in RETRYABLE_STATUS and fallback is not None:
                delay = retry_wait(error.headers.get("Retry-After") if error.headers else None, fallback)
            if error.code not in RETRYABLE_STATUS or delay is None:
                raise DownloadHTTPError(error.code, f"{source_name} returned HTTP {error.code}: {error.reason}.") from error
        except URLError as error:
            if fallback is None or not is_transient(error.reason):
                raise OSError(connection_error_message(error.reason, source_name)) from error
        except (TimeoutError, ConnectionError) as error:
            if fallback is None:
                raise OSError(connection_error_message(error, source_name)) from error
        sleep(delay)


def fetch_with_windows(powershell, url, max_bytes, same_origin):
    for _ in range(5):
        try:
            process = subprocess.run(
                [powershell, "-NoProfile", "-NonInteractive", "-File", str(WINDOWS_FETCH), url, str(max_bytes)],
                capture_output=True,
                timeout=25,
                check=True,
            )
        except subprocess.TimeoutExpired as error:
            raise TimeoutError("Windows HTTPS client timed out.") from error
        except subprocess.CalledProcessError as error:
            if error.returncode == 124:
                raise TimeoutError("Windows HTTPS client timed out.") from error
            message = error.stderr.decode("utf-8", errors="replace").strip()
            raise OSError(f"Windows HTTPS client could not load the page. {message}") from error
        metadata, separator, data = process.stdout.partition(b"\n")
        if not separator or len(data) > max_bytes:
            raise OSError("Invalid response from the Windows HTTPS client.")
        response = json.loads(metadata)
        status = response["status"]
        headers = Message()
        headers["Content-Type"] = response["content_type"]
        if response["retry_after"]:
            headers["Retry-After"] = response["retry_after"]
        if 200 <= status < 300:
            return data, headers, url
        if status not in {301, 302, 303, 307, 308} or not response["location"]:
            raise HTTPError(url, status, "Windows HTTPS response", headers, None)

        destination = urljoin(url, response["location"])
        previous, current = urlsplit(url), urlsplit(destination)
        if current.scheme != "https" or (
            same_origin and previous.netloc.lower() != current.netloc.lower()
        ):
            raise OSError("Presentation redirected outside its permitted HTTPS origin.")
        url = destination
    raise OSError("Too many HTTPS redirects.")


def retry_wait(value, fallback):
    if not value:
        return fallback
    try:
        if value.isascii() and value.isdecimal():
            seconds = int(value)
        else:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            seconds = (date - datetime.now(timezone.utc)).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return fallback
    return max(0, seconds) if seconds <= MAX_RETRY_WAIT else None


def is_transient(reason):
    return isinstance(reason, (TimeoutError, ConnectionError))


def connection_error_message(reason, source_name):
    if isinstance(reason, TimeoutError):
        return f"Timed out while loading {source_name}."
    if isinstance(reason, ssl.SSLCertVerificationError):
        return f"Could not verify the TLS certificate for {source_name}. {reason}"
    return f"Could not connect to {source_name}. {reason}"
