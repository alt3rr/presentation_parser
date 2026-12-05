"""Fetch untrusted public HTTPS documents without accessing local network addresses."""

from email.message import Message
from http.client import HTTPException, HTTPSConnection
from ipaddress import ip_address
import socket
from urllib.parse import urljoin, urlsplit


MAX_BYTES = 16 * 1024 * 1024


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


def fetch_public(url, *, max_bytes=MAX_BYTES):
    for _ in range(4):
        parts = urlsplit(url)
        if (
            parts.scheme != "https" or not parts.hostname
            or parts.username is not None or parts.password is not None
            or parts.port not in {None, 443}
        ):
            raise ValueError("Expected a public HTTPS URL without credentials or a custom port.")
        addresses = public_addresses(parts.hostname)
        connection = HTTPSConnection(parts.hostname, timeout=8)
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
                    raise OSError(f"Public source returned HTTP {response.status}.")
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
