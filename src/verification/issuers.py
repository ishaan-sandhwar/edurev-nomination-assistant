"""Who can be asked about a credential, and at what address.

One entry per issuing authority. Adding an issuer is meant to be the cheapest
change in this package, for the same reason adding a certificate layout is the
cheapest change in ``src/extraction/registry.py`` - it is the change that will be
made most often once real packets start arriving.

Two fields carry the weight.

``domains`` is an allowlist, and it is what answers "what if a student supplies a
link to a site they control?". The system does not try to tell a real
verification site from a convincing copy; it reports whether the printed link is
on a domain registered to the issuer, and steers the reviewer to this file's
address when it is not. That is a check on a string, not a judgement about a
person (design rules §2, rules 2 and 8).

``endpoint_confirmed`` is the honesty valve. It is True only where the address
has been read off a real certificate or the issuer's own documentation. A False
entry is still shown to the reviewer as a place to look, but is never fetched
automatically, because a guessed URL returning 404 would look exactly like an
identifier that does not exist - and the system must not manufacture that
ambiguity (design rules §13: flag the gap rather than invent one).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlparse

from src.extraction.schema import DocumentType
from src.verification.schema import VerificationTier

# A URL scheme as RFC 3986 defines it. Used to tell "coursera.org/verify/X", which
# is a host, from "javascript:alert(1)", which is not.
SCHEME_PATTERN = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.\-]*):")


class VerifyMode(str, Enum):
    """How the issuer lets an identifier be looked up."""

    DIRECT_URL = "direct_url"  # the identifier goes into the address; the page is the record
    SEARCH_FORM = "search_form"  # the issuer publishes a form; a person types the identifier


@dataclass(frozen=True)
class Issuer:
    """One issuing authority and the address that answers about its credentials."""

    key: str
    name: str
    domains: tuple[str, ...]
    verify_url: str
    mode: VerifyMode
    endpoint_confirmed: bool = False
    aliases: tuple[str, ...] = ()
    note: str = ""

    @property
    def is_fetchable(self) -> bool:
        """True when the system may resolve this address itself.

        Both conditions are required. A search form has nothing to fetch, and an
        unconfirmed address cannot distinguish "no such record" from "wrong URL".
        """
        return self.mode is VerifyMode.DIRECT_URL and self.endpoint_confirmed

    def url_for(self, identifier: str) -> str:
        """The address a reviewer should open for this identifier."""
        if self.mode is VerifyMode.SEARCH_FORM or "{id}" not in self.verify_url:
            return self.verify_url
        return self.verify_url.replace("{id}", identifier.strip())


# --------------------------------------------------------------------------
# The registry
#
# Addresses marked endpoint_confirmed=True are printed on the credential itself
# or documented by the issuer. The rest are the issuer's published verification
# page, recorded so a reviewer has somewhere to go, and left unconfirmed until
# checked against a real document.
# --------------------------------------------------------------------------

COURSERA = Issuer(
    key="coursera",
    name="Coursera",
    domains=("coursera.org",),
    verify_url="https://www.coursera.org/verify/{id}",
    mode=VerifyMode.DIRECT_URL,
    endpoint_confirmed=True,
    note="The verification address is printed on every Coursera certificate.",
)

CREDLY = Issuer(
    key="credly",
    name="Credly",
    domains=("credly.com", "youracclaim.com"),
    verify_url="https://www.credly.com/badges/{id}",
    mode=VerifyMode.DIRECT_URL,
    endpoint_confirmed=True,
    aliases=("acclaim",),
    note=(
        "AWS, Microsoft, Cisco, IBM and Google issue their badges through Credly, "
        "so a badge identifier verifies here rather than at the vendor."
    ),
)

UDEMY = Issuer(
    key="udemy",
    name="Udemy",
    domains=("udemy.com", "ude.my"),
    verify_url="https://www.udemy.com/certificate/{id}/",
    mode=VerifyMode.DIRECT_URL,
    endpoint_confirmed=True,
)

HACKERRANK = Issuer(
    key="hackerrank",
    name="HackerRank",
    domains=("hackerrank.com",),
    verify_url="https://www.hackerrank.com/certificates/{id}",
    mode=VerifyMode.DIRECT_URL,
    endpoint_confirmed=True,
)

ACCREDIBLE = Issuer(
    key="accredible",
    name="Accredible",
    domains=("credential.net", "accredible.com"),
    verify_url="https://www.credential.net/{id}",
    mode=VerifyMode.DIRECT_URL,
    endpoint_confirmed=True,
)

DOI = Issuer(
    key="doi",
    name="Crossref",
    domains=("doi.org", "dx.doi.org", "crossref.org"),
    verify_url="https://doi.org/{id}",
    mode=VerifyMode.DIRECT_URL,
    endpoint_confirmed=True,
    aliases=("scopus", "publication", "journal"),
    note=(
        "A DOI resolves to the publisher's own record, which carries the title, "
        "authors and venue a Grade Upgradation claim rests on."
    ),
)

NPTEL = Issuer(
    key="nptel",
    name="NPTEL",
    domains=("nptel.ac.in", "onlinecourses.nptel.ac.in", "swayam.gov.in"),
    verify_url="https://nptel.ac.in/noc",
    mode=VerifyMode.SEARCH_FORM,
    endpoint_confirmed=False,
    note=(
        "NPTEL verifies against the roll number printed on the certificate. The "
        "exact address of the lookup form is not yet confirmed against a real "
        "certificate, so it is offered as a starting point rather than fetched."
    ),
)

SWAYAM = Issuer(
    key="swayam",
    name="SWAYAM",
    domains=("swayam.gov.in", "onlinecourses.swayam2.ac.in"),
    verify_url="https://swayam.gov.in",
    mode=VerifyMode.SEARCH_FORM,
    endpoint_confirmed=False,
)

AWS = Issuer(
    key="aws",
    name="Amazon Web Services",
    domains=("aws.amazon.com", "amazon.com", "credly.com"),
    verify_url="https://aws.amazon.com/verification",
    mode=VerifyMode.SEARCH_FORM,
    endpoint_confirmed=False,
    aliases=("amazon web services",),
    note=(
        "AWS verifies by validation number on a form. Where the student also has a "
        "Credly badge identifier, the Credly entry is the stronger check."
    ),
)

MICROSOFT = Issuer(
    key="microsoft",
    name="Microsoft",
    domains=("learn.microsoft.com", "microsoft.com", "credly.com"),
    verify_url="https://learn.microsoft.com/en-us/credentials/",
    mode=VerifyMode.SEARCH_FORM,
    endpoint_confirmed=False,
)

CISCO = Issuer(
    key="cisco",
    name="Cisco",
    domains=("cisco.com", "netacad.com", "credly.com"),
    verify_url="https://www.cisco.com/c/en/us/training-events/training-certifications/certifications/verify.html",
    mode=VerifyMode.SEARCH_FORM,
    endpoint_confirmed=False,
)

# --------------------------------------------------------------------------
# The providers criteria.md names but the registry did not carry.
#
# §7 lists the accepted sources of prior learning and §8 row 6 turns on a
# "proctored certification (e.g. Oracle)". Every one of those is a certificate a
# student may actually submit, and an unregistered issuer produces the weakest
# possible answer - attested-only, no address, nothing for a reviewer to open.
# Being named in the criteria and absent from this file is a contradiction, and
# closing it is one entry each.
#
# None of these carries endpoint_confirmed=True. The addresses below are the
# issuers' own published certification pages, which is where a reviewer starts;
# not one has been read off a real certificate yet. §13 says flag the gap rather
# than invent one, and False is how this file flags it - the link is shown and
# never fetched.
# --------------------------------------------------------------------------

ORACLE = Issuer(
    key="oracle",
    name="Oracle",
    domains=("oracle.com", "certview.oracle.com", "credly.com"),
    verify_url="https://certview.oracle.com",
    mode=VerifyMode.SEARCH_FORM,
    endpoint_confirmed=False,
    aliases=("oracle university", "oracle corporation", "oracle academy"),
    note=(
        "Oracle publishes results through CertView, which the holder signs into. "
        "Oracle also issues its badges through Credly, so where the student has a "
        "badge identifier the Credly entry is the stronger check - it resolves to a "
        "record a reviewer can open without an account."
    ),
)

COMPTIA = Issuer(
    key="comptia",
    name="CompTIA",
    domains=("comptia.org", "credly.com"),
    verify_url="https://www.comptia.org/certifications/verify",
    mode=VerifyMode.SEARCH_FORM,
    endpoint_confirmed=False,
    aliases=(),
    note="CompTIA also issues through Credly; a badge identifier verifies there.",
)

GOOGLE_CLOUD = Issuer(
    key="google_cloud",
    name="Google Cloud",
    domains=("cloud.google.com", "google.accredible.com", "credential.net"),
    verify_url="https://cloud.google.com/learn/certification/directory",
    mode=VerifyMode.SEARCH_FORM,
    endpoint_confirmed=False,
    aliases=("gcp", "google cloud platform"),
    note=(
        "Google Cloud issues its certificates through Accredible, so a credential.net "
        "identifier resolves at the Accredible entry rather than here."
    ),
)

EC_COUNCIL = Issuer(
    key="ec_council",
    name="EC-Council",
    domains=("eccouncil.org", "aspen.eccouncil.org"),
    verify_url="https://aspen.eccouncil.org/verify",
    mode=VerifyMode.SEARCH_FORM,
    endpoint_confirmed=False,
    aliases=("ceh", "certified ethical hacker"),
)

ISC2 = Issuer(
    key="isc2",
    name="ISC2",
    domains=("isc2.org", "credly.com"),
    verify_url="https://www.isc2.org/find-a-member",
    mode=VerifyMode.SEARCH_FORM,
    endpoint_confirmed=False,
    aliases=("isc²", "(isc)²", "cissp"),
    note="ISC2 publishes a member directory rather than a per-certificate record.",
)

SAP = Issuer(
    key="sap",
    name="SAP",
    domains=("sap.com", "credly.com"),
    verify_url="https://www.credly.com/organizations/sap/badges",
    mode=VerifyMode.SEARCH_FORM,
    endpoint_confirmed=False,
    aliases=(),
    note="SAP issues through Credly; a badge identifier verifies at the Credly entry.",
)

IP_INDIA = Issuer(
    key="ip_india",
    name="Indian Patent Office",
    domains=("ipindia.gov.in", "iprsearch.ipindia.gov.in"),
    verify_url="https://iprsearch.ipindia.gov.in/PublicSearch/",
    mode=VerifyMode.SEARCH_FORM,
    endpoint_confirmed=False,
    aliases=("patent office", "controller general of patents"),
    note="Application and grant numbers are searchable on the public register.",
)

INCOME_TAX_80G = Issuer(
    key="income_tax_80g",
    name="Income Tax Department",
    domains=("incometax.gov.in", "incometaxindia.gov.in"),
    verify_url="https://www.incometax.gov.in/iec/foportal/",
    mode=VerifyMode.SEARCH_FORM,
    endpoint_confirmed=False,
    aliases=("80g",),
    note=(
        "Checks the organisation's 80G registration, not the service certificate. "
        "criteria.md §9 also admits university-approved organisations, for which no "
        "public register exists."
    ),
)

ISSUERS: tuple[Issuer, ...] = (
    COURSERA,
    CREDLY,
    UDEMY,
    HACKERRANK,
    ACCREDIBLE,
    DOI,
    NPTEL,
    SWAYAM,
    AWS,
    MICROSOFT,
    CISCO,
    ORACLE,
    COMPTIA,
    GOOGLE_CLOUD,
    EC_COUNCIL,
    ISC2,
    SAP,
    IP_INDIA,
    INCOME_TAX_80G,
)

BY_KEY: dict[str, Issuer] = {issuer.key: issuer for issuer in ISSUERS}


# --------------------------------------------------------------------------
# What a document type falls back to when no issuer covers it
#
# design rules §10: the categories carrying the largest benefits have the
# weakest verifiability. That is a fact about the world, and the honest response
# is to say so on the badge rather than to invent a check.
# --------------------------------------------------------------------------

FALLBACK_TIER: dict[DocumentType, VerificationTier] = {
    DocumentType.MOOC_CERTIFICATE: VerificationTier.CROSS_DOCUMENT,
    DocumentType.SCORE_CARD: VerificationTier.CROSS_DOCUMENT,
    DocumentType.ADMIT_CARD: VerificationTier.CROSS_DOCUMENT,
    DocumentType.INTERNSHIP_OFFER_LETTER: VerificationTier.CROSS_DOCUMENT,
    DocumentType.INTERNSHIP_COMPLETION: VerificationTier.CROSS_DOCUMENT,
    DocumentType.BANK_STATEMENT: VerificationTier.CROSS_DOCUMENT,
    DocumentType.INCOME_TAX_RETURN: VerificationTier.CROSS_DOCUMENT,
    DocumentType.PUBLICATION: VerificationTier.CROSS_DOCUMENT,
    DocumentType.PATENT: VerificationTier.CROSS_DOCUMENT,
    DocumentType.NGO_CERTIFICATE: VerificationTier.ATTESTED_ONLY,
    DocumentType.UNDERTAKING: VerificationTier.ATTESTED_ONLY,
    DocumentType.GEOTAGGED_PHOTO: VerificationTier.ATTESTED_ONLY,
    DocumentType.UNRECOGNISED: VerificationTier.CROSS_DOCUMENT,
}

# Which issuer to try for a document type when the organisation name is missing
# or unhelpful. Only where the document type itself implies the register.
BY_DOCUMENT_TYPE: dict[DocumentType, Issuer] = {
    DocumentType.PUBLICATION: DOI,
    DocumentType.PATENT: IP_INDIA,
}


def find(organization: str | None) -> Issuer | None:
    """The issuer an organisation name refers to, or None if it is not registered.

    Matching is on containment in either direction so that "Amazon Web Services",
    "AWS Training and Certification" and "aws" all reach the same entry, which is
    the range of forms the extraction registry actually returns.
    """
    if not organization:
        return None
    needle = organization.strip().lower()
    if not needle:
        return None
    for issuer in ISSUERS:
        names = (issuer.key, issuer.name.lower(), *issuer.aliases)
        if any(name in needle or needle in name for name in names if name):
            return issuer
    return None


def for_document(organization: str | None, document_type: DocumentType) -> Issuer | None:
    """The issuer to consult for one document, by organisation then by type."""
    return find(organization) or BY_DOCUMENT_TYPE.get(document_type)


def domain_of(url: str) -> str:
    """The host of a URL, lowercased and without a leading ``www.``.

    Returns an empty string for anything that does not parse as an http address,
    which the caller reports as a malformed link rather than treating as a bare
    hostname - "nptel.ac.in.example.com" must never be read as nptel.ac.in.
    """
    candidate = url.strip()
    if not candidate:
        return ""
    scheme = SCHEME_PATTERN.match(candidate)
    if scheme is None:
        # A bare host such as "coursera.org/verify/X", which is how a verification
        # address is usually printed on a certificate.
        candidate = f"https://{candidate}"
    elif scheme.group(1).lower() not in ("http", "https"):
        # "javascript:alert(1)" must not be read as the host "javascript".
        return ""
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https"):
        return ""
    host = (parsed.hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def is_registered_domain(url: str, issuer: Issuer) -> bool:
    """True when a URL sits on one of this issuer's registered domains.

    Subdomains are accepted, siblings are not: ``verify.coursera.org`` matches
    ``coursera.org`` and ``coursera.org.example.net`` does not, because the match
    is on a dotted suffix rather than on a substring.
    """
    host = domain_of(url)
    if not host:
        return False
    return any(host == domain or host.endswith(f".{domain}") for domain in issuer.domains)


def any_registered_issuer(url: str) -> Issuer | None:
    """The issuer a URL belongs to, if any registered domain claims it."""
    return next((issuer for issuer in ISSUERS if is_registered_domain(url, issuer)), None)
