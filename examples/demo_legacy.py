"""Pinion demo legacy functions — copyright-clean, authored fresh for this demo.

These are deliberately legacy-styled pure functions (multiple branches,
exception paths, regex parsing) to exercise Pinion's analyzer/synthesizer/
sandbox/coverage/emitter pipeline end-to-end. They do not depend on or copy
any third-party OSS code.
"""

from __future__ import annotations

import re


_SLUG_NON_WORD = re.compile(r"[^A-Za-z0-9]+")


def slugify(text: str) -> str:
    """Convert a free-form string into a URL-safe slug.

    Rules:
      - Trim leading/trailing whitespace.
      - Lowercase the result.
      - Replace any run of non-word characters with a single hyphen.
      - Collapse adjacent hyphens.
      - Empty input or whitespace-only input -> "".
      - Raise TypeError when ``text`` is not a string.
    """
    if not isinstance(text, str):
        raise TypeError("slugify expects a str")

    stripped = text.strip()
    if not stripped:
        return ""

    lowered = stripped.lower()
    replaced = _SLUG_NON_WORD.sub("-", lowered)
    # collapse multiple hyphens just in case (regex already collapses runs of
    # non-word chars but a leading/trailing '-' is possible)
    while "--" in replaced:
        replaced = replaced.replace("--", "-")
    return replaced.strip("-")


_ISO_DURATION_RE = re.compile(
    r"^P"
    r"(?:(?P<days>\d+)D)?"
    r"(?:T"
    r"(?:(?P<hours>\d+)H)?"
    r"(?:(?P<minutes>\d+)M)?"
    r"(?:(?P<seconds>\d+)S)?"
    r")?$"
)


def parse_iso_duration(s: str) -> int:
    """Parse a tiny subset of ISO-8601 duration into total seconds.

    Supports patterns like ``P1D``, ``PT2H``, ``P1DT2H30M`` and combinations.
    Behavior contract:
      - ``s`` must be a non-empty string starting with ``P``.
      - At least one component (D/H/M/S) must be present.
      - Returns total seconds as int.
      - Raises ValueError on any malformed input.
      - Raises TypeError when ``s`` is not a string.
    """
    if not isinstance(s, str):
        raise TypeError("parse_iso_duration expects a str")

    if not s:
        raise ValueError("empty duration string")

    m = _ISO_DURATION_RE.match(s)
    if m is None:
        raise ValueError(f"invalid ISO duration: {s!r}")

    days = int(m.group("days") or 0)
    hours = int(m.group("hours") or 0)
    minutes = int(m.group("minutes") or 0)
    seconds = int(m.group("seconds") or 0)

    if days == 0 and hours == 0 and minutes == 0 and seconds == 0:
        # "P", "PT", etc. are syntactically odd; refuse to keep the contract sharp.
        raise ValueError(f"duration has no components: {s!r}")

    total = days * 86400 + hours * 3600 + minutes * 60 + seconds
    return total


_BYTE_UNITS = ("B", "KB", "MB", "GB", "TB", "PB")


def humanize_bytes(n: int) -> str:
    """Render an integer byte count as a human-friendly string.

    Examples:
      humanize_bytes(0)        == "0 B"
      humanize_bytes(512)      == "512 B"
      humanize_bytes(2048)     == "2.0 KB"
      humanize_bytes(-1024)    == "-1.0 KB"

    Raises:
      TypeError when ``n`` is not an int (booleans accepted as ints in
      Python; the contract here treats bool as not int explicitly).
      ValueError when |n| is too large to fit any of the known units.
    """
    if isinstance(n, bool) or not isinstance(n, int):
        raise TypeError("humanize_bytes expects an int")

    sign = "-" if n < 0 else ""
    value = float(abs(n))

    for unit in _BYTE_UNITS:
        if value < 1024.0:
            if unit == "B":
                return f"{sign}{int(value)} {unit}"
            return f"{sign}{value:.1f} {unit}"
        value /= 1024.0

    raise ValueError(f"value too large for known units: {n}")
