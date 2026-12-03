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

from src import same_name
from src.library_db import track_key

# The periods, in the order of the statsPeriod combo box in player.ui.
PERIODS = ("7d", "30d", "90d", "12m", "year", "last_year", "all")
DAY, WEEK, MONTH = "day", "week", "month"
TOP = 10  # entries in each chart
NEW_AFTER_DAYS = 180  # history needed before a year to tell which artists were new in it


@dataclass(frozen=True)
class Play:
    when: float  # Unix time the play started
    artist: str
    album_artist: str
    album: str
    title: str
    row: int = -1  # the song's row in the library model; -1: not in the library
    length: float = 0.0  # seconds; 0 if not known
    artist_id: str = ""  # only for artists that share their name (see same_name.py)
    artist_note: str = ""
    time_known: bool = True  # False: `when` was made up, only good enough for the year


@dataclass
class Ranked:
    """One entry of a top chart."""

    name: str
    detail: str  # the second line: the artist of an album or song
    count: int
    rows: list[int] = field(default_factory=list)  # its songs in the library, most played first
    key: object = None  # what tells it apart from other entries of its chart
    change: int | None = None  # places gained (or, below 0, lost) since the previous period
    before: int = 0  # its place then; 0: not played then, or nothing to compare with
    is_new: bool = False  # not played in the previous period

    @property
    def identity(self) -> str:
        """An artist's name, with its ID if it shares the name (see same_name.py)."""
        return same_name.identity(self.name, self.key.partition("\n")[2] if isinstance(self.key, str) else "")


@dataclass
class Summary:
    start: datetime
    end: datetime
    bucket: str  # DAY, WEEK or MONTH
    plays: int = 0
    seconds: float = 0.0  # listening time (songs of unknown length count as the average one)
    artists: int = 0
    songs: int = 0
    untimed: int = 0  # plays counted whose time is not known: not in the timeline and the clock
    left_out: int = 0  # plays of unknown time not counted, the period being too short to place them
    timeline: list[tuple[datetime, int]] = field(default_factory=list)  # (bucket start, plays)
    clock: list[list[int]] = field(default_factory=lambda: [[0] * 24 for _ in range(7)])  # [weekday][hour]
    top_artists: list[Ranked] = field(default_factory=list)
    top_albums: list[Ranked] = field(default_factory=list)
    top_songs: list[Ranked] = field(default_factory=list)
    artist_counts: Counter = field(default_factory=Counter)  # of every entry, by its Ranked.key
    album_counts: Counter = field(default_factory=Counter)
    song_counts: Counter = field(default_factory=Counter)


@dataclass
class YearReview:
    """A look back at one calendar year."""

    year: int
    summary: Summary
    so_far: bool  # the year is not over yet
    before: Summary | None = None  # the year before (as far into it), if the history covers it
    month_artists: list[Ranked | None] = field(default_factory=list)  # January first
    new_artists: list[Ranked] | None = None  # first played this year; None: too little earlier history to tell
    new_artist_count: int = 0
    busiest_day: tuple[datetime, int] | None = None  # (day, plays)
    streak: tuple[datetime, int] | None = None  # the most days in a row with music: (first day, days)
    favourite_hour: tuple[int, int] | None = None  # (hour, plays)
    on_repeat: tuple[Ranked, datetime] | None = None  # the most plays of one song in a day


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


def _artist_key(play: Play) -> str:
    return same_name.identity(play.artist.strip().casefold(), play.artist_id)


def _song_key(play: Play) -> tuple:
    return ("row", play.row) if play.row >= 0 else ("song", track_key(play.artist, play.title))


def _rank(counts: Counter, names: dict, details: dict, rows: dict[object, Counter]) -> list[Ranked]:
    ranked = []
    for key, count in counts.most_common(TOP):
        songs = rows.get(key, Counter())
        ranked.append(Ranked(names[key], details.get(key, ""), count, [row for row, _n in songs.most_common()], key))
    return ranked


def previous_range(period: str, start: datetime, end: datetime, first_play: datetime | None) -> tuple[datetime, datetime] | None:
    """The period before, as long as this one (for months and years: the same part of
    the year before). None if the history does not reach back to its start."""
    if period == "all" or first_play is None:
        return None
    if period in ("12m", "year", "last_year"):
        before = _same_day_before(start), _same_day_before(end)
    else:
        before = start - (end - start), start
    return before if first_play < before[0] + timedelta(days=1) else None


def compare(ranked: list[Ranked], counts: Counter) -> None:
    """Note how the entries of a chart moved since the period with these counts.
    Entries that were level then count as having had whichever of their shared
    places is nearest, so that ties do not look like moves."""
    for place, entry in enumerate(ranked, start=1):
        count = counts.get(entry.key, 0)
        entry.is_new = count == 0
        if entry.is_new:
            continue
        first = 1 + sum(1 for other in counts.values() if other > count)
        last = sum(1 for other in counts.values() if other >= count)
        entry.before = min(max(place, first), last)
        entry.change = entry.before - place


def summarise(plays: list[Play], start: datetime, end: datetime, bucket: str) -> Summary:
    """Everything the tab shows for the plays from start until end. Plays of unknown
    time count for periods shown by month, but not over time; shorter periods leave them out."""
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
        if not play.time_known and bucket != MONTH:
            summary.left_out += 1
            continue
        summary.plays += 1
        if play.time_known:
            per_bucket[bisect.bisect_right(stamps, play.when) - 1] += 1
            moment = datetime.fromtimestamp(play.when)
            summary.clock[moment.weekday()][moment.hour] += 1
        else:
            summary.untimed += 1
        if play.length > 0:
            known_seconds += play.length
            known += 1

        artist_key = ""
        if play.artist.strip():
            artist_key = _artist_key(play)
            if play.artist_note:
                details.setdefault(artist_key, play.artist_note)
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
        song_key = _song_key(play)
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
    summary.artist_counts, summary.album_counts, summary.song_counts = artist_counts, album_counts, song_counts
    summary.top_artists = _rank(artist_counts, names, details, rows)
    summary.top_albums = _rank(album_counts, names, details, rows)
    summary.top_songs = _rank(song_counts, names, details, rows)
    return summary


def years(plays: list[Play]) -> list[int]:
    """The calendar years with plays, newest first."""
    return sorted({datetime.fromtimestamp(play.when).year for play in plays}, reverse=True)


def _same_day_before(moment: datetime) -> datetime:
    """The same day a year earlier (29 February becomes 1 March)."""
    try:
        return moment.replace(year=moment.year - 1)
    except ValueError:
        return datetime(moment.year - 1, 3, 1)


def longest_streak(days: set[datetime]) -> tuple[datetime, int] | None:
    """(first day, how many) of the longest run of days; the earliest if several tie."""
    best = None
    run_start, length, previous = None, 0, None
    for day in sorted(days):
        if previous is not None and day == previous + timedelta(days=1):
            length += 1
        else:
            run_start, length = day, 1
        previous = day
        if best is None or length > best[1]:
            best = (run_start, length)
    return best


def year_review(plays: list[Play], year: int, now: datetime) -> YearReview:
    start, end = datetime(year, 1, 1), datetime(year + 1, 1, 1)
    so_far = year == now.year
    review = YearReview(year, summarise(plays, start, end, MONTH), so_far)
    first_play = datetime.fromtimestamp(min((play.when for play in plays), default=start.timestamp()))

    # Compared only with a year the history covers from its first days on.
    if first_play < datetime(year - 1, 1, 8):
        until = _same_day_before(now) if so_far else start
        review.before = summarise(plays, datetime(year - 1, 1, 1), until, MONTH)

    timed = [play for play in plays if play.time_known]
    for month in range(1, 13):
        month_start = datetime(year, month, 1)
        artists = summarise(timed, month_start, _month_start(month_start, -1), MONTH).top_artists
        review.month_artists.append(artists[0] if artists else None)

    first, last = start.timestamp(), end.timestamp()
    # With little history before the year, nearly everyone would count as new.
    tells_new = first_play <= start - timedelta(days=NEW_AFTER_DAYS)
    known = {_artist_key(play) for play in plays if play.when < first}
    this_year = [play for play in plays if first <= play.when < last]
    if tells_new:
        new = [p for p in this_year if p.artist.strip() and _artist_key(p) not in known]
        found = summarise(new, start, end, MONTH)
        review.new_artists, review.new_artist_count = found.top_artists, found.artists

    per_day: Counter = Counter()
    per_song: Counter = Counter()
    names: dict[tuple, Play] = {}
    for play in this_year:
        if not play.time_known:
            continue
        moment = datetime.fromtimestamp(play.when)
        day = datetime(moment.year, moment.month, moment.day)
        per_day[day] += 1
        song = (day, _song_key(play))
        per_song[song] += 1
        names.setdefault(song, play)
    if per_day:
        review.busiest_day = per_day.most_common(1)[0]
        review.streak = longest_streak(set(per_day))
        hours = [sum(line[hour] for line in review.summary.clock) for hour in range(24)]
        review.favourite_hour = max(enumerate(hours), key=lambda pair: pair[1])
        song, count = per_song.most_common(1)[0]
        if count > 1:
            play = names[song]
            review.on_repeat = (
                Ranked(play.title, play.artist, count, [play.row] if play.row >= 0 else []), song[0],
            )
    return review
