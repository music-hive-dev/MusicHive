"""Putting the main window back where it was on Wayland.

Elsewhere restoreGeometry() brings back the place along with the size, but on
Wayland a program cannot place its window or see where it is, so there KDE's
window manager does it with a script, like for the mini player.
"""

from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QSettings
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

from src.kwin_script import listen_for_positions, position_for_script, run_kwin_script, saved_position

POSITION_KEY = "windowPosition"  # saved as "x,y", where the window manager put the frame
SCRIPT_NUMBER_KEY = "windowScriptNumber"
KWIN_SCRIPT = Path(__file__).parent.parent / "assets" / "main_window_kwin.js"
KWIN_SCRIPT_NAME = "musichive_main_window"
DBUS_SERVICE = "org.musichive.MainWindow"  # also in the script
DBUS_PATH = "/MainWindow"  # also in the script


class WindowPlace(QObject):
    """Has the window manager put `window` back in its place each time it opens."""

    def __init__(self, window: QWidget, settings: QSettings) -> None:
        super().__init__(window)
        self._window = window
        self._settings = settings
        if QGuiApplication.platformName().startswith("wayland"):
            self._receiver = listen_for_positions(self, DBUS_SERVICE, DBUS_PATH, self._save_position)
            window.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        # Also after the tray hid it: on Wayland it then opens as a new window.
        if event.type() == QEvent.Type.Show:
            self._run_kwin_script()
        return False

    def _save_position(self, position: str) -> None:
        self._settings.setValue(POSITION_KEY, position)

    def _run_kwin_script(self) -> None:
        # A maximized window fills the screen anyway; moving it would undo that.
        position = None if self._window.isMaximized() else saved_position(self._settings, POSITION_KEY)
        run_kwin_script(
            KWIN_SCRIPT,
            KWIN_SCRIPT_NAME,
            self._settings,
            SCRIPT_NUMBER_KEY,
            {
                "__SAVED_POSITION__": position_for_script(position),
                "__PID__": str(QCoreApplication.applicationPid()),
            },
        )
