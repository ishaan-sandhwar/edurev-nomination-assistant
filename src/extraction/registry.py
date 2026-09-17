"""Known certificate layouts, read by pattern instead of by model.

NPTEL, Coursera, AWS and the other large providers issue certificates from a fixed
template. Once a layout is described here, every certificate of that kind is read
for nothing - no tokens, no latency, no model to be wrong.

This is the third caching level in design rules §6, and it gives the system a
property worth reporting: **cost per document falls as usage grows**. The first
NPTEL certificate might need a model. The thousandth does not.

Adding a provider means adding one ``Layout`` below. That is deliberately the
cheapest change in the codebase, because it is the change that will be made most
often once real documents start arriving.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from src.extraction.schema import DocumentType, in_months

# A field is only accepted from a pattern when the pattern is specific enough that
# a false match is unlikely; these read as high confidence because the layout was
# identified first, and the layout fingerprint is what makes the match trustworthy.
REGISTRY_CONFIDENCE = 0.97


@dataclass(frozen=True)
class Layout:
    """One provider's certificate template.

    ``fingerprints`` identify the layout. All of them must appear, which is what
    keeps a Coursera certificate from being read with NPTEL's patterns.
    ``patterns`` map a schema field to a regex whose first group is the value.
    """

    name: str
    document_type: DocumentType
    fingerprints: tuple[str, ...]
    patterns: dict[str, str] = field(default_factory=dict)
    constants: dict[str, str] = field(default_factory=dict)

    def matches(self, text: str) -> bool:
        """True when every fingerprint for this layout appears in the text."""
        lowered = text.lower()
        return all(mark.lower() in lowered for mark in self.fingerprints)

    def read(self, text: str) -> dict[str, tuple[str, float, str]]:
        """Pull the schema fields this layout knows how to find."""
        found: dict[str, tuple[str, float, str]] = {}

        for name, value in self.constants.items():
            found[name] = (value, REGISTRY_CONFIDENCE, f"{self.name} layout")

        for name, pattern in self.patterns.items():
            match = re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
            if not match:
                continue
            # The first group that captured anything. A pattern with alternatives -
            # a labelled identifier or a bare one - leaves every branch it did not
            # take as None, and reading group(1) unconditionally would drop the
            # value whenever the second branch matched.
            captured = next((group for group in match.groups() if group), None)
            value = (captured if match.groups() else match.group(0)) or ""
            value = value.strip()
            if value:
                found[name] = (value, REGISTRY_CONFIDENCE, f"{self.name} layout")

        return in_months(found)


# --------------------------------------------------------------------------
# Layouts
#
# Patterns are written against the text layer of the provider's own PDF, so they
# are tied to wording rather than to position on the page. Wording changes far
# less often than layout does.
# --------------------------------------------------------------------------

NPTEL_CERTIFICATE = Layout(
    name="NPTEL certificate",
    document_type=DocumentType.MOOC_CERTIFICATE,
    fingerprints=("nptel",),
    constants={
        "organization": "NPTEL",
        "organization_tier": "national_programme",
        "document_type": DocumentType.MOOC_CERTIFICATE.value,
    },
    patterns={
        # The roll number is the verification handle on an NPTEL certificate.
        "verification_id": r"\b(NPTEL\d{2}[A-Z]{2}\d{2}[A-Z]\d{6,})\b",
        "role": r"(?:certificate of completion|has successfully completed)[\s:]*\n?\s*(.{5,90})",
        "duration_months": r"\b(\d{1,2}\s*weeks?)\b",
        "issuing_authority": r"\b(Indian Institute of Technology[ ,\w]*)",
    },
)

COURSERA_CERTIFICATE = Layout(
    name="Coursera certificate",
    document_type=DocumentType.MOOC_CERTIFICATE,
    fingerprints=("coursera",),
    constants={
        "organization": "Coursera",
        "document_type": DocumentType.MOOC_CERTIFICATE.value,
    },
    patterns={
        "verification_id": r"coursera\.org/verify/([A-Z0-9]{8,})",
        "role": r"has successfully completed[\s\S]{0,40}?\n\s*(.{5,90})",
        "issuing_authority": (
            r"\n\s*(?:offered by|an online non-credit course authorized by)\s+(.{3,70})"
        ),
    },
)

AWS_CERTIFICATE = Layout(
    name="AWS certification",
    document_type=DocumentType.MOOC_CERTIFICATE,
    fingerprints=("amazon web services",),
    constants={
        "organization": "Amazon Web Services",
        "organization_tier": "industry_certification",
        "document_type": DocumentType.MOOC_CERTIFICATE.value,
    },
    patterns={
        "verification_id": r"validation number[:\s]*([A-Za-z0-9]{8,})",
        "role": r"\b(AWS Certified [A-Za-z \-]+)",
        "end_date": r"(?:issued|date of issue)[:\s]*(\d{1,2}[ /\-][A-Za-z0-9]{2,9}[ /\-]\d{4})",
    },
)

SWAYAM_CERTIFICATE = Layout(
    name="SWAYAM certificate",
    document_type=DocumentType.MOOC_CERTIFICATE,
    fingerprints=("swayam",),
    constants={
        "organization": "SWAYAM",
        "organization_tier": "national_programme",
        "document_type": DocumentType.MOOC_CERTIFICATE.value,
    },
    patterns={
        "verification_id": r"\b([A-Z]{2,6}\d{2}[A-Z]{2}\d{2}[A-Z]?\d{4,})\b",
        "role": r"(?:successfully completed|course name)[\s:]*\n?\s*(.{5,90})",
        "duration_months": r"\b(\d{1,2}\s*weeks?)\b",
    },
)

MICROSOFT_CERTIFICATE = Layout(
    name="Microsoft certification",
    document_type=DocumentType.MOOC_CERTIFICATE,
    fingerprints=("microsoft",),
    constants={
        "organization": "Microsoft",
        "organization_tier": "industry_certification",
        "document_type": DocumentType.MOOC_CERTIFICATE.value,
    },
    patterns={
        "verification_id": r"certification number[:\s]*([A-Za-z0-9\-]{6,})",
        "role": r"\b(Microsoft Certified[:\s][A-Za-z \-]+)",
    },
)

CISCO_CERTIFICATE = Layout(
    name="Cisco certificate",
    document_type=DocumentType.MOOC_CERTIFICATE,
    fingerprints=("cisco",),
    constants={
        "organization": "Cisco",
        "organization_tier": "industry_certification",
        "document_type": DocumentType.MOOC_CERTIFICATE.value,
    },
    patterns={
        "role": r"\b((?:CCNA|CCNP|Introduction to|Networking)[A-Za-z \-]*)",
        "issuing_authority": r"\b(Cisco Networking Academy)",
    },
)

ORACLE_CERTIFICATE = Layout(
    name="Oracle certification",
    document_type=DocumentType.MOOC_CERTIFICATE,
    fingerprints=("oracle",),
    constants={
        "organization": "Oracle",
        "organization_tier": "industry_certification",
        "document_type": DocumentType.MOOC_CERTIFICATE.value,
    },
    patterns={
        # The track, which is what the manual's §8 row 6 turns on: "Proctored
        # certification (e.g. Oracle)". Written to span the words between "Oracle"
        # and the grade, because the real title is
        # "Oracle Data Platform 2025 Certified Foundations Associate" rather than
        # the "Oracle Certified ..." the first version of this pattern assumed.
        "role": r"\b(Oracle[A-Za-z0-9 ]{0,40}?Certified[A-Za-z0-9 ]{0,40})",
        # Two shapes, in order.
        #
        # A labelled identifier, which is how Credly-issued badges and older
        # eDelivery PDFs print it. Then the bare number, which is how the current
        # Oracle certificate prints it: alone on its own line with nothing naming
        # it - "323475231OCI25DCFA". Requiring a label meant the identifier on a
        # real certificate was never found, so no verification link was offered
        # for it at all.
        #
        # The bare form is anchored tightly enough not to swallow a date or a
        # course code: a run of digits, then letters, then digits, then letters,
        # with no separators.
        "verification_id": (
            r"(?:credential(?:\s+id)?|badge(?:\s+id)?|certificate\s+number|"
            r"validation\s+number)[:\s#]*([A-Za-z0-9\-]{6,})"
            r"|^\s*(\d{6,12}[A-Z]{2,5}\d{2}[A-Z]{2,8})\s*$"
        ),
        # The holder's name, which an Oracle certificate prints alone on the first
        # line with nothing labelling it - no "awarded to", no "this is to
        # certify". The generic patterns all key off such a phrase and therefore
        # read nothing here, which is why this is layout knowledge rather than
        # another entry in GENERIC_PATTERNS: a name alone on the first line is
        # also what an offer letter's letterhead looks like, and reading
        # "REDACTED SOFTWARE PRIVATE LIMITED" as a person would be worse than
        # reading no name at all.
        #
        # Anchored at both ends of that line, so the certificate title cannot
        # match it: "Oracle Data Platform 2025 Certified Foundations Associate"
        # carries digits, which the name body excludes, and the trailing anchor
        # then fails. The lookahead covers a future title that happens to carry
        # no digits.
        "holder_name": (
            r"\A\s*(?!oracle\b)"
            r"((?-i:[A-Z])[A-Za-z.'\-]{0,20}(?:\s+(?-i:[A-Z])[A-Za-z.'\-]{0,20}){0,4})\s*$"
        ),
        "issuing_authority": r"\b(Oracle (?:University|Corporation))",
    },
)

COMPTIA_CERTIFICATE = Layout(
    name="CompTIA certification",
    document_type=DocumentType.MOOC_CERTIFICATE,
    fingerprints=("comptia",),
    constants={
        "organization": "CompTIA",
        "organization_tier": "industry_certification",
        "document_type": DocumentType.MOOC_CERTIFICATE.value,
    },
    patterns={
        "role": r"\b(CompTIA\s+[A-Za-z0-9+ \-]{2,40})",
        "verification_id": (
            r"(?:verification|candidate|certification)\s*(?:code|id)[:\s#]*"
            r"([A-Za-z0-9\-]{6,})"
        ),
    },
)

GOOGLE_CLOUD_CERTIFICATE = Layout(
    name="Google Cloud certification",
    document_type=DocumentType.MOOC_CERTIFICATE,
    # Two marks, because "google" alone matches a Coursera certificate that merely
    # mentions Google as the course author.
    fingerprints=("google cloud", "certified"),
    constants={
        "organization": "Google Cloud",
        "organization_tier": "industry_certification",
        "document_type": DocumentType.MOOC_CERTIFICATE.value,
    },
    patterns={
        "role": (
            r"\b((?:Associate|Professional)\s+[A-Za-z ]{4,44}?\s+Engineer"
            r"|Cloud Digital Leader)"
        ),
        "verification_id": r"(?:verification|credential)\s*(?:id|code)[:\s#]*([A-Za-z0-9\-]{6,})",
    },
)

# Order matters only where fingerprints could both match; the more specific
# provider is listed first so it wins.
LAYOUTS: tuple[Layout, ...] = (
    NPTEL_CERTIFICATE,
    SWAYAM_CERTIFICATE,
    COURSERA_CERTIFICATE,
    AWS_CERTIFICATE,
    MICROSOFT_CERTIFICATE,
    CISCO_CERTIFICATE,
    ORACLE_CERTIFICATE,
    COMPTIA_CERTIFICATE,
    GOOGLE_CLOUD_CERTIFICATE,
)


def identify(text: str) -> Layout | None:
    """Find the layout this document was issued from, if it is a known one."""
    return next((layout for layout in LAYOUTS if layout.matches(text)), None)


def read_known_layout(text: str) -> tuple[Layout, dict[str, tuple[str, float, str]]] | None:
    """Read a document from a known layout, or return None if the layout is unknown.

    Returning None is the signal for the pipeline to fall through to the next,
    more expensive route.
    """
    layout = identify(text)
    if layout is None:
        return None
    found = layout.read(text)
    if not found:
        return None
    return layout, found


def registry_coverage() -> str:
    """What the registry currently covers. Reported alongside the cost table."""
    return (
        f"{len(LAYOUTS)} provider layouts read by pattern: "
        + ", ".join(layout.name for layout in LAYOUTS)
        + ". A document matching one of these costs nothing to read."
    )
