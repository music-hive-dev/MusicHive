"""Artists that share their name."""

from datetime import datetime
from pathlib import Path

from src import artist_info, stats
from src.library_groups import GROUPERS, group_key
from src.same_name import identity, mark, split_identity
from src.track_metadata import TrackInfo

INDIE = "d1a0301e-1167-42e8-bf89-c7835e0d3485"
METAL = "c61b5609-4578-4bc1-a1e0-a5a12a613af8"


def library(*songs):
    infos = [
        TrackInfo("t", artist=a, album_artist=a, album="Self", genre=g) for a, g, _id in songs
    ]
    tags = [{"musicbrainzartistid": i, "musicbrainzalbumartistid": i} if i else {} for _a, _g, i in songs]
    ids = mark(infos, lambda row: tags[row])
    return infos, ids


HEAVENLY = (
    ("Heavenly", "Rock, Indie Rock", INDIE), ("Heavenly", "Rock, Power Metal", METAL),
    ("heavenly", "Rock", ""), ("Other", "Rock", "a74b1b7f-71a5-4011-9441-d0b5e4122711"),
)


def test_split_into_groups():
    infos, ids = library(*HEAVENLY)
    folders = [Path("x")] * len(infos)
    for kind in ("artist", "album_artist"):
        groups = GROUPERS[kind](infos, folders)
        assert [(g.name.casefold(), g.artist_id, g.rows) for g in groups if g.name != "Other"] and len(groups) == 4
        for group in groups:
            assert all(group_key(kind, infos[row], folders[row]) == group.key for row in group.rows)
            assert identity(group.name, group.artist_id).casefold() == group.key
    notes = {g.artist_id: g.subtitle.split(" · ")[0] for g in GROUPERS["artist"](infos, folders)}
    assert notes[INDIE] == "Indie Rock" and notes[METAL] == "Power Metal"
    assert ids["other"] == {"a74b1b7f-71a5-4011-9441-d0b5e4122711"}


def test_their_albums_of_one_name_stay_apart():
    infos, _ids = library(*HEAVENLY[:2])
    assert len(GROUPERS["album"](infos, [Path("x")] * 2)) == 2


def test_one_id_changes_nothing():
    infos, _ids = library(HEAVENLY[0], HEAVENLY[2])
    assert all(not info.artist_id for info in infos)
    assert len(GROUPERS["artist"](infos, [Path("x")] * 2)) == 1


def test_several_ids_in_one_tag_do_not_count():
    infos, _ids = library(HEAVENLY[0], ("Heavenly", "Rock", f"{INDIE}; {METAL}"))
    assert not infos[0].artist_id


def test_marks_go_when_the_tags_agree_again():
    infos, _ids = library(*HEAVENLY[:2])
    mark(infos, lambda row: {"musicbrainzartistid": INDIE})
    assert not infos[0].artist_id and not infos[0].artist_note


def test_identity():
    assert split_identity(identity("A", "x")) == ("A", "x")
    assert split_identity("A") == ("A", "")


def test_statistics():
    when = datetime(2026, 5, 5).timestamp()
    plays = [
        stats.Play(when, "Heavenly", "", "", str(n), artist_id=i, artist_note=note)
        for n, (i, note) in enumerate([(INDIE, "Indie Rock"), (METAL, "Power Metal"), (METAL, "Power Metal")])
    ]
    top = stats.summarise(plays, datetime(2026, 1, 1), datetime(2027, 1, 1), stats.MONTH).top_artists
    assert [(r.name, r.detail, r.count, r.identity) for r in top] == [
        ("Heavenly", "Power Metal", 2, f"Heavenly\n{METAL}"),
        ("Heavenly", "Indie Rock", 1, f"Heavenly\n{INDIE}"),
    ]


def test_looked_up_by_id_only(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(artist_info, "deezer_picture_of", lambda mbid: asked.append(mbid))
    monkeypatch.setattr(artist_info.wikipedia, "fetch_description",
                        lambda ask, name, mbid, language: (f"{name} {mbid}", "u"))
    for name in ("find_deezer_picture", "fetch_artist_bio"):
        monkeypatch.setattr(artist_info, name, lambda *a: (_ for _ in ()).throw(AssertionError))
    record = artist_info.lookup_artist(
        f"Heavenly\n{METAL}", "key", tmp_path / "a.json", tmp_path / "a.jpg", "Other")
    assert asked == [METAL] and record.description == f"Heavenly {METAL}" and record.bio_checked


def test_singer_and_band_joined_by_a_song_are_one():
    infos = [TrackInfo("t", artist="Nena", album_artist="Nena") for _ in range(2)]
    tags = [{"musicbrainzartistid": INDIE, "musicbrainzalbumartistid": INDIE},
            {"musicbrainzartistid": INDIE, "musicbrainzalbumartistid": METAL}]
    ids = mark(infos, lambda row: tags[row])
    assert ids["nena"] == {INDIE} and not infos[0].artist_id and not infos[1].album_artist_id


def test_deezer_by_albums(monkeypatch):
    def lists(path, params):
        if path == "search/artist":
            return [{"id": 1, "name": "Heavenly", "picture_big": "one"},
                    {"id": 2, "name": "Heavenly", "picture_big": "two"}]
        return [{"title": "Virus"}] if path == "artist/1/albums" else [{"title": "Atta Girl"}]

    monkeypatch.setattr(artist_info, "_deezer_list", lists)
    assert artist_info.deezer_picture_by_albums("Heavenly", ["atta girl"]) == "two"
    assert artist_info.deezer_picture_by_albums("Heavenly", ["Virus", "Atta Girl"]) is None
    assert artist_info.deezer_picture_by_albums("Heavenly", ["Else"]) is None
