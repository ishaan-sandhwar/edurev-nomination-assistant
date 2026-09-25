"""Who is calling, decided at the API layer.

design rules §5 asks for authorization enforced at the API layer, not only in the
UI, and that is the whole point of this module: a screen that declines to draw a
button is a courtesy, while a route that refuses the request is a control. Every
workflow route depends on one of these, so there is no path into the store that
skips the check.

What this is not: authentication against any institutional system. The system
never logs into UMS (design rules §2, rules 4 and 5). A session is opened by
POST /api/login with a password chosen for this portal (src/workflow/accounts.py),
and says which role is acting inside this portal and nothing else. It grants no
authority beyond the drafts this system itself prepared.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status

from src.api.hardening import client_address
from src.workflow import security_log
from src.workflow.models import ROLE_LABELS, Role
from src.workflow.store import SIGNED_IN_ELSEWHERE, Session, get_store

TOKEN_HEADER = "X-Session-Token"

SESSION_NOT_OPEN = "This session is not open. Sign in again."
# What the window a newer sign-in replaced is told. It names what happened, so that
# somebody who did not sign in elsewhere knows to tell the Internal Team.
ENDED_BY_NEWER_SIGN_IN = (
    "You signed in somewhere else, so this window was signed out. Not you? Ask the "
    "Internal Team to reset your password."
)


def current_session(
    request: Request,
    x_session_token: Annotated[str | None, Header(alias=TOKEN_HEADER)] = None,
) -> Session:
    """The session behind the request, or 401.

    The message names the header rather than saying "unauthorized", because the
    most common cause is a browser that has not opened a session yet. A token that
    resolves to nothing is written to the security log - a tab whose session
    expired sends one or two, a script guessing tokens sends thousands.
    """
    if not x_session_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"No session. Sign in at POST /api/login and send {TOKEN_HEADER}.",
        )

    store = get_store()
    session = store.resolve_session(x_session_token)
    if session is None:
        if store.session_end_reason(x_session_token) == SIGNED_IN_ELSEWHERE:
            # Not a guess and not an expiry: the same account signed in again, which
            # is what was meant to happen, so it is not a security event.
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail=ENDED_BY_NEWER_SIGN_IN
            )
        security_log.record(
            "session_refused",
            severity=security_log.INFO,
            client=client_address(request.scope),
            detail=f"an expired or invalid sign-in, on {request.url.path}",
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=SESSION_NOT_OPEN)
    return session


CurrentSession = Annotated[Session, Depends(current_session)]


def require(*roles: Role):
    """A dependency admitting only these roles.

    Used as ``session: Annotated[Session, Depends(require(Role.COMMITTEE))]``. The
    403 names who may act instead, because "forbidden" alone tells a reviewer
    nothing about whether they opened the wrong portal.
    """
    permitted = frozenset(roles)

    def guard(request: Request, session: CurrentSession) -> Session:
        """Refuse a session whose role is not in the permitted set."""
        if session.role not in permitted:
            # A student's session asking for a reviewer's route is either a stale
            # tab or somebody trying the door; either way the Internal Team sees it.
            security_log.record(
                "role_refused",
                client=client_address(request.scope),
                subject=f"{session.role.value}:{session.subject_id}",
                detail=f"{session.role.value} asked for {request.method} {request.url.path}",
            )
            who = " or ".join(sorted(ROLE_LABELS[item] for item in permitted))
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"This is available to the {who}, and you are signed in as "
                f"{ROLE_LABELS[session.role]}.",
            )
        return session

    return guard


StudentSession = Annotated[Session, Depends(require(Role.STUDENT))]
ReviewerSession = Annotated[Session, Depends(require(Role.COMMITTEE, Role.INCHARGE))]

# The three roles that take part in the nomination workflow at all. Used on routes
# open to more than one of them, so a role that is merely signed in - the internal
# team maintaining the benefit catalogue, say - is refused by the route rather than
# relying on a store query to return nothing for it.
WorkflowSession = Annotated[Session, Depends(require(Role.STUDENT, Role.COMMITTEE, Role.INCHARGE))]
