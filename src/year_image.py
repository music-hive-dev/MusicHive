"""Year in Review as one upright picture, the shape of a phone screen, to share."""

from datetime import datetime

from PySide6.QtCore import QLocale, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath

from src import theme
from src.i18n import tr
from src.stats import Ranked, YearReview

WIDTH, HEIGHT = 1080, 2400  # 9:20, as phones have it
MARGIN = 72
INNER = WIDTH - 2 * MARGIN
PLACES = 5
SURFACE = "#312d34"
LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
CENTRE = Qt.AlignmentFlag.AlignCenter


def moments(review: YearReview) -> list[tuple[str, str, str, str]]:
    """The year's moments: (its name in year_review.ui, caption, value, detail); "" without one."""
    locale = QLocale()

    def date(moment: datetime) -> str:
        return locale.toString(moment.date(), tr("d MMMM", "date format"))

    busiest = streak = hour = repeat = ("", "")
    if review.busiest_day is not None:
        day, count = review.busiest_day
        busiest = date(day), tr("%n play(s)", "", count)
    if review.streak is not None:
        first, days = review.streak
        streak = tr("%n day(s) in a row", "", days), tr("from {date}").format(date=date(first))
    if review.favourite_hour is not None:
        start, count = review.favourite_hour
        hour = f"{start:02d}:00–{(start + 1) % 24:02d}:00", tr("%n play(s)", "", count)
    if review.on_repeat is not None:
        song, day = review.on_repeat
        repeat = song.name, tr("{artist}: %n time(s) on {date}", "", song.count).format(
            artist=song.detail, date=date(day))
    return [
        ("Busiest", tr("Busiest day"), *busiest),
        ("Streak", tr("Longest streak"), *streak),
        ("Hour", tr("Favourite hour"), *hour),
        ("Repeat", tr("On repeat"), *repeat),
    ]


class _Page:
    def __init__(self, painter: QPainter, base: QFont) -> None:
        self.painter = painter
        self.base = base
        self.text_colour = QColor(theme.colour(theme.TEXT))
        self.dimmed = QColor(self.text_colour)
        self.dimmed.setAlpha(theme.DIMMED_ALPHA)
        self.surface = QColor(theme.colour(SURFACE))
        self.highlight = QColor(theme.colour(theme.SOURCE_HIGHLIGHT))

    def text(self, box: QRectF, text: str, size: int, bold=False, dimmed=False, align=LEFT) -> None:
        font = QFont(self.base)
        font.setPixelSize(size)
        if bold:
            font.setWeight(QFont.Weight.DemiBold)
        self.painter.setFont(font)
        self.painter.setPen(self.dimmed if dimmed else self.text_colour)
        shown = QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, int(box.width()))
        self.painter.drawText(box, align | Qt.TextFlag.TextSingleLine, shown)

    def picture(self, box: QRectF, image: QImage | None, name: str, is_round: bool) -> None:
        shape = QPainterPath()
        if is_round:
            shape.addEllipse(box)
        else:
            shape.addRoundedRect(box, 28, 28)
        if image is None or image.isNull():
            self.painter.fillPath(shape, self.surface)
            self.text(box, name[:1].upper(), int(box.height() * 0.4), dimmed=True, align=CENTRE)
            return
        side = round(box.width())
        scaled = image.scaled(
            side, side, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
        )
        source = QRectF((scaled.width() - side) / 2, (scaled.height() - side) / 2, side, side)
        self.painter.save()
        self.painter.setClipPath(shape)
        self.painter.drawImage(box, scaled, source)
        self.painter.restore()


def _tiles(page: _Page, review: YearReview, top: float) -> None:
    summary = review.summary
    hours = summary.seconds / 3600
    tiles = (
        (f"{summary.plays:,}", tr("Plays")),
        (f"{hours:,.0f}" if hours >= 10 else f"{hours:,.1f}", tr("Hours of music")),
        (f"{summary.artists:,}", tr("Artists")),
        (f"{summary.songs:,}", tr("Songs")),
    )
    gap = 18
    width = (INNER - 3 * gap) / 4
    for index, (value, caption) in enumerate(tiles):
        box = QRectF(MARGIN + index * (width + gap), top, width, 136)
        page.painter.setPen(Qt.PenStyle.NoPen)
        page.painter.setBrush(page.surface)
        page.painter.drawRoundedRect(box, 28, 28)
        inner = box.adjusted(22, 18, -12, -18)
        page.text(QRectF(inner.left(), inner.top(), inner.width(), 58), value, 46, bold=True)
        page.text(QRectF(inner.left(), inner.top() + 62, inner.width(), 34), caption, 24, dimmed=True)


def _heroes(page: _Page, review: YearReview, pictures: dict, top: float) -> None:
    summary = review.summary
    entries = (
        (tr("Artist of the year"), summary.top_artists, pictures["artist"], True),
        (tr("Album of the year"), summary.top_albums, pictures["album"], False),
        (tr("Song of the year"), summary.top_songs, pictures["song"], False),
    )
    gap = 30
    width = (INNER - 2 * gap) / 3
    for index, (heading, ranked, image, is_round) in enumerate(entries):
        left = MARGIN + index * (width + gap)
        page.text(QRectF(left, top, width, 40), heading, 28, bold=True, align=CENTRE)
        if not ranked:
            continue
        entry: Ranked = ranked[0]
        page.picture(QRectF(left, top + 56, width, width), image, entry.name, is_round)
        y = top + 56 + width + 16
        lines = [(entry.name, 32, True), (entry.detail, 26, False), (tr("%n play(s)", "", entry.count), 26, False)]
        for text, size, bold in lines:
            if text:
                page.text(QRectF(left, y, width, size + 12), text, size, bold=bold, dimmed=not bold, align=CENTRE)
                y += size + 12


def _chart(page: _Page, heading: str, ranked: list[Ranked], left: float, top: float, width: float) -> None:
    page.text(QRectF(left, top, width, 40), heading, 30, bold=True)
    most = ranked[0].count if ranked else 1
    for index, entry in enumerate(ranked[:PLACES]):
        y = top + 56 + index * 76
        page.text(QRectF(left, y, 40, 60), str(index + 1), 30, dimmed=True)
        x = left + 46
        page.text(QRectF(x, y, width - 46 - 90, 36), entry.name, 27, bold=True)
        page.text(QRectF(left + width - 84, y, 84, 36), f"{entry.count:,}", 27, align=RIGHT)
        if entry.detail:
            page.text(QRectF(x, y + 33, width - 46, 28), entry.detail, 21, dimmed=True)
        page.painter.setPen(Qt.PenStyle.NoPen)
        page.painter.setBrush(page.highlight)
        page.painter.drawRoundedRect(
            QRectF(x, y + 64, max(8.0, (width - 46) * entry.count / most), 7), 3.5, 3.5
        )


def _months(page: _Page, review: YearReview, images: list, top: float) -> None:
    page.text(QRectF(MARGIN, top, INNER, 40), tr("Artist of each month"), 30, bold=True)
    width, side = INNER / 6, 100
    for index, entry in enumerate(review.month_artists):
        left = MARGIN + (index % 6) * width
        y = top + 54 + (index // 6) * 176
        month = QLocale().standaloneMonthName(index + 1, QLocale.FormatType.ShortFormat)
        page.text(QRectF(left, y, width, 28), month, 21, dimmed=True, align=CENTRE)
        box = QRectF(left + (width - side) / 2, y + 32, side, side)
        page.picture(box, images[index], entry.name if entry else "–", True)
        if entry is not None:
            page.text(QRectF(left + 4, y + 136, width - 8, 28), entry.name, 20, align=CENTRE)


def _timeline(page: _Page, review: YearReview, top: float) -> None:
    page.text(QRectF(MARGIN, top, INNER, 40), tr("Plays by month"), 30, bold=True)
    bars = review.summary.timeline
    most = max((plays for _m, plays in bars), default=0) or 1
    slot, width, tall = INNER / 12, 52, 110
    bottom = top + 84 + tall
    for index, (moment, plays) in enumerate(bars):
        left = MARGIN + index * slot
        if plays:
            height = max(8.0, tall * plays / most)
            page.painter.setPen(Qt.PenStyle.NoPen)
            page.painter.setBrush(page.highlight)
            page.painter.drawRoundedRect(QRectF(left + (slot - width) / 2, bottom - height, width, height), 4, 4)
            page.text(QRectF(left, bottom - height - 28, slot, 26), f"{plays:,}", 19, align=CENTRE)
        month = QLocale().standaloneMonthName(moment.month, QLocale.FormatType.ShortFormat)
        page.text(QRectF(left, bottom + 6, slot, 28), month, 21, dimmed=True, align=CENTRE)


def _moments(page: _Page, review: YearReview, top: float) -> None:
    page.text(QRectF(MARGIN, top, INNER, 40), tr("Moments"), 30, bold=True)
    gap, height = 16, 116
    width = (INNER - gap) / 2
    for index, (_name, caption, value, detail) in enumerate(moments(review)):
        box = QRectF(MARGIN + index % 2 * (width + gap), top + 54 + index // 2 * (height + gap), width, height)
        page.painter.setPen(Qt.PenStyle.NoPen)
        page.painter.setBrush(page.surface)
        page.painter.drawRoundedRect(box, 28, 28)
        left, inner = box.left() + 24, width - 48
        page.text(QRectF(left, box.top() + 10, inner, 30), caption, 22, dimmed=True)
        page.text(QRectF(left, box.top() + 38, inner, 40), value or "–", 30, bold=True)
        page.text(QRectF(left, box.top() + 77, inner, 30), detail, 22, dimmed=True)


def render(review: YearReview, pictures: dict, now: datetime, font: QFont) -> QImage:
    """`pictures`: "artist", "album" and "song" (the first places') and "months" (a list)."""
    image = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGB32)
    image.fill(QColor(theme.colour(theme.PANEL)))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    page = _Page(painter, font)
    page.text(QRectF(MARGIN, 44, INNER, 92), tr("My {year} in music").format(year=review.year), 72, bold=True)
    if review.so_far:
        date = QLocale().toString(now.date(), tr("d MMMM", "date format"))
        page.text(QRectF(MARGIN, 136, INNER, 36), tr("Up to {date}").format(date=date), 26, dimmed=True)
    _tiles(page, review, 190)
    _heroes(page, review, pictures, 358)
    gap = 48
    width = (INNER - gap) / 2
    _chart(page, tr("Top artists"), review.summary.top_artists, MARGIN, 874, width)
    _chart(page, tr("Top songs"), review.summary.top_songs, MARGIN + width + gap, 874, width)
    _months(page, review, pictures["months"], 1332)
    _timeline(page, review, 1772)
    _moments(page, review, 2026)
    page.text(QRectF(MARGIN, 2346, INNER, 36), "MusicHive", 24, bold=True, dimmed=True, align=CENTRE)
    painter.end()
    return image
