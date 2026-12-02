from datetime import datetime

from src.stats import DAY, MONTH, WEEK, Play, buckets, period_range, summarise, year_review, years, previous_range, compare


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


def song(when: float, artist: str, title: str = "Song") -> Play:
    return Play(when, artist, artist, "", title)


def test_year_review():
    plays = [
        song(at(2025, 1, 2, 12), "Old"),
        song(at(2025, 12, 31, 23, 59), "Old"),
        song(at(2026, 1, 1, 0, 0), "Old"),
        song(at(2026, 1, 2, 9), "New"),
        song(at(2026, 1, 2, 10), "New"),
        song(at(2026, 1, 3, 9), "New", "Other"),
        song(at(2026, 5, 3, 9), "Old"),
    ]
    review = year_review(plays, 2026, datetime(2026, 12, 2))
    assert review.so_far and review.summary.plays == 5 and len(review.summary.timeline) == 12
    assert review.before.plays == 1  # only as far into 2025
    assert [entry and entry.name for entry in review.month_artists[:5]] == ["New", None, None, None, "Old"]
    assert [entry.name for entry in review.new_artists] == ["New"] and review.new_artist_count == 1
    assert review.busiest_day == (datetime(2026, 1, 2), 2)
    assert review.streak == (datetime(2026, 1, 1), 3)
    assert review.favourite_hour == (9, 3)
    assert review.on_repeat[0].name == "Song" and review.on_repeat[0].count == 2
    over = year_review(plays, 2026, datetime(2027, 2, 1))
    assert not over.so_far and over.before.plays == 2
    first = year_review(plays, 2025, datetime(2026, 12, 2))
    assert first.before is None and first.new_artists is None
    short = year_review(plays[1:], 2026, datetime(2026, 12, 2))  # a day of history before
    assert short.before is None and short.new_artists is None
    assert years(plays) == [2026, 2025]


def test_year_review_edges():
    empty = year_review([], 2026, datetime(2026, 12, 2))
    assert empty.busiest_day is None and empty.streak is None and empty.on_repeat is None
    leap = year_review([song(at(2027, 1, 1, 1), "A")], 2028, datetime(2028, 2, 29, 12))
    assert leap.before.plays == 1


def test_plays_of_unknown_time():
    plays = [
        song(at(2026, 3, 2, 9), "Timed"),
        *(Play(at(2026, 11, 17, hour), "Made Up", "", "", "Song", time_known=False) for hour in range(5)),
    ]
    review = year_review(plays, 2026, datetime(2026, 12, 2))
    assert (review.summary.plays, review.summary.untimed) == (6, 5)
    assert review.summary.top_artists[0].name == "Made Up"
    assert sum(count for _m, count in review.summary.timeline) == 1
    assert review.month_artists[10] is None
    assert review.busiest_day == (datetime(2026, 3, 2), 1)
    assert review.favourite_hour == (9, 1) and review.on_repeat is None
    assert summarise(plays, datetime(2026, 11, 1), datetime(2026, 12, 1), DAY).left_out == 5


def test_previous_range():
    first = datetime(2025, 1, 1, 9)
    start, end = datetime(2026, 11, 3), datetime(2026, 12, 3)
    assert previous_range("30d", start, end, first) == (datetime(2026, 10, 4), start)
    assert previous_range("year", datetime(2026, 1, 1), end, first) == (datetime(2025, 1, 1), datetime(2025, 12, 3))
    assert previous_range("30d", start, end, datetime(2026, 10, 20)) is None  # history too short
    assert previous_range("all", start, end, first) is None


def test_rank_changes():
    earlier = [song(at(2026, 10, 1, n), name) for n, name in enumerate("AAABBCD")]
    now = [song(at(2026, 11, 1, n), name) for n, name in enumerate("BBBBBAAAADDDCCE")]
    before = summarise(earlier, datetime(2026, 10, 1), datetime(2026, 10, 31), DAY)
    top = summarise(now, datetime(2026, 11, 1), datetime(2026, 11, 30), DAY).top_artists
    compare(top, before.artist_counts)
    assert [(e.name, e.change, e.is_new) for e in top] == [
        ("B", 1, False), ("A", -1, False),
        ("D", 0, False), ("C", 0, False),  # level before: neither moved
        ("E", None, True),
    ]
