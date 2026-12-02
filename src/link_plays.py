"""Link Plays to Songs (link_plays.ui): imported plays that matched no song, most
often because the song's tags were corrected after it was played, are counted for
the song the user picks. play_history.link_song remembers it for later imports."""

import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialogButtonBox, QListWidgetItem, QWidget

from src import library_db, play_history
from src.i18n import tr
from src.scrobbling_dialog import load_dialog
from src.subsonic import match_key
from src.track_list import TrackListModel, text_key
from src.track_metadata import LATIN_TAGS

SONGS_SHOWN = 300  # library songs listed at once; searching narrows them down
SUGGESTED = 3  # closest matches offered
SUGGEST_FROM = 0.5  # how alike (0 to 1) a song must be to be offered
TITLE_WEIGHT = 0.65  # the rest is the artist's
TITLE_AT_LEAST = 0.5  # how alike the titles must be, whoever the artist


@dataclass(frozen=True)
class Candidate:
    """A library song as the closest matches compare it: its names cleaned like
    subsonic.match_key (no "feat." or "Remastered"), the Localised ones too."""

    row: int
    titles: tuple[str, ...]
    artists: tuple[str, ...]
    text: str  # every name together, for an artist only mentioned ("feat. X")


def _cleaned(artist: str, title: str) -> tuple[str, str]:
    cleaned_artist, _gap, cleaned_title = match_key(artist, title).partition("\x00")
    return cleaned_artist, cleaned_title


def candidate(row: int, title: str, artists: list[str], latin_title: str = "", latin_artists: list[str] = ()) -> Candidate:
    titles = {_cleaned("", name)[1] for name in (title, latin_title) if name}
    names = {_cleaned(name, "")[0] for name in (*artists, *latin_artists) if name}
    text = text_key(" ".join((title, latin_title, *artists, *latin_artists)))
    return Candidate(row, tuple(titles), tuple(names), text)


def _alike(first: str, second: str) -> float:
    if not first or not second:
        return 0.0
    if first == second:
        return 1.0
    matcher = SequenceMatcher(None, first, second, autojunk=False)
    return matcher.ratio() if matcher.quick_ratio() > 0.3 else 0.0


def title_forms(title: str) -> set[str]:
    """A play's title cleaned, and each part of "Original - Translation" or
    "Original / Translation", as either may be the song's title."""
    return {_cleaned("", title)[1], *(
        _cleaned("", part)[1] for part in re.split(r"\s+[-–/]\s+|\s*/\s*", title) if part.strip()
    )}


def title_likeness(forms: set[str], song_titles: tuple[str, ...]) -> float:
    """How alike (0 to 1) a play's title (its title_forms) is to a song's titles."""
    return max((_alike(mine, name) for mine in forms for name in song_titles), default=0.0)


def closest_songs(artist: str, title: str, candidates: list[Candidate], count: int = SUGGESTED) -> list[tuple[float, int]]:
    """The library rows most like a play's artist and title, best first: [(how
    alike, from 0 to 1, row)], only those alike enough."""
    play_artist = _cleaned(artist, title)[0]
    titles = title_forms(title)
    mentioned = text_key(artist)
    scored = []
    for song in candidates:
        title_score = title_likeness(titles, song.titles)
        if title_score < TITLE_AT_LEAST:
            continue  # the title is what tells songs apart: the same artist alone is no match
        artist_score = max((_alike(play_artist, name) for name in song.artists), default=0.0)
        if mentioned and mentioned in song.text:
            artist_score = max(artist_score, 0.9)  # named in the title ("feat. X") or the Localised artist
        score = TITLE_WEIGHT * title_score + (1 - TITLE_WEIGHT) * artist_score
        if score >= SUGGEST_FROM:
            scored.append((score, song.row))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return scored[:count]


class LinkPlaysDialog:
    def __init__(
        self,
        ui_path: Path,
        parent: QWidget,
        model: TrackListModel,
        db_path: Callable[[], Path | None],
        rel_path_of: Callable[[int], str],
        search_index: Callable[[], list[str]],
        on_linked: Callable[[Path, dict[str, tuple[int, float]]], None],
    ) -> None:
        """`db_path()` is the open library's database; `rel_path_of(row)` a library
        row's relative path; `search_index()` each row's searchable text, as the Songs
        tab searches it (every tag, the Localised names too); `on_linked(database,
        songs)` is told which songs have new play counts ({relative path: (count, last played)})."""
        self.model = model
        self.db_path = db_path
        self.rel_path_of = rel_path_of
        self.search_index = search_index
        self.on_linked = on_linked
        self.unmatched: list[play_history.UnmatchedSong] = []
        self._candidates: list[Candidate] | None = None  # made when first needed
        self._suggested: list[int] = []  # the library rows the suggestion buttons link to
        d = self.dialog = load_dialog(ui_path, parent)
        self._suggestion_buttons = [d.linkSuggestion1, d.linkSuggestion2, d.linkSuggestion3]
        for index, button in enumerate(self._suggestion_buttons):
            button.clicked.connect(lambda _checked=False, i=index: self._link_to(self._suggested[i]))
        d.linkPlaysList.itemSelectionChanged.connect(self._suggest)
        d.linkPlaysFilter.textChanged.connect(self._fill_plays)
        d.linkSongSearch.textChanged.connect(self._fill_songs)
        d.linkPlaysList.itemSelectionChanged.connect(self._update_button)
        d.linkSongList.itemSelectionChanged.connect(self._update_button)
        d.linkSongList.itemDoubleClicked.connect(lambda _item: self._link())
        d.linkButton.clicked.connect(self._link)
        d.linkButtonBox.button(QDialogButtonBox.StandardButton.Close).clicked.connect(d.close)

    def open_dialog(self, artist: str = "", title: str = "") -> None:
        """Show the dialog; with `artist` and `title`, those plays are chosen and the
        library is searched for the title. With only `artist`, their plays are listed."""
        d = self.dialog
        self._read()
        self._candidates = None  # the library may have changed since
        d.linkStatus.clear()
        d.linkPlaysFilter.blockSignals(True)
        d.linkPlaysFilter.setText(artist if artist and not title else "")
        d.linkPlaysFilter.blockSignals(False)
        self._fill_plays()
        if title:
            for index in range(d.linkPlaysList.count()):
                song = d.linkPlaysList.item(index).data(Qt.ItemDataRole.UserRole)
                if song.title == title and song.artist == artist:
                    d.linkPlaysList.setCurrentRow(index)
                    d.linkPlaysList.scrollToItem(d.linkPlaysList.item(index))
                    break
            d.linkSongSearch.setText(title)
        else:
            self._fill_songs()
        d.show()
        d.raise_()
        d.activateWindow()

    def _read(self) -> None:
        db_path = self.db_path()
        try:
            self.unmatched = play_history.unmatched_songs(db_path) if db_path is not None else []
        except sqlite3.Error as error:
            self.unmatched = []
            self.dialog.linkStatus.setText(str(error))

    def _fill_plays(self) -> None:
        d = self.dialog
        words = text_key(d.linkPlaysFilter.text()).split()
        d.linkPlaysList.clear()
        for song in self.unmatched:
            haystack = text_key(f"{song.title} {song.artist}")
            if all(word in haystack for word in words):
                item = QListWidgetItem(
                    tr("{title} – {artist} ({plays})").format(
                        title=song.title, artist=song.artist, plays=tr("%n play(s)", "", song.plays),
                    )
                )
                item.setData(Qt.ItemDataRole.UserRole, song)
                d.linkPlaysList.addItem(item)
        if not self.unmatched:
            d.linkStatus.setText(tr("Every imported play belongs to a song in this library."))
        self._update_button()
        self._suggest()

    def _fill_songs(self) -> None:
        d = self.dialog
        words = text_key(d.linkSongSearch.text()).split()
        d.linkSongList.clear()
        shown = 0
        index = self.search_index() if words else []
        for row in range(self.model.rowCount()):
            info = self.model.info(row)
            if info is None:
                continue
            if words and not (row < len(index) and all(word in index[row] for word in words)):
                continue
            item = QListWidgetItem(f"{info.title} – {info.subtitle}" if info.subtitle else info.title)
            item.setData(Qt.ItemDataRole.UserRole, row)
            d.linkSongList.addItem(item)
            shown += 1
            if shown >= SONGS_SHOWN:
                break
        if shown == 1:
            d.linkSongList.setCurrentRow(0)  # the only one: Link is all that is left to do
        self._update_button()

    def _build_candidates(self) -> list[Candidate]:
        db_path = self.db_path()
        names = [LATIN_TAGS["title"], LATIN_TAGS["artist"], LATIN_TAGS["albumartist"]]
        try:
            latin = library_db.load_tag_values(db_path, names) if db_path is not None else {}
        except sqlite3.Error:
            latin = {}
        candidates = []
        for row in range(self.model.rowCount()):
            info = self.model.info(row)
            if info is None:
                continue
            own = latin.get(self.rel_path_of(row), {})
            candidates.append(candidate(
                row,
                info.title,
                [info.artist, info.album_artist],
                own.get(LATIN_TAGS["title"], ""),
                [own.get(LATIN_TAGS["artist"], ""), own.get(LATIN_TAGS["albumartist"], "")],
            ))
        return candidates

    def _suggest(self) -> None:
        """Offer the songs most like the first chosen plays."""
        d = self.dialog
        chosen = d.linkPlaysList.selectedItems()
        self._suggested = []
        if chosen:
            if self._candidates is None:
                self._candidates = self._build_candidates()
            song = chosen[0].data(Qt.ItemDataRole.UserRole)
            self._suggested = [row for _score, row in closest_songs(song.artist, song.title, self._candidates)]
        for index, button in enumerate(self._suggestion_buttons):
            info = self.model.info(self._suggested[index]) if index < len(self._suggested) else None
            button.setVisible(info is not None)
            if info is not None:
                button.setText(f"{info.title} – {info.subtitle}" if info.subtitle else info.title)
        d.linkSuggestionsNone.setVisible(not self._suggested)
        d.linkSuggestionsNone.setText(
            tr("No song in the library is much like these plays; search for it above.")
            if chosen else tr("Choose plays on the left to see the songs most like them.")
        )

    def _update_button(self) -> None:
        d = self.dialog
        d.linkButton.setEnabled(bool(d.linkPlaysList.selectedItems()) and bool(d.linkSongList.selectedItems()))

    def _link(self) -> None:
        chosen = self.dialog.linkSongList.selectedItems()
        if chosen:
            self._link_to(chosen[0].data(Qt.ItemDataRole.UserRole))

    def _link_to(self, row: int) -> None:
        """Count the chosen plays for the song in library row `row`."""
        d = self.dialog
        db_path = self.db_path()
        chosen = d.linkPlaysList.selectedItems()
        plays = [item.data(Qt.ItemDataRole.UserRole) for item in chosen]
        if db_path is None or not plays:
            return
        position = min(d.linkPlaysList.row(item) for item in chosen)
        info = self.model.info(row)
        rel_path = self.rel_path_of(row)
        changed: dict[str, tuple[int, float]] = {}
        try:
            for song in plays:
                changed.update(play_history.link_song(db_path, song.artist, song.title, rel_path).songs)
        except sqlite3.Error as error:
            d.linkStatus.setText(tr("Cannot link the plays: {error}").format(error=error))
            return
        count = sum(song.plays for song in plays)
        d.linkStatus.setText(tr("%n play(s) now count for “{title}”.", "", count).format(
            title=info.title if info is not None else rel_path,
        ))
        self._read()
        self._fill_plays()
        self._choose_next(position)
        self.on_linked(db_path, changed)

    def _choose_next(self, position: int) -> None:
        """After linking: the plays that took the linked ones' place are chosen, and
        the library is searched for their title (if that finds anything)."""
        d = self.dialog
        if d.linkPlaysList.count() == 0:
            self._suggest()
            return
        position = min(position, d.linkPlaysList.count() - 1)
        d.linkPlaysList.setCurrentRow(position)
        d.linkPlaysList.scrollToItem(d.linkPlaysList.item(position))
        song = d.linkPlaysList.item(position).data(Qt.ItemDataRole.UserRole)
        d.linkSongSearch.setText(song.title)
        if d.linkSongList.count() == 0:
            d.linkSongSearch.clear()  # nothing by that title: the suggestions are the help
