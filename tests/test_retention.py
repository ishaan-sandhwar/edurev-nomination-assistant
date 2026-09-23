"""What survives a decision, as decided on 2026-09-22.

The pages go the moment no review is outstanding (``Store.purge_evidence``). The
form details read off them - the dossier: date of birth, category, parent, address,
payment reference - and the photo and signature crops (``visual_assets``) stay with
the nomination, as decided on 2026-09-22 and recorded in docs/design-rules.md §5.
Both halves are pinned here, so a change to either is a
decision someone makes, not an accident a refactor makes for them.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.api.main import app
from src.workflow.store import get_store
from tests.test_evidence import act, attach, unique_certificate
from tests.test_portal import create, sign_in

# Made-up values, shaped like what the dossier and the picture reader produce.
DOSSIER = {
    "identity": {"dob": "14/03/2004", "category": "GEN", "parent_name": "RAJESH KUMAR"},
    "payment": {"transaction_ref": "412345678901"},
}
VISUALS = {
    "candidate_photo": "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQ",
    "candidate_signature": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg",
}


def test_the_pages_go_and_the_form_details_stay_after_a_decision() -> None:
    client = TestClient(app)
    student = sign_in(client, "student", "anon-retention-1")
    nomination_id = create(
        client,
        student,
        payload={
            "eligibility": [],
            "packet": {},
            "evidence": [
                {
                    "document_id": "doc-retention-1",
                    "source_label": "form.pdf",
                    "dossier": DOSSIER,
                    "visual_assets": VISUALS,
                }
            ],
        },
    )
    attached = attach(client, student, nomination_id, unique_certificate("900000901"))
    assert attached.status_code == 201
    store = get_store()
    assert store.list_evidence(nomination_id), "the page should be held while it is reviewed"

    act(client, student, nomination_id, "submit")
    act(client, sign_in(client, "committee", "anon-rev-retention"), nomination_id, "approve")
    incharge = sign_in(client, "incharge", "anon-incharge-retention")
    assert act(client, incharge, nomination_id, "approve").status_code == 200

    # The pages: gone.
    assert store.list_evidence(nomination_id) == []

    # The form details and the crops: kept, by decision.
    record = store.get(nomination_id)
    assert record is not None
    kept = record.payload["evidence"][0]
    assert kept["dossier"] == DOSSIER
    assert kept["visual_assets"] == VISUALS
