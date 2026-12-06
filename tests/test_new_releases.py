"""New releases by the library's artists (MusicBrainz answers made up)."""

import datetime
import threading

from src import new_releases
from src.new_releases import find_ids, find_releases, library_artists, titles

RADIOHEAD = "a74b1b7f-71a5-4011-9441-d0b5e4122711"
HEAVENLY = "d1a0301e-0000-4000-8000-000000000001"
OTHER_HEAVENLY = "d1a0301e-0000-4000-8000-000000000002"
TODAY = datetime.date(2026, 12, 6)


def group(title, date, kind="Album", by=RADIOHEAD, name="Radiohead", secondary=None, gid=None):
    return {
        "id": gid or f"rg-{title}", "title": title, "first-release-date": date, "primary-type": kind,
        "secondary-types": secondary or [],
        "artist-credit": [{"name": name, "artist": {"id": by, "name": name}}],
    }


def answering(monkeypatch, groups, log=None):
    def get(path, params, cancel=None):
        if log is not None:
            log.append(params["query"])
        return {"count": len(groups), "release-groups": groups}
    monkeypatch.setattr(new_releases, "_get", get)


def test_library_artists():
    songs = [("Radiohead", RADIOHEAD, "OK Computer", f"Song {n}") for n in range(3)]
    songs += [("Various Artists", "", "Hits", "x")] * 5
    songs += [("Once", "", "Only", "y")]  # too few songs
    songs += [("Heavenly", "", "Le Jardin de Heavenly", t) for t in "abc"]
    found = {artist.name: artist for artist in library_artists(songs)}
    assert set(found) == {"Radiohead", "Heavenly"}
    assert found["Radiohead"].mbid == RADIOHEAD
    assert "okcomputer" in found["Radiohead"].had
    assert found["Heavenly"].mbid == ""


def test_titles_without_brackets():
    assert "album" in titles("Album (Deluxe Edition)")


def test_ids_by_name_and_album(monkeypatch):
    answering(monkeypatch, [
        group("Le Jardin de Heavenly", "1992", by=HEAVENLY, name="Heavenly"),
        group("Something Else", "2001", by=OTHER_HEAVENLY, name="Heavenly"),
    ])
    artist = library_artists([("Heavenly", "", "Le Jardin de Heavenly", t) for t in "abc"])
    assert find_ids(artist, threading.Event()) == {"heavenly": HEAVENLY}


def test_new_releases(monkeypatch):
    log = []
    answering(monkeypatch, [
        group("New Album", "2026-11-20"),
        group("Coming", "2027-02-01", kind="Single"),
        group("OK Computer (Deluxe)", "2026-11-01"),  # had
        group("Best Of", "2026-10-01", secondary=["Compilation"]),
        group("Owned", "2026-10-01", gid="rg-owned"),
        group("Too Old", "2026-01-01"),
        group("Someone Else's", "2026-11-01", by=OTHER_HEAVENLY),
    ], log)
    found = find_releases(
        {RADIOHEAD: "Radiohead"}, {RADIOHEAD: titles("OK Computer")}, {"rg-owned"}, TODAY, threading.Event()
    )
    assert [release.title for release in found] == ["Coming", "New Album"]
    assert found[1].is_out(TODAY) and not found[0].is_out(TODAY)
    assert found[0].artist == "Radiohead"
    assert f"arid:({RADIOHEAD})" in log[0] and "firstreleasedate:[2026-09-07 TO 2027-06-04]" in log[0]

