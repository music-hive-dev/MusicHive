"""Auto-Tag's "Everything else": what MusicBrainz sends, as tags."""

import threading

import pytest

from src import auto_tag, musicbrainz_tags as mb
from src.auto_tag import AutoTagOptions, AutoTagSong, AutoTagTask
from src.musicbrainz import UnknownRelease

ID = "{}0000000-0000-0000-0000-000000000000".format
BAND = {"name": "Band", "artist": {"id": ID(1), "name": "Band", "sort-name": "Band, The"}}


def person(kind, name, *attributes):
    return {"type": kind, "target-type": "artist", "attributes": list(attributes), "artist": {"name": name}}


WORK = {"type": "performance", "target-type": "work", "work": {
    "id": ID(5), "title": "One", "languages": ["eng"], "iswcs": ["T-1"],
    "relations": [person("composer", "Ann"), person("lyricist", "Bob")]}}
ANSWER = {
    "id": ID(2), "title": "Album", "artist-credit": [BAND], "date": "1990-02-01", "country": "DE",
    "status": "Official", "barcode": "123", "text-representation": {"script": "Latn"},
    "label-info": [{"catalog-number": "C1", "label": {"name": "Label"}}, {"label": None}],
    "release-group": {"id": ID(3), "first-release-date": "1989", "primary-type": "Album", "secondary-types": ["Live"]},
    "relations": [person("producer", "Pat")],
    "media": [{"position": 1, "format": "CD", "tracks": [
        {"id": ID(6), "position": 1, "title": "One", "length": 200000, "recording": {
            "id": ID(7), "isrcs": ["DE1", "DE2"], "relations": [
                WORK, person("instrument", "Cas", "guest", "piano"), person("vocal", "Dee"),
                person("producer", "Own")]}},
        {"id": ID(8), "position": 2, "title": "Two", "recording": {"id": ID(9)}},
    ]}],
}


@pytest.fixture
def release():
    return mb.parse_release(ANSWER)


def test_all_tags_of_the_edition(release):
    tags = mb.everything(release, release.tracks[0], True)
    assert tags["composer"] == "Ann" and tags["lyricist"] == "Bob"
    assert tags["performer"] == "Cas (piano); Dee (vocals)"
    assert tags["producer"] == "Own; Pat"
    assert tags["isrc"] == "DE1; DE2" and tags["language"] == "eng"
    assert tags["catalognumber"] == "C1" and tags["publisher"] == "Label" and tags["barcode"] == "123"
    assert tags["releasetype"] == "album; live" and tags["originaldate"] == "1989"
    assert tags["musicbrainzworkid"] == ID(5) and tags["artistsort"] == "Band, The"


def test_another_edition_gives_only_what_belongs_to_the_song(release):
    tags = mb.everything(release, release.tracks[0], False)
    assert tags["composer"] == "Ann" and tags["producer"] == "Own"
    assert not {"barcode", "date", "publisher", "musicbrainzalbumid", "media", "tracknumber"} & tags.keys()


def test_which_track(release):
    one, two = release.tracks
    def of(tags, artist="Band", length=0):
        return mb.track_of(release, tags, artist, length)
    assert of({"musicbrainzreleasetrackid": ID(8)}) is two
    assert of({"musicbrainztrackid": ID(7)}) is one
    assert of({"musicbrainztrackid": ID(4), "title": "One"}) is None
    assert of({"title": "one", "tracknumber": "1/2"}, length=203000) is one
    assert of({"title": "One"}, length=240000) is None
    assert of({"title": "One", "tracknumber": "2"}) is None
    assert of({"title": "One"}, "Others") is None


def test_only_missing_tags():
    found = {"releasetype": "album", "composer": "Ann", "writer": "W", "isrc": "X", "originalyear": "1989"}
    has = {"musicbrainzalbumtype": "ep", "composer": "Me", "origyear": "1988", "isrc": " "}
    assert mb.missing_tags(found, has) == {"isrc": "X"}


def task(**song):
    song = AutoTagSong("x.mp3", "Band", "One", "Album", album_artist="Band", **song)
    return AutoTagTask(None, [song], AutoTagOptions(everything=True), threading.Event(), None), song


def test_a_deleted_release_is_looked_for_by_name(monkeypatch, release):
    def gone(mbid, cancel):
        raise UnknownRelease("gone")
    monkeypatch.setattr(auto_tag, "fetch_tagged_release", gone)
    monkeypatch.setattr(auto_tag, "find_tagged_releases", lambda *a: [release])
    work, song = task()
    found = work._everything(song, {"musicbrainzalbumid": ID(4), "title": "One"})
    assert found["composer"] == "Ann" and "barcode" not in found


def test_an_album_is_asked_for_once(monkeypatch, release):
    asked = []
    monkeypatch.setattr(auto_tag, "fetch_tagged_release", lambda mbid, c: asked.append(mbid) or release)
    work, song = task()
    for title in ("One", "Two"):
        found = work._everything(song, {"musicbrainzalbumid": ID(2), "title": title})
        assert found["barcode"] == "123"
    assert asked == [ID(2)]


def test_bootlegs_and_other_artists_are_left_out(monkeypatch, release):
    class C:  # what a search gives
        def __init__(self, mbid, title, status):
            self.mbid, self.title, self.status = mbid, title, status
    monkeypatch.setattr(mb, "search_releases", lambda *a: [
        C("b", "Album", "Bootleg"), C("d", "Album Deluxe", "Official"), C("a", "Album", "Official")])
    fetched = []
    monkeypatch.setattr(mb, "fetch_tagged_release", lambda i, c=None: fetched.append(i) or release)
    assert mb.find_tagged_releases("Band", "Album") == [release] and fetched == ["a"]
    assert mb.find_tagged_releases("Others", "Album") == []


@pytest.mark.parametrize("kind", ["mp3", "flac"])
def test_the_tags_come_back_from_a_file(kind, tmp_path, release):
    import shutil
    import subprocess

    from src.track_metadata import TagChanges, read_editable_file, write_tag_changes

    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg to make a short audio file")
    path = tmp_path / f"song.{kind}"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=0.2", str(path)], check=True)
    tags = mb.everything(release, release.tracks[0], True)
    write_tag_changes(path, TagChanges(tags))
    written = read_editable_file(path).tags
    assert {name: written.get(name) for name in tags} == tags
    assert mb.missing_tags(tags, written) == {}  # nothing to do the second time


def run_task(monkeypatch, lookup):
    """What AutoTagTask reports for two songs."""
    from types import SimpleNamespace

    import src.track_metadata as track_metadata

    reported = []
    signals = SimpleNamespace(
        auto_tag_progress=SimpleNamespace(emit=lambda *a: None),
        auto_tag_finished=SimpleNamespace(emit=lambda *a: reported.append(a)),
    )
    monkeypatch.setattr(track_metadata, "read_editable_file", lambda path: SimpleNamespace(tags={}))
    monkeypatch.setattr(AutoTagTask, "_everything", lookup)
    songs = [AutoTagSong(name, "Band", name, "Album") for name in ("a", "b")]
    AutoTagTask(None, songs, AutoTagOptions(everything=True), threading.Event(), signals).run()
    return reported[0]


def test_songs_count_as_checked_even_if_nothing_is_found(monkeypatch):
    results, _missing, problems, stopped, checked = run_task(
        monkeypatch, lambda self, song, tags: {"isrc": "X"} if song.path == "a" else {})
    assert results == [("a", [], {"isrc": "X"})] and checked == ["a", "b"]
    assert not problems and not stopped


def test_songs_do_not_count_as_checked_after_a_failure(monkeypatch):
    from src.musicbrainz import MusicBrainzError

    def lookup(self, song, tags):
        if song.path == "b":
            raise MusicBrainzError("busy")
        return {}
    *_rest, problems, _stopped, checked = run_task(monkeypatch, lookup)
    assert problems == "busy" and checked == ["a"]
