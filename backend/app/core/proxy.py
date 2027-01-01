"""How the controller reaches an address: directly, or through the system's proxy.

httpx reads the proxy of Windows and macOS, but not the exceptions set next to
it, would send this computer's own addresses there, and gives up on a NO_PROXY
with `[::1]` for every address. So it doesn't look for a proxy itself.
(The agent is a package of its own and has the same in its `netcheck.py`.)
"""

import ipaddress
import urllib.request
from typing import Any
from urllib.parse import urlsplit

import httpx


def _here(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def _proxy_url(url: str) -> str | None:
    parts = urlsplit(url)
    host = parts.hostname or ""
    names = (host, f"[{host}]") if ":" in host else (host,)  # NO_PROXY may have either
    if _here(host) or any(urllib.request.proxy_bypass(name) for name in names):
        return None
    proxies = urllib.request.getproxies()
    proxy = proxies.get(parts.scheme) or proxies.get("all")
    if not proxy:
        return None
    return proxy if "://" in proxy else f"http://{proxy}"


def http_options(url: str = "") -> dict[str, Any]:
    """The network settings of an httpx client that talks only to `url`; without
    one it never uses a proxy. SSL_CERT_FILE counts either way."""
    return {
        "proxy": _proxy_url(url) if url else None,
        "trust_env": False,
        "verify": httpx.create_ssl_context(),
    }
