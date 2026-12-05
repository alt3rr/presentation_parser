"""Load web responses with consistent error messages."""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import ssl
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener, urlopen


RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
RETRY_DELAYS = (1, 2)
MAX_RETRY_WAIT = 10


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
    open_url = build_opener(SameOriginRedirect()).open if same_origin else urlopen
    for fallback in (*RETRY_DELAYS, None):
        delay = fallback
        try:
            with open_url(url, timeout=20) as response:
                text = response.read().decode(response.headers.get_content_charset() or "utf-8")
                return text, response.geturl()
        except HTTPError as error:
            error.close()
            if error.code == 404:
                raise OSError(f"{source_name} page was not found (HTTP 404).") from error
            if error.code in RETRYABLE_STATUS and fallback is not None:
                delay = retry_wait(error.headers.get("Retry-After") if error.headers else None, fallback)
            if error.code not in RETRYABLE_STATUS or delay is None:
                raise OSError(f"{source_name} returned HTTP {error.code}: {error.reason}.") from error
        except URLError as error:
            if fallback is None or not is_transient(error.reason):
                raise OSError(connection_error_message(error.reason, source_name)) from error
        except (TimeoutError, ConnectionError) as error:
            if fallback is None:
                raise OSError(connection_error_message(error, source_name)) from error
        sleep(delay)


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
