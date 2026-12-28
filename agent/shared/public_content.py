from __future__ import annotations

import ipaddress
import re
import socket
from time import monotonic
from typing import Callable
from unicodedata import normalize

import httpx

_WORD = re.compile(r"[^\W_]+")


def _plain_words(value: str | None) -> str:
    return " ".join(_WORD.findall(normalize("NFC", (value or "").casefold())))


def contains_whole_words(text: str, *phrases: str | None, min_length: int = 1) -> bool:
    """Check that each phrase appears as consecutive words, ignoring case and punctuation."""
    haystack = f" {_plain_words(text)} "
    return all(len(phrase) >= min_length and f" {phrase} " in haystack for phrase in map(_plain_words, phrases))


def fetch_public_content(
    link: str, *, max_bytes: int, timeout: float, allow_partial: bool = False,
    html_only: bool = False, https_only: bool = False, expected_host: str | None = None,
    allow_host: Callable[[str], bool] | None = None,
) -> tuple[bytes, str] | None:
    """Fetch a bounded public response and check each redirect destination.

    ``allow_host`` is asked before every request, redirects included: a host it refuses is never contacted.
    """
    try:
        url = httpx.URL(link)
        deadline = monotonic() + timeout
        for _ in range(3):
            time_left = deadline - monotonic()
            protocols = {"https"} if https_only else {"http", "https"}
            if (time_left <= 0 or url.scheme not in protocols or url.username or url.password or not url.host
                    or (expected_host and url.host.removeprefix("www.") != expected_host)
                    or (allow_host is not None and not allow_host(url.host.lower().removeprefix("www.")))):
                return None
            port = 443 if url.scheme == "https" else 80
            if url.port not in {None, port}:
                return None
            host = url.raw_host.decode("ascii")
            addresses = {
                ipaddress.ip_address(record[4][0])
                for record in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            }
            if not addresses or any(not address.is_global or address.is_multicast for address in addresses):
                return None
            address = min(addresses, key=lambda item: (item.version, str(item)))
            with httpx.Client(timeout=min(4.0, time_left), trust_env=False) as client, client.stream(
                "GET", url.copy_with(host=str(address)), follow_redirects=False,
                headers={"Host": url.netloc.decode("ascii"), "Accept-Encoding": "identity"},
                extensions={"sni_hostname": host},
            ) as response:
                if response.is_redirect and (location := response.headers.get("location")):
                    url = url.join(location)
                    continue
                if (response.status_code != 200
                        or (html_only and "text/html" not in response.headers.get("content-type", ""))
                        or response.headers.get("content-encoding", "identity") != "identity"):
                    return None
                content = bytearray()
                for chunk in response.iter_raw():
                    if len(content) + len(chunk) > max_bytes:
                        if not allow_partial:
                            return None
                        content.extend(chunk[:max_bytes - len(content)])
                        break
                    content.extend(chunk)
                    if monotonic() >= deadline:
                        if not allow_partial:
                            return None
                        break
                return bytes(content), str(url)
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
        return None
    return None


def public_url_answers(link: str, *, timeout: float = 6.0) -> bool:
    """Whether a public URL's site exists and answers, without reading the page.

    For links an AI suggested: a domain that doesn't resolve or a page that is gone (404, 410) fails.
    A site that refuses automated reads (401, 403, 429) still exists, so it passes. The same public-address
    and redirect checks as fetch_public_content apply.
    """
    try:
        url = httpx.URL(link)
        deadline = monotonic() + timeout
        for _ in range(4):
            time_left = deadline - monotonic()
            if (time_left <= 0 or url.scheme not in {"http", "https"} or url.username or url.password
                    or not url.host):
                return False
            port = 443 if url.scheme == "https" else 80
            if url.port not in {None, port}:
                return False
            host = url.raw_host.decode("ascii")
            addresses = {
                ipaddress.ip_address(record[4][0])
                for record in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            }
            if not addresses or any(not address.is_global or address.is_multicast for address in addresses):
                return False
            address = min(addresses, key=lambda item: (item.version, str(item)))
            with httpx.Client(timeout=min(4.0, time_left), trust_env=False) as client, client.stream(
                "GET", url.copy_with(host=str(address)), follow_redirects=False,
                headers={"Host": url.netloc.decode("ascii"), "Accept-Encoding": "identity"},
                extensions={"sni_hostname": host},
            ) as response:
                if response.is_redirect and (location := response.headers.get("location")):
                    url = url.join(location)
                    continue
                return response.status_code not in {404, 410} and response.status_code < 500
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
        return False
    return False
