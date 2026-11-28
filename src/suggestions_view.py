"""The Suggestions tab: songs the Auto-DJ thinks fit what has been playing.

Nothing happens by itself. Songs from the library can be played next or queued;
songs from the Subsonic server (or Deezer and the like behind it) can be
downloaded into the library, after which they join the queue. "Not This One"
keeps a song out of the suggestions for the rest of the session.
"""

from pathlib import Path

from PySide6.QtCore import QObject, QPoint, Qt, Signal
from PySide6.QtGui import QIcon, QImage
from PySide6.QtWidgets import QListWidgetItem, QMenu

from src.i18n import tr
from src.podcast_view import HEADING_ROLE, ID_ROLE, LINES_ROLE, CoverRowDelegate, square_pixmap
from src.subsonic import SubsonicService, SubsonicSong, match_key
from src.subsonic_view import IN_LIBRARY, where_is, where_text
from src.track_list import TrackListModel

ICON_SIDE = 48
COVER_ROLE = ID_ROLE + 10  # a server song's cover id, to put its picture in when it comes


class SuggestionsTab(QObject):
    """The tab in player.ui. main.py fills it (show) and does what the buttons ask."""

    play_next = Signal(list)  # library rows
    add_to_queue = Signal(list)  # library rows
    download = Signal(list)  # SubsonicSongs
    refresh_requested = Signal()

    def __init__(self, w, library: TrackListModel, subsonic: SubsonicService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.w = w
        self._library = library
        self._subsonic = subsonic
        self._rows: list[int] = []
        self._songs: list[SubsonicSong] = []
        self.dismissed: set[str] = set()  # match_keys the user said no to, this session
        self._downloading: set[str] = set()  # server songs on their way, by id
        self._placeholder = QIcon(str(Path(__file__).parent.parent / "assets" / "eighth-notes.svg"))

        view = w.suggestionsList
        view.setItemDelegate(CoverRowDelegate(view))
        view.itemDoubleClicked.connect(self._on_double_clicked)
        view.itemSelectionChanged.connect(self._update_buttons)
        view.customContextMenuRequested.connect(self._show_menu)
        w.suggestionsRefresh.clicked.connect(lambda _checked=False: self.refresh_requested.emit())
        w.suggestionsPlayNext.clicked.connect(lambda _checked=False: self._queue(True))
        w.suggestionsQueue.clicked.connect(lambda _checked=False: self._queue(False))
        w.suggestionsDownload.clicked.connect(lambda _checked=False: self._download())
        w.suggestionsDismiss.clicked.connect(lambda _checked=False: self._dismiss())
        subsonic.cover_ready.connect(self._on_cover)
        self._update_buttons()

    # ----- what is shown -----

    def set_status(self, text: str) -> None:
        self.w.suggestionsStatus.setText(text)

    def show(self, rows: list[int], songs: list[SubsonicSong]) -> None:
        """New suggestions: library rows first, then songs from the server."""
        self._rows = [row for row in rows if self._library.info(row) is not None]
        self._songs = list(songs)
        view = self.w.suggestionsList
        view.clear()
        if self._rows:
            self._heading(tr("From your library"))
            for row in self._rows:
                info = self._library.info(row)
                second = " · ".join(
                    p for p in (where_text(IN_LIBRARY), info.artist, info.album) if p
                )
                item = self._item(info.title, second, ("library", row))
                image = self._library.data(self._library.index(row, 0), TrackListModel.CoverRole)
                if isinstance(image, QImage) and not image.isNull():
                    item.setIcon(QIcon(square_pixmap(image, ICON_SIDE)))
        if self._songs:
            self._heading(tr("To download"))
            for index, song in enumerate(self._songs):
                where = where_text(where_is(song, False), song)
                second = " · ".join(p for p in (where, song.artist, song.album) if p)
                item = self._item(song.title, second, ("server", index))
                item.setData(COVER_ROLE, song.cover)
                self._subsonic.fetch_cover(song.cover, 96)
        if not self._rows and not self._songs:
            self.set_status(tr("Nothing to suggest yet. Play a few songs first."))
        else:
            self.set_status("")
        self._update_buttons()

    def _heading(self, text: str) -> None:
        item = QListWidgetItem(text)
        item.setData(HEADING_ROLE, True)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        self.w.suggestionsList.addItem(item)

    def _item(self, title: str, second: str, key: tuple[str, int]) -> QListWidgetItem:
        item = QListWidgetItem(self._placeholder, title)
        item.setData(LINES_ROLE, [title, second])
        item.setData(ID_ROLE, key)
        item.setToolTip(f"{title}\n{second}")
        self.w.suggestionsList.addItem(item)
        return item

    def _on_cover(self, cover: str, data) -> None:
        if not data:
            return
        image = QImage.fromData(data)
        if image.isNull():
            return
        icon = QIcon(square_pixmap(image, ICON_SIDE))
        view = self.w.suggestionsList
        for row in range(view.count()):
            item = view.item(row)
            if item.data(COVER_ROLE) == cover:
                item.setIcon(icon)

    # ----- what is chosen -----

    def _chosen(self) -> tuple[list[int], list[SubsonicSong]]:
        rows, songs = [], []
        for item in self.w.suggestionsList.selectedItems():
            key = item.data(ID_ROLE)
            if not key:
                continue
            kind, index = key
            if kind == "library":
                rows.append(index)
            elif kind == "server" and index < len(self._songs):
                songs.append(self._songs[index])
        return rows, songs

    def _update_buttons(self) -> None:
        rows, songs = self._chosen()
        w = self.w
        w.suggestionsPlayNext.setEnabled(bool(rows))
        w.suggestionsQueue.setEnabled(bool(rows))
        w.suggestionsDownload.setEnabled(
            bool(songs) and any(song.id not in self._downloading for song in songs)
        )
        w.suggestionsDismiss.setEnabled(bool(rows or songs))

    def _queue(self, next_up: bool) -> None:
        rows, _songs = self._chosen()
        if rows:
            (self.play_next if next_up else self.add_to_queue).emit(rows)
            self._take_out(rows, [])

    def _download(self) -> None:
        _rows, songs = self._chosen()
        new = [song for song in songs if song.id not in self._downloading]
        if new:
            self._downloading.update(song.id for song in new)
            self.download.emit(new)
            self.set_status(tr("Downloading %n song(s)…", "", len(self._downloading)))
            self._update_buttons()

    def downloaded(self, songs: list[SubsonicSong]) -> None:
        """Those songs are in the library (and queued) now: they leave the list."""
        for song in songs:
            self._downloading.discard(song.id)
        self._take_out([], songs)
        self.set_status(
            tr("Downloading %n song(s)…", "", len(self._downloading)) if self._downloading else ""
        )

    def download_failed(self, songs: list[SubsonicSong], error: str) -> None:
        for song in songs:
            self._downloading.discard(song.id)
        self.set_status(error)
        self._update_buttons()

    def _dismiss(self) -> None:
        rows, songs = self._chosen()
        for row in rows:
            info = self._library.info(row)
            if info is not None:
                self.dismissed.add(match_key(info.artist, info.title))
        for song in songs:
            self.dismissed.add(match_key(song.artist, song.title))
        self._take_out(rows, songs)

    def _take_out(self, rows: list[int], songs: list[SubsonicSong]) -> None:
        """Songs dealt with leave the list; the rest stay where they are."""
        gone_rows, gone_ids = set(rows), {song.id for song in songs}
        self.show(
            [row for row in self._rows if row not in gone_rows],
            [song for song in self._songs if song.id not in gone_ids],
        )

    def _on_double_clicked(self, item: QListWidgetItem) -> None:
        key = item.data(ID_ROLE)
        if not key:
            return
        kind, index = key
        if kind == "library":
            self.add_to_queue.emit([index])
            self._take_out([index], [])
        elif kind == "server" and index < len(self._songs):
            song = self._songs[index]
            if song.id not in self._downloading:
                self._downloading.add(song.id)
                self.download.emit([song])
                self.set_status(tr("Downloading %n song(s)…", "", len(self._downloading)))

    def _show_menu(self, position: QPoint) -> None:
        view = self.w.suggestionsList
        if view.itemAt(position) is None:
            return
        menu = QMenu(view)
        w = self.w
        for button in (w.suggestionsPlayNext, w.suggestionsQueue, w.suggestionsDownload, w.suggestionsDismiss):
            action = menu.addAction(button.icon(), button.text())
            action.setEnabled(button.isEnabled())
            action.triggered.connect(lambda _checked=False, b=button: b.click())
        menu.exec(view.mapToGlobal(position))
