"""Auto-Tag (Tools menu): looking up tags for many songs at once.

What is looked up is ticked in one window: genres, mood, BPM and key, year,
publisher, names in Latin letters, everything else MusicBrainz knows, and lyrics. Apart from genres (which can be
added to or replace a song's own) and lyrics (which have their own options),
only tags a song does not have yet are filled in. Nothing is written here: the
results go back to the main window, which saves them, with the date of the check
(CHECKED_TAG) in every song looked up. Songs that have one can be skipped.
"""

import threading
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRunnable
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QWidget

from src.artist_info import LookupFailed
from src.discogs import find_label as find_discogs_label
from src.getsongbpm import Tempo, find_tempo
from src.i18n import tr
from src.scrobbling_dialog import load_dialog
from src.musicbrainz import (
    MusicBrainzError,
    UnknownRelease,
    find_label,
    find_latin_names,
    find_year,
    is_latin,
    plain,
)
from src.musicbrainz_tags import (
    everything,
    fetch_tagged_release,
    find_tagged_releases,
    first_id,
    missing_tags,
    track_of,
)
from src.online_search import (
    LYRICS_PREFERENCE_KEY,
    LYRICS_SAVE_KEY,
    LYRICS_SKIP_KEY,
    LYRICS_UPGRADE_KEY,
    MAX_GENRES,
    PREFER_TIMED,
    SAVE_TO_LRC,
    OnlineKeys,
    find_genres,
)
from src.theaudiodb import find_mood
from src.web_api import WebApiError

# Album artists of compilations: their songs' genres and moods are looked up one by one.
VARIOUS_ARTISTS = {"variousartists", "various", "va", "verschiedenekunstler", "diverse"}

# Remembered answers of the window.
GENRES_KEY = "autoTag/genres"
GENRE_COUNT_KEY = "autoTag/genreCount"  # the index of autoTagGenreCount
MODE_KEY = "genres/autoTagMode"
TEMPO_KEY = "genres/autoTagTempo"
MOOD_KEY = "genres/autoTagMood"
YEAR_KEY = "autoTag/year"
PUBLISHER_KEY = "autoTag/publisher"
LATIN_KEY = "autoTag/latin"
EVERYTHING_KEY = "autoTag/everything"
LYRICS_KEY = "autoTag/lyrics"
SKIP_CHECKED_KEY = "autoTag/skipChecked"
CHECKED_TAG = "musichivechecked"  # in the files: the day Auto-Tag last looked the song up
ADD, REPLACE = 0, 1  # the entries of autoTagMode, in order

# A Localised tag for each name, and the tag holding that name.
LATIN_FOR = {"artist": "artistlatin", "albumartist": "albumartistlatin",
             "album": "albumlatin", "title": "titlelatin"}


@dataclass
class AutoTagSong:
    path: Path
    artist: str
    title: str
    album: str
    also: tuple[str, str, str] | None = None  # the same names written another way: (artist, title, album)
    album_artist: str = ""
    duration_ms: int = 0


@dataclass
class LyricsOptions:
    preference: int  # PREFER_TIMED and so on
    save_to: int  # SAVE_TO_LRC or SAVE_EMBEDDED
    skip_existing: bool
    upgrade_plain: bool


@dataclass
class AutoTagOptions:
    genres: bool = False
    genre_limit: int | None = 3  # None: all that are found
    replace_genres: bool = False  # rather than adding them to the song's own
    mood: bool = False
    tempo: bool = False  # BPM and key
    year: bool = False
    publisher: bool = False
    latin: bool = False
    everything: bool = False  # all else MusicBrainz knows
    lyrics: LyricsOptions | None = None
    skip_checked: bool = True  # leave out songs with a CHECKED_TAG

    @property
    def tags(self) -> bool:
        """Whether anything but lyrics is looked up."""
        return (
            self.genres or self.mood or self.tempo or self.year or self.publisher or self.latin
            or self.everything
        )


def ask_auto_tag(
    ui_path: Path, parent: QWidget, song_count: int, settings, can_find_tempo: bool,
    checked_count: int | None = None,
) -> AutoTagOptions | None:
    """Ask what to look up for the selected songs; None if cancelled. The answers
    are remembered for next time. `checked_count` is how many of them were checked
    before (None: not known yet, as before an import)."""
    d = load_dialog(ui_path, parent)
    d.autoTagCountLabel.setText(
        tr("Tick what to look up for %n selected song(s).", "", song_count)
    )
    d.autoTagSkipChecked.setChecked(settings.value(SKIP_CHECKED_KEY, True, type=bool))
    d.autoTagCheckedLabel.setVisible(bool(checked_count))
    d.autoTagCheckedLabel.setText(tr("%n of them checked before", "", checked_count or 0))
    d.autoTagForce.setVisible(bool(checked_count))
    forced = False

    def force() -> None:
        nonlocal forced
        forced = True
        d.accept()

    d.autoTagForce.clicked.connect(lambda _checked=False: force())
    boxes = {
        GENRES_KEY: (d.autoTagGenres, True),
        MOOD_KEY: (d.autoTagMood, False),
        TEMPO_KEY: (d.autoTagTempo, False),
        YEAR_KEY: (d.autoTagYear, False),
        PUBLISHER_KEY: (d.autoTagPublisher, False),
        LATIN_KEY: (d.autoTagLatin, False),
        EVERYTHING_KEY: (d.autoTagEverything, False),
        LYRICS_KEY: (d.autoTagLyrics, False),
    }
    for key, (box, default) in boxes.items():
        box.setChecked(settings.value(key, default, type=bool))
    d.autoTagTempo.setEnabled(can_find_tempo)
    if not can_find_tempo:
        d.autoTagTempo.setChecked(False)
    d.autoTagGenreCount.setCurrentIndex(settings.value(GENRE_COUNT_KEY, 2, type=int))
    d.autoTagMode.setCurrentIndex(settings.value(MODE_KEY, ADD, type=int))
    d.autoTagLyricsPreference.setCurrentIndex(settings.value(LYRICS_PREFERENCE_KEY, PREFER_TIMED, type=int))
    d.autoTagLyricsSaveTo.setCurrentIndex(settings.value(LYRICS_SAVE_KEY, SAVE_TO_LRC, type=int))
    d.autoTagLyricsSkipExisting.setChecked(settings.value(LYRICS_SKIP_KEY, True, type=bool))
    d.autoTagLyricsUpgrade.setChecked(settings.value(LYRICS_UPGRADE_KEY, True, type=bool))
    # Upgrading only means something while songs with lyrics are otherwise left alone.
    d.autoTagLyricsUpgrade.setEnabled(d.autoTagLyricsSkipExisting.isChecked())
    d.autoTagLyricsSkipExisting.toggled.connect(d.autoTagLyricsUpgrade.setEnabled)

    ok = d.autoTagButtonBox.button(QDialogButtonBox.StandardButton.Ok)

    def update_ok() -> None:  # nothing ticked: nothing to do
        ticked = any(box.isChecked() for box, _default in boxes.values())
        ok.setEnabled(ticked and not (checked_count == song_count and d.autoTagSkipChecked.isChecked()))
        d.autoTagForce.setEnabled(ticked)

    for box in (d.autoTagSkipChecked, *(box for box, _default in boxes.values())):
        box.toggled.connect(lambda _on: update_ok())
    update_ok()
    d.autoTagButtonBox.accepted.connect(d.accept)
    d.autoTagButtonBox.rejected.connect(d.reject)
    accepted = d.exec() == QDialog.DialogCode.Accepted
    if not accepted:
        d.deleteLater()
        return None
    for key, (box, _default) in boxes.items():
        if box.isEnabled():
            settings.setValue(key, box.isChecked())
    settings.setValue(SKIP_CHECKED_KEY, d.autoTagSkipChecked.isChecked())
    settings.setValue(GENRE_COUNT_KEY, d.autoTagGenreCount.currentIndex())
    settings.setValue(MODE_KEY, d.autoTagMode.currentIndex())
    lyrics = None
    if d.autoTagLyrics.isChecked():
        lyrics = LyricsOptions(
            d.autoTagLyricsPreference.currentIndex(),
            d.autoTagLyricsSaveTo.currentIndex(),
            d.autoTagLyricsSkipExisting.isChecked(),
            d.autoTagLyricsUpgrade.isChecked(),
        )
        settings.setValue(LYRICS_PREFERENCE_KEY, lyrics.preference)
        settings.setValue(LYRICS_SAVE_KEY, lyrics.save_to)
        settings.setValue(LYRICS_SKIP_KEY, lyrics.skip_existing)
        settings.setValue(LYRICS_UPGRADE_KEY, lyrics.upgrade_plain)
    count = d.autoTagGenreCount
    options = AutoTagOptions(
        genres=d.autoTagGenres.isChecked(),
        genre_limit=None if count.currentIndex() == count.count() - 1 else count.currentIndex() + 1,
        replace_genres=d.autoTagMode.currentIndex() == REPLACE,
        mood=d.autoTagMood.isChecked(),
        tempo=d.autoTagTempo.isEnabled() and d.autoTagTempo.isChecked(),
        year=d.autoTagYear.isChecked(),
        publisher=d.autoTagPublisher.isChecked(),
        latin=d.autoTagLatin.isChecked(),
        everything=d.autoTagEverything.isChecked(),
        lyrics=lyrics,
        skip_checked=d.autoTagSkipChecked.isChecked() and not forced,
    )
    d.deleteLater()
    return options


def remembered_options(settings, can_find_tempo: bool) -> AutoTagOptions:
    """What Auto-Tag was last asked to look up, without asking again (used after
    importing songs)."""
    def ticked(key: str, default: bool = False) -> bool:
        return settings.value(key, default, type=bool)

    index = settings.value(GENRE_COUNT_KEY, 2, type=int)
    lyrics = None
    if ticked(LYRICS_KEY):
        lyrics = LyricsOptions(
            settings.value(LYRICS_PREFERENCE_KEY, PREFER_TIMED, type=int),
            settings.value(LYRICS_SAVE_KEY, SAVE_TO_LRC, type=int),
            ticked(LYRICS_SKIP_KEY, True),
            ticked(LYRICS_UPGRADE_KEY, True),
        )
    return AutoTagOptions(
        genres=ticked(GENRES_KEY, True),
        genre_limit=None if index >= 5 else index + 1,  # the last entry is "All"
        replace_genres=settings.value(MODE_KEY, ADD, type=int) == REPLACE,
        mood=ticked(MOOD_KEY),
        tempo=can_find_tempo and ticked(TEMPO_KEY),
        year=ticked(YEAR_KEY),
        publisher=ticked(PUBLISHER_KEY),
        latin=ticked(LATIN_KEY),
        everything=ticked(EVERYTHING_KEY),
        lyrics=lyrics,
        skip_checked=ticked(SKIP_CHECKED_KEY, True),
    )


class AutoTagTask(QRunnable):
    """Looks up the tags `options` asks for. Reports through `signals`:
    auto_tag_progress(done, total), then auto_tag_finished(results, songs without
    genres found, problems, stopped, checked), where results are (path, genres ([] if none
    were found or asked for), {tag: value} for the other tags), and checked
    is the paths of the songs for which every lookup was answered.

    The songs of one album share its genres, year and publisher, so each album is
    looked up once; songs without an album, and those of compilations, have their
    genres looked up one by one. A song's mood is its own, or else its album's."""

    def __init__(
        self,
        keys: OnlineKeys,
        songs: list[AutoTagSong],
        options: AutoTagOptions,
        cancel: threading.Event,
        signals,
    ) -> None:
        super().__init__()
        self._keys = keys
        self._songs = songs
        self._options = options
        self._cancel = cancel
        self._signals = signals
        self._found: dict[tuple, object] = {}  # what was looked up already, by what

    def _once(self, key: tuple, lookup):
        """`lookup()`, or what it gave before for the same `key`. A cancelled
        lookup is not kept."""
        if key not in self._found:
            value = lookup()
            if self._cancel.is_set():
                return None
            self._found[key] = value
        return self._found[key]

    @staticmethod
    def _owner(song: AutoTagSong) -> str:
        return song.album_artist or song.artist

    def _by_album(self, song: AutoTagSong) -> bool:
        owner = self._owner(song)
        return bool(song.album and owner and plain(owner) not in VARIOUS_ARTISTS)

    # ----- each kind of tag -----

    def _genres(self, song: AutoTagSong) -> list[str]:
        limit = self._options.genre_limit
        owner = self._owner(song)
        if self._by_album(song):
            key: tuple = ("genres", plain(owner), plain(song.album))
            asks = [(owner, "", song.album)]
        else:
            key = ("genres", plain(song.artist), plain(song.title), plain(song.album))
            asks = [(song.artist, song.title, song.album)]
        if song.also and song.also[0]:
            artist, title, album = song.also
            asks.append((artist, "", album or song.album) if self._by_album(song) else (artist, title, album))

        def lookup() -> list[str]:
            for artist, title, album in asks:
                if artist and not self._cancel.is_set():
                    genres = find_genres(self._keys, artist, title, album, limit or MAX_GENRES, self._cancel)
                    if genres:
                        return genres[:limit] if limit else genres
            return []

        return self._once(key, lookup) or []

    def _tempo(self, song: AutoTagSong, tags: dict[str, str]) -> dict[str, str]:
        if tags.get("bpm", "").strip() and tags.get("initialkey", "").strip():
            return {}
        tempo: Tempo | None = None
        if song.artist and song.title:
            tempo = find_tempo(self._keys.getsongbpm, song.artist, song.title, self._cancel)
        if tempo is None and song.also and song.also[0] and song.also[1]:
            tempo = find_tempo(self._keys.getsongbpm, song.also[0], song.also[1], self._cancel)
        found = {}
        if tempo and tempo.bpm and not tags.get("bpm", "").strip():
            found["bpm"] = tempo.bpm
        if tempo and tempo.key and not tags.get("initialkey", "").strip():
            found["initialkey"] = tempo.key
        return found

    def _mood(self, song: AutoTagSong, tags: dict[str, str]) -> dict[str, str]:
        if tags.get("mood", "").strip() or not song.artist:
            return {}
        key = self._keys.theaudiodb
        mood = find_mood(key, song.artist, song.title, "", self._cancel) if song.title else ""
        if not mood and self._by_album(song):
            owner = self._owner(song)
            mood = self._once(
                ("mood", plain(owner), plain(song.album)),
                lambda: find_mood(key, owner, "", song.album, self._cancel),
            ) or ""
        return {"mood": mood} if mood else {}

    def _year(self, song: AutoTagSong, tags: dict[str, str]) -> dict[str, str]:
        owner = self._owner(song)
        if tags.get("date", "").strip() or not song.album or not owner:
            return {}
        year = self._once(
            ("year", plain(owner), plain(song.album)),
            lambda: find_year(owner, song.album, self._cancel),
        )
        return {"date": year} if year else {}

    def _publisher(self, song: AutoTagSong, tags: dict[str, str]) -> dict[str, str]:
        owner = self._owner(song)
        if tags.get("publisher", "").strip() or not song.album or not owner:
            return {}

        def lookup() -> str:
            label = find_label(owner, song.album, self._cancel)
            if not label and self._keys.discogs and not self._cancel.is_set():
                label = find_discogs_label(self._keys.discogs, owner, song.album, self._cancel)
            return label

        label = self._once(("publisher", plain(owner), plain(song.album)), lookup)
        return {"publisher": label} if label else {}

    def _latin(self, song: AutoTagSong, tags: dict[str, str]) -> dict[str, str]:
        """Names in Latin letters for the names written in other scripts, where the
        song's Localised tags are empty."""
        names = {"artist": tags.get("artist", "") or song.artist,
                 "albumartist": tags.get("albumartist", "") or song.album_artist,
                 "album": tags.get("album", "") or song.album,
                 "title": tags.get("title", "") or song.title}
        wanted = {
            name: value.strip() for name, value in names.items()
            if value.strip() and not is_latin(value) and not tags.get(LATIN_FOR[name], "").strip()
        }
        if not wanted:
            return {}
        found: dict[str, str] = {}
        artist = names["artist"].strip()
        for name in ("artist", "albumartist"):
            if name in wanted:
                value = wanted[name]
                latin = self._once(
                    ("latin artist", value),
                    lambda value=value: find_latin_names(value, "", "", self._cancel).get("artist", ""),
                )
                if latin:
                    found[LATIN_FOR[name]] = latin
        if "album" in wanted:
            owner = names["albumartist"].strip() or artist
            latin = self._once(
                ("latin album", plain(owner), wanted["album"]),
                lambda: find_latin_names(owner, wanted["album"], "", self._cancel, want_artist=False).get("album", ""),
            )
            if latin:
                found["albumlatin"] = latin
        if "title" in wanted and not self._cancel.is_set():
            latin = find_latin_names(artist, "", wanted["title"], self._cancel, want_artist=False).get("title", "")
            if latin:
                found["titlelatin"] = latin
        return found

    def _everything(self, song: AutoTagSong, tags: dict[str, str]) -> dict[str, str]:
        """All else MusicBrainz knows (see musicbrainz_tags.py)."""
        tags = {**tags, "title": tags.get("title", "") or song.title}
        mbid = first_id(tags.get("musicbrainzalbumid", ""))
        if mbid:
            def by_id():
                try:
                    return fetch_tagged_release(mbid, self._cancel) or False
                except UnknownRelease:  # deleted there since
                    return False

            release = self._once(("release", mbid), by_id)
            track = track_of(release, tags, song.artist, song.duration_ms) if release else None
            if track is not None:
                return missing_tags(everything(release, track, True), tags)
            if release:
                return {}  # the album is known, but not which of its songs this is
        owner = self._owner(song)
        if not song.album or not owner or self._cancel.is_set():
            return {}
        releases = self._once(
            ("releases", plain(owner), plain(song.album)),
            lambda: find_tagged_releases(owner, song.album, self._cancel),
        )
        for release in releases or []:
            track = track_of(release, tags, song.artist, song.duration_ms)
            if track is not None:
                return missing_tags(everything(release, track, False), tags)
        return {}

    # ----- the songs -----

    def run(self) -> None:
        from src.track_metadata import read_editable_file

        options = self._options
        # Which of the other kinds of tags are still asked for: one that fails
        # (a refused key, a service that cannot be reached) is left out from then on.
        others = {
            name: lookup for name, wanted, lookup in (
                ("tempo", options.tempo, self._tempo),
                ("mood", options.mood, self._mood),
                ("year", options.year, self._year),
                ("publisher", options.publisher, self._publisher),
                ("latin", options.latin, self._latin),
                ("everything", options.everything, self._everything),  # last: fills what is left
            ) if wanted
        }
        genres_wanted = options.genres
        results: list[tuple[Path, list[str], dict[str, str]]] = []
        not_found = 0
        problems: list[str] = []
        checked: list[Path] = []
        for done, song in enumerate(self._songs, start=1):
            if self._cancel.is_set():
                break
            genres: list[str] = []
            readable = True
            if genres_wanted:
                try:
                    genres = self._genres(song)
                except (LookupFailed, MusicBrainzError, WebApiError) as problem:
                    problems.append(str(problem))
                    genres_wanted = False
                except Exception as problem:  # never let a thread die silently
                    problems.append(str(problem))
                    genres_wanted = False
                if genres_wanted and not genres and not self._cancel.is_set():
                    not_found += 1
            extra: dict[str, str] = {}
            if others and not self._cancel.is_set():
                try:
                    tags = read_editable_file(song.path).tags
                except Exception:  # an unreadable file is left alone
                    tags, readable = None, False
                for name, lookup in list(others.items()) if tags is not None else []:
                    if self._cancel.is_set():
                        break
                    try:
                        for tag, value in lookup(song, tags).items():
                            extra.setdefault(tag, value)
                    except (MusicBrainzError, WebApiError) as problem:
                        problems.append(str(problem))
                        del others[name]
                    except Exception as problem:  # never let a thread die silently
                        problems.append(str(problem))
                        del others[name]
            if not problems and readable and not self._cancel.is_set():
                checked.append(song.path)
            if genres or extra:
                results.append((song.path, genres, extra))
            self._signals.auto_tag_progress.emit(done, len(self._songs))
        self._signals.auto_tag_finished.emit(
            results, not_found, "\n".join(dict.fromkeys(problems)), self._cancel.is_set(), checked
        )
