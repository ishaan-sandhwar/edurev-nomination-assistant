"""A network that re-signs connections is retried, never trusted, and named when it wins.

The college firewall re-signs some HTTPS connections with its own certificate
(src/verification/network.py). These tests hold three properties: only that
failure is retried, the firewall's certificate is never accepted, and a check
every try of which was re-signed tells the reviewer so instead of "unreachable".
"""

from __future__ import annotations

import asyncio
import ssl

import httpx
import pytest
import requests
import urllib3

from src.verification import network
from src.verification.issuers import BY_KEY
from src.verification.network import (
    BLOCKED_MESSAGE,
    RETRIES,
    NetworkResigned,
    resigned,
    retried,
    retried_async,
)
from src.verification.router import ExtractedCredential, handle_public_url
from src.verification.schema import CheckOutcome

# OpenSSL's own wording for each code, as a handshake reports it.
WORDING = {
    19: "self-signed certificate in certificate chain",
    20: "unable to get local issuer certificate",
    10: "certificate has expired",
    62: "Hostname mismatch, certificate is not valid for 'www.coursera.org'.",
}


def tls_failure(code: int) -> ssl.SSLCertVerificationError:
    """A certificate failure shaped as the ssl module raises it."""
    error = ssl.SSLCertVerificationError(1, f"certificate verify failed: {WORDING[code]}")
    error.verify_code = code
    error.verify_message = WORDING[code]
    return error


def httpx_failure(code: int = 19) -> httpx.ConnectError:
    """What httpx raises: the TLS error is the cause of a ConnectError."""
    error = httpx.ConnectError(str(tls_failure(code)))
    error.__cause__ = tls_failure(code)
    return error


def requests_failure(code: int = 19) -> requests.exceptions.SSLError:
    """What requests raises: the TLS error is carried as a reason, not chained."""
    inner = urllib3.exceptions.SSLError(tls_failure(code))
    pool_gave_up = urllib3.exceptions.MaxRetryError(None, "https://www.coursera.org/", reason=inner)
    return requests.exceptions.SSLError(pool_gave_up)


class Flaky:
    """A call that fails with ``error`` for its first ``failures`` tries, then answers."""

    def __init__(self, failures: int, error: Exception, answer: object = "page") -> None:
        self.failures = failures
        self.error = error
        self.answer = answer
        self.calls = 0

    def __call__(self) -> object:
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error
        return self.answer


# ------------------------------------------------------------------ what counts


class TestWhatCountsAsReSigned:
    @pytest.mark.parametrize("code", [19, 20])
    def test_a_chain_no_public_root_signed(self, code: int) -> None:
        assert resigned(tls_failure(code))

    @pytest.mark.parametrize("code", [10, 62])
    def test_an_expired_or_misnamed_certificate_is_the_issuers_own(self, code: int) -> None:
        """Retrying these would hide a fact about the issuer's site."""
        assert not resigned(tls_failure(code))

    def test_found_behind_httpx(self) -> None:
        assert resigned(httpx_failure())

    def test_found_behind_requests_and_urllib3(self) -> None:
        assert resigned(requests_failure())

    def test_found_in_a_chromium_navigation_error(self) -> None:
        message = "Page.goto: net::ERR_CERT_AUTHORITY_INVALID at https://www.credly.com/badges/x"
        assert resigned(RuntimeError(message))

    def test_chromium_names_other_certificate_failures_differently(self) -> None:
        message = "Page.goto: net::ERR_CERT_DATE_INVALID at https://www.credly.com/badges/x"
        assert not resigned(RuntimeError(message))

    @pytest.mark.parametrize(
        "error",
        [TimeoutError("timed out"), httpx.ConnectError("name resolution failed"), ValueError("x")],
    )
    def test_an_ordinary_failure_is_not(self, error: Exception) -> None:
        assert not resigned(error)

    def test_an_error_that_refers_to_itself_does_not_loop(self) -> None:
        error = RuntimeError("loop")
        error.__context__ = error
        assert not resigned(error)


# ------------------------------------------------------------------ retrying


class TestRetrying:
    def test_a_re_signed_try_is_followed_by_a_fresh_one(self) -> None:
        call = Flaky(failures=2, error=httpx_failure())
        assert retried(call) == "page"
        assert call.calls == 3

    def test_it_gives_up_after_the_retries_and_says_why(self) -> None:
        call = Flaky(failures=99, error=httpx_failure())
        with pytest.raises(NetworkResigned):
            retried(call)
        assert call.calls == RETRIES + 1

    def test_any_other_failure_is_raised_at_once(self) -> None:
        call = Flaky(failures=99, error=TimeoutError("timed out"))
        with pytest.raises(TimeoutError):
            retried(call)
        assert call.calls == 1

    def test_an_expired_certificate_is_not_tried_again(self) -> None:
        call = Flaky(failures=99, error=httpx_failure(code=10))
        with pytest.raises(httpx.ConnectError):
            retried(call)
        assert call.calls == 1

    def test_the_coroutine_form_makes_a_fresh_attempt_each_time(self) -> None:
        attempts: list[int] = []

        async def navigate() -> str:
            attempts.append(1)
            if len(attempts) < 3:
                raise RuntimeError("Page.goto: net::ERR_CERT_AUTHORITY_INVALID at https://x")
            return "loaded"

        assert asyncio.run(retried_async(navigate)) == "loaded"
        assert len(attempts) == 3

    def test_the_coroutine_form_gives_up_too(self) -> None:
        async def navigate() -> str:
            raise RuntimeError("Page.goto: net::ERR_CERT_AUTHORITY_INVALID at https://x")

        with pytest.raises(NetworkResigned):
            asyncio.run(retried_async(navigate))


# ------------------------------------------------------------------ the firewall's certificate


def test_no_module_trusts_anything_but_the_public_roots() -> None:
    """The fix is a retry. Nothing here may add a certificate or switch checking off."""
    source = network.__file__
    with open(source, encoding="utf-8") as handle:
        text = handle.read()
    for forbidden in ("load_verify_locations", "CERT_NONE", "verify=False", "check_hostname"):
        assert forbidden not in text


# ------------------------------------------------------------------ what the reviewer reads


class Reply:
    """The parts of an HTTP response the issuer lookup reads."""

    def __init__(self, status: int = 200, text: str = "", url: str = "") -> None:
        self.status_code = status
        self.text = text
        self.url = url
        self.headers: dict[str, str] = {}
        self.is_success = 200 <= status < 300


class Session:
    """A requests-like session whose first ``failures`` gets are re-signed."""

    def __init__(self, failures: int, reply: Reply) -> None:
        self.failures = failures
        self.reply = reply
        self.calls = 0

    def get(self, url: str, **_: object) -> Reply:
        self.calls += 1
        if self.calls <= self.failures:
            raise requests_failure()
        self.reply.url = self.reply.url or url
        return self.reply


CREDENTIAL = ExtractedCredential(
    issuer_name="Coursera", candidate_name="Ishaan Sandhwar", certificate_id="ABC123"
)


class TestTheIssuerPageLookup:
    def test_a_re_signed_try_still_reaches_the_record(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("VERIFICATION_LIVE_CHECK", "1")
        session = Session(failures=2, reply=Reply(200, "<html><h1>ISHAAN SANDHWAR</h1></html>"))
        result = handle_public_url(CREDENTIAL, BY_KEY["coursera"], session)
        assert result.outcome is CheckOutcome.CONFIRMED
        assert session.calls == 3

    def test_every_try_re_signed_is_named_not_called_unreachable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("VERIFICATION_LIVE_CHECK", "1")
        session = Session(failures=99, reply=Reply(200))
        result = handle_public_url(CREDENTIAL, BY_KEY["coursera"], session)
        assert result.outcome is CheckOutcome.UNREACHABLE
        assert result.detail == BLOCKED_MESSAGE
        assert "could not be reached" not in result.detail
        assert session.calls == RETRIES + 1

    def test_the_message_says_nothing_against_the_document(self) -> None:
        lowered = BLOCKED_MESSAGE.lower()
        assert "says nothing about the document" in lowered
        for word in ("fake", "forged", "fraud", "invalid", "not genuine"):
            assert word not in lowered
