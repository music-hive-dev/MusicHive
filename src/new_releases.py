"""New releases by the library's artists, from MusicBrainz, for the Suggestions tab.

Which artists: everyone with at least MIN_SONGS songs in the library (as artist or
album artist), but not "Various Artists". MusicBrainz is asked by artist ID, as
names are shared (two bands called Heavenly, a joke account called Taylor Swift):

- Songs tagged with a MusicBrainz artist ID give it directly.
- For the others, the ID is looked up once by name together with one of the
  artist's album titles, so the right one of several namesakes is found. Lookups
  that find nothing are tried again after UNKNOWN_RETRY_DAYS.

Then one search asks for many artists at once: release groups (albums, EPs and
singles) first released from WINDOW_BACK_DAYS ago up to WINDOW_AHEAD_DAYS ahead.
Compilations, remixes, live broadcasts and the like are left out, and so is what
the library already has (by release group ID, or by title). Covers come from the
Cover Art Archive. All of it is kept in the data folder and looked at again after
CHECK_EVERY_HOURS, so the tab opens without waiting.
"""

import datetime
import json
import re
import threading
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from src.artist_info import LookupFailed, download
from src.musicbrainz import LUCENE_SPECIAL, USER_AGENT, MusicBrainzError, _get, plain
from src.wikipedia import MUSICBRAINZ_ID

MIN_SONGS = 3
WINDOW_BACK_DAYS = 90
WINDOW_AHEAD_DAYS = 180
CHECK_EVERY_HOURS = 20
UNKNOWN_RETRY_DAYS = 30
IDS_PER_SEARCH = 40  # artist IDs in one search
NAMES_PER_SEARCH = 8  # names (with an album each) in one ID lookup
RESULTS_PER_PAGE = 100
PAGES_MAX = 5  # per search: a very busy batch of artists is cut short there
COVERS_MAX = 60
COVER_URL = "https://coverartarchive.org/release-group/{id}/front-250"
PAGE_URL = "https://musicbrainz.org/release-group/"
VARIOUS_ARTISTS_ID = "89ad4ac3-39f7-470e-963a-56509c546377"
VARIOUS_NAMES = {"variousartists", "various", "va", "verschiedenekunstler", "diverse"}
WANTED_TYPES = ("album", "ep", "single")
SKIPPED_SECONDARY = {
    "compilation", "remix", "dj-mix", "mixtape/street", "interview", "spokenword",
    "audiobook", "audio drama", "demo", "field recording",
}
FILE_NAME = "new-releases.json"
COVER_FOLDER = "new-releases"
_BRACKETS = re.compile(r"\s*[(\[][^)\]]*[)\]]")


@dataclass
class LibraryArtist:
    """An artist as the library knows them."""
    name: str
    mbid: str = ""  # from the tags, if they have one
    songs: int = 0
    albums: Counter = field(default_factory=Counter)  # album title -> songs
    had: set[str] = field(default_factory=set)  # titles(), of albums and songs the library has


@dataclass
class NewRelease:
    id: str  # the release group's MusicBrainz ID
    title: str
    credit: str  # as MusicBrainz writes who it is by
    date: str  # "2026-11-05", or only "2026-11" or "2026"
    kind: str  # "Album", "EP" or "Single"
    artist: str  # the library's name of the artist it was found for

    @property
    def url(self) -> str:
        return PAGE_URL + self.id

    def is_out(self, today: datetime.date) -> bool:
        return self.date <= today.isoformat()


def titles(text: str) -> set[str]:
    """A title for comparing, with and without what stands in brackets
    ("Album (Deluxe Edition)" is "Album" too)."""
    found = {plain(text), plain(_BRACKETS.sub("", text))}
    found.discard("")
    return found


def library_artists(songs: Iterable[tuple[str, str, str, str]]) -> list[LibraryArtist]:
    """The artists worth asking about, from the songs' (artist name, artist ID, album,
    title): an artist and an album artist each make one entry. A tag with several IDs
    (songs by more than one artist) counts as none."""
    found: dict[str, LibraryArtist] = {}
    for name, mbid, album, title in songs:
        name, mbid = name.strip(), mbid.strip().lower()
        if not name or plain(name) in VARIOUS_NAMES or mbid == VARIOUS_ARTISTS_ID:
            continue
        if not MUSICBRAINZ_ID.fullmatch(mbid):
            mbid = ""
        key = mbid or plain(name)
        if not key:
            continue
        artist = found.setdefault(key, LibraryArtist(name, mbid))
        artist.songs += 1
        if album:
            artist.albums[album] += 1
            artist.had |= titles(album)
        if title:
            artist.had |= titles(title)
    return [artist for artist in found.values() if artist.songs >= MIN_SONGS]


def _escape(text: str) -> str:
    return LUCENE_SPECIAL.sub(r"\\\1", text)


def _credit(entry: dict) -> str:
    return "".join(
        (part.get("name") or part.get("artist", {}).get("name", "")) + (part.get("joinphrase") or "")
        for part in entry.get("artist-credit") or []
    ).strip()


def _search(query: str, cancel: threading.Event) -> list[dict] | None:
    """All release groups a search finds (up to PAGES_MAX pages). None if cancelled."""
    found: list[dict] = []
    for page in range(PAGES_MAX):
        answer = _get("release-group", {
            "query": query, "limit": str(RESULTS_PER_PAGE), "offset": str(page * RESULTS_PER_PAGE),
        }, cancel)
        if answer is None:
            return None
        groups = answer.get("release-groups") or []
        found.extend(groups)
        if not groups or len(found) >= int(answer.get("count") or 0):
            break
    return found


def find_ids(artists: list[LibraryArtist], cancel: threading.Event) -> dict[str, str] | None:
    """{plain name: MusicBrainz ID} of artists without one, found by name and their
    best-known album title; "" where nothing fits. None if cancelled."""
    found: dict[str, str] = {}
    asking = [artist for artist in artists if artist.albums]
    for artist in artists:
        found[plain(artist.name)] = ""
    for start in range(0, len(asking), NAMES_PER_SEARCH):
        batch = asking[start:start + NAMES_PER_SEARCH]
        albums = {plain(artist.name): artist.albums.most_common(1)[0][0] for artist in batch}
        query = " OR ".join(
            f'(artistname:"{_escape(artist.name)}" AND releasegroup:"{_escape(albums[plain(artist.name)])}")'
            for artist in batch
        )
        groups = _search(query, cancel)
        if groups is None:
            return None
        votes: dict[str, Counter] = {}
        for group in groups:
            title = titles(group.get("title", ""))
            for part in group.get("artist-credit") or []:
                person = part.get("artist") or {}
                for name in {plain(part.get("name", "")), plain(person.get("name", ""))}:
                    if name in albums and person.get("id") and titles(albums[name]) & title:
                        votes.setdefault(name, Counter())[person["id"]] += 1
        for name, counts in votes.items():
            found[name] = counts.most_common(1)[0][0]
    return found


def find_releases(
    ids: dict[str, str], had: dict[str, set[str]], owned_groups: set[str],
    today: datetime.date, cancel: threading.Event,
) -> list[NewRelease] | None:
    """New release groups by these artists ({MusicBrainz ID: the library's name}),
    newest first, without what the library has (`had`: titles() by ID). None if
    cancelled."""
    since = (today - datetime.timedelta(days=WINDOW_BACK_DAYS)).isoformat()
    until = (today + datetime.timedelta(days=WINDOW_AHEAD_DAYS)).isoformat()
    kinds = " OR ".join(WANTED_TYPES)
    found: dict[str, NewRelease] = {}
    order = list(ids)
    for start in range(0, len(order), IDS_PER_SEARCH):
        batch = order[start:start + IDS_PER_SEARCH]
        query = (
            f"arid:({' OR '.join(batch)}) AND firstreleasedate:[{since} TO {until}]"
            f" AND primarytype:({kinds})"
        )
        groups = _search(query, cancel)
        if groups is None:
            return None
        for group in groups:
            group_id, date = group.get("id", ""), group.get("first-release-date") or ""
            kind = group.get("primary-type") or ""
            secondary = {text.casefold() for text in group.get("secondary-types") or []}
            if (
                not group_id or group_id in found or group_id in owned_groups or not date
                or kind.casefold() not in WANTED_TYPES or secondary & SKIPPED_SECONDARY
                or not since <= date <= until
            ):
                continue
            by = [part.get("artist", {}).get("id", "") for part in group.get("artist-credit") or []]
            mine = next((mbid for mbid in by if mbid in ids), "")
            if not mine or titles(group.get("title", "")) & had.get(mine, set()):
                continue
            found[group_id] = NewRelease(group_id, group.get("title", ""), _credit(group), date, kind, ids[mine])
    return sorted(found.values(), key=lambda release: (release.date, release.title), reverse=True)


class NewReleases(QObject):
    """Keeps the list and looks again when it is due, on a thread of its own."""

    updated = Signal(list)  # NewReleases
    cover_ready = Signal(str, str)  # release group ID, the file
    failed = Signal(str)

    def __init__(self, folder: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._folder = folder
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._data = self._load()
        self.dismissed: set[str] = set(self._data.get("dismissed", []))

    # ----- what is known -----

    def _load(self) -> dict:
        try:
            data = json.loads((self._folder / FILE_NAME).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        with self._lock:
            data = dict(self._data)
        data["dismissed"] = sorted(self.dismissed)
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
            path = self._folder / FILE_NAME
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            temporary.replace(path)
        except OSError:
            pass  # looked up again next time

    def releases(self, library: str) -> list[NewRelease]:
        """What the last look found for this library (not those dismissed)."""
        entry = self._data.get("libraries", {}).get(library, {})
        try:
            found = [NewRelease(**item) for item in entry.get("releases", [])]
        except TypeError:
            return []
        return [release for release in found if release.id not in self.dismissed]

    def cover(self, release_id: str) -> str:
        path = self._folder / COVER_FOLDER / f"{release_id}.jpg"
        return str(path) if path.is_file() else ""

    def due(self, library: str) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return False
        checked = self._data.get("libraries", {}).get(library, {}).get("checked", 0)
        return time.time() - checked > CHECK_EVERY_HOURS * 3600

    def dismiss(self, release_ids: Iterable[str]) -> None:
        self.dismissed.update(release_ids)
        self._save()

    # ----- looking -----

    def check(self, library: str, artists: list[LibraryArtist], owned_groups: set[str]) -> None:
        """Look again for this library's artists (on a thread; `updated` tells)."""
        if not self.due(library):
            return
        self._cancel.clear()
        self._thread = threading.Thread(
            target=self._run, args=(library, artists, owned_groups), daemon=True, name="new-releases"
        )
        self._thread.start()

    def shutdown(self) -> None:
        self._cancel.set()

    def _run(self, library: str, artists: list[LibraryArtist], owned_groups: set[str]) -> None:
        try:
            releases = self._look(artists, owned_groups)
        except (MusicBrainzError, LookupFailed) as error:
            self._emit("failed", str(error))
            return
        except Exception as error:  # never let a thread die silently
            self._emit("failed", str(error))
            return
        if releases is None:
            return
        with self._lock:
            self._data.setdefault("libraries", {})[library] = {
                "checked": time.time(), "releases": [asdict(release) for release in releases],
            }
        self._save()
        self._emit("updated", [release for release in releases if release.id not in self.dismissed])
        self._fetch_covers(releases)

    def _look(self, artists: list[LibraryArtist], owned_groups: set[str]) -> list[NewRelease] | None:
        known: dict = self._data.setdefault("ids", {})  # plain name -> [ID or "", when looked up]
        now = time.time()
        unknown = [
            artist for artist in artists if not artist.mbid and (
                plain(artist.name) not in known
                or (not known[plain(artist.name)][0] and now - known[plain(artist.name)][1]
                    > UNKNOWN_RETRY_DAYS * 86400)
            )
        ]
        if unknown:
            found = find_ids(unknown, self._cancel)
            if found is None:
                return None
            with self._lock:
                for name, mbid in found.items():
                    known[name] = [mbid, now]
            self._save()
        ids: dict[str, str] = {}
        had: dict[str, set[str]] = {}
        for artist in sorted(artists, key=lambda a: -a.songs):
            mbid = artist.mbid or known.get(plain(artist.name), ["", 0])[0]
            if mbid:
                ids.setdefault(mbid, artist.name)
                had.setdefault(mbid, set()).update(artist.had)
        return find_releases(ids, had, owned_groups, datetime.date.today(), self._cancel)

    def _fetch_covers(self, releases: list[NewRelease]) -> None:
        folder = self._folder / COVER_FOLDER
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return
        wanted = {release.id for release in releases[:COVERS_MAX]}
        for path in folder.iterdir():  # those no longer listed
            if path.stem not in wanted:
                path.unlink(missing_ok=True)
        for release in releases[:COVERS_MAX]:
            path, missing = folder / f"{release.id}.jpg", folder / f"{release.id}.none"
            if path.exists() or missing.exists() or self._cancel.is_set():
                continue
            try:
                data = download(COVER_URL.format(id=release.id), USER_AGENT)
            except LookupFailed:
                continue
            try:
                if data:
                    path.write_bytes(data)
                    self._emit("cover_ready", release.id, str(path))
                else:
                    missing.touch()
            except OSError:
                return
            if self._cancel.wait(0.3):
                return

    def _emit(self, name: str, *args) -> None:
        try:
            getattr(self, name).emit(*args)
        except RuntimeError:
            pass  # MusicHive was closed meanwhile
