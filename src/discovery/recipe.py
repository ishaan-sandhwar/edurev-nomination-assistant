"""The recipe the agent writes: how to drive one issuer's verification portal.

Three shapes, as issuers publish them. A **url** recipe builds a per-record address
from the identifier. A **form** recipe types the identifier into the portal's
own form. A **scan** recipe shows the certificate's QR code to the portal's own
scanner through a camera - Infosys Springboard's page has no other way in. All
say where on the resulting page the answer appears.

The schema is closed and every address in it must sit on the portal's own
registrable domain (``parse_recipe``). A page can carry text addressed to whatever
reads it, and a recipe that sends the next student's identifier to someone else's
server is the one failure this schema exists to make impossible.
"""

from __future__ import annotations

import re
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from src.discovery.safety import address_problem, on_domain

IDENTIFIER_PLACEHOLDER = "{certificate_id}"
MAX_SELECTOR_CHARS = 200

# Selectors are CSS, not script. These never belong in one.
UNSAFE_SELECTOR = re.compile(r"javascript:|<|>|\{|\}|expression\(|url\(", re.IGNORECASE)


class RecipeKind(str, Enum):
    """How the portal takes an identifier."""

    URL = "url"
    FORM = "form"
    # The portal reads the certificate's QR code through a camera.
    SCAN = "scan"


class DiscoveredRecipe(BaseModel):
    """One way to ask one portal about one identifier."""

    model_config = ConfigDict(extra="forbid")

    kind: RecipeKind
    portal_url: str = Field(max_length=500)
    url_template: str = Field(default="", max_length=500)
    input_selector: str = Field(default="", max_length=MAX_SELECTOR_CHARS)
    # Some portals ask for the holder's name alongside the identifier.
    name_selector: str = Field(default="", max_length=MAX_SELECTOR_CHARS)
    # Multi-layered verification: secondary field (e.g. roll number, DOB, passing year).
    secondary_selector: str = Field(default="", max_length=MAX_SELECTOR_CHARS)
    secondary_field: str = Field(default="", max_length=40)
    # Multi-layered verification: dropdown selection (e.g. course category, year).
    dropdown_selector: str = Field(default="", max_length=MAX_SELECTOR_CHARS)
    dropdown_value: str = Field(default="", max_length=100)
    # Flagged when the portal requires account login or authentication.
    is_login_gated: bool = False
    # Pressed before the identifier box can be used: a "Verify with Certificate
    # Number" tab on a page that opens on "Verify with Email". Empty when the box
    # is there from the start.
    reveal_selector: str = Field(default="", max_length=MAX_SELECTOR_CHARS)
    # A scan method's button that opens the portal's own QR scanner ("Scan QR code").
    scan_selector: str = Field(default="", max_length=MAX_SELECTOR_CHARS)
    # Empty means pressing Enter in the identifier field.
    submit_selector: str = Field(default="", max_length=MAX_SELECTOR_CHARS)
    # Empty means reading the whole page.
    result_selector: str = Field(default="", max_length=MAX_SELECTOR_CHARS)
    rationale: str = Field(default="", max_length=400)

    @model_validator(mode="after")
    def _shape(self) -> DiscoveredRecipe:
        """Each kind carries what it needs, and no selector carries script."""
        if self.kind is RecipeKind.URL and IDENTIFIER_PLACEHOLDER not in self.url_template:
            raise ValueError(f"a url method needs {IDENTIFIER_PLACEHOLDER} in its template")
        if (
            self.kind is RecipeKind.FORM
            and not self.input_selector.strip()
            and not self.is_login_gated
        ):
            raise ValueError("a form method needs the certificate ID field's selector")
        if self.kind is RecipeKind.SCAN and not self.scan_selector.strip():
            raise ValueError("a scan method needs the button that opens the portal's scanner")
        for selector in (
            self.input_selector,
            self.name_selector,
            self.secondary_selector,
            self.dropdown_selector,
            self.reveal_selector,
            self.scan_selector,
            self.submit_selector,
            self.result_selector,
        ):
            if selector and UNSAFE_SELECTOR.search(selector):
                raise ValueError("a selector may not carry script or markup")
        return self

    def start_url(self, certificate_id: str) -> str:
        """Where a run begins for this identifier."""
        if self.kind is RecipeKind.URL:
            return self.url_template.replace(IDENTIFIER_PLACEHOLDER, certificate_id.strip())
        return self.portal_url


def parse_recipe(payload: object, portal_url: str) -> tuple[DiscoveredRecipe | None, str]:
    """A validated recipe on the portal's own domain, or None and the reason."""
    from src.discovery.safety import host_of, registrable_domain

    if not isinstance(payload, dict):
        return None, "the answer was not an object"
    try:
        recipe = DiscoveredRecipe.model_validate(payload)
    except ValidationError as error:
        first = error.errors()[0]
        return None, f"the method did not fit the schema ({first.get('msg', 'invalid')})"

    domain = registrable_domain(host_of(portal_url))
    for address in (recipe.portal_url, recipe.url_template.replace(IDENTIFIER_PLACEHOLDER, "X")):
        if not address:
            continue
        if address_problem(address, resolver=None):
            return None, "the method names an address that may not be opened"
        if not on_domain(address, domain):
            return None, "the method points off the portal's own website"
    return recipe, ""
