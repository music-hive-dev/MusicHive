"""Looking albums up on MusicBrainz, and working out what that would change.

MusicBrainz needs no account or key, but every request must name the app and a
way to reach its makers (the User-Agent), and there may be at most about one
request per second: _wait_turn() keeps to that for the whole app. When the
server is busy it answers 503 (or 429); the request is then tried again after a
pause. Its data is public domain (CC0), so it may be written into the files.

Everything here runs on a background thread, except building the proposals,
which is quick.
"""

import json
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from src.i18n import tr
from src.net_errors import connection_problem

API_URL = "https://musicbrainz.org/ws/2"
RELEASE_PAGE_URL = "https://musicbrainz.org/release/"
USER_AGENT = "MusicHive ( https://github.com/music-hive-dev/MusicHive )"
REQUEST_TIMEOUT = 20  # seconds
SECONDS_BETWEEN_REQUESTS = 1.1  # MusicBrainz allows one a second on average
BUSY_WAITS = (2, 5, 10, 20)  # seconds, when the server says it is busy; then give up
SEARCH_RESULTS = 10
LUCENE_SPECIAL = re.compile(r'([+\-&|!(){}\[\]^"~*?:\\/])')

# Tags a lookup can change, in the order they are shown.
TAG_ORDER = (
    "album", "albumartist", "date", "discnumber", "disctotal",
    "tracknumber", "tracktotal", "title", "artist",
)
NUMBER_TAGS = {"tracknumber", "tracktotal", "discnumber", "disctotal"}
# Changed without asking when they differ; titles and artists only when missing,
# as MusicBrainz's way of writing them (such as curly apostrophes) is a matter of taste.
TICKED_WHEN_DIFFERENT = {"album", "albumartist", "date", *NUMBER_TAGS}
# The IDs a lookup can save into the files (as Picard names them). The album's go
# to every song, the track's only to songs matched to a track.
ALBUM_ID_TAGS = ("musicbrainzalbumid", "musicbrainzreleasegroupid", "musicbrainzalbumartistid")
TRACK_ID_TAGS = ("musicbrainztrackid", "musicbrainzreleasetrackid", "musicbrainzartistid")
ID_TAGS = (*ALBUM_ID_TAGS, *TRACK_ID_TAGS)


class MusicBrainzError(Exception):
    pass


_turn_lock = threading.Lock()
_last_request = 0.0


class UnknownRelease(MusicBrainzError):
    """MusicBrainz has nothing under that ID (any more)."""


def _wait_turn(cancel: threading.Event | None) -> bool:
    """Wait until another request may be sent. False if cancelled meanwhile."""
    global _last_request
    with _turn_lock:
        wait = _last_request + SECONDS_BETWEEN_REQUESTS - time.monotonic()
        if wait > 0:
            if cancel is not None and cancel.wait(wait):
                return False
            if cancel is None:
                time.sleep(wait)
        _last_request = time.monotonic()
    return True


def _get(path: str, params: dict[str, str], cancel: threading.Event | None = None) -> dict | None:
    """Ask the web service; None if cancelled. Raises MusicBrainzError."""
    query = urllib.parse.urlencode({**params, "fmt": "json"})
    request = urllib.request.Request(
        f"{API_URL}/{path}?{query}",
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    for attempt in range(len(BUSY_WAITS) + 1):
        if not _wait_turn(cancel):
            return None
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            if error.code in (429, 503) and attempt < len(BUSY_WAITS):
                retry = (error.headers.get("Retry-After") or "").strip() if error.headers else ""
                wait = int(retry) if retry.isdigit() else BUSY_WAITS[attempt]
                if cancel is not None and cancel.wait(wait):
                    return None
                if cancel is None:
                    time.sleep(wait)
                continue
            if error.code in (429, 503):
                raise MusicBrainzError(tr("MusicBrainz is busy; try again later")) from error
            if error.code == 404:
                raise UnknownRelease(tr("MusicBrainz does not know that release")) from error
            raise MusicBrainzError(f"HTTP {error.code} {error.reason}") from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise MusicBrainzError(tr("Cannot reach MusicBrainz: {problem}. Try again in a moment.").format(
                problem=connection_problem(error),
            )) from error
        except ValueError as error:
            raise MusicBrainzError(tr("MusicBrainz sent something unexpected")) from error
    return None


def _credit(credits: list | None) -> str:
    """An artist credit as one name, such as "Simon & Garfunkel"."""
    return "".join(
        (part.get("name") or part.get("artist", {}).get("name", "")) + (part.get("joinphrase") or "")
        for part in credits or []
    ).strip()


def _credit_ids(credits: list | None) -> str:
    """The IDs of the artists in a credit, as a tag value ("id; id")."""
    ids = [(part.get("artist") or {}).get("id", "") for part in credits or []]
    return "; ".join(dict.fromkeys(i for i in ids if i))


def plain(text: str) -> str:
    """Text with case, accents, "&" and punctuation taken out, for comparing."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    text = re.sub(r"\s*[&+]\s*", " and ", text)
    return re.sub(r"[\W_]+", "", text)


def _year(text: str) -> str:
    return text[:4] if text[:4].isdigit() else ""


@dataclass
class Candidate:
    """A release a search found."""

    mbid: str
    title: str
    artist: str
    date: str
    country: str
    track_count: int
    formats: str  # such as "2×CD"
    status: str
    score: int  # MusicBrainz's own, 0 to 100
    rank: float = 0.0  # ours: how well it fits the songs

    @property
    def description(self) -> str:
        parts = [f"{self.title} – {self.artist}"]
        parts += [part for part in (self.date, self.country, self.formats) if part]
        parts.append(tr("%n track(s)", "", self.track_count))
        if self.status and self.status != "Official":
            parts.append(self.status.lower())
        return " · ".join(parts)


@dataclass
class Track:
    disc: int
    number: int
    title: str
    artist: str
    length_ms: int | None
    recording_id: str = ""
    track_id: str = ""  # this track of this release
    artist_ids: str = ""  # "id; id"


@dataclass
class Release:
    mbid: str
    title: str
    artist: str
    date: str  # of this release, such as "2009-09-09"
    first_date: str  # when the album first came out
    discs: dict[int, int]  # disc number -> how many tracks it has
    tracks: list[Track] = field(default_factory=list)
    release_group_id: str = ""
    artist_ids: str = ""  # "id; id"


def _candidate(entry: dict) -> Candidate:
    """A release as a search, or a lookup of the release itself, describes it."""
    media = entry.get("media") or []
    formats: dict[str, int] = {}
    for medium in media:
        name = medium.get("format") or ""
        if name:
            formats[name] = formats.get(name, 0) + 1
    return Candidate(
        mbid=entry.get("id", ""),
        title=entry.get("title", ""),
        artist=_credit(entry.get("artist-credit")),
        date=entry.get("date", "") or "",
        country=entry.get("country", "") or "",
        track_count=int(
            entry.get("track-count")
            or sum(int(m.get("track-count") or len(m.get("tracks") or [])) for m in media)
        ),
        formats=" + ".join(f"{n}×{name}" if n > 1 else name for name, n in formats.items()),
        status=entry.get("status", "") or "",
        score=int(entry.get("score") or 0),
    )


def known_release(songs: list) -> str:
    """The release most of an album's songs already name (the MusicBrainz album ID
    that Picard or an earlier lookup saved); "" if fewer than half name one."""
    ids = Counter(song.ids.get("musicbrainzalbumid", "").strip().lower() for song in songs)
    ids.pop("", None)
    if not ids:
        return ""
    mbid, count = ids.most_common(1)[0]
    return mbid if count * 2 >= len(songs) else ""


def find_release(mbid: str, cancel: threading.Event | None = None) -> Candidate | None:
    """The release with this ID, described as a search would. None if cancelled, or
    if MusicBrainz does not know it (any more)."""
    try:
        answer = _get(f"release/{mbid}", {"inc": "artist-credits media"}, cancel)
    except MusicBrainzError:
        return None
    return _candidate(answer) if answer and answer.get("id") else None


def search_releases(
    artist: str, album: str, song_count: int, year: str, cancel: threading.Event | None = None
) -> list[Candidate] | None:
    """Releases that may be this album, the best fitting first. None if cancelled."""
    def escape(text: str) -> str:
        return LUCENE_SPECIAL.sub(r"\\\1", text)

    query = f'release:"{escape(album)}"'
    if artist and artist.casefold() != "various artists":
        query += f' AND artist:"{escape(artist)}"'
    elif artist:
        query += ' AND artist:"Various Artists"'
    answer = _get("release", {"query": query, "limit": str(SEARCH_RESULTS)}, cancel)
    if answer is None:
        return None
    candidates = []
    for entry in answer.get("releases", []):
        candidate = _candidate(entry)
        rank = float(candidate.score)
        if candidate.track_count == song_count:
            rank += 25
        if plain(candidate.title) == plain(album):
            rank += 10
        if year and _year(candidate.date) == year:
            rank += 5
        if candidate.status == "Official":
            rank += 5
        candidate.rank = rank
        candidates.append(candidate)
    candidates.sort(key=lambda c: -c.rank)
    return candidates


def fetch_deezer_artist(mbid: str, cancel: threading.Event | None = None) -> str:
    """An artist's number on Deezer, by the link MusicBrainz has to it; "" if none."""
    answer = _get(f"artist/{mbid}", {"inc": "url-rels"}, cancel) or {}
    for relation in answer.get("relations") or []:
        match = re.match(
            r"https?://(?:www\.)?deezer\.com/(?:\w\w/)?artist/(\d+)",
            (relation.get("url") or {}).get("resource") or "",
        )
        if match:
            return match.group(1)
    return ""


def fetch_release(mbid: str, cancel: threading.Event | None = None) -> Release | None:
    """A release with all its tracks. None if cancelled."""
    answer = _get(f"release/{mbid}", {"inc": "recordings artist-credits release-groups"}, cancel)
    if answer is None:
        return None
    group = answer.get("release-group") or {}
    release = Release(
        mbid=mbid,
        title=answer.get("title", ""),
        artist=_credit(answer.get("artist-credit")),
        date=answer.get("date", "") or "",
        first_date=group.get("first-release-date", "") or "",
        discs={},
        release_group_id=group.get("id", "") or "",
        artist_ids=_credit_ids(answer.get("artist-credit")),
    )
    for medium in answer.get("media") or []:
        disc = int(medium.get("position") or 1)
        tracks = medium.get("tracks") or []
        release.discs[disc] = len(tracks)
        for index, track in enumerate(tracks, start=1):
            number = track.get("position") or index
            release.tracks.append(
                Track(
                    disc=disc,
                    number=int(number),
                    title=track.get("title") or (track.get("recording") or {}).get("title", ""),
                    artist=_credit(track.get("artist-credit"))
                    or _credit((track.get("recording") or {}).get("artist-credit"))
                    or release.artist,
                    length_ms=track.get("length") or (track.get("recording") or {}).get("length"),
                    recording_id=(track.get("recording") or {}).get("id", "") or "",
                    track_id=track.get("id", "") or "",
                    artist_ids=_credit_ids(track.get("artist-credit"))
                    or _credit_ids((track.get("recording") or {}).get("artist-credit"))
                    or release.artist_ids,
                )
            )
    return release


@dataclass
class Change:
    path: Path
    tag: str
    now: str
    new: str
    ticked: bool


def match_tracks(songs: list, release: Release) -> dict[Path, Track]:
    """Which track of the release each song is: by title, number and length.
    Songs that fit no track well enough are left out."""
    scores = []
    for song in songs:
        title = plain(song.values["title"] or song.path.stem)
        for index, track in enumerate(release.tracks):
            score = 0.0
            other = plain(track.title)
            if title and title == other:
                score += 4
            elif title and other and (other in title or title in other):
                score += 2
            if song.track == track.number:
                score += 3 if (song.disc or 1) == track.disc else 1
            if song.duration_ms and track.length_ms:
                gap = abs(song.duration_ms - track.length_ms)
                score += 2 if gap <= 3000 else 1 if gap <= 10000 else -2 if gap > 30000 else 0
            if score >= 3:
                scores.append((score, song.path, index))
    scores.sort(key=lambda entry: -entry[0])
    matched: dict[Path, Track] = {}
    taken: set[int] = set()
    for _score, path, index in scores:
        if path not in matched and index not in taken:
            matched[path] = release.tracks[index]
            taken.add(index)
    return matched


def propose(
    songs: list, release: Release, original_year: bool, year_only: bool
) -> tuple[list[Change], int]:
    """What the release would change in the songs, and how many songs fit no track.

    `songs` are check_tags.Song objects. Album tags go to every song; track tags
    only to the songs matched to a track. With `original_year`, the year is when
    the album first came out rather than when this release did. With `year_only`,
    dates are written as just the year, and full dates the songs have are
    shortened to it too."""
    matched = match_tracks(songs, release)
    date = (release.first_date if original_year else "") or release.date
    if year_only:
        date = _year(date) or date
    several_discs = len(release.discs) > 1
    changes: list[Change] = []
    for song in songs:
        new: dict[str, str] = {"album": release.title, "albumartist": release.artist}
        if date:
            new["date"] = date
        track = matched.get(song.path)
        if track is not None:
            new["title"] = track.title
            new["artist"] = track.artist
            new["tracknumber"] = str(track.number)
            new["tracktotal"] = str(release.discs.get(track.disc, 0) or "")
            if several_discs or song.disc is not None:
                new["discnumber"] = str(track.disc)
                new["disctotal"] = str(len(release.discs))
        now = {
            **{tag: song.values.get(tag, "") for tag in ("album", "albumartist", "title", "artist")},
            "date": getattr(song, "full_date", "") or song.values.get("date", ""),
            "tracknumber": "" if song.track is None else str(song.track),
            "tracktotal": "" if song.track_total is None else str(song.track_total),
            "discnumber": "" if song.disc is None else str(song.disc),
            "disctotal": "" if song.disc_total is None else str(song.disc_total),
        }
        for tag in TAG_ORDER:
            value = new.get(tag, "")
            if not value:
                continue
            current = now[tag]
            if tag == "date" and year_only:
                same = value == current  # a full date is shortened to the year
            elif tag == "date":
                same = _year(value) == _year(current)  # a full date is not needed
            else:
                same = value == current
            if same:
                continue
            ticked = not current or tag in TICKED_WHEN_DIFFERENT
            changes.append(Change(song.path, tag, current, value, ticked))
    return changes, len(songs) - len(matched)


def propose_ids(songs: list, release: Release) -> dict[Path, dict[str, str]]:
    """The MusicBrainz IDs the release would save into the songs, where they differ
    from what the songs have: {path: {tag: ID}}."""
    matched = match_tracks(songs, release)
    album = {
        "musicbrainzalbumid": release.mbid,
        "musicbrainzreleasegroupid": release.release_group_id,
        "musicbrainzalbumartistid": release.artist_ids,
    }
    proposed: dict[Path, dict[str, str]] = {}
    for song in songs:
        new = dict(album)
        track = matched.get(song.path)
        if track is not None:
            new["musicbrainztrackid"] = track.recording_id
            new["musicbrainzreleasetrackid"] = track.track_id
            new["musicbrainzartistid"] = track.artist_ids
        changed = {
            tag: value
            for tag, value in new.items()
            if value and _id_set(value) != _id_set(song.ids.get(tag, ""))
        }
        if changed:
            proposed[song.path] = changed
    return proposed


def _id_set(text: str) -> list[str]:
    """An ID tag's IDs, for comparing: order and case do not matter."""
    return sorted(part.strip().lower() for part in text.split(";") if part.strip())


# ----- names in Latin letters (the tag editor's Localised tab) -----


def is_latin(text: str) -> bool:
    """Whether every letter of `text` is a Latin one ("Miracle Musical", "Ärzte")."""
    letters = [char for char in text if char.isalpha()]
    return bool(letters) and all(unicodedata.name(char, "").startswith("LATIN") for char in letters)


def _same_name(first: str, second: str) -> bool:
    def plain(text: str) -> str:
        return " ".join(unicodedata.normalize("NFKC", text).casefold().split())

    return plain(first) == plain(second)


def _latin_of(entry: dict, wanted: str) -> str:
    """The Latin way of writing a MusicBrainz entry (artist, release group or
    recording) that is `wanted`: its own name if that is Latin, else its Latin alias
    (the language's own romanisation first), else its sort name. "" if none."""
    name = entry.get("name") or entry.get("title") or ""
    aliases = entry.get("aliases") or []
    if not (_same_name(name, wanted) or any(_same_name(a.get("name", ""), wanted) for a in aliases)):
        return ""  # another entry that only looks alike
    if is_latin(name) and not _same_name(name, wanted):
        return name
    latin = [a for a in aliases if is_latin(a.get("name", "")) and not _same_name(a.get("name", ""), wanted)]
    for preferred in (
        lambda a: (a.get("locale") or "").endswith("Latn"),  # "ja-Latn": romanised Japanese
        lambda a: a.get("primary") and (a.get("locale") or "").startswith("en"),
        lambda a: True,
    ):
        for alias in latin:
            if preferred(alias):
                return alias["name"]
    sort_name = entry.get("sort-name") or ""
    return sort_name if is_latin(sort_name) and not _same_name(sort_name, wanted) else ""


def find_latin_names(
    artist: str, album: str, title: str, cancel: threading.Event | None = None,
    want_artist: bool = True,
) -> dict[str, str]:
    """Names written in Latin letters, from MusicBrainz, for those of `artist`, `album`
    and `title` that aren't: {"artist": …, "album": …, "title": …}, only those found.
    Without `want_artist`, the artist only narrows the album and title searches.
    Raises MusicBrainzError."""
    def escape(text: str) -> str:
        return LUCENE_SPECIAL.sub(r"\\\1", text)

    found: dict[str, str] = {}
    if want_artist and artist and not is_latin(artist):
        answer = _get("artist", {"query": f'artist:"{escape(artist)}" OR alias:"{escape(artist)}"', "limit": "5"}, cancel)
        for entry in (answer or {}).get("artists", []):
            latin = _latin_of(entry, artist)
            if latin:
                found["artist"] = latin
                break
    by_artist = f' AND artist:"{escape(artist)}"' if artist else ""
    if album and not is_latin(album):
        answer = _get(
            "release-group", {"query": f'releasegroup:"{escape(album)}"{by_artist}', "limit": "5"}, cancel
        )
        for entry in (answer or {}).get("release-groups", []):
            latin = _latin_of(entry, album)
            if latin:
                found["album"] = latin
                break
    if title and not is_latin(title):
        answer = _get("recording", {"query": f'recording:"{escape(title)}"{by_artist}', "limit": "5"}, cancel)
        for entry in (answer or {}).get("recordings", []):
            latin = _latin_of(entry, title)
            if latin:
                found["title"] = latin
                break
    return found


# ----- genres (the tag editor's Find Genres, and looking up many songs at once) -----


GENRE_LIST_URL = "https://musicbrainz.org/ws/2/genre/all?fmt=txt"
GENRE_LIST_FILE = "musicbrainz_genres.txt"  # in the data folder
GENRE_LIST_DAYS = 30  # how long the downloaded list is used before asking again
_genre_list_lock = threading.Lock()
_genre_list: dict[str, str] | None = None  # squashed name -> MusicBrainz's own name


def _squash(name: str) -> str:
    """A tag's name with case, spaces and punctuation taken out: "Hip-Hop" and
    "hiphop" become the same."""
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", name).casefold().replace("&", "and"))


def _known_genres(cancel: threading.Event | None) -> dict[str, str]:
    """MusicBrainz's list of genres, kept in the data folder for a month. {} if it
    cannot be had."""
    global _genre_list
    with _genre_list_lock:
        if _genre_list is not None:
            return _genre_list
        from src.library_db import data_dir  # not at the top: it needs Qt settings

        path = data_dir() / GENRE_LIST_FILE
        text = ""
        try:
            if time.time() - path.stat().st_mtime < GENRE_LIST_DAYS * 86400:
                text = path.read_text(encoding="utf-8")
        except OSError:
            pass
        if not text:
            if not _wait_turn(cancel):
                return {}  # cancelled: ask again next time
            request = urllib.request.Request(GENRE_LIST_URL, headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                    text = response.read().decode("utf-8")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            except (urllib.error.URLError, TimeoutError, OSError, UnicodeDecodeError):
                try:  # an old list is better than none
                    text = path.read_text(encoding="utf-8")
                except OSError:
                    text = ""
        _genre_list = {_squash(line): line.strip() for line in text.splitlines() if line.strip()}
        return _genre_list


def _genre_names(entry: dict, cancel: threading.Event | None) -> list[str]:
    """An entry's genres, the most voted for first. Without any, its tags that are
    genres written another way ("hiphop", "Post-Rock"), named as MusicBrainz names them."""
    def voted(items) -> list[dict]:
        found = [i for i in items or [] if isinstance(i, dict) and i.get("name") and int(i.get("count") or 0) > 0]
        return sorted(found, key=lambda i: -int(i.get("count") or 0))

    names = [str(g["name"]).strip() for g in voted(entry.get("genres"))]
    if names or not entry.get("tags"):
        return names
    known = _known_genres(cancel)
    found = (known.get(_squash(str(tag["name"]))) for tag in voted(entry.get("tags")))
    return list(dict.fromkeys(name for name in found if name))


def _matches(entries: list, name: str, artist: str) -> list[str]:
    """The ids of the search results that are `name` by `artist`, the best first."""
    wanted, by = plain(name), plain(artist)
    matches = []
    for entry in entries:
        if int(entry.get("score") or 0) < 80:
            continue
        own = plain(entry.get("title") or entry.get("name") or "")
        if own != wanted:
            continue
        credit = _credit(entry.get("artist-credit"))
        if credit and by and plain(credit) != by and by not in plain(credit):
            continue  # a song or album of the same name by someone else
        if entry.get("id"):
            matches.append(entry["id"])
    return matches


# level: (what MusicBrainz calls it, the list in a search answer, the search field)
_GENRE_LOOKUPS = {
    "song": ("recording", "recordings", "recording"),
    "album": ("release-group", "release-groups", "releasegroup"),
    "artist": ("artist", "artists", "artist"),
}


def find_genres(
    level: str, artist: str, name: str, cancel: threading.Event | None = None
) -> list[str]:
    """The genres MusicBrainz knows for a song ("song", `name` its title), an album
    ("album", `name` its title) or `artist` ("artist"); best first. [] if none or
    if cancelled. Raises MusicBrainzError.

    Several entries of the same name by the same artist (live versions, remasters,
    reissues) are tried in turn, as only some of them may have genres."""
    def escape(text: str) -> str:
        return LUCENE_SPECIAL.sub(r"\\\1", text)

    if not artist or level not in _GENRE_LOOKUPS or (level != "artist" and not name):
        return []
    kind, plural, field_name = _GENRE_LOOKUPS[level]
    if level == "artist":
        name, query = artist, f'artist:"{escape(artist)}"'
    else:
        query = f'{field_name}:"{escape(name)}" AND artist:"{escape(artist)}"'
    answer = _get(kind, {"query": query, "limit": "10"}, cancel)
    if answer is None:
        return []
    matches = _matches(answer.get(plural, []), name, "" if level == "artist" else artist)
    for mbid in matches[:3]:  # each one is another request, at one a second
        entry = _get(f"{kind}/{mbid}", {"inc": "genres tags"}, cancel)
        if entry is None:
            return []
        genres = _genre_names(entry, cancel)
        if genres:
            return genres
    return []


# ----- an album's year and label (Auto-Tag) -----


def _album_search(kind: str, field_name: str, artist: str, album: str, cancel) -> list[dict] | None:
    """Search results for `album` by `artist` that have its name; None if cancelled."""
    def escape(text: str) -> str:
        return LUCENE_SPECIAL.sub(r"\\\1", text)

    query = f'{field_name}:"{escape(album)}" AND artist:"{escape(artist)}"'
    answer = _get(kind, {"query": query, "limit": "10"}, cancel)
    if answer is None:
        return None
    wanted, by = plain(album), plain(artist)
    found = []
    for entry in answer.get(kind + "s", []):
        if int(entry.get("score") or 0) < 80 or plain(entry.get("title") or "") != wanted:
            continue
        credit = plain(_credit(entry.get("artist-credit")))
        if credit and by and credit != by and by not in credit:
            continue
        found.append(entry)
    return found


def find_year(artist: str, album: str, cancel: threading.Event | None = None) -> str:
    """The year an album first came out, such as "1997"; "" if MusicBrainz does not
    know it (or if cancelled). Raises MusicBrainzError."""
    if not artist or not album:
        return ""
    for entry in _album_search("release-group", "releasegroup", artist, album, cancel) or []:
        year = _year(entry.get("first-release-date") or "")
        if year:
            return year
    return ""


def find_label(artist: str, album: str, cancel: threading.Event | None = None) -> str:
    """The record label that put an album out, its official releases first; "" if
    MusicBrainz does not know it (or if cancelled). Raises MusicBrainzError."""
    if not artist or not album:
        return ""
    releases = _album_search("release", "release", artist, album, cancel) or []
    releases.sort(key=lambda entry: entry.get("status") != "Official")
    for entry in releases:
        for info in entry.get("label-info") or []:
            name = ((info or {}).get("label") or {}).get("name") or ""
            if name and name.casefold() not in ("[no label]", "no label"):
                return name
    return ""
