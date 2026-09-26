"""What a read costs and what it changes: as little as possible, and nothing.

``GET /api/nominations/{id}`` and ``GET .../evidence`` build a reviewer's view of
every held file on every request. Before 2026-09-21 that re-ran Stage A with the
model allowed, re-parsed each PDF, and wrote the result back over the evidence
rows the learning corpus is later written from. ``TestAReadWritesNothing`` holds
the fix.

The rest is what a read reports. Only agreement settles a reviewer's point, and a
draft's payload is opaque, so nothing in it can turn a read into a 500
(``TestOnlyAgreementSettles``). And a picture already in front of a reviewer is
not swapped under them (``TestAPictureUnderReviewStaysPut``).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api import portal
from src.api.main import app
from src.extraction.cache import ExtractionCache
from src.extraction.schema import Extraction, ExtractionRoute
from src.workflow.models import Action, Role
from src.workflow.store import Store, get_store
from tests.test_capture import UNSTOP_RECORD, a_capture
from tests.test_claim_ledger import attach, certificate
from tests.test_portal import DEMO_RECORD, act, create, sign_in


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture(autouse=True)
def no_views_held_over():
    """Each test builds its own reader views."""
    portal._reader_views.clear()
    yield
    portal._reader_views.clear()


class TestAReadWritesNothing:
    def test_the_evidence_row_keeps_what_stage_a_made_of_the_page(
        self, client: TestClient
    ) -> None:
        student = sign_in(client, "student", "anon-read-1")
        nomination_id = create(client, student)
        assert attach(client, student, nomination_id, certificate("R0001")).status_code == 201
        connection = get_store().connection()
        connection.execute(
            "UPDATE evidence SET document_type = 'as-attached', issuer = 'as-attached' "
            "WHERE nomination_id = ?",
            (nomination_id,),
        )
        connection.commit()

        assert client.get(f"/api/nominations/{nomination_id}", headers=student).status_code == 200
        listed = client.get(f"/api/nominations/{nomination_id}/evidence", headers=student)
        assert listed.status_code == 200

        rows = connection.execute(
            "SELECT document_type, issuer FROM evidence WHERE nomination_id = ?",
            (nomination_id,),
        ).fetchall()
        assert [tuple(row) for row in rows] == [("as-attached", "as-attached")]

    def test_the_read_path_never_writes_the_cache(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        monkeypatch.setattr(portal, "_cache", ExtractionCache(tmp_path))

        portal._reader_view(certificate("R0002"), "nptel.pdf")

        assert list(tmp_path.iterdir()) == []

    def test_a_file_is_read_once_per_process(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[str] = []
        real = portal.extract

        def counting(*args, **kwargs):
            calls.append("read")
            return real(*args, **kwargs)

        monkeypatch.setattr(portal, "extract", counting)
        body = certificate("R0003")
        portal._reader_view(body, "nptel.pdf")
        portal._reader_view(body, "nptel.pdf")
        assert calls == ["read"]

    def test_a_failed_fresh_reading_leaves_the_stored_one(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        student = sign_in(client, "student", "anon-read-4")
        nomination_id = create(client, student)
        assert attach(client, student, nomination_id, certificate("R0004")).status_code == 201
        [held] = get_store().list_evidence(nomination_id)

        # What a scan reads as on this path, where the model is off.
        failed = portal._ReaderView(
            extraction=Extraction(document_id=held.document_id, route=ExtractionRoute.FAILED),
            fields=(),
            dossier={},
            visual_assets={},
            suggestions={},
        )
        monkeypatch.setattr(portal, "_reader_view", lambda body, label: failed)
        stored = [
            {
                "document_id": held.document_id,
                "document_type": "mooc_certificate",
                "fields": [{"name": "holder_name", "value": "As Stored"}],
            }
        ]
        [item] = portal._assembled_evidence(get_store(), nomination_id, stored)
        assert item["document_type"] == "mooc_certificate"
        assert item["fields"] == [{"name": "holder_name", "value": "As Stored"}]


# The points a draft for an attendance benefit carries, as the portal builds them.
POINTS = [
    {"code": "record:ATTENDANCE_FLOOR", "label": "Attendance floor", "against": "UMS",
     "value": "78.0%"},
    {"code": "record:SENIOR_YEAR_ONLY", "label": "Pre-final or final year", "against": "UMS",
     "value": "yr 3"},
    {"code": "record:NO_INDISCIPLINE", "label": "No indiscipline record", "against": "UMS",
     "value": "none"},
    {"code": "record:ACTIVE_BACKLOGS_ZERO", "label": "No active backlogs", "against": "UMS",
     "value": "0"},
]
CODES = [point["code"] for point in POINTS]


def points_read(client: TestClient, handle: str, standing: dict) -> dict[str, dict]:
    """The reviewer's points for a submitted draft stating ``standing``."""
    student = sign_in(client, "student", "anon-0417")
    committee = sign_in(client, "committee", handle)
    nomination_id = create(
        client,
        student,
        category="attendance_benefit_10_percent",
        title="10% Attendance Benefit Application",
        payload={
            "claimed_category": "attendance_benefit_10_percent",
            "standing": standing,
            "verification_points": POINTS,
        },
    )
    assert act(client, student, nomination_id, "submit").status_code == 200
    response = client.get(f"/api/nominations/{nomination_id}", headers=committee)
    assert response.status_code == 200, response.text
    return {point["code"]: point for point in response.json()["verification_points"]}


# What a draft must state to be sent at all since 26 September 2026: the benefit's
# CGPA bar, the year it opens in and the indiscipline question are read off the
# standing, and a blank one stops the send (src/eligibility/gate.py). Attendance
# and backlogs are not bars here, so they can still be left blank.
SENDABLE = {"cgpa": 7.6, "year_of_study": 3, "has_indiscipline_record": False}


class TestOnlyAgreementSettles:
    def test_a_value_the_student_left_blank_settles_nothing(self, client: TestClient) -> None:
        points = points_read(client, "sc-settle-1", dict(SENDABLE))
        for code in ("record:ATTENDANCE_FLOOR", "record:ACTIVE_BACKLOGS_ZERO"):
            assert not points[code].get("settled_by"), code

    def test_agreement_still_settles(self, client: TestClient) -> None:
        standing = {
            "cgpa": 7.6,
            "year_of_study": 3,
            "attendance_excluding_bonus": 78.0,
            "programme_duration_years": 4,
            "has_indiscipline_record": False,
            "active_backlogs": 0,
        }
        points = points_read(client, "sc-settle-2", standing)
        for code in CODES:
            assert points[code]["settled_by"] == DEMO_RECORD, code

    def test_a_figure_that_is_not_a_number_is_not_a_500(self, client: TestClient) -> None:
        standing = {**SENDABLE, "attendance_excluding_bonus": "high",
                    "active_backlogs": "none", "rpl_applications_this_term": [1]}
        points = points_read(client, "sc-settle-3", standing)
        assert not points["record:ATTENDANCE_FLOOR"].get("settled_by")
        assert not points["record:ACTIVE_BACKLOGS_ZERO"].get("settled_by")


FIRST = UNSTOP_RECORD
SECOND = UNSTOP_RECORD + "?taken=later"


class TestAPictureUnderReviewStaysPut:
    @pytest.fixture
    def store(self, tmp_path) -> Store:
        held = Store(tmp_path / "captures.sqlite")
        yield held
        held.close()

    @staticmethod
    def drafted_with_picture(store: Store) -> str:
        """A draft holding one page and the picture its upload produced."""
        nomination = store.create("student-a", "nptel_mooc", "A certificate", {})
        store.attach_evidence(nomination.id, "doc", "application/pdf", "a.pdf", b"%PDF")
        store.stage_capture("student-a", "doc", a_capture(url=FIRST))
        assert store.adopt_capture(nomination.id, "student-a", "doc")
        return nomination.id

    def test_a_newer_picture_refreshes_a_draft(self, store: Store) -> None:
        nomination_id = self.drafted_with_picture(store)
        store.stage_capture("student-a", "doc", a_capture(url=SECOND))
        assert store.read_capture(nomination_id, "doc").url == SECOND

    def test_a_submitted_nominations_picture_is_not_replaced(self, store: Store) -> None:
        nomination_id = self.drafted_with_picture(store)
        store.apply(nomination_id, Role.STUDENT, "student-a", Action.SUBMIT)
        store.stage_capture("student-a", "doc", a_capture(url=SECOND))
        assert store.read_capture(nomination_id, "doc").url == FIRST
