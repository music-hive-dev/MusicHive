"""Telling artists with the same name apart, such as the two bands called Heavenly.

A name counts as several artists once its songs hold different MusicBrainz artist
IDs. Those songs are marked with their artist's ID (TrackInfo.artist_id and
album_artist_id), and with a genre that tells the artists apart in lists. All other
songs stay unmarked, and so does everything that goes by the name.

An artist's identity is its name, or for a marked one the name, a line break and
the ID; library_groups uses it (with the name's case ignored) as a group's key.
"""

from collections import Counter
from collections.abc import Callable, Sequence

from src.library_groups import split_genres
from src.track_metadata import TrackInfo
from src.wikipedia import MUSICBRAINZ_ID

# The field that names an artist -> the tag with that artist's ID.
ID_TAGS = {"artist": "musicbrainzartistid", "album_artist": "musicbrainzalbumartistid"}


def identity(name: str, artist_id: str) -> str:
    return f"{name}\n{artist_id}" if artist_id else name


def split_identity(text: str) -> tuple[str, str]:
    """(name, ID) of an identity; the ID is "" for an ordinary artist."""
    name, _, artist_id = text.partition("\n")
    return name, artist_id


def artist_ids(
    infos: Sequence[TrackInfo], tags_of: Callable[[int], dict[str, str]]
) -> dict[str, dict[str, str]]:
    """The IDs each name has (the name's case ignored), each with the ID to use for
    it. Songs by several artists hold several IDs in one tag and don't count.

    A song with the same name as artist and album artist but another ID for each
    (Nena the singer and Nena the band, say) joins the two: that is no namesake.
    """
    counts: dict[str, Counter] = {}
    joined: dict[str, list[tuple[str, str]]] = {}
    for row, info in enumerate(infos):
        tags = tags_of(row)
        own = []
        for field, tag in ID_TAGS.items():
            name, mbid = getattr(info, field).casefold(), tags.get(tag, "").strip().lower()
            if name and MUSICBRAINZ_ID.fullmatch(mbid):
                counts.setdefault(name, Counter())[mbid] += 1
                own.append((name, mbid))
        if len(own) == 2 and own[0][0] == own[1][0] and own[0][1] != own[1][1]:
            joined.setdefault(own[0][0], []).append((own[0][1], own[1][1]))

    found: dict[str, dict[str, str]] = {}
    for name, used in counts.items():
        together = {mbid: {mbid} for mbid in used}
        for first, second in joined.get(name, []):
            both = together[first] | together[second]
            for mbid in both:
                together[mbid] = both
        found[name] = {
            mbid: max(group, key=lambda i: (used[i], i)) for mbid, group in together.items()
        }
    return found


def _notes(genres: dict[str, Counter]) -> dict[str, str]:
    """For each ID the commonest genre the others of that name don't have."""
    notes = {}
    for mbid, own in genres.items():
        others = {genre for other, counts in genres.items() if other != mbid for genre in counts}
        ranked = [genre for genre, _count in own.most_common()]
        notes[mbid] = next((g for g in ranked if g not in others), ranked[0] if ranked else "")
    return notes


def mark(infos: Sequence[TrackInfo], tags_of: Callable[[int], dict[str, str]]) -> dict[str, set[str]]:
    """Mark the songs of artists that share their name. Returns each name's IDs, one
    for every artist of that name."""
    ids = artist_ids(infos, tags_of)
    artists = {name: set(found.values()) for name, found in ids.items()}
    shared = {name for name, found in artists.items() if len(found) > 1}
    genres: dict[str, dict[str, Counter]] = {name: {mbid: Counter() for mbid in artists[name]} for name in shared}
    for row, info in enumerate(infos):
        tags = tags_of(row)
        for field, tag in ID_TAGS.items():
            name, mbid = getattr(info, field).casefold(), tags.get(tag, "").strip().lower()
            own = ids[name].get(mbid, "") if name in shared else ""
            setattr(info, f"{field}_id", own)
            setattr(info, f"{field}_note", "")
            if own:
                genres[name][own].update(split_genres(info.genre))
    notes = {name: _notes(found) for name, found in genres.items()}
    for info in infos:
        for field in ID_TAGS:
            own = getattr(info, f"{field}_id")
            if own:
                setattr(info, f"{field}_note", notes[getattr(info, field).casefold()].get(own, ""))
    return artists
