"""Writing a recipe from a portal page, by rule.

The rule-based reader needs no model, no API key and no network. It finds the form
field whose name, id, placeholder or label says it takes a certificate identifier,
and the button that submits it. It handles the ordinary portal - one form, one
box, one button - and declines everything else rather than guessing, which leaves
those to a person.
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


@dataclass(frozen=True)
class SynthesisResult:
    """A recipe, or the reason there is none, and who wrote it."""

    recipe: DiscoveredRecipe | None
    synthesizer: str
    problem: str = ""


class RecipeSynthesizer(Protocol):
    """Anything that writes a recipe from a portal page."""

    async def synthesize(
        self, *, issuer_name: str, portal_url: str, dom: str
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
    """A stable CSS selector for one element, or empty when none is safe."""
    element_id = element.get("id") or ""
    if CSS_IDENTIFIER.match(element_id):
        return f"#{element_id}"
    name = element.get("name") or ""
    if name and re.match(r"^[\w.\-\[\]]+$", name):
        return f'{element.name}[name="{name}"]'
    return ""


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


def rule_recipe(dom: str, portal_url: str) -> DiscoveredRecipe | None:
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
        return None
    field = best[1]
    input_selector = _selector(field)
    if not input_selector:
        return None

    form = field.find_parent("form") or soup
    submit_selector = ""
    for candidate in form.find_all(["button", "input"]):
        kind = (candidate.get("type") or "").lower()
        if candidate.name == "input" and kind != "submit":
            continue
        words = _tokens(candidate.get_text(" "), candidate.get("value"), candidate.get("id"))
        if kind == "submit" or _hits(words, SUBMIT_HINTS):
            submit_selector = _selector(candidate) or (
                'button[type="submit"]' if kind == "submit" and candidate.name == "button" else ""
            )
            if submit_selector:
                break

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
        submit_selector=submit_selector,
        rationale=(
            "Read by rule: the field labelled for a certificate ID, and its "
            "form's submit control."
        ),
    )


class RuleSynthesizer:
    """Writes a recipe from the form's own labels. Needs no model and no network."""

    async def synthesize(self, *, issuer_name: str, portal_url: str, dom: str) -> SynthesisResult:
        """The rule-read recipe, or the reason there is none."""
        recipe = rule_recipe(dom, portal_url)
        if recipe is None:
            return SynthesisResult(
                None, "rules", "no form field on the page is labelled for a certificate ID"
            )
        return SynthesisResult(recipe, "rules")
