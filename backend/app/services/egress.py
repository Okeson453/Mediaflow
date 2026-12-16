"""Fail-closed source-host DNS guard; the Squid gateway re-applies IP checks
for every redirect/CDN request made by yt-dlp.
"""
import ipaddress
import socket
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from urllib.parse import urlparse

APPROVED_SUFFIXES = ("facebook.com", "facebook.net", "fb.com", "fb.watch", "fbcdn.net", "fbsbx.com")
_DNS_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="mediaflow-egress-dns")


def host_is_approved(host: str) -> bool:
    value = (host or "").rstrip(".").lower()
    return bool(value) and any(value == suffix or value.endswith("." + suffix) for suffix in APPROVED_SUFFIXES)


def _resolve(host: str):
    return socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)


def validate_public_host(host: str, timeout_seconds: float = 5.0, resolver=None):
    if not host_is_approved(host):
        raise ValueError("Source host is outside the approved Facebook media domain allowlist")
    future = _DNS_POOL.submit(resolver or _resolve, host)
    try:
        answers = future.result(timeout=timeout_seconds)
    except FutureTimeout as exc:
        future.cancel()
        raise ValueError("Source DNS resolution timed out; refusing outbound request") from exc
    addresses = {item[4][0].split("%", 1)[0] for item in answers}
    if not addresses:
        raise ValueError("Source DNS returned no addresses")
    for raw in addresses:
        try:
            address = ipaddress.ip_address(raw)
        except ValueError as exc:
            raise ValueError("Source DNS returned an invalid address") from exc
        if not address.is_global:
            raise ValueError("Source DNS resolved to a private, reserved, loopback, link-local, or non-global address")
    return addresses


def validate_source_url_egress(url: str, timeout_seconds: float = 5.0):
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Worker egress only permits HTTPS Facebook media URLs")
    return validate_public_host(parsed.hostname, timeout_seconds)
