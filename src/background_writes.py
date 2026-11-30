"""Database writes done away from the window, one after another.

A library scan writes the whole library in one long transaction from a thread of
its own. A write from the window in the meantime (the session, which is saved
every half minute, or a play count) has to wait for it, and the window stood
still until it could. Handed to BackgroundWrites, they wait on their own thread.
"""

import sqlite3
from collections.abc import Callable

from PySide6.QtCore import QObject, QThreadPool, Signal, Slot


class BackgroundWrites(QObject):
    """Runs database writes on a thread of their own, in the order they were given."""

    _finished = Signal(object, object)  # what to call with the result, the result

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)  # one at a time, so they happen in order
        self._finished.connect(self._call_back)  # on the window's thread

    def run(self, work: Callable[[], object], then: Callable[[object], None] | None = None) -> None:
        """Do `work` soon; then, back on the window's thread, `then` gets its result.
        A write that fails is let go, as the window could do nothing about it."""

        def task() -> None:
            try:
                result = work()
            except (sqlite3.Error, OSError):
                return
            if then is not None:
                self._finished.emit(then, result)

        self._pool.start(task)

    def wait(self) -> None:
        """Wait until every write given so far is done (before quitting)."""
        self._pool.waitForDone()

    @Slot(object, object)
    def _call_back(self, then: Callable[[object], None], result: object) -> None:
        then(result)
