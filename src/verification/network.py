"""Telling a network that re-signs connections apart from an issuer that is down.

The University's network inspects some HTTPS connections. A Sophos firewall opens
them and hands the client a copy of the issuer's certificate signed with its own
key. On 20 November 2026 that happened to 2 of 27 handshakes from the college
JupyterHub, and to up to 3 of 3 for one issuer from the hostel network. This
system trusts only the public roots, so such a handshake fails verification, as
it should. It used to be reported as "the issuer's website could not be reached".

The firewall picks connections, not hosts, so a fresh connection usually gets
through untouched. That is the whole of what this module does: a handshake that
failed because the chain ended in a certificate no public root vouches for is
tried again on a new connection, a few times. The firewall's certificate is
never trusted (design rules §5). An expired certificate, or one for another host
name, is a fact about the issuer's own site, and it is not retried.

When every try is re-signed, the reviewer is told that, in its own words
(``BLOCKED_MESSAGE``), and nothing is cached: the next check meets a different
connection.
"""

from __future__ import annotations

import logging
import ssl
from collections.abc import Awaitable, Callable
from typing import TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Tries after the first. Measured on the hub at 2 re-signed handshakes in 27, so
# five in a row is about one check in a million; on the hostel network it is not
# that rare, which is what the reviewer's message is for.
RETRIES = 4

# OpenSSL's codes for a chain that ends in a certificate no trusted root signed,
# which is what a re-signing firewall produces: 19 is a self-signed certificate in
# the chain, 20 an issuer that cannot be found locally. Expiry (10) and a wrong
# host name (62) are left out on purpose.
RESIGNED_CODES = frozenset({19, 20})

# Chromium's name for the same failure.
BROWSER_RESIGNED = "net::ERR_CERT_AUTHORITY_INVALID"

BLOCKED_MESSAGE = (
    "The college network re-signed the connection to the issuer's website on every "
    "try, so its page could not be read safely. That says nothing about the "
    "document. Checking again later, or from outside the campus network, usually "
    "gets through."
)
# The same fact, short, for places that carry an error string rather than a line.
BLOCKED_ERROR = "the network re-signed the connection on every try"


class NetworkResigned(Exception):
    """Every try met a certificate the network had put in place of the issuer's."""


def _causes(error: BaseException) -> list[BaseException]:
    """The error and every error it was raised from or carries, each once.

    httpx chains the TLS error as a cause; requests and urllib3 carry it as a
    ``reason`` or as an argument instead.
    """
    found: list[BaseException] = []
    pending: list[BaseException] = [error]
    while pending:
        current = pending.pop()
        if any(current is seen for seen in found):
            continue
        found.append(current)
        linked = [current.__cause__, current.__context__, getattr(current, "reason", None)]
        linked.extend(arg for arg in current.args if isinstance(arg, BaseException))
        pending.extend(item for item in linked if isinstance(item, BaseException))
    return found


def resigned(error: BaseException) -> bool:
    """Whether a failure was a handshake the network re-signed."""
    for cause in _causes(error):
        if isinstance(cause, ssl.SSLCertVerificationError) and cause.verify_code in RESIGNED_CODES:
            return True
        if BROWSER_RESIGNED in str(cause):
            return True
    return False


def retried(call: Callable[[], T], retries: int = RETRIES) -> T:
    """Run ``call``, and again on a fresh connection while the network re-signs it."""
    for attempt in range(retries + 1):
        try:
            return call()
        except Exception as error:
            if not resigned(error):
                raise
            if attempt == retries:
                raise NetworkResigned(f"re-signed on all {retries + 1} tries") from error
            logger.info(
                "The network re-signed a connection; trying again (%d of %d).",
                attempt + 2,
                retries + 1,
            )
    raise AssertionError("not reached")  # pragma: no cover - the loop always returns or raises


async def retried_async(call: Callable[[], Awaitable[T]], retries: int = RETRIES) -> T:
    """``retried`` for a coroutine: ``call`` makes a fresh one for every try."""
    for attempt in range(retries + 1):
        try:
            return await call()
        except Exception as error:
            if not resigned(error):
                raise
            if attempt == retries:
                raise NetworkResigned(f"re-signed on all {retries + 1} tries") from error
            logger.info(
                "The network re-signed a connection; trying again (%d of %d).",
                attempt + 2,
                retries + 1,
            )
    raise AssertionError("not reached")  # pragma: no cover - the loop always returns or raises
