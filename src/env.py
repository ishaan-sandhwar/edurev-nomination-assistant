"""Read the .env file into the process environment.

Every key the system might use - a vision provider's, the agent's model name, the
cache directory - is read from ``os.environ`` at the point of use. Without this,
a key written into ``.env`` is a key the process never sees, and the README's
"copy .env.example to .env" step would silently do nothing.

Called from the entry points rather than on import, so that importing ``src`` in
a test never picks up a developer's real keys and quietly changes what the test
is measuring.
"""

from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"

_loaded = False


def load() -> None:
    """Read .env into the environment, once. A variable already set wins.

    Shell precedence is deliberate: ``VISION_PROVIDER=gemini python demo.py``
    must override whatever the file says, so a one-off run needs no edit.
    """
    global _loaded
    if _loaded:
        return
    _loaded = True

    if not ENV_FILE.exists():
        return

    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - declared dependency
        logger.warning("python-dotenv is not installed, so %s was not read.", ENV_FILE.name)
        return

    load_dotenv(ENV_FILE, override=False)
