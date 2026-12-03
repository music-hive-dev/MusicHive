"""The filter bar next to a song table: pick a tag, then one of its values."""

from collections.abc import Callable

from PySide6.QtCore import QModelIndex, QObject, QSettings, Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QAbstractButton, QComboBox, QListView

from src.i18n import QT_TR_NOOP, tr
from src.library_groups import GroupListModel, TrackGroup, songs_text
from src.track_list import TrackDelegate, setup_track_view

# The tag each entry of a filter combo box stands for, in the order player.ui lists them.
FILTER_KINDS = ("album", "album_artist", "artist", "decade", "genre", "main_genre", "year")
# The first entry of the list, which shows every song.
ALL_TEXTS = {
    "album": QT_TR_NOOP("All Albums"),
    "album_artist": QT_TR_NOOP("All Album Artists"),
    "artist": QT_TR_NOOP("All Artists"),
    "decade": QT_TR_NOOP("All Decades"),
    "genre": QT_TR_NOOP("All Genres"),
    "main_genre": QT_TR_NOOP("All Main Genres"),
    "year": QT_TR_NOOP("All Years"),
}

# The image of a filter row that has no picture of its own.
PLACEHOLDERS = {
    "album": "disc.svg",
    "album_artist": "user.svg",
    "artist": "user.svg",
    "decade": "calendar.svg",
    "genre": "tag.svg",
    "main_genre": "tags.svg",
    "year": "calendar.svg",
}


class FilterBar(QObject):
    """A combo box, a list and a button that shows or hides them.

    `groups_for(kind, rows)` gives the values of a tag among some library rows,
    with each group's rows as positions in `rows`. `cover_for(kind, group, rows)`
    gives the picture of a value whose songs are library rows `rows`.
    The bar does not store what is chosen: it says so through `chosen`.
    """

    chosen = Signal(str, str)  # kind, value ("" means every song)
    group_menu_requested = Signal(list, object)  # the entry's library rows, screen position

    def __init__(
        self,
        combo: QComboBox,
        view: QListView,
        button: QAbstractButton,
        groups_for: Callable[[str, list[int]], list[TrackGroup]],
        cover_for: Callable[[str, TrackGroup, list[int]], QImage | None],
        settings: QSettings,
        visible_key: str,
    ) -> None:
        super().__init__(view)
        self._combo = combo
        self._view = view
        self._groups_for = groups_for
        self._cover_for = cover_for
        self._settings = settings
        self._visible_key = visible_key
        self._updating = False  # True while the code itself changes the widgets
        self._narrow_to: list[str] = []  # words the entries must contain (the tab's search)
        self._signature: tuple | None = None  # (owner, kind, rows) the list was built from

        self._model = GroupListModel(self._cover, self)
        setup_track_view(view, self._model)
        self._delegates = {
            kind: TrackDelegate(view, placeholder, round_covers=kind in ("artist", "album_artist"))
            for kind, placeholder in PLACEHOLDERS.items()
        }
        view.selectionModel().currentChanged.connect(self._on_value_selected)
        view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        view.customContextMenuRequested.connect(self._on_context_menu)
        combo.currentIndexChanged.connect(self._on_kind_chosen)

        button.toggled.connect(self._set_visible)
        visible = settings.value(visible_key, True, type=bool)
        button.setChecked(visible)
        self._set_visible(visible)

    def filtered(self, rows: list[int], kind: str, value: str) -> list[int]:
        """The songs among `rows` that have this tag value, in the same order.

        All of them if nothing is chosen, or if no song has that value any more.
        """
        if not value or kind not in FILTER_KINDS:
            return rows
        for group in self._groups_for(kind, rows):
            if group.key == value:
                return [rows[position] for position in sorted(group.rows)]
        return rows

    def show(self, owner: str, rows: list[int], kind: str, value: str) -> list[int]:
        """Show the filter of `owner` (what these rows belong to). Returns the rows it lets through."""
        kind = kind if kind in FILTER_KINDS else FILTER_KINDS[0]
        model = self._model
        self._updating = True
        self._combo.setCurrentIndex(FILTER_KINDS.index(kind))
        # Rebuilding the list would lose its scroll position, so only do it when needed.
        signature = (owner, kind, tuple(rows))
        if signature != self._signature:
            self._signature = signature
            everything = TrackGroup(
                "", tr(ALL_TEXTS[kind]), [], subtitle=songs_text(len(rows))
            )
            model.set_groups([everything, *self._groups_for(kind, rows)])
            self._view.setItemDelegate(self._delegates[kind])
            self._apply_narrowing()
        self._view.setCurrentIndex(model.index(max(model.row_of(value), 0)))
        self._updating = False
        chosen = self.group(value)
        return [rows[position] for position in sorted(chosen.rows)] if chosen.key else rows

    def group(self, value: str) -> TrackGroup | None:
        """The list's entry for a value. If no song has that value any more, the `All` entry."""
        return self._model.group(value) or self._model.group("")

    def clear(self) -> None:
        """There is nothing to filter: show an empty list."""
        self._updating = True
        self._signature = None
        self._model.set_groups([])
        self._updating = False

    def narrow(
        self,
        words: list[str],
        key: Callable[[str], str],
        song_matches: Callable[[int], bool] | None = None,
    ) -> None:
        """Show only the entries whose name contains every word (the tab's search),
        or one of whose songs does (`song_matches`, by library row: that finds an
        artist by a name written another way, which only its songs' tags hold).
        `key` makes a name comparable as the words were. "All …" always stays."""
        self._narrow_to = words
        self._narrow_key = key
        self._song_matches = song_matches
        self._apply_narrowing()

    def _apply_narrowing(self) -> None:
        model, words = self._model, self._narrow_to
        rows = self._signature[2] if self._signature is not None else ()
        song_matches = getattr(self, "_song_matches", None)
        for row in range(1, model.rowCount()):  # row 0 is "All …"
            group = model.group_at(row)
            shown = True
            if words and group is not None:
                name = self._narrow_key(group.name)
                shown = all(w in name for w in words) or (
                    song_matches is not None
                    and any(song_matches(rows[position]) for position in group.rows)
                )
            self._view.setRowHidden(row, not shown)

    def entry_count(self) -> int:
        """Entries in the list, "All …" included (for the letter strip)."""
        return self._model.rowCount()

    def entry_name(self, row: int) -> str:
        """The name of an entry; "" for "All …", so the strip never jumps to it."""
        group = self._model.group_at(row)
        return group.name if group is not None and group.key else ""

    def forget(self) -> None:
        """The library changed, so tags may have too: rebuild the list next time."""
        self._signature = None

    def refresh(self, key: str) -> None:
        """Repaint a value's row (its picture has changed)."""
        self._model.refresh(key)

    # ----- internal -----

    def _cover(self, group: TrackGroup) -> QImage | None:
        if not group.key or self._signature is None:
            return None
        _owner, kind, rows = self._signature
        return self._cover_for(kind, group, [rows[position] for position in group.rows])

    def _on_context_menu(self, pos) -> None:
        """Right-clicking an entry asks for its menu; "All ..." has none."""
        group = self._model.group_at(self._view.indexAt(pos).row())
        if group is None or not group.key or self._signature is None:
            return
        _owner, _kind, rows = self._signature
        library_rows = [rows[position] for position in sorted(group.rows)]
        self.group_menu_requested.emit(library_rows, self._view.viewport().mapToGlobal(pos))

    def _set_visible(self, visible: bool) -> None:
        self._combo.setVisible(visible)
        self._view.setVisible(visible)
        self._settings.setValue(self._visible_key, visible)

    def _on_kind_chosen(self, index: int) -> None:
        if not self._updating and 0 <= index < len(FILTER_KINDS):
            self.chosen.emit(FILTER_KINDS[index], "")

    def _on_value_selected(self, current: QModelIndex, _previous: QModelIndex) -> None:
        if self._updating or not current.isValid():
            return
        group = self._model.group_at(current.row())
        index = self._combo.currentIndex()
        if group is not None and 0 <= index < len(FILTER_KINDS):
            self.chosen.emit(FILTER_KINDS[index], group.key)
