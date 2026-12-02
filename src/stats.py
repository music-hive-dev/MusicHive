"""What the Statistics tab shows, worked out from the play log: charts of the most
played artists, albums and songs, plays over time and the listening clock, for a
chosen period. Plain Python, so it can be tested without a window; stats_view.py
draws it.

Plays come from a library's play_log (its own songs) and other_plays (imported
plays of songs it does not have, play_history.py). Times are local.
"""

import bisect
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from src.library_db import track_key

# The periods, in the order of the statsPeriod combo box in player.ui.
PERIODS = ("7d", "30d", "90d", "12m", "year", "last_year", "all")
DAY, WEEK, MONTH = "day", "week", "month"
TOP = 10  # entries in each chart


@dataclass(frozen=True)
class Play:
    when: float  # Unix time the play started
    artist: str
    album_artist: str
    album: str
    title: str
    row: int = -1  # the song's row in the library model; -1: not in the library
    length: float = 0.0  # seconds; 0 if not known


@dataclass
class Ranked:
    """One entry of a top chart."""

    name: str
    detail: str  # the second line: the artist of an album or song
    count: int
    rows: list[int] = field(default_factory=list)  # its songs in the library, most played first


@dataclass
class Summary:
    start: datetime
    end: datetime
    bucket: str  # DAY, WEEK or MONTH
    plays: int = 0
    seconds: float = 0.0  # listening time (songs of unknown length count as the average one)
    artists: int = 0
    songs: int = 0
    timeline: list[tuple[datetime, int]] = field(default_factory=list)  # (bucket start, plays)
    clock: list[list[int]] = field(default_factory=lambda: [[0] * 24 for _ in range(7)])  # [weekday][hour]
    top_artists: list[Ranked] = field(default_factory=list)
    top_albums: list[Ranked] = field(default_factory=list)
    top_songs: list[Ranked] = field(default_factory=list)


def _month_start(moment: datetime, back: int = 0) -> datetime:
    """The first day of the month `back` months before `moment`'s."""
    month = moment.year * 12 + moment.month - 1 - back
    return datetime(month // 12, month % 12 + 1, 1)


def period_range(period: str, now: datetime, first_play: datetime | None) -> tuple[datetime, datetime, str]:
    """(start, end, bucket) of a period: plays from start up to (not including) end."""
    today = datetime(now.year, now.month, now.day)
    end = today + timedelta(days=1)
    if period == "7d":
        return today - timedelta(days=6), end, DAY
    if period == "30d":
        return today - timedelta(days=29), end, DAY
    if period == "90d":
        start = today - timedelta(days=89)
        return start - timedelta(days=start.weekday()), end, WEEK  # whole weeks, from Monday
    if period == "12m":
        return _month_start(now, 11), end, MONTH
    if period == "year":
        return datetime(now.year, 1, 1), end, MONTH
    if period == "last_year":
        return datetime(now.year - 1, 1, 1), datetime(now.year, 1, 1), MONTH
    start = _month_start(first_play or now)
    return start, end, MONTH


def buckets(start: datetime, end: datetime, bucket: str) -> list[datetime]:
    """The start of every day, week or month from start until end."""
    starts = []
    moment = start
    while moment < end:
        starts.append(moment)
        if bucket == DAY:
            moment += timedelta(days=1)
        elif bucket == WEEK:
            moment += timedelta(days=7)
        else:
            moment = _month_start(moment, -1)
    return starts


def _rank(counts: Counter, names: dict, details: dict, rows: dict[object, Counter]) -> list[Ranked]:
    ranked = []
    for key, count in counts.most_common(TOP):
        songs = rows.get(key, Counter())
        ranked.append(Ranked(names[key], details.get(key, ""), count, [row for row, _n in songs.most_common()]))
    return ranked


def summarise(plays: list[Play], start: datetime, end: datetime, bucket: str) -> Summary:
    """Everything the tab shows for the plays from start until end."""
    summary = Summary(start, end, bucket)
    starts = buckets(start, end, bucket)
    per_bucket = [0] * len(starts)
    first, last = start.timestamp(), end.timestamp()
    stamps = [moment.timestamp() for moment in starts]

    artist_counts: Counter = Counter()
    album_counts: Counter = Counter()
    song_counts: Counter = Counter()
    spellings: dict[str, Counter] = {}  # artist key: how it is written
    names: dict[object, str] = {}
    details: dict[object, str] = {}
    rows: dict[object, Counter] = {}
    known_seconds = 0.0
    known = 0

    for play in plays:
        if not first <= play.when < last:
            continue
        summary.plays += 1
        per_bucket[bisect.bisect_right(stamps, play.when) - 1] += 1
        moment = datetime.fromtimestamp(play.when)
        summary.clock[moment.weekday()][moment.hour] += 1
        if play.length > 0:
            known_seconds += play.length
            known += 1

        artist_key = ""
        if play.artist.strip():
            artist_key = play.artist.strip().casefold()
            artist_counts[artist_key] += 1
            spellings.setdefault(artist_key, Counter())[play.artist.strip()] += 1
        if play.album.strip():
            owner = (play.album_artist or play.artist).strip()
            album_key = ("album", owner.casefold(), play.album.strip().casefold())
            album_counts[album_key] += 1
            names.setdefault(album_key, play.album.strip())
            details.setdefault(album_key, owner)
            if play.row >= 0:
                rows.setdefault(album_key, Counter())[play.row] += 1
        song_key = ("row", play.row) if play.row >= 0 else ("song", track_key(play.artist, play.title))
        song_counts[song_key] += 1
        names.setdefault(song_key, play.title)
        details.setdefault(song_key, play.artist)
        if play.row >= 0:
            rows.setdefault(song_key, Counter())[play.row] += 1
            if artist_key:
                rows.setdefault(artist_key, Counter())[play.row] += 1

    for key, written in spellings.items():
        names[key] = written.most_common(1)[0][0]
    if known:
        summary.seconds = known_seconds + (summary.plays - known) * (known_seconds / known)
    summary.artists = len(artist_counts)
    summary.songs = len(song_counts)
    summary.timeline = list(zip(starts, per_bucket))
    summary.top_artists = _rank(artist_counts, names, {}, rows)
    summary.top_albums = _rank(album_counts, names, details, rows)
    summary.top_songs = _rank(song_counts, names, details, rows)
    return summary
