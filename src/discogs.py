"""Genres and styles from Discogs. Searching needs a personal access token
(free, made at discogs.com/settings/developers), kept in the secrets file.

Discogs gives each release a few broad genres ("Electronic") and finer styles
("Deep House"); the styles come first, as they say more. It knows albums, not
artists on their own, so there is no artist lookup.
"""

import re
import threading
import urllib.parse

from src.musicbrainz import plain
from src.web_api import Throttle, get_json

SEARCH_URL = "https://api.discogs.com/database/search"
SERVICE = "Discogs"
_throttle = Throttle(1.05)  # 60 requests a minute with a token

# Discogs's own genre with commas in it would be split into three by the genre tag.
RENAMED = {"Folk, World, & Country": "Folk / World / Country"}


def _artist_name(name: str) -> str:
    """Without the number Discogs adds to tell artists of the same name apart
    ("Nirvana (2)") and the "*" it adds to names written another way."""
    return re.sub(r"\s*\(\d+\)$", "", name.strip().rstrip("*")).strip()


def _fits(entry: dict, artist: str, album: str) -> bool:
    """Whether a search result is by `artist` and, if given, called `album`.
    Discogs titles a release "Artist - Album"."""
    whole = str(entry.get("title") or "")
    by, _dash, title = whole.partition(" - ")
    by_plain = plain(_artist_name(by))
    wanted = plain(artist)
    if not by_plain or not wanted or (by_plain != wanted and wanted not in by_plain):
        return False
    return not album or plain(title) == plain(album)


def find_genres(
    token: str, level: str, artist: str, name: str, cancel: threading.Event | None = None
) -> list[str]:
    """The styles and genres Discogs gives an album (`level` "album", `name` its
    title) or a release with a song on it ("song", `name` the song's title), styles
    first. Discogs has nothing for "artist". [] if none, without a token, or if
    cancelled. Raises WebApiError."""
    if not token or not artist or not name or level not in ("album", "song"):
        return []
    if level == "album":
        lookups = [("master", {"release_title": name}), ("release", {"release_title": name})]
    else:
        lookups = [("release", {"track": name})]
    headers = {"Authorization": f"Discogs token={token}"}
    for kind, params in lookups:
        query = urllib.parse.urlencode({"type": kind, "artist": artist, "per_page": "10", **params})
        answer = get_json(f"{SEARCH_URL}?{query}", SERVICE, _throttle, headers, cancel)
        if answer is None:
            return []
        for entry in answer.get("results") or []:
            if not isinstance(entry, dict) or not _fits(entry, artist, name if level == "album" else ""):
                continue
            names = [*(entry.get("style") or []), *(entry.get("genre") or [])]
            names = [RENAMED.get(str(n), str(n)).strip() for n in names if n]
            if names:
                return list(dict.fromkeys(names))
    return []


def find_label(token: str, artist: str, album: str, cancel: threading.Event | None = None) -> str:
    """The record label of an album's release; "" if none, without a token, or if
    cancelled. Raises WebApiError."""
    if not token or not artist or not album:
        return ""
    query = urllib.parse.urlencode(
        {"type": "release", "artist": artist, "release_title": album, "per_page": "10"}
    )
    headers = {"Authorization": f"Discogs token={token}"}
    answer = get_json(f"{SEARCH_URL}?{query}", SERVICE, _throttle, headers, cancel)
    for entry in (answer or {}).get("results") or []:
        if isinstance(entry, dict) and _fits(entry, artist, album):
            for name in entry.get("label") or []:
                name = _artist_name(str(name))  # labels are numbered like artists
                if name and not name.casefold().startswith(("not on label", "none")):
                    return name
    return ""
