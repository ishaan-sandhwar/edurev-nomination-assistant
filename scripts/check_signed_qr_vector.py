"""Prove the signed-QR check against the issuer's own signed sample, live.

Infosys Springboard's verification page ships a signed sample credential and the
public key it checks certificates against. This script downloads that page,
lifts both out of its bundle, and runs ``src/verification/signed_qr.py`` on the
sample - once as shipped, once with one date changed.

Three lines come back, and all three matter:

* whether the key the page publishes is still the key pinned in this repository
  (a mismatch means Infosys rotated it, and genuine certificates would stop checking);
* whether the sample checks - the proof that this implementation canonicalises and
  verifies exactly as the issuer's signer does;
* whether a one-date change stops it checking - the proof that it checks anything at all.

The sample carries a demonstration holder name. It is never printed and never
written to disk, so nothing about a person enters this repository.

Run: ``python scripts/check_signed_qr_vector.py`` (needs the network).
"""

from __future__ import annotations

import copy
import json
import re
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.verification.signed_qr import (  # noqa: E402
    INFOSYS_SPRINGBOARD,
    SignatureOutcome,
    check_signature,
)

PAGE_URL = "https://verify.onwingspan.com/"
TIMEOUT_SECONDS = 30
USER_AGENT = "Mozilla/5.0 (EDU Revolution nomination assistant; signed-QR compatibility check)"


def fetch(url: str) -> str:
    """One page as text."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 - fixed https address
        return response.read().decode("utf-8", errors="replace")


def object_literal_after(source: str, marker: str) -> str:
    """The balanced ``{...}`` that follows a marker, respecting quoted strings."""
    start = source.index(marker) + len(marker)
    if source[start] != "{":
        raise ValueError(f"no object literal after {marker!r}")
    depth, in_string, escaped = 0, False, False
    for position in range(start, len(source)):
        character = source[position]
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0:
                return source[start : position + 1]
    raise ValueError("unbalanced object literal")


def to_json(literal: str) -> dict:
    """A minified JavaScript object literal with bare keys, as JSON."""
    quoted = re.sub(r"(?<=[{,])\s*([A-Za-z_$][\w$]*)\s*:", r'"\1":', literal)
    return json.loads(quoted.replace("!0", "true").replace("!1", "false"))


def main() -> int:
    """Download, lift, check, report. Exit 1 if anything is not as expected."""
    page = fetch(PAGE_URL)
    bundle_name = re.search(r'src="(main\.[0-9a-f]+\.js)"', page)
    if not bundle_name:
        print("could not find the page's main bundle")
        return 1
    bundle = fetch(PAGE_URL + bundle_name.group(1))

    published = re.search(r'certificatePublicKeyBase58:"([1-9A-HJ-NP-Za-km-z]+)"', bundle)
    sample = to_json(object_literal_after(bundle, "this.hardcodedCredentials="))

    key_matches = bool(published) and published.group(1) == INFOSYS_SPRINGBOARD.public_key_base58
    as_shipped = check_signature(sample).outcome
    changed = copy.deepcopy(sample)
    changed["issuanceDate"] = "2099-01-01T00:00:00.000Z"
    after_change = check_signature(changed).outcome

    print(f"bundle: {bundle_name.group(1)}")
    print(f"published key is the pinned key: {key_matches}")
    shipped_checks = as_shipped is SignatureOutcome.CHECKS
    changed_checks = after_change is SignatureOutcome.CHECKS
    print(f"issuer's signed sample checks: {shipped_checks} ({as_shipped.value})")
    print(f"same sample, one date changed, checks: {changed_checks} ({after_change.value})")

    expected = (
        key_matches
        and as_shipped is SignatureOutcome.CHECKS
        and after_change is SignatureOutcome.DOES_NOT_CHECK
    )
    return 0 if expected else 1


if __name__ == "__main__":
    raise SystemExit(main())
