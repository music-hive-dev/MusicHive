"""Auto-DJ: when a party's queue runs dry, add a song like the ones guests picked.

It looks, in this order, for:
  1. songs in the library by artists like the guests' (Last.fm's similar artists),
  2. songs in the library by the guests' artists themselves,
  3. a song by one of those similar artists from the Subsonic server or a streaming
     service behind it (octo-fiesta), which is downloaded like a guest's song,
  4. a song in the library of the same genre.
Songs that played at this party already, or are queued, are never picked.

The picking runs on a thread (Last.fm and the server are asked over the network),
from a copy of what it needs; the result comes back as the `picked` signal.
"""

import random
from dataclasses import dataclass

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from src.lastfm import LastFmError, fetch_similar_artists
from src.party import genres_of
from src.subsonic import SubsonicError, SubsonicService, SubsonicSong, artist_key, match_key

KEEP_AHEAD = 1  # queued songs the Auto-DJ keeps waiting
SEEDS = 6  # the guests' latest picks it goes by
SEED_ARTISTS = 3  # of those, the artists it asks Last.fm about
CLOSEST_ARTISTS = 6  # of the similar artists the library has, it picks among these
SERVER_ARTISTS = 4  # similar artists it looks for on the server
NOTHING_FOUND_WAIT_MS = 60_000  # after a fruitless look, it waits this long to try again
SUGGEST_LIBRARY = 10  # suggestions from the library, at most
SUGGEST_SERVER = 5  # suggestions from the Subsonic server or a service behind it


@dataclass(frozen=True)
class Seed:
    """A song a guest picked: what the Auto-DJ goes by."""

    artist: str
    title: str
    genre: str = ""


@dataclass(frozen=True)
class Candidate:
    """A library song the Auto-DJ may pick."""

    row: int
    artist_key: str
    genres: frozenset[str]


class _Signals(QObject):
    picked = Signal(object)
    suggested = Signal(object, object, str)


class _Pick(QRunnable):
    def __init__(self, work) -> None:
        super().__init__()
        self._work = work

    def run(self) -> None:
        self._work()


class AutoDj(QObject):
    """Picks one song at a time. picked: ("library", row), ("server", SubsonicSong)
    or None when nothing fits."""

    picked = Signal(object)
    # library rows, SubsonicSongs, and what they are for ("tab", or "discover": the
    # weekly playlist), as suggest() was asked
    suggested = Signal(object, object, str)

    def __init__(self, lastfm_key: str, subsonic: SubsonicService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._lastfm_key = lastfm_key
        self._subsonic = subsonic
        self._similar: dict[str, list[str]] = {}  # artist key -> similar artists (this session)
        self._signals = _Signals()
        self._signals.picked.connect(self._done)
        self._signals.suggested.connect(self._suggested)
        self.suggesting = False
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self.busy = False

    def pick(
        self,
        seeds: list[Seed],
        candidates: list[Candidate],
        avoid: set[str],
        library_match: dict[str, int],
    ) -> None:
        """Start looking. `avoid` holds the match_keys of songs played or queued at the
        party; `library_match` is main.py's (match_key -> library row)."""
        self.busy = True
        seeds, candidates = list(seeds), list(candidates)
        avoid, library = set(avoid), dict(library_match)

        def work() -> None:
            try:
                result = self._choose(seeds, candidates, avoid, library)
            except Exception as error:  # a pick that fails must not stop the party
                print(f"MusicHive: the Auto-DJ could not pick a song: {error}")
                result = None
            self._signals.picked.emit(result)

        self._pool.start(_Pick(work))

    def suggest(
        self,
        seeds: list[Seed],
        candidates: list[Candidate],
        avoid: set[str],
        library_match: dict[str, int],
        purpose: str = "tab",
        library_count: int = SUGGEST_LIBRARY,
        server_count: int = SUGGEST_SERVER,
    ) -> None:
        """Start looking for a list of songs to suggest (the Suggestions tab, or the
        weekly Discover playlist), in the Auto-DJ's order. Nothing is queued or
        downloaded: the user chooses."""
        self.suggesting = True
        seeds, candidates = list(seeds), list(candidates)
        avoid, library = set(avoid), dict(library_match)

        def work() -> None:
            try:
                rows, songs = self._suggestions(
                    seeds, candidates, avoid, library, library_count, server_count
                )
            except Exception as error:
                print(f"MusicHive: no suggestions this time: {error}")
                rows, songs = [], []
            self._signals.suggested.emit(rows, songs, purpose)

        self._pool.start(_Pick(work))

    def _suggested(self, rows, songs, purpose) -> None:
        self.suggesting = False
        self.suggested.emit(rows, songs, purpose)

    def _done(self, result) -> None:
        self.busy = False
        self.picked.emit(result)

    def shutdown(self) -> None:
        self._pool.waitForDone(2000)

    # ----- choosing (on the thread) -----

    def _similar_to(self, artist: str) -> list[str]:
        key = artist_key(artist)
        if key not in self._similar:
            found: list[str] = []
            if self._lastfm_key:
                try:
                    found = fetch_similar_artists(self._lastfm_key, artist)
                except LastFmError as error:
                    print(f"MusicHive: Last.fm has no similar artists for now: {error}")
            self._similar[key] = found
        return self._similar[key]

    def _looking_for(self, seeds, candidates):
        """The seeds' artists, artists like them (closest first), and the library's
        candidates by artist."""
        seed_artists = list(dict.fromkeys(seed.artist for seed in reversed(seeds) if seed.artist))
        seed_keys = {artist_key(name) for name in seed_artists}
        similar: list[str] = []
        for artist in seed_artists[:SEED_ARTISTS]:
            for name in self._similar_to(artist):
                if artist_key(name) not in seed_keys and name not in similar:
                    similar.append(name)
        by_artist: dict[str, list[Candidate]] = {}
        for candidate in candidates:
            by_artist.setdefault(candidate.artist_key, []).append(candidate)
        return seed_artists, seed_keys, similar, by_artist

    def _suggestions(
        self, seeds, candidates, avoid, library,
        library_count=SUGGEST_LIBRARY, server_count=SUGGEST_SERVER,
    ):
        """Up to `library_count` library rows and `server_count` server songs."""
        seed_artists, seed_keys, similar, by_artist = self._looking_for(seeds, candidates)
        rows: list[int] = []

        def take(pool: list[Candidate], most: int) -> None:
            random.shuffle(pool)
            for candidate in pool:
                if len(rows) >= library_count or most <= 0:
                    return
                if candidate.row not in rows:
                    rows.append(candidate.row)
                    most -= 1

        # One song from each of the closest similar artists the library has, then
        # songs by the same artists, then songs of the same genres.
        for key in dict.fromkeys(artist_key(name) for name in similar):
            if key in by_artist:
                take(list(by_artist[key]), 1)
        take([c for key in seed_keys for c in by_artist.get(key, [])], 3)
        genres = {g.casefold() for seed in seeds for g in genres_of(seed.genre)}
        take([c for c in candidates if c.genres & genres], library_count)

        songs: list[SubsonicSong] = []
        seen = set(avoid) | set(library)
        # Only songs from the service behind the server: what is on the server itself
        # can be found in the Subsonic tab anyway. More artists are asked, as many
        # have songs on the server only.
        for name in (similar or seed_artists)[: server_count * 3]:
            if len(songs) >= server_count:
                break
            song = self._from_server([name], seen, library, external_only=True)
            if song is not None:
                songs.append(song)
                seen.add(match_key(song.artist, song.title))
        return rows, songs

    def _choose(self, seeds, candidates, avoid, library):
        seed_artists, seed_keys, similar, by_artist = self._looking_for(seeds, candidates)

        # 1. The library's songs by the closest similar artists it has.
        close = [by_artist[key] for key in dict.fromkeys(artist_key(n) for n in similar) if key in by_artist]
        if close:
            return "library", random.choice(random.choice(close[:CLOSEST_ARTISTS])).row
        # 2. The library's songs by the guests' own artists.
        same = [c for key in seed_keys for c in by_artist.get(key, [])]
        if same:
            return "library", random.choice(same).row
        # 3. A similar artist's song from the server (or the service behind it).
        song = self._from_server(similar[:SERVER_ARTISTS] or seed_artists[:SERVER_ARTISTS], avoid, library)
        if song is not None:
            return "server", song
        # 4. The library's songs of the guests' genres.
        genres = {g.casefold() for seed in seeds for g in genres_of(seed.genre)}
        alike = [c for c in candidates if c.genres & genres]
        if alike:
            return "library", random.choice(alike).row
        return None

    def _from_server(
        self, artists: list[str], avoid: set[str], library: dict[str, int], external_only: bool = False
    ) -> SubsonicSong | None:
        """A song by one of these artists that the library lacks. The party wants the
        server's own first (nothing to fetch from a service); with `external_only`, only
        songs from the service behind it (Deezer through octo-fiesta, say)."""
        if not self._subsonic.configured:
            return None
        for name in artists:
            try:
                songs, _albums = self._subsonic.client.search(name)
            except SubsonicError:
                return None  # the server can't be reached: no point asking again now
            wanted = artist_key(name)
            fitting = [
                song for song in songs
                if artist_key(song.artist) == wanted
                and match_key(song.artist, song.title) not in avoid
                and match_key(song.artist, song.title) not in library
            ]
            # The server's own songs first: nothing needs downloading from a service.
            on_server = [song for song in fitting if not song.external]
            if external_only:
                fitting = [song for song in fitting if song.external]
                on_server = []
            if on_server or fitting:
                return random.choice(on_server or fitting)
        return None
