"""Following an issuer's redirects without leaving the issuer.

An HTTP client told to follow redirects follows every hop and checks nothing until
the end. For a lookup that starts on a registered issuer domain that is one open
redirect away from a request to ``http://127.0.0.1:8000/...`` or a router's admin
page on this network: the reply would be thrown away when the chain ended off the
issuer's domains, but the request inside the network would already have been made.

So redirects are followed here, one at a time, and a hop to anywhere outside the
issuer's registered domains is not requested at all. The caller reports that the
lookup was redirected away, exactly as it did when the final address was the
only one checked.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import urljoin

from src.verification.issuers import Issuer, is_registered_domain

MAX_REDIRECTS = 3
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


def _location(response: Any) -> str:
    """Where a redirect points, or empty when the response is not one."""
    if getattr(response, "status_code", 0) not in REDIRECT_STATUSES:
        return ""
    headers = getattr(response, "headers", None) or {}
    try:
        return str(headers.get("location") or headers.get("Location") or "")
    except AttributeError:
        return ""


def follow_on_issuer_domains(
    get: Callable[[str], Any], url: str, issuer: Issuer
) -> tuple[Any, str]:
    """Request ``url`` and follow its redirects while they stay on the issuer's domains.

    Returns the last response and, when a hop pointed off the issuer's domains or
    past the redirect limit, that hop's address (which was not requested). ``get``
    must not follow redirects itself.
    """
    current = url
    response = get(current)
    for _ in range(MAX_REDIRECTS):
        location = _location(response)
        if not location:
            return response, ""
        following = urljoin(current, location)
        if not is_registered_domain(following, issuer):
            return response, following
        current = following
        response = get(current)
    if _location(response):
        return response, urljoin(current, _location(response))
    return response, ""


__all__ = ["MAX_REDIRECTS", "follow_on_issuer_domains"]
