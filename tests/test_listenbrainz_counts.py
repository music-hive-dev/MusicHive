"""Downloading play counts from ListenBrainz: reading every listen, and putting
the counts into a library."""

import sqlite3

import pytest

from src import library_db, listenbrainz
from src.listenbrainz import ListenCount, fetch_listen_counts

RECORDING = "0334b281-76cb-4451-a4ea-8608fc09e20a"


def listen(when, artist, title, msid, recording=None):
    metadata = {"artist_name": artist, "track_name": title, "additional_info": {}}
    if recording:
        metadata["mbid_mapping"] = {"recording_mbid": recording}
    return {"listened_at": when, "recording_msid": msid, "track_metadata": metadata}


def test_every_listen_is_counted_once_across_pages(monkeypatch):
    # Three listens in the same second straddle the page boundary.
    history = sorted(
        [listen(100 + i, "A", "Song", f"m{i}") for i in range(4)]
        + [listen(50, "B", "Other", f"n{i}", RECORDING) for i in range(3)]
        + [listen(10, "A", "Song", "old")],
        key=lambda entry: -entry["listened_at"],
    )
    monkeypatch.setattr(listenbrainz, "LISTENS_PAGE", 5)

    def fake_request(token, path, body=None):
        if path.endswith("listen-count"):
            return {"payload": {"count": len(history)}}
        max_ts = int(path.split("max_ts=")[1]) if "max_ts=" in path else 10**9
        page = [entry for entry in history if entry["listened_at"] < max_ts][:5]
        return {"payload": {"listens": page}}

    monkeypatch.setattr(listenbrainz, "_request", fake_request)
    pages = []
    counts = fetch_listen_counts("token", "user", lambda page, total: pages.append((page, total)))
    assert sorted(counts, key=lambda c: c.title) == [
        ListenCount("B", "Other", (RECORDING,), 3),
        ListenCount("A", "Song", (), 5),
    ]
    assert pages[0] == (1, 2)


def test_a_rate_limit_is_waited_out(monkeypatch):
    calls = []

    def call():
        calls.append(1)
        if len(calls) < 3:
            raise listenbrainz.ListenBrainzError(429, "slow down", wait=0)
        return {"ok": True}

    monkeypatch.setattr(listenbrainz.time, "sleep", lambda seconds: None)
    assert listenbrainz._with_rate_limit(call) == {"ok": True}
    assert len(calls) == 3


@pytest.fixture
def db(tmp_path):
    path = tmp_path / library_db.DB_NAME
    conn = sqlite3.connect(path)
    conn.executescript(library_db._SCHEMA)
    conn.execute(f"PRAGMA user_version = {library_db.SCHEMA_VERSION}")
    conn.executemany(
        "INSERT INTO tracks (position, rel_path, title, artist, album, year) VALUES (?, ?, ?, ?, '', '')",
        [(0, "a.flac", "Veridis Quo", "Daft Punk"), (1, "b.flac", "Digital Love", "Daft Punk"),
         (2, "c.flac", "Untouched", "Nobody")],
    )
    conn.execute(
        "INSERT INTO track_tags (rel_path, name, value) VALUES ('a.flac', 'musicbrainztrackid', ?)",
        (RECORDING,),
    )
    conn.execute("INSERT INTO plays (rel_path, count, last_played) VALUES ('c.flac', 7, 5.0)")
    conn.commit()
    conn.close()
    return path


def test_counts_match_by_recording_then_by_name(db):
    changed = library_db.apply_listen_counts(db, [
        ListenCount("Daft Punk", "Veridis Quo (Edit)", (RECORDING,), 4),  # the ID decides
        ListenCount("daft punk", "Veridis Quo", (), 2),  # the same song by name: added
        ListenCount("Daft Punk", "Digital Love", (), 3),
        ListenCount("Someone", "Not Here", (), 9),
    ])
    assert changed == 2
    assert library_db.load_play_counts(db) == {"a.flac": 6, "b.flac": 3, "c.flac": 7}
