"""Tools > Fix Listens on ListenBrainz (fix_listens.ui): listens that name a song
differently from the library now (its tags were corrected, or its plays were
re-linked) are replaced by listens under the right names.

A listen belongs to a play of the open library when the play log has a play at the
same second: MusicHive sends a play with the time it logs it, and imported history
keeps the times it came with. Nothing is matched by being merely close in time, so
another song played a moment later can never be taken for it.

Fixing sends the corrected listen first and then removes the old one, so a failure
halfway leaves a listen twice rather than not at all. ListenBrainz removes listens
about once an hour; until then a new search finds the old one again, but as the
right one is already there, it is only removed, not sent again. Last.fm cannot do
any of this: its API can neither remove scrobbles nor take ones older than two weeks.
"""

import bisect
import sqlite3
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtWidgets import QDialogButtonBox, QMessageBox, QTreeWidgetItem, QWidget

from src import library_db, listenbrainz
from src.i18n import tr
from src.link_plays import TITLE_AT_LEAST, candidate, title_forms, title_likeness
from src.scrobbling_dialog import load_dialog
from src.subsonic import match_key
from src.track_list import TrackListModel
from src.track_metadata import LATIN_TAGS

SAME_SECOND = 1.0  # a listen and a logged play this close in time are the same play
SEND_BATCH = 100  # corrected listens sent per request


@dataclass(frozen=True)
class Song:
    """A library song as its listens should name it."""

    entry: dict  # a play as listenbrainz.submit takes it, without its time
    keys: frozenset[str]  # every match_key the song may go by (Localised names too)
    titles: tuple[str, ...] = ()  # its titles, cleaned (link_plays.candidate)
    linked: frozenset[str] = frozenset()  # match_keys of plays linked to it by hand


@dataclass
class Correction:
    listened_at: int
    msid: str  # the old listen's recording_msid, which removing it needs
    artist: str  # as the old listen names it
    title: str
    rel_path: str
    resend: bool = True  # False: the corrected listen is already there


@dataclass
class Group:
    """The corrections of one way of naming one song, as the list shows them."""

    artist: str
    title: str
    rel_path: str
    corrections: list[Correction] = field(default_factory=list)


def song_keys(artists: list[str], titles: list[str]) -> frozenset[str]:
    return frozenset(match_key(a, t) for a in artists if a for t in titles if t)


def make_song(entry: dict, artists: list[str], titles: list[str], linked: frozenset[str] = frozenset()) -> Song:
    """`titles`: the song's title, then its Localised one (or "")."""
    latin = titles[1] if len(titles) > 1 else ""
    return Song(entry, song_keys(artists, titles), candidate(-1, titles[0], artists, latin).titles, linked)


def is_renamed(artist: str, title: str, song: Song) -> bool:
    """Whether a listen at the time of a play of `song` is that play under older
    names: linked to it by hand, or with a title like its own. Two songs can be
    logged at the same second (two players, a portable player's log); a listen of
    a quite different title is the other one, and must stay."""
    if match_key(artist, title) in song.linked:
        return True
    return title_likeness(title_forms(title), song.titles) >= TITLE_AT_LEAST


def find_outdated(listens: list[dict], log: list[tuple[float, str]], songs: dict[str, Song]) -> list[Group]:
    """Listens (as ListenBrainz gives them) of logged plays [(time, relative path),
    sorted] whose names fit none of the song's, grouped, the biggest group first."""
    times = [when for when, _rel_path in log]

    def song_at(when: int) -> str | None:
        start = bisect.bisect_left(times, when - SAME_SECOND)
        found = {log[i][1] for i in range(start, len(log)) if log[i][0] <= when + SAME_SECOND}
        return found.pop() if len(found) == 1 else None  # two songs at once: leave it alone

    right_at: set[tuple[int, str]] = set()  # (time, song) of listens already named right
    outdated: list[Correction] = []
    for listen in listens:
        metadata = listen.get("track_metadata") or {}
        when = int(listen.get("listened_at") or 0)
        msid = str(listen.get("recording_msid") or (metadata.get("additional_info") or {}).get("recording_msid") or "")
        rel_path = song_at(when) if when else None
        song = songs.get(rel_path) if rel_path else None
        if song is None:
            continue
        artist, title = str(metadata.get("artist_name") or ""), str(metadata.get("track_name") or "")
        if match_key(artist, title) in song.keys:
            right_at.add((when, rel_path))
        elif msid and is_renamed(artist, title, song):
            outdated.append(Correction(when, msid, artist, title, rel_path))
    groups: dict[tuple[str, str, str], Group] = {}
    for correction in outdated:
        correction.resend = (correction.listened_at, correction.rel_path) not in right_at
        key = (correction.artist, correction.title, correction.rel_path)
        groups.setdefault(key, Group(*key)).corrections.append(correction)
    return sorted(groups.values(), key=lambda g: (-len(g.corrections), g.artist.casefold(), g.title.casefold()))


def apply_corrections(
    token: str,
    corrections: list[Correction],
    songs: dict[str, Song],
    progress: Callable[[int, int], None],
    stop: threading.Event,
) -> int:
    """Send the corrected listens and remove the old ones, a batch at a time.
    Returns how many were fixed. Raises listenbrainz.ListenBrainzError."""
    done = 0
    for start in range(0, len(corrections), SEND_BATCH):
        if stop.is_set():
            break
        batch = corrections[start:start + SEND_BATCH]
        entries = [
            {**songs[c.rel_path].entry, "timestamp": c.listened_at} for c in batch if c.resend
        ]
        if entries:
            listenbrainz.with_rate_limit(lambda: listenbrainz.submit(token, entries, "import"))
        for correction in batch:
            listenbrainz.with_rate_limit(
                lambda c=correction: listenbrainz.delete_listen(token, c.listened_at, c.msid)
            )
            done += 1
            progress(done, len(corrections))
            if stop.is_set():
                break
    return done


# ----- the window -----


class _Signals(QObject):
    progress = Signal(int, int)  # pages read, or listens fixed; and of how many
    found = Signal(object)  # the listens read
    fixed = Signal(int)
    failed = Signal(str)


class _Task(QRunnable):
    def __init__(self, work: Callable[[], object], done: Signal, signals: _Signals) -> None:
        super().__init__()
        self._work = work
        self._done = done
        self._signals = signals

    def run(self) -> None:
        try:
            self._done.emit(self._work())
        except listenbrainz.ListenBrainzError as error:
            self._signals.failed.emit(error.message)
        except Exception as error:  # never let a thread die silently
            print(f"MusicHive: fixing listens failed: {error!r}", file=sys.stderr)
            self._signals.failed.emit(str(error))


class FixListensDialog:
    """Connects fix_listens.ui: look for outdated listens, choose, fix."""

    def __init__(
        self,
        ui_path: Path,
        parent: QWidget,
        client: listenbrainz.ListenBrainzClient,
        model: TrackListModel,
        db_path: Callable[[], Path | None],
        rel_path_of: Callable[[int], str],
    ) -> None:
        self.client = client
        self.model = model
        self.db_path = db_path
        self.rel_path_of = rel_path_of
        self.songs: dict[str, Song] = {}
        self.busy = False
        self._stop = threading.Event()
        d = self.dialog = load_dialog(ui_path, parent)
        self._signals = _Signals(d)
        self._signals.progress.connect(self._on_progress)
        self._signals.found.connect(self._on_found)
        self._signals.fixed.connect(self._on_fixed)
        self._signals.failed.connect(self._on_failed)
        self._pool = QThreadPool(d)
        self._pool.setMaxThreadCount(1)
        self._reading = False  # what the progress is of: reading listens, or fixing them
        d.fixSearchButton.clicked.connect(self._search)
        d.fixApplyButton.clicked.connect(self._apply)
        d.fixStopButton.clicked.connect(self._stop.set)
        d.fixList.itemChanged.connect(lambda _item, _column: self._update_buttons())
        d.fixButtonBox.button(QDialogButtonBox.StandardButton.Close).clicked.connect(d.close)

    def open_dialog(self) -> None:
        d = self.dialog
        if not self.busy:
            if not self.client.has_token:
                d.fixStatus.setText(tr("Add a ListenBrainz token in Tools > Scrobbling first."))
            elif not d.fixList.topLevelItemCount():
                d.fixStatus.setText(tr("Look for listens that name a song differently from your library."))
        self._update_buttons()
        d.show()
        d.raise_()
        d.activateWindow()

    # ----- what the library says -----

    def _read_library(self) -> list[tuple[float, str]] | None:
        """Read the songs and the play log of the open library (None: none open)."""
        db_path = self.db_path()
        if db_path is None:
            return None
        latin_names = [LATIN_TAGS["title"], LATIN_TAGS["artist"], LATIN_TAGS["albumartist"]]
        with library_db.connect(db_path) as conn:
            log = sorted(conn.execute("SELECT played_at, rel_path FROM play_log"))
            links: dict[str, set[str]] = {}
            for play_key, rel_path in conn.execute("SELECT play_key, rel_path FROM song_links"):
                links.setdefault(rel_path, set()).add(play_key)
        tags = library_db.load_tag_values(db_path, latin_names + list(listenbrainz.MBID_FIELDS))
        self.songs = {}
        for row in range(self.model.rowCount()):
            info = self.model.info(row)
            if info is None:
                continue
            rel_path = self.rel_path_of(row)
            own = tags.get(rel_path, {})
            artists = [info.artist, info.album_artist, own.get(LATIN_TAGS["artist"], ""),
                       own.get(LATIN_TAGS["albumartist"], "")]
            titles = [info.title, own.get(LATIN_TAGS["title"], "")]
            entry = {
                "artist": info.artist,
                "title": info.title,
                "album": info.album,
                "duration": (info.duration_ms or 0) // 1000,
                "mbids": {name: own[name] for name in listenbrainz.MBID_FIELDS if own.get(name)},
            }
            self.songs[rel_path] = make_song(entry, artists, titles, frozenset(links.get(rel_path, ())))
        return log

    # ----- looking -----

    def _search(self) -> None:
        d = self.dialog
        if self.busy or not self.client.has_token:
            return
        try:
            self._log = self._read_library()
        except sqlite3.Error as error:
            d.fixStatus.setText(str(error))
            return
        if self._log is None:
            d.fixStatus.setText(tr("Open a library first."))
            return
        token, user = self.client.token, self.client.user_name
        progress = self._signals.progress.emit

        def work() -> list[dict]:
            name = user or listenbrainz.validate_token(token)
            if not name:
                raise listenbrainz.ListenBrainzError(401, tr("ListenBrainz did not accept the token; check it in the secrets file."))
            return list(listenbrainz.iter_listens(token, name, progress))

        self._start(reading=True, text=tr("Reading your listens from ListenBrainz…"))
        d.fixList.clear()
        self._pool.start(_Task(work, self._signals.found, self._signals))

    def _on_found(self, listens: list[dict]) -> None:
        self._finish()
        d = self.dialog
        groups = find_outdated(listens, self._log, self.songs)
        d.fixList.blockSignals(True)
        for group in groups:
            info = self.songs[group.rel_path].entry
            item = QTreeWidgetItem([
                str(len(group.corrections)),
                f"{group.title} – {group.artist}",
                f"{info['title']} – {info['artist']}",
            ])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Checked)
            item.setTextAlignment(0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            item.setData(0, Qt.ItemDataRole.UserRole, group)
            d.fixList.addTopLevelItem(item)
        d.fixList.blockSignals(False)
        for column in range(d.fixList.columnCount()):
            d.fixList.resizeColumnToContents(column)
        total = sum(len(group.corrections) for group in groups)
        if total:
            d.fixStatus.setText(tr(
                "{count} of your {listens} listens name their song differently from the library. "
                "Untick what should stay as it is.", "", total,
            ).format(count=f"{total:,}", listens=f"{len(listens):,}"))
        else:
            d.fixStatus.setText(tr("All {listens} listens of this library's songs already have the right names.").format(
                listens=f"{len(listens):,}",
            ))
        self._update_buttons()

    # ----- fixing -----

    def _chosen(self) -> list[Correction]:
        d = self.dialog
        chosen = []
        for index in range(d.fixList.topLevelItemCount()):
            item = d.fixList.topLevelItem(index)
            if item.checkState(0) == Qt.CheckState.Checked:
                chosen.extend(item.data(0, Qt.ItemDataRole.UserRole).corrections)
        return chosen

    def _apply(self) -> None:
        d = self.dialog
        corrections = self._chosen()
        if self.busy or not corrections:
            return
        box = QMessageBox(
            QMessageBox.Icon.Warning,
            tr("Replace listens?"),
            tr(
                "%n listen(s) will be removed from your ListenBrainz history and sent again "
                "under the names your library has now.\n\nRemoving listens cannot be undone. "
                "ListenBrainz removes them within about an hour; until then you may see both.",
                "",
                len(corrections),
            ),
            parent=d,
        )
        replace = box.addButton(tr("Replace"), QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is not replace:
            return
        token, songs, stop = self.client.token, dict(self.songs), self._stop
        progress = self._signals.progress.emit
        self._start(reading=False, text=tr("Replacing listens…"))
        self._pool.start(_Task(
            lambda: apply_corrections(token, corrections, songs, progress, stop),
            self._signals.fixed,
            self._signals,
        ))

    def _on_fixed(self, done: int) -> None:
        self._finish()
        d = self.dialog
        d.fixList.clear()
        d.fixStatus.setText(tr(
            "Replaced %n listen(s). ListenBrainz removes the old ones within about an hour.", "", done,
        ))
        self._update_buttons()

    # ----- in between -----

    def _start(self, reading: bool, text: str) -> None:
        d = self.dialog
        self.busy = True
        self._reading = reading
        self._stop.clear()
        d.fixStatus.setText(text)
        d.fixProgress.setRange(0, 0)
        d.fixProgress.setVisible(True)
        self._update_buttons()

    def _finish(self) -> None:
        self.busy = False
        self.dialog.fixProgress.setVisible(False)
        self._update_buttons()

    def _on_progress(self, done: int, total: int) -> None:
        d = self.dialog
        d.fixProgress.setRange(0, total)
        d.fixProgress.setValue(done)
        if self._reading:
            d.fixStatus.setText(tr("Reading your listens from ListenBrainz… page {page} of {total_pages}").format(
                page=done, total_pages=total,
            ))
        else:
            d.fixStatus.setText(tr("Replacing listens… {done} of {total}").format(done=done, total=total))

    def _on_failed(self, message: str) -> None:
        self._finish()
        self.dialog.fixStatus.setText(tr("ListenBrainz: {message}").format(message=message))

    def _update_buttons(self) -> None:
        d = self.dialog
        d.fixSearchButton.setEnabled(not self.busy and self.client.has_token)
        d.fixApplyButton.setEnabled(not self.busy and bool(self._chosen()))
        d.fixStopButton.setVisible(self.busy and not self._reading)
        d.fixList.setEnabled(not self.busy)

    def shutdown(self) -> None:
        self._stop.set()
        self._pool.waitForDone(3000)
