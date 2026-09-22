"""Tests for the event loop the browser routes are given.

Playwright starts its driver as a child process. ``uvicorn --reload`` on Windows
runs the application on a ``SelectorEventLoop``, which cannot start one, so every
async browser route in this system failed there with ``NotImplementedError`` -
reported, far from its cause, as an issuer page that could not be rendered.

``TestWhichLoopsCan`` - the platform question the rest of the module rests on.

``TestWhereTheWorkRuns`` - a loop that can already start a subprocess is left
alone and nothing is threaded; a loop that cannot hands the work to a thread.

``TestTheFailureItself`` - the regression, reproduced without a browser: a child
process starts through this module on the very loop that refused to start one.

``TestEveryBrowserRouteIsWired`` - the four async routes that launch Chromium all
carry the decorator. This is the test that would have caught the original bug, and
the one that catches the fifth route somebody adds later.

No test here launches a browser. The child process started is this interpreter.
"""

from __future__ import annotations

import asyncio
import sys
import threading

import pytest

from src.browser_loop import (
    run_browser_work,
    starts_subprocesses,
    with_a_browser_loop,
)

ON_WINDOWS = sys.platform == "win32"
only_on_windows = pytest.mark.skipif(not ON_WINDOWS, reason="a Unix loop can always fork")


def under(loop_class, coroutine_factory):
    """Run one coroutine on a loop of the given class, as a server would hold it."""
    with asyncio.Runner(loop_factory=loop_class) as runner:
        return runner.run(coroutine_factory())


async def start_a_child_process() -> int:
    """Start the cheapest possible subprocess and wait for it. Nothing reaches the network."""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        "pass",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    return await process.wait()


class TestWhichLoopsCan:
    """Which event loops can start the browser's driver process."""

    @only_on_windows
    def test_the_proactor_loop_can(self) -> None:
        assert under(asyncio.ProactorEventLoop, _report_capability) is True

    @only_on_windows
    def test_the_selector_loop_cannot(self) -> None:
        """This is the loop uvicorn builds when it is reloading or running workers."""
        assert under(asyncio.SelectorEventLoop, _report_capability) is False

    @pytest.mark.skipif(ON_WINDOWS, reason="the Windows answer depends on the loop")
    def test_every_unix_loop_can(self) -> None:
        assert under(asyncio.SelectorEventLoop, _report_capability) is True


class TestWhereTheWorkRuns:
    """A thread is made only when the running loop cannot do the job itself."""

    def test_a_capable_loop_keeps_the_work_on_its_own_thread(self) -> None:
        here = threading.current_thread().name
        assert asyncio.run(run_browser_work(_which_thread)) == here

    def test_an_incapable_loop_hands_the_work_to_a_thread(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("src.browser_loop.starts_subprocesses", lambda loop: False)
        here = threading.current_thread().name
        assert asyncio.run(run_browser_work(_which_thread)) != here

    def test_arguments_and_the_answer_survive_the_crossing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("src.browser_loop.starts_subprocesses", lambda loop: False)

        async def add(first: int, second: int = 0) -> int:
            return first + second

        assert asyncio.run(run_browser_work(add, 2, second=3)) == 5

    def test_a_failure_on_the_far_thread_is_raised_here(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A browser failure must reach the route's own handler, not vanish on a thread."""
        monkeypatch.setattr("src.browser_loop.starts_subprocesses", lambda loop: False)

        async def refuse() -> None:
            raise RuntimeError("the page could not be rendered")

        with pytest.raises(RuntimeError, match="could not be rendered"):
            asyncio.run(run_browser_work(refuse))


class TestTheFailureItself:
    """The bug, reproduced and then held shut, with this interpreter for a browser."""

    @only_on_windows
    def test_a_selector_loop_refuses_to_start_a_child_process(self) -> None:
        """What every browser route hit under ``uvicorn --reload``."""
        with pytest.raises(NotImplementedError):
            under(asyncio.SelectorEventLoop, start_a_child_process)

    @only_on_windows
    def test_the_same_loop_starts_one_through_this_module(self) -> None:
        guarded = with_a_browser_loop(start_a_child_process)
        assert under(asyncio.SelectorEventLoop, guarded) == 0

    def test_a_capable_loop_starts_one_too(self) -> None:
        guarded = with_a_browser_loop(start_a_child_process)
        assert asyncio.run(guarded()) == 0


class TestEveryBrowserRouteIsWired:
    """Every async route that launches Chromium goes through this module."""

    def test_the_issuer_page_capture_is_wired(self) -> None:
        from src.verification.capture import PlaywrightRecordRenderer

        assert _is_wired(PlaywrightRecordRenderer.render)

    def test_the_simplilearn_renderer_is_wired(self) -> None:
        from src.verification.simplilearn import PlaywrightRenderer

        assert _is_wired(PlaywrightRenderer.render)

    def test_the_discovery_portal_browser_is_wired(self) -> None:
        from src.discovery.page import PlaywrightPortalBrowser

        assert _is_wired(PlaywrightPortalBrowser.read)
        assert _is_wired(PlaywrightPortalBrowser.run)

    def test_the_springboard_scanner_is_wired(self) -> None:
        from src.verification.scanned_page import PlaywrightScannerRenderer

        assert _is_wired(PlaywrightScannerRenderer.render)

    def test_nothing_else_calls_async_playwright_unwired(self) -> None:
        """A sixth route would be a silent failure again, so name them here first."""
        from pathlib import Path

        wired = {
            Path("src/verification/capture.py"),
            Path("src/verification/simplilearn.py"),
            Path("src/discovery/page.py"),
            Path("src/verification/scanned_page.py"),
        }
        found = {
            path
            for path in Path("src").rglob("*.py")
            if "async_playwright" in path.read_text(encoding="utf-8")
        }
        assert found == wired, f"an async browser route outside the wired modules: {found - wired}"


async def _report_capability() -> bool:
    return starts_subprocesses(asyncio.get_running_loop())


async def _which_thread() -> str:
    return threading.current_thread().name


def _is_wired(method) -> bool:
    """The decorator keeps the original on ``__wrapped__``; nothing else here does."""
    return getattr(method, "__wrapped__", None) is not None
