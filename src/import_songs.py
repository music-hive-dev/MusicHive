"""Importing songs: files and folders dropped on the window, or chosen in File >
Import, are copied (or moved) into a library and added to it.

The Import window asks where they go and what happens to them afterwards
(Auto-Tag, levelling, a playlist); main.py does those afterwards steps, as they
work on the open library. The copying runs on a background thread.
"""

import os
import shutil
import threading
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QRunnable, Signal
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QWidget

from src import library_db
from src.i18n import tr
from src.scrobbling_dialog import load_dialog
from src.library_db import LibraryInfo, ScannedTrack
from src.music_library import SUPPORTED_EXTENSIONS, find_audio_files
from src.organise_files import TEMPLATE_KEY, render_stem, tag_values, template_parts, template_problem
from src.track_metadata import find_folder_cover

DEFAULT_TEMPLATE = "<albumartist>/<album>/<trackno> - <title> - <artist>"  # as Organise Files
LAYOUT_KEY = "import/layout"
MOVE_KEY = "import/move"
AUTO_TAG_KEY = "import/autoTag"
LEVEL_KEY = "import/level"
RELEVEL_KEY = "import/relevel"
KEEP_FOLDERS, BY_TEMPLATE = 0, 1  # the entries of importLayout, in order
NO_PLAYLIST, NEW_PLAYLIST = 0, 1  # the first entries of importPlaylist; playlists follow


@dataclass
class Source:
    """A song to import, and the folder its relative place is counted from."""

    path: Path
    base: Path  # with "keep the folders", the song goes to <library>/<path relative to base>


def collect(paths: list[Path]) -> list[Source]:
    """The songs among dropped or chosen files and folders, each once, in order.
    A dropped folder keeps its own name inside the library."""
    found: dict[Path, Source] = {}
    for path in paths:
        if path.is_dir():
            for song in find_audio_files(path):
                found.setdefault(song, Source(song, path.parent))
        elif path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS:
            found.setdefault(path, Source(path, path.parent))
    return list(found.values())


def inside(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except OSError:
        return False


@dataclass
class ImportOptions:
    library: LibraryInfo
    move: bool = False  # move the files rather than copy them
    layout: int = KEEP_FOLDERS
    template: str = DEFAULT_TEMPLATE
    auto_tag: bool = False
    level: bool = False
    relevel: bool = False  # measure the imported songs again, even if they carry volume tags
    playlist: str | None = None  # the playlist to add them to; None for none
    new_playlist: bool = False  # `playlist` is to be made


@dataclass
class ImportResult:
    options: ImportOptions
    tracks: list[ScannedTrack] = field(default_factory=list)  # added to the library
    covers: dict[str, bytes] = field(default_factory=dict)
    already: int = 0  # songs the library had already
    failures: list[tuple[str, str]] = field(default_factory=list)  # (file name, reason)
    stopped: bool = False


def ask_import(
    ui_path: Path,
    parent: QWidget,
    settings,
    sources: list[Source],
    libraries: list[LibraryInfo],
    current: LibraryInfo | None,
    playlists: list[str],
    auto_tag_options,
) -> ImportOptions | None:
    """Show the Import window. `playlists` are those songs can be added to, and
    `auto_tag_options()` shows the Auto-Tag choices. None if cancelled."""
    d = load_dialog(ui_path, parent)
    folders = {source.path.parent for source in sources}
    d.importSummary.setText(
        tr("%n song(s) to import", "", len(sources))
        + (" " + tr("from '{folder}'").format(folder=next(iter(folders)).name) if len(folders) == 1 else "")
    )
    for library in libraries:
        d.importLibrary.addItem(library.name, library.id)
    if current is not None:
        d.importLibrary.setCurrentIndex(max(0, d.importLibrary.findData(current.id)))
    d.importMove.setChecked(settings.value(MOVE_KEY, False, type=bool))
    d.importLayout.setCurrentIndex(settings.value(LAYOUT_KEY, KEEP_FOLDERS, type=int))
    d.importTemplate.setText(settings.value(TEMPLATE_KEY, DEFAULT_TEMPLATE, type=str) or DEFAULT_TEMPLATE)
    d.importAutoTag.setChecked(settings.value(AUTO_TAG_KEY, False, type=bool))
    d.importLevel.setChecked(settings.value(LEVEL_KEY, False, type=bool))
    d.importRelevel.setChecked(settings.value(RELEVEL_KEY, False, type=bool))
    d.importRelevel.setEnabled(d.importLevel.isChecked())
    d.importLevel.toggled.connect(d.importRelevel.setEnabled)
    for name in playlists:
        d.importPlaylist.addItem(name)
    first_folder = sources[0].path.parent.name if sources else ""
    d.importPlaylistName.setText(first_folder)
    d.importAutoTagOptions.clicked.connect(lambda _checked=False: auto_tag_options(len(sources)))
    ok = d.importButtonBox.button(QDialogButtonBox.StandardButton.Ok)
    ok.setText(tr("Import"))

    def chosen_library() -> LibraryInfo | None:
        wanted = d.importLibrary.currentData()
        return next((library for library in libraries if library.id == wanted), None)

    def update() -> None:
        library = chosen_library()
        is_open = library is not None and current is not None and library.id == current.id
        # Files already in the chosen library's folder stay where they are.
        outside = [s for s in sources if library is None or not inside(s.path, library.root)]
        d.importWhereGroup.setEnabled(bool(outside))
        by_template = d.importLayout.currentIndex() == BY_TEMPLATE
        d.importTemplateLabel.setVisible(by_template)
        d.importTemplate.setVisible(by_template)
        problem = template_problem(d.importTemplate.text()) if d.importLayout.currentIndex() == BY_TEMPLATE else None
        d.importTemplateProblem.setText(problem or "")
        d.importTemplateProblem.setVisible(bool(problem))
        # Auto-Tag and playlists work on the library that is open.
        for widget in (d.importAutoTag, d.importAutoTagOptions, d.importPlaylist, d.importPlaylistName):
            widget.setEnabled(is_open)
            widget.setToolTip("" if is_open else tr("Only for the library that is open"))
        d.importPlaylistName.setVisible(d.importPlaylist.currentIndex() == NEW_PLAYLIST)
        ok.setEnabled(library is not None and not problem and bool(sources))

    d.importLibrary.currentIndexChanged.connect(lambda _i: update())
    d.importLayout.currentIndexChanged.connect(lambda _i: update())
    d.importTemplate.textChanged.connect(lambda _t: update())
    d.importPlaylist.currentIndexChanged.connect(lambda _i: update())
    update()
    d.importButtonBox.accepted.connect(d.accept)
    d.importButtonBox.rejected.connect(d.reject)
    accepted = d.exec() == QDialog.DialogCode.Accepted
    library = chosen_library()
    if not accepted or library is None:
        d.deleteLater()
        return None
    is_open = current is not None and library.id == current.id
    settings.setValue(MOVE_KEY, d.importMove.isChecked())
    settings.setValue(LAYOUT_KEY, d.importLayout.currentIndex())
    settings.setValue(AUTO_TAG_KEY, d.importAutoTag.isChecked())
    settings.setValue(LEVEL_KEY, d.importLevel.isChecked())
    settings.setValue(RELEVEL_KEY, d.importRelevel.isChecked())
    playlist_index = d.importPlaylist.currentIndex()
    playlist = None
    if is_open and playlist_index == NEW_PLAYLIST:
        playlist = d.importPlaylistName.text().strip() or None
    elif is_open and playlist_index > NEW_PLAYLIST:
        playlist = d.importPlaylist.currentText()
    options = ImportOptions(
        library=library,
        move=d.importMove.isChecked(),
        layout=d.importLayout.currentIndex(),
        template=d.importTemplate.text().strip() or DEFAULT_TEMPLATE,
        auto_tag=is_open and d.importAutoTag.isChecked(),
        level=d.importLevel.isChecked(),
        relevel=d.importLevel.isChecked() and d.importRelevel.isChecked(),
        playlist=playlist,
        new_playlist=is_open and playlist_index == NEW_PLAYLIST and playlist is not None,
    )
    d.deleteLater()
    return options


def _free_place(root: Path, rel: str, taken: set[str]) -> str:
    """`rel`, or with " (2)" and so on if a file or an earlier import has it."""
    path = Path(rel)
    stem, suffix = path.with_suffix("").as_posix(), path.suffix
    candidate, number = rel, 2
    while candidate in taken or os.path.lexists(root / candidate):
        candidate = f"{stem} ({number}){suffix}"
        number += 1
    taken.add(candidate)
    return candidate


class ImportSignals(QObject):
    progress = Signal(int, int)  # songs done, total
    finished = Signal(object)  # an ImportResult


class ImportTask(QRunnable):
    """Copies or moves the songs into the library folder and reads them."""

    def __init__(self, sources: list[Source], options: ImportOptions, signals: ImportSignals) -> None:
        super().__init__()
        self._sources = sources
        self._options = options
        self._signals = signals
        self.cancel = threading.Event()

    def run(self) -> None:
        from src.library_scanner import scan_file  # it needs Qt's image classes

        options = self._options
        root = options.library.root
        result = ImportResult(options)
        try:
            known = set(library_db.track_paths(options.library.db_path))
        except Exception as error:  # an unreadable database: nothing can be added
            result.failures.append((options.library.name, str(error)))
            self._signals.finished.emit(result)
            return
        parts = template_parts(options.template)
        taken: set[str] = set()
        undecodable: set[str] = set()
        folders_done: dict[Path, set[Path]] = {}  # source folder: folders its songs went to
        total = len(self._sources)
        for done, source in enumerate(self._sources, start=1):
            if self.cancel.is_set():
                result.stopped = True
                break
            path = source.path
            try:
                if inside(path, root):
                    # Already in the library's folder: stays where it is.
                    rel = path.resolve().relative_to(root.resolve()).as_posix()
                    if rel in known:
                        result.already += 1
                    else:
                        result.tracks.append(scan_file(root / rel, root, result.covers, undecodable))
                        known.add(rel)
                else:
                    if options.layout == BY_TEMPLATE:
                        read = scan_file(path, path.parent, {}, undecodable)
                        values = tag_values(read.info, read.info.title != path.stem)
                        rel = render_stem(parts, values, read.info.title) + path.suffix.lower()
                    else:
                        rel = path.relative_to(source.base).as_posix()
                    rel = _free_place(root, rel, taken)
                    target = root / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if options.move:
                        shutil.move(str(path), str(target))
                    else:
                        shutil.copy2(path, target)
                    folders_done.setdefault(path.parent, set()).add(target.parent)
                    result.tracks.append(scan_file(target, root, result.covers, undecodable))
                    known.add(rel)
            except OSError as error:
                result.failures.append((path.name, error.strerror or str(error)))
            self._signals.progress.emit(done, total)
        # A folder's cover image goes along, if its songs all went to one folder.
        for source_folder, targets in folders_done.items():
            found = find_folder_cover(str(source_folder))
            if found is None or len(targets) != 1:
                continue
            target = next(iter(targets))
            try:
                if find_folder_cover(str(target)) is None:
                    if options.move and not find_audio_files(source_folder, recursive=False):
                        shutil.move(found, str(target / Path(found).name))
                    else:
                        shutil.copy2(found, target / Path(found).name)
            except OSError:
                pass  # a missing cover image is not worth reporting over the songs
        self._signals.finished.emit(result)


class FileDropFilter(QObject):
    """Lets files and folders be dropped anywhere on `window` from outside
    MusicHive. Installed on the application, so it comes before the widgets (a song
    table would otherwise take the drop). Drags from inside MusicHive (songs dragged
    to a playlist) are left alone."""

    dropped = Signal(list)  # list of Path

    def __init__(self, window, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._window = window

    @staticmethod
    def _paths(event) -> list[Path]:
        data = event.mimeData()
        if event.source() is not None or data is None or not data.hasUrls():
            return []
        return [Path(url.toLocalFile()) for url in data.urls() if url.isLocalFile()]

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if kind not in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            return False
        if not hasattr(watched, "window") or not callable(watched.window) or watched.window() is not self._window:
            return False
        if kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
            if self._paths(event):
                event.acceptProposedAction()
                return True
        elif kind == QEvent.Type.Drop:
            paths = self._paths(event)
            if paths:
                event.acceptProposedAction()
                self.dropped.emit(paths)
                return True
        return False
