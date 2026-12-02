"""MusicBrainz IDs: written into files as Picard does, proposed by a lookup, and
sent to ListenBrainz."""

import shutil
import subprocess
from pathlib import Path

import pytest
from mutagen import File

from src.check_tags import Song
from src.listenbrainz import _metadata
from src.musicbrainz import Release, Track, known_release, propose_ids
from src.track_metadata import TagChanges, read_all_tags, write_tag_changes

RECORDING = "0334b281-76cb-4451-a4ea-8608fc09e20a"
RELEASE = "098060d4-ba3c-469d-88b0-08642261c7ab"
ARTIST = "056e4f3e-d505-4dad-8ec1-d04f521cbb56"
OTHER = "11111111-2222-3333-4444-555555555555"
IDS = {
    "musicbrainztrackid": RECORDING,
    "musicbrainzreleasetrackid": OTHER,
    "musicbrainzalbumid": RELEASE,
    "musicbrainzreleasegroupid": OTHER,
    "musicbrainzartistid": f"{ARTIST}; {OTHER}",
    "musicbrainzalbumartistid": ARTIST,
}


@pytest.fixture(params=["mp3", "flac", "ogg", "wav"])
def audio_file(request, tmp_path):
    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg to make a short audio file")
    path = tmp_path / f"song.{request.param}"
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=0.2", str(path)],
        check=True,
    )
    return path


def test_ids_are_written_and_read_back(audio_file):
    write_tag_changes(audio_file, TagChanges(dict(IDS)))
    tags = read_all_tags(File(str(audio_file)).tags)
    assert {name: tags.get(name) for name in IDS} == IDS


def test_ids_are_where_picard_puts_them(audio_file):
    write_tag_changes(audio_file, TagChanges(dict(IDS)))
    keys = {str(key) for key in File(str(audio_file)).tags.keys()}
    if audio_file.suffix in (".mp3", ".wav"):
        assert "UFID:http://musicbrainz.org" in keys
        assert "TXXX:MusicBrainz Album Id" in keys
        assert "TXXX:MusicBrainz Release Track Id" in keys
    else:
        assert {"musicbrainz_trackid", "musicbrainz_albumid", "musicbrainz_releasetrackid"} <= {
            key.lower() for key in keys
        }


def test_an_id_can_be_changed_and_removed(audio_file):
    write_tag_changes(audio_file, TagChanges(dict(IDS)))
    write_tag_changes(audio_file, TagChanges({"musicbrainztrackid": OTHER, "musicbrainzalbumid": ""}))
    audio = File(str(audio_file))
    tags = read_all_tags(audio.tags)
    assert tags["musicbrainztrackid"] == OTHER
    assert "musicbrainzalbumid" not in tags
    assert sum(1 for key in audio.tags.keys() if str(key).startswith("UFID")) <= 1


def make_song(number, title, ids=None):
    return Song(Path(f"/music/{number:02}.flac"), {"title": title}, number, 1, None, False, ids=ids or {})


def make_release():
    return Release(
        mbid=RELEASE,
        title="Discovery",
        artist="Daft Punk",
        date="2001-03-12",
        first_date="2001-03-12",
        discs={1: 2},
        tracks=[
            Track(1, 1, "One More Time", "Daft Punk", None, "rec-1", "track-1", ARTIST),
            Track(1, 2, "Aerodynamic", "Daft Punk", None, "rec-2", "track-2", ARTIST),
        ],
        release_group_id="group-1",
        artist_ids=ARTIST,
    )


def test_known_release_needs_half_the_songs():
    songs = [make_song(1, "One More Time"), make_song(2, "Aerodynamic"), make_song(3, "Digital Love")]
    songs[0].ids = {"musicbrainzalbumid": RELEASE.upper()}
    assert known_release(songs) == ""
    songs[1].ids = {"musicbrainzalbumid": RELEASE}
    assert known_release(songs) == RELEASE


def test_propose_ids_leaves_out_what_the_songs_already_have():
    songs = [make_song(1, "One More Time"), make_song(2, "Aerodynamic"), make_song(9, "Bonus")]
    songs[0].ids = {
        "musicbrainzalbumid": RELEASE.upper(),  # case does not matter
        "musicbrainzreleasegroupid": "group-1",
        "musicbrainzalbumartistid": ARTIST,
        "musicbrainztrackid": "rec-1",
        "musicbrainzreleasetrackid": "track-1",
        "musicbrainzartistid": ARTIST,
    }
    proposed = propose_ids(songs, make_release())
    assert songs[0].path not in proposed
    assert proposed[songs[1].path]["musicbrainztrackid"] == "rec-2"
    # A song that fits no track gets only the album's IDs.
    assert set(proposed[songs[2].path]) == {
        "musicbrainzalbumid", "musicbrainzreleasegroupid", "musicbrainzalbumartistid",
    }


def test_listenbrainz_gets_the_ids_and_drops_bad_ones():
    info = _metadata({
        "artist": "Daft Punk",
        "title": "Veridis Quo",
        "mbids": {**IDS, "musicbrainzalbumid": "not an id"},
    })["additional_info"]
    assert info["recording_mbid"] == RECORDING
    assert info["artist_mbids"] == [ARTIST, OTHER]
    assert "release_mbid" not in info
    assert "recording_mbid" not in _metadata({"artist": "a", "title": "t"})["additional_info"]
