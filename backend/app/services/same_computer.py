"""Is this agent on the controller's own computer? (ADR-067)

Files and commands of another computer would cross the network over plain HTTP,
together with the token that allows them. Until that connection is encrypted and
both sides prove who they are (ADR-047), agents use tools only on the computer
the controller runs on, where nothing leaves the machine.

An address counts as this computer when it is a loopback address or one of the
machine's own. A name doesn't, because it can lead somewhere else a moment
later; "localhost" is the exception. A controller in a container can't see its
host, so its administrator may name it in SAME_COMPUTER_HOSTS.
"""

import ipaddress
import socket
from urllib.parse import urlsplit

from app.core.config import get_settings


def _own_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Whether the system would send to it from the same address, which it only
    does for its own. A UDP socket that connects sends nothing."""
    family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as probe:
            probe.connect((str(address), 9))
            mine = ipaddress.ip_address(probe.getsockname()[0].split("%", 1)[0])
    except (OSError, ValueError):
        return False
    return mine == address


def _named_hosts() -> set[str]:
    return {h.strip().lower() for h in get_settings().same_computer_hosts.split(",") if h.strip()}


def is_same_computer(agent_url: str | None) -> bool:
    host = (urlsplit(agent_url or "").hostname or "").lower()
    if not host:
        return False
    if host == "localhost" or host in _named_hosts():
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    address = mapped or address
    if address.is_unspecified or address.is_multicast:
        return False
    return address.is_loopback or _own_address(address)


def tools_refusal(name: str, agent_url: str | None) -> str | None:
    """Why agents can't use files and commands there; None when they can. Its
    models are another matter: they work from any computer."""
    if is_same_computer(agent_url):
        return None
    return (
        f"Lycosa can't work on {name}'s files yet, because the connection to it isn't "
        "encrypted. You can still use its model, with the files of the computer that runs Lycosa."
    )
