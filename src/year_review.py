"""Year in Review (year_review.ui): a look back at one year of listening, opened from
the Statistics tab, whose plays and covers it uses. stats.year_review works it out.
"""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QLocale, QObject, QPointF, QRectF, QSize, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QFileDialog, QMessageBox, QSizePolicy, QWidget

from src import stats, theme, year_image
from src.i18n import tr
from src.scrobbling_dialog import load_dialog
from src.stats import MONTH, Ranked, YearReview
from src.stats_view import (
    SURFACE, StatsRanking, StatsTab, StatsTimeline, _dimmed, _Hovered, _text,
)

PLACES = 5  # how far down the charts go


def _draw_picture(painter: QPainter, box: QRectF, image: QImage | None, name: str, is_round: bool) -> None:
    """A cover or artist picture, or the name's first letter."""
    shape = QPainterPath()
    if is_round:
        shape.addEllipse(box)
    else:
        shape.addRoundedRect(box, 14, 14)
    painter.save()
    painter.setClipPath(shape)
    if image is not None and not image.isNull():
        side = min(image.width(), image.height())
        source = QRectF((image.width() - side) / 2, (image.height() - side) / 2, side, side)
        painter.drawImage(box, image, source)
    else:
        painter.fillRect(box, QColor(theme.colour(SURFACE)))
        painter.setPen(_dimmed())
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, name[:1].upper())
    painter.restore()


class YearHero(_Hovered):
    """The first place of a chart, large. Double-clicking plays it."""

    activated = Signal(object)  # its Ranked
    PICTURE = 150

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.round_cover = False
        self._ranked: Ranked | None = None
        self._image: QImage | None = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self.PICTURE + 84)

    def sizeHint(self) -> QSize:
        return QSize(260, self.PICTURE + 84)

    def set_entry(self, ranked: Ranked | None, image: QImage | None) -> None:
        if image is not None and not image.isNull():
            # Drawing shrinks a large picture roughly; scaled once it stays smooth.
            side = round(self.PICTURE * self.devicePixelRatioF())
            image = image.scaled(
                side, side, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
        self._ranked, self._image = ranked, image
        self.update()

    def paintEvent(self, _event) -> None:
        ranked = self._ranked
        if ranked is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        box = QRectF((self.width() - self.PICTURE) / 2, 4, self.PICTURE, self.PICTURE)
        _draw_picture(painter, box, self._image, ranked.name, self.round_cover)
        bold = QFont(self.font())
        bold.setWeight(QFont.Weight.DemiBold)
        bold.setPointSizeF(self.font().pointSizeF() * 1.3)
        top = box.bottom() + 8
        lines = [(ranked.name, bold, _text()), (ranked.detail, self.font(), _dimmed()),
                 (tr("%n play(s)", "", ranked.count), self.font(), _dimmed())]
        for text, font, colour in lines:
            if not text:
                continue
            painter.setFont(font)
            painter.setPen(colour)
            metrics = painter.fontMetrics()
            shown = metrics.elidedText(text, Qt.TextElideMode.ElideRight, self.width() - 8)
            painter.drawText(QRectF(0, top, self.width(), metrics.height()), Qt.AlignmentFlag.AlignCenter, shown)
            top += metrics.height() + 2

    def _tip_at(self, _position: QPointF) -> str:
        ranked = self._ranked
        if ranked is None:
            return ""
        return ranked.name + ("\n" + tr("Double-click to play") if ranked.rows else "")

    def mouseDoubleClickEvent(self, _event) -> None:
        if self._ranked is not None and self._ranked.rows:
            self.activated.emit(self._ranked)


class YearMonths(_Hovered):
    """The most played artist of each month, in two lines of six."""

    activated = Signal(object)  # the month's Ranked
    PICTURE = 72
    CELL = 132

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self._months: list[tuple[Ranked | None, QImage | None]] = []
        self._hovered = -1
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self.CELL * 2)

    def sizeHint(self) -> QSize:
        return QSize(600, self.CELL * 2)

    def set_months(self, months: list[tuple[Ranked | None, QImage | None]]) -> None:
        self._months = months
        self._hovered = -1
        self.update()

    def _month_at(self, position: QPointF) -> int:
        column, line = int(position.x() // (self.width() / 6)), int(position.y() // self.CELL)
        index = line * 6 + column
        inside = 0 <= column < 6 and 0 <= line < 2 and index < len(self._months)
        return index if inside and self._months[index][0] is not None else -1

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        metrics = self.fontMetrics()
        width = self.width() / 6
        for index, (ranked, image) in enumerate(self._months):
            left, top = (index % 6) * width, (index // 6) * self.CELL
            painter.setPen(_dimmed())
            month = QLocale().standaloneMonthName(index + 1, QLocale.FormatType.ShortFormat)
            painter.drawText(QRectF(left, top, width, metrics.height()), Qt.AlignmentFlag.AlignCenter, month)
            box = QRectF(left + (width - self.PICTURE) / 2, top + metrics.height() + 4, self.PICTURE, self.PICTURE)
            _draw_picture(painter, box, image, ranked.name if ranked else "–", True)
            if ranked is not None:
                painter.setPen(_text() if ranked.rows else _dimmed())
                name = metrics.elidedText(ranked.name, Qt.TextElideMode.ElideRight, int(width - 10))
                painter.drawText(
                    QRectF(left, box.bottom() + 4, width, metrics.height()), Qt.AlignmentFlag.AlignCenter, name
                )

    def mouseMoveEvent(self, event) -> None:
        index = self._month_at(event.position())
        if index != self._hovered:
            self._hovered = index
            self._follow_tip(event.position(), event.globalPosition())

    def _tip_at(self, position: QPointF) -> str:
        index = self._month_at(position)
        if index < 0:
            return ""
        ranked = self._months[index][0]
        text = ranked.name + "\n" + tr("%n play(s)", "", ranked.count)
        return text + ("\n" + tr("Double-click to play") if ranked.rows else "")

    def mouseDoubleClickEvent(self, event) -> None:
        index = self._month_at(event.position())
        if index >= 0 and self._months[index][0].rows:
            self.activated.emit(self._months[index][0])


class YearReviewDialog(QObject):
    def __init__(
        self,
        ui_path: Path,
        parent: QWidget,
        tab: StatsTab,
        full_cover: Callable[[int], QImage | None],
        full_artist: Callable[[str], QImage | None],
    ) -> None:
        """`full_cover(row)` is a library song's cover and `full_artist(name)` an artist's
        picture, both large enough for the first places."""
        super().__init__(parent)
        self.full_cover = full_cover
        self.full_artist = full_artist
        self.tab = tab
        self.review: YearReview | None = None
        d = self.dialog = load_dialog(ui_path, parent, (StatsTimeline, StatsRanking, YearHero, YearMonths))
        d.yearArtistHero.round_cover = True
        d.yearArtistRanking.round_covers = d.yearNewRanking.round_covers = True
        for ranking in (d.yearArtistRanking, d.yearAlbumRanking, d.yearSongRanking):
            ranking.first_number = 2
            ranking.set_limit(PLACES - 1)
        d.yearNewRanking.set_limit(PLACES)
        for widget in (
            d.yearArtistHero, d.yearArtistRanking, d.yearSongHero, d.yearSongRanking,
            d.yearMonths, d.yearNewRanking,
        ):
            widget.activated.connect(lambda ranked: tab.play(ranked))
        for widget in (d.yearAlbumHero, d.yearAlbumRanking):
            widget.activated.connect(lambda ranked: tab.play(ranked, True))
        for ranking in (d.yearArtistRanking, d.yearNewRanking):
            ranking.link_requested.connect(lambda ranked: tab.link_requested.emit(ranked.name, ""))
        d.yearAlbumRanking.link_requested.connect(lambda ranked: tab.link_requested.emit(ranked.detail, ""))
        d.yearSongRanking.link_requested.connect(lambda ranked: tab.link_requested.emit(ranked.detail, ranked.name))
        d.yearSaveImage.clicked.connect(self._save_image)
        d.yearChoice.currentIndexChanged.connect(self._show_year)
        self._soon = QTimer(self)  # a burst of changes is shown once
        self._soon.setSingleShot(True)
        self._soon.setInterval(500)
        self._soon.timeout.connect(self._refresh_if_open)
        self._pictures_soon = QTimer(self)
        self._pictures_soon.setSingleShot(True)
        self._pictures_soon.setInterval(500)
        self._pictures_soon.timeout.connect(self._show_artists)
        tab.plays_changed.connect(self._soon.start)

    def open_dialog(self) -> None:
        if not self.dialog.isVisible():
            self._fill(self._opening_year())
            self.dialog.yearScroll.verticalScrollBar().setValue(0)
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def artist_updated(self) -> None:
        """An artist's picture arrived from the internet."""
        if self.dialog.isVisible():
            self._pictures_soon.start()

    def _opening_year(self) -> int:
        """The newest year with plays; in January, the year just over."""
        now = datetime.now()
        years = stats.years(self.tab.plays())
        if now.month == 1 and now.year - 1 in years:
            return now.year - 1
        return years[0] if years else now.year

    def _refresh_if_open(self) -> None:
        if self.dialog.isVisible():
            self._fill(self.dialog.yearChoice.currentData())

    def _fill(self, year: int | None) -> None:
        """List the years with plays and show `year`, or the newest if it has none."""
        choice = self.dialog.yearChoice
        years = stats.years(self.tab.plays()) or [datetime.now().year]
        choice.blockSignals(True)
        choice.clear()
        for entry in years:
            choice.addItem(str(entry), entry)
        choice.setCurrentIndex(years.index(year) if year in years else 0)
        choice.blockSignals(False)
        self._show_year()

    # ----- showing -----

    def _show_year(self, _index: int = 0) -> None:
        d = self.dialog
        year = d.yearChoice.currentData()
        plays = self.tab.plays()
        review = self.review = stats.year_review(plays, year, datetime.now())
        summary = review.summary
        locale = QLocale()

        d.yearTitle.setText(tr("Your {year} in music").format(year=year))
        notes = []
        first = datetime.fromtimestamp(plays[0].when) if plays else None
        if first is None:
            notes.append(tr("No plays yet. Past plays can be brought in with File > Import Play History."))
        elif first.year == year and first.timetuple().tm_yday > 7:
            notes.append(tr("Your play history goes back to {date}.").format(
                date=locale.toString(first.date(), tr("d MMMM yyyy", "date format"))))
        if review.so_far:
            notes.append(tr("The year is not over yet."))
        d.yearNote.setText(" ".join(notes))
        d.yearNote.setVisible(bool(notes))

        d.yearSaveImage.setEnabled(summary.plays > 0)
        before = review.before
        self._tile("Plays", summary.plays, before.plays if before else 0)
        self._tile("Hours", summary.seconds / 3600, before.seconds / 3600 if before else 0)
        self._tile("Artists", summary.artists, before.artists if before else 0)
        self._tile("Songs", summary.songs, before.songs if before else 0)

        self._show_artists()
        self._chart("Album", summary.top_albums, self.tab.cover)
        self._chart("Song", summary.top_songs, self.tab.cover)
        d.yearTimeline.set_bars([
            self.tab._bar(moment, count, MONTH, locale, False) for moment, count in summary.timeline
        ])
        self._show_facts(review)

    def _tile(self, name: str, value: float, before: float) -> None:
        d = self.dialog
        text = f"{value:,.1f}" if name == "Hours" and value < 10 else f"{value:,.0f}"
        getattr(d, f"year{name}Value").setText(text)
        detail = getattr(d, f"year{name}Detail")
        detail.setVisible(before > 0)
        if before > 0:
            percent = round((value - before) / before * 100)
            year = self.review.year - 1
            if percent > 0:
                text = tr("{percent}% more than in {year}").format(percent=percent, year=year)
            elif percent < 0:
                text = tr("{percent}% fewer than in {year}").format(percent=-percent, year=year)
            else:
                text = tr("As in {year}").format(year=year)
            detail.setText(text)
            detail.setToolTip(tr("Compared with the same part of {year}").format(year=year) if self.review.so_far else "")

    def _chart(self, name: str, ranked: list[Ranked], picture) -> None:
        hero = getattr(self.dialog, f"year{name}Hero")
        ranking = getattr(self.dialog, f"year{name}Ranking")
        hero.set_entry(ranked[0] if ranked else None, self._large(name, ranked[0], picture) if ranked else None)
        ranking.most = ranked[0].count if ranked else 0
        ranking.set_entries([(entry, picture(entry)) for entry in ranked[1:PLACES]])

    def _large(self, name: str, ranked: Ranked, picture) -> QImage | None:
        image = self.full_artist(ranked.identity) if name == "Artist" else None
        if image is None and ranked.rows:
            image = self.full_cover(ranked.rows[0])
        return image or picture(ranked)

    def _show_artists(self) -> None:
        """Everything with artist pictures."""
        review = self.review
        if review is None:
            return
        d = self.dialog
        picture = self.tab.artist_cover
        self._chart("Artist", review.summary.top_artists, picture)
        d.yearMonths.set_months([(entry, picture(entry) if entry else None) for entry in review.month_artists])
        new = review.new_artists
        d.yearNew.setVisible(bool(new))
        if new:
            d.yearNewCount.setText(tr("You played %n artist(s) for the first time.", "", review.new_artist_count))
            shown = new[:PLACES]
            d.yearNewRanking.set_limit(len(shown))
            d.yearNewRanking.set_entries([(entry, picture(entry)) for entry in shown])

    def make_image(self) -> QImage:
        review = self.review
        summary = review.summary

        def first(name: str, ranked: list[Ranked], picture) -> QImage | None:
            return self._large(name, ranked[0], picture) if ranked else None

        pictures = {
            "artist": first("Artist", summary.top_artists, self.tab.artist_cover),
            "album": first("Album", summary.top_albums, self.tab.cover),
            "song": first("Song", summary.top_songs, self.tab.cover),
            "months": [
                (self.full_artist(entry.identity) or self.tab.artist_cover(entry)) if entry else None
                for entry in review.month_artists
            ],
        }
        return year_image.render(review, pictures, datetime.now(), self.dialog.yearNote.font())

    def _save_image(self) -> None:
        d = self.dialog
        folder = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation))
        name = tr("Year in Review {year}").format(year=self.review.year) + ".png"
        chosen, _filter = QFileDialog.getSaveFileName(
            d, tr("Save image"), str(folder / name), tr("PNG image") + " (*.png)"
        )
        if not chosen:
            return
        path = chosen if chosen.lower().endswith(".png") else chosen + ".png"
        if path != chosen and Path(path).exists():  # the file dialog asked about another name
            answer = QMessageBox.question(d, tr("Save image"), tr("{name} exists already. Replace it?").format(
                name=Path(path).name))
            if answer != QMessageBox.StandardButton.Yes:
                return
        if not self.make_image().save(path, "PNG"):
            QMessageBox.warning(d, tr("Save image"), tr("The image could not be saved to {path}.").format(path=path))

    def _show_facts(self, review: YearReview) -> None:
        for name, _caption, value, detail in year_image.moments(review):
            getattr(self.dialog, f"year{name}Value").setText(value or "–")
            getattr(self.dialog, f"year{name}Detail").setText(detail)
