"""Albums of the library released on today's date in an earlier year."""

import datetime
import re
from collections.abc import Callable, Sequence

from src.library_groups import TrackGroup

DATE_TAGS = ("originaldate", "date")  # the first release counts before a reissue's date
_FULL_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def release_date(tags: dict[str, str]) -> datetime.date | None:
    """The day a song's album first came out, or None if its tags don't say the day."""
    for name in DATE_TAGS:
        match = _FULL_DATE.match(tags.get(name, "").strip())
        if match is None:
            continue
        try:
            found = datetime.date(*map(int, match.groups()))
        except ValueError:
            continue
        # Many programs write 1 January when only the year is known.
        if name == "date" and (found.month, found.day) == (1, 1):
            continue
        return found
    return None


def albums_on(
    day: datetime.date, albums: Sequence[TrackGroup], tags_of: Callable[[int], dict[str, str]]
) -> list[tuple[int, TrackGroup]]:
    """(years ago, album) of the albums released on this day, the oldest first."""
    found = []
    for album in albums:
        dates = (release_date(tags_of(row)) for row in album.rows)
        date = next((d for d in dates if d is not None), None)
        if date is not None and (date.month, date.day) == (day.month, day.day) and date.year < day.year:
            found.append((day.year - date.year, album))
    found.sort(key=lambda entry: -entry[0])
    return found
