"""Artist pictures and descriptions from the internet, kept on disk.

Pictures come from Deezer, which needs no account. Descriptions come from
Last.fm, whose API no longer serves real artist pictures, or else from
Wikipedia. Artists are looked up one at a time, and only once something asks for them, so scrolling through
the side list is what fetches the rows on screen.

An artist that shares its name with another in the library goes by an identity
(same_name.py): it is then only looked up by its MusicBrainz ID, never by name.

Everything found is saved in one folder shared by all libraries: for each
artist a .json file (the description) and a .jpg file (the picture).
"""

import hashlib
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QImage

from src import i18n, wikipedia
from src.lastfm import USER_AGENT, LastFmError, fetch_artist_bio
from src.library_db import track_key
from src.musicbrainz import MusicBrainzError, fetch_deezer_artist
from src.musicbrainz import USER_AGENT as WIKIPEDIA_USER_AGENT  # it names the project page
from src.playlist_models import make_square_icon
from src.same_name import split_identity

DEEZER_SEARCH_URL = "https://api.deezer.com/search/artist"
DEEZER_ARTIST_URL = "https://api.deezer.com/artist"
DEEZER_NO_DATA = 800  # Deezer's error code for "nothing found"
REQUEST_TIMEOUT = 10  # seconds
LOOKUP_PAUSE_SECONDS = 0.2  # between artists, to stay well inside the rate limits
WIKIPEDIA_PAUSE_SECONDS = 1.0  # before each question
WIKIPEDIA_WAIT_SECONDS = 300  # after "too many requests", at least
OFFLINE_RETRY_SECONDS = 300  # after a failed lookup, wait this long before the next
MAX_NAMESAKES = 5  # whose albums are looked at, to find the right one on Deezer
RETRY_MISSING_SECONDS = 30 * 24 * 3600  # look again for what was not found
THUMBNAIL_SIDE = 96  # pixels, for the rows of the side list

# Last.fm's answers that mean "try again later": could not connect, unexpected
# answer, operation failed, service offline, temporary error, rate limit.
LASTFM_RETRY_CODES = (-1, 0, 8, 11, 16, 29)


class LookupFailed(Exception):
    """The internet could not be asked. Nothing is known about the artist yet."""


class RateLimited(LookupFailed):
    """The server answered "too many requests". `wait` is how many seconds it asked
    for (from its Retry-After header), or 0 if it did not say."""

    def __init__(self, message: str, wait: int) -> None:
        super().__init__(message)
        self.wait = wait


@dataclass
class ArtistRecord:
    description: str
    has_image: bool
    bio_checked: bool  # False if Last.fm has not been asked yet
    fetched: float  # when this was looked up, in seconds since 1970
    source_url: str = ""  # the Wikipedia article the description is from; "" for Last.fm's
    wiki_checked: bool = False  # False if Wikipedia was not asked (there was no need, or no answer)


_closing = threading.Event()  # MusicHive is being closed: ask nothing more
_wikipedia_retry_at = 0.0  # Wikipedia asked to be left alone until then (time.monotonic)


# ----- the web services (these run on a background thread) -----


def download(url: str, user_agent: str = USER_AGENT) -> bytes | None:
    """The contents of `url`, or None if it does not exist."""
    request = urllib.request.Request(url, headers={"User-Agent": user_agent})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        if error.code == 429:
            retry_after = (error.headers.get("Retry-After") or "").strip() if error.headers else ""
            wait = int(retry_after) if retry_after.isdigit() else 0
            raise RateLimited(f"HTTP 429 {error.reason}", wait) from error
        if 400 <= error.code < 500:
            return None
        raise LookupFailed(f"HTTP {error.code} {error.reason}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise LookupFailed(str(error)) from error


def _same_artist(first: str, second: str) -> bool:
    return track_key(first, "") == track_key(second, "")


def download_wikipedia(url: str) -> bytes | None:
    """The same for Wikipedia, which wants to know who asks, and not too fast."""
    global _wikipedia_retry_at
    if time.monotonic() < _wikipedia_retry_at:
        raise LookupFailed("Wikipedia asked to wait")
    if _closing.wait(WIKIPEDIA_PAUSE_SECONDS):
        raise LookupFailed("closing")
    try:
        return download(url, WIKIPEDIA_USER_AGENT)
    except RateLimited as error:
        _wikipedia_retry_at = time.monotonic() + max(error.wait, WIKIPEDIA_WAIT_SECONDS)
        raise


def find_deezer_picture(name: str) -> str | None:
    """The address of the artist's picture, or None without an exact name match.

    A search also returns similar names; showing nothing beats showing
    somebody else's face.
    """
    query = urllib.parse.urlencode({"q": name, "limit": "10"})
    body = download(f"{DEEZER_SEARCH_URL}?{query}")
    if body is None:
        return None
    try:
        payload = json.loads(body)
    except ValueError as error:
        raise LookupFailed("unexpected answer from Deezer") from error

    error = payload.get("error")
    if error:
        if isinstance(error, dict) and error.get("code") == DEEZER_NO_DATA:
            return None
        raise LookupFailed(f"Deezer: {error}")

    for artist in payload.get("data", []):
        if _same_artist(artist.get("name", ""), name):
            url = artist.get("picture_big") or ""
            # Artists without a picture get an address with an empty image id.
            return url if url and "/artist//" not in url else None
    return None


def deezer_picture_of(mbid: str) -> str | None:
    """The address of an artist's picture by its MusicBrainz ID, or None."""
    try:
        number = fetch_deezer_artist(mbid, _closing)
    except MusicBrainzError as error:
        raise LookupFailed(str(error)) from error
    body = download(f"{DEEZER_ARTIST_URL}/{number}") if number else None
    if body is None:
        return None
    try:
        payload = json.loads(body)
    except ValueError as error:
        raise LookupFailed("unexpected answer from Deezer") from error
    error = payload.get("error")
    if error:
        if isinstance(error, dict) and error.get("code") == DEEZER_NO_DATA:
            return None
        raise LookupFailed(f"Deezer: {error}")
    url = payload.get("picture_big") or ""
    return url if url and "/artist//" not in url else None


def _deezer_list(path: str, params: dict[str, str]) -> list[dict]:
    body = download(f"https://api.deezer.com/{path}?{urllib.parse.urlencode(params)}")
    try:
        payload = json.loads(body) if body is not None else {}
    except ValueError as error:
        raise LookupFailed("unexpected answer from Deezer") from error
    error = payload.get("error")
    if error and not (isinstance(error, dict) and error.get("code") == DEEZER_NO_DATA):
        raise LookupFailed(f"Deezer: {error}")
    return [entry for entry in payload.get("data") or [] if isinstance(entry, dict)]


def deezer_picture_by_albums(name: str, albums: list[str]) -> str | None:
    """The picture of the one artist of this name who made these albums, or None
    unless exactly one on Deezer has any of them."""
    wanted = {track_key(album, "") for album in albums}
    found = []
    namesakes = [
        artist for artist in _deezer_list("search/artist", {"q": name, "limit": "10"})
        if _same_artist(artist.get("name", ""), name)
    ]
    for artist in namesakes[:MAX_NAMESAKES]:
        titles = _deezer_list(f"artist/{artist.get('id')}/albums", {"limit": "100"})
        if any(track_key(album.get("title", ""), "") in wanted for album in titles):
            found.append(artist)
    url = found[0].get("picture_big") or "" if len(found) == 1 else ""
    return url if url and "/artist//" not in url else None


def _write_file(path: Path, data: bytes) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_bytes(data)
    os.replace(temp, path)


def lookup_artist(
    name: str, api_key: str, record_path: Path, image_path: Path, other_name: str = "",
    mbid: str = "",
    albums: list[str] | None = None,
) -> ArtistRecord:
    """Ask the internet about an artist and save what it says. `other_name` is the
    name written another way (the Localised tab): asked about when the name isn't found."""
    name, own_id = split_identity(name)
    if own_id:  # shares its name: what goes by the name could be the other's
        mbid, api_key, other_name = own_id, "", ""
    if own_id:
        picture_url = deezer_picture_of(own_id)
        if not picture_url and albums:
            picture_url = deezer_picture_by_albums(name, albums)
    else:
        picture_url = find_deezer_picture(name)
    if not picture_url and other_name:
        picture_url = find_deezer_picture(other_name)
    picture = download(picture_url) if picture_url else None

    description = ""
    bio_checked = bool(own_id)
    if api_key:
        try:
            description = fetch_artist_bio(api_key, name)
            if not description and other_name:
                description = fetch_artist_bio(api_key, other_name)
            bio_checked = True
        except LastFmError as error:
            if error.code in LASTFM_RETRY_CODES:
                raise LookupFailed(error.message) from error
            print(f"MusicHive: Last.fm artist lookup failed: {error.message}", file=sys.stderr)

    source_url, wiki_checked = "", False
    if not description:
        ask = wikipedia.asker(download_wikipedia, LookupFailed)
        try:
            description, source_url = wikipedia.fetch_description(ask, name, mbid, i18n.active())
            if not description and other_name and not mbid:
                description, source_url = wikipedia.fetch_description(ask, other_name, "", i18n.active())
            wiki_checked = True
        except LookupFailed as error:  # the picture is still worth keeping
            print(f"MusicHive: Wikipedia lookup failed for {name}: {error}", file=sys.stderr)

    if _closing.is_set():
        raise LookupFailed("closing")  # an answer cut short is not worth keeping
    record_path.parent.mkdir(parents=True, exist_ok=True)
    if picture:
        _write_file(image_path, picture)
    record = ArtistRecord(description, image_path.exists(), bio_checked, time.time(), source_url, wiki_checked)
    _write_file(record_path, json.dumps(asdict(record)).encode("utf-8"))
    return record


def _read_record(path: Path) -> ArtistRecord | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return ArtistRecord(
            str(data["description"]),
            bool(data["has_image"]),
            bool(data["bio_checked"]),
            float(data["fetched"]),
            str(data.get("source_url", "")),
            bool(data.get("wiki_checked", False)),
        )
    except (OSError, ValueError, TypeError, KeyError):
        return None


class _Signals(QObject):
    done = Signal(str, object)  # artist name, ArtistRecord
    failed = Signal(str, str)  # artist name, what went wrong


class _LookupTask(QRunnable):
    def __init__(
        self,
        name: str,
        api_key: str,
        record_path: Path,
        image_path: Path,
        signals: _Signals,
        other_name: str = "",
        mbid: str = "",
        albums: list[str] | None = None,
    ) -> None:
        super().__init__()
        self._name = name
        self._other_name = other_name
        self._mbid = mbid
        self._albums = albums
        self._api_key = api_key
        self._record_path = record_path
        self._image_path = image_path
        self._signals = signals

    def run(self) -> None:
        try:
            record = lookup_artist(
                self._name, self._api_key, self._record_path, self._image_path, self._other_name,
                self._mbid, self._albums,
            )
            time.sleep(LOOKUP_PAUSE_SECONDS)
        except Exception as error:  # never let a thread die silently
            self._report(self._signals, "failed", str(error))
        else:
            self._report(self._signals, "done", record)

    def _report(self, signals: _Signals, name: str, result: object) -> None:
        try:
            getattr(signals, name).emit(self._name, result)
        except RuntimeError:
            if not _closing.is_set():  # else it took too long and nobody is left to tell
                raise


# ----- what the rest of the program uses -----


class ArtistInfoService(QObject):
    """Answers with what is known about an artist, and looks up what is not.

    Asking never waits for the internet: when a lookup finishes,
    `artist_updated` says that there is more to show for that artist.
    """

    artist_updated = Signal(str)  # the artist's name

    # The artist's name written another way (the Localised tab), or "": main.py sets it.
    other_name: Callable[[str], str] | None = None
    # The artist's MusicBrainz ID from the files, or "": main.py sets it too.
    artist_id: Callable[[str], str] | None = None

    # The titles of an artist's albums in the library (by its identity): so is this.
    albums_of: Callable[[str], list[str]] | None = None

    def __init__(self, api_key: str, folder: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._api_key = api_key
        self._folder = folder
        self._records: dict[str, ArtistRecord | None] = {}  # by name; None = nothing yet
        self._thumbnails: dict[str, QImage | None] = {}
        self._requested: set[str] = set()  # asked for during this session
        self._waiting: list[str] = []  # the newest request is served first
        self._busy = False
        self._retry_at = 0.0

        self._signals = _Signals(self)
        self._signals.done.connect(self._on_done)
        self._signals.failed.connect(self._on_failed)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)

    def description(self, name: str) -> str:
        record = self._record(name)
        return record.description if record is not None else ""

    def source_url(self, name: str) -> str:
        """The Wikipedia article the description is from, "" if it is Last.fm's."""
        record = self._record(name)
        return record.source_url if record is not None else ""

    def image(self, name: str) -> QImage | None:
        """The artist's picture at full size, or None if there is none."""
        record = self._record(name)
        if record is None or not record.has_image:
            return None
        image = QImage(str(self._path(name, ".jpg")))
        return None if image.isNull() else image

    def thumbnail(self, name: str) -> QImage | None:
        """The artist's picture, square and small enough for a list row."""
        self._record(name)  # starts a lookup if one is needed
        if name not in self._thumbnails:
            image = self.image(name)
            self._thumbnails[name] = (
                None if image is None else make_square_icon(image, THUMBNAIL_SIDE)
            )
        return self._thumbnails[name]

    def shutdown(self) -> None:
        self._waiting.clear()
        _closing.set()
        self._pool.waitForDone(3000)

    # ----- internal -----

    def _path(self, name: str, suffix: str) -> Path:
        digest = hashlib.sha1(track_key(name, "").encode("utf-8")).hexdigest()
        return self._folder / f"{digest}{suffix}"

    def _record(self, name: str) -> ArtistRecord | None:
        if name not in self._records:
            self._records[name] = _read_record(self._path(name, ".json"))
        record = self._records[name]
        if self._needs_lookup(record):
            self._request(name)
        return record

    def _needs_lookup(self, record: ArtistRecord | None) -> bool:
        if record is None or (self._api_key and not record.bio_checked):
            return True
        if not record.description and not record.wiki_checked:
            return True  # once a session at most, as every lookup
        complete = record.has_image and bool(record.description)
        return not complete and time.time() - record.fetched > RETRY_MISSING_SECONDS

    def _request(self, name: str) -> None:
        if name in self._requested or time.monotonic() < self._retry_at:
            return
        self._requested.add(name)
        self._waiting.append(name)
        self._start_next()

    def _start_next(self) -> None:
        if self._busy or not self._waiting:
            return
        self._busy = True
        name = self._waiting.pop()
        other = self.other_name(name) if "\n" not in name and self.other_name is not None else ""
        self._pool.start(
            _LookupTask(
                name,
                self._api_key,
                self._path(name, ".json"),
                self._path(name, ".jpg"),
                self._signals,
                other if other and other != name else "",
                self.artist_id(name) if self.artist_id is not None else "",
                self.albums_of(name) if "\n" in name and self.albums_of is not None else [],
            )
        )

    def _on_done(self, name: str, record: ArtistRecord) -> None:
        self._busy = False
        self._records[name] = record
        self._thumbnails.pop(name, None)
        self.artist_updated.emit(name)
        self._start_next()

    def _on_failed(self, name: str, message: str) -> None:
        """Probably no connection: stop for a while, and let the rows ask again later."""
        print(f"MusicHive: artist lookup failed for {name}: {message}", file=sys.stderr)
        self._busy = False
        self._retry_at = time.monotonic() + OFFLINE_RETRY_SECONDS
        self._requested.difference_update(self._waiting)
        self._requested.discard(name)
        self._waiting.clear()
