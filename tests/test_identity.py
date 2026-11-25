"""Tests for the student's stated identity and the photograph.

The point of showing identity at all is that a Standing Committee cannot decide
on "anon-0417" and should not have to open UMS in another window to find out who
that is (design rules §11). The point of these tests is that showing it does not
quietly become claiming it.

So: the fields survive the round trip, a reviewer sees them, another student does
not, nothing anywhere calls them verified, and the panel carries a named list of
what to confirm. Plus the photograph route, which re-encodes - the reason being
EXIF, not size, since a phone photograph carries GPS coordinates in it.
"""

from __future__ import annotations

import base64
import warnings
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from src.api.main import app
from src.workflow import identity
from src.workflow.identity import LABELS, VERIFY_IN_UMS, StudentIdentity, from_json
from tests.pdf_builder import make_pdf
from tests.ready import ready_to_send
from tests.sealing import sealed_body

warnings.filterwarnings("ignore", category=DeprecationWarning)

IDENTITY = {
    "full_name": "Ishaan Sandhwar",
    "registration_number": "12416912",
    "programme": "B.Tech CSE (AI & ML)",
    "school": "School of Computer Science and Engineering",
    "email": "student@example.edu",
    "phone": "+91 90000 00000",
    "photo": "",
}


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def sign_in(
    client: TestClient, role: str, subject_id: str, category: str = "nptel_mooc"
) -> dict[str, str]:
    """A Category Incharge session names the category it holds; nobody else does."""
    body: dict[str, str] = {"role": role, "subject_id": subject_id}
    if role == "incharge":
        body["category"] = category
    response = client.post("/api/session", json=body)
    assert response.status_code == 201, response.text
    return {"X-Session-Token": response.json()["token"]}


def create(client: TestClient, headers: dict[str, str], **overrides) -> dict:
    body = {
        "category": "nptel_mooc",
        "title": "Introduction to Machine Learning",
        "payload": {},
        "identity": IDENTITY,
        "student_note": "I finished the course in the January 2026 session and scored 78 percent.",
        "student_note_english": (
            "I finished the course in the January 2026 session and scored 78 percent."
        ),
        "note_confirmed": True,
    }
    body.update(overrides)
    body = sealed_body(client, headers, body)
    response = client.post("/api/nominations", json=body, headers=headers)
    assert response.status_code == 201, response.text
    # Every nomination here is sent; each carries a page a person can read.
    ready_to_send(client, headers, response.json()["id"])
    return response.json()


def photograph(colour: str = "navy", size: tuple[int, int] = (1400, 1100)) -> bytes:
    """A JPEG large enough that the thumbnail is visibly smaller."""
    buffer = BytesIO()
    Image.new("RGB", size, colour).save(buffer, format="JPEG", quality=95)
    return buffer.getvalue()


class TestIdentityTravels:
    """It reaches the reviewer, intact, on the row and on the detail."""

    def test_it_survives_the_round_trip(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-id-1")
        created = create(client, student)
        assert created["identity"]["full_name"] == "Ishaan Sandhwar"
        assert created["identity"]["is_supplied"] is True
        assert created["identity"]["display_name"] == "Ishaan Sandhwar"

    def test_the_reviewer_sees_it_without_opening_anything(self, client: TestClient) -> None:
        """The queue row carries it, so a reviewer can tell rows apart."""
        student = sign_in(client, "student", "anon-id-2")
        committee = sign_in(client, "committee", "sc-id-2")
        created = create(client, student)
        client.post(
            f"/api/nominations/{created['id']}/actions",
            json={"action": "submit", "confirm": True},
            headers=student,
        )

        queue = client.get("/api/nominations", headers=committee).json()["nominations"]
        row = next(item for item in queue if item["id"] == created["id"])
        assert row["identity"]["display_name"] == "Ishaan Sandhwar"
        assert row["identity"]["registration_number"] == "12416912"

    def test_a_queue_row_keeps_contact_details_and_the_photo_back(
        self, client: TestClient
    ) -> None:
        """One list call must not be every queued student's email, phone and face.

        The row shows a name, a number and a programme; opening the nomination
        shows the rest, and a student's own rows keep it all, because the form
        opens from them.
        """
        student = sign_in(client, "student", "anon-id-row")
        photo = client.post(
            "/api/photo", files={"file": ("me.jpg", photograph(), "image/jpeg")}, headers=student
        ).json()["photo"]
        created = create(client, student, identity={**IDENTITY, "photo": photo})
        client.post(
            f"/api/nominations/{created['id']}/actions",
            json={"action": "submit", "confirm": True},
            headers=student,
        )

        committee = sign_in(client, "committee", "sc-id-row")
        queue = client.get("/api/nominations", headers=committee).json()["nominations"]
        row = next(item for item in queue if item["id"] == created["id"])["identity"]
        assert {field: row[field] for field in ("email", "phone", "photo", "school")} == {
            "email": "", "phone": "", "photo": "", "school": ""
        }
        assert row["display_name"] == "Ishaan Sandhwar"
        assert row["registration_number"] == IDENTITY["registration_number"]
        assert row["programme"] == IDENTITY["programme"]

        opened = client.get(f"/api/nominations/{created['id']}", headers=committee).json()
        assert opened["identity"]["email"] == IDENTITY["email"]
        assert opened["identity"]["phone"] == IDENTITY["phone"]
        assert opened["identity"]["photo"] == photo

        mine = client.get("/api/nominations", headers=student).json()["nominations"]
        own = next(item for item in mine if item["id"] == created["id"])["identity"]
        assert own["email"] == IDENTITY["email"]
        assert own["photo"] == photo

    def test_the_detail_names_what_to_confirm(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-id-3")
        committee = sign_in(client, "committee", "sc-id-3")
        created = create(client, student)
        client.post(
            f"/api/nominations/{created['id']}/actions",
            json={"action": "submit", "confirm": True},
            headers=student,
        )

        detail = client.get(f"/api/nominations/{created['id']}", headers=committee).json()
        prompts = {item["field"] for item in detail["verify_in_ums"]}
        assert prompts == {field for field, _ in VERIFY_IN_UMS}
        assert all(item["prompt"] for item in detail["verify_in_ums"])

    def test_missing_fields_are_reported_as_incomplete(self, client: TestClient) -> None:
        """An incompleteness a reviewer must chase, never a fault of the student."""
        student = sign_in(client, "student", "anon-id-4")
        created = create(
            client,
            student,
            identity={**IDENTITY, "programme": "", "email": ""},
        )
        assert set(created["identity"]["missing"]) == {LABELS["programme"], LABELS["email"]}

    def test_an_unstated_identity_is_not_an_error(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-id-5")
        created = create(client, student, identity={})
        assert created["identity"]["is_supplied"] is False
        assert created["identity"]["display_name"] == "Not stated"


class TestIdentityIsNotLeaked:
    """Showing a reviewer is not showing everyone."""

    def test_another_student_cannot_see_it(self, client: TestClient) -> None:
        mine = sign_in(client, "student", "anon-id-6")
        theirs = sign_in(client, "student", "anon-id-7")
        created = create(client, mine)

        visible = client.get("/api/nominations", headers=theirs).json()["nominations"]
        assert created["id"] not in [item["id"] for item in visible]
        assert client.get(f"/api/nominations/{created['id']}", headers=theirs).status_code == 404

    def test_the_category_incharge_sees_nothing_the_committee_returned(
        self, client: TestClient
    ) -> None:
        student = sign_in(client, "student", "anon-id-8")
        committee = sign_in(client, "committee", "sc-id-8")
        incharge = sign_in(client, "incharge", "incharge-id-8")
        created = create(client, student)

        client.post(
            f"/api/nominations/{created['id']}/actions",
            json={"action": "submit", "confirm": True},
            headers=student,
        )
        client.post(
            f"/api/nominations/{created['id']}/actions",
            json={"action": "return", "reason": "Attach the certificate.", "confirm": True},
            headers=committee,
        )

        queue = client.get("/api/nominations", headers=incharge).json()["nominations"]
        assert created["id"] not in [item["id"] for item in queue]

    def test_the_audit_log_records_the_role_not_the_name(self, client: TestClient) -> None:
        """design rules §5: the trail is pseudonymous, and stays that way."""
        student = sign_in(client, "student", "anon-id-9")
        created = create(client, student)
        client.post(
            f"/api/nominations/{created['id']}/actions",
            json={"action": "submit", "confirm": True},
            headers=student,
        )

        history = client.get(
            f"/api/nominations/{created['id']}/history", headers=student
        ).text
        assert "Ishaan" not in history
        assert "12416912" not in history


class TestNothingClaimsVerification:
    """design rules §2: stated is not verified, and must never read as it."""

    def test_no_response_calls_a_stated_field_verified(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-id-10")
        committee = sign_in(client, "committee", "sc-id-10")
        created = create(client, student)
        client.post(
            f"/api/nominations/{created['id']}/actions",
            json={"action": "submit", "confirm": True},
            headers=student,
        )

        detail = client.get(f"/api/nominations/{created['id']}", headers=committee)
        body = detail.text.lower()
        for word in ("verified", "confirmed identity", "authenticated"):
            assert word not in body, f"{word!r} in the identity payload"

    def test_the_field_set_is_closed(self) -> None:
        """A stored record cannot introduce a field the interface does not expect."""
        rebuilt = from_json({**IDENTITY, "smuggled": "x", "is_admin": True})
        assert not hasattr(rebuilt, "smuggled")
        assert set(rebuilt.to_json()) == {
            *IDENTITY,
            "is_supplied",
            "display_name",
            "missing",
        }

    def test_the_redactor_is_given_the_name_it_could_not_guess(self) -> None:
        """§5 asks for PII redaction; a name is not detectable by rule."""
        from src.workflow.identity import redaction_terms

        terms = redaction_terms(StudentIdentity(full_name="Ishaan Sandhwar"))
        assert "Ishaan Sandhwar" in terms
        assert "Ishaan" in terms and "Sandhwar" in terms
        assert redaction_terms(StudentIdentity()) == []


class TestPhotograph:
    """Re-encoded, not merely resized. The reason is EXIF, not bytes."""

    def test_a_photograph_comes_back_as_a_small_jpeg(self, client: TestClient) -> None:
        headers = sign_in(client, "student", "anon-photo-1")
        original = photograph()
        response = client.post(
            "/api/photo", files={"file": ("me.jpg", original, "image/jpeg")}, headers=headers
        )
        assert response.status_code == 200, response.text
        body = response.json()

        assert body["photo"].startswith("data:image/jpeg;base64,")
        assert body["bytes"] < len(original), "the thumbnail is not smaller than the original"

        decoded = base64.b64decode(body["photo"].split(",", 1)[1])
        image = Image.open(BytesIO(decoded))
        assert max(image.size) <= 320
        assert image.format == "JPEG"

    def test_re_encoding_drops_exif(self, client: TestClient) -> None:
        """A phone photograph carries GPS in EXIF. It must not survive the trip."""
        headers = sign_in(client, "student", "anon-photo-2")
        buffer = BytesIO()
        source = Image.new("RGB", (900, 700), "teal")
        exif = source.getexif()
        exif[0x010F] = "SomePhoneMaker"  # Make
        source.save(buffer, format="JPEG", exif=exif)

        body = client.post(
            "/api/photo",
            files={"file": ("me.jpg", buffer.getvalue(), "image/jpeg")},
            headers=headers,
        ).json()

        decoded = base64.b64decode(body["photo"].split(",", 1)[1])
        assert dict(Image.open(BytesIO(decoded)).getexif()) == {}

    def test_a_pdf_is_refused_as_a_photograph(self, client: TestClient) -> None:
        headers = sign_in(client, "student", "anon-photo-3")
        response = client.post(
            "/api/photo",
            files={"file": ("me.jpg", make_pdf(["not an image"]), "image/jpeg")},
            headers=headers,
        )
        assert response.status_code == 400
        assert "JPG" in response.text or "PNG" in response.text

    def test_a_file_that_is_not_an_image_at_all_is_refused(self, client: TestClient) -> None:
        headers = sign_in(client, "student", "anon-photo-4")
        response = client.post(
            "/api/photo",
            files={"file": ("me.png", b"MZ not an image", "image/png")},
            headers=headers,
        )
        assert response.status_code == 400

    def test_only_a_student_may_post_a_photograph(self, client: TestClient) -> None:
        reviewer = sign_in(client, "committee", "sc-photo")
        refused = client.post(
            "/api/photo",
            files={"file": ("me.jpg", photograph(), "image/jpeg")},
            headers=reviewer,
        )
        assert refused.status_code == 403
        assert client.post(
            "/api/photo", files={"file": ("me.jpg", photograph(), "image/jpeg")}
        ).status_code == 401

    def test_the_reply_says_what_was_done_to_the_image(self, client: TestClient) -> None:
        headers = sign_in(client, "student", "anon-photo-5")
        note = client.post(
            "/api/photo", files={"file": ("me.jpg", photograph(), "image/jpeg")}, headers=headers
        ).json()["note"]
        assert "EXIF" in note
        assert "location" in note.lower()


def test_example_standing_is_supplied_for_a_fixture_handle() -> None:
    """A demonstration handle opens on numbers; the form is not typed from blank."""
    standing = identity.example_standing_for("anon-0417")
    assert standing["cgpa"] == 7.6
    assert standing["current_term_number"] == 6
    # Only what an academic record would hold. Passport validity is the student's
    # to supply, so it stays blank and reports as "more information needed".
    assert "passport_valid_months_beyond_stay" not in standing


def test_example_standing_is_empty_for_an_unknown_handle() -> None:
    """The production path, and the path a refused UMS lookup takes: blank form."""
    assert identity.example_standing_for("anon-9999") == {}
    assert identity.example_standing_for("") == {}


def test_example_standing_cannot_be_mutated_through_the_seam() -> None:
    """A caller editing what it got back must not edit the fixture behind it."""
    first = identity.example_standing_for("anon-0417")
    first["cgpa"] = 1.0
    assert identity.example_standing_for("anon-0417")["cgpa"] == 7.6


def test_a_student_with_no_record_opens_on_the_default_standing() -> None:
    """Asked for on 5 October 2026: a new account's form is filled, not blank."""
    assert identity.starting_standing_for("anon-9999") == identity.DEFAULT_STANDING
    assert identity.starting_standing_for("anon-0417")["cgpa"] == 7.6


def test_the_default_is_a_starting_point_not_a_record() -> None:
    """The record side stays empty, so leaving the default matches nothing."""
    assert identity.starting_standing_for("anon-9999")
    assert identity.example_standing_for("anon-9999") == {}


def test_the_default_cannot_be_mutated_through_the_seam() -> None:
    first = identity.starting_standing_for("anon-9999")
    first["cgpa"] = 1.0
    assert identity.DEFAULT_STANDING["cgpa"] == 8.0


def test_a_new_students_session_carries_the_default(client: TestClient) -> None:
    session = sign_in(client, "student", "anon-new-standing")
    standing = client.get("/api/session", headers=session).json()["example_standing"]
    assert standing == identity.DEFAULT_STANDING
