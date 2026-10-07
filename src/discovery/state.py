"""What the discovery graph carries from one node to the next."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class DiscoveryState(TypedDict, total=False):
    """The graph state. Nodes return only the keys they change.

    ``notes`` accumulates across nodes; every other key is replaced. Nothing here
    is written to the store as-is: the holder's name and the certificate
    identifier are inputs to the run and never leave it (``store.py``).
    """

    # Inputs
    issuer_name: str
    certificate_id: str
    candidate_name: str
    qr_url: str | None
    # A verification address printed on the certificate as text ("Verify at
    # https://www.pickl.ai/verify-certificate"), when there is no QR code.
    printed_url: str | None
    # The certificate's QR code as read, for a portal that checks it through its own
    # scanner. An input to the run only: never stored.
    qr_payload: bytes | None

    # Where the portal came from: "qr" or "printed" when the document itself named
    # it, "search" when the agent found it. Decides whether the real identifier may
    # be sent at all.
    source: str
    portal_url: str | None
    search_results: list[dict[str, Any]]

    dom_snapshot: str | None
    dom_sha256: str
    injection_suspected: bool
    # The control the page needed pressing before its identifier box appeared - a
    # "Verify with Certificate Number" tab beside "Verify with Email".
    reveal_selector: str

    synthesized_recipe: dict[str, Any] | None
    synthesizer: str

    control_result: dict[str, Any] | None
    positive_result: dict[str, Any] | None
    sandbox_success: bool

    portal_screenshot: bytes | None
    result_screenshot: bytes | None
    # Whether the holder's name is outlined on the result picture.
    result_marked: bool
    # True when the portal could not be loaded at all - a network fault, not a
    # finding, so the run is not recorded as an attempt.
    unreachable: bool
    is_login_gated: bool

    status: str
    recipe_id: str | None
    notes: Annotated[list[str], operator.add]
