"""Measure every token pair the interface actually renders text on.

Run after any change to tokens.css. Contrast is the one thing about a palette
that cannot be judged by looking at it, and the light theme failed four pairs on
its first pass - all of them invisible to the eye and obvious to the arithmetic.
"""

from __future__ import annotations

import colorsys
import re
import sys
from pathlib import Path

TOKENS = Path("frontend/src/styles/tokens.css")

# (label, foreground token, background token, minimum ratio)
PAIRS = [
    ("body text", "--ink", "--paper", 4.5),
    ("soft text", "--ink-soft", "--paper", 4.5),
    ("faint text", "--ink-faint", "--surface", 3.0),
    ("brand link", "--brand", "--surface", 4.5),
    ("primary button", "--brand-ink", "--brand", 4.5),
    ("met chip", "--met", "--met-wash", 4.5),
    ("gap chip", "--gap", "--gap-wash", 4.5),
    ("unknown chip", "--unknown", "--unknown-wash", 4.5),
    ("pending chip", "--pending", "--pending-wash", 4.5),
]


def channel(value: float) -> float:
    """One sRGB channel, linearised."""
    value /= 255
    return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4


def parts(colour: str) -> tuple[int, int, int]:
    """A hex colour as three integers."""
    stripped = colour.lstrip("#")
    return tuple(int(stripped[index : index + 2], 16) for index in (0, 2, 4))  # type: ignore[return-value]


def luminance(colour: str) -> float:
    """Relative luminance, per WCAG."""
    red, green, blue = parts(colour)
    return 0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue)


def contrast(one: str, two: str) -> float:
    """Contrast ratio between two colours."""
    first, second = luminance(one), luminance(two)
    return (max(first, second) + 0.05) / (min(first, second) + 0.05)


def hue(colour: str) -> float:
    """Hue angle in degrees."""
    red, green, blue = (value / 255 for value in parts(colour))
    return colorsys.rgb_to_hls(red, green, blue)[0] * 360


def palette(source: str, opener: str) -> dict[str, str]:
    """Every colour token inside one block."""
    block = source.split(opener, 1)[1].split("\n}", 1)[0]
    return dict(re.findall(r"(--[a-z0-9-]+):\s*(#[0-9a-f]{6})", block))


def main() -> int:
    """Print every pair and return non-zero if any falls short."""
    source = TOKENS.read_text(encoding="utf-8")
    themes = {
        "LIGHT": palette(source, ":root {"),
        "DARK": palette(source, ':root[data-theme="dark"] {'),
    }

    failures = 0
    for name, tokens in themes.items():
        print(f"\n{name}")
        for label, front, back, needed in PAIRS:
            measured = contrast(tokens[front], tokens[back])
            passed = measured >= needed
            failures += not passed
            print(f"  {'ok ' if passed else 'LOW'} {label:<16} {measured:5.2f}  (needs {needed})")

    print("\nHue distance from the brand, in degrees:")
    for name, tokens in themes.items():
        distances = " ".join(
            f"{token[2:]}={abs(hue(tokens['--brand']) - hue(tokens[token])):>4.0f}"
            for token in ("--unknown", "--gap", "--met")
        )
        print(f"  {name}: {distances}")
    print(
        "  The brand sits close to both warm state colours in hue. They are kept\n"
        "  apart by treatment instead: the brand is a solid fill or a band, a state\n"
        "  is always a wash behind a border, and the two never share a component."
    )

    print(f"\n{failures} pair(s) below target")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
