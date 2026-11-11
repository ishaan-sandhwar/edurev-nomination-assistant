"""How many headless browsers run at once (src/browser_slots.py).

Until 10 November 2026 nothing counted them: uploads were read four at a time, but
the browser stage ran after that slot was given back, so a class uploading
certificates together started one Chromium per student at the same moment.

``TestTheCount`` - never more running than there are slots, however many ask.

``TestTheLine`` - the waiting start in the order they arrived; one that waits too
long is told the browser is busy and leaves the line; one whose caller goes away
leaves it without being counted as refused.

``TestPeopleTakeTurns`` - one account sending files in a loop does not keep the
browsers: a free slot goes to whoever was given one longest ago. With one slot as
with four; nobody's slot is left idle; nothing about a person outlives their checks.

``TestWhoseCheckItIs`` - the mark that says whose check a browser is for reaches
the place the browser starts: from an upload, across the thread a browser job or a
search form runs on, and into a search that runs after the request has ended.

``TestTheSlotComesBack`` - after a failure, and after a job that overruns.

``TestThreadsAndLoopsShareIt`` - the search forms wait on worker threads and the
other routes on event loops, sometimes loops of their own; one count covers all.

``TestEveryBrowserIsCounted`` - every place that starts a Chromium holds a slot.
The test that catches the route somebody adds later.

``TestWhatABusyBrowserMeans`` - on each route, "busy" reads as nothing learned:
no denial, no lowered tier, and no remembered failure.

No test here launches a browser.
"""

from __future__ import annotations

import asyncio
import re
import threading
import time
from pathlib import Path

import pytest

from src import browser_slots
from src.browser_slots import (
    BrowserBusy,
    BrowserSlots,
    browser_slot,
    browser_slot_sync,
    configured_slots,
    on_behalf_of,
)


@pytest.fixture(autouse=True)
def fresh_slots(monkeypatch: pytest.MonkeyPatch):
    """Three slots and a fast poll for every test here, and a clean count afterwards."""
    monkeypatch.setattr(browser_slots, "POLL_SECONDS", 0.005)
    gate = browser_slots.reset(3)
    yield gate
    browser_slots.reset()


class TestTheCount:
    """Never more browsers running than there are slots."""

    def test_twenty_checks_at_once_run_three_at_a_time(self, fresh_slots) -> None:
        running = 0
        most = 0

        async def one_check() -> None:
            nonlocal running, most
            async with browser_slot():
                running += 1
                most = max(most, running)
                await asyncio.sleep(0.01)
                running -= 1

        async def crowd() -> None:
            await asyncio.gather(*(one_check() for _ in range(20)))

        asyncio.run(crowd())

        counts = fresh_slots.snapshot()
        assert most == 3
        assert counts["most_running"] == 3
        assert counts["served"] == 20
        assert counts["turned_away"] == 0
        assert counts["running"] == 0 and counts["waiting"] == 0

    def test_the_number_of_slots_comes_from_the_environment(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(browser_slots.SLOTS_ENV, raising=False)
        assert configured_slots() == browser_slots.DEFAULT_SLOTS
        monkeypatch.setenv(browser_slots.SLOTS_ENV, "2")
        assert configured_slots() == 2

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("0", 1),
            ("-4", 1),
            ("999", browser_slots.MAX_SLOTS),
            ("many", browser_slots.DEFAULT_SLOTS),
        ],
    )
    def test_a_number_out_of_range_is_brought_inside_it(
        self, monkeypatch: pytest.MonkeyPatch, raw: str, expected: int
    ) -> None:
        """A typo in .env must not mean no browser at all, or a hundred of them."""
        monkeypatch.setenv(browser_slots.SLOTS_ENV, raw)
        assert configured_slots() == expected


class TestTheLine:
    """Who goes next, and what happens to one that cannot wait any longer."""

    def test_the_waiting_start_in_the_order_they_arrived(self) -> None:
        browser_slots.reset(1)
        order: list[int] = []

        async def one_check(number: int) -> None:
            async with browser_slot():
                order.append(number)
                await asyncio.sleep(0.01)

        async def crowd() -> None:
            tasks = []
            for number in range(8):
                tasks.append(asyncio.create_task(one_check(number)))
                await asyncio.sleep(0.002)  # each joins the line before the next arrives
            await asyncio.gather(*tasks)

        asyncio.run(crowd())
        assert order == list(range(8))

    def test_one_that_waits_too_long_is_told_the_browser_is_busy(self) -> None:
        gate = browser_slots.reset(1)

        async def scene() -> None:
            async with browser_slot():
                with pytest.raises(BrowserBusy):
                    async with browser_slot(patience=0.05):
                        pytest.fail("a second browser started beside the only slot")

        asyncio.run(scene())
        counts = gate.snapshot()
        assert counts["turned_away"] == 1
        assert counts["waiting"] == 0, "the refused check must leave the line"
        assert counts["running"] == 0

    def test_the_line_moves_on_past_one_that_gave_up(self) -> None:
        """A check that left must not hold up the one that arrived after it."""
        browser_slots.reset(1)
        started: list[str] = []

        async def impatient() -> None:
            with pytest.raises(BrowserBusy):
                async with browser_slot(patience=0.03):
                    started.append("impatient")

        async def patient() -> None:
            async with browser_slot(patience=5):
                started.append("patient")

        async def scene() -> None:
            async with browser_slot():
                first = asyncio.create_task(impatient())
                await asyncio.sleep(0.005)
                second = asyncio.create_task(patient())
                await asyncio.sleep(0.1)  # longer than the impatient one waits
            await asyncio.gather(first, second)

        asyncio.run(scene())
        assert started == ["patient"]

    def test_a_caller_who_goes_away_leaves_the_line_and_is_not_counted_refused(self) -> None:
        gate = browser_slots.reset(1)

        async def scene() -> None:
            async with browser_slot():
                waiting = asyncio.create_task(_hold_a_slot(0))
                await asyncio.sleep(0.03)
                assert gate.snapshot()["waiting"] == 1
                waiting.cancel()  # the student closed the page
                with pytest.raises(asyncio.CancelledError):
                    await waiting
                assert gate.snapshot()["waiting"] == 0

        asyncio.run(scene())
        assert gate.snapshot()["turned_away"] == 0


class _Line:
    """A line of checks driven by hand: who joined, and the order they started in."""

    def __init__(self, slots: int) -> None:
        self.gate = BrowserSlots(slots)
        self.waiting: dict[int, str] = {}
        self.running: dict[str, int] = {}
        self.order: list[str] = []

    def join(self, person: str, *names: str) -> None:
        """These checks arrive, in this order, for this person; whoever can start does."""
        for name in names:
            self.waiting[self.gate.join(person)] = name
        self._let_them_start()

    def finish(self, name: str) -> None:
        """This check's browser closes, and whoever can start now does."""
        self.gate.finish(self.running.pop(name))
        self._let_them_start()

    def give_up(self, name: str) -> None:
        """This check's patience runs out while it is still in line."""
        ticket = next(ticket for ticket, waiting in self.waiting.items() if waiting == name)
        del self.waiting[ticket]
        self.gate.leave(ticket, turned_away=True)

    def _let_them_start(self) -> None:
        """Everybody in line asks, as the waiting checks do, until nobody else can start."""
        progress = True
        while progress:
            progress = False
            for ticket in list(self.waiting):
                if self.gate.try_start(ticket):
                    name = self.waiting.pop(ticket)
                    self.running[name] = ticket
                    self.order.append(name)
                    progress = True


class TestPeopleTakeTurns:
    """A free slot goes to whoever was given a browser longest ago."""

    def test_one_account_sending_many_files_does_not_keep_the_browsers(self) -> None:
        line = _Line(slots=2)
        line.join("student-a", "a1", "a2", "a3", "a4", "a5", "a6")
        assert line.order == ["a1", "a2"]

        line.join("student-b", "b1")  # arrives behind four of the first student's files
        line.finish("a1")
        assert line.order[-1] == "b1", "the second student waited behind a loop of uploads"

        line.finish("a2")
        assert line.order[-1] == "a3"  # and the first student is not shut out in turn

        line.join("student-c", "c1")
        line.finish("b1")
        assert line.order[-1] == "c1"

    def test_it_holds_with_a_single_slot(self) -> None:
        """One slot is where a share of the slots would mean nothing at all."""
        line = _Line(slots=1)
        line.join("student-a", "a1", "a2", "a3", "a4", "a5")
        line.join("student-b", "b1")
        line.finish("a1")
        assert line.order == ["a1", "b1"]
        line.finish("b1")
        assert line.order == ["a1", "b1", "a2"]

    def test_two_people_with_many_files_alternate(self) -> None:
        line = _Line(slots=1)
        line.join("student-a", "a1", "a2", "a3")
        line.join("student-b", "b1", "b2", "b3")
        for _ in range(5):
            line.finish(line.order[-1])
        assert line.order == ["a1", "b1", "a2", "b2", "a3", "b3"]

    def test_three_people_each_get_a_turn_before_anyone_gets_a_second(self) -> None:
        line = _Line(slots=1)
        line.join("student-a", "a1", "a2")
        line.join("student-b", "b1", "b2")
        line.join("student-c", "c1", "c2")
        for _ in range(5):
            line.finish(line.order[-1])
        assert line.order == ["a1", "b1", "c1", "a2", "b2", "c2"]

    def test_somebody_alone_in_the_line_gets_every_slot(self) -> None:
        """Taking turns must never leave a browser idle while work waits for it."""
        line = _Line(slots=3)
        line.join("student-a", "a1", "a2", "a3", "a4", "a5")
        assert line.order == ["a1", "a2", "a3"]
        assert line.gate.snapshot()["running"] == 3
        line.finish("a2")
        assert line.order[-1] == "a4"
        assert line.gate.snapshot()["running"] == 3

    def test_one_persons_own_files_keep_their_order(self) -> None:
        line = _Line(slots=1)
        line.join("student-a", "a1", "a2", "a3", "a4")
        for _ in range(3):
            line.finish(line.order[-1])
        assert line.order == ["a1", "a2", "a3", "a4"]

    def test_work_that_is_nobodys_is_not_held_back(self) -> None:
        """The Internal Team trying a method is not made to wait behind a loop of uploads."""
        line = _Line(slots=1)
        line.join("student-a", "a1", "a2", "a3")
        line.join("", "team1", "team2")
        line.finish("a1")
        line.finish("team1")
        line.finish("team2")
        assert line.order == ["a1", "team1", "team2", "a2"]

    def test_never_more_running_than_slots_however_the_turns_fall(self) -> None:
        line = _Line(slots=2)
        for number in range(6):
            line.join(f"student-{number % 3}", f"check-{number}")
        while line.running:
            assert line.gate.snapshot()["running"] <= 2
            line.finish(next(iter(line.running)))
        counts = line.gate.snapshot()
        assert counts["served"] == 6 and counts["most_running"] == 2
        assert sorted(line.order) == sorted(f"check-{number}" for number in range(6))

    def test_nothing_about_a_person_is_kept_once_their_checks_are_done(self) -> None:
        line = _Line(slots=1)
        line.join("student-a", "a1", "a2")
        line.join("student-b", "b1")
        assert line.gate._last_turn == {"student-a": 1}

        line.give_up("b1")  # left the line without a turn: no trace of them
        line.finish("a1")
        line.finish("a2")
        assert line.gate._last_turn == {}
        assert line.gate._waiting == {} and line.gate._running == {}

    def test_the_counts_name_nobody(self) -> None:
        """What the measurement script and a log line may print is numbers only."""
        line = _Line(slots=1)
        line.join("student-a", "a1", "a2")
        counts = line.gate.snapshot()
        assert all(isinstance(value, int) for value in counts.values())
        assert "student-a" not in repr(counts)

    def test_a_second_student_is_not_stuck_behind_a_loop_of_uploads(self) -> None:
        """The same thing through the slots a route holds, on a running event loop."""
        browser_slots.reset(1)
        order: list[str] = []

        async def one_check(person: str, name: str) -> None:
            with on_behalf_of(person):
                async with browser_slot(patience=10):
                    order.append(name)
                    await asyncio.sleep(0.05)

        async def scene() -> None:
            looping = [
                asyncio.create_task(one_check("student-a", f"a{number}")) for number in range(6)
            ]
            await asyncio.sleep(0.01)  # the first file's browser is open; five more wait
            other = asyncio.create_task(one_check("student-b", "b"))
            await asyncio.gather(*looping, other)

        asyncio.run(scene())
        assert order[0] == "a0"
        assert order[1] == "b", f"the second student started {order.index('b') + 1}th: {order}"
        assert len(order) == 7


class TestWhoseCheckItIs:
    """The mark set where a file is read is still set where its browser starts."""

    def test_the_mark_ends_with_the_block_that_set_it(self) -> None:
        assert browser_slots._on_behalf_of.get() == ""
        with on_behalf_of("student-a"):
            assert browser_slots._on_behalf_of.get() == "student-a"
            with on_behalf_of("student-b"):
                assert browser_slots._on_behalf_of.get() == "student-b"
            assert browser_slots._on_behalf_of.get() == "student-a"
        assert browser_slots._on_behalf_of.get() == ""

    def test_it_ends_when_the_reading_fails_too(self) -> None:
        with pytest.raises(RuntimeError), on_behalf_of("student-a"):
            raise RuntimeError("an unreadable file")
        assert browser_slots._on_behalf_of.get() == ""

    def test_a_check_joins_the_line_as_the_person_it_is_for(self, fresh_slots) -> None:
        async def scene() -> list[str]:
            with on_behalf_of("student-a"):
                async with browser_slot():
                    return list(fresh_slots._running.values())

        assert asyncio.run(scene()) == ["student-a"]

    def test_it_crosses_to_the_thread_a_browser_job_runs_on(
        self, fresh_slots, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Under ``uvicorn --reload`` on Windows the browser runs on a thread of its own."""
        from src.browser_loop import run_browser_work

        monkeypatch.setattr("src.browser_loop.starts_subprocesses", lambda loop: False)

        async def a_page_capture() -> tuple[list[str], str]:
            async with browser_slot():
                return list(fresh_slots._running.values()), threading.current_thread().name

        async def scene() -> tuple[list[str], str]:
            with on_behalf_of("student-a"):
                return await run_browser_work(a_page_capture)

        people, thread = asyncio.run(scene())
        assert thread != threading.current_thread().name, "the work did not change thread"
        assert people == ["student-a"]

    def test_it_crosses_to_the_thread_a_search_form_runs_on(self, fresh_slots) -> None:
        from src.verification import browser

        def a_search_form() -> tuple[list[str], str]:
            with browser_slot_sync():
                return list(fresh_slots._running.values()), threading.current_thread().name

        async def scene() -> tuple[list[str], str]:
            with on_behalf_of("student-a"):
                return browser._off_the_event_loop(a_search_form)

        people, thread = asyncio.run(scene())
        assert thread != threading.current_thread().name, "the form ran on the event loop's thread"
        assert people == ["student-a"]

    def test_an_upload_marks_every_route_with_the_student_who_sent_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both doors: the routes awaited on the event loop and the one run on a worker thread."""
        from fastapi.testclient import TestClient

        from src.api import portal
        from src.api.main import app
        from tests.sealing import subject_of
        from tests.test_evidence import unique_certificate
        from tests.test_portal import sign_in

        seen: dict[str, str] = {}

        async def the_capture_stage(verification, read, earlier=None):
            seen["awaited"] = browser_slots._on_behalf_of.get()
            return verification

        def the_form_stage(verification, read):
            seen["worker thread"] = browser_slots._on_behalf_of.get()
            return verification

        monkeypatch.setattr(portal, "capture_issuer_page", the_capture_stage)
        monkeypatch.setattr(portal, "route_check", the_form_stage)

        client = TestClient(app)
        student = sign_in(client, "student", "anon-slots-1")
        response = client.post(
            "/api/extract",
            files={"file": ("certificate.pdf", unique_certificate("900000201"), "application/pdf")},
            headers=student,
        )
        assert response.status_code == 200, response.text
        handle = subject_of(client, student)
        assert handle
        assert seen == {"awaited": handle, "worker thread": handle}

    def test_a_search_started_after_the_request_is_the_students_too(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A background run begins once the upload's own mark has ended."""
        from src.discovery import use

        seen: list[str] = []

        async def a_run(*args, **kwargs):
            seen.append(browser_slots._on_behalf_of.get())
            return {"status": "nothing_found", "notes": []}

        monkeypatch.setattr("src.discovery.graph.discover", a_run)
        assert browser_slots._on_behalf_of.get() == ""
        asyncio.run(
            use.discover_in_background(
                "Example Academy", "EX-1", "A Student", None, "anon-slots-2", "7a1c"
            )
        )
        assert seen == ["anon-slots-2"]


class TestTheSlotComesBack:
    """A slot is never lost to a failure or to a page that will not settle."""

    def test_after_a_browser_job_fails(self, fresh_slots) -> None:
        async def scene() -> None:
            for _ in range(5):  # more failures than there are slots
                with pytest.raises(RuntimeError):
                    async with browser_slot():
                        raise RuntimeError("the page could not be rendered")
            async with browser_slot(patience=0.05):
                pass

        asyncio.run(scene())
        assert fresh_slots.snapshot()["running"] == 0

    def test_a_job_that_overruns_is_cut_off(self) -> None:
        gate = browser_slots.reset(1)

        async def scene() -> None:
            with pytest.raises(TimeoutError):
                async with browser_slot(job_seconds=0.05):
                    await asyncio.sleep(5)  # a page that never settles
            async with browser_slot(patience=0.05):
                pass  # the slot is free for the next check

        started = time.monotonic()
        asyncio.run(scene())
        assert time.monotonic() - started < 2
        assert gate.snapshot()["running"] == 0

    def test_after_a_search_form_fails(self) -> None:
        gate = browser_slots.reset(1)
        with pytest.raises(RuntimeError), browser_slot_sync():
            raise RuntimeError("no such element")
        with browser_slot_sync(patience=0.05):
            pass
        assert gate.snapshot()["running"] == 0


class TestThreadsAndLoopsShareIt:
    """One count, whichever thread or event loop a check waits on."""

    def test_worker_threads_and_separate_event_loops_are_counted_together(self) -> None:
        gate = browser_slots.reset(2)
        lock = threading.Lock()
        running = 0
        most = 0

        def note(change: int) -> None:
            nonlocal running, most
            with lock:
                running += change
                most = max(most, running)

        def a_search_form() -> None:
            with browser_slot_sync(patience=10):
                note(+1)
                time.sleep(0.02)
                note(-1)

        async def a_page_capture() -> None:
            async with browser_slot(patience=10):
                note(+1)
                await asyncio.sleep(0.02)
                note(-1)

        threads = [threading.Thread(target=a_search_form) for _ in range(6)]
        # Each on a loop of its own, as under ``uvicorn --reload`` (src/browser_loop.py).
        threads += [
            threading.Thread(target=lambda: asyncio.run(a_page_capture())) for _ in range(6)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)

        assert most == 2
        assert gate.snapshot()["served"] == 12

    def test_a_search_form_waits_only_briefly(self) -> None:
        """It waits inside a worker thread, so it must not sit there for a minute."""
        assert browser_slots.QUICK_PATIENCE_SECONDS <= 5
        browser_slots.reset(1)
        with browser_slot_sync():
            started = time.monotonic()
            with pytest.raises(BrowserBusy), browser_slot_sync(patience=0.05):
                pytest.fail("a second form started beside the only slot")
            assert time.monotonic() - started < 1


class TestEveryBrowserIsCounted:
    """Every place that starts a Chromium does it inside a slot."""

    def test_every_async_launch_holds_a_slot(self) -> None:
        opening = re.compile(r"async with .*async_playwright\(\) as driver")
        unslotted: list[str] = []
        seen = 0
        for path in Path("src").rglob("*.py"):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if opening.search(line):
                    seen += 1
                    if "browser_slot()" not in line:
                        unslotted.append(f"{path}:{number}")
        assert seen >= 6, "the browser routes this test knows of have moved"
        assert unslotted == [], f"a browser started outside a slot: {unslotted}"

    def test_the_search_forms_hold_a_slot(self) -> None:
        text = Path("src/verification/browser.py").read_text(encoding="utf-8")
        assert "with browser_slot_sync(), _page(issuer) as page:" in text
        # And nothing else in that module opens a page.
        assert text.count("_page(issuer)") == 1

    def test_no_module_starts_a_browser_without_naming_the_slots(self) -> None:
        """A route written a new way - a new launch call - must import the slots too."""
        for path in Path("src").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "chromium.launch" in text:
                assert "browser_slot" in text, f"{path} launches Chromium outside the slots"


class TestWhatABusyBrowserMeans:
    """Busy is nothing learned: never a denial, never remembered as an answer."""

    def test_a_page_capture_reports_an_error_and_opens_nothing(self) -> None:
        from src.verification.capture import PlaywrightRecordRenderer
        from src.verification.issuers import UNSTOP
        from tests.test_capture import HOLDER, UNSTOP_RECORD

        browser_slots.reset(1)

        async def scene():
            async with browser_slot():
                return await PlaywrightRecordRenderer().render(UNSTOP_RECORD, UNSTOP, HOLDER)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(browser_slots, "PATIENCE_SECONDS", 0.05)
            rendered = asyncio.run(scene())

        assert rendered.error
        assert rendered.image == b"" and rendered.text == ""

    def test_a_capture_that_could_not_start_changes_nothing_about_the_document(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The stage is additive: the verification comes back with a note and no new claim."""
        from src.verification import capture
        from tests.test_capture import scanned

        monkeypatch.setenv("VERIFICATION_BROWSER_CHECK", "1")
        monkeypatch.setattr(browser_slots, "PATIENCE_SECONDS", 0.05)
        browser_slots.reset(1)
        before, reading = scanned()

        async def scene():
            async with browser_slot():
                return await capture.capture_issuer_page(before, reading)

        after = asyncio.run(scene())
        assert after.capture is None
        assert after.tier is before.tier and after.outcome is before.outcome
        assert any("could not be opened in a browser just now" in note for note in after.notes)

    def test_a_search_form_reads_as_unreachable_and_is_not_remembered(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from src.verification import browser
        from src.verification.issuers import BY_KEY
        from src.verification.router import _page_names_the_holder
        from src.verification.schema import CheckOutcome

        monkeypatch.setenv("VERIFICATION_BROWSER_CHECK", "1")
        monkeypatch.setattr(browser, "CACHE_DIR", tmp_path / "forms")
        monkeypatch.setattr(browser_slots, "QUICK_PATIENCE_SECONDS", 0.05)
        browser_slots.reset(1)
        nptel = BY_KEY["nptel"]

        with browser_slot_sync():  # somebody else's form holds the only slot
            outcome, detail = browser.check_form(
                nptel, "NPTEL25CS01", "A Student", _page_names_the_holder
            )
        assert outcome is CheckOutcome.UNREACHABLE
        assert "says nothing about the document" in detail
        for word in ("fake", "forged", "fraud", "invalid", "no record"):
            assert word not in detail.lower()

        # The slot is free now: the next look drives the form instead of repeating
        # "unreachable" from a cache.
        driven: list[str] = []

        def drive(recipe, issuer, identifier, candidate_name, names_the_holder):
            driven.append(identifier)
            return CheckOutcome.ANSWERED, "answered"

        monkeypatch.setattr(browser, "_drive", drive)
        again, _ = browser.check_form(nptel, "NPTEL25CS01", "A Student", _page_names_the_holder)
        assert again is CheckOutcome.ANSWERED
        assert driven == ["NPTEL25CS01"]

    def test_a_form_the_network_could_not_reach_is_tried_again_too(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A site that was down for one upload must not read as down for good."""
        from src.verification import browser
        from src.verification.issuers import BY_KEY
        from src.verification.router import _page_names_the_holder
        from src.verification.schema import CheckOutcome

        monkeypatch.setenv("VERIFICATION_BROWSER_CHECK", "1")
        monkeypatch.setattr(browser, "CACHE_DIR", tmp_path / "forms")
        answers = iter(
            [(CheckOutcome.UNREACHABLE, "the site was down"), (CheckOutcome.CONFIRMED, "found")]
        )
        monkeypatch.setattr(browser, "_drive", lambda *a, **k: next(answers))

        first, _ = browser.check_form(
            BY_KEY["nptel"], "NPTEL25CS01", "A Student", _page_names_the_holder
        )
        second, _ = browser.check_form(
            BY_KEY["nptel"], "NPTEL25CS01", "A Student", _page_names_the_holder
        )
        assert first is CheckOutcome.UNREACHABLE
        assert second is CheckOutcome.CONFIRMED


async def _hold_a_slot(seconds: float) -> None:
    """Wait in line for a slot and hold it for a moment."""
    async with browser_slot(patience=30):
        await asyncio.sleep(seconds)
