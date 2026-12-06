"""Rows of tiles in a list: covers side by side with a name and a second line below,
and under a row the text that leads to the rest. The Subsonic and Suggestions tabs
use them; each tile row is one row of a QListWidget, painted by TileRowDelegate.
"""

from dataclasses import dataclass

from PySide6.QtCore import QObject, QPoint, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QListWidget, QListWidgetItem

from src import theme
from src.header_box import rounded_pixmap
from src.podcast_view import HEADING_ROLE, ID_ROLE, ROW_PADDING, CoverRowDelegate, square_pixmap

TILES_ROLE = ID_ROLE + 13  # the Tiles of a row
MORE_ROLE = ID_ROLE + 14  # what a "show all" row opens
SECTION_ROLE = ID_ROLE + 15  # a section's heading: (the text on the right, what a click on it opens)
SECTION_SPACE = 18  # above a section's heading
SECTION_SCALE = 1.45  # its name, against the list's font
TILES = 5  # in a row
TILE_GAP = 10
TILE_MAX = 150  # pixels, a tile's cover
TILE_COVER_SIDE = 2 * TILE_MAX  # covers are kept this large, sharp on screens that scale by 2
TILE_MARGIN = 4  # of the highlight around a chosen tile
DETAIL_PART = 100  # added to a tile's number: its second line, a link of its own
MORE_PART = 1000


@dataclass
class Tile:
    what: object  # what a click opens or chooses
    name: str
    detail: str = ""
    cover: str = ""  # a key of TileRowDelegate.covers
    link: object = None  # what a click on the second line opens
    circle: bool = False  # artists
    icon: str = "disc.svg"  # without a cover


class TileRowDelegate(CoverRowDelegate):
    """Paints tile rows, the text below them, and otherwise what CoverRowDelegate does."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.hovered: tuple[int, int] | None = None  # (row, part) of the link under the mouse
        self.covers: dict[str, QPixmap] = {}
        self.chosen: list = []  # the `what` of the tiles drawn as chosen
        self.plain_names = False  # tiles are chosen by a click, not links: no underline
        self.tile_max = TILE_MAX  # a cover's largest side
        self._icons: dict[str, QIcon] = {}

    def set_cover(self, key: str, image: QImage, circle: bool = False) -> None:
        """Keep a cover, unless a better one is there already."""
        side = min(image.width(), image.height(), TILE_COVER_SIDE)
        before = self.covers.get(key)
        if side > 0 and (before is None or before.width() < side):
            pixmap = square_pixmap(image, side, rounded=not circle)
            self.covers[key] = rounded_pixmap(pixmap, circle=True) if circle else pixmap

    def _side(self, width: int) -> int:
        return max(40, min(self.tile_max, (width - 2 * ROW_PADDING - (TILES - 1) * TILE_GAP) // TILES))

    def _boxes(self, rect: QRect, font: QFont, count: int) -> list[QRect]:
        side = self._side(rect.width())
        height = side + 4 + 2 * QFontMetrics(font).height()
        return [
            QRect(rect.left() + ROW_PADDING + number * (side + TILE_GAP), rect.top() + ROW_PADDING, side, height)
            for number in range(count)
        ]

    def sizeHint(self, option, index) -> QSize:
        if index.data(TILES_ROLE):
            width = option.widget.viewport().width() if option.widget is not None else option.rect.width()
            lines = 2 * QFontMetrics(option.font).height()
            return QSize(100, self._side(width) + 4 + lines + 2 * ROW_PADDING + TILE_MARGIN)
        if index.data(MORE_ROLE) is not None:
            return QSize(100, QFontMetrics(option.font).height() + 2 * ROW_PADDING + 4)
        if index.data(SECTION_ROLE) is not None:
            return QSize(100, QFontMetrics(self._section_font(option.font)).height() + SECTION_SPACE + 6)
        return super().sizeHint(option, index)

    def paint(self, painter: QPainter, option, index) -> None:
        tiles = index.data(TILES_ROLE)
        if tiles:
            self._paint_tiles(painter, option, index, tiles)
        elif index.data(MORE_ROLE) is not None:
            self._paint_more(painter, option, index)
        elif index.data(SECTION_ROLE) is not None:
            self._paint_section(painter, option, index)
        else:
            super().paint(painter, option, index)

    def _paint_tiles(self, painter: QPainter, option, index, tiles: list[Tile]) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        line = QFontMetrics(option.font).height()
        for number, (tile, box) in enumerate(zip(tiles, self._boxes(option.rect, option.font, len(tiles)))):
            chosen = tile.what in self.chosen
            if chosen:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(theme.colour(theme.SOURCE_HIGHLIGHT)))
                around = QRectF(box).adjusted(-TILE_MARGIN, -TILE_MARGIN + 1, TILE_MARGIN, TILE_MARGIN)
                painter.drawRoundedRect(around, 14, 14)
            colour = QColor(theme.on_highlight() if chosen else theme.colour(theme.TEXT))
            picture = QRect(box.left(), box.top(), box.width(), box.width())
            cover = self.covers.get(tile.cover)
            if cover is not None:
                painter.drawPixmap(picture, cover)
            else:
                if tile.icon not in self._icons:
                    self._icons[tile.icon] = QIcon(str(theme.asset_path(tile.icon)))
                self._icons[tile.icon].paint(painter, picture)
            font = QFont(option.font)
            font.setBold(True)
            name = QFontMetrics(font).elidedText(tile.name, Qt.TextElideMode.ElideRight, box.width())
            font.setUnderline(self.hovered == (index.row(), number) and not self.plain_names)
            self._line(painter, box, picture.bottom() + 5, line, font, colour, name)
            font = QFont(option.font)
            detail = QFontMetrics(font).elidedText(tile.detail, Qt.TextElideMode.ElideRight, box.width())
            font.setUnderline(self.hovered == (index.row(), number + DETAIL_PART))
            colour.setAlpha(theme.DIMMED_ALPHA)
            self._line(painter, box, picture.bottom() + 5 + line, line, font, colour, detail)
        painter.restore()

    @staticmethod
    def _line(painter: QPainter, box: QRect, top: int, height: int, font: QFont, colour: QColor, text: str) -> None:
        painter.setFont(font)
        painter.setPen(colour)
        painter.drawText(QRect(box.left(), top, box.width(), height),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)

    def _paint_more(self, painter: QPainter, option, index) -> None:
        font = QFont(option.font)
        font.setUnderline(self.hovered == (index.row(), MORE_PART))
        colour = QColor(theme.colour(theme.TEXT))
        colour.setAlpha(255 if font.underline() else theme.DIMMED_ALPHA)
        painter.save()
        painter.setFont(font)
        painter.setPen(colour)
        painter.drawText(option.rect.adjusted(ROW_PADDING, 0, -ROW_PADDING, 0),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         index.data(Qt.ItemDataRole.DisplayRole) or "")
        painter.restore()

    @staticmethod
    def _section_font(font: QFont) -> QFont:
        big = QFont(font)
        big.setBold(True)
        if font.pointSizeF() > 0:
            big.setPointSizeF(font.pointSizeF() * SECTION_SCALE)
        else:
            big.setPixelSize(round(font.pixelSize() * SECTION_SCALE))
        return big

    @classmethod
    def _section_link(cls, rect: QRect, font: QFont, text: str) -> QRect:
        """Where the text on the right of a section's heading is."""
        bold = QFont(font)
        bold.setBold(True)
        width = QFontMetrics(bold).horizontalAdvance(text)
        title = QFontMetrics(cls._section_font(font))
        return QRect(rect.right() - ROW_PADDING - TILE_MARGIN - width, rect.bottom() - title.height() - 2,
                     width, title.height())

    def _paint_section(self, painter: QPainter, option, index) -> None:
        """A section's name, large, and on the right what leads to all of it."""
        more, _target = index.data(SECTION_ROLE)
        painter.save()
        font = self._section_font(option.font)
        painter.setFont(font)
        painter.setPen(QColor(theme.colour(theme.TEXT)))
        link = self._section_link(option.rect, option.font, more) if more else QRect()
        room = option.rect.adjusted(ROW_PADDING, 0, -ROW_PADDING, -4)
        if more:
            room.setRight(link.left() - TILE_GAP)
        name = QFontMetrics(font).elidedText(
            index.data(Qt.ItemDataRole.DisplayRole) or "", Qt.TextElideMode.ElideRight, room.width()
        )
        painter.drawText(room, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, name)
        if more:
            font = QFont(option.font)
            font.setBold(True)
            font.setUnderline(self.hovered == (index.row(), MORE_PART))
            colour = QColor(theme.colour(theme.TEXT))
            colour.setAlpha(255 if font.underline() else theme.DIMMED_ALPHA)
            painter.setFont(font)
            painter.setPen(colour)
            painter.drawText(link, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, more)
        painter.restore()

    # ----- what is under the mouse -----

    def _parts(self, rect: QRect, side: int, font: QFont, index) -> list[tuple[int, QRect, object]]:
        """(part, where it is, what a click on it is for) of a row."""
        tiles = index.data(TILES_ROLE)
        if tiles:
            found, line = [], QFontMetrics(font).height()
            for number, (box, tile) in enumerate(zip(self._boxes(rect, font, len(tiles)), tiles)):
                if tile.link is not None and tile.detail:  # (before its tile, which it lies on)
                    width = min(box.width(), QFontMetrics(font).horizontalAdvance(tile.detail))
                    found.append((
                        number + DETAIL_PART, QRect(box.left(), box.bottom() - line + 1, width, line), tile.link
                    ))
                found.append((number, box, tile.what))
            return found
        if index.data(MORE_ROLE) is not None:
            text = index.data(Qt.ItemDataRole.DisplayRole) or ""
            width = min(QFontMetrics(font).horizontalAdvance(text), rect.width() - 2 * ROW_PADDING)
            box = QRect(rect.left() + ROW_PADDING, rect.top(), width, rect.height())
            return [(MORE_PART, box, index.data(MORE_ROLE))]
        if index.data(SECTION_ROLE) is not None:
            more, target = index.data(SECTION_ROLE)
            if more:
                return [(MORE_PART, self._section_link(rect, font, more), target)]
        return []

    def link_at(self, view, position: QPoint) -> tuple[tuple[int, int], object] | None:
        """((row, part), what it is for) under the mouse, or None."""
        index = view.indexAt(position)
        if not index.isValid():
            return None
        for part, box, target in self._parts(
            view.visualRect(index), view.iconSize().height(), view.font(), index
        ):
            if box.contains(position):
                return (index.row(), part), target
        return None

    def hover(self, view, link: tuple[int, int] | None) -> None:
        """The mouse is over this link (None: over none)."""
        if link == self.hovered:
            return
        self.hovered = link
        # A tile that is only chosen by a click needs no hand.
        tile = link is not None and link[1] < DETAIL_PART and bool(view.item(link[0]).data(TILES_ROLE))
        if link is not None and not (tile and self.plain_names):
            view.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            view.viewport().unsetCursor()
        view.viewport().update()


def add_heading(view: QListWidget, text: str) -> None:
    row = QListWidgetItem(text)
    row.setData(HEADING_ROLE, True)
    row.setFlags(Qt.ItemFlag.NoItemFlags)
    view.addItem(row)


def add_section(view: QListWidget, text: str, more: str = "", target: object = None) -> None:
    """A section's heading, large; `more` on its right is for `target` when clicked."""
    row = QListWidgetItem(text)
    row.setData(SECTION_ROLE, (more, target))
    row.setFlags(Qt.ItemFlag.ItemIsEnabled)
    view.addItem(row)


def add_tiles(view: QListWidget, tiles: list[Tile]) -> None:
    """A row of tiles (at most TILES of them)."""
    row = QListWidgetItem()
    row.setData(TILES_ROLE, tiles)
    row.setFlags(Qt.ItemFlag.ItemIsEnabled)  # a row, but nothing the list can choose
    view.addItem(row)


def add_more(view: QListWidget, text: str, target: object) -> None:
    """The text below a row of tiles; a click on it is for `target`."""
    row = QListWidgetItem(text)
    row.setData(MORE_ROLE, target)
    row.setFlags(Qt.ItemFlag.ItemIsEnabled)
    view.addItem(row)
