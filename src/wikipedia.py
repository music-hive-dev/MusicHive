"""Artists' descriptions from Wikipedia, for artists Last.fm says nothing about.

The article is found through Wikidata, which knows artists by their MusicBrainz
IDs. Without an ID in the files the artist goes by name, and then only if exactly
one artist on Wikidata has it: no description beats somebody else's. Needs no
account. Everything here runs on a background thread.
"""

import json
import re
import urllib.parse
from collections.abc import Callable

from src.library_db import track_key

WIKIDATA_URL = "https://www.wikidata.org/w/api.php"
MUSICBRAINZ_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
ARTIST_PROPERTY = "P434"  # Wikidata's "MusicBrainz artist ID"
SEARCH_RESULTS = 20
MAX_LENGTH = 1200  # characters of the introduction

Ask = Callable[[str, dict[str, str]], dict]  # (address, parameters) -> the answer


def _find_entities(ask: Ask, search: str) -> list[dict]:
    """The Wikidata entries a search finds. Raises what `ask` raises."""
    answer = ask(WIKIDATA_URL, {
        "action": "query", "list": "search", "srlimit": str(SEARCH_RESULTS), "srsearch": search,
    })
    ids = [str(hit["title"]) for hit in answer.get("query", {}).get("search", [])]
    if not ids:
        return []
    answer = ask(WIKIDATA_URL, {
        "action": "wbgetentities", "ids": "|".join(ids), "props": "labels|aliases|sitelinks",
    })
    entities = answer.get("entities", {})
    return [entities[i] for i in ids if i in entities and "missing" not in entities[i]]


def _has_name(entity: dict, name: str) -> bool:
    wanted = track_key(name, "")
    names = [label.get("value", "") for label in entity.get("labels", {}).values()]
    for aliases in entity.get("aliases", {}).values():
        names.extend(alias.get("value", "") for alias in aliases)
    return any(track_key(other, "") == wanted for other in names)


def find_artist(ask: Ask, name: str, mbid: str = "") -> dict | None:
    """The artist's Wikidata entry, or None if it isn't certain which one it is."""
    if MUSICBRAINZ_ID.fullmatch(mbid):
        found = _find_entities(ask, f"haswbstatement:{ARTIST_PROPERTY}={mbid.lower()}")
        return found[0] if len(found) == 1 else None
    quoted = re.sub(r'["\\]', " ", name).strip()
    if not quoted:
        return None
    found = _find_entities(ask, f'haswbstatement:{ARTIST_PROPERTY} "{quoted}"')
    named = [entity for entity in found if _has_name(entity, name)]
    return named[0] if len(named) == 1 else None


def shorten(text: str) -> str:
    """The introduction on one line, ending with a whole sentence."""
    text = " ".join(text.split())
    if len(text) <= MAX_LENGTH:
        return text
    cut = text[:MAX_LENGTH]
    end = max(cut.rfind(mark) for mark in (". ", "! ", "? ", "。"))
    return cut[: end + 1] if end > 0 else cut.rstrip() + "…"


def fetch_description(ask: Ask, name: str, mbid: str = "", language: str = "en") -> tuple[str, str]:
    """(description, the article's address), or ("", "") if there is none: in
    `language` if Wikipedia has the article in it, else in English."""
    entity = find_artist(ask, name, mbid)
    if entity is None:
        return "", ""
    links = entity.get("sitelinks", {})
    for code in dict.fromkeys((language, "en")):
        title = links.get(f"{code}wiki", {}).get("title", "")
        if not title:
            continue
        answer = ask(f"https://{code}.wikipedia.org/w/api.php", {
            "action": "query", "prop": "extracts", "exintro": "1", "explaintext": "1",
            "redirects": "1", "formatversion": "2", "titles": title,
        })
        pages = answer.get("query", {}).get("pages", [])
        text = shorten(pages[0].get("extract") or "") if pages else ""
        if text:
            page = urllib.parse.quote(title.replace(" ", "_"))
            return text, f"https://{code}.wikipedia.org/wiki/{page}"
    return "", ""


def asker(download: Callable[[str], bytes | None], failed: type[Exception]) -> Ask:
    """Asks over `download`; an answer that makes no sense raises `failed`."""

    def ask(url: str, params: dict[str, str]) -> dict:
        body = download(f"{url}?{urllib.parse.urlencode({**params, 'format': 'json'})}")
        try:
            answer = json.loads(body or b"")
        except ValueError as error:
            raise failed("unexpected answer from Wikipedia") from error
        if not isinstance(answer, dict) or "error" in answer:
            raise failed("unexpected answer from Wikipedia")
        return answer

    return ask
