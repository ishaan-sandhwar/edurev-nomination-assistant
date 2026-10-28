"""What a read costs and what it changes: as little as possible, and nothing that matters.

``GET /api/nominations/{id}`` and ``GET .../evidence`` build a reviewer's view of
every held file on every request. Before 2026-09-21 that re-ran Stage A with the
model allowed, re-parsed each PDF, and wrote the result back over the evidence
rows the learning corpus is later written from. ``TestAReadWritesNothing`` holds
the fix.

Until 2026-10-28 the view lived only in memory, so every server start read every
held page again on its first open: 1-5 s for a PDF, 25 s for a scan's OCR. The one
thing a read now writes is its own reading, kept in the page's row and deleted
with it (``TestAPageIsReadOnce``).

The rest is what a read reports. Only agreement settles a reviewer's point, and a
draft's payload is opaque, so nothing in it can turn a read into a 500
(``TestOnlyAgreementSettles``). And a picture already in front of a reviewer is
not swapped under them (``TestAPictureUnderReviewStaysPut``).
"""

from __future__ import annotations

import io
import json
import threading

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from src.api import portal
from src.api.main import app
from src.extraction.cache import ExtractionCache, reading_version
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


def kept(nomination_id: str) -> tuple[str, str]:
    """The reading kept in a nomination's one page row, and the rules it was made under."""
    row = get_store().connection().execute(
        "SELECT reading, reading_version FROM evidence WHERE nomination_id = ?",
        (nomination_id,),
    ).fetchone()
    return row["reading"], row["reading_version"]


def counted_reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every time a page is actually read, from here on."""
    calls: list[str] = []
    real = portal.extract

    def counting(*args, **kwargs):
        calls.append("read")
        return real(*args, **kwargs)

    monkeypatch.setattr(portal, "extract", counting)
    return calls


def held_page(client: TestClient, handle: str, tag: str) -> tuple[dict[str, str], str]:
    """A student's draft holding one certificate."""
    student = sign_in(client, "student", handle)
    nomination_id = create(client, student)
    assert attach(client, student, nomination_id, certificate(tag)).status_code == 201
    return student, nomination_id


class TestAPageIsReadOnce:
    def test_an_open_keeps_its_reading_with_the_page(self, client: TestClient) -> None:
        student, nomination_id = held_page(client, "anon-kept-1", "K0001")
        assert client.get(f"/api/nominations/{nomination_id}", headers=student).status_code == 200

        reading, version = kept(nomination_id)
        assert version == reading_version()
        assert json.loads(reading)["extraction"]["document_type"] == "mooc_certificate"

    def test_after_a_restart_the_page_is_not_read_again(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        student, nomination_id = held_page(client, "anon-kept-2", "K0002")
        first = client.get(f"/api/nominations/{nomination_id}", headers=student).json()

        portal._reader_views.clear()  # what a restart leaves
        reads = counted_reads(monkeypatch)
        again = client.get(f"/api/nominations/{nomination_id}", headers=student).json()

        assert reads == []
        assert again["payload"]["evidence"] == first["payload"]["evidence"]

    def test_the_route_it_was_read_by_survives(self) -> None:
        """A scan kept and read back still says it was read from a scan, not "cache"."""
        view = portal._ReaderView(
            extraction=Extraction(document_id="scan", route=ExtractionRoute.OCR),
            fields=(),
            dossier={},
            visual_assets={},
            suggestions={},
        )
        back = portal._view_from_json(json.loads(json.dumps(portal._view_to_json(view))))
        assert back.extraction.route is ExtractionRoute.OCR

    def test_a_reading_made_under_other_rules_is_made_again(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        student, nomination_id = held_page(client, "anon-kept-4", "K0004")
        client.get(f"/api/nominations/{nomination_id}", headers=student)
        connection = get_store().connection()
        connection.execute(
            "UPDATE evidence SET reading_version = 'older-rules' WHERE nomination_id = ?",
            (nomination_id,),
        )
        connection.commit()

        portal._reader_views.clear()
        reads = counted_reads(monkeypatch)
        client.get(f"/api/nominations/{nomination_id}", headers=student)

        assert reads == ["read"]
        assert kept(nomination_id)[1] == reading_version()

    def test_a_damaged_kept_reading_is_read_again_not_a_500(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        student, nomination_id = held_page(client, "anon-kept-5", "K0005")
        client.get(f"/api/nominations/{nomination_id}", headers=student)
        connection = get_store().connection()
        connection.execute(
            "UPDATE evidence SET reading = '{\"extraction\": 1' WHERE nomination_id = ?",
            (nomination_id,),
        )
        connection.commit()

        portal._reader_views.clear()
        reads = counted_reads(monkeypatch)
        assert client.get(f"/api/nominations/{nomination_id}", headers=student).status_code == 200
        assert reads == ["read"]
        assert json.loads(kept(nomination_id)[0])["extraction"]

    def test_a_failed_reading_is_tried_again_on_open_but_not_ahead(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        student, nomination_id = held_page(client, "anon-kept-9", "K0012")
        [held] = get_store().list_evidence(nomination_id)
        failed = portal._ReaderView(
            extraction=Extraction(document_id=held.document_id, route=ExtractionRoute.FAILED),
            fields=(),
            dossier={},
            visual_assets={},
            suggestions={},
        )
        tries: list[str] = []
        monkeypatch.setattr(
            portal, "_reader_view", lambda body, label: tries.append("read") or failed
        )

        client.get(f"/api/nominations/{nomination_id}", headers=student)
        assert kept(nomination_id) == ("", reading_version())
        assert nomination_id not in get_store().nominations_needing_readings(reading_version())

        client.get(f"/api/nominations/{nomination_id}", headers=student)
        assert tries == ["read", "read"]

    def test_the_kept_reading_goes_with_the_page(self, client: TestClient) -> None:
        student, nomination_id = held_page(client, "anon-kept-6", "K0006")
        client.get(f"/api/nominations/{nomination_id}", headers=student)
        assert kept(nomination_id)[0]

        assert get_store().purge_evidence(nomination_id) == 1
        rows = get_store().connection().execute(
            "SELECT count(*) FROM evidence WHERE nomination_id = ?", (nomination_id,)
        ).fetchone()[0]
        assert rows == 0

    def test_attaching_the_page_again_drops_its_kept_reading(self, client: TestClient) -> None:
        student, nomination_id = held_page(client, "anon-kept-7", "K0007")
        client.get(f"/api/nominations/{nomination_id}", headers=student)
        assert kept(nomination_id)[0]

        assert attach(client, student, nomination_id, certificate("K0007")).status_code == 201
        assert kept(nomination_id) == ("", "")

    def test_a_page_wanted_twice_at_once_is_read_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []
        real = portal.extract

        def slow(*args, **kwargs):
            calls.append("read")
            pause.wait(5)
            return real(*args, **kwargs)

        pause = threading.Event()
        monkeypatch.setattr(portal, "extract", slow)
        body = certificate("K0008")
        views: list[portal._ReaderView] = []
        workers = [
            threading.Thread(target=lambda: views.append(portal._reader_view(body, "a.pdf")))
            for _ in range(2)
        ]
        for worker in workers:
            worker.start()
        while not calls:
            pause.wait(0.01)
        pause.set()
        for worker in workers:
            worker.join(10)

        assert calls == ["read"]
        assert len(views) == 2 and views[0] is views[1]

    def test_a_picture_is_never_handed_to_the_pdf_reader(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def refuse(_data):
            raise AssertionError("a picture reached the PDF reader")

        monkeypatch.setattr(portal, "read_pdf_text", refuse)
        picture = io.BytesIO()
        Image.new("RGB", (8, 8), "white").save(picture, format="PNG")
        assert portal._printed_text(picture.getvalue()) == ""


class TestReadingAhead:
    def test_sending_a_nomination_reads_its_pages_ahead(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: list[list[str]] = []
        monkeypatch.setattr(portal, "read_ahead", lambda store, ids: asked.append(list(ids)))
        student = sign_in(client, "student", "anon-0417")
        nomination_id = create(
            client,
            student,
            category="attendance_benefit_10_percent",
            title="10% Attendance Benefit Application",
            payload={
                "claimed_category": "attendance_benefit_10_percent",
                "standing": dict(SENDABLE),
                "verification_points": POINTS,
            },
        )
        assert act(client, student, nomination_id, "submit").status_code == 200
        assert asked == [[nomination_id]]

    def test_the_pages_are_read_and_kept_before_anyone_opens_them(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, nomination_id = held_page(client, "anon-ahead-2", "K0009")
        monkeypatch.setenv("PORTAL_READ_AHEAD", "1")

        portal.read_ahead(get_store(), [nomination_id])
        portal._read_ahead_queue.join()

        assert kept(nomination_id)[1] == reading_version()

    def test_at_start_pages_with_no_current_reading_are_read(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A store of its own: the suite's shared one holds every other test's pages.
        store = Store(tmp_path / "ahead.sqlite")
        try:
            nomination = store.create("student-ahead", "nptel_mooc", "A certificate", {})
            body = certificate("K0010")
            store.attach_evidence(nomination.id, "page", "application/pdf", "nptel.pdf", body)
            monkeypatch.setenv("PORTAL_READ_AHEAD", "1")

            assert store.nominations_needing_readings(reading_version()) == [nomination.id]
            assert portal.read_ahead_held(store) == 1
            portal._read_ahead_queue.join()

            assert store.nominations_needing_readings(reading_version()) == []
        finally:
            store.close()

    def test_switched_off_nothing_is_read_ahead(self, client: TestClient) -> None:
        _, nomination_id = held_page(client, "anon-ahead-4", "K0011")
        assert portal.read_ahead_held(get_store()) == 0
        portal._read_ahead_queue.join()
        assert kept(nomination_id) == ("", "")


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
