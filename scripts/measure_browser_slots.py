"""What a crowd of browser checks costs this machine, with and without the slots.

    python scripts/measure_browser_slots.py                 # 16 checks, uncounted then 4 slots
    python scripts/measure_browser_slots.py --checks 24 --slots 24,8,4,2

Every browser route starts a Chromium of its own (src/browser_slots.py says why).
This starts ``--checks`` of them against a page served from this machine - a
record that its own script puts on screen after a moment, the way an issuer's
certificate page does - once for each number in ``--slots``, and reports for each:

* how long the whole crowd took, and how long one check took once it had a slot;
* the most browsers alive at once and the memory only they held (shared library
  pages are not counted once per process);
* how busy the processors were, and how late a 50 ms timer on this process's own
  event loop fired - the stand-in for every other request the server is answering.

A ``--slots`` number equal to ``--checks`` is the server as it was before 10
November 2026: nothing waits, everything starts together.

No request leaves this machine. Nothing here reads or writes the portal's database.
It needs ``psutil`` (in the development environment, not a server requirement) and
the Chromium that ``playwright install chromium`` puts in place.
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src import browser_slots  # noqa: E402 - after the path above
from src.browser_slots import BrowserBusy, browser_slot  # noqa: E402

SAMPLE_SECONDS = 0.25
CANARY_SECONDS = 0.05
# Memory left for everything else on the machine before a run is refused.
HEADROOM_BYTES = 1_500 * 1024 * 1024
# A first guess at one browser's memory, replaced by the first measurement.
FIRST_GUESS_BYTES = 350 * 1024 * 1024
VIEWPORT = {"width": 1280, "height": 900}

# A certificate page as issuers build them: an empty shell, then a script that
# fetches the record and draws it - here after 1.2 s, with a few hundred rows of
# page furniture and a drawn seal so the renderer has real work to do.
PAGE = b"""<!doctype html>
<html><head><meta charset="utf-8"><title>Certificate</title>
<style>body{font-family:sans-serif;margin:40px}.row{padding:6px;border-bottom:1px solid #ddd}
.card{animation:fade .8s ease-out;border:2px solid #333;padding:24px;margin:24px 0}
@keyframes fade{from{opacity:0;transform:translateY(20px)}to{opacity:1}}</style></head>
<body><div id="app">Loading...</div><canvas id="seal" width="600" height="300"></canvas>
<script>
const rows = [];
for (let i = 0; i < 400; i++) rows.push('<div class="row">Course unit ' + i + ' - completed</div>');
setTimeout(() => {
  document.getElementById('app').innerHTML =
    '<div class="card"><h1>Certificate of Completion</h1><p>This certifies that ' +
    '<b>Asha Verma</b> completed Data Structures and Algorithms.</p>' +
    '<p>Certificate ID MEASURE-0001</p></div>' + rows.join('');
  const context = document.getElementById('seal').getContext('2d');
  for (let i = 0; i < 4000; i++) {
    context.fillStyle = 'hsl(' + (i % 360) + ',70%,50%)';
    context.fillRect((i * 7) % 600, (i * 13) % 300, 9, 9);
  }
}, 1200);
</script></body></html>"""


class _Page(BaseHTTPRequestHandler):
    """Serves the one page, to this machine only."""

    def do_GET(self) -> None:  # noqa: N802 - the name http.server calls
        """Answer every path with the certificate page."""
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *args: object) -> None:
        """Say nothing: a line per request would drown the report."""


@dataclass
class Run:
    """What one configuration came to."""

    slots: int
    checks: int
    seconds: float = 0.0
    in_slot: list[float] = field(default_factory=list)
    start_to_end: list[float] = field(default_factory=list)
    turned_away: int = 0
    failed: int = 0
    most_browsers: int = 0
    most_memory: int = 0
    processor: list[float] = field(default_factory=list)
    lateness: list[float] = field(default_factory=list)


def _browser_processes() -> list:
    """Every process this one has started, however deep: the drivers and their Chromiums."""
    import psutil

    try:
        return psutil.Process().children(recursive=True)
    except psutil.Error:
        return []


def _sample(run: Run) -> None:
    """Note how many browsers are alive now and what they hold."""
    import psutil

    memory = 0
    browsers = 0
    for process in _browser_processes():
        try:
            # Memory no other process shares. A Chromium is several processes mapping
            # the same libraries, and adding up their resident sizes counts those
            # pages once for each - four browsers read as 3.4 GB that way.
            memory += process.memory_full_info().uss
            # One Chromium is several processes; its main one has no --type argument.
            if "chrom" in process.name().lower() and not any(
                part.startswith("--type=") for part in process.cmdline()
            ):
                browsers += 1
        except psutil.Error:
            continue
    run.most_memory = max(run.most_memory, memory)
    run.most_browsers = max(run.most_browsers, browsers)
    run.processor.append(psutil.cpu_percent(interval=None))


async def _one_check(run: Run, url: str, channel: str | None) -> None:
    """One check the way capture.py makes it: wait for a slot, open, read, picture, close."""
    from playwright.async_api import async_playwright

    arrived = time.perf_counter()
    try:
        async with browser_slot(), async_playwright() as driver:
            began = time.perf_counter()
            options = {"headless": True, **({"channel": channel} if channel else {})}
            browser = await driver.chromium.launch(**options)
            try:
                context = await browser.new_context(viewport=VIEWPORT, service_workers="block")
                page = await context.new_page()
                await page.goto(url, wait_until="domcontentloaded")
                await page.wait_for_function(
                    "document.body.innerText.includes('Asha Verma')", timeout=30_000
                )
                await page.wait_for_load_state("networkidle", timeout=5_000)
                await page.screenshot(type="png", full_page=True)
            finally:
                await browser.close()
            run.in_slot.append(time.perf_counter() - began)
    except BrowserBusy:
        run.turned_away += 1
        return
    except Exception as error:  # noqa: BLE001 - counted, and the run goes on
        run.failed += 1
        print(f"    a check failed: {type(error).__name__}", file=sys.stderr)
        return
    run.start_to_end.append(time.perf_counter() - arrived)


async def _measure(slots: int, checks: int, url: str, channel: str | None) -> Run:
    """Run one configuration to the end, sampling beside it."""
    browser_slots.reset(slots)
    run = Run(slots=slots, checks=checks)
    stop = asyncio.Event()

    async def sampler() -> None:
        while not stop.is_set():
            await asyncio.to_thread(_sample, run)
            await asyncio.sleep(SAMPLE_SECONDS)

    async def canary() -> None:
        while not stop.is_set():
            due = time.perf_counter() + CANARY_SECONDS
            await asyncio.sleep(CANARY_SECONDS)
            run.lateness.append(max(0.0, time.perf_counter() - due))

    watchers = [asyncio.create_task(sampler()), asyncio.create_task(canary())]
    started = time.perf_counter()
    await asyncio.gather(*(_one_check(run, url, channel) for _ in range(checks)))
    run.seconds = time.perf_counter() - started
    stop.set()
    await asyncio.gather(*watchers)
    return run


def _middle(values: list[float]) -> float:
    return statistics.median(values) if values else 0.0


def _high(values: list[float]) -> float:
    """The 95th percentile, or the largest of a short list."""
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))]


def _report(run: Run) -> str:
    megabytes = run.most_memory / (1024 * 1024)
    answered, busiest = run.start_to_end, max(run.processor, default=0)
    late = [value * 1000 for value in run.lateness]
    return (
        f"  slots {run.slots:>2}: {run.checks} checks in {run.seconds:5.1f} s"
        f" | one check {_middle(run.in_slot):4.1f} s (95th {_high(run.in_slot):4.1f})"
        f" | arrival to answer {_middle(answered):5.1f} s (95th {_high(answered):5.1f})"
        f" | browsers at once {run.most_browsers:>2}, {megabytes:6.0f} MB"
        f" | processors {_middle(run.processor):3.0f}% (peak {busiest:3.0f}%)"
        f" | timer late {_middle(late):4.0f} ms (95th {_high(late):4.0f})"
        f" | turned away {run.turned_away}, failed {run.failed}"
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """The command line."""
    parser = argparse.ArgumentParser(description="Measure what browser checks cost at once.")
    parser.add_argument("--checks", type=int, default=16, help="checks arriving together")
    parser.add_argument(
        "--slots", default="", help="slot counts to try, comma-separated (default: checks,4)"
    )
    parser.add_argument(
        "--channel", default="chromium",
        help='the browser build: "chromium" (as a page capture) or "" for the headless shell',
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Serve the page, run each configuration, print one line for each."""
    try:
        import psutil
    except ImportError:
        print("This measurement needs psutil: pip install psutil", file=sys.stderr)
        return 2

    args = parse_args(argv)
    counts = [int(item) for item in args.slots.split(",") if item.strip()] or [args.checks, 4]

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/certificate"
    psutil.cpu_percent(interval=None)  # the first reading is meaningless; take it now

    print(
        f"{args.checks} browser checks arriving together, on {psutil.cpu_count()} logical "
        f"processors with {psutil.virtual_memory().available / 1024**3:.1f} GB free."
    )
    each = FIRST_GUESS_BYTES
    try:
        for slots in counts:
            wanted = each * min(slots, args.checks)
            free = psutil.virtual_memory().available
            if wanted > free - HEADROOM_BYTES:
                print(
                    f"  slots {slots:>2}: not run - about {wanted / 1024**3:.1f} GB of browsers "
                    f"against {free / 1024**3:.1f} GB free."
                )
                continue
            run = asyncio.run(_measure(slots, args.checks, url, args.channel or None))
            print(_report(run))
            if run.most_browsers:
                each = max(each, run.most_memory // run.most_browsers)
    finally:
        server.shutdown()
        browser_slots.reset()
    return 0


if __name__ == "__main__":
    sys.exit(main())
