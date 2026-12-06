"""A song as a picture to share: its cover large on the cover's own colour, its name,
and how much it has been listened to. 1080 × 1350 (4:5), the shape feeds and chats
show whole.

Shown in a small window (ui/song_card.ui) with Copy Image and Save as Image; it is
opened from a song's right-click menu.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QLocale, QObject, QRectF, QStandardPaths, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPixmap,
)
from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget

from src import theme
from src.cover_colours import important_colours
from src.i18n import tr
from src.scrobbling_dialog import load_dialog

WIDTH, HEIGHT = 1080, 1350
MARGIN = 72
INNER = WIDTH - 2 * MARGIN
COVER_SIDE = 680
COVER_TOP = 88
TILES_TOP = 1032
TILE_HEIGHT = 168
TILE_GAP = 20
BOTTOM = "#151416"
TILE = QColor(255, 255, 255, 22)
CENTRE = Qt.AlignmentFlag.AlignCenter
PREVIEW_WIDTH = 432  # the window's preview, 2/5 of the picture
UNSAFE = re.compile(r'[\\/:*?"<>|]+')  # not allowed in file names on Windows


@dataclass
class SongCard:
    title: str
    artist: str = ""
    album: str = ""
    year: str = ""
    plays: int = 0
    seconds: int = 0  # listened, all plays together
    first_played: datetime | None = None
    added: datetime | None = None
    rank: int = 0  # among the library's most played songs; 0: not played


def rank_of(play_count: int, counts: list[int]) -> int:
    """Its place among songs played this often (ties share one), or 0 if never played."""
    return 1 + sum(1 for count in counts if count > play_count) if play_count > 0 else 0


def listened_text(seconds: int) -> str:
    minutes = seconds // 60
    if minutes >= 60:
        return tr("{hours} h {minutes} min").format(hours=minutes // 60, minutes=minutes % 60)
    return tr("{minutes} min").format(minutes=minutes)


def facts(card: SongCard) -> list[tuple[str, str]]:
    """The tiles: (value, caption)."""
    found = [(QLocale().toString(card.plays), tr("Plays"))]
    if card.plays and card.seconds >= 60:
        found.append((listened_text(card.seconds), tr("Listened")))
    if card.first_played is not None:
        found.append((QLocale().toString(card.first_played.date(), "MMM yyyy"), tr("Listening since")))
    elif card.added is not None:
        found.append((QLocale().toString(card.added.date(), "MMM yyyy"), tr("In my library since")))
    if card.rank:
        found.append((f"#{card.rank}", tr("Most played")))
    return found


def background(cover: QImage | None) -> QColor:
    """The cover's most important colour, dark enough for white text on it."""
    colours = important_colours(cover) if cover is not None and not cover.isNull() else []
    colour = colours[0] if colours else QColor(theme.colour(theme.SOURCE_HIGHLIGHT))
    hue, saturation, _lightness, _alpha = colour.getHsl()
    return QColor.fromHsl(max(hue, 0), min(saturation, 170), 78)


def _text(painter: QPainter, base: QFont, box: QRectF, text: str, size: int,
          bold: bool = False, alpha: int = 255, smallest: int = 0) -> None:
    """One line, centred. Too long, it gets smaller down to `smallest`, then is cut short."""
    font = QFont(base)
    font.setPixelSize(size)
    font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    while smallest and size > smallest and QFontMetrics(font).horizontalAdvance(text) > box.width():
        size -= 2
        font.setPixelSize(size)
    painter.setFont(font)
    colour = QColor(theme.colour(theme.TEXT))
    colour.setAlpha(alpha)
    painter.setPen(colour)
    shown = QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, int(box.width()))
    painter.drawText(box, CENTRE | Qt.TextFlag.TextSingleLine, shown)


def _cover(painter: QPainter, box: QRectF, cover: QImage | None, base: QFont, name: str) -> None:
    shape = QPainterPath()
    shape.addRoundedRect(box, 32, 32)
    if cover is None or cover.isNull():
        painter.fillPath(shape, QColor(255, 255, 255, 30))
        _text(painter, base, box, name[:1].upper(), int(box.height() * 0.4), alpha=theme.DIMMED_ALPHA)
        return
    side = round(box.width())
    scaled = cover.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                          Qt.TransformationMode.SmoothTransformation)
    painter.save()
    painter.setClipPath(shape)
    painter.drawImage(box, scaled, QRectF((scaled.width() - side) / 2, (scaled.height() - side) / 2, side, side))
    painter.restore()


def render(card: SongCard, cover: QImage | None, font: QFont, logo: QIcon | None = None) -> QImage:
    image = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    fade = QLinearGradient(0, 0, 0, HEIGHT)
    fade.setColorAt(0, background(cover))
    fade.setColorAt(0.8, QColor(BOTTOM))
    painter.fillRect(image.rect(), fade)

    _cover(painter, QRectF((WIDTH - COVER_SIDE) / 2, COVER_TOP, COVER_SIDE, COVER_SIDE), cover, font, card.title)
    top = COVER_TOP + COVER_SIDE + 34
    _text(painter, font, QRectF(MARGIN, top, INNER, 80), card.title, 60, bold=True, smallest=44)
    _text(painter, font, QRectF(MARGIN, top + 82, INNER, 52), card.artist, 38)
    album = " · ".join(part for part in (card.album, card.year) if part)
    _text(painter, font, QRectF(MARGIN, top + 136, INNER, 44), album, 30, alpha=theme.DIMMED_ALPHA)

    tiles = facts(card)
    width = (INNER - (len(tiles) - 1) * TILE_GAP) / len(tiles)
    for number, (value, caption) in enumerate(tiles):
        box = QRectF(MARGIN + number * (width + TILE_GAP), TILES_TOP, width, TILE_HEIGHT)
        shape = QPainterPath()
        shape.addRoundedRect(box, 28, 28)
        painter.fillPath(shape, TILE)
        inner = box.adjusted(16, 0, -16, 0)
        _text(painter, font, QRectF(inner.left(), box.top() + 30, inner.width(), 64), value, 48, bold=True,
              smallest=28)
        _text(painter, font, QRectF(inner.left(), box.top() + 98, inner.width(), 40), caption, 26,
              alpha=theme.DIMMED_ALPHA, smallest=20)

    # Who made it, small at the bottom.
    name_font = QFont(font)
    name_font.setPixelSize(28)
    name_font.setWeight(QFont.Weight.DemiBold)
    name_width = QFontMetrics(name_font).horizontalAdvance("MusicHive") + 8  # (so it is never cut short)
    icon_side = 40 if logo is not None and not logo.isNull() else 0
    left = (WIDTH - name_width - icon_side - (12 if icon_side else 0)) / 2
    if icon_side:
        logo.paint(painter, round(left), HEIGHT - 84, icon_side, icon_side)
        left += icon_side + 12
    _text(painter, font, QRectF(left, HEIGHT - 84, name_width, icon_side or 40), "MusicHive", 28,
          bold=True, alpha=theme.DIMMED_ALPHA)
    painter.end()
    return image


class SongCardDialog(QObject):
    """The window: the card, and the ways to share it."""

    def __init__(self, ui_path: Path, parent: QWidget, logo: QIcon | None = None) -> None:
        super().__init__(parent)
        self._logo = logo
        self._image = QImage()
        self._card: SongCard | None = None
        d = self.dialog = load_dialog(ui_path, parent)
        d.songCardCopy.clicked.connect(lambda _checked=False: self._copy())
        d.songCardSave.clicked.connect(lambda _checked=False: self._save())
        d.songCardClose.clicked.connect(lambda _checked=False: d.close())

    def open_dialog(self, card: SongCard, cover: QImage | None) -> None:
        d = self.dialog
        self._card = card
        self._image = render(card, cover, d.font(), self._logo)
        ratio = d.devicePixelRatioF()
        preview = QPixmap.fromImage(self._image.scaledToWidth(
            round(PREVIEW_WIDTH * ratio), Qt.TransformationMode.SmoothTransformation
        ))
        preview.setDevicePixelRatio(ratio)
        d.songCardPreview.setPixmap(preview)
        d.songCardStatus.setText("")
        d.show()
        d.raise_()
        d.activateWindow()

    def _copy(self) -> None:
        QGuiApplication.clipboard().setImage(self._image)
        self.dialog.songCardStatus.setText(tr("Image copied"))

    def _save(self) -> None:
        d, card = self.dialog, self._card
        folder = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation))
        name = UNSAFE.sub("", " – ".join(part for part in (card.artist, card.title) if part)).strip() or "MusicHive"
        chosen, _filter = QFileDialog.getSaveFileName(
            d, tr("Save image"), str(folder / f"{name}.png"), tr("PNG image") + " (*.png)"
        )
        if not chosen:
            return
        path = chosen if chosen.lower().endswith(".png") else chosen + ".png"
        if path != chosen and Path(path).exists():  # the file dialog asked about another name
            answer = QMessageBox.question(d, tr("Save image"), tr("{name} exists already. Replace it?").format(
                name=Path(path).name))
            if answer != QMessageBox.StandardButton.Yes:
                return
        if self._image.save(path, "PNG"):
            d.songCardStatus.setText(tr("Saved"))
        else:
            QMessageBox.warning(d, tr("Save image"), tr("The image could not be saved to {path}.").format(path=path))
