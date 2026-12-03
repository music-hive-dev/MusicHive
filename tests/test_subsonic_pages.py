"""Artist and album pages of the Subsonic tab, against a small made-up server."""

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from src.subsonic import SubsonicAlbum, SubsonicClient, SubsonicConfig, SubsonicError

SONG = {"id": "s1", "title": "Atta Girl", "artist": "Heavenly", "artistId": "a1",
        "album": "Atta Girl", "albumId": "b1", "track": 1, "duration": 180, "coverArt": "c1"}
ALBUM = {"id": "b1", "name": "Atta Girl", "artist": "Heavenly", "artistId": "a1",
         "year": 1993, "songCount": 1, "coverArt": "c1"}
OLD = {**ALBUM, "id": "b2", "name": "Older", "year": 1991}
ARTIST = {"id": "a1", "name": "Heavenly", "albumCount": 2, "coverArt": "ar1",
          "musicBrainzId": "d1a0301e-1167-42e8-bf89-c7835e0d3485"}
EXTERNAL = {"id": "ext-deezer-artist-9", "name": "Heavenly"}
ANSWERS = {
    "search3": {"searchResult3": {"artist": [EXTERNAL, ARTIST], "album": [ALBUM], "song": [SONG]}},
    "getArtist": {"artist": {**ARTIST, "album": [OLD, ALBUM]}},
    "getArtists": {"artists": {"index": [{"name": "H", "artist": [ARTIST]}]}},
    "getAlbum": {"album": {"id": "b1", "name": "Atta Girl", "song": [SONG]}},
    "getAlbumList2": {"albumList2": {"album": [ALBUM, OLD]}},
    "getArtistInfo2": {"artistInfo2": {"similarArtist": [{"id": "a2", "name": "Talulah Gosh"}, {"name": "x"}]}},
}


@pytest.fixture
def client():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            endpoint = urllib.parse.urlparse(self.path).path.rsplit("/", 1)[-1]
            if endpoint in ANSWERS:
                answer = {"status": "ok", **ANSWERS[endpoint]}
            else:
                answer = {"status": "failed", "error": {"code": 0, "message": "not here"}}
            body = json.dumps({"subsonic-response": answer}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield SubsonicClient(SubsonicConfig(f"http://127.0.0.1:{server.server_port}", "u", "p"))
    server.shutdown()
    server.server_close()


def test_search_finds_artists_once_each(client):
    artists, albums, songs = client.search_everything("heavenly", ["other words"])
    assert [a.id for a in artists] == ["ext-deezer-artist-9", "a1"]
    assert (len(albums), len(songs)) == (1, 1)
    assert songs[0].artist_id == albums[0].artist_id == "a1"


def test_artist_page_without_top_songs(client):
    artist, albums, songs = client.artist_page("a1", "Heavenly")
    assert artist.mbid.startswith("d1a0301e") and [a.name for a in albums] == ["Atta Girl", "Older"]
    assert songs == []  # this server has no getTopSongs


def test_an_artist_known_by_name_only(client):
    assert client.artist_named("heavenly").id == "a1"  # the server's own comes first
    with pytest.raises(SubsonicError):
        client.artist_named("Somebody else")


def test_album_page_fills_in_what_the_answer_lacks(client):
    known = SubsonicAlbum("b1", "Atta Girl", "Heavenly", "1993", 1, "c1", "a1")
    album, songs = client.album_page("b1", known)
    assert (album.artist, album.year, album.artist_id, len(songs)) == ("Heavenly", "1993", "a1", 1)


def test_start_page_and_similar_artists(client):
    lists, artists = client.start_page()
    assert len(lists["newest"]) == len(lists["random"]) == 2 and len(artists) == 1
    assert [a.name for a in client.similar_artists("a1")] == ["Talulah Gosh"]


def test_albums_the_artist_answer_leaves_out(client, monkeypatch):
    other = {**ALBUM, "id": "b9", "artist": "Somebody", "artistId": "a9"}
    monkeypatch.setitem(ANSWERS, "getArtist", {"artist": ARTIST})
    monkeypatch.setitem(ANSWERS, "search3", {"searchResult3": {"album": [ALBUM, other]}})
    assert [a.id for a in client.artist_page("a1", "Heavenly")[1]] == ["b1"]


def test_start_page_without_album_lists(client, monkeypatch):
    monkeypatch.delitem(ANSWERS, "getAlbumList2")
    lists, artists = client.start_page()
    assert not any(lists.values()) and len(artists) == 1


def test_artists_played_most_come_first():
    from src.subsonic import SubsonicArtist
    from src.subsonic_view import featured_artists

    artists = [SubsonicArtist(str(n), f"N{n}") for n in range(8)]
    played = [SubsonicAlbum("b", "B", "N6", "", 1, "", "6"), SubsonicAlbum("c", "C", "N3", "", 1, "", "3"),
              SubsonicAlbum("d", "D", "N6", "", 1, "", "6"), SubsonicAlbum("e", "E", "gone", "", 1, "", "99")]
    assert [a.id for a in featured_artists(artists, played)] == ["6", "3", "0", "1", "2"]
