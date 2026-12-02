from pathlib import Path

from src.check_tags import Limits, Song, auto_tag_songs, find_issues

FULL = {"title": "T", "artist": "A", "albumartist": "A", "album": "X", "date": "2001", "genre": "Rock",
        "publisher": "P", "musicbrainztrackid": "id"}


def song(name: str, track: int, **values) -> Song:
    return Song(Path(f"/m/{name}.flac"), {**FULL, **values}, track, 1, None, False)


def test_missing_publisher_id_and_album_artist_only_when_wanted():
    songs = [song("a", 1, publisher=""), song("b", 2, musicbrainztrackid=""), song("c", 3)]
    assert find_issues(songs, Limits()) == []
    (issue,) = find_issues(songs, Limits(missing=frozenset({"publisher", "musicbrainztrackid"})))
    assert len(issue.problems) == 2
    assert {path.name: list(marks) for path, marks in issue.marks.items()} == {
        "a.flac": ["publisher"], "b.flac": ["musicbrainztrackid"],
    }
    nobody = [song("a", 1, albumartist=""), song("b", 2, albumartist="")]
    (issue,) = find_issues(nobody, Limits(missing=frozenset({"albumartist"})))
    assert len(issue.problems) == 1


def test_auto_tag_gets_only_songs_it_can_help():
    songs = [song("a", 1, genre=""), song("b", 2, musicbrainztrackid=""), song("c", 3),
             song("d", 4, title="", date="")]
    missing = frozenset({"genre", "date", "title", "musicbrainztrackid"})
    issues = find_issues(songs, Limits(missing=missing, mixed=False))
    assert [path.name for path in auto_tag_songs(issues)] == ["a.flac", "d.flac"]
    only_titles = find_issues(songs, Limits(missing=frozenset({"title"}), mixed=False))
    assert auto_tag_songs(only_titles) == []


def test_a_different_year_is_not_a_missing_one():
    songs = [song("a", 1), song("b", 2), song("c", 3, date="1999")]
    issues = find_issues(songs, Limits())
    assert issues and auto_tag_songs(issues) == []
