"""Watching the library folder, so new, changed, moved and deleted songs show up
without a rescan.

The system tells about changes in each watched folder (QFileSystemWatcher watches
folders, not whole trees, so every folder is added). Changes come in bursts
(copying an album is many), so they are gathered for a few seconds, then only the
folders that changed are looked at again (FolderScanTask): files whose size or
date differ from the library's record are read again, new files are read, and
missing ones dropped. A file that went missing while one of the same size and date
appeared is taken as moved, so it keeps its plays and rating.

Where the system cannot tell (network drives, or more folders than it lets one
program watch), the library is looked over every few minutes instead.
"""

import os
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QRunnable, QThreadPool, QTimer, Signal

from src import library_db
from src.library_db import LibraryInfo, ScannedTrack
from src.music_library import SUPPORTED_EXTENSIONS

QUIET_MS = 3000  # changes are looked at once the folder has been quiet this long
MAX_WAIT_MS = 30000  # but not later than this after the first change (a long copy)
POLL_MS = 5 * 60 * 1000  # how often to look over a library that cannot be watched
NETWORK_FILE_SYSTEMS = {
    "nfs", "nfs4", "cifs", "smb3", "smbfs", "fuse.sshfs", "sshfs", "9p", "davfs",
    "fuse.gvfsd-fuse", "afs", "ncpfs", "fuse.rclone",
}


def _folders(root: Path) -> list[Path]:
    """The library folder and all folders in it, hidden ones left out."""
    found = [root]
    for current, subdirs, _files in os.walk(root):
        subdirs[:] = [name for name in subdirs if not name.startswith(".")]
        found.extend(Path(current) / name for name in subdirs)
    return found


def is_network_folder(path: Path) -> bool:
    """Whether `path` is on a network drive, where change notices do not come."""
    if sys.platform == "win32":
        text = str(path)
        if text.startswith("\\\\"):
            return True
        try:
            import ctypes

            return ctypes.windll.kernel32.GetDriveTypeW(text[:3]) == 4  # DRIVE_REMOTE
        except Exception:
            return False
    try:
        best, kind = "", ""
        target = str(path.resolve())
        with open("/proc/mounts", encoding="utf-8") as mounts:
            for line in mounts:
                parts = line.split()
                if len(parts) >= 3:
                    point = parts[1].replace("\\040", " ")
                    inside = target == point or target.startswith(point.rstrip("/") + "/")
                    if inside and len(point) > len(best):
                        best, kind = point, parts[2]
        return kind in NETWORK_FILE_SYSTEMS
    except OSError:
        return False


def _snapshot(root: Path) -> dict[str, tuple]:
    """For looking a library over: each folder's audio files with their size and date."""
    snapshot: dict[str, tuple] = {}
    for folder in _folders(root):
        try:
            entries = []
            with os.scandir(folder) as found:
                for entry in found:
                    if entry.is_file() and Path(entry.name).suffix.lower() in SUPPORTED_EXTENSIONS:
                        stat = entry.stat()
                        entries.append((entry.name, stat.st_size, stat.st_mtime))
            snapshot[str(folder)] = tuple(sorted(entries))
        except OSError:
            continue
    return snapshot


class _Signals(QObject):
    folders_found = Signal(object, object)  # root, list of folders (watching)
    snapshot_made = Signal(object, object)  # root, snapshot (looking over)


class ChangesSignals(QObject):
    """For FolderScanTask: its result, delivered on the main thread."""

    found = Signal(object)  # a FolderChanges


class _Task(QRunnable):
    def __init__(self, work, then) -> None:
        super().__init__()
        self._work = work
        self._then = then

    def run(self) -> None:
        try:
            result = self._work()
        except Exception as error:  # never let a thread die silently
            print(f"MusicHive: watching the library: {error}", file=sys.stderr)
            return
        self._then(result)


class LibraryWatcher(QObject):
    """Tells (folders_changed) which folders of the watched library changed."""

    folders_changed = Signal(object)  # set of folders (Path), all inside the library

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._root: Path | None = None
        self._watcher: QFileSystemWatcher | None = None
        # The folders watched, kept here: asking the watcher for its list on every
        # change (thousands of folders, many changes while copying) is slow.
        self._watched: set[str] = set()
        self._pending: set[Path] = set()
        self._polling = False
        self._snapshot: dict[str, tuple] | None = None
        self._signals = _Signals(self)
        self._signals.folders_found.connect(self._on_folders_found)
        self._signals.snapshot_made.connect(self._on_snapshot)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._quiet = QTimer(self)
        self._quiet.setSingleShot(True)
        self._quiet.setInterval(QUIET_MS)
        self._quiet.timeout.connect(self._send)
        self._deadline = QTimer(self)
        self._deadline.setSingleShot(True)
        self._deadline.setInterval(MAX_WAIT_MS)
        self._deadline.timeout.connect(self._send)
        self._poll = QTimer(self)
        self._poll.setInterval(POLL_MS)
        self._poll.timeout.connect(self._look_over)

    @property
    def polling(self) -> bool:
        """Whether the library is looked over now and then rather than watched."""
        return self._polling

    def watch(self, root: Path | None) -> None:
        """Watch this library folder (None: none). Also call it after a rescan."""
        self.stop()
        self._root = root
        if root is None or not root.is_dir():
            return
        if is_network_folder(root):
            self._start_polling()
            return
        self._pool.start(_Task(
            lambda: _folders(root),
            lambda folders: self._signals.folders_found.emit(root, folders),
        ))

    def stop(self) -> None:
        self._root = None
        self._pending.clear()
        self._quiet.stop()
        self._deadline.stop()
        self._poll.stop()
        self._polling = False
        self._snapshot = None
        self._watched = set()
        if self._watcher is not None:
            self._watcher.directoryChanged.disconnect()
            self._watcher.deleteLater()
            self._watcher = None

    def _on_folders_found(self, root: Path, folders: list[Path]) -> None:
        if root != self._root:
            return  # another library was chosen meanwhile
        watcher = QFileSystemWatcher(self)
        left_out = watcher.addPaths([str(folder) for folder in folders])
        if left_out:
            # The system lets one program watch only so many folders.
            print(f"MusicHive: {len(left_out)} folders cannot be watched; "
                  "looking the library over every few minutes instead", file=sys.stderr)
            watcher.deleteLater()
            self._start_polling()
            return
        watcher.directoryChanged.connect(self._on_changed)
        self._watcher = watcher
        self._watched = set(watcher.directories())

    def _on_changed(self, folder_text: str) -> None:
        folder = Path(folder_text)
        if self._root is None:
            return
        self._pending.add(folder)
        # A new folder inside: watch it too, and the folders in it. Only folders not
        # watched yet are walked (a change in the library folder itself must not
        # walk the whole library).
        if self._watcher is not None and folder.is_dir():
            watched = self._watched
            new: list[str] = []
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        if (
                            entry.is_dir(follow_symlinks=False)
                            and not entry.name.startswith(".")
                            and entry.path not in watched
                        ):
                            new.extend(str(path) for path in _folders(Path(entry.path)))
            except OSError:
                pass
            if new:
                self._watcher.addPaths(new)
                watched.update(new)
        self._quiet.start()  # (again: the folder is not quiet yet)
        if not self._deadline.isActive():
            self._deadline.start()

    def _send(self) -> None:
        self._quiet.stop()
        self._deadline.stop()
        folders, self._pending = self._pending, set()
        if self._watcher is not None:
            # Once per burst: deleted folders drop out (the watcher lets them go), so
            # one made again under the same name is watched again.
            self._watched = set(self._watcher.directories())
        if folders and self._root is not None:
            self.folders_changed.emit(folders)

    # ----- looking over a library that cannot be watched -----

    def _start_polling(self) -> None:
        self._polling = True
        self._look_over()
        self._poll.start()

    def _look_over(self) -> None:
        root = self._root
        if root is not None:
            self._pool.start(_Task(
                lambda: _snapshot(root),
                lambda snapshot: self._signals.snapshot_made.emit(root, snapshot),
            ))

    def _on_snapshot(self, root: Path, snapshot: dict[str, tuple]) -> None:
        if root != self._root:
            return
        before, self._snapshot = self._snapshot, snapshot
        if before is None:
            return  # the first look: nothing to compare with yet
        changed = {Path(folder) for folder in set(before) | set(snapshot)
                   if before.get(folder) != snapshot.get(folder)}
        # A folder that went away changed its parent too.
        changed |= {folder.parent for folder in changed if str(folder) not in snapshot}
        if changed:
            self.folders_changed.emit({folder for folder in changed if folder.is_relative_to(root)})

    def shutdown(self) -> None:
        self.stop()
        self._pool.waitForDone(3000)


# ----- looking at the folders that changed -----


@dataclass
class FolderChanges:
    """What changed in some folders of a library, compared with its database."""

    library: LibraryInfo
    added: list[ScannedTrack] = field(default_factory=list)
    changed: list[ScannedTrack] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)  # relative paths
    moved: dict[str, str] = field(default_factory=dict)  # old relative path: new one
    covers: dict[str, bytes] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not (self.added or self.changed or self.removed or self.moved)


def _same_date(first: float | None, second: float | None) -> bool:
    return first is not None and second is not None and abs(first - second) < 0.01


def find_changes(
    library: LibraryInfo, folders: set[Path], cancel: threading.Event | None = None
) -> FolderChanges:
    """Compare the files in `folders` with what the library's database knows, and
    read the new and changed ones."""
    from src.library_scanner import scan_file  # it needs Qt's image classes

    root = library.root
    known = library_db.file_states(library.db_path)  # relative path: (size, date)
    changes = FolderChanges(library)
    on_disk: dict[str, tuple[int, float]] = {}
    looked_in: list[str] = []  # relative folder prefixes ("" for the library folder)
    for folder in sorted(folders):
        if not folder.is_relative_to(root):
            continue
        prefix = folder.relative_to(root).as_posix()
        prefix = "" if prefix == "." else prefix + "/"
        looked_in.append(prefix)
        if not folder.is_dir():
            continue
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith("."):
                continue
            path = Path(entry.path)
            try:
                if entry.is_dir(follow_symlinks=False):
                    inside = prefix + entry.name + "/"
                    if not any(rel.startswith(inside) for rel in known):
                        # A new folder (copied or moved in): everything in it is new.
                        for sub, subdirs, names in os.walk(path):
                            subdirs[:] = [n for n in subdirs if not n.startswith(".")]
                            for name in names:
                                if Path(name).suffix.lower() in SUPPORTED_EXTENSIONS:
                                    file = Path(sub) / name
                                    stat = file.stat()
                                    on_disk[file.relative_to(root).as_posix()] = (stat.st_size, stat.st_mtime)
                elif entry.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS:
                    stat = entry.stat()
                    on_disk[prefix + entry.name] = (stat.st_size, stat.st_mtime)
            except OSError:
                continue
    # Songs the library has in or below those folders that are gone.
    gone = [
        rel for rel in known
        if any(rel.startswith(prefix) for prefix in looked_in)
        and rel not in on_disk and not (root / rel).is_file()
    ]
    new = [rel for rel in on_disk if rel not in known]
    # Moved or renamed: gone from one place, there in another with the same size and date.
    by_stamp: dict[tuple, list[str]] = {}
    for rel in new:
        by_stamp.setdefault((on_disk[rel][0], round(on_disk[rel][1], 2)), []).append(rel)
    for rel in gone:
        size, date = known[rel]
        if size is None or date is None:
            continue
        candidates = by_stamp.get((size, round(date, 2)))
        if candidates:
            changes.moved[rel] = candidates.pop(0)
    moved_to = set(changes.moved.values())
    changes.removed = [rel for rel in gone if rel not in changes.moved]
    undecodable: set[str] = set()
    for rel in sorted(new):
        if cancel is not None and cancel.is_set():
            return FolderChanges(library)
        if rel not in moved_to:
            changes.added.append(scan_file(root / rel, root, changes.covers, undecodable))
    for rel, (size, date) in sorted(on_disk.items()):
        if rel in known and rel not in moved_to:
            old_size, old_date = known[rel]
            if old_size != size or not _same_date(old_date, date):
                if cancel is not None and cancel.is_set():
                    return FolderChanges(library)
                changes.changed.append(scan_file(root / rel, root, changes.covers, undecodable))
    return changes


class FolderScanTask(QRunnable):
    """Runs find_changes() on a background thread; `done` (a ChangesSignals.found
    signal's emit) gets the FolderChanges."""

    def __init__(self, library: LibraryInfo, folders: set[Path], done) -> None:
        super().__init__()
        self._library = library
        self._folders = folders
        self._done = done
        self.cancel = threading.Event()

    def run(self) -> None:
        try:
            changes = find_changes(self._library, self._folders, self.cancel)
        except Exception as error:  # never let a thread die silently
            print(f"MusicHive: looking at changed folders: {error}", file=sys.stderr)
            return
        if not self.cancel.is_set():
            self._done(changes)
