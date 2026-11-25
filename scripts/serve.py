"""Start the portal the way it should face people who are trying to break it.

    npm --prefix frontend run build     # once, after any frontend change
    python scripts/serve.py             # http on port 8000, every interface
    python scripts/serve.py --tls       # https on port 8443 (scripts/make_tls_cert.py first)
    python scripts/serve.py --tls --red-team   # and no published demo account signs in

What it does differently from ``uvicorn src.api.main:app --reload``:

* **One origin.** The built frontend and the API come from the same port, so the
  browser makes no cross-origin request at all and the page's Content Security
  Policy applies (src/api/hardening.py). The Vite dev server is for development;
  it is not something to put on a network full of people probing it.
* **No reload, no banner.** A file written under ``src/`` does not restart the
  server, and responses carry no ``Server: uvicorn`` header naming what to attack.
* **Refuses an unsafe environment.** It will not start with the developer door
  open (``PORTAL_OPEN_SIGN_IN``), and says so loudly when the published demo
  accounts, the API explorer or the rate limits are switched to their open setting.
* **Bounded connections.** Idle keep-alive sockets close after five seconds and the
  number of open connections is capped, so a slow-loris client cannot hold them all.
  The cap is 1024: at 256, five hundred students sending at the same moment were
  all refused within a second (25 October 2026), while at 1024 the same crowd was
  served in under three minutes - the work itself queues inside the server.
* **https on request**, with the certificate from ``scripts/make_tls_cert.py``.

Behind a tunnel or a reverse proxy on this machine, pass ``--forwarded-header``
(for Cloudflare, ``cf-connecting-ip``) and ``--allowed-host`` with the public
name, so limits count the real client and the host check admits the tunnel.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

TLS_DIR = PROJECT_ROOT / "outputs" / "secrets" / "tls"
DIST = PROJECT_ROOT / "frontend" / "dist" / "index.html"
TRUTHY = {"1", "true", "yes", "on"}
# Open connections at once before uvicorn answers 503 (see "Bounded connections").
MAX_CONNECTIONS = 1024


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """The command line."""
    parser = argparse.ArgumentParser(description="Serve the portal, hardened.")
    parser.add_argument("--host", default="0.0.0.0", help="interface to listen on")
    parser.add_argument("--port", type=int, default=None, help="8000, or 8443 with --tls")
    parser.add_argument("--tls", action="store_true", help="serve https")
    parser.add_argument("--cert", default=str(TLS_DIR / "cert.pem"))
    parser.add_argument("--key", default=str(TLS_DIR / "key.pem"))
    parser.add_argument("--max-connections", type=int, default=MAX_CONNECTIONS)
    parser.add_argument(
        "--forwarded-header", default="",
        help="a header naming the client, trusted only from this machine (e.g. cf-connecting-ip)",
    )
    parser.add_argument(
        "--allowed-host", action="append", default=[],
        help="a public host name this server answers to (a tunnel's name)",
    )
    parser.add_argument(
        "--api-only", action="store_true", help="start even with no built frontend"
    )
    parser.add_argument(
        "--red-team",
        action="store_true",
        help="published demo accounts off for this run, whatever .env says",
    )
    return parser.parse_args(argv)


def configure(args: argparse.Namespace) -> None:
    """Put what the command line says into the environment the app reads."""
    if args.forwarded_header:
        os.environ["PORTAL_FORWARDED_HEADER"] = args.forwarded_header
    if args.allowed_host:
        existing = os.environ.get("PORTAL_ALLOWED_HOSTS", "")
        os.environ["PORTAL_ALLOWED_HOSTS"] = ",".join(
            item for item in [existing, *args.allowed_host] if item
        )
    if args.red_team:
        # With demo accounts on, the sign-in page lists every published demo desk
        # with its code, the Internal Team's included. On a day people are trying
        # to break in, only issued codes sign in (scripts/issue_access_code.py).
        # Set after .env is read, so the file keeps its everyday setting.
        os.environ["PORTAL_DEMO_ACCOUNTS"] = "0"


def _on(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in TRUTHY


def demo_codes_open_here() -> list[str]:
    """Login IDs of demo accounts that anyone who has read the README could take here.

    A demo account still holding its published setup code lets whoever types that
    code choose the password - and with the Internal Team's, reset every other
    account. Only the desks the demo setting lets sign in count.
    """
    from src.workflow.accounts import AccountDirectory, demo_allows
    from src.workflow.store import DEFAULT_DB, Store

    store = Store(os.environ.get("NOMINATION_DB") or PROJECT_ROOT / DEFAULT_DB)
    try:
        directory = AccountDirectory(store)
        return [
            account.login_id
            for account in directory.open_demo_codes()
            if demo_allows(account.role)
        ]
    finally:
        store.close()


def preflight(args: argparse.Namespace) -> list[str]:
    """Reasons not to start. Warnings are printed; these stop it."""
    from src.workflow.accounts import DEMO_ALL, DEMO_OFF, DEMO_STUDENTS, demo_mode

    problems: list[str] = []
    if _on("PORTAL_OPEN_SIGN_IN"):
        problems.append(
            "PORTAL_OPEN_SIGN_IN is set: anyone could open a session as any desk with no "
            "code. Unset it - it exists for the test suite."
        )
    if not DIST.exists() and not args.api_only:
        problems.append(
            f"No built frontend at {DIST}. Run `npm --prefix frontend run build`, or pass "
            "--api-only."
        )
    if args.tls and not (Path(args.cert).exists() and Path(args.key).exists()):
        problems.append(
            f"No certificate at {args.cert}. Run `python scripts/make_tls_cert.py` first."
        )

    mode = demo_mode()
    if args.red_team:
        print("Red team: published demo accounts are off. Only issued codes sign in.")
    elif mode == DEMO_ALL:
        print(
            "WARNING: PORTAL_DEMO_ACCOUNTS is on for every desk. The Internal Team and "
            "Committee demo codes are published in the README - anyone can sign in as "
            "them. Use PORTAL_DEMO_ACCOUNTS=students, or issue real codes with "
            "scripts/issue_access_code.py.",
            file=sys.stderr,
        )
    elif mode == DEMO_STUDENTS:
        print("Demo accounts: student desks only. Staff need issued codes.")
    # A tunnel's name in the allowed hosts means people beyond this machine reach the
    # portal. Every demo desk nobody has opened yet is then anyone's to take: on a
    # copy of the hub's set-up, the README's codes opened 20 of 22 desks (security
    # review, 25 November 2026).
    if os.environ.get("PORTAL_ALLOWED_HOSTS", "").strip() and mode != DEMO_OFF:
        takeable = demo_codes_open_here()
        if takeable:
            named = ", ".join(takeable[:6]) + (
                f" and {len(takeable) - 6} more" if len(takeable) > 6 else ""
            )
            problems.append(
                f"{len(takeable)} demo account(s) still hold the setup code published in "
                f"the README ({named}), and the allowed hosts put this server where anyone "
                "can reach it: whoever has read the README could choose the password and "
                "take the desk. Close them with `python scripts/issue_access_code.py "
                "close-demo` - accounts already in use keep working - or start with "
                "--red-team."
            )
    if _on("PORTAL_API_DOCS"):
        print("WARNING: PORTAL_API_DOCS is on: /docs publishes every route.", file=sys.stderr)
    if os.environ.get("PORTAL_RATE_LIMIT", "").strip().lower() in {"0", "false", "no", "off"}:
        print("WARNING: PORTAL_RATE_LIMIT is off.", file=sys.stderr)
    if not args.tls:
        print(
            "Note: plain http. On a shared network, codes and tokens can be read in "
            "transit; use --tls."
        )
    return problems


def main(argv: list[str] | None = None) -> int:
    """Check the environment, then run uvicorn with the hardened settings."""
    from src.env import load as load_env

    load_env()
    args = parse_args(argv)
    configure(args)

    problems = preflight(args)
    if problems:
        for problem in problems:
            print(f"Not starting: {problem}", file=sys.stderr)
        return 2

    import uvicorn

    os.chdir(PROJECT_ROOT)
    port = args.port or (8443 if args.tls else 8000)
    uvicorn.run(
        "src.api.main:app",
        host=args.host,
        port=port,
        server_header=False,
        # The forwarded header is read by src/api/hardening.py, and only from this
        # machine; uvicorn's own rewriting of the client address stays off.
        proxy_headers=False,
        timeout_keep_alive=5,
        limit_concurrency=args.max_connections,
        ssl_certfile=args.cert if args.tls else None,
        ssl_keyfile=args.key if args.tls else None,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
