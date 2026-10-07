"""Writing a recipe from a portal page, by rule.

The rule-based reader needs no model, no API key and no network. It finds the form
field whose name, id, placeholder or label says it takes a certificate identifier,
and the button that submits it. It handles the ordinary portal - one form, one
box, one button - and declines everything else rather than guessing, which leaves
those to a person.

Pages built in a JavaScript framework often have no ``<form>``, no ``id`` and no
``name`` on their boxes, and open on another tab: Pickl.ai's page starts on "Verify
with Email" and shows its certificate number box only after "Verify with
Certificate Number" is pressed (7 October 2026). So a box is also found by its
placeholder, a button by its own words, the tab that reveals the box by its words
(``REVEAL_WORDS``, pressed by the browser before the page is read), and the submit
button is the first one after the box rather than the first on the page - which
there was the "Verify with Email" tab.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol

from src.discovery.recipe import DiscoveredRecipe, RecipeKind

ID_HINTS = (
    "certificate",
    "certification",
    "credential",
    "cert",
    "verification",
    "verify",
    "serial",
    "licence",
    "license",
    "registration",
    "enrolment",
    "enrollment",
)
SHORT_ID_HINTS = ("id", "no", "number", "code", "roll")
NAME_HINTS = ("name", "holder", "candidate", "student", "learner", "recipient")
SUBMIT_HINTS = ("verify", "validate", "search", "submit", "check", "find", "view")
TEXT_INPUT_TYPES = ("", "text", "search", "number", "tel")
CSS_IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
# Words a selector may quote: a placeholder or a button's label, as plain text.
QUOTABLE = re.compile(r"^[A-Za-z0-9 .,:'()&/\-]{1,60}$")
# A control that switches the page to the certificate number box: "Verify with
# Certificate Number", "Certificate ID", "Verify using credential ID".
REVEAL_WORDS = re.compile(
    r"\b(?:certificate|credential|verification|serial)\W+(?:\w+\W+)?(?:number|id|no|code)\b",
    re.IGNORECASE,
)
# A control that switches to some other way in, never the one that submits.
OTHER_WAY_IN = re.compile(r"\bwith\s+(?:e-?mail|mobile|phone|name)\b", re.IGNORECASE)
# A control that opens the page's own QR scanner: "Scan QR code", "Scan certificate".
SCAN_WORDS = re.compile(
    r"\bscan\b(?:\W+\w+){0,2}?\W+(?:qr|code|certificate|credential)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class SynthesisResult:
    """A recipe, or the reason there is none, and who wrote it."""

    recipe: DiscoveredRecipe | None
    synthesizer: str
    problem: str = ""


class RecipeSynthesizer(Protocol):
    """Anything that writes a recipe from a portal page."""

    async def synthesize(
        self, *, issuer_name: str, portal_url: str, dom: str, reveal_selector: str = ""
    ) -> SynthesisResult: ...


# --------------------------------------------------------------------- rules


def _tokens(*values: object) -> list[str]:
    """Lowercased word tokens across attribute values."""
    joined = " ".join(str(value) for value in values if value)
    return re.findall(r"[a-z0-9]+", joined.lower())


def _hits(tokens: list[str], long_hints: tuple[str, ...], short_hints: tuple[str, ...] = ()) -> int:
    """How many tokens a hint list matches: long hints by prefix, short ones exactly."""
    return sum(
        1
        for token in tokens
        if any(token.startswith(hint) for hint in long_hints) or token in short_hints
    )


def _selector(element: Any) -> str:
    """A stable selector for one element, or empty when none is safe.

    By id or name first. A box with neither is found by its placeholder or its
    label for assistive technology, and a button by its own words, exactly
    (Playwright's ``:has-text``, which also finds words a button keeps in a child
    element - Infosys's "Scan QR code" sits in a <span>). Only plain words are ever
    quoted into one.
    """
    element_id = element.get("id") or ""
    if CSS_IDENTIFIER.match(element_id):
        return f"#{element_id}"
    name = element.get("name") or ""
    if name and re.match(r"^[\w.\-\[\]]+$", name):
        return f'{element.name}[name="{name}"]'
    for attribute in ("placeholder", "aria-label"):
        value = " ".join(str(element.get(attribute) or "").split())
        if value and QUOTABLE.match(value):
            return f'{element.name}[{attribute}="{value}"]'
    role = element.get("role")
    if element.name in ("button", "a") or role in ("tab", "button"):
        words = " ".join(element.get_text(" ").split())
        if words and QUOTABLE.match(words):
            tag = element.name if element.name in ("button", "a") else f'[role="{role}"]'
            return f'{tag}:has-text("{words}")'
    return ""


def _is_submit(candidate: Any, reveal_selector: str) -> bool:
    """Whether a control submits the identifier, rather than switching the page about."""
    kind = (candidate.get("type") or "").lower()
    if candidate.name == "input" and kind != "submit":
        return False
    words = " ".join(candidate.get_text(" ").split()) or str(candidate.get("value") or "")
    if reveal_selector and reveal_selector == _selector(candidate):
        return False
    if REVEAL_WORDS.search(words) or OTHER_WAY_IN.search(words):
        return False
    return kind == "submit" or bool(_hits(_tokens(words, candidate.get("id")), SUBMIT_HINTS))


def scan_control(soup: Any) -> str:
    """The selector of the control that opens a page's own QR scanner, or ""."""
    for element in soup.find_all(["button", "a", "div", "span"]):
        if element.name in ("div", "span") and element.get("role") != "button":
            continue
        words = " ".join(element.get_text(" ").split())
        if SCAN_WORDS.search(words):
            selector = _selector(element)
            if selector:
                return selector
    return ""


def has_scan_control(dom: str) -> bool:
    """Whether the page verifies by reading a QR code through its own scanner."""
    from bs4 import BeautifulSoup

    return bool(scan_control(BeautifulSoup(dom, "html.parser")))


def has_identifier_field(dom: str) -> bool:
    """Whether the page already shows a box for a certificate identifier."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(dom, "html.parser")
    labels = {
        label.get("for"): label.get_text(" ")
        for label in soup.find_all("label")
        if label.get("for")
    }
    for element in soup.find_all(["input", "textarea"]):
        if element.name == "input" and (element.get("type") or "").lower() not in TEXT_INPUT_TYPES:
            continue
        tokens = _tokens(
            element.get("id"),
            element.get("name"),
            element.get("placeholder"),
            element.get("aria-label"),
            labels.get(element.get("id")),
        )
        # The same reading ``rule_recipe`` makes: a box for a name or a date of birth
        # is not the identifier's, and a short label - Saylor Academy's box is just
        # "Code" - counts as one.
        if _hits(tokens, ID_HINTS):
            return True
        if _hits(tokens, NAME_HINTS) or _hits(tokens, SECONDARY_HINTS):
            continue
        if _hits(tokens, (), SHORT_ID_HINTS):
            return True
    return False


SECONDARY_HINTS = (
    "roll",
    "dob",
    "birth",
    "year",
    "session",
    "reg",
    "registration",
    "email",
)


def rule_recipe(dom: str, portal_url: str, reveal_selector: str = "") -> DiscoveredRecipe | None:
    """The portal's identifier form read by rule, or None when it is not the ordinary shape."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(dom, "html.parser")
    # Check for login gate first
    if soup.find("input", type="password"):
        return DiscoveredRecipe(
            kind=RecipeKind.FORM,
            portal_url=portal_url,
            is_login_gated=True,
            rationale="The portal requires account login or authentication to access.",
        )

    labels = {
        label.get("for"): label.get_text(" ")
        for label in soup.find_all("label")
        if label.get("for")
    }

    best: tuple[int, Any] | None = None
    name_field = None
    secondary_field = None
    for element in soup.find_all(["input", "textarea"]):
        if element.name == "input" and (element.get("type") or "").lower() not in TEXT_INPUT_TYPES:
            continue
        tokens = _tokens(
            element.get("id"),
            element.get("name"),
            element.get("placeholder"),
            element.get("aria-label"),
            labels.get(element.get("id")),
        )
        if _hits(tokens, NAME_HINTS) and not _hits(tokens, ID_HINTS):
            name_field = name_field or element
            continue
        if _hits(tokens, SECONDARY_HINTS) and not _hits(tokens, ID_HINTS):
            secondary_field = secondary_field or element
            continue
        score = 2 * _hits(tokens, ID_HINTS) + _hits(tokens, (), SHORT_ID_HINTS)
        if score and (best is None or score > best[0]):
            best = (score, element)

    if best is None:
        # No box for a number: a page that reads the certificate's QR code through
        # its own scanner is still a way in, for a certificate that carries one.
        scanner = scan_control(soup)
        if not scanner:
            return None
        return DiscoveredRecipe(
            kind=RecipeKind.SCAN,
            portal_url=portal_url,
            scan_selector=scanner,
            rationale=(
                "Read by rule: the page has no box for a certificate number and checks "
                "the certificate's QR code through its own scanner."
            ),
        )
    field = best[1]
    input_selector = _selector(field)
    if not input_selector:
        return None

    form = field.find_parent("form")
    # In a form, its own submit control. With no form, the first control after the
    # box that submits: a page's earlier buttons are its tabs and its menu.
    candidates = (
        form.find_all(["button", "input"]) if form else field.find_all_next(["button", "input"])
    )
    submit_selector = ""
    for candidate in candidates:
        if not _is_submit(candidate, reveal_selector):
            continue
        kind = (candidate.get("type") or "").lower()
        typed_submit = form and kind == "submit" and candidate.name == "button"
        submit_selector = _selector(candidate) or ('button[type="submit"]' if typed_submit else "")
        if submit_selector:
            break
    form = form or soup

    dropdown_selector = ""
    dropdown_value = ""
    select_tag = form.find("select")
    if select_tag:
        dropdown_selector = _selector(select_tag)
        for opt in select_tag.find_all("option"):
            val = opt.get("value", "").strip()
            if val:
                dropdown_value = val
                break

    sec_field_name = ""
    if secondary_field is not None:
        sec_tokens = _tokens(
            secondary_field.get("id"),
            secondary_field.get("name"),
            secondary_field.get("placeholder"),
            secondary_field.get("aria-label"),
            labels.get(secondary_field.get("id")),
        )
        if any(w in sec_tokens for w in ("dob", "birth")):
            sec_field_name = "date_of_birth"
        elif any(w in sec_tokens for w in ("roll", "prn", "enrollment", "registration")):
            sec_field_name = "roll_number"
        elif any(w in sec_tokens for w in ("email",)):
            sec_field_name = "email"
        elif any(w in sec_tokens for w in ("year",)):
            sec_field_name = "passing_year"
        else:
            sec_field_name = "secondary_id"

    return DiscoveredRecipe(
        kind=RecipeKind.FORM,
        portal_url=portal_url,
        input_selector=input_selector,
        name_selector=_selector(name_field) if name_field is not None else "",
        secondary_selector=_selector(secondary_field) if secondary_field is not None else "",
        secondary_field=sec_field_name,
        dropdown_selector=dropdown_selector,
        dropdown_value=dropdown_value,
        reveal_selector=reveal_selector,
        submit_selector=submit_selector,
        rationale=(
            "Read by rule: the field labelled for a certificate ID, and its "
            "form's submit control."
            + (" The tab that shows that field is pressed first." if reveal_selector else "")
        ),
    )


class RuleSynthesizer:
    """Writes a recipe from the form's own labels. Needs no model and no network."""

    async def synthesize(
        self, *, issuer_name: str, portal_url: str, dom: str, reveal_selector: str = ""
    ) -> SynthesisResult:
        """The rule-read recipe, or the reason there is none."""
        recipe = rule_recipe(dom, portal_url, reveal_selector)
        if recipe is None:
            return SynthesisResult(
                None, "rules", "no form field on the page is labelled for a certificate ID"
            )
        return SynthesisResult(recipe, "rules")
