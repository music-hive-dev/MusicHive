"""The tabs above the window's pages: the user opens, closes, moves and pins them.

player.ui holds every page once, in the QTabWidget `podcastsTab`, whose own tab
bar is hidden. A tab of the TabStrip shows one of those pages, and several tabs can
show the same page: each remembers what it showed (which playlist, which artist,
its search). TabManager asks the window for that through `capture` and gives it
back through `restore` whenever another tab is opened.

Code that opens a page itself (podcastsTab.setCurrentWidget) still works: the tab
that last showed that page is opened, or a new one if no tab shows it, and that
tab takes on what the page shows then.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import QEvent, QObject, QPoint, QSettings, Qt, Signal
from PySide6.QtGui import QCursor, QIcon
from PySide6.QtWidgets import (
    QAbstractButton,
    QGridLayout,
    QMenu,
    QPushButton,
    QTabBar,
    QTabWidget,
    QWidget,
)

from src import theme
from src.i18n import tr

NEW_TAB_PAGE = "newTabPage"  # the page that offers what a tab can show
TABS_KEY = "tabs/open"  # the open tabs, as JSON
CURRENT_KEY = "tabs/current"  # the position of the tab that is open
OLD_OPEN_TAB_KEY = "openTab"  # what older versions saved: the open page's name
BUTTON_SIDE = 16  # the close button
# Qt puts a tab's button against the end of the pill (player.ui gives the pill no
# padding on the right), after a gap as wide as the one between icon and name.
# This much space after the button puts its middle at the middle of the pill's
# round end, like the icon's at the other end (measured offscreen).
BUTTON_END_GAP = 5
# A tab that cannot be closed has no button; this much space in its place leaves as
# much room after the name as the old pills had (14px).
NO_BUTTON_WIDTH = 3
NAME_WIDTH = 180  # longer names (of a playlist, say) are shortened with "…"


@dataclass(eq=False)  # two tabs showing the same are still two tabs
class OpenTab:
    page: str  # the page's objectName in player.ui
    pinned: bool = False  # a pinned tab cannot be closed
    state: dict = field(default_factory=dict)  # what it showed when it was left
    used: int = 0  # when it was last opened: higher is later


class TabStrip(QTabBar):
    """The tab bar. A middle click on a tab, or a right click, asks for that tab."""

    close_requested = Signal(int)
    menu_requested = Signal(int, QPoint)  # tab (-1: none), screen position

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton:
            index = self.tabAt(event.position().toPoint())
            if index >= 0:
                self.close_requested.emit(index)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event) -> None:
        self.menu_requested.emit(self.tabAt(event.pos()), event.globalPos())
        event.accept()


class MiddleClickFilter(QObject):
    """A middle click on a widget (a list's viewport) emits `clicked` with its position,
    and nothing else happens: the list's selection stays as it was."""

    clicked = Signal(QPoint)

    def __init__(self, widget: QWidget) -> None:
        super().__init__(widget)
        widget.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        kinds = (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.MouseButtonDblClick,
        )
        if event.type() not in kinds or event.button() != Qt.MouseButton.MiddleButton:
            return False
        if event.type() == QEvent.Type.MouseButtonRelease:
            self.clicked.emit(event.position().toPoint())
        return True


class TabManager(QObject):
    """Keeps the TabStrip and the pages of the QTabWidget together."""

    def __init__(
        self,
        pages: QTabWidget,
        strip: TabStrip,
        new_button: QAbstractButton,
        choices: QWidget,
        settings: QSettings,
        capture: Callable[[str], dict],
        restore: Callable[[str, dict], None],
        shown: Callable[[], None],
        name: Callable[[str], str],
        icon: Callable[[str, dict | None], QIcon | None],
        title: Callable[[str, dict | None], str],
    ) -> None:
        """`capture(page)` gives what a page shows now, with its "name" (see `name`);
        `restore(page, state)` shows that again; `shown()` is called when a tab opens
        without the page changing; `name(page)` gives the name of what a page shows now,
        such as the playlist's, for its tab ("": the page's title); `icon(page, state)`
        gives a tab's icon when it is not the page's own: from what the page shows now
        (state None, for the tab on screen) or from what a tab showed; `title(page,
        state)` likewise says what kind of tab it is, for its tooltip ("": the page's
        title)."""
        super().__init__(strip)
        self._pages = pages
        self._strip = strip
        self._settings = settings
        self._capture = capture
        self._restore = restore
        self._shown_callback = shown
        self._name = name
        self._icon = icon
        self._kind_title = title
        self._shown: OpenTab | None = None  # the tab whose page is on screen
        self._clock = 0
        self._switching = False  # True while a tab puts its page on screen
        self._adopting = False  # True while a tab is opened for a page code opened
        # Titles and icons come from the pages' tabs in player.ui.
        self._titles: dict[str, str] = {}
        self._icons: dict[str, QIcon] = {}
        for index in range(pages.count()):
            name = pages.widget(index).objectName()
            self._titles[name] = pages.tabText(index)
            self._icons[name] = pages.tabIcon(index)
        pages.tabBar().hide()

        strip.setDrawBase(False)
        strip.setExpanding(False)
        strip.setMovable(True)
        strip.setUsesScrollButtons(True)
        strip.setElideMode(Qt.TextElideMode.ElideNone)
        strip.setSelectionBehaviorOnRemove(QTabBar.SelectionBehavior.SelectRightTab)
        strip.setChangeCurrentOnDrag(True)  # a dragged song held over a tab opens it
        strip.setAcceptDrops(True)
        strip.currentChanged.connect(self._on_tab_opened)
        strip.tabMoved.connect(lambda _from, _to: self.save())
        strip.close_requested.connect(self.close_tab)
        strip.menu_requested.connect(self._show_menu)
        pages.currentChanged.connect(self._on_page_changed)
        new_button.clicked.connect(lambda _checked=False: self.new_tab())
        # What a tab can show: the New Tab page's buttons, in their order in player.ui.
        # Each names a page (tabPage) and can say what it starts with (tabState, JSON):
        # the Genres button opens the Artists page on the genre filter.
        self._choices: list[tuple[QAbstractButton, str, dict]] = []
        grid = choices.layout()
        buttons = [b for b in choices.findChildren(QAbstractButton) if b.property("tabPage") in self._titles]
        if isinstance(grid, QGridLayout):
            buttons.sort(key=lambda b: grid.getItemPosition(grid.indexOf(b))[:2])
        for button in buttons:
            page = button.property("tabPage")
            try:
                state = json.loads(button.property("tabState") or "{}")
            except ValueError:
                state = {}
            state = state if isinstance(state, dict) else {}
            self._choices.append((button, page, state))
            button.clicked.connect(
                lambda _checked=False, p=page, st=state: self.show_in_tab(self._strip.currentIndex(), p, st)
            )

    # ----- the tabs -----

    def tab(self, index: int) -> OpenTab:
        return self._strip.tabData(index)

    def _tabs(self) -> list[OpenTab]:
        return [self.tab(index) for index in range(self._strip.count())]

    def _insert(self, index: int, tab: OpenTab) -> int:
        index = self._strip.insertTab(index, self._icons.get(tab.page, QIcon()), "")
        self._strip.setTabData(index, tab)
        return index

    def new_tab(self, page: str = NEW_TAB_PAGE) -> None:
        """Open a tab after the one that is open."""
        index = self._insert(self._strip.currentIndex() + 1, OpenTab(page))
        self._strip.setCurrentIndex(index)
        self.save()

    def show_in_tab(self, index: int, page: str, state: dict | None = None) -> None:
        """Let a tab show another page, starting from `state`; without one, from what
        that page shows now."""
        if not 0 <= index < self._strip.count():
            return
        tab = self.tab(index)
        tab.page, tab.state = page, dict(state or {})
        self._strip.setTabIcon(index, self._icons.get(page, QIcon()))
        if index == self._strip.currentIndex():
            self._open(index, keep_previous=False)
        else:
            self._strip.setCurrentIndex(index)
        self.save()

    def close_tab(self, index: int) -> None:
        """Close a tab, unless it is pinned. The last one becomes a new tab instead."""
        if not 0 <= index < self._strip.count() or self.tab(index).pinned:
            return
        if self._strip.count() == 1:
            if self.tab(index).page != NEW_TAB_PAGE:
                self.show_in_tab(index, NEW_TAB_PAGE)
            return
        closed = self.tab(index)
        self._strip.removeTab(index)  # opens the next tab, if it was open
        if closed is self._shown:
            self._shown = None
        self._update_looks()
        self.save()

    def close_other_tabs(self, index: int) -> None:
        keep = self.tab(index)
        for other in reversed(range(self._strip.count())):
            tab = self.tab(other)
            if tab is not keep and not tab.pinned:
                self._strip.removeTab(other)
        self._update_looks()
        self.save()

    def set_pinned(self, index: int, pinned: bool) -> None:
        if 0 <= index < self._strip.count():
            self.tab(index).pinned = pinned
            self._update_looks()
            self.save()

    # ----- opening a tab -----

    def _on_tab_opened(self, index: int) -> None:
        if index >= 0:
            self._open(index, keep_previous=True)

    def _open(self, index: int, keep_previous: bool) -> None:
        """Put a tab's page on screen, showing what the tab showed."""
        tab = self.tab(index)
        previous = self._shown
        if keep_previous and previous is not None and previous is not tab and any(
            t is previous for t in self._tabs()
        ):
            previous.state = self._capture(previous.page)
        self._shown = tab
        self._clock += 1
        tab.used = self._clock
        widget = self._pages.findChild(QWidget, tab.page)
        page_changes = widget is not None and self._pages.currentWidget() is not widget
        self._switching = True
        try:
            if not self._adopting:
                self._restore(tab.page, tab.state)
            if page_changes:
                self._pages.setCurrentWidget(widget)
        finally:
            self._switching = False
        if not page_changes:
            self._shown_callback()
        self._update_looks()

    def _on_page_changed(self, index: int) -> None:
        """Code opened a page itself: open the tab that showed it last, or a new one."""
        if self._switching or index < 0 or self._strip.count() == 0:  # (none yet at startup)
            return
        page = self._pages.widget(index).objectName()
        current = self._strip.currentIndex()
        if current >= 0 and self.tab(current).page == page:
            return
        showing = [i for i in range(self._strip.count()) if self.tab(i).page == page]
        if showing:
            target = max(showing, key=lambda i: self.tab(i).used)
        else:
            target = self._insert(current + 1, OpenTab(page))
        self._adopting = True  # it shows what the page shows now
        try:
            self._strip.setCurrentIndex(target)
        finally:
            self._adopting = False
        self.save()

    # ----- how the tabs look -----

    def page_icon(self, page: str) -> QIcon:
        """The icon of a page's tab in player.ui."""
        return self._icons.get(page, QIcon())

    def update_names(self) -> None:
        """What a page shows has changed: its tab takes on the new name and icon."""
        self._update_looks()

    def _update_looks(self) -> None:
        """Only the open tab shows its name, and its close button."""
        strip = self._strip
        current = strip.currentIndex()
        metrics = strip.fontMetrics()
        for index in range(strip.count()):
            tab = self.tab(index)
            state = None if tab is self._shown else tab.state  # None: what is on screen
            # The kind of tab: the page's title from player.ui (already translated),
            # unless the page shows another kind ("Main Genres" on the Artists page).
            title = self._kind_title(tab.page, state) or self._titles.get(tab.page, "")
            name = self._name(tab.page) if state is None else str(tab.state.get("name", ""))
            icon = self._icon(tab.page, state)
            strip.setTabIcon(index, icon or self.page_icon(tab.page))
            shown_name = name or title
            if index == current:
                text = metrics.elidedText(shown_name, Qt.TextElideMode.ElideRight, NAME_WIDTH)
                strip.setTabText(index, text.replace("&", "&&"))  # (no shortcut letters)
            else:
                strip.setTabText(index, "")
            tooltip = f"{title}: {name}" if name and name != title else title
            if tab.pinned:
                tooltip = tr("{tab} (pinned)").format(tab=tooltip)
            strip.setTabToolTip(index, tooltip)
            self._set_button(index, self._make_button(tab) if index == current else None)

    def _closable(self, tab: OpenTab) -> bool:
        return not tab.pinned and (self._strip.count() > 1 or tab.page != NEW_TAB_PAGE)

    def _make_button(self, tab: OpenTab) -> QWidget:
        holder = QWidget()
        if not self._closable(tab):  # only room after the name, so the pill stays round
            holder.setFixedSize(NO_BUTTON_WIDTH, BUTTON_SIDE)
            return holder
        holder.setFixedSize(BUTTON_SIDE + BUTTON_END_GAP, BUTTON_SIDE)  # the button, and the gap after it
        button = QPushButton(holder)
        button.setObjectName("tabCloseButton")
        button.setIcon(self._asset_icon("x"))
        button.setToolTip(tr("Close this tab"))
        button.setFixedSize(BUTTON_SIDE, BUTTON_SIDE)
        button.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        button.move(0, 0)
        button.clicked.connect(lambda _checked=False, h=holder: self.close_tab(self._index_of(h)))
        return holder

    @staticmethod
    def _asset_icon(name: str) -> QIcon:
        return QIcon(str(theme.asset_path(f"{name}.svg")))

    def _index_of(self, button: QWidget) -> int:
        side = QTabBar.ButtonPosition.RightSide
        for index in range(self._strip.count()):
            if self._strip.tabButton(index, side) is button:
                return index
        return -1

    def _set_button(self, index: int, button: QWidget | None) -> None:
        side = QTabBar.ButtonPosition.RightSide
        old = self._strip.tabButton(index, side)
        if old is None and button is None:
            return
        self._strip.setTabButton(index, side, button)
        if old is not None:
            old.hide()
            old.deleteLater()

    def _show_menu(self, index: int, position: QPoint) -> None:
        menu = QMenu(self._strip)
        menu.addAction(self._asset_icon("plus"), tr("New Tab"), self.new_tab)
        if index >= 0:
            tab = self.tab(index)
            show_in = menu.addMenu(self._icons.get(NEW_TAB_PAGE, QIcon()), tr("Show in This Tab"))
            for button, page, state in self._choices:
                action = show_in.addAction(button.icon(), button.text())
                action.triggered.connect(
                    lambda _checked=False, p=page, st=state: self.show_in_tab(index, p, st)
                )
            menu.addSeparator()
            if tab.pinned:
                menu.addAction(self._asset_icon("pin-off"), tr("Unpin Tab"), lambda: self.set_pinned(index, False))
            else:
                menu.addAction(self._asset_icon("pin"), tr("Pin Tab"), lambda: self.set_pinned(index, True))
            menu.addSeparator()
            close = menu.addAction(self._asset_icon("x"), tr("Close Tab"), lambda: self.close_tab(index))
            close.setEnabled(self._closable(tab))
            others = menu.addAction(
                self._asset_icon("circle-x"), tr("Close Other Tabs"), lambda: self.close_other_tabs(index)
            )
            others.setEnabled(any(not t.pinned and t is not tab for t in self._tabs()))
        menu.exec(position)
        menu.deleteLater()

    # ----- kept between runs -----

    def save(self) -> None:
        """Remember the open tabs; the open one with what it shows now."""
        shown = self._shown
        tabs = []
        for tab in self._tabs():
            state = self._capture(tab.page) if tab is shown else tab.state
            tabs.append({"page": tab.page, "pinned": tab.pinned, "state": state})
        self._settings.setValue(TABS_KEY, json.dumps(tabs))
        self._settings.setValue(CURRENT_KEY, self._strip.currentIndex())

    def restore_tabs(self) -> None:
        """Open the tabs that were open when the app last closed."""
        tabs = self._saved_tabs()
        current = self._settings.value(CURRENT_KEY, 0, type=int)
        if not tabs:  # the first time: a tab for every page, as before tabs could close
            tabs = [OpenTab(page) for page in self._titles if page != NEW_TAB_PAGE]
            old = self._settings.value(OLD_OPEN_TAB_KEY, "", type=str)
            current = next((i for i, tab in enumerate(tabs) if tab.page == old), 0)
        self._strip.blockSignals(True)
        for tab in tabs:
            self._insert(self._strip.count(), tab)
        self._strip.setCurrentIndex(max(0, min(current, len(tabs) - 1)))
        self._strip.blockSignals(False)
        self._open(self._strip.currentIndex(), keep_previous=False)

    def _saved_tabs(self) -> list[OpenTab]:
        try:
            saved = json.loads(self._settings.value(TABS_KEY, "", type=str) or "[]")
        except ValueError:
            return []
        tabs = []
        for entry in saved if isinstance(saved, list) else []:
            if isinstance(entry, dict) and entry.get("page") in self._titles:
                state = entry.get("state")
                tabs.append(OpenTab(entry["page"], bool(entry.get("pinned")), state if isinstance(state, dict) else {}))
        return tabs
