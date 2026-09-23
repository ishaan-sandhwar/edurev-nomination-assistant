"""The one secret this server holds of its own, and the keys derived from it.

Three things need a key nobody outside this process has:

* **Seals** on what the server prepared (``src/api/integrity.py``). A student's
  browser carries the prepared draft back when it is saved, and a seal is how the
  server tells its own output from an edited copy.
* **Login keys** (``src/workflow/accounts.py``). A failed sign-in is counted
  against the login ID that was typed, and what was typed is not stored: it may
  not be a login ID at all, and a UMS password in that box must never reach the
  database (design rules §2, rule 5). A keyed hash counts it without keeping it.
* **Session tokens** are not derived from it - they are random - but they are
  stored only as a hash, for the same reason.

Where the secret comes from, in order: ``PORTAL_SECRET_KEY`` (hex, at least 32
bytes) when an operator sets one, otherwise a file this server writes once under
``outputs/secrets/``, which is gitignored with the rest of ``outputs/``. Losing the
file costs every open seal and every login counter, and nothing else: drafts in
progress are prepared again and people sign in again.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

SECRET_ENV = "PORTAL_SECRET_KEY"
SECRET_FILE = Path(__file__).resolve().parents[2] / "outputs" / "secrets" / "server.key"
SECRET_BYTES = 32

_lock = threading.Lock()
_master: bytes | None = None


class SecretKeyError(RuntimeError):
    """The configured secret cannot be used."""


def _from_environment() -> bytes | None:
    """The operator's secret, or None when none is set."""
    raw = os.environ.get(SECRET_ENV, "").strip()
    if not raw:
        return None
    try:
        value = bytes.fromhex(raw)
    except ValueError as error:
        raise SecretKeyError(f"{SECRET_ENV} must be hex.") from error
    if len(value) < SECRET_BYTES:
        raise SecretKeyError(f"{SECRET_ENV} must be at least {SECRET_BYTES} bytes of hex.")
    return value


def _from_file(path: Path) -> bytes:
    """The secret this server wrote on first start, writing it now if there is none."""
    if path.exists():
        value = bytes.fromhex(path.read_text(encoding="ascii").strip())
        if len(value) >= SECRET_BYTES:
            return value
        logger.warning("The server key at %s is too short; writing a new one.", path)

    value = secrets.token_bytes(SECRET_BYTES)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Owner-only where the platform honours it. On Windows the file inherits the
    # folder's permissions, which is the user profile's.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="ascii") as handle:
        handle.write(value.hex())
    logger.info("Wrote a new server key to %s.", path)
    return value


def master_key() -> bytes:
    """The server's secret. Read once per process."""
    global _master
    with _lock:
        if _master is None:
            _master = _from_environment() or _from_file(SECRET_FILE)
        return _master


def reset_for_tests() -> None:
    """Forget the cached secret, so a test that changes the environment is seen."""
    global _master
    with _lock:
        _master = None


def derived_key(purpose: str) -> bytes:
    """A key for one purpose. A seal key cannot be used as a login key, or the reverse."""
    return hmac.new(master_key(), f"edurev/{purpose}".encode(), hashlib.sha256).digest()


def keyed_digest(purpose: str, value: str) -> str:
    """HMAC-SHA256 of ``value`` under the key for ``purpose``, as hex."""
    return hmac.new(derived_key(purpose), value.encode("utf-8"), hashlib.sha256).hexdigest()


def token_digest(token: str) -> str:
    """How a session token is stored: SHA-256, never the token itself.

    Unkeyed on purpose. A token is 256 random bits, so a table of these hashes is
    no help in guessing one, and the lookup must keep working if the server key is
    replaced.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


__all__ = [
    "SECRET_ENV",
    "SecretKeyError",
    "derived_key",
    "keyed_digest",
    "master_key",
    "reset_for_tests",
    "token_digest",
]
