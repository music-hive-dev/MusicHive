"""Party Mode: guests on the same network add songs to the queue from their phones.

    phone ──scans the QR code──> http://<this computer>:<port>/<code>/
    phone ──search, add, vote to skip──> PartyServer ──> PartyHost (main thread)
    phone <──what plays and what comes next (server-sent events)── PartyHost

The page (assets/party/) asks for a name once and sends it with everything, so
the Upcoming list can say who asked for a song.

Where songs come from is a PartySource, named by the start of each result's id
("library:…"). The library is the only one for now; a source that fetches songs
from elsewhere (such as octo-fiesta) can be added next to it. Its request() may
take a while, and it can report later with PartyHost.notify().

Guests' requests arrive on the server's threads. Everything they read or change
runs on the main thread (PartyHost.on_main), like the rest of MusicHive.
"""

import json
import queue
import re
import secrets
import threading
import time
import traceback
import urllib.parse
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Protocol

from PySide6.QtCore import QBuffer, QIODevice, QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath

from src.cast import SERVER_PORTS, lan_address
from src.cover_view import decode_cover
from src.i18n import tr
from src.letter_bar import letter_of, sort_text
from src.track_list import text_key

try:
    import segno
except ImportError:  # the address is still shown, just without the code
    segno = None

PAGE_FOLDER = Path(__file__).parent.parent / "assets" / "party"
LOGO_FILE = Path(__file__).parent.parent / "musichive_colour.svg"
PAGE_FILES = {
    "": ("index.html", "text/html; charset=utf-8"),
    "party.js": ("party.js", "text/javascript; charset=utf-8"),
    "party.css": ("party.css", "text/css; charset=utf-8"),
}
MAX_POST_BYTES = 4096
MAX_NAME = 15  # characters of a guest's name
MAX_GUEST_ID = 40
MAX_QUERY = 100
SEARCH_RESULTS = 25  # from each source
UPCOMING_SHOWN = 15  # songs of the Upcoming list the page shows
MAIN_THREAD_WAIT = 5.0  # seconds a guest's request waits for the main thread
EVENTS_KEPT = 64  # events waiting for a page that does not read them: it is let go
NOW_COVER_SIDE = 480  # pixels of the playing song's cover on the page
STATE_DELAY_MS = 150  # changes this close together go out to the phones as one
PIN_TRIES = 5  # wrong host PINs from one phone before it has to wait
PIN_LOCKOUT_SECONDS = 300
HOST_ACTIONS = ("playpause", "next", "previous", "volume", "remove")
PARTY_PORT = SERVER_PORTS[-1]  # 8480: always this one if it is free, so it can be bookmarked
BROWSE_PAGE = 60  # songs the Browse tab loads at a time, as the guest scrolls
REACTIONS = ("🔥", "💃", "🕺", "💩", "👍", "👎")  # the only ones guests can send
LOVED = {"🔥": 2, "💃": 1, "🕺": 1, "👍": 1, "💩": -1, "👎": -1}  # for the recap's favourite
REACTION_GAP_SECONDS = 1.0  # one reaction a second from each phone
# A phone is known by its address on the network, not only by the id it sends:
# that id is made up by the page, and a script could make up as many as it likes.
# So votes and song limits count per address, and these keep one phone from
# tying up the app.
PAGES_PER_ADDRESS = 8  # pages one phone may have open at once
MAX_GUESTS = 200  # past this, guests without a page open are forgotten
LOOKS_PER_ADDRESS = 8  # searches and Browse pages one phone may ask for...
LOOKS_SECONDS = 2.0  # ...in this long
_GENRE_SPLIT = re.compile(r"\s*[;,/|]\s*")  # "Rock; Pop" is two genres


def new_code() -> str:
    """A code for a party or remote address: hard to guess, safe in an address."""
    return secrets.token_urlsafe(9)


def same_secret(given: str, secret: str) -> bool:
    """Whether a code or PIN someone typed is the secret, in constant time. As bytes:
    compare_digest refuses text with letters outside ASCII, such as "é"."""
    return bool(secret) and secrets.compare_digest(
        given.encode("utf-8", "replace"), secret.encode("utf-8", "replace")
    )


class TooManyPages(Exception):
    """One phone has as many pages open as it may."""


def valid_code(code: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{8,64}", code or ""))


class PartyError(Exception):
    """Something a guest asked for that cannot be done; the message is for them."""


class HostKeyError(PartyError):
    """A host command with a key that no longer works (the PIN changed): the
    phone leaves host mode and asks for the PIN again."""


class PartySource(Protocol):
    """Somewhere songs come from. Ids of its results start with its name and ":".

    search() and cover() run on the main thread, or, for a `threaded` source (one
    that asks over the network), on the server's thread that answers the phone.
    request() always runs on the main thread, and must not wait for the network.
    """

    name: str
    threaded: bool

    def search(self, text: str, limit: int) -> list[dict]:
        """Results: {"id", "title", "artist", "album", "cover"} ("cover" is a key for
        cover(), or ""), and optionally "badge", {"kind", "text"}: where the song is
        ("library", "server" or "stream"), shown as a coloured label, and "note", a
        word more about it."""

    def cover(self, key: str) -> bytes | None:
        """A small JPEG or PNG for a result's "cover" key."""

    def request(self, item: str, guest: "Guest") -> str:
        """Queue the result with this id (without the source's name). Returns what to
        tell the guest. Raises PartyError when it cannot be done."""


@dataclass
class Guest:
    id: str  # made up by the phone and kept there, so a reload is the same guest
    name: str
    connections: int = 0  # pages of this guest open right now
    address: str = ""  # the phone's address on the network


@dataclass
class PartySong:
    """One library song, as main.py hands it to the party: for searching and
    browsing, never kept longer than one search."""

    row: int
    title: str
    artist: str
    album_artist: str
    album: str
    genre: str
    year: str  # as the tags have it: "1999", or "1999-05-01"
    disc: int
    track: int
    cover: str | None  # the library's cover key
    search: str = ""  # every tag as one text, made comparable (track_list.text_key)


# The Browse tab's orders. Each song goes under a heading: a letter, a genre, a year…
SORTS = ("artist", "albumartist", "title", "album", "genre", "year", "decade")
_LAST = "\U0010ffff"  # sorts after any text: songs without the value go last


def _year_of(song: PartySong) -> int | None:
    match = re.match(r"\s*(\d{4})", song.year)
    return int(match.group(1)) if match else None


def _letter(text: str) -> str:
    return letter_of(text)  # the same letters as the strip in MusicHive


def _first_genre(song: PartySong) -> str:
    genres = genres_of(song.genre)
    return genres[0] if genres else ""


def sort_key(song: PartySong, sort: str) -> tuple:
    """Where the song goes in the Browse tab, sorted by `sort`."""
    def text(value: str) -> str:
        return sort_text(value) if value.strip() else _LAST

    album_artist = song.album_artist or song.artist
    in_album = (song.disc, song.track, text(song.title))
    if sort == "title":
        return (text(song.title), text(song.artist))
    if sort == "album":
        return (text(song.album), text(album_artist), *in_album)
    if sort == "albumartist":
        return (text(album_artist), text(song.album), *in_album)
    if sort == "genre":
        return (text(_first_genre(song)), text(song.artist), text(song.album), *in_album)
    if sort in ("year", "decade"):
        year = _year_of(song)
        return (year if year is not None else 10_000, text(album_artist), text(song.album), *in_album)
    return (text(song.artist), text(song.album), *in_album)  # "artist"


def heading_of(song: PartySong, sort: str) -> str:
    """The heading the song goes under, in the Browse tab."""
    if sort == "title":
        return _letter(song.title)
    if sort == "album":
        return _letter(song.album)
    if sort == "albumartist":
        return _letter(song.album_artist or song.artist)
    if sort == "genre":
        return _first_genre(song) or tr("No genre")
    if sort in ("year", "decade"):
        year = _year_of(song)
        if year is None:
            return tr("No year")
        return str(year) if sort == "year" else tr("{decade}s").format(decade=year // 10 * 10)
    return _letter(song.artist)


def genres_of(text: str) -> list[str]:
    """"Rock; Pop" -> ["Rock", "Pop"]."""
    return [part for part in _GENRE_SPLIT.split(text.strip()) if part]


@dataclass
class Played:
    """A song that played at the party, for the recap."""

    title: str
    artist: str
    guest: str  # who asked for it ("" for the host or the play order)
    reactions: Counter = field(default_factory=Counter)

    @property
    def love(self) -> int:
        return sum(LOVED[emoji] * count for emoji, count in self.reactions.items())


@dataclass
class Recap:
    """How the party went, kept while it runs."""

    started: float = field(default_factory=time.time)
    played: list[Played] = field(default_factory=list)
    added: Counter = field(default_factory=Counter)  # guest name -> songs they added
    reactions: Counter = field(default_factory=Counter)  # emoji -> how often
    guests: set[str] = field(default_factory=set)  # names of everyone who joined
    vote_skips: int = 0

    def loved(self) -> Played | None:
        """The song with the warmest reactions, if any got some."""
        best = max(self.played, key=lambda song: song.love, default=None)
        return best if best is not None and best.love > 0 else None

    def for_phones(self) -> dict:
        """What the guests' ended screen shows."""
        loved = self.loved()
        top_guest = self.added.most_common(1)
        top_emoji = self.reactions.most_common(1)
        return {
            "songs": len(self.played),
            "minutes": round((time.time() - self.started) / 60),
            "topGuest": top_guest[0][0] if top_guest else "",
            "topGuestSongs": top_guest[0][1] if top_guest else 0,
            "loved": f"{loved.title} – {loved.artist}" if loved and loved.artist else (loved.title if loved else ""),
            "topEmoji": top_emoji[0][0] if top_emoji else "",
        }


@dataclass
class PartyState:
    """What the phones show; main.py fills it in when PartyHost asks."""

    title: str = ""
    artist: str = ""
    guest: str = ""  # who asked for the playing song
    cover: bytes | None = None  # the playing song's cover, as stored in the file
    playing: bool = False
    upcoming: list[dict] = field(default_factory=list)  # {title, artist, guest, cover, uid}
    volume: int = 0  # percent, for the host's slider


class _Job:
    def __init__(self, function: Callable, args: tuple) -> None:
        self.function = function
        self.args = args
        self.done = threading.Event()
        self.result = None
        self.error: BaseException | None = None

    def run(self) -> None:
        try:
            self.result = self.function(*self.args)
        except BaseException as error:  # handed to the waiting thread
            self.error = error
        finally:
            self.done.set()


class _Bridge(QObject):
    """Runs jobs from the server's threads on the main thread."""

    job = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.job.connect(self._run, Qt.ConnectionType.QueuedConnection)

    @staticmethod
    def _run(job: _Job) -> None:
        job.run()


class PartyHost(QObject):
    """The party: its guests, the skip votes and the server. Lives on the main thread.

    main.py gives it `state` (what plays and what comes next), `skip` (go to the
    next song) and the sources, and calls changed() when any of that changed.
    """

    guests_changed = Signal()  # who is here, or the skip votes
    stopped = Signal()
    reacted = Signal(str, str)  # emoji, the guest's name: for the visualiser and the TV

    def __init__(
        self,
        state: Callable[[], PartyState],
        skip: Callable[[], None],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._state = state
        self._skip = skip
        self.sources: dict[str, PartySource] = {}
        self.vote_skip = True
        self.guest_limit = 0  # songs each guest may have waiting (0: no limit)
        # The host remote: a PIN unlocks the playback controls on the host's phone.
        # main.py sets `host_command` to do them: (action, value) -> message.
        self.host_command: Callable[[str, int], str] | None = None
        self._host_pin = ""  # "" while host controls are off
        self._host_keys: set[str] = set()  # handed to phones that gave the right PIN
        self._pin_tries: dict[str, tuple[int, float]] = {}  # address -> wrong tries, since
        # How many songs wait that were asked for under these names or guest ids:
        # queued and not played yet, or still being fetched. main.py sets it.
        self.waiting_for: Callable[[set[str], set[str]], int] | None = None
        self._guests: dict[str, Guest] = {}
        self._names_at: dict[str, set[str]] = {}  # address -> every name used from it
        self.recap = Recap()  # how this party goes; a new one at each start
        # "party", or "remote": the same page as the host's own remote at home, with
        # only the host controls, search and the queue; everything needs the PIN.
        self.mode = "party"
        self._last_reaction: dict[str, float] = {}  # address -> when it last reacted
        self._votes: set[str] = set()  # addresses that want the playing song skipped
        self._song_key: object = None  # the playing song the votes are for
        self._now_cover: bytes | None = None  # the playing cover, sized for phones
        self._now_cover_from: bytes | None = None  # ...made from these file bytes
        self._now_cover_version = 0
        self._last_state: dict | None = None
        self._pages: set[queue.Queue] = set()  # one per open page
        self._pages_at: Counter[str] = Counter()  # address -> its pages open
        self._looks_at: dict[str, list[float]] = {}  # address -> when it last searched
        self._lock = threading.Lock()  # guards _pages, _pages_at and _looks_at
        self._bridge = _Bridge()
        self._server: _PartyServer | None = None
        self._code = ""
        self._state_timer = QTimer(self)
        self._state_timer.setSingleShot(True)
        self._state_timer.setInterval(STATE_DELAY_MS)
        self._state_timer.timeout.connect(self._send_state)

    # ----- starting and stopping -----

    @property
    def running(self) -> bool:
        return self._server is not None

    def start(self, mode: str = "party", code: str = "") -> str:
        """Start the party (or the remote, mode "remote"), if it hasn't; returns the
        address for the phones. `code` is the address's code, kept by main.py so
        that the address stays the same and can be bookmarked (a new one if "").
        Raises OSError when no port can be had."""
        if self._server is not None and mode != self.mode:
            self.stop()  # from the remote to a party, or back: a fresh start
        self.mode = mode
        if self._server is None:
            address = lan_address()
            # Always the same port, so a bookmark keeps working: the last of the
            # range, as casting to a browser takes the first. The others only if
            # it is taken.
            for port in (PARTY_PORT, *reversed(SERVER_PORTS), 0):
                try:
                    server = _PartyServer((address, port), _PartyHandler)
                    break
                except OSError:
                    continue
            else:
                raise OSError(tr("MusicHive could not offer the party page on the network"))
            server.host = self
            self._code = code if valid_code(code) else new_code()
            self._server = server
            self.recap = Recap()
            self._song_key = None
            threading.Thread(target=server.serve_forever, name="party server", daemon=True).start()
            self.changed()
        return self.address()

    def stop(self) -> None:
        """End the party. Its recap stays in `recap` until the next one starts."""
        server, self._server = self._server, None
        if server is None:
            return
        self._code = ""
        with self._lock:
            pages, self._pages = self._pages, set()
            self._pages_at.clear()
            self._looks_at.clear()
        ended = self.recap.for_phones() if self.mode == "party" else {}
        for page in pages:
            page.put(("ended", ended))  # the guests see how it went
            page.put(None)  # then their connections end
        self._guests.clear()
        self._names_at.clear()
        self._votes.clear()
        self._last_reaction.clear()
        self._host_keys.clear()
        self._pin_tries.clear()
        self._last_state = None

        def close() -> None:
            server.shutdown()
            server.server_close()

        threading.Thread(target=close, name="party server stop", daemon=True).start()
        self.guests_changed.emit()
        self.stopped.emit()

    def set_code(self, code: str) -> str:
        """A new code for the address while it runs (the old address stops working;
        open pages get "not found" on their next request). Returns the address."""
        if valid_code(code):
            self._code = code
        return self.address()

    def address(self) -> str:
        server = self._server
        if server is None:
            return ""
        host, port = server.server_address[:2]
        return f"http://{host}:{port}/{self._code}/"

    def code_matches(self, code: str) -> bool:
        return same_secret(code, self._code)  # read once: the server's threads ask too

    # ----- what the host sees -----

    def guest_names(self) -> list[str]:
        """The guests with the page open now, in the order they came."""
        return [guest.name for guest in self._guests.values() if guest.connections and guest.name]

    def votes(self) -> tuple[int, int]:
        """Skip votes for the playing song, and how many are needed."""
        return len(self._votes), self._votes_needed()

    def set_vote_skip(self, enabled: bool) -> None:
        self.vote_skip = enabled
        if not enabled:
            self._votes.clear()
        self.guests_changed.emit()
        self.changed()

    # ----- news for the phones -----

    def changed(self) -> None:
        """What plays or what comes next changed: tell the phones in a moment."""
        if self.running:
            self._state_timer.start()

    def notify(self, guest_id: str, message: str) -> None:
        """Tell one guest something (a source that finished fetching their song)."""
        self._send("notice", {"guest": guest_id, "message": message})

    def _send_state(self) -> None:
        if not self.running:
            return
        state = self._state()
        key = (state.title, state.artist, state.guest)
        if key != self._song_key:  # a new song: the votes were for the last one
            self._song_key = key
            if state.title:
                self.recap.played.append(Played(state.title, state.artist, state.guest))
            if self._votes:
                self._votes.clear()
                self.guests_changed.emit()
        if state.cover is not self._now_cover_from:
            self._now_cover_from = state.cover
            self._now_cover = _jpeg(decode_cover(state.cover, NOW_COVER_SIDE))
            self._now_cover_version += 1
        votes, needed = self.votes()
        data = {
            "title": state.title,
            "artist": state.artist,
            "guest": state.guest,
            "playing": state.playing,
            "cover": f"cover/now-{self._now_cover_version}" if self._now_cover else "",
            "upcoming": state.upcoming[:UPCOMING_SHOWN],
            "voteSkip": self.vote_skip,
            "votes": votes,
            "votesNeeded": needed,
            "guests": len(self.guest_names()),
            "hostRemote": bool(self._host_pin),
            "volume": state.volume,
            "remote": self.mode == "remote",
        }
        self._last_state = data
        self._send("state", data)

    def _send(self, name: str, data: dict) -> None:
        with self._lock:
            pages = list(self._pages)
        for page in pages:
            if page.qsize() < EVENTS_KEPT:
                page.put((name, data))

    # ----- called from the server's threads -----

    def on_main(self, function: Callable, *args):
        """Run `function` on the main thread and return what it returns."""
        job = _Job(function, args)
        self._bridge.job.emit(job)
        if not job.done.wait(MAIN_THREAD_WAIT):
            raise PartyError(tr("MusicHive is busy. Try again in a moment."))
        if job.error is not None:
            raise job.error
        return job.result

    def open_page(self, guest_id: str, page: queue.Queue, address: str) -> None:
        """A phone opened the page; its events go into `page`. Returns at once: the
        main thread sends it the texts and the state when it gets to it. Raises
        TooManyPages when that phone has as many open as it may."""
        with self._lock:
            if self._pages_at[address] >= PAGES_PER_ADDRESS:
                raise TooManyPages
            self._pages_at[address] += 1
            self._pages.add(page)
        self._bridge.job.emit(_Job(self._page_opened, (guest_id, page, address)))

    def close_page(self, guest_id: str, page: queue.Queue, address: str) -> None:
        with self._lock:
            if page in self._pages:  # (not after the party ended)
                self._pages.discard(page)
                self._pages_at[address] -= 1
                if self._pages_at[address] <= 0:
                    del self._pages_at[address]
        # Queued after the opening, so they run in the same order.
        self._bridge.job.emit(_Job(self._page_closed, (guest_id,)))

    def check_pace(self, address: str) -> None:
        """On a server thread: a search or a Browse page from this phone. Raises
        PartyError when it asks for them faster than anyone typing would."""
        now = time.monotonic()
        with self._lock:
            looks = [at for at in self._looks_at.get(address, []) if now - at < LOOKS_SECONDS]
            if len(looks) >= LOOKS_PER_ADDRESS:
                self._looks_at[address] = looks
                raise PartyError(tr("Slow down a little, then try again."))
            looks.append(now)
            self._looks_at[address] = looks

    # ----- on the main thread, for the server -----

    def texts(self) -> dict:
        """The page's words, in the user's language."""
        return {
            "welcome": tr("Welcome to the party!"),
            "askName": tr("What's your name? It's shown next to the songs you add."),
            "namePlaceholder": tr("Your name"),
            "join": tr("Join"),
            "changeName": tr("Change name"),
            "nowPlaying": tr("Now playing"),
            "paused": tr("Paused"),
            "nothingPlaying": tr("Nothing is playing yet"),
            "upNext": tr("Up next"),
            "nothingNext": tr("Nothing queued. Add a song!"),
            "addedBy": tr("added by {name}"),
            "search": tr("Search for a song, artist or album"),
            "noResults": tr("Nothing found"),
            "add": tr("Add"),
            "voteSkip": tr("Vote to skip"),
            "voted": tr("You voted to skip"),
            "votes": tr("{votes} of {needed} votes to skip"),
            "lost": tr("Lost the connection to MusicHive. Trying again…"),
            "searchTab": tr("Search"),
            "browseTab": tr("Browse"),
            "allGenres": tr("All genres"),
            "sortBy": tr("Sort by"),
            "sortArtist": tr("Artist"),
            "sortAlbumArtist": tr("Album artist"),
            "sortTitle": tr("Title"),
            "sortAlbum": tr("Album"),
            "sortGenre": tr("Genre"),
            "sortYear": tr("Year"),
            "sortDecade": tr("Decade"),
            "searchGenre": tr("Search for a song, artist, album or genre"),
            "recapTitle": tr("How the party went"),
            "recapSongs": tr("{songs} songs in {minutes} minutes"),
            "recapTopGuest": tr("Top DJ: {name}, with {count} songs"),
            "recapLoved": tr("Most loved: {song}"),
            "recapEmoji": tr("Favourite reaction: {emoji}"),
            "host": tr("Host"),
            "remoteTitle": tr("MusicHive Remote"),
            "remoteAskPin": tr("Enter the PIN from MusicHive's Phone Remote window."),
            "hostAskPin": tr("Enter the host PIN from MusicHive's Party Mode window."),
            "pinPlaceholder": tr("PIN"),
            "unlock": tr("Unlock"),
            "cancel": tr("Cancel"),
            "leaveHost": tr("Leave host mode"),
            "remove": tr("Remove"),
            "volume": tr("Volume"),
            "ended": tr("The party has ended. Thanks for coming!"),
        }

    def search(self, text: str) -> list[dict]:
        """On a server thread: each source is asked where it may be (see PartySource)."""
        text = text.strip()[:MAX_QUERY]
        if not text:
            return []
        results: list[dict] = []
        for name, source in list(self.sources.items()):
            try:
                if source.threaded:
                    found = source.search(text, SEARCH_RESULTS)
                else:
                    found = self.on_main(source.search, text, SEARCH_RESULTS)
            except PartyError:
                raise
            except Exception as error:  # one source failing leaves the others
                print(f"MusicHive: party search in {name} failed: {error}")
                continue
            for result in found:
                result = dict(result)
                result["id"] = f"{name}:{result['id']}"
                if result.get("cover"):
                    result["cover"] = f"cover/{name}-{result['cover']}"
                results.append(result)
        return results

    def request(self, guest_id: str, name: str, item: str, key: str = "", address: str = "") -> str:
        if self.mode == "remote":  # the host's own phone: the PIN, and no name needed
            if not key or key not in self._host_keys:
                raise HostKeyError(tr("Enter the PIN again."))
            guest = Guest(guest_id, "", address=address)  # the user's own songs: no "added by"
        else:
            guest = self._meet(guest_id, name, address)
        source_name, _colon, rest = item.partition(":")
        source = self.sources.get(source_name)
        if source is None or not rest:
            raise PartyError(tr("That song is no longer there. Search again."))
        limit = self.guest_limit
        if limit and self.waiting_for is not None and self._waiting_at(guest) >= limit:
            raise PartyError(tr(
                "You have %n song(s) waiting already. Add another once one has played.",
                "", limit,
            ))
        message = source.request(rest, guest)
        if guest.name:
            self.recap.added[guest.name] += 1
        self.changed()
        return message

    def browse(self, offset: int, genre: str, sort: str) -> dict:
        """On the main thread: a page of the whole library, for the Browse tab."""
        source = self.sources.get(LibrarySource.name)
        if not isinstance(source, LibrarySource):
            return {"songs": [], "total": 0, "genres": []}
        songs, total = source.browse(max(0, offset), BROWSE_PAGE, genre, sort)
        for song in songs:
            song["id"] = f"{source.name}:{song['id']}"
            if song.get("cover"):
                song["cover"] = f"cover/{source.name}-{song['cover']}"
        answer = {"songs": songs, "total": total}
        if offset == 0:  # the genre list comes with the first page
            answer["genres"] = source.genres()
        return answer

    def react(self, guest_id: str, name: str, emoji: str, address: str = "") -> str:
        """A guest's reaction to the playing song."""
        if self.mode == "remote":
            raise PartyError(tr("That can't be done from here."))
        guest = self._meet(guest_id, name, address)
        if emoji not in REACTIONS:
            raise PartyError(tr("That reaction isn't one of the party's."))
        now = time.monotonic()
        if now - self._last_reaction.get(address, 0.0) < REACTION_GAP_SECONDS:
            return ""  # too quick: quietly let it go
        self._last_reaction[address] = now
        self.recap.reactions[emoji] += 1
        if self.recap.played:
            self.recap.played[-1].reactions[emoji] += 1
        self.reacted.emit(emoji, guest.name)
        self._send("reaction", {"emoji": emoji, "name": guest.name})
        return ""

    def vote(self, guest_id: str, name: str, address: str = "") -> str:
        if self.mode == "remote":
            raise PartyError(tr("That can't be done from here."))
        self._meet(guest_id, name, address)
        if not self.vote_skip:
            raise PartyError(tr("Skipping by vote is turned off."))
        state = self._state()
        if not state.title:
            raise PartyError(tr("Nothing is playing."))
        self._votes.add(address)  # one vote per phone, whatever ids it sends
        votes, needed = self.votes()
        if votes >= needed:
            self._votes.clear()
            self.recap.vote_skips += 1
            self._skip()
            message = tr("Skipped!")
        else:
            message = tr("Voted. {votes} of {needed} votes to skip.").format(
                votes=votes, needed=needed
            )
        self.guests_changed.emit()
        self.changed()
        return message

    # ----- the host remote (on the main thread) -----

    def set_host_pin(self, pin: str) -> None:
        """A new PIN ("" turns host controls off). Phones unlocked before must give
        the new one."""
        if pin != self._host_pin:
            self._host_pin = pin
            self._host_keys.clear()
            self.changed()

    def host_login(self, address: str, pin: str) -> str:
        """The PIN typed on a phone: a key for its host commands, if it is right."""
        if not self._host_pin:
            raise PartyError(tr("Host controls are turned off."))
        tries, since = self._pin_tries.get(address, (0, 0.0))
        if tries >= PIN_TRIES and time.monotonic() - since < PIN_LOCKOUT_SECONDS:
            raise PartyError(tr("Too many wrong PINs. Wait a few minutes."))
        if not same_secret(pin.strip(), self._host_pin):
            if tries >= PIN_TRIES:
                tries = 0  # the wait is over: a fresh set of tries
            self._pin_tries[address] = (tries + 1, time.monotonic())
            raise PartyError(tr("Wrong PIN."))
        self._pin_tries.pop(address, None)
        key = secrets.token_urlsafe(16)
        self._host_keys.add(key)
        return key

    def host(self, key: str, action: str, value: int) -> str:
        """A host command from an unlocked phone."""
        if not key or key not in self._host_keys:
            raise HostKeyError(tr("Enter the host PIN again."))
        if action not in HOST_ACTIONS or self.host_command is None:
            raise PartyError(tr("That can't be done from here."))
        message = self.host_command(action, value)
        self.changed()
        return message

    def cover(self, name: str) -> bytes | None:
        """On a server thread: a cover the page asked for, "now-<n>" or "<source>-<key>"."""
        if name.startswith("now-"):
            return self._now_cover
        source_name, _dash, key = name.partition("-")
        source = self.sources.get(source_name)
        if source is None or not key:
            return None
        return source.cover(key) if source.threaded else self.on_main(source.cover, key)

    def last_state(self) -> dict | None:
        return self._last_state

    def _meet(self, guest_id: str, name: str, address: str) -> Guest:
        name = " ".join(name.split())[:MAX_NAME]
        if not guest_id or not name:
            raise PartyError(tr("Tell us your name first."))
        guest = self._guest(guest_id, address)
        if guest.name != name:
            guest.name = name
            self.guests_changed.emit()
        self._names_at.setdefault(address, set()).add(name)
        self.recap.guests.add(name)
        return guest

    def _guest(self, guest_id: str, address: str) -> Guest:
        """The guest with this id (a new one if there is none), now at `address`."""
        guest = self._guests.get(guest_id)
        if guest is None:
            if len(self._guests) >= MAX_GUESTS:  # made-up ids pile up: let the gone ones go
                for gone in [key for key, known in self._guests.items() if not known.connections]:
                    del self._guests[gone]
            guest = self._guests[guest_id] = Guest(guest_id, "")
            self.guests_changed.emit()
        guest.address = address
        return guest

    def _waiting_at(self, guest: Guest) -> int:
        """Songs waiting that were asked for from this guest's phone, under any name
        or id it used."""
        names = set(self._names_at.get(guest.address, ())) | {guest.name}
        ids = {known.id for known in self._guests.values() if known.address == guest.address}
        return self.waiting_for(names - {""}, ids | {guest.id})

    def _page_opened(self, guest_id: str, page: queue.Queue, address: str) -> None:
        page.put(("texts", self.texts()))
        if self._last_state is not None:
            page.put(("state", self._last_state))
        guest = self._guest(guest_id, address)
        guest.connections += 1
        self.guests_changed.emit()
        self.changed()  # the guest count on the phones

    def _page_closed(self, guest_id: str) -> None:
        guest = self._guests.get(guest_id)
        if guest is not None:
            guest.connections = max(0, guest.connections - 1)
        self.guests_changed.emit()
        self.changed()

    def _votes_needed(self) -> int:
        """More than half of the guests who are here."""
        here = len({guest.address for guest in self._guests.values() if guest.connections})
        return max(here, len(self._votes), 1) // 2 + 1


class LibrarySource:
    """Songs from the library that is open. main.py gives it the songs to search
    and what queues one; `generation` goes up when the library's rows change, so
    an old search result can't queue the wrong song."""

    name = "library"
    threaded = False

    def __init__(
        self,
        songs: Callable[[], list[PartySong]],
        queue_song: Callable[[int, str], str],
        cover: Callable[[str], bytes | None],
    ) -> None:
        self._songs = songs
        self._queue_song = queue_song  # (row, guest name) -> message for the guest
        self._cover = cover  # cover key -> the library's JPEG thumbnail
        self._generation = 0
        self._sorted: dict[str, list[PartySong]] = {}  # for Browse: by order, per generation
        self._genres: list[str] | None = None

    @property
    def generation(self) -> int:
        return self._generation

    @generation.setter
    def generation(self, value: int) -> None:
        """The library's rows changed: what was sorted is sorted again when asked."""
        self._generation = value
        self._sorted = {}
        self._genres = None

    def cover(self, key: str) -> bytes | None:
        return self._cover(key)

    def _result(self, song: PartySong) -> dict:
        return {
            "id": f"{self.generation}.{song.row}",
            "title": song.title,
            "artist": song.artist,
            "album": song.album,
            "cover": song.cover or "",
            "badge": {"kind": "library", "text": tr("In the library")},
        }

    def search(self, text: str, limit: int) -> list[dict]:
        """Every word must be in one of the song's tags (the other ways its names are
        written, such as in Latin letters, included)."""
        words = text_key(text).split()
        results = []
        for song in self._songs():
            haystack = song.search or text_key(f"{song.title} {song.artist} {song.album} {song.genre}")
            if all(word in haystack for word in words):
                results.append(self._result(song))
                if len(results) >= limit:
                    break
        return results

    def _all_sorted(self, sort: str) -> list[PartySong]:
        if sort not in self._sorted:
            self._sorted[sort] = sorted(self._songs(), key=lambda song: sort_key(song, sort))
        return self._sorted[sort]

    def browse(
        self, offset: int, limit: int, genre: str, sort: str = "artist"
    ) -> tuple[list[dict], int]:
        """Songs `offset` onwards in the order `sort` (one of SORTS), of one genre
        ("" for all), and how many there are in all."""
        songs = self._all_sorted(sort if sort in SORTS else "artist")
        if genre:
            wanted = genre.casefold()
            songs = [s for s in songs if wanted in (g.casefold() for g in genres_of(s.genre))]
        page = []
        for song in songs[offset : offset + limit]:
            result = self._result(song)
            result["group"] = heading_of(song, sort)  # the heading it goes under
            page.append(result)
        return page, len(songs)

    def genres(self) -> list[str]:
        """Every genre in the library, A to Z, each once (whatever its capitals)."""
        if self._genres is None:
            found: dict[str, str] = {}
            for song in self._songs():
                for genre in genres_of(song.genre):
                    found.setdefault(genre.casefold(), genre)
            self._genres = sorted(found.values(), key=str.casefold)
        return self._genres

    def request(self, item: str, guest: Guest) -> str:
        generation, _dot, row = item.partition(".")
        if generation != str(self.generation) or not row.isdigit():
            raise PartyError(tr("The library changed. Search again."))
        return self._queue_song(int(row), guest.name)


def _jpeg(image: QImage | None) -> bytes | None:
    if image is None:
        return None
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.convertToFormat(QImage.Format.Format_RGB32).save(buffer, "JPEG", 88):
        return None
    return bytes(buffer.data())


# ----- the QR code -----

QR_DARK = QColor("#151416")
QR_LIGHT = QColor("#ffffff")
QR_BORDER = 2  # modules of light around the code; the card's rounded corners add more
LOGO_SHARE = 0.26  # of the code's width; "H" error correction makes up for what it hides
DOT_SHARE = 0.95  # a dot's width, of its module's: a gap keeps neighbouring dots apart
FINDER = 7  # modules across each of the three corner blocks
# How thick the corner blocks' rings are, in modules. A little under one, so they
# look as heavy as the dots instead of massive; scanners allow for that much.
RING_SHARE = 0.9


def qr_image(text: str, side: int) -> QImage | None:
    """A QR code for `text` with the MusicHive logo in the middle, about `side`
    pixels square, on a white card with rounded corners. None without segno.

    Each module is a round dot, and the three corner blocks are a ring around a
    dot. Every module is a whole number of pixels, and the logo sits in a hole
    of whole modules, so no dot is ever half covered.
    """
    if segno is None:
        return None
    code = segno.make_qr(text, error="h", boost_error=False)
    rows = [list(row) for row in code.matrix_iter(scale=1, border=QR_BORDER)]
    count = len(rows)
    module = max(1, side // count)
    side = module * count
    # The hole: as many modules as the logo needs, centred exactly (the same
    # odd or even count as the code, so the same number is left on each side).
    hole = max(3, round(count * LOGO_SHARE))
    if (count - hole) % 2:
        hole += 1
    first = (count - hole) // 2
    last = first + hole  # the first module after the hole

    image = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    card = QPainterPath()
    radius = module * QR_BORDER * 0.8
    card.addRoundedRect(QRectF(0, 0, side, side), radius, radius)
    painter.fillPath(card, QR_LIGHT)

    # The corner blocks (top left, top right, bottom left), drawn on their own.
    near, far = QR_BORDER, count - QR_BORDER - FINDER
    finders = [(near, near), (far, near), (near, far)]

    def in_finder(x: int, y: int) -> bool:
        return any(fx <= x < fx + FINDER and fy <= y < fy + FINDER for fx, fy in finders)

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QR_DARK)
    dot = module * DOT_SHARE
    inset = (module - dot) / 2
    for y, row in enumerate(rows):
        in_hole_row = first <= y < last
        for x, dark in enumerate(row):
            if not dark or (in_hole_row and first <= x < last) or in_finder(x, y):
                continue
            painter.drawEllipse(QRectF(x * module + inset, y * module + inset, dot, dot))

    # Each corner block: a ring (RING_SHARE of a module thick) around a dot three
    # modules wide, with a light gap between them, like the square original.
    for fx, fy in finders:
        outer = QRectF(fx * module, fy * module, FINDER * module, FINDER * module)
        ring = QPainterPath()
        ring.addEllipse(outer)
        thickness = module * RING_SHARE
        ring.addEllipse(outer.adjusted(thickness, thickness, -thickness, -thickness))  # the hollow
        painter.fillPath(ring, QR_DARK)  # (odd-even fill leaves the middle light)
        painter.drawEllipse(outer.adjusted(2 * module, 2 * module, -2 * module, -2 * module))

    # The logo, with half a module of white around it inside the hole.
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    margin = module * 0.5
    logo_side = hole * module - 2 * margin
    logo = QIcon(str(LOGO_FILE)).pixmap(round(logo_side), round(logo_side))
    painter.drawPixmap(
        QRectF(first * module + margin, first * module + margin, logo_side, logo_side),
        logo,
        QRectF(logo.rect()),
    )
    painter.end()
    return image


def qr_png(text: str, side: int) -> bytes | None:
    """The same, as PNG bytes (for a TV's browser page)."""
    image = qr_image(text, side)
    if image is None:
        return None
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


# ----- the web server -----


class _PartyServer(ThreadingHTTPServer):
    daemon_threads = True
    host: PartyHost


class _PartyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "MusicHive"

    def log_message(self, *_args) -> None:
        pass

    # Every address is /<code>/<what>; anything else gets "not found".

    def _route(self) -> tuple[str, dict[str, str]] | None:
        url = urllib.parse.urlparse(self.path)
        parts = url.path.split("/")
        if len(parts) < 2 or not self.server.host.code_matches(parts[1]):
            self.send_error(404)
            return None
        if len(parts) == 2:  # /<code>: on to /<code>/, so the page's own links work
            self.send_response(301)
            self.send_header("Location", f"/{parts[1]}/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        query = {key: values[0] for key, values in urllib.parse.parse_qs(url.query).items()}
        return "/".join(parts[2:]), query

    def do_GET(self) -> None:
        route = self._route()
        if route is None:
            return
        what, query = route
        host = self.server.host
        try:
            if what in PAGE_FILES:
                name, kind = PAGE_FILES[what]
                self._send(kind, (PAGE_FOLDER / name).read_bytes(), cache=False)
            elif what == "logo.svg":
                self._send("image/svg+xml", LOGO_FILE.read_bytes())
            elif what == "events":
                self._send_events(query.get("guest", "")[:MAX_GUEST_ID])
            elif what == "search":
                host.check_pace(self.client_address[0])
                results = host.search(query.get("q", ""))
                self._send_json({"results": results})
            elif what == "browse":
                host.check_pace(self.client_address[0])
                offset = query.get("offset", "0")
                answer = host.on_main(
                    host.browse,
                    int(offset) if offset.isdigit() else 0,
                    query.get("genre", "")[:100],
                    query.get("sort", "artist")[:20],
                )
                self._send_json(answer)
            elif what.startswith("cover/"):
                data = host.cover(what[len("cover/"):])
                if data:
                    self._send("image/jpeg", data)
                else:
                    self.send_error(404)
            else:
                self.send_error(404)
        except PartyError as error:
            self._send_json({"error": str(error)}, status=409)
        except OSError:
            self.close_connection = True
        except Exception as error:
            self._report_fault(what, error)

    def do_POST(self) -> None:
        route = self._route()
        if route is None:
            return
        what, _query = route
        host = self.server.host
        address = self.client_address[0]
        length = self.headers.get("Content-Length") or "0"
        length = int(length) if length.isdigit() else 0
        if not 0 < length <= MAX_POST_BYTES:
            self.send_error(400)
            return
        try:
            message = json.loads(self.rfile.read(length))
            if not isinstance(message, dict):
                raise ValueError("not a JSON object")
        except ValueError:  # what the phone sent can't be read
            self.send_error(400)
            return
        try:
            guest = str(message.get("guest", ""))[:MAX_GUEST_ID]
            name = str(message.get("name", ""))
            if what == "add":
                text = host.on_main(
                    host.request, guest, name, str(message.get("id", "")),
                    str(message.get("key", ""))[:64], address,
                )
            elif what == "vote":
                text = host.on_main(host.vote, guest, name, address)
            elif what == "react":
                text = host.on_main(
                    host.react, guest, name, str(message.get("emoji", ""))[:8], address
                )
            elif what == "host/login":
                pin = str(message.get("pin", ""))[:16]
                key = host.on_main(host.host_login, address, pin)
                self._send_json({"key": key, "message": tr("Host controls unlocked")})
                return
            elif what == "host":
                text = host.on_main(
                    host.host,
                    str(message.get("key", ""))[:64],
                    str(message.get("action", "")),
                    int(message.get("value") or 0),
                )
            else:
                self.send_error(404)
                return
            self._send_json({"message": text})
        except HostKeyError as error:
            self._send_json({"error": str(error), "relogin": True}, status=409)
        except PartyError as error:
            self._send_json({"error": str(error)}, status=409)
        except OSError:
            self.close_connection = True
        except Exception as error:  # a fault in MusicHive: say so, and keep its details
            self._report_fault(what, error)

    def _report_fault(self, what: str, error: Exception) -> None:
        """Something in MusicHive went wrong while answering: the traceback goes to
        the terminal (or the log), and the guest is told, instead of nothing."""
        print(f"MusicHive: the party page's \"{what}\" failed:")
        traceback.print_exception(error)
        try:
            self._send_json(
                {"error": tr("Something went wrong in MusicHive: {error}").format(error=error)},
                status=500,
            )
        except OSError:
            self.close_connection = True

    def _send(self, kind: str, data: bytes, cache: bool = True, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=3600" if cache else "no-cache")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _send_json(self, data: dict, status: int = 200) -> None:
        self._send("application/json", json.dumps(data).encode(), cache=False, status=status)

    def _send_events(self, guest_id: str) -> None:
        """What plays and what comes next, as it changes (server-sent events)."""
        host = self.server.host
        address = self.client_address[0]
        page: queue.Queue = queue.Queue()
        try:
            host.open_page(guest_id, page, address)
        except TooManyPages:
            self.send_error(429)
            return
        self.close_connection = True
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            while True:
                try:
                    event = page.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": still here\n\n")  # keeps the connection open
                    continue
                if event is None:  # the party ended (its recap went just before)
                    break
                name, data = event
                if name == "notice" and data.get("guest") != guest_id:
                    continue
                self.wfile.write(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode())
        except OSError:
            pass  # the phone went away or reloaded the page
        finally:
            host.close_page(guest_id, page, address)
