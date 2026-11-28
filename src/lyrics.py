"""Reading lyrics, timed (LRC format) or plain.

A timed line looks like "[00:06.71]Gravity". There can be several times in front
of one line, words can have their own <00:07.10> times, and tags such as
"[ar:Artist]" describe the song rather than being lyrics.
"""

import re
from dataclasses import dataclass, field

_LINE_TIME = re.compile(r"\[(\d+):(\d{1,2}(?:[.:]\d{1,3})?)\]")
_WORD_TIME = re.compile(r"<\d+:\d{1,2}(?:[.:]\d{1,3})?>")
_INFO_TAG = re.compile(r"^\[[a-zA-Z]+:.*\]$")
_OFFSET_TAG = re.compile(r"^\[offset:\s*([+-]?\d+)\s*\]$", re.IGNORECASE)


@dataclass
class Lyrics:
    texts: list[str] = field(default_factory=list)
    times_ms: list[int] = field(default_factory=list)  # one per line; empty if not timed


def _milliseconds(minutes: str, seconds: str) -> int:
    return int(minutes) * 60_000 + round(float(seconds.replace(":", ".")) * 1000)


def parse_lyrics(text: str) -> Lyrics:
    """Understand lyrics text. Timed lines come back in time order."""
    timed: list[tuple[int, str]] = []
    plain: list[str] = []
    offset = 0
    for raw_line in text.splitlines():
        line = raw_line.strip()
        offset_tag = _OFFSET_TAG.match(line)
        if offset_tag:
            offset = int(offset_tag.group(1))
            continue
        times = []
        position = 0
        while match := _LINE_TIME.match(line, position):
            times.append(_milliseconds(match.group(1), match.group(2)))
            position = match.end()
        if times:
            words = _WORD_TIME.sub("", line[position:]).strip()
            timed.extend((time_ms, words) for time_ms in times)
        elif not _INFO_TAG.match(line):
            plain.append(line)
    if not timed:
        while plain and not plain[0]:
            del plain[0]
        return Lyrics(plain)
    timed.sort(key=lambda entry: entry[0])
    # A positive offset means the lyrics should come earlier.
    return Lyrics([words for _, words in timed], [max(0, ms - offset) for ms, _ in timed])


# ----- moving the timing (the tag editor's Lyrics tab) -----

_TIME_TAG = re.compile(r"([\[<])(\d+):(\d{1,2})(?:([.:])(\d{1,3}))?([\]>])")


def is_timed(text: str) -> bool:
    """Whether the lyrics have any line times to move."""
    return any(_LINE_TIME.match(line.strip()) for line in text.splitlines())


def shift_lyrics(text: str, ms: int) -> str:
    """Timed lyrics with every time moved by `ms` (later if positive): line times
    "[01:23.45]" and word times "<01:23.45>" alike, each written as it was (with
    hundredths or thousandths). Nothing goes below 0:00. Info lines such as
    "[ar:Artist]" and the words themselves stay as they are."""

    def moved(match: re.Match) -> str:
        opening, minutes, seconds, mark, fraction, closing = match.groups()
        digits = len(fraction) if fraction else 2
        fraction_ms = int((fraction or "0").ljust(3, "0")[:3])
        total = max(0, (int(minutes) * 60 + int(seconds)) * 1000 + fraction_ms + ms)
        minutes, rest = divmod(total, 60_000)
        seconds, millis = divmod(rest, 1000)
        part = f"{millis:03d}"[:digits] if digits <= 3 else f"{millis:03d}"
        return f"{opening}{minutes:02d}:{seconds:02d}{mark or '.'}{part}{closing}"

    lines = []
    for line in text.splitlines():
        if _INFO_TAG.match(line.strip()) and not _LINE_TIME.match(line.strip()):
            lines.append(line)  # "[ar:…]", "[offset:…]" and the like
        else:
            lines.append(_TIME_TAG.sub(moved, line))
    ending = "\n" if text.endswith("\n") else ""
    return "\n".join(lines) + ending


# ----- tapping in the timing (the tag editor's Lyrics tab) -----


def untimed_lines(text: str) -> list[str]:
    """The lines of lyrics with their line and word times taken off, ready to be
    timed afresh. Info lines such as "[ar:Artist]" stay as they are."""
    lines = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if _INFO_TAG.match(line) and not _LINE_TIME.match(line):
            lines.append(line)
            continue
        position = 0
        while match := _LINE_TIME.match(line, position):
            position = match.end()
        lines.append(_WORD_TIME.sub("", line[position:]).strip())
    return lines


def is_sung_line(line: str) -> bool:
    """Whether a line from untimed_lines() is one to time (not empty, not info)."""
    return bool(line) and not _INFO_TAG.match(line)


def line_time(ms: int) -> str:
    """A line time as LRC writes it: "[01:23.45]"."""
    minutes, rest = divmod(max(0, ms), 60_000)
    return f"[{minutes:02d}:{rest // 1000:02d}.{rest % 1000 // 10:02d}]"
