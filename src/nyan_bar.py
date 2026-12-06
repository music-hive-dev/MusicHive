"""View > Nyan Cat Progress Bar: the seek bar's handle becomes Nyan Cat, with the
rainbow trailing behind it.

A see-through layer lies on top of the slider and draws both; the slider itself
only gets a stylesheet that hides its own handle and filled part while keeping a
handle of the cat's size, so clicking and dragging work as before.

Nyan Cat was created by Chris Torres (prguitarman), https://www.nyan.cat; all
rights remain with him. See assets/NyanCat.NOTICE.txt.
"""

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QMovie, QPainter, QPixmap
from PySide6.QtWidgets import QSlider, QStyle, QWidget

from src import theme

GROOVE_HEIGHT = 6  # of the slider, in player.ui
# Where the rainbow ends, in the cat's pixels from its left: just inside the back of
# the pop-tart (its outline is column 7 in every frame). Any further and it would show
# through the gaps between the paws.
RAINBOW_END = 8
RAINBOW_SPEED = 3  # image pixels the rainbow moves left with each frame of the cat
# The handle keeps the cat's size, so that the slider's own sums put it where the cat is.
SHEET = """
QSlider::handle:horizontal {{
    background: transparent;
    border: none;
    width: {width}px;
    height: {height}px;
    margin: -{margin}px 0;
}}
QSlider::sub-page:horizontal {{
    background: transparent;
}}
"""


class NyanBar(QWidget):
    """The cat and the rainbow over one horizontal slider."""

    def __init__(self, slider: QSlider) -> None:
        super().__init__(slider)
        self._slider = slider
        self._sheet = slider.styleSheet()
        self._height = slider.minimumHeight()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._rainbow = QPixmap(str(theme.asset_path("rainbow.png")))  # before the first frame
        self.is_on = False
        self._steps = 0  # frames shown so far, for the rainbow (the GIF's own count starts over)
        self._movie = QMovie(str(theme.asset_path("nyan.gif")), parent=self)
        self._movie.frameChanged.connect(self._next_frame)
        self._movie.jumpToFrame(0)
        self._cat_size = self._movie.currentPixmap().size()
        slider.valueChanged.connect(self.update)
        slider.rangeChanged.connect(self.update)
        slider.installEventFilter(self)
        self.hide()

    def _next_frame(self, _frame: int) -> None:
        self._steps = (self._steps + 1) % self._rainbow.width() if not self._rainbow.isNull() else 0
        self.update()

    def _scale(self) -> float:
        """Window pixels per image pixel: a whole number of screen pixels each, so the
        pixel art stays even (scaled by a fraction, some rows would come out wider)."""
        ratio = self.devicePixelRatioF() or 1.0
        return max(1, round(ratio)) / ratio

    def _cat(self) -> tuple[float, float]:
        scale = self._scale()
        return self._cat_size.width() * scale, self._cat_size.height() * scale

    def set_on(self, on: bool) -> None:
        self.is_on = on
        slider = self._slider
        if on:
            width, height = (round(side) for side in self._cat())
            margin = (height - GROOVE_HEIGHT + 1) // 2
            slider.setStyleSheet(self._sheet + SHEET.format(width=width, height=height, margin=margin))
            slider.setMinimumHeight(max(self._height, height + 2))
            self.setGeometry(slider.rect())
            self._movie.start()
            self.show()
            self.raise_()
        else:
            slider.setStyleSheet(self._sheet)
            slider.setMinimumHeight(self._height)
            self._movie.stop()
            self.hide()

    def eventFilter(self, watched, event) -> bool:
        if watched is self._slider and event.type() == QEvent.Type.Resize:
            self.setGeometry(self._slider.rect())
        return False

    def paintEvent(self, _event) -> None:
        slider = self._slider
        scale = self._scale()
        ratio = self.devicePixelRatioF() or 1.0

        def snap(value: float) -> float:  # onto a screen pixel, so no pixel is split
            return round(value * ratio) / ratio

        cat_width, cat_height = self._cat()
        span = max(self.width() - round(cat_width), 0)
        x = QStyle.sliderPositionFromValue(
            slider.minimum(), slider.maximum(), slider.value(), span, slider.invertedAppearance()
        )
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        if not slider.isEnabled():
            painter.setOpacity(0.5)
        # The rainbow, from the start to the back of the cat, flowing left a little with
        # every frame. Its pattern belongs to the bar, not to the cat: tied to the cat, it
        # would be dragged right with it, and stutter on short songs where the cat is fast.
        tile_width, tile_height = self._rainbow.width() * scale, self._rainbow.height() * scale
        top = snap((self.height() - tile_height) / 2)
        end = snap(x) + RAINBOW_END * scale
        if end > 0 and tile_width > 0:
            shift = (self._steps * RAINBOW_SPEED) % self._rainbow.width() * scale
            painter.setClipRect(QRectF(0, top, end, tile_height))
            left = -shift
            while left < end:
                painter.drawPixmap(QRectF(snap(left), top, tile_width, tile_height), self._rainbow,
                                   QRectF(self._rainbow.rect()))
                left += tile_width
            painter.setClipping(False)
        frame = self._movie.currentPixmap()
        if not frame.isNull():
            target = QRectF(snap(x), snap((self.height() - cat_height) / 2), cat_width, cat_height)
            painter.drawPixmap(target, frame, QRectF(frame.rect()))
