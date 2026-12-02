from datetime import datetime

from src.stats import DAY, MONTH, WEEK, Play, buckets, period_range, summarise


def at(*parts) -> float:
    return datetime(*parts).timestamp()


def test_periods():
    now = datetime(2026, 12, 2, 15, 30)
    assert period_range("7d", now, None) == (datetime(2026, 11, 26), datetime(2026, 12, 3), DAY)
    start, end, bucket = period_range("90d", now, None)
    assert bucket == WEEK and start.weekday() == 0 and start <= datetime(2026, 9, 4)
    assert period_range("12m", now, None)[:2] == (datetime(2026, 1, 1), datetime(2026, 12, 3))
    assert period_range("last_year", now, None) == (datetime(2025, 1, 1), datetime(2026, 1, 1), MONTH)
    assert period_range("all", now, datetime(2025, 11, 30, 16))[0] == datetime(2025, 11, 1)


def test_buckets():
    assert len(buckets(datetime(2026, 11, 26), datetime(2026, 12, 3), DAY)) == 7
    months = buckets(datetime(2025, 11, 1), datetime(2026, 2, 5), MONTH)
    assert months == [datetime(2025, 11, 1), datetime(2025, 12, 1), datetime(2026, 1, 1), datetime(2026, 2, 1)]


def test_summary():
    plays = [
        Play(at(2026, 12, 1, 21, 5), "Sabaton", "Sabaton", "Heroes", "Primo Victoria", row=0, length=240),
        Play(at(2026, 12, 1, 21, 9), "sabaton", "Sabaton", "Heroes", "Primo Victoria", row=0, length=240),
        Play(at(2026, 12, 2, 9, 0), "Sabaton", "Sabaton", "Heroes", "To Hell and Back", row=1, length=180),
        Play(at(2026, 12, 2, 10, 0), "Queen", "", "", "Not Here"),  # not in the library, no length
        Play(at(2025, 1, 1, 10, 0), "Old", "", "Old", "Too Early", row=2, length=100),
    ]
    summary = summarise(plays, datetime(2026, 11, 26), datetime(2026, 12, 3), DAY)
    assert (summary.plays, summary.artists, summary.songs) == (4, 2, 3)
    assert summary.seconds == 660 + 220  # the unknown length counts as the average
    assert [plays for _day, plays in summary.timeline] == [0, 0, 0, 0, 0, 2, 2]
    assert summary.clock[datetime(2026, 12, 1).weekday()][21] == 2
    top = summary.top_artists[0]
    assert (top.name, top.count, top.rows) == ("Sabaton", 3, [0, 1])
    assert [(a.name, a.detail, a.count) for a in summary.top_albums] == [("Heroes", "Sabaton", 3)]
    songs = [(s.name, s.count, s.rows) for s in summary.top_songs]
    assert songs[0] == ("Primo Victoria", 2, [0])
    assert ("Not Here", 1, []) in songs


def test_empty_period():
    summary = summarise([], datetime(2026, 11, 26), datetime(2026, 12, 3), DAY)
    assert summary.plays == 0 and summary.seconds == 0 and summary.top_songs == []
