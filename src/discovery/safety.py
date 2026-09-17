"""Which addresses the agent may open, decided before anything is fetched.

A portal address reaches the agent from a search result or from a QR code printed
on a document - both strings someone else chose. Opening one from this server is
a request made on the institution's network, so an address pointing at
``127.0.0.1``, a router's admin page or a cloud metadata endpoint would turn a
certificate upload into a way of reading inside the network. Every address is
screened here first, and the browser then refuses every request off the portal's
own domain (``page.py``).
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit

# Second-level labels under which a registrable domain has three parts:
# ``verify.nptel.ac.in`` belongs to ``nptel.ac.in``, not to ``ac.in``.
COMPOUND_SUFFIXES = frozenset(
    {
        "ac.in",
        "co.in",
        "edu.in",
        "gov.in",
        "net.in",
        "org.in",
        "res.in",
        "nic.in",
        "co.uk",
        "ac.uk",
        "org.uk",
        "gov.uk",
        "com.au",
        "edu.au",
        "org.au",
        "co.jp",
        "com.sg",
        "edu.sg",
        "com.br",
    }
)

Resolver = Callable[[str], Iterable[str]]


def resolve_addresses(host: str) -> list[str]:
    """Every address a hostname resolves to."""
    return sorted({info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)})


def _is_public(address: str) -> bool:
    """True for an address on the public internet."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    return ip.is_global and not ip.is_multicast


def host_of(url: str) -> str:
    """The lowercased hostname of an address, or empty."""
    try:
        return (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def registrable_domain(host: str) -> str:
    """The part of a hostname an owner registers: ``a.example.org`` -> ``example.org``."""
    labels = [label for label in host.lower().rstrip(".").split(".") if label]
    if len(labels) <= 2:
        return ".".join(labels)
    if ".".join(labels[-2:]) in COMPOUND_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def on_domain(url: str, domain: str) -> bool:
    """True when an address sits on this registrable domain or one of its subdomains."""
    host = host_of(url)
    return bool(domain) and (host == domain or host.endswith(f".{domain}"))


def address_problem(url: str, resolver: Resolver | None = resolve_addresses) -> str | None:
    """Why this address may not be opened, or None when it may.

    Pass ``resolver=None`` to screen the address's shape without a DNS lookup.
    """
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return "it is not a web address"
    if parts.scheme != "https":
        return "only https addresses are opened"
    if parts.username or parts.password:
        return "it carries credentials"
    try:
        port = parts.port
    except ValueError:
        return "its port is not a number"
    if port not in (None, 443):
        return "it names a port other than https's own"
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or "." not in host:
        return "it names no public host"
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        return "it names a machine on a private network"

    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return None if _is_public(host) else "it names a private or reserved address"

    if resolver is None:
        return None
    try:
        addresses = list(resolver(host))
    except OSError:
        return "its host could not be resolved"
    if not addresses:
        return "its host could not be resolved"
    if not all(_is_public(address) for address in addresses):
        # DNS can point a public-looking name at a private address.
        return "its host resolves to a private or reserved address"
    return None
