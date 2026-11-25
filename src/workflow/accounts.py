"""Who may sign in to this portal, and with what.

Everyone signs in on one form, with a login ID and a password chosen for this
portal, and the account decides which desk opens. Nobody chooses a desk: a login ID
belongs to exactly one account (it is the table's key), so it names one desk. How a
password comes to exist depends on the desk:

* **A student creates their own account** with a registration number and a password.
* **Every other desk is created by the Internal Team**, and the system hands the
  Internal Team a one-time setup code for it. The person uses that code once, under
  "Set up your account", to choose their password. Nobody can make themselves a Head
  of Department: a staff account exists only once the Internal Team has made it.
* **A forgotten password** goes the same way. The Internal Team issues a new setup
  code, which clears the old password and signs the account out everywhere.

Why passwords (design rules §2, rule 5, as changed on 24 September 2026): at
deployment the University connects this portal to UMS sign-in - a click from UMS,
and a sign-in page taking the UMS registration number and password - and that
connection is the University's to build. Until it exists the portal keeps accounts of
its own. A password here is never logged, never sent anywhere and never shown again;
it is stored only as a salted scrypt hash with its cost written beside it, so the
cost can be raised later without locking anybody out.

What else is worth knowing before reading the methods:

* **A password is 8 to 128 characters**, not the login ID and not one of the most
  common passwords. There are no rules about symbols or capitals: length is what
  makes a password hard to guess (NIST SP 800-63B).
* **A setup code has a fixed shape**, ``EDU-XXXX-XXXX``, is drawn by the system, is
  stored as a scrypt hash, is shown once and works once. The browser checks the
  shape before sending, so a password typed into the code box never leaves it.
* **Five wrong tries lock that device out of that login ID for fifteen minutes.**
  Wrong passwords and wrong setup codes count together. An unknown login ID gets
  the same answer and costs the same time as a real one, so the screen does not
  reveal which IDs exist.
* **One live session per account.** Signing in ends the account's other sessions,
  and the window left behind is told why (store.open_session, ``exclusive``).
* **Accounts are disabled, never deleted.** History names its reviewers by handle,
  and the account is what turns a handle into "Head of Department" for the desk
  that comes next. Dropping the row would erase who decided.
* **The handle stays the key.** ``subject_id`` is what every other table carries,
  and for a student it stays pseudonymous (design rules §5). A name is looked up
  from here only when a screen needs one, so the event log itself never holds one.

Why a reviewer's name is shown at all: the Category Incharge reads a nomination the
Standing Committee already passed, and "passed by the Head of Department" is the
same thing a signature on a paper file tells them today. It grants nothing and
decides nothing - the Incharge still makes and confirms their own decision
(design rules §2, rules 1 and 6).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import secrets
import sqlite3
import time
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from typing import Any

from src.eligibility.constants import CATEGORY_LABELS
from src.schemas import Category
from src.workflow import security_log
from src.workflow.models import ROLE_LABELS, Role
from src.workflow.server_key import keyed_digest
from src.workflow.store import Store, get_store

logger = logging.getLogger(__name__)

SCHEMA = """
-- One row per person who may sign in. Neither a password nor a setup code is ever
-- stored: only scrypt hashes, each with its own salt.
CREATE TABLE IF NOT EXISTS accounts (
    login_id        TEXT PRIMARY KEY,
    role            TEXT NOT NULL,
    -- The handle every other table carries. Unique, so one handle is one person.
    subject_id      TEXT NOT NULL UNIQUE,
    display_name    TEXT NOT NULL,
    designation     TEXT NOT NULL DEFAULT '',
    department      TEXT NOT NULL DEFAULT '',
    -- The one category a Category Incharge holds. Empty for every other role.
    category        TEXT NOT NULL DEFAULT '',
    -- The outstanding one-time setup code. Both empty once it has been used, and
    -- for a student who created their own account.
    code_salt       TEXT NOT NULL,
    code_hash       TEXT NOT NULL,
    code_issued_at  TEXT NOT NULL,
    -- "scrypt$N$r$p$salt$hash". Empty until the person chooses a password, and
    -- again after the Internal Team resets it.
    password_hash   TEXT NOT NULL DEFAULT '',
    password_set_at TEXT NOT NULL DEFAULT '',
    is_active       INTEGER NOT NULL DEFAULT 1,
    -- 1 while the account still signs in with its published demo code. Issuing a
    -- new code clears it, because the code is then no longer public.
    is_demo         INTEGER NOT NULL DEFAULT 0,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until    TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

-- Every change the Internal Team makes to an account, and every lockout. Never
-- holds a code, not even a wrong one.
CREATE TABLE IF NOT EXISTS account_audit (
    audit_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    login_id   TEXT NOT NULL,
    action     TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    actor_id   TEXT NOT NULL,
    detail     TEXT NOT NULL DEFAULT '',
    at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_account_audit_login ON account_audit(login_id);

-- One row per attempt that got as far as comparing a password or a setup code,
-- written BEFORE the comparison so that a burst of parallel attempts cannot all
-- pass the count together. `login_key` is a keyed hash of the login ID that was
-- typed, not the ID: an attempt against an ID nobody holds is counted exactly like
-- one against a real account, and what was typed in the ID box may be a password,
-- which must never be stored. `client` is the network address the request came
-- from. A student creating an account writes one row too, so that the number of
-- accounts one address creates can be capped.
CREATE TABLE IF NOT EXISTS login_attempts (
    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
    login_key  TEXT NOT NULL,
    client     TEXT NOT NULL,
    at         TEXT NOT NULL,
    -- pending while the secret is being compared, then failed or ok; registered
    -- for an account created. A cleared row no longer counts: a correct password
    -- or code clears its own address's failures.
    outcome    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_login_attempts_key ON login_attempts(login_key, at);
CREATE INDEX IF NOT EXISTS idx_login_attempts_client ON login_attempts(client, at);
"""

# Every setup code has this shape: a fixed prefix and two groups of four. Short
# enough to read out across a desk, and nothing like a password anybody already has.
ACCESS_CODE_SHAPE = re.compile(r"EDU-[A-Z0-9]{4}-[A-Z0-9]{4}")
# What an issued code is drawn from. No 0/O and no 1/I/L, so a code copied off a
# slip of paper or read aloud cannot be misread. 31 symbols, 8 of them: ~40 bits,
# which the lockout below turns into a search nobody finishes.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_BODY_LENGTH = 8
# A University registration number - a student's has 8 digits, a teacher's or a
# Head's fewer (30648) - or a short ID such as "hod.cse" for a test account.
LOGIN_ID_SHAPE = re.compile(r"[a-z0-9][a-z0-9._-]{2,39}")
# What a student may create an account under: a student's registration number, which
# has exactly 8 digits. Staff numbers are shorter and staff IDs may hold letters, so no
# student can claim a teacher's or a Head's number before the Internal Team adds them.
REGISTRATION_NUMBER_SHAPE = re.compile(r"[0-9]{8}")

# Wrong tries from one network address against one login ID before that address is
# locked out of that ID. Keyed on the pair, not the ID alone: a lock that any
# stranger can trigger is a way to keep the Head of Department out of the portal
# during a review, and "five wrong passwords" is all it would take.
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15
# Wrong tries against one login ID from every address together. Past this the ID is
# locked everywhere and the Internal Team is told: many addresses trying one ID is a
# distributed guess, and the per-address lock alone would let it continue.
MAX_FAILED_PER_ACCOUNT = 30
ACCOUNT_LOCK_MINUTES = 60
# Wrong tries from one address across every login ID. Past this the address is
# refused for a while whatever ID it names: that is someone trying IDs, not a
# person who mistyped their own.
MAX_FAILED_PER_CLIENT = 20
# Student accounts one address may create in an hour. High enough for a computer
# lab behind one campus address, low enough that claiming registration numbers in
# bulk is slow and shows in the security log.
MAX_REGISTRATIONS_PER_CLIENT = 30
REGISTRATION_WINDOW_MINUTES = 60
# Attempt rows older than this are deleted. Longer than every window above.
ATTEMPT_RETENTION_HOURS = 24

# Setup codes: scrypt at the interactive-login setting from the scrypt paper, about
# 16 MB and a few tens of milliseconds per check. A code is random, so this is
# plenty; the lockout does the rest.
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_LENGTH = 32
SALT_BYTES = 16

# Passwords are chosen by people, so they get the full cost. OWASP lists
# N=2^15, r=8, p=3 as equal in work to N=2^17, r=8, p=1 at a quarter of the memory:
# 32 MB and about a third of a second per check on the development laptop, so a
# crowd signing in at once does not run the server out of memory. The cost is
# stored with each hash, so raising it later re-hashes each password at its next
# successful sign-in instead of locking anybody out.
PASSWORD_SCHEME = "scrypt"
PASSWORD_COST = (2**15, 8, 3)
# Read at every hash, so the test suite can lower them for speed.
PASSWORD_SCRYPT_N, PASSWORD_SCRYPT_R, PASSWORD_SCRYPT_P = PASSWORD_COST
# Bounds on a stored cost before it is used, so a damaged row cannot ask the server
# for gigabytes.
MAX_STORED_N = 2**20
MAX_STORED_R = 32
MAX_STORED_P = 16
PASSWORD_MIN = 8
PASSWORD_MAX = 128
# The passwords tried first by anybody guessing, as the lowercase string compared.
# Short on purpose: the length rule already refuses most of the famous lists, and
# this catches the eight-character favourites, including the local ones.
COMMON_PASSWORDS = frozenset(
    {
        "00000000", "11111111", "11223344", "12121212", "12341234", "12344321",
        "12345678", "123456789", "1234567890", "123123123", "87654321", "987654321",
        "1q2w3e4r", "1qaz2wsx", "abc12345", "abcd1234", "abcdefgh", "asdf1234",
        "asdfghjk", "asdfghjkl", "baseball", "changeme", "computer", "dragon123",
        "football", "freedom1", "hello123", "iloveyou", "iloveyou1", "internet",
        "letmein1", "monkey123", "passw0rd", "password", "password1", "password12",
        "password123", "p@ssw0rd", "p@ssword", "princess", "qazwsx123", "qwerty12",
        "qwerty123", "qwertyui", "qwertyuiop", "starwars", "sunshine", "superman",
        "trustno1", "welcome1", "welcome123", "whatever", "zaq12wsx", "admin123",
        "student1", "student123", "india123", "india@123", "bharat123", "lpu12345",
        "lpu@1234", "lpu@12345", "lovely123", "lovely@123", "edurev123", "edurevolution",
        "ums12345", "ums@1234",
    }
)

MAX_NAME = 80
MAX_DEPARTMENT = 120

# Who sits on the Standing Committee. The designation is what the next desk reads,
# so it is one of a fixed set rather than free text.
COMMITTEE_DESIGNATIONS = ("Head of Department", "Faculty Member")
# Designations a Committee account may keep but no new one is given. The Head of
# School has a desk of their own now (Role.HOS); an account made before that keeps
# its designation, because its history was decided under it.
RETIRED_COMMITTEE_DESIGNATIONS = ("Head of School",)
# Every other role has exactly one designation, set here rather than typed.
FIXED_DESIGNATIONS: dict[Role, str] = {
    Role.STUDENT: "Student",
    Role.INCHARGE: "Category Incharge",
    Role.ADMIN: "Internal Team",
    Role.HOS: "Head of School",
    Role.COS: "Coordinator of School",
}
# Roles whose names another desk may be shown. A student's name reaches reviewers
# through the nomination's stated identity, not through here.
STAFF_ROLES = frozenset({Role.COMMITTEE, Role.INCHARGE, Role.ADMIN, Role.HOS, Role.COS})

NOT_A_CODE = (
    "A setup code looks like EDU-4K7P-Q9XM. It comes from the Internal Team; your "
    "password goes in the password box."
)
NO_MATCH = "That login ID and password do not match."
NO_CODE_MATCH = "That login ID and setup code do not match."
DEMO_SWITCHED_OFF = (
    "Demo accounts are switched off on this server. Ask the Internal Team for an "
    "account of your own."
)
ALREADY_REGISTERED = (
    "An account with this registration number already exists. Sign in instead, or "
    "ask the Internal Team to reset its password if it is yours and you cannot."
)

TOO_MANY_FROM_HERE = (
    "Too many attempts from this device. Wait {minutes} minute{plural} and try "
    "again, or ask the Internal Team for help."
)

DEMO_ENV = "PORTAL_DEMO_ACCOUNTS"
OPEN_SIGN_IN_ENV = "PORTAL_OPEN_SIGN_IN"
SYSTEM_ACTOR = "system"

# What PORTAL_DEMO_ACCOUNTS may say. Unset means off: a demo code is published in
# this file and in the README, so a server that forgot the switch must not be a
# server anyone can walk into as the Internal Team.
DEMO_OFF = "off"
DEMO_STUDENTS = "students"
DEMO_ALL = "all"


def demo_mode() -> str:
    """Which published demo accounts may sign in: off, students, or all.

    ``students`` is the setting for letting outsiders try the portal: they get the
    student desk, and every staff desk still needs a code the Internal Team issued.
    """
    raw = os.environ.get(DEMO_ENV, "").strip().lower()
    if raw in {"1", "true", "yes", "on", "all"}:
        return DEMO_ALL
    if raw in {"students", "student"}:
        return DEMO_STUDENTS
    return DEMO_OFF


def demo_accounts_enabled() -> bool:
    """Whether any published demo account may sign in. Off unless switched on."""
    return demo_mode() != DEMO_OFF


def demo_allows(role: Role) -> bool:
    """Whether a demo account holding this role may sign in under the current mode."""
    mode = demo_mode()
    return mode == DEMO_ALL or (mode == DEMO_STUDENTS and role is Role.STUDENT)


def open_sign_in_enabled() -> bool:
    """Whether the developer door - a role and a handle, no code - is served. Off unless set."""
    return os.environ.get(OPEN_SIGN_IN_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


# ---------------------------------------------------------------------------
# Codes
# ---------------------------------------------------------------------------


def normalise_code(raw: str) -> str | None:
    """The code in its canonical shape, or None when what was typed is not a code.

    Case and spaces are forgiven, and so are missing hyphens - "edu 4k7p q9xm" is a
    code typed on a phone. Anything else is not a code, and None is the whole answer:
    the caller refuses it without looking further.
    """
    folded = "".join(raw.split()).upper()
    if len(folded) == 3 + CODE_BODY_LENGTH and folded.startswith("EDU") and "-" not in folded:
        folded = f"{folded[:3]}-{folded[3:7]}-{folded[7:]}"
    return folded if ACCESS_CODE_SHAPE.fullmatch(folded) else None


def normalise_login_id(raw: str) -> str | None:
    """The login ID as stored (lower case, trimmed), or None when it cannot be one."""
    folded = raw.strip().lower()
    return folded if LOGIN_ID_SHAPE.fullmatch(folded) else None


def login_key(raw: str) -> str:
    """What a sign-in attempt is counted under: a keyed hash of the typed login ID.

    Whatever was typed, shaped like an ID or not, known or not. The hash is keyed
    with the server's secret, so the table of attempts cannot be turned back into
    the strings people typed by hashing guesses.
    """
    folded = " ".join(str(raw).split()).lower()[:120]
    return keyed_digest("login-attempt", folded)[:32]


def issue_code() -> str:
    """A fresh setup code from the unambiguous alphabet, drawn with ``secrets``."""
    body = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_BODY_LENGTH))
    return f"EDU-{body[:4]}-{body[4:]}"


def _digest(code: str, salt: bytes) -> bytes:
    """scrypt of one canonical code under one salt."""
    return hashlib.scrypt(
        code.encode("ascii"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=SCRYPT_LENGTH
    )


def _seal(code: str) -> tuple[str, str]:
    """A new salt and the hash of ``code`` under it, both hex, for storage."""
    salt = secrets.token_bytes(SALT_BYTES)
    return salt.hex(), _digest(code, salt).hex()


@cache
def _sealed_demo_code(code: str) -> tuple[str, str]:
    """A demo code's salt and hash, computed once per process.

    Demo codes are published, so reusing one salt per code within a process costs
    nothing - and it keeps a test suite that builds many databases from paying for
    twenty scrypt runs each time.
    """
    return _seal(code)


def _matches(code: str, salt_hex: str, hash_hex: str) -> bool:
    """Whether ``code`` hashes to the stored value. Constant time."""
    return hmac.compare_digest(_digest(code, bytes.fromhex(salt_hex)).hex(), hash_hex)


# Hashed against when the login ID does not exist, so that answer takes as long as
# a wrong code does. Random per process; it matches nothing.
_DUMMY_SALT = secrets.token_bytes(SALT_BYTES)


# ---------------------------------------------------------------------------
# Passwords
# ---------------------------------------------------------------------------


def _scrypt_memory(n: int, r: int) -> int:
    """The memory ceiling scrypt needs for this cost, with room to spare.

    OpenSSL refuses anything over 32 MB unless told otherwise, and the password cost
    needs exactly that much and a little more.
    """
    return 2 * 128 * r * n + (1 << 20)


def _password_digest(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    """scrypt of one normalised password under one salt and cost."""
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        dklen=SCRYPT_LENGTH,
        maxmem=_scrypt_memory(n, r),
    )


def normalise_password(raw: str) -> str:
    """The password as it is hashed: Unicode NFKC, as NIST SP 800-63B asks.

    Two keyboards can type the same character as different code points; without
    this, a password set on a phone could fail on a laptop.
    """
    return unicodedata.normalize("NFKC", raw)


def hash_password(password: str) -> str:
    """The stored form of a password: scheme, cost, salt and hash, joined by "$"."""
    salt = secrets.token_bytes(SALT_BYTES)
    n, r, p = PASSWORD_SCRYPT_N, PASSWORD_SCRYPT_R, PASSWORD_SCRYPT_P
    digest = _password_digest(normalise_password(password), salt, n, r, p)
    return f"{PASSWORD_SCHEME}${n}${r}${p}${salt.hex()}${digest.hex()}"


def _stored_cost(stored: str) -> tuple[int, int, int, bytes, str] | None:
    """The cost, salt and hash inside a stored password, or None when it is not one."""
    parts = stored.split("$")
    if len(parts) != 6 or parts[0] != PASSWORD_SCHEME:
        return None
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = bytes.fromhex(parts[4])
    except ValueError:
        return None
    sane = (
        1 < n <= MAX_STORED_N
        and n & (n - 1) == 0  # scrypt's N is a power of two
        and 0 < r <= MAX_STORED_R
        and 0 < p <= MAX_STORED_P
        and len(parts[5]) == 2 * SCRYPT_LENGTH
    )
    return (n, r, p, salt, parts[5]) if sane else None


def verify_password(password: str, stored: str) -> bool:
    """Whether ``password`` is the one ``stored`` was made from. Constant time."""
    cost = _stored_cost(stored)
    if cost is None:
        burn_password_time(password)
        return False
    n, r, p, salt, expected = cost
    digest = _password_digest(normalise_password(password), salt, n, r, p)
    return hmac.compare_digest(digest.hex(), expected)


def password_needs_rehash(stored: str) -> bool:
    """Whether a stored password was hashed at a cost other than today's."""
    cost = _stored_cost(stored)
    return cost is None or cost[:3] != (PASSWORD_SCRYPT_N, PASSWORD_SCRYPT_R, PASSWORD_SCRYPT_P)


def burn_password_time(password: str) -> None:
    """Spend what checking a real password costs, and match nothing.

    Used when there is no password to check - an unknown login ID, or an account
    whose password is not set yet - so that answer cannot be told apart from a
    wrong password by how long it took.
    """
    _password_digest(
        normalise_password(password)[: PASSWORD_MAX * 4],
        _DUMMY_SALT,
        PASSWORD_SCRYPT_N,
        PASSWORD_SCRYPT_R,
        PASSWORD_SCRYPT_P,
    )


def check_password(password: str, login_id: str) -> str:
    """The password as it will be hashed, or the rule it breaks.

    Length, not the login ID, not one of the most common passwords, and not a
    single character or two repeated. Nothing about symbols or capitals: those
    rules make passwords harder to remember, not harder to guess (NIST SP 800-63B).
    """
    normalised = normalise_password(password)
    if len(normalised) < PASSWORD_MIN or not normalised.strip():
        raise AccountValidationError(
            "password", f"A password needs at least {PASSWORD_MIN} characters."
        )
    if len(normalised) > PASSWORD_MAX:
        raise AccountValidationError(
            "password", f"A password can be at most {PASSWORD_MAX} characters."
        )
    folded = normalised.lower()
    typed_id = login_id.strip().lower()
    if len(typed_id) >= 4 and typed_id in folded:
        raise AccountValidationError(
            "password", "A password must not contain your registration number."
        )
    if folded in COMMON_PASSWORDS or len(set(folded)) <= 2:
        raise AccountValidationError(
            "password",
            "That password is one of the first anybody would try. Choose a longer or "
            "less common one - a short phrase works well.",
        )
    return normalised


# A student's full name, asked for when they create their account (5 October
# 2026: "fake names not allowed"). Nothing here can prove a name is someone's own -
# that is UMS's to say - but it can refuse what is plainly not a person's name: one
# word, digits, a placeholder, a keyboard run. Reviewers then compare it with the
# name printed on every certificate the student uploads (src/committee/names.py).
FULL_NAME_MIN = 5
FULL_NAME_MAX = 80
# Words that stand in for a name rather than being one.
PLACEHOLDER_NAMES: frozenset[str] = frozenset(
    {
        "abc", "abcd", "abcde", "admin", "anon", "anonymous", "asdf", "bar", "demo",
        "dummy", "example", "fake", "foo", "hello", "hi", "ipsum", "lorem", "na",
        "name", "nobody", "none", "null", "qwerty", "sample", "someone", "student",
        "surname", "test", "tester", "testing", "unknown", "user", "xyz", "xxx",
    }
)
_NAME_WORD = re.compile(r"^[^\W\d_]+(?:['\-][^\W\d_]+)*\.?$")
_KEYBOARD_RUNS = ("qwer", "wert", "asdf", "sdfg", "zxcv", "xcvb", "hjkl")
_VOWELS = set("aeiouy")

# The name as the student's Aadhaar card or University ID gives it (his word, 5
# October 2026) - only the name: no Aadhaar number or ID card is asked for or kept.
FULL_NAME_RULE = (
    "Give your full name as it is on your Aadhaar card or University ID - your first "
    "name and your surname, in letters."
)


def check_full_name(value: str) -> str:
    """A student's full name as it will be kept, or why it cannot be taken as one.

    Two words at least, each of them letters, two of them two letters or more - so
    "R. Sharma" is asked for the first name in full. Refused as plainly not a name:
    a placeholder word, a word with no vowel at all, the same letter three times
    running, a keyboard run, or the same word twice and nothing else. Typed in all
    capitals or all small letters, it is kept with capitals at the start of words.
    """
    name = " ".join((value or "").split())
    if len(name) < FULL_NAME_MIN or len(name) > FULL_NAME_MAX:
        raise AccountValidationError("full_name", FULL_NAME_RULE)
    words = name.split(" ")
    if len(words) < 2 or not all(_NAME_WORD.match(word) for word in words):
        raise AccountValidationError("full_name", FULL_NAME_RULE)
    letters = [re.sub(r"[^\w]", "", word).casefold() for word in words]
    if sum(len(word) >= 2 for word in letters) < 2:
        raise AccountValidationError(
            "full_name", "Write your first name and your surname in full, not as initials."
        )
    plainly_not = (
        any(word in PLACEHOLDER_NAMES for word in letters)
        or any(re.search(r"(.)\1\1", word) for word in letters)
        or any(run in word for word in letters for run in _KEYBOARD_RUNS)
        or any(len(word) >= 4 and word.isascii() and not set(word) & _VOWELS for word in letters)
        or len(set(letters)) == 1
    )
    if plainly_not:
        raise AccountValidationError(
            "full_name",
            "That does not look like a person's name. " + FULL_NAME_RULE,
        )
    if name.isupper() or name.islower():
        name = " ".join(word[:1].upper() + word[1:].lower() for word in words)
    return name


# ---------------------------------------------------------------------------
# What an account is
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Account:
    """One person who may sign in. Never carries a password, a code or their hashes."""

    login_id: str
    role: Role
    subject_id: str
    display_name: str
    designation: str
    department: str
    category: Category | None
    is_active: bool
    is_demo: bool
    failed_attempts: int
    locked_until: str
    code_issued_at: str
    created_at: str
    updated_at: str
    # Whether a password has been chosen, and when. False for a staff account the
    # Internal Team made that has not been activated yet, and after a reset.
    has_password: bool = False
    password_set_at: str = ""
    # Whether a setup code is waiting to be used.
    code_outstanding: bool = False

    def card(self) -> dict[str, Any]:
        """What another desk may be shown about this person."""
        return {
            "name": self.display_name,
            "designation": self.designation,
            "department": self.department,
            "is_demo": self.is_demo,
        }

    def locked(self, now: datetime | None = None) -> bool:
        """Whether wrong tries have locked this account for now."""
        return bool(self.locked_until) and self.locked_until > _stamp(now)

    def to_json(self) -> dict[str, Any]:
        """The Internal Team's view of the account. No password, code, hash or salt."""
        return {
            "login_id": self.login_id,
            "role": self.role.value,
            "role_label": ROLE_LABELS[self.role],
            "subject_id": self.subject_id,
            "display_name": self.display_name,
            "designation": self.designation,
            "department": self.department,
            "category": self.category.value if self.category else None,
            "category_label": CATEGORY_LABELS[self.category] if self.category else None,
            "is_active": self.is_active,
            "is_demo": self.is_demo,
            "locked": self.locked(),
            "locked_until": self.locked_until or None,
            "code_issued_at": self.code_issued_at or None,
            "code_outstanding": self.code_outstanding,
            "password_set": self.has_password,
            "password_set_at": self.password_set_at or None,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class AccountError(Exception):
    """Base for every refusal this module raises."""


class NotAnAccessCode(AccountError):
    """What was typed is not shaped like a setup code. It was not hashed or kept."""


class SignInRefused(AccountError):
    """Wrong password or code, unknown ID, disabled account or switched-off demo account."""


class AccountExists(AccountError):
    """A student tried to create an account under a registration number already taken."""


class LockedOut(AccountError):
    """Too many wrong tries. Carries when the lock lifts."""

    def __init__(self, until: str, *, from_here: bool = False) -> None:
        self.until = until
        self.from_here = from_here
        remaining = datetime.fromisoformat(until) - datetime.now(UTC)
        minutes = max(1, -(-int(remaining.total_seconds()) // 60))  # rounded up
        plural = "s" if minutes != 1 else ""
        if from_here:
            message = TOO_MANY_FROM_HERE.format(minutes=minutes, plural=plural)
        else:
            message = (
                f"Too many wrong tries for this login ID. Try again in {minutes} "
                f"minute{plural}, or ask the Internal Team for a new setup code."
            )
        super().__init__(message)


class AccountNotFound(AccountError, LookupError):
    """No account with that login ID."""


class AccountValidationError(AccountError, ValueError):
    """An account the directory will not create or keep, and which field is wrong."""

    def __init__(self, field: str, message: str) -> None:
        self.field = field
        super().__init__(message)


def _stamp(moment: datetime | None = None) -> str:
    """UTC, second precision, sortable as text. Same format the nomination store writes."""
    return (moment or datetime.now(UTC)).isoformat(timespec="seconds")


def _to_account(row: sqlite3.Row) -> Account:
    """One database row as an Account."""
    held = row["category"]
    return Account(
        login_id=row["login_id"],
        role=Role(row["role"]),
        subject_id=row["subject_id"],
        display_name=row["display_name"],
        designation=row["designation"],
        department=row["department"],
        category=Category(held) if held else None,
        is_active=bool(row["is_active"]),
        is_demo=bool(row["is_demo"]),
        failed_attempts=int(row["failed_attempts"]),
        locked_until=row["locked_until"],
        code_issued_at=row["code_issued_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        has_password=bool(row["password_hash"]),
        password_set_at=row["password_set_at"],
        code_outstanding=bool(row["code_hash"]),
    )


def _clean_text(value: str, field: str, *, required: bool, limit: int) -> str:
    """One line of text, trimmed, with no control characters, within its limit."""
    cleaned = " ".join(value.split())
    if required and len(cleaned) < 2:
        raise AccountValidationError(field, f"The {field.replace('_', ' ')} is required.")
    if len(cleaned) > limit:
        raise AccountValidationError(
            field, f"The {field.replace('_', ' ')} is longer than {limit} characters."
        )
    return cleaned


def validate_account(
    role: Role,
    display_name: str,
    designation: str,
    department: str,
    category: Category | None,
    *,
    kept_designation: str = "",
) -> tuple[str, str, str, Category | None]:
    """The fields as they will be stored, or the first thing wrong with them.

    The designation is fixed for every role but the Committee, where it is one of
    ``COMMITTEE_DESIGNATIONS`` - it is what the Category Incharge will read, so it
    cannot be free text. ``kept_designation`` is the one an existing account already
    holds: a retired designation stays valid on the account that has it, and is
    offered to nobody new. Only an Incharge carries a category, and an Incharge must.
    """
    # A student who created their own account gave only a registration number, so a
    # student's name may be empty; every staff account names its holder, because
    # the next desk reads that name.
    name = _clean_text(
        display_name, "display_name", required=role is not Role.STUDENT, limit=MAX_NAME
    )
    unit = _clean_text(department, "department", required=False, limit=MAX_DEPARTMENT)

    if role is Role.COMMITTEE:
        kept = designation == kept_designation and designation in RETIRED_COMMITTEE_DESIGNATIONS
        if designation not in COMMITTEE_DESIGNATIONS and not kept:
            message = (
                "A Standing Committee member is one of: "
                + ", ".join(COMMITTEE_DESIGNATIONS)
                + "."
            )
            if designation in RETIRED_COMMITTEE_DESIGNATIONS:
                message += " A Head of School has a desk of their own: add them as Head of School."
            raise AccountValidationError("designation", message)
        title = designation
    else:
        title = FIXED_DESIGNATIONS[role]

    if role is Role.INCHARGE and category is None:
        raise AccountValidationError(
            "category", "A Category Incharge holds exactly one category. Choose it."
        )
    if role is not Role.INCHARGE and category is not None:
        raise AccountValidationError(
            "category", f"Only a Category Incharge holds a category; {ROLE_LABELS[role]} does not."
        )
    return name, title, unit, category


# ---------------------------------------------------------------------------
# The published demo accounts
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DemoAccount:
    """One account seeded for demonstrations, with a code published in this file."""

    login_id: str
    role: Role
    subject_id: str
    display_name: str
    designation: str
    department: str
    access_code: str
    category: Category | None = None


CSE = "School of Computer Science and Engineering"

# Short tags for the Incharge demo codes, in the order the categories are declared.
_INCHARGE_TAGS: dict[Category, tuple[str, str]] = {
    Category.REVENUE_GENERATION: ("incharge.revenue", "REVN"),
    Category.RECOGNITION_OF_PRIOR_LEARNING: ("incharge.rpl", "RPLX"),
    Category.GRADE_UPGRADATION: ("incharge.grade", "GRAD"),
    Category.PROJECTS: ("incharge.projects", "PROJ"),
    Category.INTERNSHIP_BEYOND_CURRICULUM: ("incharge.internship", "INTN"),
    Category.NPTEL_MOOC: ("incharge.nptel", "NPTL"),
    Category.SEMESTER_ABROAD: ("incharge.abroad", "ABRD"),
    Category.ATTENDANCE_BENEFIT_10_PERCENT: ("incharge.attendance", "ATTN"),
    Category.DUTY_LEAVE: ("incharge.duty-leave", "DUTY"),
    Category.COMMUNITY_SERVICE: ("incharge.community", "CMTY"),
    Category.PENDING_SOCIAL_MEDIA_PRESENCE: ("incharge.social-media", "SOCL"),
    Category.PENDING_CO_CURRICULAR: ("incharge.co-curricular", "COCR"),
    Category.PENDING_EARN_EXTRA_CREDITS: ("incharge.extra-credits", "XCRD"),
}


def _incharge_handle(category: Category) -> str:
    """The handle a demo Incharge acts under.

    Grade Upgradation keeps ``incharge-01``, the handle the seeded precedents
    (scripts/seed_demo_nominations.py) were decided under, so their history names
    the same desk the demo signs in to.
    """
    if category is Category.GRADE_UPGRADATION:
        return "incharge-01"
    return f"incharge-{category.value.replace('_', '-')}"


# The names are placeholders, not real staff. The Internal Team can rename any of
# them from its panel before a demonstration; the account stays marked as a demo
# account for as long as it signs in with the code published here.
DEMO_ACCOUNTS: tuple[DemoAccount, ...] = (
    DemoAccount(
        "12416912", Role.STUDENT, "anon-0417", "Ishaan Sandhwar", "Student",
        "B.Tech CSE (AI & ML)", "EDU-DEMO-0417",
    ),
    DemoAccount(
        "12418804", Role.STUDENT, "anon-0418", "Meera Krishnan", "Student",
        "B.Tech ECE", "EDU-DEMO-0418",
    ),
    # sc-01 is the handle the seeded precedents were passed under.
    DemoAccount(
        "hod.cse", Role.COMMITTEE, "sc-01", "Dr. Neha Kapoor", "Head of Department",
        CSE, "EDU-DEMO-HOD1",
    ),
    # A second Head of Department, so a routing demonstration has somewhere else to
    # send a form (src/routing/): the electronics school's, for IoT and embedded work.
    DemoAccount(
        "hod.eee", Role.COMMITTEE, "sc-04", "Dr. Anil Bhatia", "Head of Department",
        "School of Electronics and Electrical Engineering", "EDU-DEMO-HOD2",
    ),
    DemoAccount(
        "hos.cse", Role.COMMITTEE, "sc-02", "Dr. Rajiv Menon", "Head of School",
        CSE, "EDU-DEMO-HOS1",
    ),
    DemoAccount(
        "faculty.cse", Role.COMMITTEE, "sc-03", "Mr. Arjun Mehta", "Faculty Member",
        CSE, "EDU-DEMO-FAC1",
    ),
    *(
        DemoAccount(
            login_id,
            Role.INCHARGE,
            _incharge_handle(category),
            f"{CATEGORY_LABELS[category]} Incharge",
            "Category Incharge",
            "",
            f"EDU-INCH-{tag}",
            category,
        )
        for category, (login_id, tag) in _INCHARGE_TAGS.items()
    ),
    DemoAccount(
        "team.admin", Role.ADMIN, "team-01", "Internal Team", "Internal Team",
        "Division of Academic Affairs", "EDU-DEMO-TEAM",
    ),
    # The two oversight desks, for the analytics demonstration (src/analytics/).
    # hos.cse above predates the Head of School's own desk and stays a Committee
    # account, because the seeded precedents were decided under it.
    DemoAccount(
        "head.school", Role.HOS, "hos-01", "Dr. Kavita Sharma", "Head of School",
        CSE, "EDU-DEMO-HOS2",
    ),
    DemoAccount(
        "coord.school", Role.COS, "cos-01", "Dr. Sandeep Gill", "Coordinator of School",
        CSE, "EDU-DEMO-COS1",
    ),
)

# The start of a new account's handle, by desk. The rest is random.
HANDLE_PREFIXES = {
    Role.STUDENT: "anon",
    Role.COMMITTEE: "sc",
    Role.INCHARGE: "incharge",
    Role.ADMIN: "team",
    Role.HOS: "hos",
    Role.COS: "cos",
}
_ROLE_ORDER = {
    Role.STUDENT: 0,
    Role.COMMITTEE: 1,
    Role.INCHARGE: 2,
    Role.HOS: 3,
    Role.COS: 4,
    Role.ADMIN: 5,
}


# ---------------------------------------------------------------------------
# The directory
# ---------------------------------------------------------------------------


class AccountDirectory:
    """Every read and write of accounts, on the nomination store's own connection."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self._connection.executescript(SCHEMA)
        self._add_password_columns()
        if demo_accounts_enabled():
            self.seed_demo()

    def _add_password_columns(self) -> None:
        """Bring an accounts table written before passwords up to date. Idempotent.

        Every existing account gets an empty password: its holder sets one with the
        setup code they already have, or with a new one from the Internal Team.
        Nothing else about the account changes.
        """
        present = {row["name"] for row in self._connection.execute("PRAGMA table_info(accounts)")}
        with self._connection:
            for column in ("password_hash", "password_set_at"):
                if column not in present:
                    logger.info("Adding the %s column to an existing accounts table.", column)
                    self._connection.execute(
                        f"ALTER TABLE accounts ADD COLUMN {column} TEXT NOT NULL DEFAULT ''"
                    )

    @property
    def _connection(self) -> sqlite3.Connection:
        """This thread's connection to the shared database."""
        return self.store.connection()

    def _audit(
        self, login_id: str, action: str, actor_role: str, actor_id: str, detail: str = ""
    ) -> None:
        """Append one audit row. The caller commits it with the change it records."""
        self._connection.execute(
            "INSERT INTO account_audit (login_id, action, actor_role, actor_id, detail, at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (login_id, action, actor_role, actor_id, detail, _stamp()),
        )

    # -- demo seeds --------------------------------------------------------

    def seed_demo(self) -> int:
        """Create whichever demo accounts are missing. Idempotent.

        A demo account that already exists is left exactly as it is - renamed,
        disabled or given a new code - so seeding never undoes the Internal Team's
        work. One whose handle is already taken by another account is skipped.
        """
        rows = self._connection.execute("SELECT login_id, subject_id FROM accounts").fetchall()
        taken_logins = {row["login_id"] for row in rows}
        taken_handles = {row["subject_id"] for row in rows}
        created = 0
        with self._connection:
            for item in DEMO_ACCOUNTS:
                if item.login_id in taken_logins or item.subject_id in taken_handles:
                    continue
                salt, digest = _sealed_demo_code(item.access_code)
                stamp = _stamp()
                self._connection.execute(
                    "INSERT INTO accounts (login_id, role, subject_id, display_name, designation,"
                    " department, category, code_salt, code_hash, code_issued_at, is_active,"
                    " is_demo, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, ?, ?)",
                    (
                        item.login_id, item.role.value, item.subject_id, item.display_name,
                        item.designation, item.department,
                        item.category.value if item.category else "",
                        salt, digest, stamp, stamp, stamp,
                    ),
                )
                self._audit(item.login_id, "seeded", SYSTEM_ACTOR, SYSTEM_ACTOR, "demo account")
                created += 1
        if created:
            logger.info("Seeded %d demo accounts.", created)
        return created

    # -- reads ---------------------------------------------------------------

    def get(self, login_id: str) -> Account | None:
        """The account with this login ID, or None."""
        folded = normalise_login_id(login_id)
        if folded is None:
            return None
        row = self._connection.execute(
            "SELECT * FROM accounts WHERE login_id = ?", (folded,)
        ).fetchone()
        return _to_account(row) if row else None

    def by_subject(self, subject_id: str, role: Role) -> Account | None:
        """The account behind a handle acting in a role, or None.

        Matched on both, because a session opened through the developer door can
        carry any handle in any role, and a Committee session typed as "anon-0417"
        is not the student of that name.
        """
        row = self._connection.execute(
            "SELECT * FROM accounts WHERE subject_id = ? AND role = ?", (subject_id, role.value)
        ).fetchone()
        return _to_account(row) if row else None

    def cards_for(
        self, actors: Iterable[tuple[Role, str]]
    ) -> dict[tuple[Role, str], dict[str, Any]]:
        """Name cards for a set of (role, handle) pairs, staff only, in one query."""
        wanted = {(role, handle) for role, handle in actors if role in STAFF_ROLES}
        if not wanted:
            return {}
        handles = sorted({handle for _, handle in wanted})
        marks = ",".join("?" * len(handles))
        rows = self._connection.execute(
            f"SELECT * FROM accounts WHERE subject_id IN ({marks})",  # noqa: S608
            handles,
        ).fetchall()
        cards = {}
        for row in rows:
            account = _to_account(row)
            if (account.role, account.subject_id) in wanted:
                cards[(account.role, account.subject_id)] = account.card()
        return cards

    def list_all(self) -> list[Account]:
        """Every account, by desk and then by name."""
        rows = self._connection.execute("SELECT * FROM accounts").fetchall()
        return sorted(
            (_to_account(row) for row in rows),
            key=lambda item: (_ROLE_ORDER[item.role], item.display_name.lower(), item.login_id),
        )

    def audit(self, login_id: str) -> list[dict[str, Any]]:
        """What has happened to one account, newest first."""
        rows = self._connection.execute(
            "SELECT action, actor_role, actor_id, detail, at FROM account_audit"
            " WHERE login_id = ? ORDER BY audit_id DESC",
            (login_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    # -- signing in ----------------------------------------------------------

    def authenticate(self, login_id: str, password: str, client: str = "") -> Account:
        """The account this password opens, or why it opens nothing.

        The attempt is counted first, and only then compared. Counting first is what
        makes the limits hold against a burst: fifty requests sent in the same
        instant are fifty rows, so the sixth one is refused before its password is
        ever looked at, where counting afterwards would have let all fifty through.
        An unknown login ID, and an account with no password yet, are counted and
        cost exactly what a wrong password does, so neither the answer, the time it
        took nor the lockout tells anyone which IDs exist.

        The account's own desk opens: nobody names one, so there is no wrong desk to
        be on and no answer that differs between desks.
        """
        where = security_log.clean(client, 64) or "unknown"
        key = login_key(login_id)
        account = self.get(login_id)
        attempt = self._reserve_attempt(key, where, account)

        matched = False
        stored = ""
        try:
            if account is not None:
                stored = self._secret_row(account)["password_hash"]
            if stored:
                matched = verify_password(password, stored)
            else:
                burn_password_time(password)
        finally:
            if not matched:
                self._record_failure(account, key, where, attempt)

        if not matched:
            raise SignInRefused(NO_MATCH)
        assert account is not None  # matched implies an account
        self._admit(account, attempt, key, where)

        if password_needs_rehash(stored):
            # Hashed at an older cost. Re-hash now, while the password is in hand;
            # compared against the stored value so a reset made meanwhile wins.
            with self._connection as connection:
                connection.execute(
                    "UPDATE accounts SET password_hash = ?"
                    " WHERE login_id = ? AND password_hash = ?",
                    (hash_password(password), account.login_id, stored),
                )
        return account

    def activate(
        self, login_id: str, setup_code: str, password: str, client: str = ""
    ) -> Account:
        """Choose a password with a one-time setup code, and return the account.

        How every staff account is first opened, and how anybody's forgotten password
        is replaced: the Internal Team issues the code, the person uses it here once.
        The new password is checked against the rules before anything is counted -
        breaking a rule says nothing about any account. The code's shape is checked
        next, so a password typed into the code box is refused before it is hashed,
        compared or written anywhere. Then the attempt is counted, against the same
        limits as passwords, and only then compared.

        The code is spent in the same write that sets the password, and that write
        names the code it matched: two requests racing with one code cannot both win.
        """
        chosen = check_password(password, login_id)
        code = normalise_code(setup_code)
        if code is None:
            raise NotAnAccessCode(NOT_A_CODE)

        where = security_log.clean(client, 64) or "unknown"
        key = login_key(login_id)
        account = self.get(login_id)
        attempt = self._reserve_attempt(key, where, account)

        matched = False
        spent = ""
        try:
            if account is not None:
                row = self._secret_row(account)
                spent = row["code_hash"]
                if spent:
                    matched = _matches(code, row["code_salt"], spent)
            if not spent:
                _digest(code, _DUMMY_SALT)  # the same cost as a wrong code
        finally:
            if not matched:
                self._record_failure(account, key, where, attempt)

        if not matched:
            raise SignInRefused(NO_CODE_MATCH)
        assert account is not None  # matched implies an account
        self._admit(account, attempt, key, where)

        sealed = hash_password(chosen)
        stamp = _stamp()
        with self._connection as connection:
            written = connection.execute(
                "UPDATE accounts SET password_hash = ?, password_set_at = ?, code_salt = '',"
                " code_hash = '', failed_attempts = 0, locked_until = '', updated_at = ?"
                " WHERE login_id = ? AND code_hash = ?",
                (sealed, stamp, stamp, account.login_id, spent),
            ).rowcount
            if written == 1:
                self._audit(
                    account.login_id, "password_set", account.role.value, account.subject_id,
                    "with a setup code",
                )
        if written != 1:
            raise SignInRefused(NO_CODE_MATCH)
        security_log.record(
            "password_set",
            severity=security_log.INFO,
            client=where,
            subject=f"{account.role.value}:{account.subject_id}",
            detail=f"{account.login_id} chose a password with a setup code",
        )
        return self._require(account.login_id)

    def register_student(
        self, login_id: str, password: str, client: str = "", full_name: str = ""
    ) -> Account:
        """Create a student's own account from a registration number and a password.

        Only a student's 8-digit registration number is accepted, so no staff
        number or ID can be claimed this way. Nothing here proves the number is the
        student's own - that proof is UMS's, and arrives when the University connects
        UMS sign-in. What this does instead: one address may create only so many
        accounts an hour, each creation is in the security log, and the Internal Team
        can reset an account whose rightful holder turns up.
        """
        typed = login_id.strip()
        if not REGISTRATION_NUMBER_SHAPE.fullmatch(typed):
            raise AccountValidationError(
                "login_id",
                "A student registration number has 8 digits, like 12416912. Staff "
                "accounts are added by the Internal Team.",
            )
        named = check_full_name(full_name)
        chosen = check_password(password, typed)
        where = security_log.clean(client, 64) or "unknown"

        # Cheap refusals first, before a third of a second goes on hashing. Both are
        # asked again inside the write below, which is the answer that counts.
        with self._connection as connection:
            self._refuse_registration(connection, typed, where)
        sealed = hash_password(chosen)

        stamp = _stamp()
        connection = self._begin_immediate()
        try:
            self._refuse_registration(connection, typed, where)
            handle = self._new_handle(Role.STUDENT)
            connection.execute(
                "INSERT INTO accounts (login_id, role, subject_id, display_name, designation,"
                " department, category, code_salt, code_hash, code_issued_at, password_hash,"
                " password_set_at, is_active, is_demo, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, '', '', '', '', '', ?, ?, 1, 0, ?, ?)",
                (
                    typed, Role.STUDENT.value, handle, named, FIXED_DESIGNATIONS[Role.STUDENT],
                    sealed, stamp, stamp, stamp,
                ),
            )
            connection.execute(
                "INSERT INTO login_attempts (login_key, client, at, outcome)"
                " VALUES (?, ?, ?, 'registered')",
                (login_key(typed), where, stamp),
            )
            self._audit(
                typed, "registered", Role.STUDENT.value, handle, "created their own account"
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        security_log.record(
            "account_registered",
            severity=security_log.INFO,
            client=where,
            subject=f"{Role.STUDENT.value}:{handle}",
            detail="a student created their own account",
        )
        return self._require(typed)

    def name_student(self, subject_id: str, full_name: str) -> Account:
        """Give a student's own account its full name, checked as at registration.

        For accounts made before a name was asked for: they reach nothing in the
        portal until it is given. Only the student's own name, on their own account.
        """
        account = self.by_subject(subject_id, Role.STUDENT)
        if account is None:
            raise AccountNotFound("No student account holds this session.")
        named = check_full_name(full_name)
        if named == account.display_name:
            return account
        with self._connection:
            self._connection.execute(
                "UPDATE accounts SET display_name = ?, updated_at = ? WHERE login_id = ?",
                (named, _stamp(), account.login_id),
            )
            self._audit(
                account.login_id, "named", Role.STUDENT.value, subject_id,
                "gave their full name",
            )
        return self._require(account.login_id)

    def _refuse_registration(
        self, connection: sqlite3.Connection, login_id: str, client: str
    ) -> None:
        """Raise when this address has created its hour's accounts, or the ID is taken."""
        now = datetime.now(UTC)
        until = self._lock_from(
            connection,
            "SELECT at FROM login_attempts WHERE client = ? AND outcome = 'registered'"
            " AND at > ? ORDER BY at DESC LIMIT 1 OFFSET ?",
            (client, _stamp(now - timedelta(minutes=REGISTRATION_WINDOW_MINUTES)),
             MAX_REGISTRATIONS_PER_CLIENT - 1),
            timedelta(minutes=REGISTRATION_WINDOW_MINUTES),
        )
        if until is not None:
            raise LockedOut(until, from_here=True)
        taken = connection.execute(
            "SELECT 1 FROM accounts WHERE login_id = ?", (login_id,)
        ).fetchone()
        if taken is not None:
            raise AccountExists(ALREADY_REGISTERED)

    def _secret_row(self, account: Account) -> sqlite3.Row:
        """The stored hashes behind one account, read at the moment of comparing."""
        return self._connection.execute(
            "SELECT code_salt, code_hash, password_hash FROM accounts WHERE login_id = ?",
            (account.login_id,),
        ).fetchone()

    def _admit(self, account: Account, attempt: int, key: str, client: str) -> None:
        """Let a matched secret through, or say why the account still may not enter.

        A disabled account gets the same answer as a wrong secret. A demo account on
        a server with demo accounts switched off is told so. Anything that gets
        through clears this address's wrong tries - other addresses' stay counted:
        somebody else guessing is not answered by this person signing in.
        """
        if not account.is_active:
            self._settle(attempt, "refused")
            raise SignInRefused(NO_MATCH)
        if account.is_demo and not demo_allows(account.role):
            self._settle(attempt, "refused")
            raise SignInRefused(DEMO_SWITCHED_OFF)
        with self._connection as connection:
            connection.execute(
                "UPDATE login_attempts SET outcome = 'ok' WHERE attempt_id = ?", (attempt,)
            )
            connection.execute(
                "UPDATE login_attempts SET outcome = 'cleared'"
                " WHERE login_key = ? AND client = ? AND outcome = 'failed'",
                (key, client),
            )
            connection.execute(
                "UPDATE accounts SET failed_attempts = 0 WHERE login_id = ?",
                (account.login_id,),
            )

    # -- counting attempts ----------------------------------------------------

    def _begin_immediate(self) -> sqlite3.Connection:
        """This thread's connection, inside a write transaction taken now.

        IMMEDIATE takes the database's write lock at BEGIN rather than at the first
        write, so two attempts cannot both read a count of four and both go ahead.
        """
        connection = self._connection
        if connection.in_transaction:  # pragma: no cover - every method commits its own
            connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        return connection

    def _reserve_attempt(self, key: str, client: str, account: Account | None) -> int:
        """Write a pending attempt and return its id, or raise LockedOut first.

        Three limits, each a count of wrong tries (a pending attempt counts as one
        until it is settled): this address against this login ID, this login ID
        from everywhere, and this address against every login ID.
        """
        now = datetime.now(UTC)
        stamp = _stamp(now)
        counted = "outcome IN ('pending', 'failed')"
        connection = self._begin_immediate()
        try:
            self._prune_attempts(connection, now)
            if account is not None:
                held = connection.execute(
                    "SELECT locked_until FROM accounts WHERE login_id = ?", (account.login_id,)
                ).fetchone()
                if held is not None and held["locked_until"] > stamp:
                    raise LockedOut(held["locked_until"])

            pair_lock = self._lock_from(
                connection,
                f"SELECT at FROM login_attempts WHERE login_key = ? AND client = ?"
                f" AND at > ? AND {counted} ORDER BY at DESC LIMIT 1 OFFSET ?",
                (key, client, _stamp(now - timedelta(minutes=LOCKOUT_MINUTES)),
                 MAX_FAILED_ATTEMPTS - 1),
                timedelta(minutes=LOCKOUT_MINUTES),
            )
            if pair_lock is not None:
                raise LockedOut(pair_lock)

            everywhere = self._lock_from(
                connection,
                f"SELECT at FROM login_attempts WHERE login_key = ?"
                f" AND at > ? AND {counted} ORDER BY at DESC LIMIT 1 OFFSET ?",
                (key, _stamp(now - timedelta(minutes=ACCOUNT_LOCK_MINUTES)),
                 MAX_FAILED_PER_ACCOUNT - 1),
                timedelta(minutes=ACCOUNT_LOCK_MINUTES),
            )
            if everywhere is not None:
                raise LockedOut(everywhere)

            from_here = self._lock_from(
                connection,
                f"SELECT at FROM login_attempts WHERE client = ?"
                f" AND at > ? AND {counted} ORDER BY at DESC LIMIT 1 OFFSET ?",
                (client, _stamp(now - timedelta(minutes=LOCKOUT_MINUTES)),
                 MAX_FAILED_PER_CLIENT - 1),
                timedelta(minutes=LOCKOUT_MINUTES),
            )
            if from_here is not None:
                raise LockedOut(from_here, from_here=True)

            cursor = connection.execute(
                "INSERT INTO login_attempts (login_key, client, at, outcome)"
                " VALUES (?, ?, ?, 'pending')",
                (key, client, stamp),
            )
            connection.commit()
            return int(cursor.lastrowid)
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _lock_from(
        connection: sqlite3.Connection, query: str, parameters: tuple, window: timedelta
    ) -> str | None:
        """When a lock lifts, or None when the limit behind ``query`` is not reached.

        ``query`` selects the Nth most recent counted failure. If there is one, N
        failures fall inside the window, and the lock lasts until that one ages out.
        """
        row = connection.execute(query, parameters).fetchone()
        if row is None:
            return None
        return _stamp(datetime.fromisoformat(row["at"]) + window)

    _last_prune: float = 0.0

    def _prune_attempts(self, connection: sqlite3.Connection, now: datetime) -> None:
        """Delete attempt rows past every window, at most once a minute."""
        moment = time.monotonic()
        if moment - AccountDirectory._last_prune < 60:
            return
        AccountDirectory._last_prune = moment
        connection.execute(
            "DELETE FROM login_attempts WHERE at < ?",
            (_stamp(now - timedelta(hours=ATTEMPT_RETENTION_HOURS)),),
        )

    def _settle(self, attempt: int, outcome: str) -> None:
        """Record how one attempt ended."""
        with self._connection as connection:
            connection.execute(
                "UPDATE login_attempts SET outcome = ? WHERE attempt_id = ?", (outcome, attempt)
            )

    def _record_failure(
        self, account: Account | None, key: str, client: str, attempt: int
    ) -> None:
        """Count one wrong password or code, and say so when it reaches a limit.

        The counts that decide are the attempt rows. What is written here besides is
        what a person reads: the account's audit history, and the security log.
        """
        now = datetime.now(UTC)
        pair_since = _stamp(now - timedelta(minutes=LOCKOUT_MINUTES))
        account_since = _stamp(now - timedelta(minutes=ACCOUNT_LOCK_MINUTES))
        with self._connection as connection:
            connection.execute(
                "UPDATE login_attempts SET outcome = 'failed' WHERE attempt_id = ?", (attempt,)
            )
            pair = connection.execute(
                "SELECT count(*) FROM login_attempts WHERE login_key = ? AND client = ?"
                " AND at > ? AND outcome IN ('pending', 'failed')",
                (key, client, pair_since),
            ).fetchone()[0]
            everywhere = connection.execute(
                "SELECT count(*) FROM login_attempts WHERE login_key = ?"
                " AND at > ? AND outcome IN ('pending', 'failed')",
                (key, account_since),
            ).fetchone()[0]
            from_here = connection.execute(
                "SELECT count(*) FROM login_attempts WHERE client = ?"
                " AND at > ? AND outcome IN ('pending', 'failed')",
                (client, pair_since),
            ).fetchone()[0]

            if account is not None:
                connection.execute(
                    "UPDATE accounts SET failed_attempts = failed_attempts + 1 WHERE login_id = ?",
                    (account.login_id,),
                )
                if pair == MAX_FAILED_ATTEMPTS:
                    until = _stamp(now + timedelta(minutes=LOCKOUT_MINUTES))
                    self._audit(
                        account.login_id, "locked", SYSTEM_ACTOR, SYSTEM_ACTOR,
                        f"{MAX_FAILED_ATTEMPTS} wrong tries from {client}; locked there "
                        f"until {until}",
                    )
                if everywhere == MAX_FAILED_PER_ACCOUNT:
                    until = _stamp(now + timedelta(minutes=ACCOUNT_LOCK_MINUTES))
                    connection.execute(
                        "UPDATE accounts SET locked_until = ? WHERE login_id = ?",
                        (until, account.login_id),
                    )
                    self._audit(
                        account.login_id, "locked", SYSTEM_ACTOR, SYSTEM_ACTOR,
                        f"{MAX_FAILED_PER_ACCOUNT} wrong tries from several addresses; "
                        f"locked everywhere until {until}",
                    )

        who = account.login_id if account is not None else "an unknown login ID"
        if pair == MAX_FAILED_ATTEMPTS:
            security_log.record(
                "sign_in_locked", client=client, subject=who,
                detail=f"{MAX_FAILED_ATTEMPTS} wrong tries for {who} from this address",
            )
        if everywhere == MAX_FAILED_PER_ACCOUNT:
            security_log.record(
                "account_locked", severity=security_log.CRITICAL, client=client, subject=who,
                detail=f"{MAX_FAILED_PER_ACCOUNT} wrong tries for {who} from several addresses "
                "within an hour: a distributed guess. Locked everywhere; a new setup code "
                "lifts it.",
            )
        if from_here == MAX_FAILED_PER_CLIENT:
            security_log.record(
                "address_throttled", severity=security_log.CRITICAL, client=client,
                detail=f"{MAX_FAILED_PER_CLIENT} wrong tries from this address across login IDs",
            )
        if pair < MAX_FAILED_ATTEMPTS:
            security_log.record(
                "sign_in_failed", severity=security_log.INFO, client=client, subject=who,
                detail=f"a wrong password or code for {who}",
            )

    # -- the Internal Team's changes ---------------------------------------

    def create(
        self,
        *,
        role: Role,
        login_id: str,
        display_name: str,
        designation: str = "",
        department: str = "",
        category: Category | None = None,
        actor_id: str,
    ) -> tuple[Account, str]:
        """Add a person and issue their one-time setup code, returned once, here.

        The account has no password until its holder uses the code to choose one.
        """
        folded = normalise_login_id(login_id)
        if folded is None:
            raise AccountValidationError(
                "login_id",
                "A login ID is 3 to 40 letters, digits, dots, dashes or underscores - "
                "a registration number or a short staff ID such as hod.cse.",
            )
        name, title, unit, held = validate_account(
            role, display_name, designation, department, category
        )
        if self.get(folded) is not None:
            raise AccountValidationError("login_id", f"The login ID {folded} is already in use.")
        if held is not None:
            holder = self._active_incharge(held)
            if holder is not None:
                raise AccountValidationError(
                    "category",
                    f"{holder.display_name} ({holder.login_id}) already holds this category. "
                    "There is one Incharge per category: disable that account first.",
                )

        code = issue_code()
        salt, digest = _seal(code)
        handle = self._new_handle(role)
        stamp = _stamp()
        with self._connection:
            self._connection.execute(
                "INSERT INTO accounts (login_id, role, subject_id, display_name, designation,"
                " department, category, code_salt, code_hash, code_issued_at, is_active,"
                " is_demo, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?)",
                (
                    folded, role.value, handle, name, title, unit,
                    held.value if held else "", salt, digest, stamp, stamp, stamp,
                ),
            )
            self._audit(
                folded, "created", Role.ADMIN.value, actor_id, f"{ROLE_LABELS[role]}: {name}"
            )
        account = self.get(folded)
        assert account is not None  # written in the transaction above
        return account, code

    def update(
        self,
        login_id: str,
        *,
        display_name: str | None = None,
        designation: str | None = None,
        department: str | None = None,
        actor_id: str,
    ) -> Account:
        """Change a name, designation or department. Role and category never change.

        An Incharge moving to another category, or a student becoming staff, is a
        different account: the old one's history must keep meaning what it meant.
        """
        account = self._require(login_id)
        name, title, unit, _ = validate_account(
            account.role,
            account.display_name if display_name is None else display_name,
            account.designation if designation is None else designation,
            account.department if department is None else department,
            account.category,
            kept_designation=account.designation,
        )
        changes = [
            (column, before, after)
            for column, before, after in (
                ("display_name", account.display_name, name),
                ("designation", account.designation, title),
                ("department", account.department, unit),
            )
            if before != after
        ]
        if not changes:
            return account
        with self._connection:
            for column, before, after in changes:
                self._connection.execute(
                    f"UPDATE accounts SET {column} = ?, updated_at = ? WHERE login_id = ?",  # noqa: S608
                    (after, _stamp(), account.login_id),
                )
                self._audit(
                    account.login_id, "updated", Role.ADMIN.value, actor_id,
                    f"{column}: {before} -> {after}",
                )
        return self._require(account.login_id)

    def reissue(self, login_id: str, *, actor_id: str) -> tuple[Account, str]:
        """Reset an account: a new setup code, no password, no lock, no open session.

        What the Internal Team does for a forgotten password, a lost setup code, or an
        account somebody else has been using. The new code is returned once; the
        holder uses it to choose a new password. A demo account stops being one here:
        its code is no longer the published one.
        """
        account = self._require(login_id)
        code = issue_code()
        salt, digest = _seal(code)
        stamp = _stamp()
        with self._connection:
            self._connection.execute(
                "UPDATE accounts SET code_salt = ?, code_hash = ?, code_issued_at = ?,"
                " password_hash = '', password_set_at = '', is_demo = 0,"
                " failed_attempts = 0, locked_until = '', updated_at = ?"
                " WHERE login_id = ?",
                (salt, digest, stamp, stamp, account.login_id),
            )
            # Every lock on this ID lifts with the old password: whatever was being
            # guessed no longer opens anything.
            self._connection.execute(
                "DELETE FROM login_attempts WHERE login_key = ? AND outcome != 'registered'",
                (login_key(account.login_id),),
            )
            self._close_sessions(account)
            self._audit(account.login_id, "code_issued", Role.ADMIN.value, actor_id)
        return self._require(account.login_id), code

    def set_active(self, login_id: str, active: bool, *, actor_id: str) -> Account:
        """Enable or disable an account. Disabling ends its open sessions at once.

        The Internal Team cannot disable its own account, nor the last active one,
        because either would leave nobody able to issue a code.
        """
        account = self._require(login_id)
        if account.is_active == active:
            return account
        if not active and account.role is Role.ADMIN:
            if account.subject_id == actor_id:
                raise AccountValidationError("is_active", "You cannot disable your own account.")
            others = [
                item for item in self.list_all()
                if item.role is Role.ADMIN and item.is_active and item.login_id != account.login_id
            ]
            if not others:
                raise AccountValidationError(
                    "is_active", "This is the last active Internal Team account."
                )
        if active and account.category is not None:
            holder = self._active_incharge(account.category)
            if holder is not None and holder.login_id != account.login_id:
                raise AccountValidationError(
                    "is_active",
                    f"{holder.display_name} ({holder.login_id}) already holds this category.",
                )
        with self._connection:
            self._connection.execute(
                "UPDATE accounts SET is_active = ?, updated_at = ? WHERE login_id = ?",
                (1 if active else 0, _stamp(), account.login_id),
            )
            if not active:
                self._close_sessions(account)
            self._audit(
                account.login_id, "enabled" if active else "disabled", Role.ADMIN.value, actor_id
            )
        return self._require(account.login_id)

    def open_demo_codes(self) -> list[Account]:
        """Active demo accounts that still hold the setup code published in the README.

        Whoever has read the README or this file can choose such an account's password
        and take its desk, from anywhere the server can be reached. An account whose
        holder already chose a password is not here: its code was spent when they did.
        """
        return [
            account
            for account in self.list_all()
            if account.is_demo and account.is_active and account.code_outstanding
        ]

    def close_demo_codes(
        self, *, actor_id: str
    ) -> tuple[list[Account], list[tuple[Account, str]], list[Account]]:
        """Disable every demo account still holding its published code, and spend the code.

        Returns three lists. The accounts disabled. Any account given a fresh code
        instead: the last active Internal Team account cannot be disabled
        (``set_active``), so it gets a code nobody has read, to be shown once. And the
        demo accounts that were already disabled, whose published code is withdrawn
        too: disabling alone left the code in place, so enabling the desk again later
        opened it to whoever had read the README (25 November 2026). A desk opened
        again needs a code issued for it. An account whose holder chose a password
        keeps working - choosing one spends the code, so none is held there - and an
        account that is not a demo account is never looked at.
        """
        closed: list[Account] = []
        reset: list[tuple[Account, str]] = []
        withdrawn: list[Account] = []
        for account in self.list_all():
            if not (account.is_demo and account.code_outstanding):
                continue
            if not account.is_active or account.has_password:
                # Closed already, or in use: it stays as it is, and only the published
                # code stops working.
                withdrawn.append(self._withdraw_demo_code(account, actor_id))
                continue
            try:
                self.set_active(account.login_id, False, actor_id=actor_id)
            except AccountValidationError:
                reset.append(self.reissue(account.login_id, actor_id=actor_id))
                continue
            closed.append(self._withdraw_demo_code(account, actor_id))
        return closed, reset, withdrawn

    def _withdraw_demo_code(self, account: Account, actor_id: str) -> Account:
        """Spend a demo account's published setup code without choosing a password."""
        with self._connection:
            self._connection.execute(
                "UPDATE accounts SET code_salt = '', code_hash = '', updated_at = ?"
                " WHERE login_id = ? AND is_demo = 1",
                (_stamp(), account.login_id),
            )
            self._audit(
                account.login_id, "code_withdrawn", Role.ADMIN.value, actor_id,
                "the published demo code",
            )
        return self._require(account.login_id)

    # -- helpers -------------------------------------------------------------

    def _require(self, login_id: str) -> Account:
        """The account, or AccountNotFound."""
        account = self.get(login_id)
        if account is None:
            raise AccountNotFound(f"No account with the login ID {login_id}.")
        return account

    def _active_incharge(self, category: Category) -> Account | None:
        """The active account holding this category, if there is one."""
        row = self._connection.execute(
            "SELECT * FROM accounts WHERE role = ? AND category = ? AND is_active = 1",
            (Role.INCHARGE.value, category.value),
        ).fetchone()
        return _to_account(row) if row else None

    def _new_handle(self, role: Role) -> str:
        """A handle no account holds yet. Random, so a student's cannot be derived."""
        prefix = HANDLE_PREFIXES[role]
        while True:
            handle = f"{prefix}-{secrets.token_hex(3)}"
            taken = self._connection.execute(
                "SELECT 1 FROM accounts WHERE subject_id = ?", (handle,)
            ).fetchone()
            if taken is None:
                return handle

    def _close_sessions(self, account: Account) -> None:
        """End every open session this account holds. Inside the caller's transaction."""
        self._connection.execute(
            "DELETE FROM sessions WHERE role = ? AND subject_id = ?",
            (account.role.value, account.subject_id),
        )


_directory: AccountDirectory | None = None


def get_accounts() -> AccountDirectory:
    """The process-wide directory, bound to the current nomination store.

    Rebuilt when the store is swapped, which is what a test does, so the directory
    never reads a database nobody else is writing to.
    """
    global _directory
    store = get_store()
    if _directory is None or _directory.store is not store:
        _directory = AccountDirectory(store)
    return _directory


__all__ = [
    "ACCESS_CODE_SHAPE",
    "COMMITTEE_DESIGNATIONS",
    "DEMO_ACCOUNTS",
    "LOCKOUT_MINUTES",
    "MAX_FAILED_ATTEMPTS",
    "NOT_A_CODE",
    "NO_MATCH",
    "STAFF_ROLES",
    "Account",
    "AccountDirectory",
    "AccountError",
    "AccountNotFound",
    "AccountValidationError",
    "LockedOut",
    "NotAnAccessCode",
    "SignInRefused",
    "demo_accounts_enabled",
    "get_accounts",
    "issue_code",
    "normalise_code",
    "normalise_login_id",
    "open_sign_in_enabled",
    "validate_account",
]
