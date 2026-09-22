"""Which pictures the discovery agent leaves beside a certificate, and what they say.

A picture kept for the Committee is captioned as the issuer's own page, with a line
on whether the certificate's name is on it. So the only picture that may be kept
is one of a page about this certificate. Three came before 2026-09-21 that were
not: the page the portal showed for the made-up control identifier, the portal's
landing or login page, and - because the background run tested for a status the
graph never produces - every picture was captioned "not found on it", including
the ones whose sandbox had just found the name.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from src.discovery.page import RunRead
from src.discovery.sandbox import run_sandbox
from src.discovery.synthesize import rule_recipe
from src.discovery.use import _takes_secondary_value, discover_in_background
from src.verification.capture import CANDIDATE_PORTAL, caption
from src.workflow.store import get_store
from tests.test_discovery import FORM_HTML, HOLDER, PORTAL, REAL_ID, FakePortal


class ControlOnlyPictures(FakePortal):
    """A portal whose control run leaves a picture and whose real run does not."""

    async def run(self, recipe, certificate_id, candidate_name, secondary_value=""):
        read = await super().run(recipe, certificate_id, candidate_name, secondary_value)
        shot = None if certificate_id == REAL_ID else b"CONTROL-PAGE"
        return replace(read, screenshot_bytes=shot)


class TestTheSandboxPicture:
    def test_the_control_runs_page_is_never_kept(self) -> None:
        recipe = rule_recipe(FORM_HTML, PORTAL)
        assert recipe is not None
        outcome = asyncio.run(
            run_sandbox(
                recipe,
                ControlOnlyPictures(),
                issuer_name="Acme Skills",
                certificate_id=REAL_ID,
                candidate_name=HOLDER,
                source="qr",
            )
        )
        assert outcome.success
        assert outcome.screenshot_bytes is None


class TestTheBackgroundRun:
    @staticmethod
    def finished_with(monkeypatch: pytest.MonkeyPatch, final: dict, student: str):
        """Run the background task over a graph that ends on ``final``."""

        async def fake_discover(issuer, certificate_id, holder, qr):
            return final

        monkeypatch.setattr("src.discovery.graph.discover", fake_discover)
        asyncio.run(
            discover_in_background(
                "Background Issuer", "BG-1", "Student One", None,
                student_id=student, document_id="doc-bg",
            )
        )
        return get_store().staged_capture(student, "doc-bg")

    def test_a_run_whose_sandbox_failed_leaves_no_picture(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        final = {
            "status": "needs_person",
            "sandbox_success": False,
            "portal_screenshot": b"LOGIN-PAGE",
            "result_screenshot": b"CONTROL-PAGE",
            "is_login_gated": True,
        }
        assert self.finished_with(monkeypatch, final, "student-bg-1") is None

    def test_a_passed_sandbox_keeps_its_real_runs_picture_and_says_whose_portal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        final = {
            "status": "candidate",
            "sandbox_success": True,
            "result_screenshot": b"REAL-PAGE",
            "inspected_url": "https://verify.example.org/cert",
        }
        capture = self.finished_with(monkeypatch, final, "student-bg-2")
        assert capture is not None
        assert capture.image == b"REAL-PAGE"
        assert capture.names_holder is True
        assert capture.address_source == CANDIDATE_PORTAL
        said = caption(capture)
        assert "appears on it" in said
        assert "has not yet approved" in said


class TestTheSecondaryValue:
    def test_a_browser_that_takes_it_is_offered_it(self) -> None:
        assert _takes_secondary_value(FakePortal())

    def test_an_older_double_without_it_is_not_sent_it(self) -> None:
        class Older:
            async def run(self, recipe, certificate_id, candidate_name) -> RunRead:
                raise AssertionError("not called here")

        assert not _takes_secondary_value(Older())
