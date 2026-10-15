"""Request shapes for the HTTP layer.

These mirror ``src.schemas`` rather than replacing it. The domain dataclasses stay
framework-free - the rule engine must be runnable, testable and reviewable without
a web server anywhere near it - so validation happens here and converts inward.

Every optional field really is optional. A blank input is reported as
INDETERMINATE by the engine, never as ineligible (design rules §2, rule 7), so
rejecting a partial request at the API boundary would defeat the four-state model
before it ran.
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.committee.decision_note import MAX_NOTE
from src.committee.draft import MAX_READINGS, Reading, SignedFacts
from src.committee.note import MAX_NOTE_CHARS
from src.eligibility.matrices import clean_typed
from src.schemas import Achievement, Category, StudentProfile
from src.verification.not_checked import MAX_DETAIL_CHARS, REASONS
from src.workflow.grant import CA_COUNT, MAX_COURSE_CHARS
from src.workflow.identity import StudentIdentity
from src.workflow.models import Action, Role

# The claim's description, as the student types it or keeps the drafted one. The
# same cap where it is evaluated (/api/prepare) and where it is saved with a draft.
MAX_CLAIM_DESCRIPTION_CHARS = 5000


class ProfileIn(BaseModel):
    """The student's academic standing.

    ``student_id`` is pseudonymous by contract. The API neither checks nor stores
    it; it exists so a prepared packet can be talked about without naming anyone.
    """

    model_config = ConfigDict(extra="forbid")

    student_id: str = Field(default="anon-0000", max_length=64)
    cgpa: float | None = Field(default=None, ge=0, le=10)
    attendance_excluding_bonus: float | None = Field(default=None, ge=0, le=100)
    attendance_excluding_bonus_and_duty_leave: float | None = Field(default=None, ge=0, le=100)
    year_of_study: int | None = Field(default=None, ge=1, le=6)
    programme_duration_years: int = Field(default=4, ge=1, le=6)
    current_term_number: int | None = Field(default=None, ge=1, le=12)
    active_backlogs: int | None = Field(default=None, ge=0, le=40)
    has_indiscipline_record: bool | None = None
    rpl_applications_this_term: int = Field(default=0, ge=0, le=10)
    passport_valid_months_beyond_stay: int | None = Field(default=None, ge=0, le=120)

    def to_domain(self) -> StudentProfile:
        """Convert to the frozen dataclass the rule engine reads."""
        return StudentProfile(**self.model_dump())


class AchievementIn(BaseModel):
    """One claimed achievement and whatever evidence has been supplied for it."""

    model_config = ConfigDict(extra="forbid")

    category: Category
    title: str = Field(default="", max_length=300)
    description: str = Field(default="", max_length=MAX_CLAIM_DESCRIPTION_CHARS)
    student_note: str = Field(default="", max_length=MAX_NOTE_CHARS)

    revenue_amount_inr: float | None = Field(default=None, ge=0)
    is_family_business_income: bool | None = None
    end_term_exam_appeared: bool | None = None

    stipend_amount_inr: float | None = Field(default=None, ge=0)
    duration_months: float | None = Field(default=None, ge=0)
    organization_tier: str | None = Field(default=None, max_length=64)
    seeks_duty_leave: bool = False

    seeks_full_course_equivalence: bool = False

    # Grade Upgradation. Free strings, not enums: an achievement type this build
    # does not know should reach the student as a flag naming the nine that are
    # graded, not as a 422 that says only "invalid".
    grade_up_route: str = Field(default="", max_length=64)
    grade_up_level: str = Field(default="", max_length=120)

    @field_validator("grade_up_level")
    @classmethod
    def _typed_level(cls, value: str) -> str:
        """A level may be typed by hand, so it is kept printable, single-spaced and short."""
        return clean_typed(value)

    community_service_hours: float | None = Field(default=None, ge=0)
    organization_has_80g_registration: bool | None = None
    has_geotagged_evidence: bool | None = None

    duty_leave_days_requested: float | None = Field(default=None, ge=0)
    is_competitive_exam: bool | None = None

    # Recognition of Prior Learning. A claim resting wholly on the academic record
    # has no document behind it, and the checklist must not ask for one.
    rests_on_academic_record: bool = False
    claimed_course_code: str = Field(default="", max_length=32)

    stay_duration_months: float | None = Field(default=None, ge=0)

    claim_date: date | None = None
    term_start_date: date | None = None
    last_teaching_day: date | None = None
    final_marksheet_issued: bool | None = None

    def to_domain(self) -> Achievement:
        """Convert to the frozen dataclass the rule engine reads."""
        return Achievement(**self.model_dump())


class PrepareRequest(BaseModel):
    """Everything the browser needs evaluated, in one round trip.

    One request rather than four keeps the interface free of a loading waterfall:
    eligibility, packet, review worklist and course suggestions all come back
    together, so the screen resolves in a single paint.
    """

    model_config = ConfigDict(extra="forbid")

    profile: ProfileIn = Field(default_factory=ProfileIn)
    achievement: AchievementIn
    supplied_document_codes: list[str] = Field(default_factory=list, max_length=100)
    # Requirements the student uploaded a file against, row by row. Most checklist
    # codes have no document type at all - a syllabus, an hours record, a business
    # registration - so without this the meter counts gaps no upload could close.
    # The row a file was attached to is the student's word, reported as such; the
    # server never treats it as verified.
    stated_document_codes: list[str] = Field(default_factory=list, max_length=100)
    include_mapping: bool = True
    mapping_top_k: int = Field(default=3, ge=1, le=10)


class SessionRequest(BaseModel):
    """Opening a session through the developer door: a role and a handle, no code.

    Served only when PORTAL_OPEN_SIGN_IN is set (tests, local debugging). Everyone
    else signs in at POST /api/login with a password - see ``LoginRequest``.
    """

    model_config = ConfigDict(extra="forbid")

    role: Role
    subject_id: str = Field(default="anon-0000", min_length=1, max_length=64)
    # Which nomination category a Category Incharge is signing in to hold. There
    # is one Incharge per category - the person holding Revenue Generation is not
    # the person holding Grade Upgradation - so an Incharge session is meaningless
    # without it. The store refuses a session that gets this wrong in either
    # direction: an Incharge without a category, or anyone else with one.
    category: Category | None = None


class LoginRequest(BaseModel):
    """Signing in: a login ID and the password chosen for this portal.

    No desk: the account the login ID names decides which one opens. The strings
    carry no constraints here, on purpose. A validation error from this layer
    repeats the value it refused, and the value may be a password; the routes check
    lengths and shapes themselves and never echo what was typed.
    """

    model_config = ConfigDict(extra="forbid")

    login_id: str = ""
    password: str = ""


class RegisterRequest(BaseModel):
    """A student creating their own account: a registration number and a password.

    Unconstrained for the same reason as ``LoginRequest``.
    """

    model_config = ConfigDict(extra="forbid")

    login_id: str = ""
    password: str = ""
    full_name: str = ""


class NameRequest(BaseModel):
    """A student giving their full name, on an account made before it was asked for."""

    model_config = ConfigDict(extra="forbid")

    full_name: str = ""


class ActivateRequest(BaseModel):
    """Choosing a password with the one-time setup code the Internal Team issued.

    How every staff account is first opened, and how any forgotten password is
    replaced. No desk, as for ``LoginRequest``, and unconstrained for the same reason.
    """

    model_config = ConfigDict(extra="forbid")

    login_id: str = ""
    setup_code: str = ""
    password: str = ""


class IdentityIn(BaseModel):
    """What the student states about themselves.

    Every field is optional and every one is bounded. This is not a profile and
    not a record: it is the smallest set that lets a reviewer tell whose
    nomination this is and reach them about it (design rules §11). Widening it
    needs a reason written down in ``workflow/identity.py``.

    Nothing here is verified by this system, which never reads UMS. ``photo`` is
    a data URI produced by /api/photo, which re-encodes whatever was uploaded.
    """

    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(default="", max_length=120)
    registration_number: str = Field(default="", max_length=32)
    programme: str = Field(default="", max_length=120)
    school: str = Field(default="", max_length=120)
    email: str = Field(default="", max_length=160)
    phone: str = Field(default="", max_length=32)
    # A 320px JPEG lands around 20-30 KB, which is ~40 KB of base64. The cap is
    # generous enough for that and far below anything a full photograph needs.
    photo: str = Field(default="", max_length=400_000)

    def to_domain(self) -> StudentIdentity:
        """Convert to the frozen dataclass the store holds."""
        return StudentIdentity(**self.model_dump())


class NotCheckedIn(BaseModel):
    """Why one page the issuer's site could check was not checked, as the student says.

    ``detail`` is required only for "Something else", and that is checked with the
    payload (src/verification/not_checked.py) so the student is told in words.
    """

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=64, pattern=r"^[0-9a-f]+$")
    reason: str = Field(max_length=32)
    detail: str = Field(default="", max_length=MAX_DETAIL_CHARS)

    @field_validator("reason")
    @classmethod
    def _a_listed_reason(cls, value: str) -> str:
        """One of the reasons the portal offers, never a free label."""
        if value not in REASONS:
            raise ValueError("not one of the listed reasons")
        return value


class GrantIn(BaseModel):
    """What the Standing Committee grants when it passes a nomination on.

    Checked for completeness with the move (src/workflow/grant.py), so a member is
    told in words what is missing.
    """

    model_config = ConfigDict(extra="forbid")

    exemption: str = Field(max_length=16)
    course: str = Field(default="", max_length=MAX_COURSE_CHARS)
    cas: list[int] = Field(default_factory=list, max_length=CA_COUNT)


# A badge or share link is a short address. Anything longer is not one.
MAX_GIVEN_LINK_CHARS = 2_048


class HeldLinkIn(BaseModel):
    """Check a page a draft already holds again, with a badge or share link if given.

    Empty is the common case: every automatic layer is run again on the held page.
    """

    model_config = ConfigDict(extra="forbid")

    link: str = Field(default="", max_length=MAX_GIVEN_LINK_CHARS)


class NominationRequest(BaseModel):
    """A prepared draft on its way into the store.

    ``payload`` is the whole prepared result - eligibility, packet, mapping,
    extractions - kept opaque here on purpose. The store records what the system
    prepared; it does not re-derive it, and re-validating every nested field at
    this boundary would only mean two places to change when a panel gains one.
    """

    model_config = ConfigDict(extra="forbid")

    category: Category
    title: str = Field(default="", max_length=300)
    # The claim's description, beside the title rather than inside ``payload``. The
    # payload is the prepared result and is sealed; this is the student's own text,
    # so the save route writes it into the payload itself (portal._description_into).
    # Before it travelled, nothing kept it: a reopened draft drafted it again from
    # the pages - or left it empty - and no reviewer ever read it.
    description: str = Field(default="", max_length=MAX_CLAIM_DESCRIPTION_CHARS)
    payload: dict = Field(default_factory=dict)
    identity: IdentityIn = Field(default_factory=lambda: IdentityIn())

    # The note travels as three explicit fields rather than inside `payload`,
    # because it is the one part of a draft the server refuses on its own terms:
    # a nomination reaches a reviewer with a note, in English, that the student
    # has seen. Opaque payload, checked note.
    student_note: str = Field(default="", max_length=MAX_NOTE_CHARS)
    student_note_english: str = Field(default="", max_length=MAX_NOTE_CHARS)
    # The scan points over the English. Optional by design: a short note has
    # none, and a rewrite that was discarded has none either.
    student_note_claims: list[str] = Field(default_factory=list, max_length=12)
    note_confirmed: bool = False
    # Why a page the issuer's site could check was not checked. Its own field, like
    # the note, so the server writes it into the payload after checking it.
    not_checked: list[NotCheckedIn] = Field(default_factory=list, max_length=40)


class NoteRewriteRequest(BaseModel):
    """One note on its way to be rewritten into English for the student to check."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(default="", max_length=MAX_NOTE_CHARS)


class ReadingFieldIn(BaseModel):
    """One field Stage A read, as the browser holds it."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=40)
    value: str | None = Field(default=None, max_length=300)


class SignedFactsIn(BaseModel):
    """The signed course, issuer and date ``/api/extract`` reported for this file.

    Sent back as it was served. Capped like every other field the browser returns,
    and read only by the claim drafter - see ``SignedFacts`` for why that round
    trip carries nothing this endpoint has to defend against.
    """

    model_config = ConfigDict(extra="forbid")

    issuer: str = Field(default="", max_length=120)
    course: str = Field(default="", max_length=300)
    issued_on: str = Field(default="", max_length=40)

    def to_domain(self) -> SignedFacts:
        """The drafter's own shape."""
        return SignedFacts(issuer=self.issuer, course=self.course, issued_on=self.issued_on)


class ReadingIn(BaseModel):
    """What was read from one uploaded file, sent back to draft a title from."""

    model_config = ConfigDict(extra="forbid")

    document_type: str = Field(default="", max_length=40)
    fields: list[ReadingFieldIn] = Field(default_factory=list, max_length=20)
    signed: SignedFactsIn | None = None

    def to_domain(self) -> Reading:
        """The drafter's own shape: field values by name."""
        return Reading(
            document_type=self.document_type,
            fields={field.name: field.value or "" for field in self.fields},
            signed=self.signed.to_domain() if self.signed is not None else None,
        )


class ClaimDraftRequest(BaseModel):
    """The readings of the files attached so far, for a suggested title and description."""

    model_config = ConfigDict(extra="forbid")

    category: Category
    readings: list[ReadingIn] = Field(default_factory=list, max_length=MAX_READINGS)


class CheckRequest(BaseModel):
    """A reviewer marking one check point as looked at, or clearing it.

    One boolean and nothing else. There is deliberately no note field: a check
    records that somebody looked, and anything a reviewer wants to say about a
    nomination belongs in the reason on an action, where the student sees it.
    """

    model_config = ConfigDict(extra="forbid")

    checked: bool


class ActionRequest(BaseModel):
    """Moving a nomination through the chain.

    ``confirm`` is required to be true by the route rather than defaulted, because
    design rules §2, rule 6 asks for explicit human confirmation on every terminal
    action, and a default of true would make the field decorative.
    """

    model_config = ConfigDict(extra="forbid")

    action: Action
    reason: str = Field(default="", max_length=2000)
    confirm: bool = False
    # The deadline a hold gives the student, or the new one an extension sets: a
    # date (2026-10-02, meaning the end of that day in India) or a full timestamp.
    # Refused on every other action by the store.
    hold_until: str = Field(default="", max_length=40)
    # Why a document that already backed an accepted nomination is being claimed
    # again. Empty is the normal case. A submission carrying such a document is
    # refused until this is filled in, and what is written here goes to the
    # reviewer - see ``reuse_block`` in portal.py for why it stops the student
    # rather than deciding against them.
    reuse_note: str = Field(default="", max_length=2000)
    # What a reviewer typed before pressing "Write it properly", when they did: the
    # few words the confirmed message was written from. Kept with that message so
    # the writer learns how this reviewer writes (src/committee/note_style.py).
    # Empty when they wrote the message themselves, and on every student move.
    note_from: str = Field(default="", max_length=MAX_NOTE)
    # On a student's send: reasons for pages the issuer's site could check and that
    # were not checked, given in the box that stopped the send. Kept with the draft
    # before the send is tried again (src/verification/not_checked.py).
    not_checked: list[NotCheckedIn] = Field(default_factory=list, max_length=40)
    # On the Committee's pass to the Category Incharge: which course, and how much of
    # it - the whole course, every CA or some of them (src/workflow/grant.py).
    # Refused on every other move.
    grant: GrantIn | None = None
