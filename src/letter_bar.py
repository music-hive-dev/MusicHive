"""The # A B C … Z 歌 strip beside a list: click a letter to jump to the first
entry that starts with it. Nothing is filtered; the list only scrolls.

Which letter a name goes under (letter_of):
  - Latin letters, accents and all: "Émile" under E, "Ørjan" under O.
  - Greek and Cyrillic, under the Latin letter they are written with: "Αλκίνοος"
    under A, "Жанна" under Z ("Zh"), "Чайф" under C ("Ch").
  - Numbers and symbols under #.
  - Every other script (Japanese, Chinese, Korean, Arabic…) under 歌.
"""

import functools
import unicodedata
from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QAbstractItemView, QWidget

from src import theme

OTHER_SCRIPTS = "歌"  # "song": the entry for names in other scripts
LETTERS = ["#", *"ABCDEFGHIJKLMNOPQRSTUVWXYZ", OTHER_SCRIPTS]
_ORDER = {letter: index for index, letter in enumerate(LETTERS)}

# The Latin letter each Greek and Cyrillic letter is written with (its first one,
# as in "Zh" for Ж). Capitals only; names are upper-cased first.
_GREEK = dict(zip(
    "ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ",
    "ABGDEZETIKLMNXOPRSTYFCPO",
))
_CYRILLIC = dict(zip(
    "АБВГҐДЂЕЁЄЖЗЅИІЇЙЈКЛЉМНЊОПРСТЋУЎФХЦЧЏШЩЪЫЬЭЮЯ",
    "ABVGGDDEEYZZDIIIYJKLLMNNOPRSTCUUFKTCDSS#Y#EYY",
))
# Latin letters that don't come apart into a plain letter and an accent.
_LATIN_EXTRA = {"Ø": "O", "Æ": "A", "Œ": "O", "ẞ": "S", "Ð": "D", "Đ": "D", "Þ": "T", "Ł": "L", "Ħ": "H", "Ŧ": "T"}


def letter_of(text: str) -> str:
    """The entry of the strip a name goes under."""
    for char in text.strip():
        upper = char.upper()
        if "A" <= upper <= "Z":
            return upper
        if upper in _LATIN_EXTRA:
            return _LATIN_EXTRA[upper]
        base = unicodedata.normalize("NFKD", upper)[:1]  # "É" -> "E"
        if "A" <= base <= "Z":
            return base
        if base in _GREEK:
            return _GREEK[base]
        if base in _CYRILLIC:
            return _CYRILLIC[base]
        if char.isalpha():
            return OTHER_SCRIPTS
        if char.isdigit():
            return "#"
        # Leading quotes, brackets and the like: look at the next character.
    return "#"


@functools.lru_cache(maxsize=65536)  # the same names are sorted again and again
def sort_text(text: str) -> str:
    """Text to sort by, so that names sort where letter_of puts them: case and
    accents don't count, and Greek and Cyrillic letters count as their Latin letter
    ("лолита" sorts as "lolita", among the L's). Other scripts sort after Z."""
    parts = []
    for char in unicodedata.normalize("NFKD", text.casefold()):
        if unicodedata.combining(char):
            continue
        upper = char.upper()
        latin = _GREEK.get(upper) or _CYRILLIC.get(upper) or _LATIN_EXTRA.get(upper)
        if latin is None:
            parts.append(char)
        elif latin != "#":  # (the hard and soft signs say how to speak, not a letter)
            parts.append(latin.lower())
    return "".join(parts)


class LetterBar(QObject):
    """Paints the strip in a plain QWidget from player.ui and makes it work.

    `text_at(row)` gives the text of a row of `view` as the view is sorted, and
    `row_count()` how many rows there are; a click scrolls to the first row of
    the letter, or of the next letter that has rows.
    """

    def __init__(
        self,
        widget: QWidget,
        view: QAbstractItemView,
        row_count: Callable[[], int],
        text_at: Callable[[int], str],
    ) -> None:
        super().__init__(widget)
        self._widget = widget
        self._view = view
        self._row_count = row_count
        self._text_at = text_at
        self._hover = -1
        widget.setMouseTracking(True)
        widget.setCursor(Qt.CursorShape.PointingHandCursor)
        widget.setMinimumWidth(18)
        widget.setMaximumWidth(22)
        widget.setToolTip("")
        widget.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.Paint:
            self._paint()
            return True
        if kind == QEvent.Type.MouseMove:
            self._set_hover(self._letter_at(event.position().y()))
        elif kind == QEvent.Type.Leave:
            self._set_hover(-1)
        elif kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            index = self._letter_at(event.position().y())
            if index >= 0:
                self.jump(LETTERS[index])
            return True
        return False

    def jump(self, letter: str) -> None:
        """Scroll to the first row under `letter`, or under the next one with rows."""
        wanted = _ORDER[letter]
        best_row, best_order = -1, len(LETTERS)
        for row in range(self._row_count()):
            text = self._text_at(row)
            if not text or self._view.isRowHidden(row):  # "All …", or hidden by a search
                continue
            order = _ORDER[letter_of(text)]
            if order == wanted:
                best_row = row
                break
            if wanted < order < best_order:  # the closest letter after it, so far
                best_row, best_order = row, order
        if best_row < 0:
            return
        index = self._view.model().index(best_row, 0)
        self._view.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtTop)

    def _letter_at(self, y: float) -> int:
        height = self._widget.height()
        if height <= 0:
            return -1
        return max(0, min(len(LETTERS) - 1, int(y / height * len(LETTERS))))

    def _set_hover(self, index: int) -> None:
        if index != self._hover:
            self._hover = index
            self._widget.update()

    def _paint(self) -> None:
        widget = self._widget
        painter = QPainter(widget)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        step = widget.height() / len(LETTERS)
        font = QFont(widget.font())
        font.setPixelSize(max(7, min(12, int(step * 0.8))))
        font.setBold(True)
        painter.setFont(font)
        text = QColor(theme.colour(theme.TEXT))
        dimmed = QColor(text)
        dimmed.setAlpha(170)
        highlight = QColor(theme.active_highlight())
        for index, letter in enumerate(LETTERS):
            rect = QRectF(0, index * step, widget.width(), step)
            if index == self._hover:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(highlight)
                side = min(rect.width(), rect.height())
                painter.drawEllipse(rect.center(), side / 2, side / 2)
                painter.setPen(QColor(theme.on_highlight()))
            else:
                painter.setPen(dimmed)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, letter)
        painter.end()
