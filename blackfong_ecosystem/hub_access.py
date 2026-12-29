"""Who may use the hub: programs on this PC, and devices that have paired.

A loopback address is not proof that a caller is on this PC. `tailscale serve` and other proxies connect
from loopback on behalf of remote devices, and a web page can point its own DNS name at 127.0.0.1.
"""

from __future__ import annotations

import ipaddress
from typing import Any, Optional
from urllib.parse import urlsplit

# Routes a device needs before it has paired.
PUBLIC_ENDPOINTS = frozenset(
    {"legion_dashboard", "legion_static", "legion_manifest", "legion_service_worker", "legion_pair"}
)
# Routes that check the agent token themselves, because it may arrive in the request body.
SELF_AUTHORIZED_ENDPOINTS = frozenset({"device_report", "frame_events", "frame_chat"})

_PROXY_HEADER_PREFIXES = ("x-forwarded-", "tailscale-", "cf-connecting-")
_PROXY_HEADERS = frozenset({"forwarded", "via", "x-real-ip"})


def _is_loopback(name: Optional[str]) -> bool:
    text = str(name or "").strip().lower()
    if text == "localhost":
        return True
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return (mapped or address).is_loopback


def _hostname(netloc: str) -> Optional[str]:
    try:
        return urlsplit(f"//{netloc}").hostname
    except ValueError:
        return None


def is_direct_local_request(request: Any) -> bool:
    """True when the caller is a program on this PC talking to the hub without a proxy."""
    if not _is_loopback(request.remote_addr) or not _is_loopback(_hostname(request.host)):
        return False
    names = [name.lower() for name in request.headers.keys()]
    return not any(name in _PROXY_HEADERS or name.startswith(_PROXY_HEADER_PREFIXES) for name in names)


def is_cross_site_request(request: Any) -> bool:
    """True when another website is making the browser call the hub."""
    origin = request.headers.get("Origin")
    if origin is None:
        return request.headers.get("Sec-Fetch-Site", "").lower() == "cross-site"
    try:
        parts = urlsplit(origin)
    except ValueError:
        return True
    if parts.netloc and parts.netloc.lower() == request.host.lower():
        return False
    # Other local pages, such as a development server on another port, may call a local hub.
    return not (_is_loopback(parts.hostname) and is_direct_local_request(request))
