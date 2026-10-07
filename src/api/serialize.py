"""Turning the domain dataclasses into JSON the browser can read.

The domain modules are plain frozen dataclasses with no framework coupling, which
is what makes this file short. Nothing here reshapes a result or adds a field the
engine did not produce - it converts types and nothing else, so what the browser
renders is what the rule engine decided.

One field is added on purpose: every category carries its human label. The label
lives in the eligibility constants, the browser should not hold a second copy of
it, and a mismatch between the two would be a silent bug.
"""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from datetime import date, datetime
from enum import Enum
from typing import Any

from src.committee.review import ReviewChecklist
from src.documents.checklist import ChecklistResult, DocumentRequirement
from src.eligibility.constants import CATEGORY_LABELS
from src.research.schema import Finding
from src.schemas import EligibilityResult
from src.suggest.schema import SuggestionSet
from src.verification.capture import caption
from src.verification.schema import DocumentVerification, PageCapture


def to_json(value: Any) -> Any:
    """Convert dataclasses, enums, dates and containers into JSON-safe values."""
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: to_json(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): to_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_json(item) for item in value]
    return value


def eligibility_to_json(result: EligibilityResult) -> dict[str, Any]:
    """One category's evaluation, with its label and derived flags carried along."""
    payload = to_json(result)
    payload["label"] = CATEGORY_LABELS[result.category]
    payload["is_eligible"] = result.is_eligible
    for requirement, raw in zip(result.requirements, payload["requirements"], strict=True):
        raw["gates_eligibility"] = requirement.gates_eligibility
    return payload


def document_to_json(document: DocumentRequirement) -> dict[str, Any]:
    """One checklist entry, with its derived judgements carried along.

    ``is_upload`` decides whether the portal offers a file input or a field to
    state a value in, and ``is_supplyable_now`` keeps a future condition out of
    the "what is missing" count. Both are properties, so neither crosses on its
    own (see ``to_json``, which walks dataclass fields).
    """
    payload = to_json(document)
    payload["is_authoritative"] = document.is_authoritative
    payload["is_upload"] = document.is_upload
    payload["is_machine_readable"] = document.is_machine_readable
    payload["is_supplyable_now"] = document.is_supplyable_now
    return payload


def packet_to_json(packet: ChecklistResult) -> dict[str, Any]:
    """The document packet, with the counts the UI meters read."""
    return {
        "category": packet.category.value,
        "label": CATEGORY_LABELS[packet.category],
        "required": [document_to_json(item) for item in packet.required],
        "supplied": [document_to_json(item) for item in packet.supplied],
        "missing": [document_to_json(item) for item in packet.missing],
        "not_applicable": [document_to_json(item) for item in packet.not_applicable],
        # Conditions that cannot be met yet travel separately from what is
        # missing, so the interface can report them without showing a gap.
        "pending": [document_to_json(item) for item in packet.pending],
        "stated_on_record": [document_to_json(item) for item in packet.stated_on_record],
        "needs_no_upload": packet.needs_no_upload,
        "flags": to_json(packet.flags),
        "completeness_count": packet.completeness_count,
        "completeness_ratio": packet.completeness_ratio,
        # How each supplied entry was established. `read` is a file Stage A
        # typed; `stated` is the student's own mark. They are counted the same
        # and shown apart, because one is a reading and the other is a person's
        # word - see ``ChecklistResult`` for why conflating them overstates the
        # second.
        "read": [document_to_json(item) for item in packet.read],
        "stated": [document_to_json(item) for item in packet.stated],
        # The upload meter. Not every applicable requirement can be uploaded, so
        # the bar counts only those that can - otherwise it cannot reach its end
        # however much the student does, which reads as "you have done nothing"
        # (design rules §2, rule 7).
        "upload_required": [document_to_json(item) for item in packet.upload_required],
        "upload_supplied": [document_to_json(item) for item in packet.upload_supplied],
        "upload_ratio": packet.upload_ratio,
        # Values the University already holds. Listed for the student to see,
        # never counted in the bar: a CGPA is confirmed against UMS, not uploaded.
        "on_record_outstanding": [
            document_to_json(item) for item in packet.on_record_outstanding
        ],
    }


def review_to_json(review: ReviewChecklist) -> dict[str, Any]:
    """The committee worklist. Carries no decision field, and never will."""
    return {
        "category": review.category.value,
        "label": CATEGORY_LABELS[review.category],
        "items": [
            {**to_json(item), "rank": item.rank} for item in review.items
        ],
        "needs_a_person": review.needs_a_person,
        "is_clear": review.is_clear,
        "documents_supplied": review.documents_supplied,
        "documents_applicable": review.documents_applicable,
        "categories_evaluated": review.categories_evaluated,
        "by_reason": review.by_reason,
    }


def verification_to_json(
    result: DocumentVerification, accepts_link: bool = False
) -> dict[str, Any]:
    """One document's provenance, flattened for the reviewer's card.

    ``badge`` and ``lines`` are computed on the domain object rather than in the
    browser, so the wording a reviewer reads is the wording the hard-rule test in
    ``tests/test_verification.py`` checks. A second copy of these strings in
    TypeScript would be a second copy no test guards.
    """
    return {
        "document_id": result.document_id,
        "tier": result.tier.value,
        "badge": result.badge,
        "issuer": result.issuer_name,
        "identifier": result.identifier,
        "outcome": result.outcome.value,
        "link": (
            {
                "url": result.link.url,
                "instruction": result.link.instruction,
                "is_search_form": result.link.is_search_form,
                "from_qr": result.link.from_qr,
                "source": result.link.source.value,
            }
            if result.link
            else None
        ),
        "printed_link": result.printed_link,
        "printed_link_origin": result.printed_link_origin.value,
        "identifier_confirmed": result.identifier_confirmed,
        "needs_attention": result.needs_reviewer_attention,
        "lines": list(result.lines()),
        # The picture itself is served on its own route to the student who uploaded
        # the file, and never inlined here: this JSON rides into the draft's payload.
        "capture": (
            capture_to_json(
                result.capture, result.document_id, f"/api/captures/{result.document_id}"
            )
            if result.capture
            else None
        ),
        # Whether the student may give a badge or share link for this certificate:
        # only where no page was opened for it and the browser route is on, so the
        # box never appears where a link could not be used.
        "accepts_link": accepts_link,
    }


def capture_to_json(
    capture: PageCapture,
    document_id: str,
    image_url: str,
    names_student: bool = False,
) -> dict[str, Any]:
    """What a portal needs to show one picture of an issuer's page, without the image.

    ``caption`` is phrased on the server for the reason ``lines`` is: the words under
    the picture say which marks are this system's, and a second copy in the browser
    is a copy no test reads. The page's own words stay on the server too: the
    browser is told whether a name appears, not handed the text to search.
    """
    return {
        "document_id": document_id,
        "issuer": capture.issuer_name,
        "url": capture.url,
        "final_url": capture.final_url,
        "captured_at": capture.captured_at,
        "name_sought": capture.name_sought,
        "names_holder": capture.names_holder,
        "names_student": names_student,
        "marked": capture.marked,
        "address_source": capture.address_source,
        "image_url": image_url,
        "caption": caption(capture, names_student),
    }


def research_to_json(finding: Finding) -> dict[str, Any]:
    """What the research engine found about one document, for the student's panel.

    Every fact carries its source's label beside its code, so the browser never
    holds a second copy of how "reported practice" or "researched on this laptop"
    is worded - and never renders the two the same.
    """
    pick = finding.pick
    return {
        "document_id": finding.document_id,
        "headline": finding.headline,
        "kind": finding.kind,
        "kind_label": finding.kind_label,
        "status": finding.status.value,
        "facts": [
            {
                "label": fact.label,
                "value": fact.value,
                "source": fact.source.value,
                "source_label": fact.source.label,
                "link": fact.link,
            }
            for fact in finding.facts
        ],
        "pick": (
            {
                "category": pick.category.value,
                "label": CATEGORY_LABELS[pick.category],
                "grade_up_route": pick.grade_up_route,
                "grade_up_level": pick.grade_up_level,
                "seeks_full_course_equivalence": pick.seeks_full_course_equivalence,
                "claimed_course_code": pick.claimed_course_code,
                "benefit": pick.benefit,
                "practice": pick.practice,
            }
            if pick is not None
            else None
        ),
        "raises": list(finding.raises),
        "note": finding.note,
        "needs_fee": finding.needs_fee,
        "grade_up": {"route": finding.grade_up_route, "level": finding.grade_up_level},
    }


def suggestions_to_json(result: SuggestionSet) -> dict[str, Any]:
    """The ranked categories one document could support, with their reasons.

    ``label`` comes from the eligibility constants for the same reason every other
    category label does: the browser must not hold a second copy of a name that
    could drift from the engine's.
    """
    return {
        "document_id": result.document_id,
        "method": result.method,
        "is_confident": result.is_confident,
        "notes": list(result.notes),
        "suggestions": [
            {
                "category": item.category.value,
                "label": CATEGORY_LABELS[item.category],
                "score": item.score,
                "why": item.why,
                "is_structural": item.is_structurally_supported,
                "reasons": [
                    {"evidence": reason.evidence.value, "detail": reason.detail}
                    for reason in sorted(item.reasons, key=lambda r: r.weight, reverse=True)
                ],
            }
            for item in result.suggestions
        ],
    }
