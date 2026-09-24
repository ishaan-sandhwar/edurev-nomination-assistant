"""What a payment receipt says was paid.

A fee is what sets a certification's tier (``engine.py``, Rs 2,000 and Rs 10,000),
and when the catalogue does not know it and no lookup has found it, the student's
own receipt is the most direct evidence there is: the amount they actually paid.
It is read here off the page, on this machine, and the amount is the one the
receipt prints - never a figure worked out from it.

Only the amount is kept. A receipt also prints the payer's name, email, phone and
address, and none of that is needed to say what an exam cost.
"""

from __future__ import annotations

import re

from src.research.catalogue import to_inr
from src.research.schema import FactSource, Fee

# An amount with its currency on either side: "Rs 5,000", "₹12,829.50", "INR425",
# "$425.00", "425.00 USD", "5000 rupees". Spaced however the text layer or OCR
# spaced it.
_MONEY = re.compile(
    "(?:(?P<before>" + chr(0x20B9) + r"|\brs\.?|\binr|\busd|us\$|\$)\s*"
    r"(?P<amount>\d[\d,]*(?:\.\d{1,2})?))"
    r"|(?:(?P<amount_after>\d[\d,]*(?:\.\d{1,2})?)\s*(?P<after>\binr\b|\busd\b|\brupees\b))",
    re.IGNORECASE,
)

# The line a receipt prints its total on. Tried in this order, and on the page the
# last such line wins, because a receipt lists items first and totals them last.
_TOTAL_LABELS: tuple[str, ...] = (
    "amount paid",
    "total paid",
    "grand total",
    "total amount",
    "net amount",
    "net payable",
    "amount charged",
    "total",
)

NOTE = "as paid, from the receipt uploaded with it"


def _money(line: str) -> list[tuple[float, str]]:
    """Every amount on one line, with its currency."""
    found: list[tuple[float, str]] = []
    for match in _MONEY.finditer(line):
        raw = match.group("amount") or match.group("amount_after") or ""
        marker = (match.group("before") or match.group("after") or "").lower()
        try:
            value = float(raw.replace(",", ""))
        except ValueError:
            continue
        currency = "USD" if ("usd" in marker or "$" in marker) else "INR"
        found.append((value, currency))
    return found


def amount_paid(text: str, usd_to_inr: float) -> Fee | None:
    """The amount a receipt says was paid, or None when the page does not settle it.

    The total's own line decides, or the line below it in a table. With no labelled
    total, a page that prints one amount (however often) has said what was paid; a
    page with several different amounts and no total has not, and a guess among
    them would set a tier on a number the student never paid.
    """
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    for label in _TOTAL_LABELS:
        totals: list[tuple[float, str]] = []
        for at, line in enumerate(lines):
            if label not in line.lower():
                continue
            # Beside its label, or on the next line where a table puts the label
            # and the amount in rows of their own.
            beside = _money(line) or (_money(lines[at + 1]) if at + 1 < len(lines) else [])
            if beside:
                totals.append(beside[-1])
        if totals:
            value, currency = totals[-1]
            return _fee(value, currency, usd_to_inr)

    amounts = {entry for line in lines for entry in _money(line)}
    if len(amounts) == 1:
        value, currency = next(iter(amounts))
        return _fee(value, currency, usd_to_inr)
    return None


def _fee(value: float, currency: str, usd_to_inr: float) -> Fee | None:
    """The fee as the rest of the engine carries it, or None for an empty amount."""
    if value <= 0:
        return None
    return Fee(
        amount=value,
        currency=currency,
        inr=to_inr(value, currency, usd_to_inr),
        note=NOTE,
        source=FactSource.DOCUMENT,
    )


__all__ = ["NOTE", "amount_paid"]
