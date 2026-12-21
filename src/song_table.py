"""The Added Songs and Excluded Songs tabs of the auto-playlist window
(auto_playlist_edit.ui): the songs that are, or are not, in the playlist whatever
its rules say."""

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QModelIndex, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QCompleter,
    QHeaderView,
    QMessageBox,
    QTableWidgetItem,
    QWidget,
)

from src.i18n import tr

PATH_ROLE = Qt.ItemDataRole.UserRole
SONG_ROLE = PATH_ROLE + 1
SEARCH_DELAY_MS = 150  # after the last key, so that typing stays smooth
MAX_FOUND = 30  # songs offered while typing
POPUP_ROWS = 8


@dataclass(frozen=True)
class SongEntry:
    path: str  # relative to the library folder
    title: str
    artist: str = ""
    album: str = ""

    @property
    def texts(self) -> tuple[str, str, str]:
        return self.title, self.artist, self.album


def ask_add_matching(parent: QWidget, message: str) -> bool:
    """Warn that songs are in an auto-playlist by its rules already. True: add them
    by hand all the same."""
    return QMessageBox.warning(
        parent,
        tr("Already in the playlist"),
        message
        + "\n\n"
        + tr("Songs added by hand stay in the playlist even if its rules change. Add anyway?"),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    ) == QMessageBox.StandardButton.Yes


class SongTable(QObject):
    """One of the tabs: its songs in a table, and a field that finds more by typing.

    `name` is what its widgets' names start with ("addedSongs"). `find(text, limit)`
    gives the first songs that match what was typed. `already_text` warns about a song
    that is in the table, and `may_add(song)` can refuse a song that is not.
    """

    song_added = Signal(str)  # its path

    def __init__(
        self,
        dialog: QWidget,
        name: str,
        songs: list[SongEntry],
        find: Callable[[str, int], list[SongEntry]],
        already_text: str,
        may_add: Callable[[SongEntry], bool] = lambda song: True,
    ) -> None:
        super().__init__(dialog)
        self._dialog = dialog
        self._find = find
        self._already_text = already_text
        self._may_add = may_add
        self._table = getattr(dialog, f"{name}Table")
        self._search = getattr(dialog, f"{name}Search")
        self._remove_button = getattr(dialog, f"{name}RemoveButton")

        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._table.itemSelectionChanged.connect(self._update_button)
        self._remove_button.clicked.connect(lambda _checked=False: self._remove_selected())
        delete = QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self._table)
        delete.setContext(Qt.ShortcutContext.WidgetShortcut)
        delete.activated.connect(self._remove_selected)

        self._found = QStandardItemModel(self)
        self._completer = QCompleter(self._found, self)
        self._completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self._completer.setMaxVisibleItems(POPUP_ROWS)
        popup = self._completer.popup()
        popup.setObjectName("songTablePopup")
        popup.setTextElideMode(Qt.TextElideMode.ElideRight)
        popup.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        if dialog.parentWidget() is not None:
            # A window of its own, which the main window's stylesheet does not reach.
            popup.setStyleSheet(dialog.parentWidget().window().styleSheet())
        # Not setCompleter(): that would write the chosen song into the field.
        self._completer.setWidget(self._search)
        self._completer.activated[QModelIndex].connect(self._add_found)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SEARCH_DELAY_MS)
        self._timer.timeout.connect(self._show_found)
        self._search.textEdited.connect(lambda _text: self._timer.start())
        # Enter goes to the popup while it is open. Installed last, this filter is asked
        # before the completer's own, which would add the song a second time.
        self._search.installEventFilter(self)
        popup.installEventFilter(self)

        for song in songs:
            self._add_row(song)
        self._update_button()

    def paths(self) -> list[str]:
        """The songs, in the table's order."""
        return [self._table.item(row, 0).data(PATH_ROLE) for row in range(self._table.rowCount())]

    # ----- finding songs -----

    def eventFilter(self, watched, event) -> bool:
        """Enter adds the song that was found, rather than pressing Save."""
        if event.type() == QEvent.Type.KeyPress and event.key() in (
            Qt.Key.Key_Return, Qt.Key.Key_Enter
        ):
            self._add_current()
            return True
        return False

    def _show_found(self) -> None:
        self._timer.stop()
        self._found.clear()
        popup = self._completer.popup()
        text = self._search.text()
        if not text.strip():
            popup.hide()
            return
        for song in self._find(text, MAX_FOUND):
            item = QStandardItem(" – ".join(part for part in song.texts if part))
            item.setData(song, SONG_ROLE)
            self._found.appendRow(item)
        if self._found.rowCount() == 0:
            popup.hide()
            return
        self._completer.complete()
        popup.setCurrentIndex(self._completer.completionModel().index(0, 0))  # what Enter adds

    def _add_current(self) -> None:
        if self._timer.isActive():
            self._show_found()  # Enter came before the songs did
        popup = self._completer.popup()
        if popup.isVisible():
            self._add_found(popup.currentIndex())
        else:
            self._show_found()  # it was closed: offer the songs again

    def _add_found(self, index: QModelIndex) -> None:
        song = index.data(SONG_ROLE)
        self._completer.popup().hide()
        if song is None:
            return
        if song.path in self.paths():
            QMessageBox.warning(
                self._dialog,
                tr("Already in the playlist"),
                self._already_text.format(title=song.title),
            )
            return
        if not self._may_add(song):
            return
        self._search.clear()
        self._add_row(song)
        self._table.scrollToBottom()
        self.song_added.emit(song.path)

    # ----- the table -----

    def _add_row(self, song: SongEntry) -> None:
        row = self._table.rowCount()
        self._table.insertRow(row)
        for column, text in enumerate(song.texts):
            item = QTableWidgetItem(text)
            item.setToolTip(text)
            self._table.setItem(row, column, item)
        self._table.item(row, 0).setData(PATH_ROLE, song.path)

    def remove(self, path: str) -> None:
        """Take a song out, if it is there."""
        if path in self.paths():
            self._table.removeRow(self.paths().index(path))

    def _remove_selected(self) -> None:
        rows = {index.row() for index in self._table.selectionModel().selectedRows()}
        for row in sorted(rows, reverse=True):
            self._table.removeRow(row)
        self._update_button()

    def _update_button(self) -> None:
        self._remove_button.setEnabled(self._table.selectionModel().hasSelection())
