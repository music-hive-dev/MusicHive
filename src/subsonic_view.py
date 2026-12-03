"""The Subsonic tab: search and browse the server (and, through octo-fiesta,
streaming services), have the server download songs, play them from it, or import
them into the library. Also the party's way to the server (SubsonicPartySource).

Artists and albums have pages of their own: their names are links wherever they
stand, and Back returns to the page before.
"""

import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QEvent, QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QListWidgetItem, QMenu, QStyle

from src import theme
from src.artist_info import ArtistInfoService
from src.elided_label import ElidedLabel
from src.formatting import format_time
from src.header_box import HeaderBox, rounded_pixmap
from src.i18n import tr
from src.party import Guest, PartyError
from src.playlist_models import make_square_icon
from src.podcast_view import (
    ID_ROLE,
    LINES_ROLE,
    ROW_PADDING,
    TEXT_GAP,
    square_pixmap,
)
from src.subsonic import (
    SubsonicAlbum,
    SubsonicArtist,
    SubsonicError,
    SubsonicService,
    SubsonicSong,
    match_key,
    provider_name,
)
from src.tile_rows import (
    MORE_ROLE,
    TILE_COVER_SIDE,
    TILES,
    TILES_ROLE,
    Tile,
    TileRowDelegate,
    add_heading,
    add_more,
    add_tiles,
)

COVER_SIDE = 96  # pixels asked of the server for a result's cover
HEADER_SIDE = 300  # and for the picture of an artist's or album's page
ICON_SIDE = 48
PAGES_KEPT = 50  # to go back to
COVER_ROLE = ID_ROLE + 10  # a row's cover id, to put its picture in when it comes
TITLE_LINK_ROLE = ID_ROLE + 11  # what a click on the row's title opens, or None
LINKS_ROLE = ID_ROLE + 12  # the second line's parts: [(text, what a click opens or None)]
SEPARATOR = " · "


# Where a song is, for the label on each result. The guests' phones colour them.
IN_LIBRARY, ON_SERVER, STREAMING = "library", "server", "stream"


def where_text(where: str, item: SubsonicSong | SubsonicAlbum | None = None) -> str:
    if where == IN_LIBRARY:
        return tr("In your library")
    if where == STREAMING and item is not None:
        return tr("From {service}").format(service=provider_name(item.provider))
    return tr("On the server")


def where_is(item: SubsonicSong | SubsonicAlbum | SubsonicArtist, in_library: bool) -> str:
    if in_library:
        return IN_LIBRARY
    return STREAMING if item.external else ON_SERVER


def featured_artists(artists: list[SubsonicArtist], played: list[SubsonicAlbum]) -> list[SubsonicArtist]:
    """The artists for the start page's row: those of the albums played most first."""
    by_id = {artist.id: artist for artist in artists}
    ids = dict.fromkeys([album.artist_id for album in played if album.artist_id in by_id])
    ids.update(dict.fromkeys(by_id))
    return [by_id[artist_id] for artist_id in list(ids)[:TILES]]


class LinkRowDelegate(TileRowDelegate):
    """Rows whose artist and album names are links: underlined under the mouse (the
    title is part -1). Also rows of tiles."""

    @classmethod
    def _parts(cls, rect: QRect, side: int, font: QFont, index) -> list[tuple[int, QRect, object]]:
        if index.data(TILES_ROLE) or index.data(MORE_ROLE) is not None:
            return super()._parts(rect, side, font, index)
        left = rect.left() + ROW_PADDING + side + TEXT_GAP
        right = rect.right() - ROW_PADDING
        top, middle = rect.top() + ROW_PADDING, rect.top() + ROW_PADDING + side // 2
        found = []
        target = index.data(TITLE_LINK_ROLE)
        if target is not None:
            bold = QFont(font)
            bold.setBold(True)
            metrics = QFontMetrics(bold)
            width = min(metrics.horizontalAdvance((index.data(LINES_ROLE) or [""])[0]), right - left + 1)
            found.append((-1, QRect(left, top + side // 2 - metrics.height(), width, metrics.height()), target))
        metrics = QFontMetrics(font)
        x = left
        for number, (text, target) in enumerate(index.data(LINKS_ROLE) or []):
            width = metrics.horizontalAdvance(text)
            if target is not None and x < right:
                found.append((number, QRect(x, middle, min(width, right - x), metrics.height()), target))
            x += width + metrics.horizontalAdvance(SEPARATOR)
        return found

    def paint(self, painter: QPainter, option, index) -> None:
        super().paint(painter, option, index)
        if index.data(TILES_ROLE) or index.data(MORE_ROLE) is not None:
            return
        if self.hovered is None or self.hovered[0] != index.row():
            return
        for part, box, _target in self._parts(
            option.rect, option.decorationSize.height(), option.font, index
        ):
            if part == self.hovered[1]:
                selected = bool(option.state & QStyle.StateFlag.State_Selected)
                painter.save()
                painter.setPen(QColor(theme.on_highlight() if selected else theme.colour(theme.TEXT)))
                painter.drawLine(box.left(), box.bottom(), box.right(), box.bottom())
                painter.restore()


@dataclass
class Page:
    """What the tab shows, or showed: the start page, a search, an artist or an album."""

    title: str = ""  # the line above the list, where there is no header
    sections: list[tuple[str, list]] = field(default_factory=list)  # (heading, items)
    artist: SubsonicArtist | None = None  # an artist's page
    album: SubsonicAlbum | None = None  # an album's page
    is_search: bool = False
    is_home: bool = False  # the start page
    all_albums: bool = False  # an artist's page with nothing but every album
    artists: list[SubsonicArtist] = field(default_factory=list)  # all of them (start page)
    loading: bool = True
    failed: bool = False
    scroll: int = 0

    def add(self, heading: str, items: list) -> None:
        if items:
            self.sections.append((heading, items))


@dataclass
class More:
    """What the text below a row of tiles opens: all of them, as a list."""

    heading: str
    items: list
    artist: SubsonicArtist | None = None  # whose albums they are


class SubsonicTab(QObject):
    """The tab in player.ui. main.py plays songs and adds imported ones to the library."""

    play_song = Signal(object)  # a SubsonicSong, to play from the server
    songs_imported = Signal(object, object)  # library root, [(ScannedTrack, covers)]
    open_settings = Signal()

    def __init__(
        self,
        w,
        service: SubsonicService,
        library_root: Callable[[], Path | None],
        in_library: Callable[[SubsonicSong], int],
        other_spellings: Callable[[str], list[str]] | None = None,
        artists: ArtistInfoService | None = None,
        identity_of: Callable[[str, str], str] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.w = w
        # A long search or album name is cut off with "…" rather than widening the window.
        self._title = ElidedLabel(w.subsonicTitle, max_lines=1, hide_when_empty=False)
        self._title.set_text(w.subsonicTitle.text())
        self.service = service
        self._library_root = library_root
        self._in_library = in_library  # the library's row of a server song, or -1
        # The searched names written another way, as the library's songs have them
        # (the tag editor's Localised tab): the server is asked for those too.
        self._other_spellings = other_spellings
        self._artists = artists  # descriptions and pictures of artists
        self._identity_of = identity_of  # (name, MusicBrainz ID) -> identity (same_name.py)
        self._page = Page(loading=False)
        self._history: list[Page] = []
        self._items: list = []  # what the rows stand for
        self._waiting: dict[int, Callable[[object, str], None]] = {}  # request -> what then
        self._jobs: dict[int, tuple[str, object]] = {}  # job -> (kind, what)
        self._next_job = 0
        self._pressed: tuple[int, int] | None = None  # the link the mouse went down on
        self._opened_at = QElapsedTimer()  # when a link was last clicked
        self._header_side = 0  # how large the header's picture is, to keep the best
        self._icons: dict[str, QIcon] = {}
        self._tile_chosen: SubsonicAlbum | None = None  # while its menu is open
        self._tiles_asked: dict[str, bool] = {}  # covers asked for: whether an artist's

        self._import_tip = w.subsonicImport.toolTip()  # as player.ui has it
        view = w.subsonicResults
        self._delegate = LinkRowDelegate(view)
        view.setItemDelegate(self._delegate)
        view.setMouseTracking(True)
        view.viewport().setMouseTracking(True)
        view.viewport().installEventFilter(self)
        view.itemDoubleClicked.connect(self._on_double_clicked)
        view.itemSelectionChanged.connect(self._update_buttons)
        view.customContextMenuRequested.connect(self._show_menu)
        # Covers are asked for as their rows come into view.
        self._covers_soon = QTimer(self)
        self._covers_soon.setSingleShot(True)
        self._covers_soon.setInterval(60)
        self._covers_soon.timeout.connect(self._fetch_visible_covers)
        view.verticalScrollBar().valueChanged.connect(lambda _value: self._covers_soon.start())
        view.verticalScrollBar().rangeChanged.connect(lambda _low, _high: self._covers_soon.start())

        self._header = HeaderBox(w.subsonicHeaderBox, w.subsonicHeaderIcon)
        self._header_name = ElidedLabel(w.subsonicHeaderName, max_lines=1)
        self._header_artist = ElidedLabel(w.subsonicHeaderArtist, max_lines=1, as_wide_as_text=True)
        self._header_text = ElidedLabel(
            w.subsonicHeaderText, max_lines=4, fit_beside=w.subsonicHeaderIcon
        )
        w.subsonicHeaderArtist.installEventFilter(self)
        w.subsonicHeaderBox.hide()
        w.subsonicBrowsePage.installEventFilter(self)  # shown: time for the start page
        if artists is not None:
            artists.artist_updated.connect(self._on_artist_updated)

        w.subsonicSearch.returnPressed.connect(self.search)
        w.subsonicSearchButton.clicked.connect(lambda _checked=False: self.search())
        w.subsonicBackButton.clicked.connect(lambda _checked=False: self._back())
        w.subsonicBackButton.hide()
        w.subsonicHomeButton.clicked.connect(lambda _checked=False: self._open_home())
        w.subsonicDownload.clicked.connect(lambda _checked=False: self.download_selected())
        w.subsonicDownloadPlay.clicked.connect(lambda _checked=False: self.play_selected())
        w.subsonicImport.clicked.connect(lambda _checked=False: self.import_selected())
        w.subsonicSetupButton.clicked.connect(lambda _checked=False: self.open_settings.emit())
        service.answered.connect(self._on_answered)
        service.cover_ready.connect(self._on_cover)
        service.job_done.connect(self._on_job_done)
        self._config = service.client.config
        self.refresh()

    # ----- the page -----

    def refresh(self) -> None:
        """The server settings changed: show the pages, or how to connect."""
        w = self.w
        if self.service.client.config != self._config:  # another server: nothing here is its
            self._config = self.service.client.config
            self._history.clear()
            self._waiting.clear()
            self._icons.clear()
            self._delegate.covers.clear()
            self._tiles_asked.clear()
            self._page = Page(loading=False)
            self._render()
            if w.subsonicBrowsePage.isVisible():
                self._open_home()
        w.subsonicPages.setCurrentWidget(
            w.subsonicBrowsePage if self.service.configured else w.subsonicSetupPage
        )
        self._update_buttons()

    def _set_status(self, text: str) -> None:
        self.w.subsonicStatus.setText(text)
        self.w.subsonicStatus.setToolTip(text)

    def _show_jobs(self) -> None:
        """How many downloads and imports are still going."""
        downloads = sum(1 for kind, _what in self._jobs.values() if kind in ("server", "play"))
        imports = sum(1 for kind, _what in self._jobs.values() if kind == "import")
        parts = []
        if downloads:
            parts.append(tr("Downloading %n on the server…", "", downloads))
        if imports:
            parts.append(tr("Importing %n…", "", imports))
        self._set_status(SEPARATOR.join(parts))

    # ----- asking the server -----

    def _ask(self, work: Callable, then: Callable[[object, str], None]) -> None:
        """Run work(client) in the background, then call then(result, error)."""
        self._waiting[self.service.ask(work)] = then

    def _on_answered(self, request: int, result, error: str) -> None:
        then = self._waiting.pop(request, None)
        if then is not None:
            then(result, error)

    # ----- going from page to page -----

    def _open(self, page: Page) -> None:
        """Show another page; Back returns to the one shown now."""
        self._page.scroll = self.w.subsonicResults.verticalScrollBar().value()
        # A search takes the place of the one before it: typing on searches again and again.
        follows = page.is_search and self._page.is_search
        if (self._page.sections or self._page.loading) and not follows:
            self._history.append(self._page)
            del self._history[:-PAGES_KEPT]
        self._page = page
        self._set_status("")
        self._show_jobs()
        self._render()

    def _back(self) -> None:
        if self._history:
            self._page = self._history.pop()
            self._render()
            # Once the rows are laid out, or the list is too short to scroll.
            page = self._page
            QTimer.singleShot(0, lambda: self._scroll_back(page))

    def _scroll_back(self, page: Page) -> None:
        if page is self._page:
            self.w.subsonicResults.verticalScrollBar().setValue(page.scroll)

    def _arrived(self, page: Page, error: str = "") -> None:
        """A page's answer is there (or is not coming)."""
        page.loading = False
        if error:
            page.failed = True
            page.title = error
        if page is self._page:
            scroll = self.w.subsonicResults.verticalScrollBar().value()
            self._render()
            self.w.subsonicResults.verticalScrollBar().setValue(scroll)

    def _open_home(self) -> None:
        """The start page: rows of albums and artists, each with the way to more."""
        page = Page(title=tr("Asking the server…"), is_home=True)
        self._open(page)

        def show(result, error: str) -> None:
            if not error:
                lists, page.artists = result
                page.add(tr("Recently added"), lists["newest"])
                page.add(tr("Recently played"), lists["recent"])
                page.add(tr("Most played"), lists["frequent"])
                page.add(tr("Artists"), featured_artists(page.artists, lists["frequent"]))
                page.add(tr("Random albums"), lists["random"])
                page.title = "" if page.sections else tr("The server has no music yet")
            self._arrived(page, error)

        self._ask(lambda client: client.start_page(), show)

    def search(self) -> None:
        text = self.w.subsonicSearch.text().strip()
        if not text:
            return
        also = self._other_spellings(text) if self._other_spellings is not None else []
        page = Page(title=tr("Searching for “{text}”…").format(text=text), is_search=True)
        self._open(page)

        def show(result, error: str) -> None:
            if not error:
                artists, albums, songs = result
                page.add(tr("Artists"), artists)
                page.add(tr("Albums"), albums)
                page.add(tr("Songs"), songs)
                found = tr("Results for “{text}”") if page.sections else tr("Nothing found for “{text}”")
                page.title = found.format(text=text)
            self._arrived(page, error)

        self._ask(lambda client: client.search_everything(text, also), show)

    def _open_artist(self, artist: SubsonicArtist) -> None:
        page = Page(artist=artist)
        self._open(page)

        def show(result, error: str) -> None:
            if error:
                self._arrived(page, error)
                return
            page.artist, albums, songs = result
            page.add(tr("Albums"), albums)  # first: the songs would push them out of sight
            page.add(tr("Popular songs"), songs)
            self._arrived(page)
            # Servers ask the internet for these, which can take a while.
            self._ask(lambda client: client.similar_artists(page.artist.id), show_similar)

        def show_similar(result, error: str) -> None:
            if not error and result:
                heading = tr("Similar artists")
                page.add(heading, result)
                if page is self._page:  # added below, so what is chosen stays chosen
                    add_heading(self.w.subsonicResults, heading)
                    for similar in result:
                        self._add_artist(similar)
                    self._covers_soon.start()

        self._ask(lambda client: client.artist_page(artist.id, artist.name), show)

    def open_artist_of(self, song: SubsonicSong) -> None:
        """Show a song's artist (asked for from another tab)."""
        self._open_artist(SubsonicArtist(song.artist_id, song.artist))

    def _open_album(self, album: SubsonicAlbum) -> None:
        page = Page(album=album)
        self._open(page)

        def show(result, error: str) -> None:
            if not error:
                page.album, songs = result
                page.add("", songs)
            self._arrived(page, error)

        self._ask(lambda client: client.album_page(album.id, album), show)

    def _open_more(self, more: More) -> None:
        """Everything a row of tiles is the beginning of, as a list."""
        if more.artist is not None:
            page = Page(artist=more.artist, all_albums=True, loading=False)
            page.add(more.heading, more.items)
        else:
            page = Page(title=more.heading, loading=False)
            page.add("", more.items)
        self._open(page)

    def _open_link(self, target) -> None:
        self._opened_at.start()
        if isinstance(target, More):
            self._open_more(target)
        if isinstance(target, SubsonicArtist):
            self._open_artist(target)
        elif isinstance(target, SubsonicAlbum):
            self._open_album(target)

    # ----- showing a page -----

    @staticmethod
    def _artist_link(artist_id: str, name: str) -> SubsonicArtist | None:
        return SubsonicArtist(artist_id, name) if name else None

    def _render(self) -> None:
        page = self._page
        w = self.w
        self._delegate.hovered = None
        w.subsonicResults.viewport().unsetCursor()
        w.subsonicBackButton.setVisible(bool(self._history))
        self._items = []
        view = w.subsonicResults
        view.clear()
        for heading, items in page.sections:
            if heading:
                add_heading(self.w.subsonicResults, heading)
            if page.is_home or (
                page.artist is not None and not page.all_albums and isinstance(items[0], SubsonicAlbum)
            ):
                self._add_tiles(heading, items, page)
                continue
            for item in items:
                if isinstance(item, SubsonicArtist):
                    self._add_artist(item)
                elif isinstance(item, SubsonicAlbum):
                    self._add_album(item, page)
                else:
                    self._add_song(item, page)
        self._show_header()
        if page.artist is not None or page.album is not None:
            if page.failed:
                self._title.set_text(page.title)
            elif page.loading:
                self._title.set_text(tr("Asking the server…"))
            else:
                self._title.set_text("" if page.sections else tr("Nothing here"))
        else:
            self._title.set_text(page.title)
        w.subsonicTitle.setVisible(bool(self._title.text()))
        self._update_buttons()
        self._covers_soon.start()

    def _tile(self, item, page: Page) -> Tile:
        if isinstance(item, SubsonicArtist):
            count = tr("%n album(s)", "", item.album_count) if item.album_count else ""
            return Tile(item, item.name, count, item.cover, circle=True, icon="user.svg")
        if page.is_home:  # whose it is says more than where: all of these are on the server
            link = self._artist_link(item.artist_id, item.artist)
            return Tile(item, item.name, item.artist, item.cover, link)
        where = where_text(where_is(item, False), item)
        return Tile(item, item.name, SEPARATOR.join(p for p in (item.year, where) if p), item.cover)

    def _add_tiles(self, heading: str, items: list, page: Page) -> None:
        """The first few albums or artists side by side, and the way to the rest."""
        view = self.w.subsonicResults
        add_tiles(view, [self._tile(item, page) for item in items[:TILES]])
        if isinstance(items[0], SubsonicArtist):
            items = page.artists
            text = tr("Show all %n artist(s)", "", len(items))
        elif page.is_home:
            text = tr("Show more")
        else:
            text = tr("Show all %n album(s)", "", len(items))
        if len(items) > TILES:
            add_more(view, text, More(heading, items, page.artist))

    def _add_artist(self, artist: SubsonicArtist) -> None:
        count = tr("%n album(s)", "", artist.album_count) if artist.album_count else ""
        where = where_text(where_is(artist, False), artist)
        self._add_row(artist.name, [(where, None), (count, None)], artist, artist.cover, artist)

    def _add_album(self, album: SubsonicAlbum, page: Page) -> None:
        count = tr("%n song(s)", "", album.song_count) if album.song_count else ""
        here = page.artist is not None and page.artist.name.casefold() == album.artist.casefold()
        self._add_row(album.name, [
            (where_text(where_is(album, False), album), None),
            ("" if here else album.artist, self._artist_link(album.artist_id, album.artist)),
            (album.year, None), (count, None),
        ], album, album.cover, album)

    def _add_song(self, song: SubsonicSong, page: Page) -> None:
        length = format_time(song.duration_s * 1000) if song.duration_s else ""
        where = where_text(where_is(song, self._in_library(song) >= 0), song)
        title, album = song.title, song.album
        if page.album is not None:
            album = ""  # it is the album's own page
            title = f"{song.track}. {title}" if song.track else title
        link = SubsonicAlbum(
            song.album_id, song.album, song.artist, song.year, 0, song.cover, song.artist_id
        ) if song.album_id else None
        self._add_row(title, [
            (where, None), (song.artist, self._artist_link(song.artist_id, song.artist)),
            (album, link), (length, None),
        ], song, song.cover, None)

    def relabel(self) -> None:
        """The library changed (new tags, new songs): say again where each result is."""
        if self._page.sections:
            scroll = self.w.subsonicResults.verticalScrollBar().value()
            self._render()
            self.w.subsonicResults.verticalScrollBar().setValue(scroll)

    def _add_row(self, title: str, parts: list, what, cover: str, title_link) -> None:
        parts = [(text, target) for text, target in parts if text]
        second = SEPARATOR.join(text for text, _target in parts)
        name = "user.svg" if isinstance(what, SubsonicArtist) else "eighth-notes.svg"
        if name not in self._icons:
            self._icons[name] = QIcon(str(theme.asset_path(name)))
        item = QListWidgetItem(self._icons[name], title)
        item.setData(LINES_ROLE, [title, second])
        item.setData(ID_ROLE, len(self._items) + 1)  # never 0, which a heading has none of
        item.setData(COVER_ROLE, cover)
        item.setData(TITLE_LINK_ROLE, title_link)
        item.setData(LINKS_ROLE, parts)
        item.setToolTip(f"{title}\n{second}")
        self._items.append(what)
        self.w.subsonicResults.addItem(item)

    def _item(self, row: QListWidgetItem):
        number = row.data(ID_ROLE)
        return self._items[number - 1] if number and number <= len(self._items) else None

    # ----- covers -----

    def _fetch_visible_covers(self) -> None:
        view = self.w.subsonicResults
        if not view.isVisible():
            return
        height = view.viewport().height()
        for number in range(view.count()):
            row = view.item(number)
            box = view.visualItemRect(row)
            if box.top() > height:
                break
            if box.bottom() >= 0:
                for tile in row.data(TILES_ROLE) or []:
                    if tile.cover and tile.cover not in self._tiles_asked:
                        self._tiles_asked[tile.cover] = tile.circle
                        self.service.fetch_cover(tile.cover, TILE_COVER_SIDE)
            if box.bottom() >= 0 and row.data(COVER_ROLE):
                cover = row.data(COVER_ROLE)
                row.setData(COVER_ROLE + 100, cover)
                row.setData(COVER_ROLE, "")  # asked for
                self.service.fetch_cover(cover, COVER_SIDE)

    def _on_cover(self, cover: str, data) -> None:
        if not data:
            return
        image = QImage.fromData(data)
        if image.isNull():
            return
        if cover in self._tiles_asked:
            self._delegate.set_cover(cover, image, self._tiles_asked[cover])
            self.w.subsonicResults.viewport().update()
        view = self.w.subsonicResults
        icons: dict[bool, QIcon] = {}
        for number in range(view.count()):
            row = view.item(number)
            if row.data(COVER_ROLE + 100) != cover:
                continue
            is_artist = isinstance(self._item(row), SubsonicArtist)
            if is_artist not in icons:
                pixmap = square_pixmap(image, ICON_SIDE, rounded=not is_artist)
                icons[is_artist] = QIcon(rounded_pixmap(pixmap, circle=True) if is_artist else pixmap)
            row.setIcon(icons[is_artist])
        of = self._page.artist or self._page.album
        if of is not None and of.cover == cover and image.width() > self._header_side:
            self._header_side = image.width()
            self._set_header_picture(image)

    # ----- the header of an artist or album -----

    def _set_header_picture(self, image: QImage) -> None:
        self._header.set_picture(
            QPixmap.fromImage(make_square_icon(image)), image, circle=self._page.artist is not None
        )

    def _identity(self, artist: SubsonicArtist) -> str:
        return self._identity_of(artist.name, artist.mbid) if self._identity_of else artist.name

    def _show_header(self) -> None:
        page, w = self._page, self.w
        of = page.artist or page.album
        w.subsonicHeaderBox.setVisible(of is not None)
        if of is None:
            return
        self._header_side = 0
        self._header.set_picture(
            QIcon(str(theme.asset_path("user.svg" if page.artist else "disc.svg"))).pixmap(128, 128), None
        )
        self._header_name.set_text(of.name)
        where = where_text(where_is(of, False), of)
        if page.album is not None:
            songs = [s for _heading, items in page.sections for s in items]
            seconds = sum(song.duration_s for song in songs)
            self._header_artist.set_text(page.album.artist)
            self._header_text.set_text("")
            w.subsonicHeaderInfo.setText(SEPARATOR.join(p for p in (
                where, page.album.year, tr("%n song(s)", "", len(songs)) if songs else "",
                format_time(seconds * 1000) if seconds else "",
            ) if p))
        else:
            self._header_artist.set_text("")
            w.subsonicHeaderInfo.setText(where)
            self._show_about()
        if of.cover:
            self.service.fetch_cover(of.cover, HEADER_SIDE)

    def _show_about(self) -> None:
        """The artist's description, and a picture where the server has none."""
        artist = self._page.artist
        if artist is None or self._artists is None or self._page.loading:
            self._header_text.set_text("")
            return
        identity = self._identity(artist)
        text = self._artists.description(identity)
        if text and self._artists.source_url(identity):
            text = tr("From Wikipedia: {text}").format(text=text)  # CC BY-SA asks for it
        self._header_text.set_text(text)
        picture = self._artists.image(identity)
        if picture is not None and self._header_side == 0:
            self._set_header_picture(picture)

    def _on_artist_updated(self, identity: str) -> None:
        artist = self._page.artist
        if artist is not None and self._identity(artist) == identity:
            self._show_about()

    # ----- the mouse on links -----

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if watched is self.w.subsonicBrowsePage:
            if kind == QEvent.Type.Show and self.service.configured:
                if not self._page.sections and not self._page.loading and not self._history:
                    self._open_home()  # (again, if the server could not be reached before)
                self._covers_soon.start()
            return False
        if watched is self.w.subsonicHeaderArtist:
            if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                album = self._page.album
                if album is not None and album.artist and watched.rect().contains(event.position().toPoint()):
                    self._open_link(SubsonicArtist(album.artist_id, album.artist))
            return False
        view = self.w.subsonicResults
        if watched is not view.viewport():
            return False
        if kind == QEvent.Type.Resize:
            view.scheduleDelayedItemsLayout()  # the tiles are as wide as fits
            self._covers_soon.start()
        elif kind == QEvent.Type.Leave:
            self._delegate.hover(view, None)
        elif kind == QEvent.Type.MouseMove:
            link = self._delegate.link_at(view, event.position().toPoint())
            self._delegate.hover(view, link[0] if link is not None else None)
        elif kind == QEvent.Type.MouseButtonPress:
            self._pressed = None
            plain = event.modifiers() == Qt.KeyboardModifier.NoModifier
            if event.button() == Qt.MouseButton.LeftButton and plain:
                link = self._delegate.link_at(view, event.position().toPoint())
                if link is not None:
                    self._pressed = link[0]
                    return True
        elif kind == QEvent.Type.MouseButtonRelease and self._pressed is not None:
            pressed, self._pressed = self._pressed, None
            link = self._delegate.link_at(view, event.position().toPoint())
            if link is not None and link[0] == pressed:
                self._open_link(link[1])
            return True
        elif kind == QEvent.Type.MouseButtonDblClick:
            # The second click of a double-click on a link: it belongs to the page before.
            interval = QApplication.doubleClickInterval()
            if self._opened_at.isValid() and self._opened_at.elapsed() < interval:
                return True
        return False

    # ----- what is chosen -----

    def _chosen(self) -> tuple[list[SubsonicSong], list[SubsonicAlbum]]:
        if self._tile_chosen is not None:
            return [], [self._tile_chosen]
        chosen = [self._item(row) for row in self.w.subsonicResults.selectedItems()]
        songs = [item for item in chosen if isinstance(item, SubsonicSong)]
        return songs, [item for item in chosen if isinstance(item, SubsonicAlbum)]

    def _update_buttons(self) -> None:
        songs, albums = self._chosen()
        anything = bool(songs or albums)
        w = self.w
        w.subsonicDownload.setEnabled(anything)
        w.subsonicImport.setEnabled(anything and self._library_root() is not None)
        w.subsonicImport.setToolTip(
            self._import_tip if self._library_root() is not None else tr("Open a library first")
        )
        w.subsonicDownloadPlay.setEnabled(len(songs) == 1 and not albums)

    def _with_songs(self, then: Callable[[list[SubsonicSong]], None]) -> None:
        """The chosen songs, with the songs of the chosen albums (asked of the server)."""
        songs, albums = self._chosen()
        if not albums:
            if songs:
                then(songs)
            return

        def collect(client) -> list[SubsonicSong]:
            found = list(songs)
            for album in albums:
                found += client.album_songs(album.id)
            return found

        def use(found, error: str) -> None:
            if error:
                self._set_status(error)
            elif found:
                then(found)

        self._ask(collect, use)

    def _on_double_clicked(self, row: QListWidgetItem) -> None:
        item = self._item(row)
        if isinstance(item, SubsonicSong):
            self._play(item)
        elif item is not None:
            self._open_link(item)

    def _show_menu(self, position: QPoint) -> None:
        view = self.w.subsonicResults
        row = view.itemAt(position)
        item = self._item(row) if row is not None else None
        tile, on_tile = None, False
        if row is not None and row.data(TILES_ROLE):
            link = self._delegate.link_at(view, position)
            item = link[1] if link is not None else None
            tile = item if isinstance(item, SubsonicAlbum) else None
            on_tile = True
        if item is None:
            return
        self._tile_chosen = tile
        self._update_buttons()  # as they are for the tile, while its menu is open
        menu = QMenu(view)
        w = self.w
        if not isinstance(item, SubsonicArtist):
            for button in (w.subsonicDownloadPlay, w.subsonicDownload, w.subsonicImport):
                action = menu.addAction(button.icon(), button.text())
                action.setEnabled(button.isEnabled())
                action.triggered.connect(lambda _checked=False, b=button: b.click())
            menu.addSeparator()
        targets = [(target, text) for text, target in row.data(LINKS_ROLE) or [] if target is not None]
        if on_tile or row.data(TITLE_LINK_ROLE) is not None:
            targets.insert(0, (item, item.name))
        for target, _text in targets:
            text = tr("Show Artist") if isinstance(target, SubsonicArtist) else tr("Show Album")
            menu.addAction(text).triggered.connect(lambda _checked=False, t=target: self._open_link(t))
        menu.exec(view.mapToGlobal(position))
        self._tile_chosen = None
        self._update_buttons()

    # ----- the three buttons -----

    def _start_job(self, kind: str, what: object) -> int:
        self._next_job += 1
        job = -self._next_job  # the tab's jobs are negative; main.py's are positive
        self._jobs[job] = (kind, what)
        self._show_jobs()
        return job

    def download_selected(self) -> None:
        def download(songs: list[SubsonicSong]) -> None:
            job = self._start_job("server", songs)
            self.service.fetch_to_server(job, songs)

        self._with_songs(download)

    def play_selected(self) -> None:
        songs, albums = self._chosen()
        if len(songs) == 1 and not albums:
            self._play(songs[0])

    def _play(self, song: SubsonicSong) -> None:
        """Songs the server has play at once; others once the server downloaded them."""
        if not song.external:
            self.play_song.emit(song)
            return
        job = self._start_job("play", song)
        self.service.fetch_to_server(job, [song])

    def import_selected(self) -> None:
        root = self._library_root()
        if root is None:
            self._set_status(tr("Open a library first"))
            return

        def bring_in(songs: list[SubsonicSong]) -> None:
            # Songs the library has already are left out, so nothing comes in twice.
            new = [song for song in songs if self._in_library(song) < 0]
            had = len(songs) - len(new)
            if not new:
                self._set_status(tr("The library has %n of these already", "", had))
                return
            job = self._start_job("import", (root, had))
            self.service.import_songs(job, new, root)

        self._with_songs(bring_in)

    def _on_job_done(self, job: int, result, error: str) -> None:
        entry = self._jobs.pop(job, None)
        if entry is None:
            return  # one of main.py's (a party guest's song)
        kind, what = entry
        self._show_jobs()
        if error:
            self._set_status(error)
            return
        if kind == "play":
            self.play_song.emit(what)
            if not self._jobs:
                self._set_status("")
        elif kind == "server":
            if not self._jobs:
                self._set_status(tr("Downloaded %n song(s) on the server", "", result))
        elif kind == "import":
            root, had = what
            self.songs_imported.emit(root, result)
            if not self._jobs:
                text = tr("Imported %n song(s)", "", len(result))
                if had:
                    text += " · " + tr("%n already in your library", "", had)
                self._set_status(text)


FOUND_KEPT = 2000  # search results a party remembers for guests to ask for


class SubsonicPartySource:
    """Party guests search the server too. Their song is imported into the library
    (tagged guestdownload=true) and queued once it is there; `request_import` does
    that, on the main thread."""

    name = "subsonic"
    threaded = True  # search and covers go over the network, off the main thread

    def __init__(
        self,
        service: SubsonicService,
        request_import: Callable[[SubsonicSong, Guest], str],
        library_match: Callable[[], dict[str, int]],
    ) -> None:
        self._service = service
        self._request_import = request_import
        self._library_match = library_match  # main.py's: match_key -> library row
        # What guests were shown, by id, so they can ask for it: the latest only.
        self._found: OrderedDict[str, SubsonicSong] = OrderedDict()
        self._lock = threading.Lock()

    def search(self, text: str, limit: int) -> list[dict]:
        if not self._service.configured:
            return []
        try:
            songs, _albums = self._service.client.search(text)
        except SubsonicError:
            return []
        # Guests are only offered what the library hasn't got (the library's own
        # copy shows up in their search already), and a streaming service's copy
        # only when the server hasn't got the song either.
        library = self._library_match()
        on_server = {match_key(s.artist, s.title) for s in songs if not s.external}
        results, seen = [], set()
        with self._lock:
            for song in songs:
                key = match_key(song.artist, song.title)
                if key in library or key in seen or (song.external and key in on_server):
                    continue
                seen.add(key)
                self._found[song.id] = song
                self._found.move_to_end(song.id)
                where = where_is(song, False)
                results.append({
                    "id": song.id,
                    "title": song.title,
                    "artist": song.artist,
                    "album": song.album,
                    "cover": song.cover,
                    "badge": {"kind": where, "text": where_text(where, song)},
                })
                if len(results) >= limit:
                    break
            while len(self._found) > FOUND_KEPT:
                self._found.popitem(last=False)
        return results

    def cover(self, key: str) -> bytes | None:
        return self._service.cover_now(key, COVER_SIDE)

    def request(self, item: str, guest: Guest) -> str:
        with self._lock:
            song = self._found.get(item)
        if song is None:
            raise PartyError(tr("That song is no longer there. Search again."))
        return self._request_import(song, guest)
