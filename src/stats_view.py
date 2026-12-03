"""The Statistics tab (statsTab in player.ui): what stats.py works out, drawn.

The page and its texts are in player.ui; the three drawn parts are custom widgets
there (StatsTimeline, StatsRanking, StatsClock), registered with the .ui loader.
"""

import math
import sqlite3
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QLocale, QObject, QPointF, QRectF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QMenu, QSizePolicy, QToolTip, QWidget

from src import library_db, stats, theme
from src.i18n import tr
from src.stats import DAY, WEEK, Play, Ranked
from src.track_list import TrackListModel

PERIOD_KEY = "stats/period"
SURFACE = "#312d34"  # empty bars and clock cells; becomes the light mode colour


def _text(alpha: int = 255) -> QColor:
    colour = QColor(theme.colour(theme.TEXT))
    colour.setAlpha(alpha)
    return colour


def _highlight(alpha: int = 255) -> QColor:
    colour = QColor(theme.colour(theme.SOURCE_HIGHLIGHT))
    colour.setAlpha(alpha)
    return colour


def _dimmed() -> QColor:
    return _text(theme.DIMMED_ALPHA)


def _nice_top(value: int) -> int:
    """A round number at or above `value`, for the top of the chart's scale."""
    if value <= 4:
        return 4
    power = 10 ** int(math.log10(value))
    for step in (1, 2, 2.5, 5, 10):
        if value <= step * power:
            return int(step * power)
    return value


class _Hovered(QWidget):
    """Tooltips for the part under the pointer, after the usual delay (`_tip_at`)."""

    def _tip_at(self, _position: QPointF) -> str:
        return ""

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            text = self._tip_at(QPointF(event.pos()))
            if text:
                QToolTip.showText(event.globalPos(), text, self)
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)

    def _follow_tip(self, position: QPointF, global_position) -> None:
        """A tooltip already showing changes with the part under the pointer."""
        if QToolTip.isVisible():
            text = self._tip_at(position)
            if text:
                QToolTip.showText(global_position.toPoint(), text, self)
            else:
                QToolTip.hideText()


# ----- plays over time -----


class StatsTimeline(_Hovered):
    """Bars: the plays of each day, week or month of the period."""

    bar_clicked = Signal(int)  # the bar's index

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumHeight(170)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._bars: list[tuple[str, str, int]] = []  # (axis label, tooltip, plays)
        self._hovered = -1

    def sizeHint(self) -> QSize:
        return QSize(600, 170)

    def set_bars(self, bars: list[tuple[str, str, int]]) -> None:
        self._bars = bars
        self._hovered = -1
        self.update()

    def _layout(self) -> tuple[QRectF, float, int]:
        """(the area the bars stand in, the width of one bar's slot, the scale's top)."""
        top = _nice_top(max((plays for _l, _t, plays in self._bars), default=0))
        left = self.fontMetrics().horizontalAdvance(f"{top:,}") + 10
        area = QRectF(left, 8, max(1, self.width() - left - 4), max(1, self.height() - 8 - 22))
        slot = area.width() / max(1, len(self._bars))
        return area, slot, top

    def _bar_at(self, x: float) -> int:
        area, slot, _top = self._layout()
        index = int((x - area.left()) // slot) if x >= area.left() else -1
        return index if 0 <= index < len(self._bars) else -1

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area, slot, top = self._layout()
        metrics = self.fontMetrics()
        # The scale: three lines, with their numbers.
        for share in (0, 0.5, 1):
            y = area.bottom() - share * area.height()
            painter.setPen(QPen(_text(28), 1))
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            painter.setPen(_dimmed())
            label = f"{round(top * share):,}"
            painter.drawText(
                QRectF(0, y - 10, area.left() - 8, 20),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                label,
            )
        # The bars.
        width = max(2.0, min(slot * 0.7, 48.0))
        radius = min(6.0, width / 2)
        painter.setPen(Qt.PenStyle.NoPen)
        for index, (_label, _tip, plays) in enumerate(self._bars):
            if not plays:
                continue
            height = max(radius * 2, area.height() * plays / top)
            x = area.left() + slot * index + (slot - width) / 2
            path = QPainterPath()
            path.addRoundedRect(QRectF(x, area.bottom() - height, width, height + radius), radius, radius)
            painter.save()
            painter.setClipRect(QRectF(x, area.top() - 1, width, area.height() + 1))
            painter.setBrush(_highlight(255 if index == self._hovered or self._hovered < 0 else 150))
            painter.drawPath(path)
            painter.restore()
        # The labels under the bars: as many as fit.
        widest = max((metrics.horizontalAdvance(label) for label, _t, _p in self._bars), default=0) + 12
        every = max(1, math.ceil(widest / max(slot, 1)))
        painter.setPen(_dimmed())
        for index, (label, _tip, _plays) in enumerate(self._bars):
            if index % every:
                continue
            centre = area.left() + slot * (index + 0.5)
            painter.drawText(
                QRectF(centre - widest / 2, area.bottom() + 4, widest, 18),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                label,
            )

    def mouseMoveEvent(self, event) -> None:
        index = self._bar_at(event.position().x())
        if index != self._hovered:
            self._hovered = index
            self.update()
            self._follow_tip(event.position(), event.globalPosition())

    def _tip_at(self, position: QPointF) -> str:
        index = self._bar_at(position.x())
        return self._bars[index][1] if index >= 0 else ""

    def leaveEvent(self, _event) -> None:
        self._hovered = -1
        self.update()


# ----- the top charts -----


class StatsRanking(_Hovered):
    """A numbered list with covers, names and play counts; each row's bar shows its
    plays against the first. Double-clicking a row plays its songs."""

    activated = Signal(object)  # the Ranked of the row
    link_requested = Signal(object)  # the Ranked of a row not in the library

    ROW = 52
    COVER = 40

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.round_covers = False  # artists have round pictures
        self.first_number = 1  # the first row's place
        self.most = 0  # the plays a full bar stands for; 0: the first row's
        self._entries: list[tuple[Ranked, QImage | None]] = []
        self._hovered = -1
        self.setMinimumHeight(self.ROW * stats.TOP)

    def sizeHint(self) -> QSize:
        return QSize(260, self.ROW * stats.TOP)

    def set_limit(self, rows: int) -> None:
        """Make room for this many rows."""
        self.setFixedHeight(self.ROW * rows)

    def set_entries(self, entries: list[tuple[Ranked, QImage | None]]) -> None:
        self._entries = entries
        self._hovered = -1
        self.update()

    @staticmethod
    def _change_text(ranked: Ranked) -> str:
        """↑3, ↓2 or NEW since the previous period; "" if the place is the same."""
        if ranked.is_new:
            return tr("NEW")
        if not ranked.change:
            return ""
        return f"↑{ranked.change}" if ranked.change > 0 else f"↓{-ranked.change}"

    def _row_at(self, y: float) -> int:
        index = int(y // self.ROW)
        return index if 0 <= index < len(self._entries) else -1

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        metrics = self.fontMetrics()
        most = self.most or max((ranked.count for ranked, _c in self._entries), default=1)
        number_width = metrics.horizontalAdvance("10") + 8
        small = QFont(self.font())
        small.setPointSizeF(max(6.0, self.font().pointSizeF() * 0.8))
        small.setWeight(QFont.Weight.DemiBold)
        compared = any(ranked.is_new or ranked.change is not None for ranked, _c in self._entries)
        if compared:
            number_width = max(number_width, max(
                QFontMetrics(small).horizontalAdvance(self._change_text(ranked)) for ranked, _c in self._entries
            ) + 8)
        bold = QFont(self.font())
        bold.setWeight(QFont.Weight.DemiBold)
        for index, (ranked, cover) in enumerate(self._entries):
            row = QRectF(0, index * self.ROW, self.width(), self.ROW)
            if index == self._hovered and ranked.rows:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(theme.colour(SURFACE)))
                painter.drawRoundedRect(row.adjusted(0, 2, 0, -2), 12, 12)
            painter.setPen(_dimmed())
            change = self._change_text(ranked)
            number = QRectF(row.left(), row.top(), number_width, row.height())
            if change:
                line = metrics.height()
                number = QRectF(row.left(), row.top() + row.height() / 2 - line, number_width, line)
            painter.drawText(number, Qt.AlignmentFlag.AlignCenter, str(index + self.first_number))
            if change:
                painter.setFont(small)
                painter.setPen(_dimmed() if (ranked.change or 0) < 0 else _text())
                painter.drawText(number.translated(0, line), Qt.AlignmentFlag.AlignCenter, change)
                painter.setFont(self.font())
            # The cover, or the name's first letter.
            box = QRectF(number_width, row.top() + (self.ROW - self.COVER) / 2, self.COVER, self.COVER)
            shape = QPainterPath()
            if self.round_covers:
                shape.addEllipse(box)
            else:
                shape.addRoundedRect(box, 8, 8)
            painter.save()
            painter.setClipPath(shape)
            if cover is not None and not cover.isNull():
                side = min(cover.width(), cover.height())
                source = QRectF((cover.width() - side) / 2, (cover.height() - side) / 2, side, side)
                painter.drawImage(box, cover, source)
            else:
                painter.fillRect(box, QColor(theme.colour(SURFACE)))
                painter.setPen(_dimmed())
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, ranked.name[:1].upper())
            painter.restore()
            # Name, detail, and the plays, with a bar for how many.
            left = box.right() + 10
            count_text = f"{ranked.count:,}"
            count_width = metrics.horizontalAdvance(count_text)
            right = row.right() - 8
            text_width = max(10, right - count_width - 12 - left)
            painter.setFont(bold)
            painter.setPen(_text() if ranked.rows else _dimmed())
            name = painter.fontMetrics().elidedText(ranked.name, Qt.TextElideMode.ElideRight, int(text_width))
            line = metrics.height()
            top = row.top() + (self.ROW - line * 2 - 8) / 2
            painter.drawText(QRectF(left, top, text_width, line), Qt.AlignmentFlag.AlignVCenter, name)
            painter.setFont(self.font())
            if ranked.detail:
                painter.setPen(_dimmed())
                detail = metrics.elidedText(ranked.detail, Qt.TextElideMode.ElideRight, int(text_width))
                painter.drawText(QRectF(left, top + line, text_width, line), Qt.AlignmentFlag.AlignVCenter, detail)
            bar_width = max(4.0, (right - left) * ranked.count / most)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_highlight(255 if ranked.rows else 110))
            painter.drawRoundedRect(QRectF(left, top + line * 2 + 3, bar_width, 4), 2, 2)
            painter.setPen(_text())
            painter.drawText(
                QRectF(right - count_width, top, count_width, line),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                count_text,
            )

    def mouseMoveEvent(self, event) -> None:
        index = self._row_at(event.position().y())
        if index != self._hovered:
            self._hovered = index
            self.update()
            self._follow_tip(event.position(), event.globalPosition())

    def _tip_at(self, position: QPointF) -> str:
        index = self._row_at(position.y())
        if index < 0:
            return ""
        ranked = self._entries[index][0]
        text = tr("%n play(s)", "", ranked.count)
        if ranked.is_new:
            text += "\n" + tr("Not played in the period before")
        elif ranked.change is not None:
            text += "\n" + tr("Number {place} in the period before").format(place=ranked.before)
        if not ranked.rows:
            return text + "\n" + tr("Not in this library. Double-click to link the plays to a song.")
        return text + "\n" + tr("Double-click to play")

    def leaveEvent(self, _event) -> None:
        self._hovered = -1
        self.update()

    def mouseDoubleClickEvent(self, event) -> None:
        index = self._row_at(event.position().y())
        if index < 0:
            return
        ranked = self._entries[index][0]
        if ranked.rows:
            self.activated.emit(ranked)
        else:
            self.link_requested.emit(ranked)

    def contextMenuEvent(self, event) -> None:
        index = self._row_at(event.pos().y())
        if index < 0 or self._entries[index][0].rows:
            return
        ranked = self._entries[index][0]
        menu = QMenu(self)
        menu.addAction(tr("Link to a Song in the Library…"), lambda: self.link_requested.emit(ranked))
        menu.exec(event.globalPos())


# ----- the listening clock -----


class StatsClock(_Hovered):
    """A square for every hour of every weekday, the brighter the more was played then."""

    GAP = 3

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(7 * 22 + 24)
        self._clock = [[0] * 24 for _ in range(7)]
        self._hovered: tuple[int, int] | None = None
        first = QLocale().firstDayOfWeek().value  # Qt: Monday is 1; Python: Monday is 0
        self._days = [(first - 1 + offset) % 7 for offset in range(7)]

    def sizeHint(self) -> QSize:
        return QSize(600, 7 * 22 + 24)

    def set_clock(self, clock: list[list[int]]) -> None:
        self._clock = clock
        self.update()

    def _day_name(self, weekday: int, form=QLocale.FormatType.ShortFormat) -> str:
        return QLocale().dayName(weekday + 1, form)

    def _grid(self) -> tuple[float, float, float]:
        """(left edge of the squares, a square's width, its height)."""
        left = max(self.fontMetrics().horizontalAdvance(self._day_name(day)) for day in range(7)) + 12
        width = (self.width() - left) / 24
        height = (self.height() - 24) / 7
        return left, width, height

    def _cell_at(self, x: float, y: float) -> tuple[int, int] | None:
        left, width, height = self._grid()
        if x < left or y < 0:
            return None
        hour, line = int((x - left) // width), int(y // height)
        if 0 <= hour < 24 and 0 <= line < 7:
            return self._days[line], hour
        return None

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        left, width, height = self._grid()
        most = max((max(hours) for hours in self._clock), default=0) or 1
        empty = QColor(theme.colour(SURFACE))
        for line, day in enumerate(self._days):
            painter.setPen(_dimmed())
            painter.drawText(
                QRectF(0, line * height, left - 10, height),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                self._day_name(day),
            )
            painter.setPen(Qt.PenStyle.NoPen)
            for hour in range(24):
                plays = self._clock[day][hour]
                cell = QRectF(left + hour * width, line * height, width - self.GAP, height - self.GAP)
                painter.setBrush(_highlight(int(40 + 215 * math.sqrt(plays / most))) if plays else empty)
                painter.drawRoundedRect(cell, 5, 5)
        painter.setPen(_dimmed())
        for hour in range(0, 24, 3):
            painter.drawText(
                QRectF(left + hour * width - 20, 7 * height + 2, 40, 20),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                f"{hour:02d}:00",
            )

    def mouseMoveEvent(self, event) -> None:
        cell = self._cell_at(event.position().x(), event.position().y())
        if cell != self._hovered:
            self._hovered = cell
            self._follow_tip(event.position(), event.globalPosition())

    def _tip_at(self, position: QPointF) -> str:
        cell = self._cell_at(position.x(), position.y())
        if cell is None:
            return ""
        day, hour = cell
        return tr("{day}, {start}–{end}: %n play(s)", "", self._clock[day][hour]).format(
            day=self._day_name(day, QLocale.FormatType.LongFormat),
            start=f"{hour:02d}:00",
            end=f"{(hour + 1) % 24:02d}:00",
        )


CUSTOM_WIDGETS = (StatsTimeline, StatsRanking, StatsClock)


# ----- the tab -----


class StatsTab(QObject):
    """Fills the Statistics page from the open library's play log."""

    play_rows = Signal(list)  # library rows to play, in order
    plays_changed = Signal()  # the plays, or the songs' rows, are out of date
    link_requested = Signal(str, str)  # artist and title of plays to link ("" title: all of the artist's)

    def __init__(
        self,
        w,
        model: TrackListModel,
        settings: QSettings,
        rows_by_path: Callable[[], dict[str, int]],
        artist_picture: Callable[[str], QImage | None],
        parent: QObject | None = None,
    ) -> None:
        """`artist_picture(name)` gives the artist's picture, as the Artists tab shows it
        (None if there is none yet: their most played song's cover stands in)."""
        super().__init__(parent)
        self.artist_picture = artist_picture
        self._top_artists: list[Ranked] = []
        self.w = w
        self.model = model
        self.settings = settings
        self.rows_by_path = rows_by_path
        self.db_path: Path | None = None
        self.stale = True  # the plays must be read again before they are shown
        self._plays: list[Play] = []
        self._covers: dict[str, QImage] = {}
        self._soon = QTimer(self)  # a burst of changes (a scan) is shown once
        self._soon.setSingleShot(True)
        self._soon.setInterval(500)
        self._soon.timeout.connect(self.shown)
        w.statsTopArtists.round_covers = True
        period = self.settings.value(PERIOD_KEY, "30d", type=str)
        w.statsPeriod.setCurrentIndex(stats.PERIODS.index(period) if period in stats.PERIODS else 1)
        w.statsPeriod.currentIndexChanged.connect(self._on_period_changed)
        for ranking in (w.statsTopArtists, w.statsTopAlbums, w.statsTopSongs):
            ranking.activated.connect(self._on_activated)
        w.statsTopArtists.link_requested.connect(lambda r: self.link_requested.emit(r.name, ""))
        w.statsTopAlbums.link_requested.connect(lambda r: self.link_requested.emit(r.detail, ""))
        w.statsTopSongs.link_requested.connect(lambda r: self.link_requested.emit(r.detail, r.name))

    # ----- when to look again -----

    def set_library(self, db_path: Path | None) -> None:
        self.db_path = db_path
        self.mark_stale()

    def mark_stale(self) -> None:
        """New plays: shown soon if the tab is open, otherwise when it opens."""
        self.stale = True
        self._covers.clear()
        self.plays_changed.emit()
        if self.is_shown():
            self._soon.start()

    def is_shown(self) -> bool:
        return self.w.podcastsTab.currentWidget() is self.w.statsTab

    def shown(self) -> None:
        if self.stale:
            self.refresh()

    def _on_period_changed(self, index: int) -> None:
        if 0 <= index < len(stats.PERIODS):
            self.settings.setValue(PERIOD_KEY, stats.PERIODS[index])
        self.show_summary()

    def plays(self) -> list[Play]:
        """Every play of the open library, oldest first."""
        if self.stale:
            self.refresh()
        return self._plays

    # ----- reading -----

    def _read_plays(self) -> list[Play]:
        if self.db_path is None:
            return []
        try:
            with library_db.connect(self.db_path) as conn:
                logged = conn.execute("SELECT rel_path, played_at, time_known FROM play_log").fetchall()
                others = conn.execute(
                    "SELECT artist, title, album, played_at, time_known FROM other_plays"
                ).fetchall()
        except sqlite3.Error as error:
            print(f"MusicHive: cannot read the play log: {error}", file=sys.stderr)
            return []
        rows = self.rows_by_path()
        plays = []
        for rel_path, played_at, time_known in logged:
            row = rows.get(rel_path, -1)
            info = self.model.info(row)
            if info is None:
                continue  # its file is gone from the library
            plays.append(Play(
                played_at, info.artist, info.album_artist, info.album, info.title,
                row, (info.duration_ms or 0) / 1000, time_known=bool(time_known),
                artist_id=info.artist_id, artist_note=info.artist_note,
            ))
        plays.extend(
            Play(played_at, artist, "", album, title, time_known=bool(time_known))
            for artist, title, album, played_at, time_known in others
        )
        plays.sort(key=lambda play: play.when)
        return plays

    def refresh(self) -> None:
        self._plays = self._read_plays()
        self.stale = False
        self.show_summary()

    # ----- showing -----

    def show_summary(self) -> None:
        w = self.w
        period = stats.PERIODS[max(0, w.statsPeriod.currentIndex())]
        first = datetime.fromtimestamp(self._plays[0].when) if self._plays else None
        start, end, bucket = stats.period_range(period, datetime.now(), first)
        summary = stats.summarise(self._plays, start, end, bucket)
        earlier = stats.previous_range(period, start, end, first)
        if earlier is not None:
            before = stats.summarise(self._plays, *earlier, bucket)
            stats.compare(summary.top_artists, before.artist_counts)
            stats.compare(summary.top_albums, before.album_counts)
            stats.compare(summary.top_songs, before.song_counts)
        locale = QLocale()

        w.statsPlaysValue.setText(f"{summary.plays:,}")
        hours = summary.seconds / 3600
        w.statsHoursValue.setText(f"{hours:,.0f}" if hours >= 10 else f"{hours:,.1f}")
        w.statsArtistsValue.setText(f"{summary.artists:,}")
        w.statsSongsValue.setText(f"{summary.songs:,}")
        w.statsYearReview.setEnabled(first is not None)
        if first is None:
            w.statsNote.setText(tr("No plays yet. Past plays can be brought in with File > Import Play History."))
        else:
            w.statsNote.setText(tr("Your play history goes back to {date}.").format(
                date=locale.toString(first.date(), tr("d MMMM yyyy", "date format")),
            ))

        years = len({moment.year for moment, _plays in summary.timeline}) > 1
        w.statsTimeline.set_bars([
            self._bar(moment, plays, bucket, locale, years) for moment, plays in summary.timeline
        ])
        w.statsClock.set_clock(summary.clock)
        self._top_artists = summary.top_artists
        self._show_artists()
        w.statsTopAlbums.set_entries([(r, self.cover(r)) for r in summary.top_albums])
        w.statsTopSongs.set_entries([(r, self.cover(r)) for r in summary.top_songs])
        empty = summary.plays == 0
        for label in (w.statsTopArtistsEmpty, w.statsTopAlbumsEmpty, w.statsTopSongsEmpty):
            label.setVisible(empty)

    @staticmethod
    def _bar(moment: datetime, plays: int, bucket: str, locale: QLocale, years: bool) -> tuple[str, str, int]:
        date = moment.date()
        if bucket == DAY:
            label = locale.toString(date, "ddd d")
            when = locale.toString(date, QLocale.FormatType.LongFormat)
        elif bucket == WEEK:
            label = locale.toString(date, "d MMM")
            when = tr("Week of {date}").format(date=locale.toString(date, QLocale.FormatType.LongFormat))
        else:
            label = locale.toString(date, "MMM yy" if years else "MMM")
            when = locale.toString(date, "MMMM yyyy")
        return label, tr("{when}: %n play(s)", "", plays).format(when=when), plays

    def _show_artists(self) -> None:
        self.w.statsTopArtists.set_entries([
            (ranked, self.artist_cover(ranked)) for ranked in self._top_artists
        ])

    def artist_updated(self, name: str) -> None:
        """An artist's picture arrived from the internet: show it if they are in the chart."""
        key = name.casefold()
        if any(ranked.identity.casefold() == key for ranked in self._top_artists):
            self._show_artists()

    def artist_cover(self, ranked: Ranked) -> QImage | None:
        return self.artist_picture(ranked.identity) or self.cover(ranked)

    def cover(self, ranked: Ranked) -> QImage | None:
        """The cover of the entry's most played song in the library."""
        if not ranked.rows:
            return None
        info = self.model.info(ranked.rows[0])
        key = info.cover_key if info is not None else None
        if not key:
            return None
        if key not in self._covers:
            data = self.model.cover_data(key)
            image = QImage.fromData(data) if data else QImage()
            self._covers[key] = image
        return self._covers[key]

    def _on_activated(self, ranked: Ranked) -> None:
        self.play(ranked, self.sender() is self.w.statsTopAlbums)

    def play(self, ranked: Ranked, whole_album: bool = False) -> None:
        rows = list(ranked.rows)
        if rows and whole_album:
            def place(row: int):
                info = self.model.info(row)
                return (info.disc_number or 0, info.track_number or 0) if info else (0, 0)

            # An album plays every song of it in the library, in order.
            album = self.model.info(rows[0])
            if album is not None:
                owner = (album.album_artist or album.artist).casefold()
                rows = [
                    row for row in range(self.model.rowCount())
                    if (info := self.model.info(row)) is not None
                    and info.album == album.album
                    and (info.album_artist or info.artist).casefold() == owner
                ]
            rows.sort(key=place)
        if rows:
            self.play_rows.emit(rows)
