"""The tag editor window (tag_edit.ui), for one song or several at once.

With several songs, a field whose songs disagree starts empty and is only
written if the user types in it, so nothing changes by accident.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QSettings, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QIcon, QImage, QPalette, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QMessageBox,
    QTableWidgetItem,
    QTextEdit,
    QWidget,
)

from src.i18n import QT_TR_NOOP, tr
from src.getsongbpm import Tempo
from src.scrobbling_dialog import load_dialog
from src.library_groups import add_genres
from src.lyrics import is_sung_line, is_timed, line_time, shift_lyrics, untimed_lines
from src.online_search import (
    LYRICS_PREFERENCE_KEY,
    ONLY_TIMED,
    PREFER_TIMED,
    OnlineSearch,
    compare_covers,
    compare_genres,
    HAS_LYRICS_TAG,
    is_instrumental,
    pick_lyrics,
)
from src.playlist_dialog import chosen_preset, fill_preset_combo
from src.playlist_models import ClickFilter, make_square_icon
from src.song_settings import SoundPresets
from src.star_rating import StarRating
from src.tag_writer import TagJob
from src.track_metadata import (
    PROTECTED_TAGS,
    EditableFile,
    LATIN_TAGS,
    TagChanges,
    clean_tag_name,
    read_editable_file,
    read_track_info,
)

# Each has a widget called tagField_<name> in tag_edit.ui.
FIELD_NAMES = (
    "title", "artist", "albumartist", "album", "date",
    "tracknumber", "tracktotal", "discnumber", "disctotal",
    "publisher", "composer", "conductor", "genre", "comment",
    "originalartist", "originalalbum", "originaldate", "keywords", "occasion", "mood",
    "language", "grouping", "subtitle", "bpm", "initialkey",
    "lyricist", "remixer", "copyright", "encodedby", "isrc",
    "titlelatin", "artistlatin", "albumartistlatin", "albumlatin",  # the Localised tab
)
MULTIPLE_VALUES = QT_TR_NOOP("(multiple values)")
LRC_SOURCE, EMBEDDED_SOURCE = 0, 1  # the entries of tagEditLyricsSource, in order
IMAGE_PREVIEW_SIDE = 320


SYNC_BACK_MS = 3000  # how far Back goes before the line it takes back


@dataclass
class LyricsSyncLink:
    """How Tap to Sync uses the main window's player, for the song being edited."""

    play: Callable[[Path], None]  # play the song from its start
    position: Callable[[Path], int | None]  # where the song is, in ms; None if it isn't playing
    seek: Callable[[Path, int], None]  # go to this point in the song, if it is playing


def _shared(values: list) -> tuple[bool, object]:
    """Whether all values are equal, and that value."""
    return all(value == values[0] for value in values), values[0]


class TagEditorDialog:
    """Connects the widgets of tag_edit.ui. Nothing is written here: run() returns
    what should change, and the caller has it written."""

    def __init__(
        self,
        ui_path: Path,
        parent: QWidget,
        paths: list[Path],
        files: list[EditableFile],
        placeholder: QIcon,
        empty_star: QIcon,
        full_star: QIcon,
        online: OnlineSearch,
        siblings: list[Path] | None = None,
        load_presets: Callable[[list[Path]], dict[Path, SoundPresets]] | None = None,
        equaliser_names: list[str] | None = None,
        visualiser_names: list[str] | None = None,
        find_cover: bool = False,
        lyrics_sync: LyricsSyncLink | None = None,
    ) -> None:
        """`siblings` are the songs the arrow buttons go through, one song at a time.
        `load_presets` reads songs' presets (the Settings tab); `equaliser_names`
        and `visualiser_names` are the presets to choose from. With `find_cover`,
        the search for a cover starts as soon as the window opens. `lyrics_sync`
        lets Tap to Sync play the song (without it, the button is hidden)."""
        self._find_cover_at_start = find_cover
        self._sync_link = lyrics_sync
        self._sync_lines: list[str] | None = None  # the lines being timed, while syncing
        self._sync_times: dict[int, int] = {}  # line number -> ms, for the lines tapped
        self._sync_next = -1  # the line the next tap times
        self._paths = paths
        self._files = files
        self._placeholder = placeholder
        self._ui_folder = ui_path.parent
        self._online = online
        self._cover_search: int | None = None  # the request being waited for
        self._genre_search: int | None = None
        self._lyrics_search: int | None = None
        self._latin_search: int | None = None
        self._tempo_search: int | None = None
        self._mood_search: int | None = None
        self._settings = QSettings("MusicHive", "MusicHive")
        self._pending: dict[Path, TagJob] = {}  # what to write, by song
        self._jobs: list[TagJob] = []
        self._seen = dict(zip(paths, files))  # songs as read, with the edits so far
        self._load_presets = load_presets or (lambda _paths: {})
        self._equaliser_names = equaliser_names or []
        self._visualiser_names = visualiser_names or []
        self._presets: dict[Path, SoundPresets] = {}  # as stored, with the edits so far
        self.preset_changes: dict[Path, SoundPresets] = {}  # what to store, after Save
        self._siblings = siblings if len(paths) == 1 and paths[0] in (siblings or []) else []
        self._position = self._siblings.index(paths[0]) if self._siblings else 0
        self.dialog = load_dialog(ui_path, parent)
        d = self.dialog

        self._image_click = ClickFilter(d.tagEditImage)
        self._image_click.clicked.connect(self._choose_image)
        d.tagEditChooseImageButton.clicked.connect(self._choose_image)
        d.tagEditRemoveImageButton.clicked.connect(self._remove_image)
        self._stars = StarRating(d.tagEditRating, empty_star, full_star)
        self._stars.rated.connect(self._on_rated)
        d.tagEditLyricsSource.currentIndexChanged.connect(self._on_lyrics_source_changed)
        # Moving the timing: the buttons under the lyrics, later (+) or earlier (-).
        self._lyrics_shift = 0  # ms moved since these lyrics were shown
        for button, ms in (
            (d.tagEditLyricsEarlier1, -1000), (d.tagEditLyricsEarlierTenth, -100),
            (d.tagEditLyricsLaterTenth, 100), (d.tagEditLyricsLater1, 1000),
        ):
            button.clicked.connect(lambda _checked=False, ms=ms: self._shift_lyrics(ms))
        d.tagEditLyrics.textChanged.connect(self._show_lyrics_timing)
        # Tap to Sync: the song plays, and each tap times the next line.
        d.tagEditLyricsSyncButton.setVisible(lyrics_sync is not None)
        d.tagEditLyricsSyncButton.toggled.connect(self._on_sync_toggled)
        d.tagEditLyricsTapButton.clicked.connect(lambda _checked=False: self._tap())
        d.tagEditLyricsUndoTapButton.clicked.connect(lambda _checked=False: self._undo_tap())
        self._show_sync_controls(False)
        d.tagEditAddTagButton.clicked.connect(lambda _checked=False: self._add_tag_row())
        d.tagEditRemoveTagButton.clicked.connect(lambda _checked=False: self._remove_tag_rows())
        d.tagEditPreviousButton.clicked.connect(lambda _checked=False: self._go_to_song(-1))
        d.tagEditNextButton.clicked.connect(lambda _checked=False: self._go_to_song(1))
        d.tagEditPreviousButton.setVisible(bool(self._siblings))
        d.tagEditNextButton.setVisible(bool(self._siblings))
        d.tagEditButtonBox.accepted.connect(self._on_save)
        d.tagEditButtonBox.rejected.connect(d.reject)
        self._find_button_text = d.tagEditFindImageButton.text()
        d.tagEditFindImageButton.clicked.connect(lambda _checked=False: self._find_covers())
        d.tagEditFindGenreButton.clicked.connect(lambda _checked=False: self._find_genres())
        d.tagEditFindLyricsButton.clicked.connect(lambda _checked=False: self._find_lyrics())
        d.tagEditFindLatinButton.clicked.connect(lambda _checked=False: self._find_latin_names())
        d.tagEditFindTempoButton.clicked.connect(lambda _checked=False: self._find_tempo())
        d.tagEditFindMoodButton.clicked.connect(lambda _checked=False: self._find_mood())
        if not online.can_find_tempo:
            d.tagEditFindTempoButton.setEnabled(False)
            d.tagEditFindTempoButton.setToolTip(
                tr("Needs a GetSongBPM API key in the secrets file (Settings, Online)")
            )
        d.tagEditLyricsPreference.setCurrentIndex(
            self._settings.value(LYRICS_PREFERENCE_KEY, PREFER_TIMED, type=int)
        )
        d.tagEditLyricsPreference.currentIndexChanged.connect(
            lambda index: self._settings.setValue(LYRICS_PREFERENCE_KEY, index)
        )
        online.covers_found.connect(self._on_covers_found)
        online.genres_found.connect(self._on_genres_found)
        online.lyrics_found.connect(self._on_lyrics_found)
        online.latin_found.connect(self._on_latin_found)
        online.tempo_found.connect(self._on_tempo_found)
        online.mood_found.connect(self._on_mood_found)
        self._show_songs()

    def _show_songs(self) -> None:
        """Fill the window from the current song or songs."""
        d = self.dialog
        if self._siblings:
            d.setWindowTitle(tr("Edit tags ({position} of {count})").format(
                position=self._position + 1,
                count=len(self._siblings),
            ))
            d.tagEditPreviousButton.setEnabled(self._position > 0)
            d.tagEditNextButton.setEnabled(self._position < len(self._siblings) - 1)
        else:
            count = len(self._paths)
            d.setWindowTitle(tr("Edit tags") if count == 1 else tr("Edit tags of {count} songs").format(
                count=count,
            ))

        self._initial: dict[str, str] = {}
        for name in FIELD_NAMES:
            self._fill_field(name)
        d.tagEditOtherTable.setRowCount(0)
        self._fill_other_tags()

        same_cover, cover = _shared([file.cover for file in self._files])
        self._cover = cover if same_cover else None
        self._cover_changed = False
        self._any_cover = any(file.cover for file in self._files)
        self._show_cover()

        same_rating, rating = _shared([file.rating for file in self._files])
        self._rating = rating if same_rating else 0
        self._rating_changed = False
        self._stars.set_rating(self._rating)
        self._show_lyrics()
        self._show_presets()
        self._cover_search = self._genre_search = None  # those results were for another song
        self._latin_search = self._tempo_search = self._mood_search = None
        self.dialog.tagEditLatinStatus.setText("")
        self._set_searching(self.dialog.tagEditFindLatinButton, False)
        self._set_searching(d.tagEditFindImageButton, False)
        self._set_searching(d.tagEditFindGenreButton, False)
        self._set_searching(d.tagEditFindTempoButton, False)
        self._set_searching(d.tagEditFindMoodButton, False)

    def _go_to_song(self, step: int) -> None:
        """Keep the edits made so far, and show the next or previous song."""
        if not self._remember_changes():
            return
        self._position += step
        path = self._siblings[self._position]
        if path not in self._seen:
            self._seen[path] = read_editable_file(path)
        self._paths = [path]
        self._files = [self._seen[path]]
        self._show_songs()

    def run(self) -> list[TagJob]:
        """Show the window. Returns what to write; empty if nothing is to be done.
        The presets to store are in preset_changes afterwards."""
        d = self.dialog
        if self._find_cover_at_start:
            QTimer.singleShot(0, self._find_covers)
        if d.exec() != QDialog.DialogCode.Accepted:
            self.preset_changes = {}  # noted while going through songs, then cancelled
        self._stop_sync()
        self._online.covers_found.disconnect(self._on_covers_found)
        self._online.genres_found.disconnect(self._on_genres_found)
        self._online.latin_found.disconnect(self._on_latin_found)
        d.deleteLater()
        return self._jobs

    # ----- fields -----

    def _field(self, name: str) -> QWidget:
        return getattr(self.dialog, f"tagField_{name}")

    def _shown_value(self, name: str) -> tuple[str, bool]:
        """The text all songs share for a tag, and whether they do share one."""
        same, value = _shared([file.tags.get(name, "") for file in self._files])
        return (value if same else ""), same

    def _fill_field(self, name: str) -> None:
        text, same = self._shown_value(name)
        self._initial[name] = text
        widget = self._field(name)
        if hasattr(widget, "setPlainText"):
            widget.setPlainText(text)
        else:
            widget.setText(text)
        if not same:
            widget.setPlaceholderText(tr(MULTIPLE_VALUES))

    def _field_text(self, name: str) -> str:
        widget = self._field(name)
        return widget.toPlainText() if hasattr(widget, "toPlainText") else widget.text()

    # ----- other tags -----

    def _fill_other_tags(self) -> None:
        names = sorted({name for file in self._files for name in file.tags})
        self._removed_tags: set[str] = set()
        for name in names:
            if name not in FIELD_NAMES and name != "lyrics":
                text, same = self._shown_value(name)
                self._initial[name] = text
                self._add_tag_row(name, text, same)

    def _add_tag_row(self, name: str = "", text: str = "", same: bool = True) -> None:
        table = self.dialog.tagEditOtherTable
        row = table.rowCount()
        table.insertRow(row)
        name_item = QTableWidgetItem(name)
        name_item.setData(Qt.ItemDataRole.UserRole, name)  # "" marks a new tag
        if name:
            name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        value_item = QTableWidgetItem(text)
        if not same:
            value_item.setToolTip(tr(MULTIPLE_VALUES))
        table.setItem(row, 0, name_item)
        table.setItem(row, 1, value_item)
        if not name:
            table.setCurrentCell(row, 0)
            table.editItem(name_item)

    def _set_other_tag(self, name: str, text: str) -> None:
        """Put a value in the other tags table, in the tag's row or a new one."""
        table = self.dialog.tagEditOtherTable
        for row in range(table.rowCount()):
            name_item = table.item(row, 0)
            if name_item is None:
                continue
            old_name = name_item.data(Qt.ItemDataRole.UserRole)
            if (old_name or clean_tag_name(name_item.text())) == name:
                value_item = table.item(row, 1)
                if value_item is None:
                    table.setItem(row, 1, QTableWidgetItem(text))
                else:
                    value_item.setText(text)
                    value_item.setToolTip("")
                return
        self._removed_tags.discard(name)
        row = table.rowCount()
        table.insertRow(row)
        name_item = QTableWidgetItem(name)
        name_item.setData(Qt.ItemDataRole.UserRole, "")  # new: saved as a new tag
        table.setItem(row, 0, name_item)
        table.setItem(row, 1, QTableWidgetItem(text))

    def _remove_tag_rows(self) -> None:
        table = self.dialog.tagEditOtherTable
        for row in sorted({index.row() for index in table.selectedIndexes()}, reverse=True):
            name = table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            if name:
                self._removed_tags.add(name)
            table.removeRow(row)

    # ----- settings: the song's presets -----

    def _show_presets(self) -> None:
        d = self.dialog
        unread = [path for path in self._paths if path not in self._presets]
        if unread:
            loaded = self._load_presets(unread)
            for path in unread:
                self._presets[path] = loaded.get(path, SoundPresets())
        shown = [self._presets[path] for path in self._paths]
        for combo, names, values in (
            (d.tagEditEqualiser, self._equaliser_names, [p.equaliser for p in shown]),
            (d.tagEditVisualiser, self._visualiser_names, [p.visualiser for p in shown]),
        ):
            same, value = _shared(values)
            fill_preset_combo(combo, names, value if same else "")
            if not same:
                for other in values:  # keep every song's preset on the list
                    if other and combo.findText(other) < 0:
                        combo.addItem(other)
                combo.setCurrentIndex(-1)  # shows "(multiple values)"
        same, over = _shared([p.over_playlist for p in shown])
        box = d.tagEditOverPlaylist
        box.setTristate(not same)
        if same:
            box.setCheckState(Qt.CheckState.Checked if over else Qt.CheckState.Unchecked)
        else:
            box.setCheckState(Qt.CheckState.PartiallyChecked)
        self._presets_initial = (
            d.tagEditEqualiser.currentIndex(),
            d.tagEditVisualiser.currentIndex(),
            box.checkState(),
        )

    def _remember_presets(self) -> None:
        """Note the presets the user changed, for every song on screen."""
        d = self.dialog
        equaliser, visualiser, over = self._presets_initial
        changes = {}
        if d.tagEditEqualiser.currentIndex() != equaliser:
            changes["equaliser"] = chosen_preset(d.tagEditEqualiser)
        if d.tagEditVisualiser.currentIndex() != visualiser:
            changes["visualiser"] = chosen_preset(d.tagEditVisualiser)
        state = d.tagEditOverPlaylist.checkState()
        if state != over and state != Qt.CheckState.PartiallyChecked:
            changes["over_playlist"] = state == Qt.CheckState.Checked
        if not changes:
            return
        for path in self._paths:
            self._presets[path] = replace(self._presets[path], **changes)
            self.preset_changes[path] = self._presets[path]

    # ----- image and rating -----

    def _show_cover(self) -> None:
        d = self.dialog
        image = QImage.fromData(self._cover) if self._cover else QImage()
        if image.isNull():
            pixmap = self._placeholder.pixmap(IMAGE_PREVIEW_SIDE, IMAGE_PREVIEW_SIDE)
        else:
            pixmap = QPixmap.fromImage(make_square_icon(image, IMAGE_PREVIEW_SIDE))
        d.tagEditImage.setPixmap(pixmap)
        d.tagEditRemoveImageButton.setEnabled(bool(self._cover) or self._any_cover)

    def _choose_image(self) -> None:
        start_dir = QStandardPaths.writableLocation(QStandardPaths.PicturesLocation)
        path, _ = QFileDialog.getOpenFileName(
            self.dialog, tr("Choose an image"), start_dir, tr("Images (*.png *.jpg *.jpeg)")
        )
        if not path:
            return
        data = Path(path).read_bytes()
        if QImage.fromData(data).isNull():
            QMessageBox.warning(self.dialog, tr("Image"), tr("That image could not be read."))
            return
        self._cover = data
        self._cover_changed = True
        self._show_cover()

    def _remove_image(self) -> None:
        self._cover = None
        self._cover_changed = True
        self._any_cover = False
        self._show_cover()

    def _on_rated(self, rating: int) -> None:
        self._rating = rating
        self._rating_changed = True
        self._stars.set_rating(rating)

    # ----- searching the internet -----

    def _set_searching(self, button: QWidget, searching: bool) -> None:
        usable = button is not self.dialog.tagEditFindTempoButton or self._online.can_find_tempo
        button.setEnabled(usable and not searching)
        button.setText(tr("Searching…") if searching else self._find_button_text)

    def _search_artist(self) -> str:
        return self._field_text("albumartist").strip() or self._field_text("artist").strip()

    def _latin(self, name: str) -> str:
        """A name from the Localised tab: the same name written another way."""
        return self._field_text(LATIN_TAGS[name]).strip()

    def _latin_artist(self) -> str:
        return self._latin("artist") or self._latin("albumartist")

    def _find_covers(self) -> None:
        album = self._field_text("album").strip()
        if not album:
            QMessageBox.information(self.dialog, tr("Find image"), tr("Enter the album's name first."))
            return
        self._set_searching(self.dialog.tagEditFindImageButton, True)
        also = (self._latin("albumartist") or self._latin("artist"), self._latin("album"))
        self._cover_search = self._online.find_covers(self._search_artist(), album, also)

    def _on_covers_found(self, request: int, covers: list, error: str) -> None:
        if request != self._cover_search:
            return
        self._cover_search = None
        self._set_searching(self.dialog.tagEditFindImageButton, False)
        if error or not covers:
            text = tr("The search failed: {error}").format(
                error=error,
            ) if error else tr("No image was found for this album.")
            QMessageBox.information(self.dialog, tr("Find image"), text)
            return
        chosen = compare_covers(
            self._ui_folder / "cover_compare.ui", self.dialog, self._cover, covers
        )
        if chosen is not None:
            self._cover = chosen.data
            self._cover_changed = True
            self._show_cover()

    def _find_genres(self) -> None:
        artist = self._field_text("artist").strip() or self._field_text("albumartist").strip()
        if not artist:
            QMessageBox.information(self.dialog, tr("Find genres"), tr("Enter the artist's name first."))
            return
        self._set_searching(self.dialog.tagEditFindGenreButton, True)
        self._genre_search = self._online.find_genres(
            artist, self._field_text("title").strip(), self._field_text("album").strip(),
            (self._latin_artist(), self._latin("title"), self._latin("album")),
        )

    def _on_genres_found(self, request: int, genres: list, error: str) -> None:
        if request != self._genre_search:
            return
        self._genre_search = None
        self._set_searching(self.dialog.tagEditFindGenreButton, False)
        if error or not genres:
            text = tr("Genres could not be looked up.\n\n{error}").format(
                error=error,
            ) if error else tr("No genres were found.")
            QMessageBox.information(self.dialog, tr("Find genres"), text)
            return
        current = self._field_text("genre").strip()
        answer = compare_genres(self._ui_folder / "genre_compare.ui", self.dialog, current, genres)
        if answer is None:
            return
        chosen, replace = answer
        if not replace:  # keep the song's own genres first, without repeating any
            chosen = add_genres(current, chosen)
        self._field("genre").setText("; ".join(chosen))

    # ----- BPM and key -----

    def _find_tempo(self) -> None:
        title = self._field_text("title").strip()
        artist = self._field_text("artist").strip() or self._field_text("albumartist").strip()
        if not title or not artist:
            QMessageBox.information(
                self.dialog, tr("Find BPM and key"), tr("Enter the title and the artist's name first.")
            )
            return
        self._set_searching(self.dialog.tagEditFindTempoButton, True)
        self._tempo_search = self._online.find_tempo(
            artist, title, (self._latin_artist(), self._latin("title"))
        )

    def _on_tempo_found(self, request: int, tempo, error: str) -> None:
        if request != self._tempo_search:
            return
        self._tempo_search = None
        self._set_searching(self.dialog.tagEditFindTempoButton, False)
        if error or not isinstance(tempo, Tempo):
            text = tr("BPM and key could not be looked up.\n\n{error}").format(
                error=error,
            ) if error else tr("GetSongBPM does not know this song.")
            QMessageBox.information(self.dialog, tr("Find BPM and key"), text)
            return
        if tempo.bpm:
            self._field("bpm").setText(tempo.bpm)
        if tempo.key:
            self._field("initialkey").setText(tempo.key)

    # ----- mood -----

    def _find_mood(self) -> None:
        artist = self._field_text("artist").strip() or self._field_text("albumartist").strip()
        title, album = self._field_text("title").strip(), self._field_text("album").strip()
        if not artist or not (title or album):
            QMessageBox.information(
                self.dialog, tr("Find mood"), tr("Enter the artist's name and the title or album first.")
            )
            return
        self._set_searching(self.dialog.tagEditFindMoodButton, True)
        self._mood_search = self._online.find_mood(
            artist, title, album, (self._latin_artist(), self._latin("title"), self._latin("album"))
        )

    def _on_mood_found(self, request: int, mood, error: str) -> None:
        if request != self._mood_search:
            return
        self._mood_search = None
        self._set_searching(self.dialog.tagEditFindMoodButton, False)
        if error or not mood or not isinstance(mood, str):
            text = tr("The mood could not be looked up.\n\n{error}").format(
                error=error,
            ) if error else tr("TheAudioDB knows no mood for this song or its album.")
            QMessageBox.information(self.dialog, tr("Find mood"), text)
            return
        self._field("mood").setText(mood)

    # ----- lyrics -----

    def _find_lyrics(self) -> None:
        title = self._field_text("title").strip()
        artist = self._field_text("artist").strip() or self._field_text("albumartist").strip()
        if not title or not artist:
            QMessageBox.information(self.dialog, tr("Find lyrics"), tr("Enter the title and artist first."))
            return
        try:
            duration_ms = read_track_info(self._paths[0])[0].duration_ms or 0
        except Exception:  # an unreadable file: search without its length
            duration_ms = 0
        self._set_searching(self.dialog.tagEditFindLyricsButton, True)
        self._lyrics_search = self._online.find_lyrics(
            artist, title, self._field_text("album").strip(), duration_ms / 1000,
            (self._latin_artist(), self._latin("title"), self._latin("album")),
        )

    def _find_latin_names(self) -> None:
        """Ask MusicBrainz for the names in Latin letters (the Localised tab)."""
        artist = self._search_artist()
        album, title = self._field_text("album").strip(), self._field_text("title").strip()
        if len(self._paths) > 1:
            title = ""  # several songs: their titles differ, the album and artist don't
        if not (artist or album or title):
            self.dialog.tagEditLatinStatus.setText(tr("Enter the names on the General tab first."))
            return
        self._set_searching(self.dialog.tagEditFindLatinButton, True)
        self.dialog.tagEditLatinStatus.setText("")
        self._latin_search = self._online.find_latin_names(artist, album, title)

    def _on_latin_found(self, request: int, found, error: str) -> None:
        if request != self._latin_search:
            return
        self._latin_search = None
        d = self.dialog
        self._set_searching(d.tagEditFindLatinButton, False)
        if error:
            d.tagEditLatinStatus.setText(tr("The search failed: {error}").format(error=error))
            return
        found = found if isinstance(found, dict) else {}
        # The album artist's field gets the artist's name when it is the same artist.
        same_artist = self._field_text("albumartist").strip() in ("", self._search_artist())
        targets = {"artist": ["artist", "albumartist"] if same_artist else ["albumartist"],
                   "album": ["album"], "title": ["title"]}
        filled = []
        for kind, name in found.items():
            for field in targets.get(kind, []):
                widget = self._field(LATIN_TAGS[field])
                if not widget.text().strip():  # what is typed there already stays
                    widget.setText(name)
                    filled.append(name)
        if filled:
            d.tagEditLatinStatus.setText(
                tr("Found: {names}. Check them, then click OK to save.").format(
                    names=", ".join(dict.fromkeys(filled))
                )
            )
        elif found:
            d.tagEditLatinStatus.setText(tr("MusicBrainz found nothing new for the empty fields."))
        else:
            d.tagEditLatinStatus.setText(
                tr("MusicBrainz has no names in Latin letters for these (or they are in Latin letters already).")
            )

    def _on_lyrics_found(self, request: int, found: list, error: str) -> None:
        if request != self._lyrics_search:
            return
        self._lyrics_search = None
        d = self.dialog
        self._set_searching(d.tagEditFindLyricsButton, False)
        if error:
            QMessageBox.information(d, tr("Find lyrics"), tr("The search failed: {error}").format(
                error=error,
            ))
            return
        preference = d.tagEditLyricsPreference.currentIndex()
        text = pick_lyrics(found, preference)
        if text is None:
            if is_instrumental(found):
                self._set_other_tag(HAS_LYRICS_TAG, "false")
                message = (
                    tr(
                        "LRCLIB lists this song as an instrumental: it has no lyrics. "
                        "Its “{has_lyrics_tag}” tag was set to false (saved with Save)."
                    ).format(has_lyrics_tag=HAS_LYRICS_TAG)
                )
            elif found and preference == ONLY_TIMED:
                message = tr("Only plain lyrics were found for this song, no timed ones.")
            else:
                message = tr("No lyrics were found for this song.")
            QMessageBox.information(d, tr("Find lyrics"), message)
            return
        current = d.tagEditLyrics.toPlainText().strip()
        if current and current != text.strip():
            answer = QMessageBox.question(
                d, tr("Find lyrics"), tr("Replace the lyrics shown with the ones found?")
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        d.tagEditLyrics.setPlainText(text)
        self._set_other_tag(HAS_LYRICS_TAG, "true")

    def _show_lyrics(self) -> None:
        """Lyrics belong to one song, so with several the tab is switched off."""
        d = self.dialog
        if len(self._files) > 1:
            d.tagEditTabs.setTabEnabled(d.tagEditTabs.indexOf(d.tagEditLyricsTab), False)
            self._lyrics_initial = self._lyrics = None
            return
        self._stop_sync()  # another song: its lyrics start untouched
        file = self._files[0]
        self._lyrics_initial = [file.lrc_text or "", file.tags.get("lyrics", "")]
        self._lyrics = list(self._lyrics_initial)
        self._lyrics_source = LRC_SOURCE if file.lrc_text is not None else EMBEDDED_SOURCE
        d.tagEditLyricsSource.blockSignals(True)  # the text below is not an edit
        d.tagEditLyricsSource.setCurrentIndex(self._lyrics_source)
        d.tagEditLyricsSource.blockSignals(False)
        self._lyrics_shift = 0
        d.tagEditLyrics.setPlainText(self._lyrics[self._lyrics_source])

    def _on_lyrics_source_changed(self, source: int) -> None:
        d = self.dialog
        self._stop_sync()
        self._lyrics[self._lyrics_source] = d.tagEditLyrics.toPlainText()
        self._lyrics_source = source
        self._lyrics_shift = 0
        d.tagEditLyrics.setPlainText(self._lyrics[source])

    def _shift_lyrics(self, ms: int) -> None:
        """Every time in the lyrics moved by `ms`: saved, like any edit, with OK."""
        field = self.dialog.tagEditLyrics
        text = field.toPlainText()
        if not is_timed(text):
            return
        scroll = field.verticalScrollBar().value()
        self._lyrics_shift += ms
        field.setPlainText(shift_lyrics(text, ms))  # (which shows the total, below)
        field.verticalScrollBar().setValue(scroll)

    def _show_lyrics_timing(self) -> None:
        """The buttons only work on timed lyrics; the label says how far they moved."""
        if self._sync_lines is not None:
            return  # tapping: they stay off until it ends
        d = self.dialog
        timed = is_timed(d.tagEditLyrics.toPlainText())
        for widget in (
            d.tagEditLyricsShiftLabel, d.tagEditLyricsEarlier1, d.tagEditLyricsEarlierTenth,
            d.tagEditLyricsLaterTenth, d.tagEditLyricsLater1,
        ):
            widget.setEnabled(timed)
        shift = self._lyrics_shift
        seconds = f"{abs(shift) / 1000:.1f}"
        if not timed or shift == 0:
            d.tagEditLyricsShifted.setText("" if timed else tr("Only timed lyrics can be moved"))
        elif shift > 0:
            d.tagEditLyricsShifted.setText(tr("{seconds} s later").format(seconds=seconds))
        else:
            d.tagEditLyricsShifted.setText(tr("{seconds} s earlier").format(seconds=seconds))

    # ----- Tap to Sync -----

    def _show_sync_controls(self, syncing: bool) -> None:
        d = self.dialog
        d.tagEditLyricsTapButton.setVisible(syncing)
        d.tagEditLyricsUndoTapButton.setVisible(syncing)
        d.tagEditLyrics.setReadOnly(syncing)
        for widget in (
            d.tagEditLyricsSource, d.tagEditFindLyricsButton, d.tagEditLyricsShiftLabel,
            d.tagEditLyricsEarlier1, d.tagEditLyricsEarlierTenth,
            d.tagEditLyricsLaterTenth, d.tagEditLyricsLater1,
        ):
            widget.setEnabled(not syncing)
        if not syncing:
            self._show_lyrics_timing()  # the timing buttons follow the text again
            d.tagEditLyrics.setExtraSelections([])

    def _on_sync_toggled(self, syncing: bool) -> None:
        if syncing:
            self._start_sync()
        else:
            self._end_sync()

    def _start_sync(self) -> None:
        d = self.dialog
        lines = untimed_lines(d.tagEditLyrics.toPlainText())
        if not any(is_sung_line(line) for line in lines) or self._sync_link is None:
            d.tagEditLyricsSyncStatus.setText(tr("Type or paste the lyrics first, one line per line"))
            d.tagEditLyricsSyncButton.blockSignals(True)
            d.tagEditLyricsSyncButton.setChecked(False)
            d.tagEditLyricsSyncButton.blockSignals(False)
            return
        self._sync_lines = lines
        self._sync_times = {}
        self._sync_next = self._next_sung_line(0)
        self._lyrics_shift = 0
        self._show_sync_controls(True)
        self._show_synced_text()
        self._sync_link.play(self._paths[0])
        d.tagEditLyricsTapButton.setFocus()  # so Space taps

    def _end_sync(self) -> None:
        """Stop tapping. The lines tapped so far keep their times."""
        if self._sync_lines is None:
            return
        tapped, total = len(self._sync_times), self._sung_count()
        self._sync_lines = None
        self._show_sync_controls(False)
        status = self.dialog.tagEditLyricsSyncStatus
        if tapped == total:
            status.setText(tr("All lines are timed. If they are a little off, move them with the buttons above."))
        else:
            status.setText(tr("{tapped} of {total} lines timed").format(tapped=tapped, total=total))

    def _stop_sync(self) -> None:
        """End syncing without a word (the window closes, or other lyrics are shown)."""
        button = self.dialog.tagEditLyricsSyncButton
        if button.isChecked():
            button.setChecked(False)  # ends it through _on_sync_toggled
        self.dialog.tagEditLyricsSyncStatus.setText("")

    def _next_sung_line(self, start: int) -> int:
        """The first line from `start` on that is to be timed, or -1."""
        lines = self._sync_lines or []
        return next((i for i in range(start, len(lines)) if is_sung_line(lines[i])), -1)

    def _sung_count(self) -> int:
        return sum(1 for line in self._sync_lines or [] if is_sung_line(line))

    def _tap(self) -> None:
        if self._sync_lines is None or self._sync_next < 0:
            return
        position = self._sync_link.position(self._paths[0])
        if position is None:
            self.dialog.tagEditLyricsSyncStatus.setText(
                tr("The song isn't playing; stop syncing and start again to play it")
            )
            return
        self._sync_times[self._sync_next] = position
        self._sync_next = self._next_sung_line(self._sync_next + 1)
        self._show_synced_text()
        if self._sync_next < 0:
            self.dialog.tagEditLyricsSyncButton.setChecked(False)  # every line is timed

    def _undo_tap(self) -> None:
        """Take back the last tap, and go back a little before it to tap it again."""
        if self._sync_lines is None or not self._sync_times:
            return
        line = max(self._sync_times)
        position = self._sync_times.pop(line)
        self._sync_next = line
        self._show_synced_text()
        self._sync_link.seek(self._paths[0], max(0, position - SYNC_BACK_MS))
        self.dialog.tagEditLyricsTapButton.setFocus()

    def _show_synced_text(self) -> None:
        """The lines with the times tapped so far, and the next line highlighted."""
        d = self.dialog
        field = d.tagEditLyrics
        lines = [
            line_time(self._sync_times[i]) + line if i in self._sync_times else line
            for i, line in enumerate(self._sync_lines)
        ]
        field.setPlainText("\n".join(lines))
        d.tagEditLyricsSyncStatus.setText(
            tr("Tap when the highlighted line starts: {tapped} of {total}").format(
                tapped=len(self._sync_times), total=self._sung_count()
            )
        )
        if self._sync_next < 0:
            field.setExtraSelections([])
            return
        block = field.document().findBlockByNumber(self._sync_next)
        highlight = QTextEdit.ExtraSelection()
        highlight.format.setBackground(field.palette().color(QPalette.ColorRole.Highlight))
        highlight.format.setForeground(field.palette().color(QPalette.ColorRole.HighlightedText))
        highlight.cursor = QTextCursor(block)
        highlight.cursor.movePosition(
            QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
        )
        field.setExtraSelections([highlight])
        field.setTextCursor(QTextCursor(block))
        field.centerCursor()  # the next lines stay in view

    # ----- saving -----

    def _changed_tags(self) -> dict[str, str] | None:
        """The tags the user changed, or None if a new tag has a problem."""
        changes = {
            name: self._field_text(name).strip()
            for name in FIELD_NAMES
            if self._field_text(name).strip() != self._initial[name]
        }
        changes.update({name: "" for name in self._removed_tags})
        table = self.dialog.tagEditOtherTable
        for row in range(table.rowCount()):
            old_name = table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            value = (table.item(row, 1).text() if table.item(row, 1) else "").strip()
            if old_name:
                if value != self._initial[old_name]:
                    changes[old_name] = value
                continue
            name = clean_tag_name(table.item(row, 0).text())
            if not name and not value:
                continue  # an empty row that was added and left alone
            if not name or name in PROTECTED_TAGS:
                QMessageBox.warning(
                    self.dialog, tr("Tag name"), tr("'{text}' can't be used as a tag name.").format(
                        text=table.item(row, 0).text(),
                    )
                )
                return None
            changes[name] = value
        return changes

    def _remember_changes(self) -> bool:
        """Note the edits to the songs on screen. False if a new tag has a problem."""
        d = self.dialog
        tags = self._changed_tags()
        if tags is None:
            return False
        self._remember_presets()
        lrc_text = None
        if self._lyrics is not None:
            self._lyrics[self._lyrics_source] = d.tagEditLyrics.toPlainText()
            if self._lyrics[LRC_SOURCE] != self._lyrics_initial[LRC_SOURCE]:
                lrc_text = self._lyrics[LRC_SOURCE]
            if self._lyrics[EMBEDDED_SOURCE].strip() != self._lyrics_initial[EMBEDDED_SOURCE]:
                tags["lyrics"] = self._lyrics[EMBEDDED_SOURCE].strip()
        rating = self._rating if self._rating_changed else None
        for path, file in zip(self._paths, self._files):
            self._add_to_job(path, tags, rating, lrc_text)
            for name, text in tags.items():
                if text:
                    file.tags[name] = text
                else:
                    file.tags.pop(name, None)
            if self._cover_changed:
                file.cover = self._cover
            if rating is not None:
                file.rating = rating
            if lrc_text is not None:
                file.lrc_text = lrc_text if lrc_text.strip() else None
        return True

    def _add_to_job(
        self, path: Path, tags: dict[str, str], rating: int | None, lrc_text: str | None
    ) -> None:
        job = self._pending.setdefault(path, TagJob(path, TagChanges()))
        job.changes.tags.update(tags)
        if self._cover_changed:
            job.changes.cover = self._cover
            job.changes.cover_changed = True
        if rating is not None:
            job.changes.rating = rating
        if lrc_text is not None:
            job.lrc_text = lrc_text

    def _on_save(self) -> None:
        if self._remember_changes():
            self._jobs = [
                job
                for job in self._pending.values()
                if not job.changes.is_empty or job.lrc_text is not None
            ]
            self.dialog.accept()
