"""Fetch untrusted public HTTPS documents without accessing local network addresses."""

from email.message import Message
from http.client import HTTPException, HTTPSConnection
from ipaddress import ip_address
import json
import socket
import ssl
import subprocess
import sys
from urllib.parse import urljoin, urlsplit

from src.http import DownloadHTTPError
from src.runtime import PROJECT, project_python


MAX_BYTES = 16 * 1024 * 1024


def system_tls_context():
    if sys.platform == "win32":
        try:
            import truststore
        except ImportError:
            return None
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    return None


def public_addresses(hostname):
    addresses = [
        address for _, _, _, _, address in socket.getaddrinfo(
            hostname, 443, type=socket.SOCK_STREAM
        )
    ]
    ips = [ip_address(address[0]) for address in addresses]
    if not ips or any(not address.is_global or address.is_multicast or address.is_reserved for address in ips):
        raise ValueError("Presentation URL must resolve to a public address.")
    return list(dict.fromkeys(addresses))


def connect_to_public_address(addresses, timeout):
    last_error = None
    for host, port, *_ in addresses:
        try:
            return socket.create_connection((host, port), timeout)
        except OSError as error:
            last_error = error
    raise last_error


def fetch_public(url, *, max_bytes=MAX_BYTES, same_origin=False):
    context = system_tls_context()
    try:
        return fetch_with_context(url, max_bytes, same_origin, context)
    except ssl.SSLCertVerificationError:
        python = project_python() if sys.platform == "win32" and context is None else None
        if python is None:
            raise
        return fetch_in_project_environment(python, url, max_bytes, same_origin)


def fetch_with_context(url, max_bytes, same_origin, context):
    original_host = urlsplit(url).netloc.lower()
    visited = set()
    for _ in range(4):
        if url in visited:
            raise OSError("Public source returned a redirect loop.")
        visited.add(url)
        parts = urlsplit(url)
        if (
            parts.scheme != "https" or not parts.hostname
            or parts.username is not None or parts.password is not None
            or parts.port not in {None, 443}
            or same_origin and parts.netloc.lower() != original_host
        ):
            raise ValueError("Expected a public HTTPS URL without credentials or a custom port.")
        addresses = public_addresses(parts.hostname)
        connection = HTTPSConnection(parts.hostname, timeout=8, context=context)
        # Bind the TCP connection to the verified address while retaining hostname TLS validation.
        connection._create_connection = lambda *_: connect_to_public_address(addresses, 8)
        target = parts.path or "/"
        if parts.query:
            target += "?" + parts.query
        try:
            connection.request("GET", target, headers={"User-Agent": "PresentationParser/1.0"})
            with connection.getresponse() as response:
                if response.status in {301, 302, 303, 307, 308} and response.headers.get("Location"):
                    url = urljoin(url, response.headers["Location"])
                    continue
                if response.status != 200:
                    raise DownloadHTTPError(response.status, f"Public source returned HTTP {response.status}.")
                headers: Message = response.headers
                body = response.read(max_bytes + 1)
                if len(body) > max_bytes:
                    raise OSError("Public document exceeded size limit.")
                return body, headers, url
        except HTTPException as error:
            raise OSError(f"Invalid HTTP response: {error}") from error
        finally:
            connection.close()
    raise OSError("Too many redirects for the public document.")


def fetch_in_project_environment(python, url, max_bytes, same_origin):
    try:
        process = subprocess.run(
            [str(python), "-m", "src.public_web"],
            cwd=PROJECT, input=json.dumps([url, max_bytes, same_origin]).encode(),
            capture_output=True, timeout=40, check=True,
        )
    except subprocess.TimeoutExpired as error:
        raise TimeoutError("Истекло время ожидания HTTPS-запроса из .venv.") from error
    except (OSError, subprocess.SubprocessError) as error:
        raise OSError("Не удалось запустить HTTPS-загрузчик из .venv.") from error
    metadata, separator, body = process.stdout.partition(b"\n")
    if not separator or len(body) > max_bytes:
        raise OSError("Некорректный ответ HTTPS-загрузчика из .venv.")
    result = json.loads(metadata)
    if "error" in result:
        message = result["error"]
        if "status" in result:
            raise DownloadHTTPError(result["status"], message)
        error_types = {"tls": ssl.SSLCertVerificationError, "timeout": TimeoutError, "url": ValueError}
        raise error_types.get(result.get("kind"), OSError)(message)
    headers = Message()
    for name, value in result["headers"]:
        headers[name] = value
    return body, headers, result["url"]


def main():
    url, max_bytes, same_origin = json.load(sys.stdin)
    context = system_tls_context()
    if context is None:
        result = {"kind": "tls", "error": "Установи truststore в .venv для проверки сертификатов Windows."}
        body = b""
    else:
        try:
            body, headers, final_url = fetch_with_context(url, max_bytes, same_origin, context)
        except (OSError, ValueError) as error:
            result = {"error": str(error)}
            body = b""
            if isinstance(error, DownloadHTTPError):
                result["status"] = error.status
            elif isinstance(error, ssl.SSLCertVerificationError):
                result["kind"] = "tls"
            elif isinstance(error, TimeoutError):
                result["kind"] = "timeout"
            elif isinstance(error, ValueError):
                result["kind"] = "url"
        else:
            result = {"headers": list(headers.items()), "url": final_url}
    sys.stdout.buffer.write(json.dumps(result).encode() + b"\n" + body)


if __name__ == "__main__":
    main()
