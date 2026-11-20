"""A picture of an issuer's page that verifies only through a camera.

Infosys Springboard publishes no page per certificate. Its verification page,
verify.onwingspan.com, has exactly one way in: point a camera at the certificate's
QR code. There is no address to open, no form to type into and no file to upload.
That is why ``capture.py`` - which opens addresses - never kept a picture of it, and
why the Committee saw "Issuer-confirmed" with nothing of the issuer's own to look at.

So this module holds the certificate's QR code up to that camera. Headless Chromium
is started with a fake camera whose only picture is the QR code, the issuer's page
is opened, its own "Scan QR code" button is pressed, and the page decodes the code,
checks the record itself and shows its answer - "Certificate Successfully Verified",
with the name and course it read. The picture is of that answer.

**What the page is shown.** The code is redrawn from the exact bytes this system read
off the certificate's QR code, square and at a whole number of pixels per module.
The scanner reads only a small window in the middle of the camera frame, and a
rescaled photograph of a dense code does not survive being read through it; a
redrawn one does (proven 2026-09-22 on his DBMS certificate: blurred crop, 30
seconds, nothing; redrawn, 4.8 seconds, verified). Same bytes, same record, same
signature - the page checks what the certificate carries, not something this system
made up.

**Second, never first.** It runs only after this system's own signature check has
passed (``signed_qr.py``), so the issuer's page is an independent second answer. It
changes no tier and no outcome: it adds a picture and a sentence.

**Held like ``capture.py``'s pictures.** Only the issuer's own domains are
reachable, service workers are blocked, websockets off the domains are closed, the
page must end on the issuer's domain, the picture is never cached, and it is deleted
with the documents when a decision is recorded (design rules §5). Off unless
VERIFICATION_BROWSER_CHECK is on.
"""

from __future__ import annotations

import contextlib
import logging
import tempfile
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import numpy
from PIL import Image

from src.browser_loop import with_a_browser_loop
from src.browser_slots import browser_slot
from src.extraction.schema import Extraction
from src.verification.capture import (
    MARK_COLOUR,
    MARK_LIMIT,
    MARK_SCRIPT,
    MAX_PAGE_TEXT_CHARS,
    SCANNED_BY_ISSUER,
    VIEWPORT,
    RenderedRecord,
    _picture,
    _wait_for_record,
    capture_enabled,
    names_the_holder,
)
from src.verification.network import retried_async
from src.verification.schema import DocumentVerification, PageCapture
from src.verification.signed_qr import (
    SignatureOutcome,
    SignedRecord,
    SigningIssuer,
    check_signature,
    credential_from_payload,
)

logger = logging.getLogger(__name__)

# The camera frame, square. The scanner reads the centred two-thirds of the shorter
# side and scales that window to 400 px, so a 600 px frame is read at 1:1.
FEED_SIZE = 600
SCAN_WINDOW = FEED_SIZE * 2 // 3
# Chrome loops the file, so a few identical frames are a steady picture.
FEED_FRAMES = 5
FEED_RATE = 30
# Pixels per module when the code fits at that size; smaller codes are drawn larger.
MAX_MODULE_PX = 6
QUIET_ZONE_MODULES = 4
PAGE_TIMEOUT_MS = 30_000
# How long the page's own scanner is given to read the code and show its answer.
# It took under five seconds on 2026-09-22.
SCAN_WAIT_MS = 20_000


@dataclass(frozen=True)
class ScannerRoute:
    """How one issuer's scanner page is driven: the button to press, the answer to wait for."""

    button_text: str
    result_selector: str


# Keyed by ``SigningIssuer.key``. Read off the page on 2026-09-18 and again on
# 2026-09-22: the scanner opens from "Scan QR code", and the verified record is drawn
# inside ``app-certificate-status``.
SCANNER_ROUTES: dict[str, ScannerRoute] = {
    "infosys_springboard": ScannerRoute("Scan QR code", "app-certificate-status"),
}


# ---------------------------------------------------------------------------
# The picture the camera shows
# ---------------------------------------------------------------------------


def redraw(payload: bytes) -> Image.Image:
    """The QR code for exactly these bytes, crisp, as large as fits the scan window.

    Drawn at a whole number of pixels per module so that no module is smeared
    across two; the quiet zone is part of the drawing.
    """
    import zxingcpp

    # Level M first, as the certificate's own code is; L holds more, for a record too
    # long for M. Neither changes a byte of what the code says.
    symbol = None
    for level in ("M", "L"):
        try:
            symbol = zxingcpp.create_barcode(
                payload, zxingcpp.BarcodeFormat.QRCode, ec_level=level
            )
            break
        except ValueError:
            continue
    if symbol is None:
        raise ValueError("the record is too long for a QR code")
    modules = numpy.array(symbol.to_image(scale=1, add_quiet_zones=False)).shape[0]
    fits = SCAN_WINDOW // (modules + 2 * QUIET_ZONE_MODULES)
    scale = max(1, min(MAX_MODULE_PX, fits))
    drawn = symbol.to_image(scale=scale, add_quiet_zones=True)
    return Image.fromarray(numpy.array(drawn)).convert("RGB")


def _y4m_planes(frame: Image.Image) -> bytes:
    """One RGB frame as limited-range BT.601 Y'CbCr 4:2:0, the layout Y4M C420 wants."""
    rgb = numpy.asarray(frame, dtype=numpy.float64)
    red, green, blue = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    luma = (0.299 * red + 0.587 * green + 0.114 * blue) * (219 / 255) + 16
    blue_diff = (-0.168736 * red - 0.331264 * green + 0.5 * blue) * (224 / 255) + 128
    red_diff = (0.5 * red - 0.418688 * green - 0.081312 * blue) * (224 / 255) + 128

    def clipped(values: numpy.ndarray) -> numpy.ndarray:
        """Rounded into the byte range."""
        return numpy.clip(numpy.round(values), 0, 255).astype(numpy.uint8)

    height, width = luma.shape
    # 4:2:0 - one chroma sample per 2x2 block, the average of the four.
    half = (height // 2, 2, width // 2, 2)
    chroma_b = blue_diff.reshape(half).mean(axis=(1, 3))
    chroma_r = red_diff.reshape(half).mean(axis=(1, 3))
    return clipped(luma).tobytes() + clipped(chroma_b).tobytes() + clipped(chroma_r).tobytes()


def write_feed(code: Image.Image, folder: Path) -> Path:
    """A Y4M file of the code centred on white, for Chromium's fake camera."""
    if code.width > SCAN_WINDOW or code.height > SCAN_WINDOW:
        raise ValueError("the code is larger than the scanner's window")
    frame = Image.new("RGB", (FEED_SIZE, FEED_SIZE), "white")
    frame.paste(code, ((FEED_SIZE - code.width) // 2, (FEED_SIZE - code.height) // 2))
    planes = _y4m_planes(frame)
    path = folder / "camera.y4m"
    with path.open("wb") as handle:
        handle.write(
            f"YUV4MPEG2 W{FEED_SIZE} H{FEED_SIZE} F{FEED_RATE}:1 Ip A1:1 C420mpeg2\n".encode()
        )
        for _ in range(FEED_FRAMES):
            handle.write(b"FRAME\n")
            handle.write(planes)
    return path


# ---------------------------------------------------------------------------
# What the browser may load, and the browser
# ---------------------------------------------------------------------------


def _on_issuer_domain(url: str, issuer: SigningIssuer) -> bool:
    """Whether an address sits on one of the issuer's own domains."""
    if "://" not in url:
        return False
    host = url.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0].lower()
    if "@" in url.split("://", 1)[1].split("/", 1)[0]:
        return False  # user-info in an address is a way of lying about the host
    return any(host == domain or host.endswith(f".{domain}") for domain in issuer.domains)


def may_load(request_url: str, issuer: SigningIssuer) -> bool:
    """Whether the scanner page may make this request. Its own domains, and nothing else.

    Everything the page needed on 2026-09-22 came from verify.onwingspan.com itself -
    thirteen requests, scripts, styles and images - so no asset host is allowed.
    """
    return request_url.startswith(("data:", "blob:")) or _on_issuer_domain(request_url, issuer)


class ScannerRenderer(Protocol):
    """Anything that shows an issuer's scanner page a camera feed and returns its answer."""

    async def render(
        self, issuer: SigningIssuer, route: ScannerRoute, feed: Path, candidate_name: str
    ) -> RenderedRecord: ...


class PlaywrightScannerRenderer:
    """Headless Chromium with a fake camera, able to reach only the issuer."""

    @with_a_browser_loop
    async def render(
        self, issuer: SigningIssuer, route: ScannerRoute, feed: Path, candidate_name: str
    ) -> RenderedRecord:
        """Open the scanner, press its button, wait for its answer, take the picture."""
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return RenderedRecord("", "", error="the browser is not installed")

        try:
            async with browser_slot(), async_playwright() as driver:
                # The headless shell, not full Chromium: its fake camera is the one
                # proven against this page.
                browser = await driver.chromium.launch(
                    headless=True,
                    args=[
                        "--use-fake-device-for-media-stream",
                        "--use-fake-ui-for-media-stream",
                        f"--use-file-for-fake-video-capture={feed.as_posix()}",
                    ],
                )
                try:
                    context = await browser.new_context(
                        viewport=VIEWPORT, permissions=["camera"], service_workers="block"
                    )
                    page = await context.new_page()
                    page.set_default_timeout(PAGE_TIMEOUT_MS)
                    await page.route("**/*", _request_gate(issuer))
                    await page.route_web_socket(lambda _: True, _socket_gate(issuer))
                    await retried_async(
                        lambda: page.goto(
                            issuer.verify_url, wait_until="load", timeout=PAGE_TIMEOUT_MS
                        )
                    )
                    await page.get_by_text(route.button_text).first.click()
                    await page.wait_for_selector(route.result_selector, timeout=SCAN_WAIT_MS)
                    text = await _wait_for_record(page, candidate_name)

                    if not _on_issuer_domain(page.url, issuer):
                        return RenderedRecord(
                            page.url, "", error="the page ended off the issuer's own domains"
                        )
                    marked = False
                    if candidate_name and names_the_holder(text, candidate_name):
                        with contextlib.suppress(Exception):  # an outline is a courtesy
                            marked = (
                                await page.evaluate(
                                    MARK_SCRIPT, [candidate_name, MARK_COLOUR, MARK_LIMIT]
                                )
                                > 0
                            )
                    return RenderedRecord(page.url, text, await _picture(page), marked)
                finally:
                    await browser.close()
        except Exception as error:  # noqa: BLE001 - every browser failure reads alike
            logger.warning(
                "The scanner page of %s did not answer: %s", issuer.name, type(error).__name__
            )
            return RenderedRecord("", "", error="the issuer's scanner page did not answer")


def _request_gate(issuer: SigningIssuer) -> Any:
    """A route handler that lets through only what ``may_load`` allows."""

    async def gate(route: Any) -> None:
        if may_load(route.request.url, issuer):
            await route.continue_()
        else:
            await route.abort()

    return gate


def _socket_gate(issuer: SigningIssuer) -> Any:
    """A websocket handler that connects only to the issuer's own domains."""

    async def gate(socket: Any) -> None:
        address = socket.url.replace("wss://", "https://", 1).replace("ws://", "https://", 1)
        if _on_issuer_domain(address, issuer):
            socket.connect_to_server()
        else:
            await socket.close()

    return gate


# ---------------------------------------------------------------------------
# The upload pipeline stage
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Scan:
    """What the stage needs from the upload: the checked record and the bytes it came in."""

    issuer: SigningIssuer
    route: ScannerRoute
    payload: bytes = field(repr=False)


def _scan_for(record: SignedRecord | None, payloads: tuple[bytes, ...]) -> _Scan | None:
    """The scan to make, or None when there is nothing this stage may show a camera."""
    if record is None or record.outcome is not SignatureOutcome.CHECKS or record.issuer is None:
        return None
    route = SCANNER_ROUTES.get(record.issuer.key)
    if route is None:
        return None
    carrying = [payload for payload in payloads if credential_from_payload(payload) is not None]
    if len(carrying) > 1:
        # More than one record on the page: show the camera the one whose signature
        # checked, never a neighbour.
        carrying = [
            payload
            for payload in carrying
            if check_signature(credential_from_payload(payload)).outcome
            is SignatureOutcome.CHECKS
        ]
    return _Scan(record.issuer, route, carrying[0]) if carrying else None


async def capture_scanned_record(
    verification: DocumentVerification,
    extraction: Extraction,
    payloads: tuple[bytes, ...],
    record: SignedRecord | None,
    renderer: ScannerRenderer | None = None,
    earlier: PageCapture | None = None,
) -> DocumentVerification:
    """Show the issuer's scanner page this certificate's QR code, and keep its answer.

    ``earlier`` is a picture this student already had taken for the same file; it is
    reused rather than scanning again on every re-upload.
    """
    if not capture_enabled():
        return verification
    scan = _scan_for(record, payloads)
    if scan is None:
        return verification

    holder = (extraction.value("holder_name") or (record.holder_name if record else "")).strip()
    if (
        earlier is not None
        and earlier.address_source == SCANNED_BY_ISSUER
        and earlier.url == scan.issuer.verify_url
        and earlier.name_sought == bool(holder)
    ):
        return _attach(verification, earlier, scan.issuer)

    with tempfile.TemporaryDirectory(prefix="edurev-camera-") as folder:
        try:
            feed = write_feed(redraw(scan.payload), Path(folder))
        except (ValueError, ImportError) as error:
            logger.info("No camera feed for %s: %s", scan.issuer.name, error)
            return verification
        rendered = await (renderer or PlaywrightScannerRenderer()).render(
            scan.issuer, scan.route, feed, holder
        )

    if rendered.error or not rendered.image:
        logger.info("No picture of %s's answer: %s", scan.issuer.name, rendered.error or "empty")
        return replace(
            verification,
            notes=verification.notes
            + (
                f"{scan.issuer.name}'s own page could not be shown this QR code just now, "
                "so no picture of its answer was kept. The signature check above stands; "
                "the link opens the same page, which reads the code with a camera.",
            ),
        )

    capture = PageCapture(
        url=scan.issuer.verify_url,
        final_url=rendered.final_url,
        issuer_name=scan.issuer.name,
        captured_at=datetime.now(UTC).isoformat(timespec="seconds"),
        image=rendered.image,
        name_sought=bool(holder),
        names_holder=bool(holder) and names_the_holder(rendered.text, holder),
        marked=rendered.marked,
        page_text=" ".join(rendered.text.split())[:MAX_PAGE_TEXT_CHARS],
        address_source=SCANNED_BY_ISSUER,
    )
    return _attach(verification, capture, scan.issuer)


def _attach(
    verification: DocumentVerification, capture: PageCapture, issuer: SigningIssuer
) -> DocumentVerification:
    """The verification with the picture added and one sentence on what it shows.

    Nothing is raised or lowered: the signature already decided the tier, and a page
    that shows something unexpected is reported for a person to compare.
    """
    if capture.names_holder:
        said = (
            f"{issuer.name}'s own verification page read this certificate's QR code "
            "through its scanner and showed the record with the name printed on the "
            "certificate. A picture of its answer is kept for the Committee."
        )
    elif capture.name_sought:
        said = (
            f"{issuer.name}'s own verification page read this certificate's QR code, but "
            "the name printed on the certificate was not found on its answer. Compare the "
            "picture with the certificate."
        )
    else:
        said = (
            f"{issuer.name}'s own verification page read this certificate's QR code. No "
            "name was read off the certificate to look for, so compare the picture with it."
        )
    return replace(
        verification,
        capture=capture,
        notes=verification.notes + (said,),
        asks_for_a_person=verification.asks_for_a_person or not capture.names_holder,
    )


__all__ = [
    "FEED_SIZE",
    "SCANNER_ROUTES",
    "SCAN_WINDOW",
    "PlaywrightScannerRenderer",
    "ScannerRenderer",
    "ScannerRoute",
    "capture_scanned_record",
    "may_load",
    "redraw",
    "write_feed",
]
