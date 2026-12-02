import json
import sqlite3
import zipfile

import pytest

from src import library_db
from src.library_db import increment_play_count
from src.play_history import HistoryPlay, _time, apply_everywhere, apply_to_library, read_file


@pytest.fixture
def db(tmp_path):
    path = tmp_path / library_db.DB_NAME
    conn = sqlite3.connect(path)
    conn.executescript(library_db._SCHEMA)
    conn.execute(f"PRAGMA user_version = {library_db.SCHEMA_VERSION}")
    conn.commit()
    conn.close()
    return path


def add_track(db, position, rel_path, artist, title, recording_id=""):
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO tracks (position, rel_path, title, artist, album, year) VALUES (?, ?, ?, ?, '', '')",
            (position, rel_path, title, artist),
        )
        if recording_id:
            conn.execute(
                "INSERT INTO track_tags (rel_path, name, value) VALUES (?, 'musicbrainztrackid', ?)",
                (rel_path, recording_id),
            )
    conn.close()


def rows(db, sql):
    with sqlite3.connect(db) as conn:
        result = conn.execute(sql).fetchall()
    conn.close()
    return result


def test_times():
    assert _time(1764521707) == 1764521707
    assert _time("1764521707") == 1764521707
    assert _time("2025-11-30T16:55:07Z") == 1764521707
    assert _time("2025-11-30T17:55:07+01:00") == 1764521707
    assert _time("30 Nov 2025 16:55") == 1764521700
    assert _time("30 Nov 2025, 16:55") == 1764521700
    assert _time("") == 0
    assert _time("yesterday") == 0


def test_reads_musichive_lastfm_json(tmp_path):
    path = tmp_path / "lastfm-scrobbles.json"
    path.write_text(json.dumps({"plays": [
        {"timestamp": 100, "artist": "A", "title": "T", "album": "X", "recording_mbid": "ABC"},
        {"timestamp": 0, "artist": "A", "title": "no time"},
    ]}))
    assert read_file(path) == [HistoryPlay(100, "A", "T", "X", "abc")]


def test_reads_listenbrainz_export_zip(tmp_path):
    listen = {"listened_at": 200, "track_metadata": {
        "artist_name": "A", "track_name": "T", "release_name": "X",
        "mbid_mapping": {"recording_mbid": "rec-1"},
    }}
    path = tmp_path / "export.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("user.json", json.dumps({"user_name": "me"}))
        archive.writestr("feedback.jsonl", json.dumps({"recording_msid": "x", "score": 1}))
        archive.writestr("listens/2025/11.jsonl", json.dumps(listen) + "\n" + json.dumps(
            {**listen, "listened_at": "2025-11-30T16:55:07+00:00"}
        ))
    assert read_file(path) == [HistoryPlay(200, "A", "T", "X", "rec-1"), HistoryPlay(1764521707, "A", "T", "X", "rec-1")]


def test_reads_listenbrainz_json_array(tmp_path):
    path = tmp_path / "listens.json"
    path.write_text(json.dumps([{"listened_at": 5, "track_metadata": {"artist_name": "A", "track_name": "T"}}]))
    assert read_file(path) == [HistoryPlay(5, "A", "T")]


def test_reads_lastfm_csv_with_and_without_header(tmp_path):
    with_header = tmp_path / "a.csv"
    with_header.write_text(
        "uts,utc_time,artist,artist_mbid,album,album_mbid,track,track_mbid\n"
        '1764521707,"30 Nov 2025, 16:55",A,,X,,T,REC\n'
    )
    assert read_file(with_header) == [HistoryPlay(1764521707, "A", "T", "X", "rec")]
    plain = tmp_path / "b.csv"
    plain.write_text("A,X,T,30 Nov 2025 16:55\n")
    assert read_file(plain) == [HistoryPlay(1764521700, "A", "T", "X")]


def test_file_without_plays_is_an_error(tmp_path):
    from src.play_history import HistoryError

    path = tmp_path / "empty.json"
    path.write_text("[]")
    with pytest.raises(HistoryError):
        read_file(path)


def test_import_matches_skips_known_and_raises_counts(db):
    add_track(db, 0, "a.flac", "Artist", "Song")
    add_track(db, 1, "b.flac", "Other", "Named Differently", recording_id="rec-b")
    increment_play_count(db, "a.flac", 1000.0, 1000.0)  # already logged
    plays = [
        HistoryPlay(1060, "artist", "song"),  # the logged play, a minute off
        HistoryPlay(500, "Artist", "Song"),
        HistoryPlay(700, "Someone", "Whatever", recording_id="rec-b"),
        HistoryPlay(800, "Missing", "Song", "Album"),
    ]
    result = apply_to_library(db, plays)
    assert (result.added, result.known, result.matched) == (2, 1, {0, 1, 2})
    assert sorted(rows(db, "SELECT rel_path, played_at FROM play_log")) == [
        ("a.flac", 500.0), ("a.flac", 1000.0), ("b.flac", 700.0),
    ]
    assert dict(rows(db, "SELECT rel_path, count FROM plays")) == {"a.flac": 2, "b.flac": 1}
    assert rows(db, "SELECT last_played FROM plays WHERE rel_path = 'a.flac'") == [(1000.0,)]
    assert rows(db, "SELECT artist, title, album, played_at FROM other_plays") == [("Missing", "Song", "Album", 800.0)]

    again = apply_to_library(db, plays)
    assert (again.added, again.known) == (0, 3)
    assert len(rows(db, "SELECT * FROM play_log")) == 3
    assert len(rows(db, "SELECT * FROM other_plays")) == 1


def test_counts_never_go_down(db):
    add_track(db, 0, "a.flac", "Artist", "Song")
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO plays (rel_path, count, last_played) VALUES ('a.flac', 50, 9000)")
    conn.close()
    apply_to_library(db, [HistoryPlay(100, "Artist", "Song")])
    assert rows(db, "SELECT count, last_played FROM plays") == [(50, 9000.0)]


def test_kept_plays_join_the_log_when_their_song_arrives(db):
    apply_to_library(db, [HistoryPlay(800, "Missing", "Song")])
    add_track(db, 0, "m.flac", "Missing", "Song")
    result = apply_to_library(db, [HistoryPlay(900, "Unrelated", "Thing")])
    assert result.added == 1
    assert rows(db, "SELECT rel_path, played_at FROM play_log") == [("m.flac", 800.0)]
    assert rows(db, "SELECT artist FROM other_plays") == [("Unrelated",)]


def test_plays_in_no_library_are_counted_once(tmp_path, db):
    second = tmp_path / "second.db"
    second.write_bytes(db.read_bytes())
    add_track(db, 0, "a.flac", "A", "One")
    add_track(second, 0, "b.flac", "B", "Two")
    result = apply_everywhere(
        [HistoryPlay(1, "A", "One"), HistoryPlay(2, "B", "Two"), HistoryPlay(3, "C", "Three")], [db, second]
    )
    assert (result.plays, result.added, result.libraries, result.elsewhere) == (3, 2, 2, 1)


def test_linking_plays_to_a_retagged_song(db):
    from src.play_history import link_song, unmatched_songs

    add_track(db, 0, "s.flac", "Hanamoto Saku", "Hontou da yo")
    old_name = [HistoryPlay(100, "花本朔", "本当だよ (feat. 花本朔)"), HistoryPlay(200, "花本朔", "本当だよ")]
    apply_to_library(db, old_name + [HistoryPlay(300, "Someone", "Else")])
    # Both spellings are one song (the featured artist aside), listed once.
    assert [(s.title.startswith("本当だよ"), s.plays) for s in unmatched_songs(db)] == [(True, 2), (False, 1)]

    result = link_song(db, "花本朔", "本当だよ", "s.flac")
    assert result.added == 2
    assert sorted(rows(db, "SELECT rel_path, played_at FROM play_log")) == [("s.flac", 100.0), ("s.flac", 200.0)]
    assert rows(db, "SELECT count FROM plays WHERE rel_path = 's.flac'") == [(2,)]
    assert [s.title for s in unmatched_songs(db)] == ["Else"]

    # Importing again goes by the link: nothing is added twice, nothing is kept apart.
    again = apply_to_library(db, old_name + [HistoryPlay(400, "花本朔", "本当だよ")])
    assert (again.added, again.known) == (1, 2)
    assert len(rows(db, "SELECT * FROM other_plays")) == 1


def test_links_follow_moved_and_removed_songs(db):
    from src.play_history import link_song

    add_track(db, 0, "old.flac", "A", "New Title")
    link_song(db, "A", "Old Title", "old.flac")
    library_db.move_tracks(db, {"old.flac": "new.flac"})
    assert rows(db, "SELECT rel_path FROM song_links") == [("new.flac",)]
    library_db.remove_track(db, "new.flac")
    assert rows(db, "SELECT * FROM song_links") == []


def test_re_dated_plays_get_their_time_back(db):
    from src.play_history import restore_times

    add_track(db, 0, "a.flac", "Artist", "Song")
    library_db.add_plays(db, [("a.flac", 300.0)])  # counted when the log was imported
    sent = [
        {"artist": "Artist", "title": "Song", "sent": 9000, "played": 300},
        {"artist": "Artist", "title": "Song", "sent": 9500, "played": 0},
    ]
    downloaded = [HistoryPlay(9000, "Artist", "Song"), HistoryPlay(9500, "Artist", "Song"),
                  HistoryPlay(20000, "Artist", "Song"), HistoryPlay(9000, "Other", "Song")]
    plays = restore_times(downloaded, sent)
    assert [(p.played_at, p.time_known) for p in plays] == [(300, True), (9500, False), (20000, True), (9000, True)]
    apply_to_library(db, plays)
    assert sorted(rows(db, "SELECT played_at, time_known FROM play_log")) == [(300.0, 1), (9500.0, 0), (20000.0, 1)]
    again = apply_to_library(db, plays)
    assert again.added == 0


def test_unknown_time_stays_marked_when_the_song_arrives(db):
    apply_to_library(db, [HistoryPlay(500, "Artist", "Song", time_known=False)])
    add_track(db, 0, "a.flac", "Artist", "Song")
    apply_to_library(db, [])
    assert rows(db, "SELECT played_at, time_known FROM play_log") == [(500.0, 0)]
