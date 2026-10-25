"""Waiting for an upload slot holds no worker thread (src/api/portal.py, _heavy).

On 25 October 2026, with five hundred students uploading at once, each upload
waiting for one of the four slots sat inside one of the server's forty worker
threads, so a health check - and every sign-in and queue poll beside it - took up
to 24 s. The wait now happens on the event loop, holding nothing.
"""

from __future__ import annotations

import threading

import anyio
import pytest
from fastapi import HTTPException

from src.api import portal


@pytest.fixture
def one_slot(monkeypatch: pytest.MonkeyPatch) -> threading.BoundedSemaphore:
    """A server with one upload slot, so a test can fill it."""
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(portal, "_upload_slots", slots)
    monkeypatch.setattr(portal, "SLOT_POLL_SECONDS", 0.02)
    return slots


def test_uploads_waiting_for_a_slot_take_no_worker_thread(one_slot) -> None:
    results: list[str] = []
    waiting_threads: list[float] = []

    async def main() -> None:
        assert one_slot.acquire(blocking=False)  # somebody else's upload holds it
        limiter = anyio.to_thread.current_default_thread_limiter()

        async def one() -> None:
            results.append(await portal._heavy(lambda: "read"))

        async with anyio.create_task_group() as group:
            for _ in range(5):
                group.start_soon(one)
            await anyio.sleep(0.3)
            waiting_threads.append(limiter.borrowed_tokens)
            one_slot.release()

    anyio.run(main)

    assert waiting_threads == [0]
    assert results == ["read"] * 5


def test_an_upload_that_waits_too_long_is_told_the_server_is_busy(
    one_slot, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(portal, "UPLOAD_WAIT_SECONDS", 0.2)

    async def main() -> None:
        assert one_slot.acquire(blocking=False)
        try:
            with pytest.raises(HTTPException) as refused:
                await portal._heavy(lambda: "read")
        finally:
            one_slot.release()
        assert refused.value.status_code == 503
        assert refused.value.headers == {"Retry-After": "30"}

    anyio.run(main)


def test_a_slot_is_given_back_when_the_reading_fails(one_slot) -> None:
    def broken() -> str:
        raise ValueError("an unreadable file")

    async def main() -> None:
        with pytest.raises(ValueError):
            await portal._heavy(broken)
        assert await portal._heavy(lambda: "read") == "read"

    anyio.run(main)
    assert one_slot.acquire(blocking=False)
    one_slot.release()
