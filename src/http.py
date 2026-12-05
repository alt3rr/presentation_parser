"""Load web responses with consistent error messages."""

import ssl
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


def fetch_text(url, source_name):
    try:
        with urlopen(url, timeout=20) as response:
            return response.read().decode(response.headers.get_content_charset() or "utf-8")
    except HTTPError as error:
        if error.code == 404:
            raise OSError(f"{source_name} page was not found (HTTP 404).") from error
        raise OSError(f"{source_name} returned HTTP {error.code}: {error.reason}.") from error
    except URLError as error:
        raise OSError(connection_error_message(error.reason, source_name)) from error
    except TimeoutError as error:
        raise OSError(connection_error_message(error, source_name)) from error


def connection_error_message(reason, source_name):
    if isinstance(reason, TimeoutError):
        return f"Timed out while loading {source_name}."
    if isinstance(reason, ssl.SSLCertVerificationError):
        return f"Could not verify the TLS certificate for {source_name}. {reason}"
    return f"Could not connect to {source_name}. {reason}"
