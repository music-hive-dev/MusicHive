"""KWin scripts, for what a program cannot do itself on Wayland: put its windows
back where they were, keep one on top, and hear where they were dragged.

Only KDE's window manager runs these; other desktops don't have the service
and ignore the messages.
"""

import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, QStandardPaths, Slot

if sys.platform != "win32":  # the Windows build's Qt has no D-Bus; only KWin needs it
    from PySide6.QtDBus import QDBusConnection, QDBusMessage


class PositionReceiver(QObject):
    """KWin calls this over D-Bus when the window has been dragged somewhere."""

    def __init__(self, parent: QObject, save: Callable[[str], None]) -> None:
        super().__init__(parent)
        self._save = save

    @Slot(str)
    def savePosition(self, position: str) -> None:
        self._save(position)


def listen_for_positions(
    parent: QObject, service: str, path: str, save: Callable[[str], None]
) -> PositionReceiver:
    """Have `save` called with "x,y" when a script reports a window's new place
    to `service` and `path` (where the script sends it).

    Every window needs its own path: the services all share one connection to
    the bus, so a message reaches whatever is at the path, whichever service it
    was sent to, and a second object at the same path is refused."""
    receiver = PositionReceiver(parent, save)
    bus = QDBusConnection.sessionBus()
    bus.registerService(service)
    bus.registerObject(path, receiver, QDBusConnection.RegisterOption.ExportAllSlots)
    return receiver


def saved_position(settings: QSettings, key: str) -> tuple[int, int] | None:
    """A position saved as "x,y", or None if there is none."""
    try:
        x, y = map(int, settings.value(key, "", type=str).split(","))
    except ValueError:
        return None
    return x, y


def position_for_script(position: tuple[int, int] | None) -> str:
    """A position as JavaScript: {x: 1, y: 2}, or null."""
    return f"{{x: {position[0]}, y: {position[1]}}}" if position else "null"


def run_kwin_script(
    source: Path,
    name: str,
    settings: QSettings,
    number_key: str,
    replacements: dict[str, str],
) -> None:
    """Load the script in `source` into KWin and start it, with each key of
    `replacements` in its text replaced by the value."""
    text = source.read_text(encoding="utf-8")
    for placeholder, value in replacements.items():
        text = text.replace(placeholder, value)
    folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.RuntimeLocation)
    script = Path(folder) / f"{name}.js"
    script.write_text(text, encoding="utf-8")

    # Every run gets a new name: KWin still knows an unloaded script for a
    # moment, and refuses to load another one with the same name.
    number = settings.value(number_key, 0, type=int)
    settings.setValue(number_key, number + 1)
    previous_name = f"{name}{number or ''}"
    new_name = f"{name}{number + 1}"

    bus = QDBusConnection.sessionBus()
    for method, arguments in (
        ("unloadScript", [previous_name]),
        ("loadScript", [str(script), new_name]),
        ("start", []),
    ):
        message = QDBusMessage.createMethodCall(
            "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", method
        )
        message.setArguments(arguments)
        bus.send(message)
