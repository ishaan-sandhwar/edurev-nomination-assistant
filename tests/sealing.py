"""Sealing a hand-written payload the way the server seals what it prepares.

A test that saves a draft usually writes the payload out by hand - an eligibility
list, a reading or two - rather than running /api/prepare and /api/extract first.
The save route refuses anything it did not seal (src/api/integrity.py), so those
tests seal their payload with the server's own function and key: they stand for
"a draft the server prepared", which is what they always meant.

A test about tampering does not use this, and that is the whole difference.
"""

from __future__ import annotations

from typing import Any

from src.api import integrity


def seal_payload(payload: dict[str, Any], subject: str, category: str) -> dict[str, Any]:
    """``payload`` with every part the server would have sealed, sealed for ``subject``."""
    sealed = dict(payload)
    evidence = sealed.get("evidence")
    if isinstance(evidence, list):
        sealed["evidence"] = [
            integrity.seal_reading(item, subject) if isinstance(item, dict) else item
            for item in evidence
        ]
    if integrity.sealed_part(sealed, integrity.PREPARED_UNSEALED):
        sealed = integrity.seal_prepared(sealed, subject, category)
    return sealed


def subject_of(client: Any, headers: dict[str, str]) -> str:
    """The handle behind a session, asked of the server."""
    response = client.get("/api/session", headers=headers)
    assert response.status_code == 200, response.text
    return str(response.json()["subject_id"])


def sealed_body(client: Any, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
    """A nomination body whose payload is sealed for the student behind ``headers``."""
    if not body.get("payload"):
        return body
    subject = subject_of(client, headers)
    return {**body, "payload": seal_payload(body["payload"], subject, str(body["category"]))}


def student_headers(client: Any, subject: str = "anon-prepare") -> dict[str, str]:
    """A student session through the developer door, for routes that need one."""
    response = client.post("/api/session", json={"role": "student", "subject_id": subject})
    assert response.status_code == 201, response.text
    return {"X-Session-Token": response.json()["token"]}


__all__ = ["seal_payload", "sealed_body", "student_headers", "subject_of"]
