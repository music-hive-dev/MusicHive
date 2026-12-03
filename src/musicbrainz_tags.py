"""Everything MusicBrainz knows about a song, as tags (Auto-Tag's "Everything else").

A song whose file holds a MusicBrainz album ID gets what is known about that very
edition. Any other song is looked for by artist, album and title, and only an exact
match counts; as it may be on another edition than the one found, it gets only what
belongs to the recording (who wrote, played and produced it, its ISRC and so on).
"""

import re
import threading
from collections import defaultdict
from dataclasses import dataclass, field

from src.musicbrainz import (
    _credit,
    _credit_ids,
    _get,
    plain,
    search_releases,
)

INCLUDES = (
    "recordings artist-credits release-groups labels isrcs media artist-rels "
    "recording-level-rels work-level-rels work-rels"
)
UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
CANDIDATES = 3  # editions looked at for an album without an ID
LENGTH_GAP_MS = 5000  # how far a song's length may be off
# What a person did, and the tag it goes into.
ROLES = {
    "composer": "composer",
    "lyricist": "lyricist",
    "librettist": "lyricist",
    "writer": "writer",
    "arranger": "arranger",
    "instrument arranger": "arranger",
    "vocal arranger": "arranger",
    "orchestrator": "arranger",
    "conductor": "conductor",
    "chorus master": "conductor",
    "producer": "producer",
    "engineer": "engineer",
    "recording": "engineer",
    "audio": "engineer",
    "mix": "mixer",
    "mix-DJ": "djmixer",
    "remixer": "remixer",
    "mastering": "masterer",
}
# How musicians are named, unless the instrument or voice is known.
PERFORMERS = {"instrument": "", "vocal": "vocals", "performer": "", "performing orchestra": "orchestra"}
NOT_INSTRUMENTS = {"additional", "guest", "solo", "minor", "assistant", "associate", "co", "executive"}
# Tags that say the same: none of them is filled in if a song has one.
SAME = (
    {"releasetype", "musicbrainzalbumtype"},
    {"releasestatus", "musicbrainzalbumstatus"},
    {"releasecountry", "musicbrainzalbumreleasecountry"},
    {"originalyear", "origyear"},
    {"mixer", "mix"},
    {"djmixer", "djmix"},
)


@dataclass
class TaggedTrack:
    disc: int
    number: int
    title: str
    artist: str
    length_ms: int
    recording_id: str
    track_id: str
    song: dict[str, str]  # tags of the recording, whichever edition it is on
    edition: dict[str, str]  # tags of this track of this edition


@dataclass
class TaggedRelease:
    artist: str
    title: str
    edition: dict[str, str]  # tags of this edition
    group: dict[str, str]  # tags of the album, whichever edition
    tracks: list[TaggedTrack] = field(default_factory=list)


def _joined(values) -> str:
    """Several values as one tag ("a; b"), each once."""
    cleaned = (str(value).replace(";", ",").strip() for value in values if value)
    return "; ".join(dict.fromkeys(value for value in cleaned if value))


def _without_empty(tags: dict[str, str]) -> dict[str, str]:
    return {name: value for name, value in tags.items() if value}


def _people(relations: list | None) -> dict[str, list[str]]:
    """Who did what, as {tag: names}."""
    found: dict[str, list[str]] = defaultdict(list)
    for relation in relations or []:
        name = (relation.get("artist") or {}).get("name") or ""
        kind = relation.get("type") or ""
        if relation.get("target-type") != "artist" or not name:
            continue
        if kind in ROLES:
            found[ROLES[kind]].append(name)
        elif kind in PERFORMERS:
            parts = [a for a in relation.get("attributes") or [] if a not in NOT_INSTRUMENTS]
            parts = parts or [PERFORMERS[kind]]
            found["performer"].extend(f"{name} ({part})" if part else name for part in parts)
    return found


def _song_tags(recording: dict, credit: list | None) -> dict[str, str]:
    """The tags of a recording and of the work it is a performance of."""
    relations = recording.get("relations") or []
    people = _people(relations)
    works = [
        relation["work"] for relation in relations
        if relation.get("type") == "performance" and relation.get("work")
    ]
    for work in works:
        for tag, names in _people(work.get("relations")).items():
            people[tag].extend(names)
    languages = []
    for work in works:
        languages.extend(work.get("languages") or [work.get("language")])
    return _without_empty({
        **{tag: _joined(names) for tag, names in people.items()},
        "isrc": _joined(recording.get("isrcs") or []),
        "work": _joined(work.get("title") for work in works),
        "musicbrainzworkid": _joined(work.get("id") for work in works),
        "iswc": _joined(code for work in works for code in work.get("iswcs") or []),
        "language": _joined(languages),
        "musicbrainztrackid": recording.get("id") or "",
        "musicbrainzartistid": _credit_ids(credit),
        "artists": _joined((part.get("artist") or {}).get("name") for part in credit or []),
        "artistsort": _sort_credit(credit),
    })


def _sort_credit(credit: list | None) -> str:
    return "".join(
        ((part.get("artist") or {}).get("sort-name") or "") + (part.get("joinphrase") or "")
        for part in credit or []
    ).replace(";", ",").strip()


def parse_release(answer: dict) -> TaggedRelease:
    """What MusicBrainz sent about a release, as tags."""
    group = answer.get("release-group") or {}
    credit = answer.get("artist-credit")
    first = group.get("first-release-date") or ""
    labels = answer.get("label-info") or []
    text = answer.get("text-representation") or {}
    kinds = [group.get("primary-type"), *(group.get("secondary-types") or [])]
    release = TaggedRelease(
        _credit(credit), answer.get("title") or "",
        edition=_without_empty({
            "date": answer.get("date") or "",
            "publisher": _joined(
                name for info in labels
                if (name := ((info or {}).get("label") or {}).get("name"))
                and name.casefold() not in ("[no label]", "no label")
            ),
            "catalognumber": _joined(
                number for info in labels
                if (number := (info or {}).get("catalog-number")) and number.casefold() != "[none]"
            ),
            "barcode": answer.get("barcode") or "",
            "asin": answer.get("asin") or "",
            "script": text.get("script") or "",
            "releasecountry": answer.get("country") or "",
            "releasestatus": (answer.get("status") or "").lower(),
            "musicbrainzalbumid": answer.get("id") or "",
            "albumartist": _credit(credit),
            "disctotal": str(len(answer.get("media") or []) or ""),
            **{tag: _joined(names) for tag, names in _people(answer.get("relations")).items()},
        }),
        group=_without_empty({
            "originaldate": first,
            "originalyear": first[:4],
            "releasetype": _joined(kind.lower() for kind in kinds if kind),
            "musicbrainzreleasegroupid": group.get("id") or "",
            "musicbrainzalbumartistid": _credit_ids(credit),
            "albumartistsort": _sort_credit(credit),
        }),
    )
    for medium in answer.get("media") or []:
        disc = int(medium.get("position") or 1)
        tracks = medium.get("tracks") or []
        for index, track in enumerate(tracks, start=1):
            recording = track.get("recording") or {}
            by = track.get("artist-credit") or recording.get("artist-credit") or credit
            number = int(track.get("position") or index)
            release.tracks.append(TaggedTrack(
                disc, number, track.get("title") or recording.get("title") or "", _credit(by),
                int(track.get("length") or recording.get("length") or 0),
                recording.get("id") or "", track.get("id") or "",
                song=_song_tags(recording, by),
                edition=_without_empty({
                    "media": medium.get("format") or "",
                    "discsubtitle": medium.get("title") or "",
                    "discnumber": str(disc),
                    "tracknumber": str(number),
                    "tracktotal": str(len(tracks)),
                    "musicbrainzreleasetrackid": track.get("id") or "",
                }),
            ))
    return release


def fetch_tagged_release(mbid: str, cancel: threading.Event | None = None) -> TaggedRelease | None:
    """A release by its ID; None if cancelled."""
    answer = _get(f"release/{mbid}", {"inc": INCLUDES}, cancel)
    return parse_release(answer) if answer and answer.get("id") else None


def find_tagged_releases(
    artist: str, album: str, cancel: threading.Event | None = None
) -> list[TaggedRelease]:
    """Official editions of an album with exactly this name by this artist."""
    found = []
    for candidate in search_releases(artist, album, 0, "", cancel) or []:
        if len(found) == CANDIDATES or (cancel is not None and cancel.is_set()):
            break
        if plain(candidate.title) != plain(album) or candidate.status != "Official":
            continue
        release = fetch_tagged_release(candidate.mbid, cancel)
        if release is not None and plain(release.artist) == plain(artist):
            found.append(release)
    return found


def first_id(text: str) -> str:
    """The first MusicBrainz ID of a tag, "" if it holds none."""
    match = UUID.search(text.lower())
    return match[0] if match else ""


def _number(text: str) -> int:
    match = re.match(r"\s*(\d+)", text)
    return int(match[1]) if match else 0


def track_of(release: TaggedRelease, tags: dict[str, str], artist: str, duration_ms: int) -> TaggedTrack | None:
    """The track a song is for sure: by its MusicBrainz IDs, or else by its title,
    artist, number and length together. None if it could be several or none."""
    number, disc = _number(tags.get("tracknumber", "")), _number(tags.get("discnumber", ""))
    track_id = first_id(tags.get("musicbrainzreleasetrackid", ""))
    recording_id = first_id(tags.get("musicbrainztrackid", ""))
    if track_id:
        for track in release.tracks:
            if track.track_id == track_id:
                return track
    if recording_id:
        found = [track for track in release.tracks if track.recording_id == recording_id]
        if len(found) > 1:  # the same recording twice on one release
            found = [t for t in found if t.number == number and t.disc == (disc or 1)]
        if len(found) == 1:
            return found[0]
        return None  # the file names another recording
    title, by = plain(tags.get("title", "")), plain(artist)
    if not title or not by:
        return None
    found = [
        track for track in release.tracks
        if plain(track.title) == title
        and plain(track.artist) == by
        and (not number or track.number == number)
        and (not disc or track.disc == disc)
        and (not duration_ms or not track.length_ms or abs(track.length_ms - duration_ms) <= LENGTH_GAP_MS)
    ]
    return found[0] if len(found) == 1 else None


def missing_tags(found: dict[str, str], tags: dict[str, str]) -> dict[str, str]:
    """Those of the found tags a song does not have yet, under any name."""
    has = {name for name, value in tags.items() if value.strip()}
    for names in SAME:
        if names & has:
            has |= names
    if {"composer", "lyricist"} & has:
        has.add("writer")
    if "originaldate" in has:
        has.add("originalyear")
    return {name: value for name, value in found.items() if name not in has}


def everything(
    release: TaggedRelease, track: TaggedTrack, same_edition: bool
) -> dict[str, str]:
    """All tags for a song that is `track`; those of the edition only if it is known
    to be this one."""
    if not same_edition:
        return {**release.group, **track.song}
    tags = {**release.group, **release.edition, **track.edition}
    # Who worked on the whole album comes after who worked on the song.
    for name, value in track.song.items():
        tags[name] = _joined([*value.split("; "), *tags.get(name, "").split("; ")])
    return tags
