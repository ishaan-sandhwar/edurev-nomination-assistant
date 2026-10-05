"""Who a nomination belongs to, as far as a reviewer needs to know.

A Standing Committee cannot decide on "anon-0417". A benefit is granted to a
person, in a course, on a transcript, and a reviewer who has to open UMS in
another window to find out whose file this is has not been helped at all - which
is the friction design rules §11 says this project exists to remove.

So identity is shown. Three constraints shape how:

**It comes from the student, never from UMS.** Hard rule 4 forbids reading any
institutional system, and rule 5 forbids holding a credential that would let it.
The student fills this in on their own nomination, exactly as they state their
CGPA for an RPL claim. The system is a courier, not a source.

**It is labelled stated, never verified.** Nothing here has been checked against
anything. Presenting a self-supplied name as confirmed would be the same error as
presenting an extracted stipend as confirmed, and ``VERIFY_IN_UMS`` exists so the
reviewer is told exactly which fields to confirm and where.

**Only what verifying this nomination needs.** Not a profile, not a history, not
a record. The fields below identify the person and let a reviewer contact them.
There is deliberately no past-decision list: design rules §2 rule 8 keeps flags
attached to documents rather than to people, and a screen listing someone's
previous rejections beside a pending one is exactly the dossier that rule exists
to prevent.

The anonymisation rule in §5 is unaffected and still governs everything it
governed before: Stage D features stay banded, the audit log keeps the
pseudonymous actor id, and no field here is ever sent to a model.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any

# Fields a reviewer is told to confirm against UMS, in the order worth doing it.
# Named rather than implied: "check this in UMS" is only useful if it says which.
VERIFY_IN_UMS: tuple[tuple[str, str], ...] = (
    ("registration_number", "Registration number matches the student on record"),
    ("full_name", "Name matches that registration number"),
    ("programme", "Programme and school are current"),
    ("cgpa", "CGPA as recorded this term"),
    ("attendance", "Attendance as recorded this term"),
)

# Never widened without a reason written down. Each earns its place by being
# needed to identify the student or to reach them about this nomination.
LABELS: dict[str, str] = {
    "full_name": "Name",
    "registration_number": "Registration number",
    "programme": "Programme",
    "school": "School",
    "email": "Email",
    "phone": "Phone",
}


@dataclass(frozen=True)
class StudentIdentity:
    """What the student says about themselves, carried with their nomination.

    ``photo`` is a small JPEG data URI produced by the photo route, which
    re-encodes whatever was uploaded. Re-encoding is what removes EXIF, and a
    phone photograph carries GPS coordinates in EXIF - so this is not only a size
    measure.
    """

    full_name: str = ""
    registration_number: str = ""
    programme: str = ""
    school: str = ""
    email: str = ""
    phone: str = ""
    photo: str = ""

    @property
    def is_supplied(self) -> bool:
        """True once there is enough to identify anyone at all."""
        return bool(self.full_name.strip() or self.registration_number.strip())

    @property
    def display_name(self) -> str:
        """What to head the panel with when the name is missing."""
        return self.full_name.strip() or self.registration_number.strip() or "Not stated"

    def missing(self) -> list[str]:
        """Which identifying fields the student left blank.

        Reported as an incompleteness, never as a fault: a reviewer needs to know
        they will have to ask, and the student needs to know what to add.
        """
        return [
            LABELS[name]
            for name in ("full_name", "registration_number", "programme", "email")
            if not str(getattr(self, name, "")).strip()
        ]

    def to_json(self) -> dict[str, Any]:
        """The panel's payload, with the derived bits the browser would recompute."""
        payload = asdict(self)
        payload["is_supplied"] = self.is_supplied
        payload["display_name"] = self.display_name
        payload["missing"] = self.missing()
        return payload


# --------------------------------------------------------------------------
# Example records, for the demonstration only
#
# Typing six fields before anything else can be shown is the wrong first
# impression of a system whose whole argument is that it removes clerical work,
# and in a demonstration it is thirty seconds of watching somebody type.
#
# So the fields arrive filled. What has NOT changed is where they come from: this
# is a fixture in this repository, not a record read from UMS. Hard rule 4 forbids
# reading any institutional system and rule 5 forbids holding a credential that
# would let it, and neither is bent by putting example data in a dictionary. The
# portal labels these as an example and every field stays editable, because in
# production the student is still the source - there is no route by which this
# system could learn their registration number on its own, and pretending
# otherwise in a demonstration would misrepresent what was built.
#
# Keyed by the pseudonymous handle the sign-in screen suggests. A handle with no
# entry gets an empty form, which is the production path.
EXAMPLE_IDENTITIES: dict[str, StudentIdentity] = {
    "anon-0417": StudentIdentity(
        full_name="Ishaan Sandhwar",
        registration_number="12416912",
        programme="B.Tech CSE (AI & ML)",
        school="School of Computer Science and Engineering",
        email="ishaan.12416912@lpu.in",
        phone="+91 90000 00000",
    ),
    "anon-0418": StudentIdentity(
        full_name="Meera Krishnan",
        registration_number="12418804",
        programme="B.Tech ECE",
        school="School of Electronics and Electrical Engineering",
        email="meera.12418804@lpu.in",
        phone="+91 90000 00001",
    ),
}


# The academic standing the same worked example carries, kept apart from
# ``StudentIdentity`` on purpose: that dataclass is documented as holding no
# history of any kind, and a CGPA is history. Same seam, same swap - when the
# Division grants a read on UMS these come from the record instead of here.
#
# Only the fields UMS would actually hold. ``passport_valid_months_beyond_stay``
# is absent deliberately: no academic record carries it, the student is its only
# source, and a blank field is reported as "more information needed" rather than
# as ineligible - which is the four-state model the form is built around.
EXAMPLE_STANDING: dict[str, dict[str, object]] = {
    "anon-0417": {
        "cgpa": 7.6,
        "year_of_study": 3,
        "attendance_excluding_bonus": 78.0,
        "attendance_excluding_bonus_and_duty_leave": 72.0,
        "current_term_number": 6,
        "active_backlogs": 0,
        "has_indiscipline_record": False,
    },
    "anon-0418": {
        "cgpa": 6.8,
        "year_of_study": 2,
        "attendance_excluding_bonus": 71.0,
        "attendance_excluding_bonus_and_duty_leave": 66.0,
        "current_term_number": 4,
        "active_backlogs": 1,
        "has_indiscipline_record": False,
    },
}


# Which record the two functions below return, said wherever a comparison against
# it is reported. Today it is the fixture above, so every such line says "demo
# record". When the Division grants a read on UMS, the seam's body changes and so
# does this one constant - the badges, the settled points and the notes all flip
# with it, and no screen has to be edited on the day.
RECORD_SOURCE_DEMO = "demo"
RECORD_SOURCE_UMS = "ums"
RECORD_SOURCE: str = RECORD_SOURCE_DEMO

RECORD_LABELS: dict[str, str] = {
    RECORD_SOURCE_DEMO: "a sample record (UMS not connected yet)",
    RECORD_SOURCE_UMS: "the UMS record",
}


def record_source() -> str:
    """Where the seam's record comes from: "demo" until the Division grants a UMS read."""
    return RECORD_SOURCE


def record_label() -> str:
    """How a reviewer-facing line names that record, e.g. "checked against <this>"."""
    return RECORD_LABELS[RECORD_SOURCE]


def example_standing_for(subject_id: str) -> dict[str, object]:
    """The standing that goes with ``example_for``, or nothing for an unknown handle.

    Returning an empty mapping is the production path and the failure path at
    once: a handle with no fixture opens the form blank, which is what it did
    before this existed and what a refused or empty UMS lookup will do after.
    """
    return dict(EXAMPLE_STANDING.get((subject_id or "").strip(), {}))


# What a student's standing opens with when no record exists for them - which is
# every account a student creates for themselves until UMS is connected. Asked for
# on 5 October 2026, so nobody types six figures before they see the form.
#
# A starting point the student edits, sent to the form only. It is never the
# record side of a comparison (``example_standing_for`` is, and stays empty for
# these handles), so a student who leaves it unchanged is shown stating it - not
# matching a record nobody holds. Figures that clear the common published bars,
# so a first look at the form is not a page of refusals over numbers nobody typed.
DEFAULT_STANDING: dict[str, object] = {
    "cgpa": 8.0,
    "year_of_study": 3,
    "attendance_excluding_bonus": 80.0,
    "attendance_excluding_bonus_and_duty_leave": 75.0,
    "current_term_number": 5,
    "active_backlogs": 0,
    "has_indiscipline_record": False,
}


def starting_standing_for(subject_id: str) -> dict[str, object]:
    """The standing a student's form opens with: their record where one exists, else the default."""
    return example_standing_for(subject_id) or dict(DEFAULT_STANDING)


def example_for(subject_id: str) -> StudentIdentity:
    """The student's record, as far as this system can obtain one.

    **This is the seam.** It is the single place a student record enters the
    system, and it is deliberately one function returning one dataclass. When the
    Division grants a read on UMS, the body of this function is what changes -
    a lookup by registration number instead of a dictionary - and nothing that
    calls it moves. The API already returns whatever it produces; the portal
    already fills its form from that.

    Three things were arranged so that swap stays small:

    * **One caller boundary.** Only ``/api/session`` reads this, and it passes the
      result straight through. No other module reconstructs an identity.
    * **The empty case is already handled everywhere.** A handle with no record
      returns an empty ``StudentIdentity``, and the portal renders a blank form
      from it. A UMS lookup that finds nothing, times out, or is refused returns
      the same thing, so the failure path is the one already in use rather than a
      new one written on the day.
    * **Nothing downstream trusts it.** Whatever comes back is labelled stated and
      the reviewer confirms it in UMS regardless. That is required today because
      the source is a fixture, and it stays correct afterwards because a student
      may still edit the form.

    Until then the dictionary above is the source, and neither hard rule 4 nor
    rule 5 is bent by it: no institutional system is read and no credential is
    held. Whether that changes is the Division's decision, not this code's.
    """
    return EXAMPLE_IDENTITIES.get((subject_id or "").strip(), StudentIdentity())


def from_json(raw: Any) -> StudentIdentity:
    """Rebuild an identity from stored JSON, ignoring anything unrecognised.

    Closed by construction, like the extraction schema: a stored record cannot
    introduce a field the rest of the system does not expect.
    """
    if not isinstance(raw, dict):
        return StudentIdentity()
    known = {item.name for item in fields(StudentIdentity)}
    return StudentIdentity(
        **{key: str(value) for key, value in raw.items() if key in known and value is not None}
    )


def redaction_terms(identity: StudentIdentity) -> list[str]:
    """Names to hand the PII redactor before any text goes to a model.

    §5 asks for PII redaction before anything reaches a third-party API, and the
    redactor can only remove names it has been given - a name is not detectable
    by rule. Now that the system holds one, it should be passed in.
    """
    parts = [part for part in identity.full_name.split() if len(part) > 2]
    return [identity.full_name.strip(), *parts] if identity.full_name.strip() else []
