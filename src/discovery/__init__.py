"""Finding out how an unknown issuer verifies its certificates, then asking a person.

The verification registry knows nineteen issuers by hand. A certificate from any
other issuer reaches a reviewer with nothing to click. This package is the agent
that closes that gap: a LangGraph ``StateGraph`` that finds the issuer's
verification portal, reads the page, writes a recipe for driving it, tests the
recipe, and saves it.

It is built around the way that loop fails, because the obvious version of it
confirms forged certificates.

**A name on the page proves nothing on its own.** Many portals repeat what was
typed - "no record found for Asha Verma" carries the name. A loop that tests a
recipe with the certificate under review and saves it when the name appears will
confirm any certificate on such a portal, and then keep confirming every later one
from that issuer. So every recipe is first run with an identifier shaped like the
real one that cannot exist. If the holder's name shows up for that, the page
repeats its input, and the recipe is never trusted (``sandbox.py``).

**What the agent finds is a candidate, never a verifier.** A recipe the agent
wrote and tested is saved for the Internal Team to approve. Only an approved
recipe is ever used to confirm a certificate, so no machine-written instruction
becomes trusted by its own say-so (design rules §2, rule 6).

**No student's data goes to a site nobody vetted.** Search results include
look-alike and aggregator sites, and a QR code on a document is whatever its
author printed. Addresses are screened before anything is fetched - https only,
no private or loopback hosts - every request off the portal's own domain is
blocked, and the run with the real identifier happens only where the portal came
from the document itself or sits on a domain that carries the issuer's name.

**The page is data, never instruction.** A portal's HTML goes to a model, and
text on a web page can address that model. The HTML is stripped to its form
structure first, instruction-shaped text is flagged, and a recipe pointing
anywhere but the portal's own domain is refused whatever the model said.

The model is whichever provider the environment configures
(``src/extraction/providers.py``); with none, a transparent rule-based reader of
the form writes the recipe instead.
"""

from src.discovery.graph import build_graph, discover

__all__ = ["build_graph", "discover"]
