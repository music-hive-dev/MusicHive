"""The Suggestions tab: songs the Auto-DJ thinks fit what has been playing.

Nothing happens by itself. Songs from the library can be played next or queued;
songs from the Subsonic server (or Deezer and the like behind it) can be
downloaded into the library, after which they join the queue. "Not This One"
keeps a song out of the suggestions for the rest of the session.

They stand in rows of tiles: a click chooses one (Ctrl+click several), a click on an
artist's name opens the artist. Above them, the library's albums released on today's
date in earlier years; below, who the chosen song or album is by (from Last.fm or
Wikipedia).
"""

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtWidgets import QMenu, QToolTip

from src.artist_info import ArtistInfoService
from src.elided_label import ElidedLabel
from src.i18n import tr
from src.library_groups import TrackGroup
from src.same_name import identity, split_identity
from src.subsonic import SubsonicService, SubsonicSong, match_key
from src.subsonic_view import where_is, where_text
from src.tile_rows import (
    DETAIL_PART,
    MORE_PART,
    TILE_COVER_SIDE,
    TILES,
    TILES_ROLE,
    Tile,
    TileRowDelegate,
    add_heading,
    add_more,
    add_tiles,
)
from src.track_list import TrackListModel

ABOUT_LINES = 4


class SuggestionsTab(QObject):
    """The tab in player.ui. main.py fills it (show) and does what the buttons ask."""

    play_next = Signal(list)  # library rows
    add_to_queue = Signal(list)  # library rows
    download = Signal(list)  # SubsonicSongs
    refresh_requested = Signal()
    open_album = Signal(int)  # a library row, whose album to show
    open_artist = Signal(int, str)  # a library row and which artist of it to show: a go_to field
    open_server_artist = Signal(object)  # a SubsonicSong, whose artist to show

    def __init__(self, w, library: TrackListModel, subsonic: SubsonicService,
                 artists: ArtistInfoService, cover_of: Callable[[int], QImage | None],
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.w = w
        self._library = library
        self._subsonic = subsonic
        self._artists = artists
        self._albums: list[tuple[int, TrackGroup]] = []  # (years ago, album), see on_this_day
        self._source_url = ""
        self._rows: list[int] = []
        self._songs: list[SubsonicSong] = []
        self.dismissed: set[str] = set()  # match_keys the user said no to, this session
        self._downloading: set[str] = set()  # server songs on their way, by id
        self._cover_of = cover_of  # a library row's cover in full, which takes a moment
        self._covers_wanted: dict[str, int] = {}  # tile cover -> library row, still to read
        self._covers_read: set[str] = set()
        self._cover_timer = QTimer(self)
        self._cover_timer.setInterval(15)  # one at a time, so nothing stutters
        self._cover_timer.timeout.connect(self._read_cover)
        self._expanded: set[str] = set()  # the sections shown in full
        self._pressed: tuple[int, int] | None = None

        view = w.suggestionsList
        self._delegate = TileRowDelegate(view)
        self._delegate.plain_names = True
        self._chosen_keys: list[tuple[str, int]] = self._delegate.chosen
        view.setItemDelegate(self._delegate)
        view.setMouseTracking(True)
        view.viewport().setMouseTracking(True)
        view.viewport().installEventFilter(self)
        self._about_text = ElidedLabel(w.suggestionsAboutText, max_lines=ABOUT_LINES)
        w.suggestionsAboutSource.clicked.connect(
            lambda _checked=False: QDesktopServices.openUrl(QUrl(self._source_url))
        )
        artists.artist_updated.connect(self._on_artist)
        view.customContextMenuRequested.connect(self._show_menu)
        w.suggestionsRefresh.clicked.connect(lambda _checked=False: self.refresh_requested.emit())
        w.suggestionsPlayNext.clicked.connect(lambda _checked=False: self._queue(True))
        w.suggestionsQueue.clicked.connect(lambda _checked=False: self._queue(False))
        w.suggestionsDownload.clicked.connect(lambda _checked=False: self._download())
        w.suggestionsDismiss.clicked.connect(lambda _checked=False: self._dismiss())
        subsonic.cover_ready.connect(self._on_cover)
        self._update_buttons()
        self._show_about()

    # ----- what is shown -----

    def set_status(self, text: str) -> None:
        self.w.suggestionsStatus.setText(text)

    def show(self, rows: list[int], songs: list[SubsonicSong]) -> None:
        """New suggestions: library rows first, then songs from the server."""
        if list(songs) != self._songs:  # the numbers are other songs' from here on
            self._chosen_keys[:] = [key for key in self._chosen_keys if key[0] != "server"]
        self._rows = [row for row in rows if self._library.info(row) is not None]
        self._songs = list(songs)
        view = self.w.suggestionsList
        scroll = view.verticalScrollBar().value()
        self._delegate.hover(view, None)
        view.clear()
        albums = [
            self._library_tile(
                ("album", index), album.name, tr("%n year(s) ago", "", years), album.artist, album.rows[0]
            ) for index, (years, album) in enumerate(self._albums)
        ]
        library = []
        for row in self._rows:
            info = self._library.info(row)
            library.append(self._library_tile(("library", row), info.title, "", info.artist, row))
        server = []
        for index, song in enumerate(self._songs):
            server.append(Tile(
                ("server", index), song.title, song.artist or where_text(where_is(song, False), song),
                f"server {song.cover}" if song.cover else "", ("artist", "server", index) if song.artist else None,
                icon="eighth-notes.svg",
            ))
            self._subsonic.fetch_cover(song.cover, TILE_COVER_SIDE)
        self._section("albums", tr("On this day"), albums)
        self._section("library", tr("From your library"), library)
        self._section("server", tr("To download"), server)
        shown = {tile.what for tile in albums + library + server}
        self._chosen_keys[:] = [key for key in self._chosen_keys if key in shown]
        view.verticalScrollBar().setValue(scroll)
        if not self._rows and not self._songs:
            self.set_status(tr("Nothing to suggest yet. Play a few songs first."))
        else:
            self.set_status("")
        self._update_buttons()
        self._show_about()

    def show_albums(self, albums: list[tuple[int, TrackGroup]]) -> None:
        """The albums released on today's date, as (years ago, album)."""
        if albums != self._albums:
            self._chosen_keys[:] = [key for key in self._chosen_keys if key[0] != "album"]
            status = self.w.suggestionsStatus.text()
            self._albums = albums
            self.show(self._rows, self._songs)
            self.set_status(status)

    def _section(self, name: str, heading: str, tiles: list[Tile]) -> None:
        if not tiles:
            return
        view = self.w.suggestionsList
        add_heading(view, heading)
        shown = tiles if name in self._expanded else tiles[:TILES]
        for start in range(0, len(shown), TILES):
            add_tiles(view, shown[start:start + TILES])
        if len(tiles) > TILES:
            if name in self._expanded:
                text = tr("Show fewer")
            elif name == "albums":
                text = tr("Show all %n album(s)", "", len(tiles))
            else:
                text = tr("Show all %n song(s)", "", len(tiles))
            add_more(view, text, name)

    def _library_tile(self, key: tuple[str, int], name: str, note: str, artist: str, row: int) -> Tile:
        info = self._library.info(row)
        cover = f"library {info.cover_key}" if info is not None and info.cover_key else ""
        if cover and cover not in self._covers_read:
            # The small one the lists have, until the one in the file has been read.
            image = self._library.data(self._library.index(row, 0), TrackListModel.CoverRole)
            if isinstance(image, QImage) and not image.isNull():
                self._delegate.set_cover(cover, image)
            self._covers_wanted[cover] = row
            self._cover_timer.start()
        detail = " · ".join(part for part in (note, artist) if part)
        return Tile(key, name, detail, cover, ("artist", "library", row, key[0]) if artist else None,
                    icon="disc.svg" if key[0] == "album" else "eighth-notes.svg")

    def _read_cover(self) -> None:
        if not self._covers_wanted:
            self._cover_timer.stop()
            return
        if not self.w.suggestionsList.isVisible():
            return  # not before anybody sees them
        cover, row = self._covers_wanted.popitem()
        self._covers_read.add(cover)
        info = self._library.info(row)
        if info is None or cover != f"library {info.cover_key}":
            return  # the library has changed meanwhile
        image = self._cover_of(row)
        if image is not None and not image.isNull():
            self._delegate.set_cover(cover, image)
            self.w.suggestionsList.viewport().update()

    def _on_cover(self, cover: str, data) -> None:
        if not data or not any(song.cover == cover for song in self._songs):
            return
        image = QImage.fromData(data)
        if not image.isNull():
            self._delegate.set_cover(f"server {cover}", image)
            self.w.suggestionsList.viewport().update()

    # ----- who it is by -----

    def _chosen_artist(self) -> str:
        """The identity (see same_name.py) of who the chosen entry is by."""
        if len(self._chosen_keys) != 1:
            return ""
        kind, index = self._chosen_keys[0]
        if kind == "album":
            album = self._albums[index][1]
            info = self._library.info(album.rows[0])
            same = info is not None and info.album_artist == album.artist
            return identity(album.artist, info.album_artist_id if same else "")
        if kind == "library":
            info = self._library.info(index)
            return identity(info.artist, info.artist_id) if info is not None else ""
        return self._songs[index].artist if index < len(self._songs) else ""

    def _show_about(self) -> None:
        w = self.w
        name = self._chosen_artist()
        text = self._artists.description(name) if name else ""
        self._source_url = self._artists.source_url(name) if text else ""
        w.suggestionsAbout.setVisible(bool(text))
        w.suggestionsAboutName.setText(split_identity(name)[0])
        w.suggestionsAboutSource.setVisible(bool(self._source_url))
        self._about_text.set_text(text)

    def _on_artist(self, name: str) -> None:
        if name.casefold() == self._chosen_artist().casefold():
            self._show_about()

    # ----- what is chosen -----

    def _chosen(self) -> tuple[list[int], list[SubsonicSong]]:
        rows, songs = [], []
        for kind, index in self._chosen_keys:
            if kind == "album":
                rows.extend(self._albums[index][1].rows)
            elif kind == "library":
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
        w.suggestionsDismiss.setEnabled(any(kind != "album" for kind, _index in self._chosen_keys))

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
        _rows, songs = self._chosen()
        rows = [index for kind, index in self._chosen_keys if kind == "library"]  # albums stay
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
        self._chosen_keys.clear()
        self.show(
            [row for row in self._rows if row not in gone_rows],
            [song for song in self._songs if song.id not in gone_ids],
        )

    def _activate(self, key: tuple[str, int]) -> None:
        """A double-click: queue it, or download it first."""
        kind, index = key
        if kind == "album":
            self.add_to_queue.emit(list(self._albums[index][1].rows))
        elif kind == "library":
            self.add_to_queue.emit([index])
            self._take_out([index], [])
        elif kind == "server" and index < len(self._songs):
            song = self._songs[index]
            if song.id not in self._downloading:
                self._downloading.add(song.id)
                self.download.emit([song])
                self.set_status(tr("Downloading %n song(s)…", "", len(self._downloading)))

    def _choose(self, key: tuple[str, int] | None, add: bool = False) -> None:
        """Choose a tile (with `add`, or leave it out again, besides the others)."""
        if add and key is not None:
            if key in self._chosen_keys:
                self._chosen_keys.remove(key)
            else:
                self._chosen_keys.append(key)
        else:
            self._chosen_keys[:] = [key] if key is not None else []
        self.w.suggestionsList.viewport().update()
        self._update_buttons()
        self._show_about()

    # ----- the mouse -----

    def _is_tile(self, link: tuple[int, int]) -> bool:
        return link[1] < TILES and bool(self.w.suggestionsList.item(link[0]).data(TILES_ROLE))

    def _open_link(self, link: tuple[int, int], target) -> None:
        if link[1] == MORE_PART:
            self._expanded.symmetric_difference_update({target})
            self.show(self._rows, self._songs)
        elif target[1] == "library":
            self.open_artist.emit(target[2], "album_artist" if target[3] == "album" else "artist")
        elif target[2] < len(self._songs):
            self.open_server_artist.emit(self._songs[target[2]])

    def eventFilter(self, watched, event) -> bool:
        view = self.w.suggestionsList
        if watched is not view.viewport():
            return False
        kind = event.type()
        if kind == QEvent.Type.Resize:
            view.scheduleDelayedItemsLayout()  # the tiles are as wide as fits
        elif kind == QEvent.Type.Leave:
            self._delegate.hover(view, None)
        elif kind == QEvent.Type.MouseMove:
            link = self._delegate.link_at(view, event.position().toPoint())
            self._delegate.hover(view, link[0] if link is not None else None)
        elif kind == QEvent.Type.ToolTip:
            return self._show_tip(event)
        elif kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            link = self._delegate.link_at(view, event.position().toPoint())
            self._pressed = None
            if link is None:
                self._choose(None)
            elif self._is_tile(link[0]):
                self._choose(link[1], bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier))
            else:
                self._pressed = link[0]
            return True
        elif kind == QEvent.Type.MouseButtonRelease and self._pressed is not None:
            pressed, self._pressed = self._pressed, None
            link = self._delegate.link_at(view, event.position().toPoint())
            if link is not None and link[0] == pressed:
                self._open_link(*link)
            return True
        elif kind == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
            link = self._delegate.link_at(view, event.position().toPoint())
            if link is not None and self._is_tile(link[0]):
                self._activate(link[1])
            return True
        return False

    def _show_tip(self, event) -> bool:
        """A tile's whole name and details, which may be cut off in it."""
        view = self.w.suggestionsList
        link = self._delegate.link_at(view, event.pos())
        tiles = view.item(link[0][0]).data(TILES_ROLE) if link is not None else None
        if not tiles:
            return False  # the list's own
        tile = tiles[link[0][1] % DETAIL_PART]
        lines = [tile.name, tile.detail]
        kind, index = tile.what
        if kind == "library" and (info := self._library.info(index)) is not None:
            lines.append(info.album)
        elif kind == "server" and index < len(self._songs):
            song = self._songs[index]
            lines += [song.album, where_text(where_is(song, False), song)]
        QToolTip.showText(event.globalPos(), "\n".join(line for line in lines if line), view)
        return True

    def _show_menu(self, position: QPoint) -> None:
        view = self.w.suggestionsList
        link = self._delegate.link_at(view, position)
        if link is None or link[0][1] == MORE_PART:
            return
        (row, part), _target = link
        tile = view.item(row).data(TILES_ROLE)[part % DETAIL_PART]
        if tile.what not in self._chosen_keys:
            self._choose(tile.what)
        menu = QMenu(view)
        w = self.w
        for button in (w.suggestionsPlayNext, w.suggestionsQueue, w.suggestionsDownload, w.suggestionsDismiss):
            action = menu.addAction(button.icon(), button.text())
            action.setEnabled(button.isEnabled())
            action.triggered.connect(lambda _checked=False, b=button: b.click())
        menu.addSeparator()
        kind, index = tile.what
        if kind != "server":
            song = self._albums[index][1].rows[0] if kind == "album" else index
            album = menu.addAction(tr("Show Album"))
            album.setEnabled(bool(self._library.info(song) and self._library.info(song).album))
            album.triggered.connect(lambda _checked=False: self.open_album.emit(song))
        if tile.link is not None:
            menu.addAction(tr("Show Artist")).triggered.connect(
                lambda _checked=False, t=tile.link: self._open_link((row, part), t)
            )
        menu.exec(view.mapToGlobal(position))
