"""Keep one link to the portal that does not change when the tunnel restarts.

A quick Cloudflare tunnel needs no account and no domain, but cloudflared picks a new
random name (``https://<words>.trycloudflare.com``) every time it starts, and the
college hub restarts often. This script runs that tunnel and, whenever it prints a
new name, tells a small Cloudflare Worker (``deploy/stable-link/``) where the portal
now is. People keep one address, ``https://edurev-link.<subdomain>.workers.dev``, and
the Worker sends them on.

    python scripts/stable_link.py new-key     # once, on the laptop: writes ~/.edurev-link
    python scripts/stable_link.py show-key | npx wrangler secret put LINK_KEY
    python scripts/stable_link.py set-url https://edurev-link.<subdomain>.workers.dev
    python scripts/stable_link.py run --cloudflared ~/cloudflared    # every hub start

``run`` takes the place of starting cloudflared by hand; serve.py is started as before,
with ``--allowed-host "*.trycloudflare.com"``. Setup: ``deploy/stable-link/README.md``.

What it guards against (docs/security.md, "The stable link"):

* No Cloudflare API token lives on the hub. The only secret is a random key that can do
  one thing: point this one link at a quick-tunnel name. The Worker refuses any other
  host, so even a stolen key cannot send people to a site of the thief's own domain.
* Each update is signed (HMAC-SHA256 over the time and the name) and goes stale after
  five minutes, so one read off the wire cannot be used later.
* The key file must be readable by its owner only; the key is never printed by ``run``
  or logged.
* A connection the college network re-signs is refused and tried again on a fresh one,
  never trusted (the same rule as ``src/verification/network.py``).
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

logger = logging.getLogger("stable_link")

T = TypeVar("T")

DEFAULT_CONFIG = Path.home() / ".edurev-link"
KEY_BYTES = 32
KEY_PATTERN = re.compile(r"[0-9a-f]{64}")
# The Worker's own address: https and a host name, nothing else.
LINK_URL_PATTERN = re.compile(r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)+")
# The same rule the Worker applies: several hyphen-joined words, so cloudflared's own
# api.trycloudflare.com in an error line is never taken for the portal's name.
TUNNEL_PATTERN = re.compile(r"https://[a-z0-9]+(?:-[a-z0-9]+)+\.trycloudflare\.com")
UPDATE_PATH = "/__link"
USER_AGENT = "edurev-stable-link"
REQUEST_TIMEOUT_SECONDS = 20
# A new quick-tunnel name can take a few seconds to resolve; wait this long at most
# before telling the Worker anyway, since the old name is gone either way.
REACHABLE_WAIT_SECONDS = 90
REACHABLE_POLL_SECONDS = 3
# How long to keep trying to reach the Worker before giving up on this name.
PUBLISH_DEADLINE_SECONDS = 300
PUBLISH_BACKOFF_SECONDS = (5, 10, 20, 40, 60)
# Restart cloudflared after it exits, waiting longer each time it fails quickly.
RESTART_BACKOFF_SECONDS = (5, 10, 30, 60)
STABLE_RUN_SECONDS = 600
# Fresh-connection retries when the network re-signs TLS (see src/verification/network.py):
# OpenSSL 19 = self-signed certificate in the chain, 20 = issuer not found locally.
RESIGNED_CODES = frozenset({19, 20})
RESIGNED_RETRIES = 4
CHILD_STOP_SECONDS = 10


class ConfigError(Exception):
    """The key file is missing, malformed or readable by others."""


class Refused(Exception):
    """The Worker answered, and said no in a way trying again will not fix."""


@dataclass(frozen=True)
class LinkConfig:
    """Where the Worker is and the key shared with it."""

    link_url: str
    key: str


def new_key() -> str:
    """A fresh random key, as 64 hex characters."""
    return secrets.token_hex(KEY_BYTES)


def write_config(path: Path, link_url: str, key: str) -> None:
    """Write the key file, readable by its owner only from the first byte."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(f"LINK_URL={link_url}\nLINK_KEY={key}\n")
    if os.name == "posix":
        path.chmod(0o600)  # a file that already existed keeps its old mode otherwise


def read_values(path: Path) -> dict[str, str]:
    """The NAME=value lines of the key file, refusing one others can read."""
    if not path.is_file():
        raise ConfigError(f"No key file at {path}. Run: python scripts/stable_link.py new-key")
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise ConfigError(f"{path} is readable by other users. Run: chmod 600 {path}")
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.partition("=")
        if separator:
            values[name.strip()] = value.strip()
    return values


def read_key(path: Path) -> str:
    """The shared key alone."""
    key = read_values(path).get("LINK_KEY", "")
    if not KEY_PATTERN.fullmatch(key):
        raise ConfigError(f"LINK_KEY in {path} is not 64 hex characters.")
    return key


def read_config(path: Path) -> LinkConfig:
    """Read and check the key file."""
    key = read_key(path)
    link_url = read_values(path).get("LINK_URL", "").rstrip("/")
    if not LINK_URL_PATTERN.fullmatch(link_url):
        raise ConfigError(
            f"No Worker address in {path} yet. Run: python scripts/stable_link.py set-url <address>"
        )
    return LinkConfig(link_url=link_url, key=key)


def tunnel_url_in(line: str) -> str | None:
    """The quick-tunnel address in a line of cloudflared output, if there is one."""
    match = TUNNEL_PATTERN.search(line)
    return match.group(0) if match else None


def sign(key: str, ts: int, url: str) -> str:
    """HMAC-SHA256 of "<ts>\\n<url>" under the key, as hex; the Worker checks the same."""
    return hmac.new(key.encode("utf-8"), f"{ts}\n{url}".encode(), hashlib.sha256).hexdigest()


def update_body(key: str, url: str, now: float | None = None) -> bytes:
    """The signed JSON the Worker accepts."""
    ts = int(time.time() if now is None else now)
    return json.dumps({"url": url, "ts": ts, "sig": sign(key, ts, url)}).encode("utf-8")


def resigned(error: BaseException) -> bool:
    """Whether a failure was a TLS handshake the network re-signed."""
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if (
            isinstance(current, ssl.SSLCertVerificationError)
            and current.verify_code in RESIGNED_CODES
        ):
            return True
        reason = getattr(current, "reason", None)
        current = (
            reason
            if isinstance(reason, BaseException)
            else current.__cause__ or current.__context__
        )
    return False


def on_fresh_connection(call: Callable[[], T], retries: int = RESIGNED_RETRIES) -> T:
    """Run ``call``, and again on a fresh connection while the network re-signs it."""
    for attempt in range(retries + 1):
        try:
            return call()
        except Exception as error:
            if not resigned(error) or attempt == retries:
                raise
            logger.info("The network re-signed the connection; trying a fresh one.")
    raise AssertionError("not reached")  # pragma: no cover - the loop returns or raises


def send_update(
    config: LinkConfig, url: str, opener: Callable[..., object] = urllib.request.urlopen
) -> None:
    """Tell the Worker the portal's new address, once."""
    request = urllib.request.Request(
        f"{config.link_url}{UPDATE_PATH}",
        data=update_body(config.key, url),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        on_fresh_connection(lambda: opener(request, timeout=REQUEST_TIMEOUT_SECONDS).close())
    except urllib.error.HTTPError as error:
        if error.code == 403:
            raise Refused(
                "The Worker refused the signature: the key on this machine differs from "
                "LINK_KEY on the Worker, or this machine's clock is more than 5 minutes off."
            ) from error
        if error.code in (400, 409):
            raise Refused(f"The Worker refused the update ({error.code}).") from error
        raise


def publish(
    config: LinkConfig,
    url: str,
    still_wanted: Callable[[], bool] = lambda: True,
    sender: Callable[[LinkConfig, str], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """Tell the Worker the new address, retrying network failures for a few minutes."""
    sender = sender or send_update  # looked up at call time, so a test can replace it
    deadline = clock() + PUBLISH_DEADLINE_SECONDS
    attempt = 0
    while True:
        if not still_wanted():
            logger.info("%s was replaced by a newer tunnel before it was published.", url)
            return False
        try:
            sender(config, url)
            logger.info("The stable link now leads to %s", url)
            return True
        except Refused as error:
            logger.error("%s", error)
            return False
        except (OSError, urllib.error.URLError) as error:
            wait = PUBLISH_BACKOFF_SECONDS[min(attempt, len(PUBLISH_BACKOFF_SECONDS) - 1)]
            if clock() + wait > deadline:
                logger.error(
                    "Could not reach the Worker for %d s (%s); the link still has the old address.",
                    PUBLISH_DEADLINE_SECONDS,
                    error,
                )
                return False
            logger.warning("Could not reach the Worker (%s); trying again in %d s.", error, wait)
            sleep(wait)
            attempt += 1


def wait_until_reachable(
    url: str,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """Wait until the new tunnel name answers at all (any HTTP status counts)."""
    deadline = clock() + REACHABLE_WAIT_SECONDS
    probe = urllib.request.Request(f"{url}/api/health", headers={"User-Agent": USER_AGENT})
    while clock() < deadline:
        try:
            urllib.request.urlopen(probe, timeout=REQUEST_TIMEOUT_SECONDS).close()
            return True
        except urllib.error.HTTPError:
            return True  # Cloudflare answered for this name; the portal may still be starting.
        except (OSError, urllib.error.URLError):
            sleep(REACHABLE_POLL_SECONDS)
    return False


class Announcer:
    """Publishes each new tunnel name in the background; only the newest is ever sent.

    When cloudflared restarts twice in quick succession, the first name is dead before
    it resolves. Without this check its late publish would overwrite the live one.
    """

    def __init__(self, config: LinkConfig) -> None:
        """Remember where to publish."""
        self._config = config
        self._lock = threading.Lock()
        self._latest: str | None = None

    def latest(self) -> str | None:
        """The newest tunnel name seen."""
        with self._lock:
            return self._latest

    def __call__(self, url: str) -> None:
        """Record a new name and publish it without blocking cloudflared's output."""
        with self._lock:
            self._latest = url
        threading.Thread(target=self.announce, args=(url,), daemon=True).start()

    def announce(self, url: str) -> bool:
        """Wait for the name to resolve, then publish it if nothing newer came first."""
        if not wait_until_reachable(url):
            logger.warning(
                "%s did not answer within %d s; publishing it anyway.", url, REACHABLE_WAIT_SECONDS
            )
        return publish(self._config, url, still_wanted=lambda: self.latest() == url)


def watch_output(lines: Iterable[str], start: Callable[[str], None]) -> None:
    """Echo cloudflared's output and hand each new tunnel name to ``start`` once."""
    announced: set[str] = set()
    for line in lines:
        sys.stdout.write(line)
        sys.stdout.flush()
        url = tunnel_url_in(line)
        if url and url not in announced:
            announced.add(url)
            logger.info("New tunnel address: %s", url)
            start(url)


def cloudflared_command(binary: str, port: int, protocol: str) -> list[str]:
    """The quick-tunnel command line."""
    return [
        binary,
        "tunnel",
        "--no-autoupdate",
        "--protocol",
        protocol,
        "--url",
        f"http://localhost:{port}",
    ]


def run(config: LinkConfig, binary: str, port: int, protocol: str) -> None:
    """Run the quick tunnel for good: restart it when it exits, publish every new name."""
    announcer = Announcer(config)
    failures = 0
    while True:
        started = time.monotonic()
        command = cloudflared_command(binary, port, protocol)
        logger.info("Starting: %s", " ".join(command))
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            assert process.stdout is not None
            watch_output(process.stdout, announcer)
            process.wait()
        except KeyboardInterrupt:
            process.terminate()
            try:
                process.wait(timeout=CHILD_STOP_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
            logger.info("Stopped. The stable link keeps its last address until the next run.")
            return
        failures = 0 if time.monotonic() - started > STABLE_RUN_SECONDS else failures + 1
        wait = RESTART_BACKOFF_SECONDS[min(failures, len(RESTART_BACKOFF_SECONDS) - 1)]
        logger.warning(
            "cloudflared exited (code %s); starting it again in %d s.", process.returncode, wait
        )
        try:
            time.sleep(wait)
        except KeyboardInterrupt:
            return


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """The command line."""
    parser = argparse.ArgumentParser(description="One portal link that survives tunnel restarts.")
    parser.add_argument(
        "--config", type=Path, default=DEFAULT_CONFIG, help="the key file (default ~/.edurev-link)"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("new-key", help="write a key file with a fresh key")
    make.add_argument("--force", action="store_true", help="replace an existing key file")
    commands.add_parser(
        "show-key", help="print the key, to pipe into: npx wrangler secret put LINK_KEY"
    )
    set_url = commands.add_parser("set-url", help="record the Worker's address in the key file")
    set_url.add_argument("link_url", help="e.g. https://edurev-link.<subdomain>.workers.dev")
    runner = commands.add_parser("run", help="run the quick tunnel and keep the link pointed at it")
    runner.add_argument(
        "--cloudflared", default="cloudflared", help="path to the cloudflared binary"
    )
    runner.add_argument("--port", type=int, default=8000, help="the port serve.py listens on")
    runner.add_argument(
        "--protocol",
        default="http2",
        choices=("http2", "quic", "auto"),
        help="http2: the hub network drops QUIC every 15-35 minutes",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Entry point."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s stable-link: %(message)s", datefmt="%H:%M:%S"
    )
    args = parse_args(argv)
    if args.command == "new-key":
        if args.config.exists() and not args.force:
            logger.error("%s already exists; pass --force to replace its key.", args.config)
            return 1
        write_config(args.config, "", new_key())
        logger.info("Wrote %s. Next: deploy/stable-link/README.md, step 3.", args.config)
        return 0
    try:
        if args.command in ("show-key", "set-url"):
            # LINK_URL is not known until the Worker is deployed, so these two read
            # the key alone (setup steps 3 and 5).
            key = read_key(args.config)
            if args.command == "show-key":
                sys.stdout.write(key)
                return 0
            link_url = args.link_url.strip().rstrip("/")
            if not LINK_URL_PATTERN.fullmatch(link_url):
                raise ConfigError(
                    "The Worker's address looks like https://edurev-link.<subdomain>.workers.dev"
                )
            write_config(args.config, link_url, key)
            logger.info("The key file now points at %s.", link_url)
            return 0
        config = read_config(args.config)
    except (ConfigError, OSError) as error:
        logger.error("%s", error)
        return 1
    run(config, args.cloudflared, args.port, args.protocol)
    return 0


if __name__ == "__main__":
    sys.exit(main())
