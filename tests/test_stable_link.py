"""scripts/stable_link.py: the hub's half of the link that survives tunnel restarts.

The Worker's half is tested in deploy/stable-link/worker.test.mjs, against the same
signed vector as ``TestSigning`` here, so the two cannot drift apart unnoticed.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import ssl
import sys
import urllib.error
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "stable_link.py"

# The vector worker.test.mjs checks too.
VECTOR_KEY = "0123456789abcdef" * 4
VECTOR_TS = 1764633600
VECTOR_URL = "https://quiet-river-stone-demo.trycloudflare.com"
VECTOR_SIG = "ca8bc69344610cf0210482f9ca878c2bca6b45289aa74bd427b84e214eaecf85"
WORKER = "https://edurev-link.example.workers.dev"


def load_script():
    """The script as a module, without running it."""
    spec = importlib.util.spec_from_file_location("stable_link", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up by name
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def link():
    """The loaded script."""
    return load_script()


class TestTunnelName:
    """Only a quick tunnel's own name is ever taken from cloudflared's output."""

    def test_the_boxed_line_cloudflared_prints(self, link) -> None:
        line = "2026-12-02T10:00:00Z INF |  https://quiet-river-stone-demo.trycloudflare.com  |\n"
        assert link.tunnel_url_in(line) == VECTOR_URL

    def test_cloudflareds_own_endpoint_is_not_a_tunnel(self, link) -> None:
        """An error line names api.trycloudflare.com; publishing it would break the link."""
        line = 'ERR failed to request quick Tunnel: Post "https://api.trycloudflare.com/tunnel"'
        assert link.tunnel_url_in(line) is None

    def test_another_host_is_not_a_tunnel(self, link) -> None:
        assert link.tunnel_url_in("see https://evil-site.example.com now") is None

    def test_a_path_after_the_name_is_left_off(self, link) -> None:
        assert link.tunnel_url_in(f"{VECTOR_URL}/api/health") == VECTOR_URL


class TestSigning:
    """The update the Worker accepts."""

    def test_known_vector(self, link) -> None:
        """The same value worker.test.mjs verifies with Web Crypto."""
        assert link.sign(VECTOR_KEY, VECTOR_TS, VECTOR_URL) == VECTOR_SIG

    def test_body_carries_url_time_and_signature(self, link) -> None:
        body = json.loads(link.update_body(VECTOR_KEY, VECTOR_URL, now=VECTOR_TS + 0.9))
        assert body == {"url": VECTOR_URL, "ts": VECTOR_TS, "sig": VECTOR_SIG}

    def test_a_different_name_needs_a_different_signature(self, link) -> None:
        other = "https://other-words-here.trycloudflare.com"
        assert link.sign(VECTOR_KEY, VECTOR_TS, other) != VECTOR_SIG

    def test_new_keys_are_random_hex(self, link) -> None:
        first, second = link.new_key(), link.new_key()
        assert link.KEY_PATTERN.fullmatch(first) and first != second


class TestKeyFile:
    """~/.edurev-link: the only secret on the hub."""

    def test_round_trip(self, link, tmp_path: Path) -> None:
        path = tmp_path / "key"
        link.write_config(path, WORKER, VECTOR_KEY)
        assert link.read_config(path) == link.LinkConfig(link_url=WORKER, key=VECTOR_KEY)

    def test_a_fresh_file_has_no_address_yet(self, link, tmp_path: Path) -> None:
        """new-key writes the key before the Worker exists; run must say what is missing."""
        path = tmp_path / "key"
        link.write_config(path, "", VECTOR_KEY)
        assert link.read_key(path) == VECTOR_KEY
        with pytest.raises(link.ConfigError, match="set-url"):
            link.read_config(path)

    def test_a_short_key_is_refused(self, link, tmp_path: Path) -> None:
        path = tmp_path / "key"
        link.write_config(path, WORKER, "abc123")
        with pytest.raises(link.ConfigError, match="64 hex"):
            link.read_config(path)

    def test_a_missing_file_says_how_to_make_one(self, link, tmp_path: Path) -> None:
        with pytest.raises(link.ConfigError, match="new-key"):
            link.read_config(tmp_path / "absent")

    @pytest.mark.parametrize(
        "address", ["http://edurev-link.example.workers.dev", "https://", "https://a b"]
    )
    def test_an_address_that_is_not_https_and_a_host_is_refused(
        self, link, tmp_path: Path, address: str
    ) -> None:
        path = tmp_path / "key"
        link.write_config(path, address, VECTOR_KEY)
        with pytest.raises(link.ConfigError):
            link.read_config(path)

    @pytest.mark.skipif(os.name != "posix", reason="file modes are a POSIX matter")
    def test_written_owner_only(self, link, tmp_path: Path) -> None:
        path = tmp_path / "key"
        link.write_config(path, WORKER, VECTOR_KEY)
        assert path.stat().st_mode & 0o777 == 0o600

    @pytest.mark.skipif(os.name != "posix", reason="file modes are a POSIX matter")
    def test_a_file_others_can_read_is_refused(self, link, tmp_path: Path) -> None:
        path = tmp_path / "key"
        link.write_config(path, WORKER, VECTOR_KEY)
        path.chmod(0o644)
        with pytest.raises(link.ConfigError, match="chmod 600"):
            link.read_config(path)


class TestCommands:
    """new-key, show-key and set-url."""

    def test_setup_in_order(self, link, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        path = tmp_path / "key"
        assert link.main(["--config", str(path), "new-key"]) == 0
        assert link.main(["--config", str(path), "show-key"]) == 0
        key = capsys.readouterr().out
        assert link.KEY_PATTERN.fullmatch(key)
        assert link.main(["--config", str(path), "set-url", f"{WORKER}/"]) == 0
        assert link.read_config(path) == link.LinkConfig(link_url=WORKER, key=key)

    def test_new_key_will_not_overwrite_a_key_already_in_use(self, link, tmp_path: Path) -> None:
        path = tmp_path / "key"
        link.write_config(path, WORKER, VECTOR_KEY)
        assert link.main(["--config", str(path), "new-key"]) == 1
        assert link.read_key(path) == VECTOR_KEY

    def test_run_without_an_address_stops_before_starting_anything(
        self, link, tmp_path: Path
    ) -> None:
        path = tmp_path / "key"
        link.write_config(path, "", VECTOR_KEY)
        assert link.main(["--config", str(path), "run", "--cloudflared", "does-not-exist"]) == 1


class FakeResponse:
    """What urlopen returns, enough to be closed."""

    def close(self) -> None:
        """Nothing to release."""


def http_error(code: int) -> urllib.error.HTTPError:
    """An HTTP error response as urllib raises it."""
    return urllib.error.HTTPError(WORKER, code, "error", {}, io.BytesIO(b""))  # type: ignore[arg-type]


class TestSending:
    """One update to the Worker."""

    def test_posts_signed_json_to_the_update_path(self, link) -> None:
        seen = []

        def opener(request, timeout):
            seen.append(request)
            return FakeResponse()

        link.send_update(link.LinkConfig(WORKER, VECTOR_KEY), VECTOR_URL, opener=opener)
        (request,) = seen
        assert request.full_url == f"{WORKER}/__link"
        assert request.get_method() == "POST"
        body = json.loads(request.data)
        assert body["url"] == VECTOR_URL
        assert body["sig"] == link.sign(VECTOR_KEY, body["ts"], VECTOR_URL)

    def test_a_refused_signature_is_not_retried(self, link) -> None:
        def opener(request, timeout):
            raise http_error(403)

        with pytest.raises(link.Refused, match="clock"):
            link.send_update(link.LinkConfig(WORKER, VECTOR_KEY), VECTOR_URL, opener=opener)

    def test_a_re_signed_handshake_is_tried_again_on_a_fresh_connection(self, link) -> None:
        """The college firewall re-signs some connections; the next one usually passes."""
        calls = []

        def opener(request, timeout):
            calls.append(1)
            if len(calls) < 3:
                error = ssl.SSLCertVerificationError("self-signed certificate in certificate chain")
                error.verify_code = 19
                raise urllib.error.URLError(error)
            return FakeResponse()

        link.send_update(link.LinkConfig(WORKER, VECTOR_KEY), VECTOR_URL, opener=opener)
        assert len(calls) == 3

    def test_a_certificate_for_the_wrong_host_is_never_retried(self, link) -> None:
        """Only an untrusted issuer looks like the firewall; a wrong host is a real failure."""
        calls = []

        def opener(request, timeout):
            calls.append(1)
            error = ssl.SSLCertVerificationError("hostname mismatch")
            error.verify_code = 62
            raise urllib.error.URLError(error)

        with pytest.raises(urllib.error.URLError):
            link.send_update(link.LinkConfig(WORKER, VECTOR_KEY), VECTOR_URL, opener=opener)
        assert len(calls) == 1


class FakeClock:
    """A clock that moves only when something sleeps."""

    def __init__(self) -> None:
        """Start at zero."""
        self.now = 0.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        """Move on."""
        self.sleeps.append(seconds)
        self.now += seconds

    def __call__(self) -> float:
        """The time."""
        return self.now


class TestPublishing:
    """Retrying until the Worker has the new address."""

    def test_network_failures_are_retried_with_backoff(self, link) -> None:
        clock, attempts = FakeClock(), []

        def sender(config, url):
            attempts.append(url)
            if len(attempts) < 3:
                raise urllib.error.URLError("no route")

        config = link.LinkConfig(WORKER, VECTOR_KEY)
        assert link.publish(config, VECTOR_URL, sender=sender, sleep=clock.sleep, clock=clock)
        assert clock.sleeps == [5, 10]

    def test_gives_up_after_the_deadline(self, link) -> None:
        clock = FakeClock()

        def sender(config, url):
            raise urllib.error.URLError("no route")

        config = link.LinkConfig(WORKER, VECTOR_KEY)
        assert not link.publish(config, VECTOR_URL, sender=sender, sleep=clock.sleep, clock=clock)
        assert clock.now <= link.PUBLISH_DEADLINE_SECONDS

    def test_a_refusal_ends_at_once(self, link) -> None:
        clock = FakeClock()

        def sender(config, url):
            raise link.Refused("no")

        config = link.LinkConfig(WORKER, VECTOR_KEY)
        assert not link.publish(config, VECTOR_URL, sender=sender, sleep=clock.sleep, clock=clock)
        assert clock.sleeps == []

    def test_a_replaced_name_is_never_sent(self, link) -> None:
        sent = []
        config = link.LinkConfig(WORKER, VECTOR_KEY)
        published = link.publish(
            config, VECTOR_URL, still_wanted=lambda: False, sender=lambda c, u: sent.append(u)
        )
        assert not published and sent == []


class TestAnnouncer:
    """Two quick restarts: the dead first name must not overwrite the live second one."""

    def test_only_the_newest_name_is_published(self, link, monkeypatch: pytest.MonkeyPatch) -> None:
        sent = []
        monkeypatch.setattr(link, "wait_until_reachable", lambda url: True)
        monkeypatch.setattr(link, "send_update", lambda config, url: sent.append(url))
        announcer = link.Announcer(link.LinkConfig(WORKER, VECTOR_KEY))
        newer = "https://second-tunnel-name.trycloudflare.com"
        announcer._latest = newer  # cloudflared restarted before the first name resolved
        assert not announcer.announce(VECTOR_URL)
        assert announcer.announce(newer)
        assert sent == [newer]

    def test_each_name_is_handed_on_once(self, link) -> None:
        started = []
        lines = [
            "INF Requesting new quick Tunnel on trycloudflare.com...\n",
            f"INF |  {VECTOR_URL}  |\n",
            f"INF Registered tunnel connection, see {VECTOR_URL}\n",
        ]
        link.watch_output(lines, started.append)
        assert started == [VECTOR_URL]


class TestCommandLine:
    """The cloudflared command run on the hub."""

    def test_quick_tunnel_over_http2_by_default(self, link) -> None:
        """The hub network drops QUIC every 15-35 minutes in the daytime."""
        args = link.parse_args(["run", "--cloudflared", "/home/jovyan/cloudflared"])
        command = link.cloudflared_command(args.cloudflared, args.port, args.protocol)
        assert command == [
            "/home/jovyan/cloudflared",
            "tunnel",
            "--no-autoupdate",
            "--protocol",
            "http2",
            "--url",
            "http://localhost:8000",
        ]
