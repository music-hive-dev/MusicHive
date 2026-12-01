"""Genres and moods from TheAudioDB. It works with its free shared key ("123") when no
key of your own is in the secrets file; a supporter key allows more requests.

Each song, album and artist there has a genre ("Alternative Rock") and a broader
style ("Rock/Pop"); the genre comes first.
"""

import threading
import urllib.parse

from src.musicbrainz import plain
from src.web_api import Throttle, get_json

API_URL = "https://www.theaudiodb.com/api/v1/json"
FREE_KEY = "123"
SERVICE = "TheAudioDB"
_throttle = Throttle(2.1)  # 30 requests a minute on the free key

# level: (page, parameter for the name, list in the answer, field with the name)
_LOOKUPS = {
    "song": ("searchtrack.php", "t", "track", "strTrack"),
    "album": ("searchalbum.php", "a", "album", "strAlbum"),
    "artist": ("search.php", "", "artists", "strArtist"),
}


def _entry(
    key: str, level: str, artist: str, name: str, cancel: threading.Event | None
) -> dict | None:
    """TheAudioDB's entry for a song ("song", `name` its title), an album ("album",
    `name` its title) or `artist` ("artist"); None if it has none or if cancelled.
    Raises WebApiError."""
    if not artist or level not in _LOOKUPS or (level != "artist" and not name):
        return None
    page, name_parameter, plural, name_field = _LOOKUPS[level]
    params = {"s": artist}
    if name_parameter:
        params[name_parameter] = name
    url = f"{API_URL}/{urllib.parse.quote(key or FREE_KEY)}/{page}?{urllib.parse.urlencode(params)}"
    answer = get_json(url, SERVICE, _throttle, cancel=cancel)
    if answer is None:
        return None
    wanted = plain(artist if level == "artist" else name)
    for entry in answer.get(plural) or []:  # null when nothing is found
        if not isinstance(entry, dict) or plain(str(entry.get(name_field) or "")) != wanted:
            continue
        if level != "artist" and plain(str(entry.get("strArtist") or "")) not in ("", plain(artist)):
            continue
        return entry
    return None


def _text(entry: dict, field: str) -> str:
    value = str(entry.get(field) or "").strip()
    return "" if value.casefold() in ("none", "null") else value


def find_genres(
    key: str, level: str, artist: str, name: str, cancel: threading.Event | None = None
) -> list[str]:
    """The genre and style TheAudioDB gives a song ("song", `name` its title), an
    album ("album", `name` its title) or `artist` ("artist"). [] if none or if
    cancelled. Raises WebApiError."""
    entry = _entry(key, level, artist, name, cancel)
    if entry is None:
        return []
    names = [_text(entry, "strGenre")] + [part.strip() for part in _text(entry, "strStyle").split("/")]
    return list(dict.fromkeys(n for n in names if n))


def find_mood(
    key: str, artist: str, title: str, album: str, cancel: threading.Event | None = None
) -> str:
    """The mood TheAudioDB gives a song ("Happy", "Intense"), or else its album;
    "" if neither has one (or if cancelled). An artist's mood is not used: it says
    too little about any one song. Raises WebApiError."""
    for level, name in (("song", title), ("album", album)):
        if not name or (cancel is not None and cancel.is_set()):
            continue
        entry = _entry(key, level, artist, name, cancel)
        mood = _text(entry, "strMood") if entry else ""
        if mood:
            return mood
    return ""
