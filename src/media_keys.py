"""The keyboard's media keys on Windows, wherever the focus is.

On Linux the media keys reach MusicHive through MPRIS (src/mpris.py). Windows
gives them to the program in front, so MusicHive claims them for itself with
Windows' own hotkey call (RegisterHotKey); the WM_HOTKEY messages that follow are
picked out of Qt's stream of native messages. Only one program can hold a hotkey:
keys another program holds already are left to it, and the app says so.
"""

import sys
from collections.abc import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QTimer, Signal

WM_HOTKEY = 0x0312
MOD_NOREPEAT = 0x4000  # one message per press, not one per auto-repeat

PLAY_PAUSE, NEXT, PREVIOUS, STOP = "play_pause", "next", "previous", "stop"
# Each key: (hotkey id, Windows virtual-key code, name for messages)
KEYS = {
    PLAY_PAUSE: (0xB301, 0xB3, "Play/Pause"),
    NEXT: (0xB001, 0xB0, "Next"),
    PREVIOUS: (0xB101, 0xB1, "Previous"),
    STOP: (0xB201, 0xB2, "Stop"),
}


class _HotkeyFilter(QAbstractNativeEventFilter):
    """Turns WM_HOTKEY messages for our ids into calls of `on_key(name)`."""

    def __init__(self, ids: dict[int, str], on_key: Callable[[str], None]) -> None:
        super().__init__()
        self._ids = ids
        self._on_key = on_key

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            return False, 0
        try:
            from ctypes import wintypes

            msg = wintypes.MSG.from_address(int(message))
        except (TypeError, ValueError, OSError):
            return False, 0
        if msg.message != WM_HOTKEY or msg.wParam not in self._ids:
            return False, 0
        name = self._ids[msg.wParam]
        QTimer.singleShot(0, lambda: self._on_key(name))  # not inside Windows' dispatch
        return True, 0


class MediaKeys(QObject):
    """Claims the media keys on Windows while switched on; does nothing elsewhere."""

    pressed = Signal(str)  # PLAY_PAUSE, NEXT, PREVIOUS or STOP
    taken_elsewhere = Signal(list)  # names of keys another program holds

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._window_id = 0
        self._registered: list[int] = []
        self._filter: _HotkeyFilter | None = None

    @staticmethod
    def available() -> bool:
        return sys.platform == "win32"

    @property
    def active(self) -> bool:
        return bool(self._registered)

    def start(self, window_id: int) -> None:
        """Claim the keys for the window with this native id (its winId())."""
        if not self.available() or self._registered:
            return
        import ctypes

        from PySide6.QtCore import QCoreApplication

        user32 = ctypes.windll.user32
        self._window_id = window_id
        taken = []
        ids = {}
        for name, (hotkey_id, key_code, label) in KEYS.items():
            if user32.RegisterHotKey(window_id, hotkey_id, MOD_NOREPEAT, key_code):
                self._registered.append(hotkey_id)
                ids[hotkey_id] = name
            else:
                taken.append(label)
        if ids:
            self._filter = _HotkeyFilter(ids, self.pressed.emit)
            QCoreApplication.instance().installNativeEventFilter(self._filter)
        if taken:
            self.taken_elsewhere.emit(taken)

    def stop(self) -> None:
        """Give the keys back to Windows."""
        if not self._registered:
            return
        import ctypes

        from PySide6.QtCore import QCoreApplication

        for hotkey_id in self._registered:
            ctypes.windll.user32.UnregisterHotKey(self._window_id, hotkey_id)
        self._registered.clear()
        if self._filter is not None:
            QCoreApplication.instance().removeNativeEventFilter(self._filter)
            self._filter = None
