"""Tempo (BPM) and musical key from GetSongBPM. It needs a free API key
(getsongbpm.com/api), kept in the secrets file, and asks for a link back to
getsongbpm.com, which is in the About window.
"""

import threading
import urllib.parse
from dataclasses import dataclass

from src.musicbrainz import plain
from src.web_api import Throttle, get_json

API_URL = "https://api.getsong.co"
SERVICE = "GetSongBPM"
_throttle = Throttle(1.25)  # it allows 3000 requests an hour


@dataclass
class Tempo:
    bpm: str  # whole beats per minute, such as "128"; "" if unknown
    key: str  # such as "C♯m"; "" if unknown


def _from(entry: dict) -> Tempo:
    raw = str(entry.get("tempo") or "").strip()
    try:
        bpm = str(round(float(raw))) if raw and float(raw) > 0 else ""
    except ValueError:
        bpm = ""
    return Tempo(bpm, str(entry.get("key_of") or "").strip())


def find_tempo(
    key: str, artist: str, title: str, cancel: threading.Event | None = None
) -> Tempo | None:
    """The tempo and key of a song, or None if GetSongBPM does not know it (or
    if cancelled). Raises WebApiError."""
    if not key or not artist or not title:
        return None
    headers = {"X-API-KEY": key}
    query = urllib.parse.urlencode(
        {"type": "both", "limit": "10", "lookup": f"song:{title} artist:{artist}"}
    )
    answer = get_json(f"{API_URL}/search/?{query}", SERVICE, _throttle, headers, cancel)
    found = (answer or {}).get("search")
    if not isinstance(found, list):  # an object with an error when nothing fits
        return None
    for entry in found:
        if not isinstance(entry, dict) or plain(str(entry.get("title") or "")) != plain(title):
            continue
        by = plain(str((entry.get("artist") or {}).get("name") or ""))
        if by and by != plain(artist) and by not in plain(artist):
            continue
        tempo = _from(entry)
        if not (tempo.bpm and tempo.key) and entry.get("id"):  # the song's own page has more
            query = urllib.parse.urlencode({"id": str(entry["id"])})
            song = get_json(f"{API_URL}/song/?{query}", SERVICE, _throttle, headers, cancel)
            if isinstance((song or {}).get("song"), dict):
                more = _from(song["song"])
                tempo = Tempo(tempo.bpm or more.bpm, tempo.key or more.key)
        if tempo.bpm or tempo.key:
            return tempo
    return None
