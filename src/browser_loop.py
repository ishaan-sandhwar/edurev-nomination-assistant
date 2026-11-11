"""The event loop a headless browser needs, when the server's own cannot start one.

Playwright does not run a browser inside this process. It starts its own Node
driver as a child process and talks to it down a pipe, so every browser route in
this system needs an event loop that can start a subprocess.

On Windows only one of asyncio's two loops can. ``ProactorEventLoop`` starts child
processes; ``SelectorEventLoop`` raises ``NotImplementedError`` when asked for one.
Which of them the server runs on is not this code's choice - uvicorn picks it, and
uvicorn picks the one that cannot:

    # uvicorn/loops/asyncio.py, 0.52.4
    def asyncio_loop_factory(use_subprocess: bool = False):
        if sys.platform == "win32" and not use_subprocess:
            return asyncio.ProactorEventLoop
        return asyncio.SelectorEventLoop

``use_subprocess`` is true when uvicorn is reloading or running several workers.
So ``uvicorn src.api.main:app --reload`` - the command in ``src/api/main.py``'s own
docstring, the one a developer runs all day - hands the application a loop that
cannot start a browser, and the deployed server without ``--reload`` gets one that
can. The failure lands far from its cause: Playwright's connection task dies inside
``asyncio.create_subprocess_exec``, the traceback names neither uvicorn nor the
reloader, and the route reports only an issuer page it could not render.

So browser work is run here, on a thread holding a loop that can start the driver.
The healthy case is left alone: when the running loop can already start a
subprocess - every Unix loop, and Windows without ``--reload`` - the work is
awaited where it stands and no thread is made.

The synchronous half of the same problem lives in ``src/verification/browser.py``
(``_off_the_event_loop``): Playwright's sync API refuses to start inside a running
loop at all, whichever loop it is. Both are the same shape - the browser wants a
thread of its own - and both are load-bearing only because this system drives a
browser from inside an async request.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import logging
import sys
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

logger = logging.getLogger(__name__)

Result = TypeVar("Result")


def starts_subprocesses(loop: asyncio.AbstractEventLoop) -> bool:
    """Whether this loop can start a child process, which every browser route needs."""
    if sys.platform != "win32":
        return True  # selector, proactor's absence and uvloop alike all can on Unix
    return isinstance(loop, asyncio.ProactorEventLoop)


async def run_browser_work(
    work: Callable[..., Awaitable[Result]], *args: Any, **kwargs: Any
) -> Result:
    """Await ``work`` on an event loop that can start the browser's driver process.

    Runs it where it stands when the running loop can already start one, and on a
    thread with a loop of its own when it cannot.
    """
    loop = asyncio.get_running_loop()
    if starts_subprocesses(loop):
        return await work(*args, **kwargs)

    logger.debug(
        "%s cannot start a subprocess; running the browser on a thread of its own",
        type(loop).__name__,
    )
    # A thread starts with an empty context, so it is handed a copy of this one:
    # what the request set - whose check this browser is for, which decides its
    # place in the line (src/browser_slots.py) - has to be the same on a reloading
    # development server as on the deployed one, where no thread is made at all.
    context = contextvars.copy_context()
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="browser-loop") as pool:
        return await loop.run_in_executor(
            pool, context.run, _on_a_loop_of_its_own, work, args, kwargs
        )


def _on_a_loop_of_its_own(
    work: Callable[..., Awaitable[Result]], args: tuple[Any, ...], kwargs: dict[str, Any]
) -> Result:
    """Run one coroutine to completion on a fresh loop that can start subprocesses.

    ``asyncio.Runner`` closes the loop on the way out, which also collects the
    driver's connection task rather than leaving it to be reported at exit as an
    exception nobody retrieved.
    """
    with asyncio.Runner(loop_factory=_loop_class()) as runner:
        return runner.run(work(*args, **kwargs))


def _loop_class() -> Callable[[], asyncio.AbstractEventLoop]:
    """The loop to build on this platform. Named rather than left to the policy.

    ``asyncio.new_event_loop`` asks the policy, and a policy is process-wide state
    any library may have set. This route has one requirement and states it.
    """
    if sys.platform == "win32":
        return asyncio.ProactorEventLoop
    return asyncio.new_event_loop


def with_a_browser_loop(
    method: Callable[..., Awaitable[Result]],
) -> Callable[..., Awaitable[Result]]:
    """Mark an async method that starts a browser, so it lands on a loop that can."""

    @functools.wraps(method)
    async def on_a_capable_loop(*args: Any, **kwargs: Any) -> Result:
        return await run_browser_work(method, *args, **kwargs)

    return on_a_capable_loop
