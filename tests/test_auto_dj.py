"""Which server songs the Auto-DJ takes."""

from src.auto_dj import AutoDj
from src.subsonic import SubsonicSong, match_key


def song(song_id, title):
    return SubsonicSong(song_id, title, "Band", "", "", None, "", 0, "", "")


ON_SERVER = song("123", "Mine")
FROM_DEEZER = song("ext-deezer-song-9", "Theirs")


class Server:
    configured = True

    class client:  # noqa: N801  (stands in for the SubsonicClient)
        @staticmethod
        def search(name):
            return [ON_SERVER, FROM_DEEZER], []


def dj():
    found = AutoDj.__new__(AutoDj)
    found._subsonic = Server()
    return found


def test_suggestions_only_from_the_service_behind_the_server():
    for _ in range(10):
        assert dj()._from_server(["Band"], set(), {}, external_only=True) is FROM_DEEZER


def test_the_party_takes_the_servers_own_first():
    for _ in range(10):
        assert dj()._from_server(["Band"], set(), {}) is ON_SERVER


def test_nothing_when_the_service_has_nothing_new():
    seen = {match_key("Band", "Theirs")}  # suggested or played already
    assert dj()._from_server(["Band"], seen, {}, external_only=True) is None
