"""File > Import Play History (import_history.ui): every past play with its time,
from ListenBrainz, Last.fm or an export file, put into the play log of every
library, so that statistics know the whole history and not just the plays since
MusicHive started keeping one.

A play is matched to a song by its MusicBrainz recording ID, then by artist and
title (also the Localised names). Plays already in the log (the same song within
two minutes) are recognised, so importing again only adds what is new. Plays of
songs a library does not have are kept apart in it (other_plays), and move into
the log once the song arrives and the history is imported again. Play counts only
go up: a song ends up with at least as many plays as its history holds.
"""

import bisect
import csv
import io
import json
import sqlite3
import sys
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtWidgets import QDialogButtonBox, QFileDialog, QWidget

from src import lastfm, library_db, listenbrainz
from src.i18n import tr
from src.scrobbling_dialog import load_dialog
from src.subsonic import match_key
from src.track_metadata import LATIN_TAGS

SAME_PLAY_SECONDS = 120  # a play already logged this close to an imported one is the same play
_MONTHS = {name: number for number, name in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1
)}


@dataclass(frozen=True)
class HistoryPlay:
    played_at: int  # Unix time the play started
    artist: str
    title: str
    album: str = ""
    recording_id: str = ""  # MusicBrainz recording ID, lower case, or ""
    time_known: bool = True  # False: played_at was made up


class HistoryError(Exception):
    """Something to show the user: the file cannot be read, a download failed."""


# ----- reading the plays -----


def _time(value) -> int:
    """A play's time as Unix time, from a number, a numeric text, an ISO 8601 time
    or a Last.fm export date ("01 Dec 2025 16:57"). Times without a zone are UTC.
    0 if it cannot be read."""
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").strip()
    if not text:
        return 0
    if text.isdigit():
        return int(text)
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        parts = text.replace(",", " ").split()
        try:
            day, month, year, clock = parts[0], _MONTHS[parts[1][:3].lower()], parts[2], parts[3]
            hour, minute = clock.split(":")[:2]
            moment = datetime(int(year), month, int(day), int(hour), int(minute))
        except (IndexError, KeyError, ValueError):
            return 0
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return int(moment.timestamp())


def _play(played_at, artist, title, album="", recording_id="") -> HistoryPlay | None:
    when = _time(played_at)
    artist, title = str(artist or "").strip(), str(title or "").strip()
    if when <= 0 or not artist or not title:
        return None
    return HistoryPlay(when, artist, title, str(album or "").strip(), str(recording_id or "").strip().lower())


def play_from_listen(listen: dict) -> HistoryPlay | None:
    """A ListenBrainz listen (from the API or an export)."""
    metadata = listen.get("track_metadata") or {}
    ids = listenbrainz.recording_ids(metadata)
    return _play(
        listen.get("listened_at"),
        metadata.get("artist_name"),
        metadata.get("track_name"),
        metadata.get("release_name"),
        ids[0] if ids else "",
    )


def play_from_scrobble(track: dict) -> HistoryPlay | None:
    """A Last.fm scrobble, as user.getRecentTracks gives it."""
    artist = track.get("artist") or {}
    album = track.get("album") or {}
    return _play(
        (track.get("date") or {}).get("uts"),
        artist.get("#text") or artist.get("name") if isinstance(artist, dict) else artist,
        track.get("name"),
        album.get("#text") if isinstance(album, dict) else album,
        track.get("mbid"),
    )


def _plays_from_json(data) -> list[HistoryPlay]:
    """A JSON file's plays: ListenBrainz listens (a list, or an API answer), or a
    list of plain plays like the one MusicHive's own Last.fm export holds."""
    if isinstance(data, dict):
        if isinstance(data.get("plays"), list):
            data = data["plays"]
        elif isinstance((data.get("payload") or {}).get("listens"), list):
            data = data["payload"]["listens"]
        else:
            data = [data]
    plays = []
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        if "track_metadata" in item:
            play = play_from_listen(item)
        elif "date" in item and "name" in item:
            play = play_from_scrobble(item)
        else:
            play = _play(
                item.get("timestamp") or item.get("played_at") or item.get("uts"),
                item.get("artist"),
                item.get("title") or item.get("track"),
                item.get("album"),
                item.get("recording_mbid") or item.get("track_mbid"),
            )
        if play is not None:
            plays.append(play)
    return plays


def _plays_from_lines(text: str) -> list[HistoryPlay]:
    """JSON Lines: one listen per line (ListenBrainz's export)."""
    plays = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            plays.extend(_plays_from_json(json.loads(line)))
        except ValueError:
            continue
    return plays


def _plays_from_csv(text: str) -> list[HistoryPlay]:
    """A Last.fm export as CSV: with a header row (uts, artist, album, track,
    track_mbid… as lastfm.ghan.nl writes it), or without one (artist, album,
    track, date, as lastfmtocsv writes it)."""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return []
    header = [cell.strip().lower().replace(" ", "_") for cell in rows[0]]

    def column(*names: str) -> int:
        return next((header.index(name) for name in names if name in header), -1)

    when = column("uts", "timestamp", "listened_at", "date", "utc_time", "time")
    artist = column("artist", "artist_name")
    title = column("track", "title", "track_name", "name")
    if when >= 0 and artist >= 0 and title >= 0:
        album = column("album", "album_name", "release_name")
        mbid = column("track_mbid", "recording_mbid", "mbid")
        body = rows[1:]
    else:
        artist, album, title, when, mbid = 0, 1, 2, 3, -1
        body = rows

    def cell(row: list[str], index: int) -> str:
        return row[index] if 0 <= index < len(row) else ""

    plays = []
    for row in body:
        play = _play(cell(row, when), cell(row, artist), cell(row, title), cell(row, album), cell(row, mbid))
        if play is not None:
            plays.append(play)
    return plays


def _plays_from_text(name: str, text: str) -> list[HistoryPlay]:
    suffix = Path(name).suffix.lower()
    if suffix == ".csv":
        return _plays_from_csv(text)
    if suffix == ".jsonl":
        return _plays_from_lines(text)
    try:
        return _plays_from_json(json.loads(text))
    except ValueError:
        return _plays_from_lines(text)  # JSON Lines saved as .json


def read_file(path: Path) -> list[HistoryPlay]:
    """Every play in an export file: a ListenBrainz export (.zip, .json or .jsonl)
    or a Last.fm export (.csv or .json). Raises HistoryError."""
    try:
        if zipfile.is_zipfile(path):
            plays = []
            with zipfile.ZipFile(path) as archive:
                for name in archive.namelist():
                    if Path(name).suffix.lower() in (".json", ".jsonl", ".csv"):
                        text = archive.read(name).decode("utf-8-sig", errors="replace")
                        plays.extend(_plays_from_text(name, text))
        else:
            plays = _plays_from_text(path.name, path.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, zipfile.BadZipFile) as error:
        raise HistoryError(tr("Cannot read {file}: {problem}").format(file=path.name, problem=error)) from error
    if not plays:
        raise HistoryError(tr("No plays with a time were found in {file}.").format(file=path.name))
    return plays


def download_listenbrainz(token: str, user: str, progress: Callable[[int, int], None]) -> list[HistoryPlay]:
    try:
        user = user or listenbrainz.validate_token(token)
        if not user:
            raise HistoryError(tr("ListenBrainz did not accept the token; check it in the secrets file."))
        listens = listenbrainz.iter_listens(token, user, progress)
        return [play for play in map(play_from_listen, listens) if play is not None]
    except listenbrainz.ListenBrainzError as error:
        raise HistoryError(error.message) from error


def download_lastfm(api_key: str, user: str, progress: Callable[[int, int], None]) -> list[HistoryPlay]:
    try:
        tracks = lastfm.iter_recent_tracks(api_key, user, progress)
        return [play for play in map(play_from_scrobble, tracks) if play is not None]
    except lastfm.LastFmError as error:
        raise HistoryError(str(error)) from error


def restore_times(plays: list[HistoryPlay], re_dated: list[dict]) -> list[HistoryPlay]:
    """Give plays of a player's log that Last.fm was sent with a made-up time
    (ScrobbleBacklog.re_dated) their own time back, or mark it as not known."""
    sent: dict[str, list[dict]] = {}
    for entry in re_dated:
        sent.setdefault(match_key(entry["artist"], entry["title"]), []).append(entry)
    if not sent:
        return plays
    restored = []
    for play in plays:
        for entry in sent.get(match_key(play.artist, play.title), ()):
            if abs(entry["sent"] - play.played_at) <= 1:
                if entry["played"] > 0:
                    play = replace(play, played_at=entry["played"])
                else:
                    play = replace(play, time_known=False)
                break
        restored.append(play)
    return restored


# ----- putting them into a library -----


@dataclass
class LibraryResult:
    added: int  # plays newly in the play log
    known: int  # plays the log already had
    matched: set[int]  # which of the imported plays (by index) are of this library's songs
    songs: dict[str, tuple[int, float]]  # changed songs: {relative path: (play count, last played)}


def _song_lookup(conn: sqlite3.Connection) -> tuple[dict[str, str], dict[str, str]]:
    """({match key: relative path}, {recording ID: relative path}) for every song."""
    tags: dict[str, dict[str, str]] = {}
    names = ("musicbrainztrackid", LATIN_TAGS["artist"], LATIN_TAGS["albumartist"], LATIN_TAGS["title"])
    for rel_path, name, value in conn.execute(
        f"SELECT rel_path, name, value FROM track_tags WHERE name IN ({', '.join('?' * len(names))})", names
    ):
        tags.setdefault(rel_path, {})[name] = value
    by_key: dict[str, str] = {}
    by_id: dict[str, str] = {}
    for rel_path, artist, title in conn.execute("SELECT rel_path, artist, title FROM tracks ORDER BY position"):
        by_key.setdefault(match_key(artist, title), rel_path)
        own = tags.get(rel_path, {})
        latin_artist = own.get(LATIN_TAGS["artist"]) or own.get(LATIN_TAGS["albumartist"])
        latin_title = own.get(LATIN_TAGS["title"])
        if latin_artist or latin_title:
            by_key.setdefault(match_key(latin_artist or artist, latin_title or title), rel_path)
        for recording in own.get("musicbrainztrackid", "").split(";"):
            if recording.strip():
                by_id.setdefault(recording.strip().lower(), rel_path)
    return by_key, by_id


def apply_to_library(db_path: Path, plays: list[HistoryPlay]) -> LibraryResult:
    """Put imported plays into one library's play log (or other_plays)."""
    with library_db.connect(db_path) as conn:
        by_key, by_id = _song_lookup(conn)
        logged: dict[str, list[float]] = {}
        for rel_path, played_at in conn.execute("SELECT rel_path, played_at FROM play_log"):
            logged.setdefault(rel_path, []).append(played_at)
        for times in logged.values():
            times.sort()
        # Plays kept earlier for songs the library lacked: their song may be here now.
        kept = [
            HistoryPlay(int(played_at), artist, title, album, recording_id, bool(time_known))
            for artist, title, album, recording_id, played_at, time_known in conn.execute(
                "SELECT artist, title, album, recording_id, played_at, time_known FROM other_plays"
            )
        ]

        links = dict(conn.execute("SELECT play_key, rel_path FROM song_links"))

        def song_of(play: HistoryPlay) -> str | None:
            key = match_key(play.artist, play.title)
            return by_id.get(play.recording_id) or links.get(key) or by_key.get(key)

        new_rows: dict[tuple[str, int], bool] = {}  # whether the time is known; in order, without repeats
        known = 0
        matched: set[int] = set()
        others = []
        for index, play in enumerate(plays):
            rel_path = song_of(play)
            if rel_path is None:
                others.append(play)
                continue
            matched.add(index)
            times = logged.get(rel_path, [])
            near = bisect.bisect_left(times, play.played_at - SAME_PLAY_SECONDS)
            if near < len(times) and times[near] <= play.played_at + SAME_PLAY_SECONDS:
                known += 1
            elif (rel_path, play.played_at) in new_rows:
                known += 1  # the same play twice in the file
            else:
                new_rows[(rel_path, play.played_at)] = play.time_known
        found_again = []
        for play in kept:
            rel_path = song_of(play)
            if rel_path is None:
                continue
            found_again.append(play)
            times = logged.get(rel_path, [])
            near = bisect.bisect_left(times, play.played_at - SAME_PLAY_SECONDS)
            if not (near < len(times) and times[near] <= play.played_at + SAME_PLAY_SECONDS):
                new_rows.setdefault((rel_path, play.played_at), play.time_known)

        with conn:
            conn.executemany(
                "INSERT INTO play_log (rel_path, played_at, time_known) VALUES (?, ?, ?)",
                [(rel_path, float(when), int(known_time)) for (rel_path, when), known_time in new_rows.items()],
            )
            conn.executemany(
                "DELETE FROM other_plays WHERE artist = ? AND title = ? AND played_at = ?",
                [(p.artist, p.title, float(p.played_at)) for p in found_again],
            )
            conn.executemany(
                "INSERT OR IGNORE INTO other_plays (artist, title, album, recording_id, played_at, time_known) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (p.artist, p.title, p.album, p.recording_id, float(p.played_at), int(p.time_known))
                    for p in others
                ],
            )
            # Counts only go up, to at least the number of plays in the log.
            touched = list(dict.fromkeys(rel_path for rel_path, _when in new_rows))
            songs: dict[str, tuple[int, float]] = {}
            for start in range(0, len(touched), 500):
                part = touched[start:start + 500]
                marks = ", ".join("?" * len(part))
                logged_counts = conn.execute(
                    f"SELECT rel_path, COUNT(*), MAX(played_at) FROM play_log "
                    f"WHERE rel_path IN ({marks}) GROUP BY rel_path",
                    part,
                ).fetchall()
                conn.executemany(
                    "INSERT INTO plays (rel_path, count, last_played) VALUES (?, ?, ?) "
                    "ON CONFLICT(rel_path) DO UPDATE SET count = MAX(count, excluded.count), "
                    "last_played = MAX(COALESCE(last_played, 0), excluded.last_played)",
                    logged_counts,
                )
                songs.update(
                    (rel_path, (count, last_played or 0.0))
                    for rel_path, count, last_played in conn.execute(
                        f"SELECT rel_path, count, last_played FROM plays WHERE rel_path IN ({marks})", part
                    )
                )
    return LibraryResult(len(new_rows), known, matched, songs)


@dataclass
class UnmatchedSong:
    """Plays of a song the library does not have (as far as artist and title tell)."""

    artist: str
    title: str
    plays: int


def unmatched_songs(db_path: Path) -> list[UnmatchedSong]:
    """The songs of a library's other_plays, the most played first."""
    with library_db.connect(db_path) as conn:
        rows = conn.execute("SELECT artist, title FROM other_plays").fetchall()
    songs: dict[str, UnmatchedSong] = {}
    for artist, title in rows:
        key = match_key(artist, title)
        if key in songs:
            songs[key].plays += 1
        else:
            songs[key] = UnmatchedSong(artist, title, 1)
    return sorted(songs.values(), key=lambda song: (-song.plays, song.artist.casefold(), song.title.casefold()))


def link_song(db_path: Path, artist: str, title: str, rel_path: str) -> LibraryResult:
    """Count the plays named `artist` and `title` for the song at `rel_path`, now and
    whenever the history is imported again."""
    with library_db.connect(db_path) as conn:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO song_links (play_key, rel_path) VALUES (?, ?)",
                (match_key(artist, title), rel_path),
            )
    return apply_to_library(db_path, [])  # the kept plays find their song now


@dataclass
class ImportResult:
    plays: int  # plays read from the source
    added: int  # plays added to play logs, all libraries together
    libraries: int  # libraries that got new plays
    elsewhere: int  # plays of songs in none of the libraries
    songs: dict[Path, dict[str, tuple[int, float]]]  # {database: changed songs}


def apply_everywhere(plays: list[HistoryPlay], libraries: Iterable[Path]) -> ImportResult:
    added = changed_libraries = 0
    matched: set[int] = set()
    songs: dict[Path, dict[str, tuple[int, float]]] = {}
    for db_path in libraries:
        try:
            result = apply_to_library(db_path, plays)
        except sqlite3.Error as error:
            print(f"MusicHive: cannot import the play history into {db_path}: {error}", file=sys.stderr)
            continue
        matched |= result.matched
        if result.added:
            added += result.added
            changed_libraries += 1
            songs[db_path] = result.songs
    return ImportResult(len(plays), added, changed_libraries, len(plays) - len(matched), songs)


# ----- the window -----


class _Signals(QObject):
    progress = Signal(str)
    done = Signal(object)  # ImportResult
    failed = Signal(str)


class _Task(QRunnable):
    def __init__(self, work: Callable[[Callable[[str], None]], ImportResult], signals: _Signals) -> None:
        super().__init__()
        self._work = work
        self._signals = signals

    def run(self) -> None:
        try:
            self._signals.done.emit(self._work(self._signals.progress.emit))
        except HistoryError as error:
            self._signals.failed.emit(str(error))
        except Exception as error:  # never let a thread die silently
            print(f"MusicHive: play history import failed: {error!r}", file=sys.stderr)
            self._signals.failed.emit(str(error))


class PlayHistoryDialog:
    """Connects the widgets of import_history.ui; the work runs in the background."""

    def __init__(
        self,
        ui_path: Path,
        lastfm_client: "lastfm.LastFmClient",
        listenbrainz_client: "listenbrainz.ListenBrainzClient",
        parent: QWidget,
        on_imported: Callable[[ImportResult], None],
    ) -> None:
        self.lastfm = lastfm_client
        self.listenbrainz = listenbrainz_client
        self.on_imported = on_imported
        self.file: Path | None = None
        self.busy = False
        d = self.dialog = load_dialog(ui_path, parent)
        self._signals = _Signals(d)
        self._signals.progress.connect(d.historyStatus.setText)
        self._signals.done.connect(self._on_done)
        self._signals.failed.connect(self._on_failed)
        self._pool = QThreadPool(d)
        self._pool.setMaxThreadCount(1)
        d.historyFileButton.clicked.connect(self._choose_file)
        d.historyImportButton.clicked.connect(self._start)
        for radio in (d.historyListenBrainzRadio, d.historyLastFmRadio, d.historyFileRadio):
            radio.toggled.connect(self._update_buttons)
        d.historyButtonBox.button(QDialogButtonBox.StandardButton.Close).clicked.connect(d.close)
        self.listenbrainz.state_changed.connect(self.refresh)
        self.lastfm.state_changed.connect(self.refresh)

    def open_dialog(self) -> None:
        self.refresh()
        d = self.dialog
        if not d.historyListenBrainzRadio.isChecked() and not d.historyLastFmRadio.isChecked():
            if d.historyListenBrainzRadio.isEnabled():
                d.historyListenBrainzRadio.setChecked(True)
            elif not self.busy:
                d.historyFileRadio.setChecked(True)
        d.show()
        d.raise_()
        d.activateWindow()

    def refresh(self) -> None:
        d = self.dialog
        lb = self.listenbrainz
        if not lb.has_token:
            d.historyListenBrainzInfo.setText(tr("Add a ListenBrainz token in Tools > Scrobbling first."))
        elif lb.token_state == listenbrainz.REFUSED:
            d.historyListenBrainzInfo.setText(tr("ListenBrainz did not accept the token; check it in the secrets file."))
        elif lb.user_name:
            d.historyListenBrainzInfo.setText(tr("Every listen of {name}.").format(name=lb.user_name))
        else:
            d.historyListenBrainzInfo.setText(tr("Every listen of your account."))
        lb_usable = lb.has_token and lb.token_state != listenbrainz.REFUSED
        d.historyListenBrainzRadio.setEnabled(lb_usable)

        fm = self.lastfm
        fm_usable = fm.is_configured and fm.is_logged_in and bool(fm.username)
        if fm_usable:
            d.historyLastFmInfo.setText(
                tr("Every scrobble of {name}. Last.fm only answers this for Last.fm Pro subscribers.").format(
                    name=fm.username,
                )
            )
        else:
            d.historyLastFmInfo.setText(tr("Log in to Last.fm in Tools > Scrobbling first."))
        d.historyLastFmRadio.setEnabled(fm_usable)
        for radio, usable in ((d.historyListenBrainzRadio, lb_usable), (d.historyLastFmRadio, fm_usable)):
            if radio.isChecked() and not usable:
                d.historyFileRadio.setChecked(True)
        self._update_buttons()

    def _update_buttons(self) -> None:
        d = self.dialog
        ready = not d.historyFileRadio.isChecked() or self.file is not None
        d.historyImportButton.setEnabled(ready and not self.busy)
        d.historySources.setEnabled(not self.busy)

    def _choose_file(self) -> None:
        d = self.dialog
        name, _filter = QFileDialog.getOpenFileName(
            d,
            tr("Choose a Play History Export"),
            str(self.file.parent if self.file else Path.home()),
            tr("Play history exports (*.zip *.json *.jsonl *.csv);;All files (*)"),
        )
        if not name:
            return
        self.file = Path(name)
        d.historyFileLabel.setText(self.file.name)
        d.historyFileRadio.setChecked(True)
        self._update_buttons()

    def _start(self) -> None:
        d = self.dialog
        if self.busy:
            return
        libraries = [library.db_path for library in library_db.list_libraries()]
        if not libraries:
            d.historyStatus.setText(tr("Add a library first: the plays are matched to its songs."))
            return

        def pages(what: str) -> Callable[[int, int], None]:
            def report(page: int, total: int) -> None:
                self._signals.progress.emit(
                    tr("Downloading from {source}… page {page} of {total_pages}").format(
                        source=what, page=page, total_pages=total,
                    )
                )
            return report

        if d.historyListenBrainzRadio.isChecked():
            token, user = self.listenbrainz.token, self.listenbrainz.user_name

            def fetch() -> list[HistoryPlay]:
                return download_listenbrainz(token, user, pages("ListenBrainz"))
        elif d.historyLastFmRadio.isChecked():
            api_key, user = self.lastfm.api_key, self.lastfm.username or ""

            def fetch() -> list[HistoryPlay]:
                return download_lastfm(api_key, user, pages("Last.fm"))
        else:
            path = self.file
            if path is None:
                return

            def fetch() -> list[HistoryPlay]:
                return read_file(path)

        re_dated = self.lastfm.re_dated_plays

        def work(progress: Callable[[str], None]) -> ImportResult:
            progress(tr("Reading the play history…"))
            plays = restore_times(fetch(), re_dated)
            progress(tr("Matching %n play(s) with your songs…", "", len(plays)))
            return apply_everywhere(plays, libraries)

        self.busy = True
        d.historyProgress.setVisible(True)
        d.historyStatus.setText(tr("Reading the play history…"))
        self._update_buttons()
        self._pool.start(_Task(work, self._signals))

    def _finish(self) -> None:
        self.busy = False
        self.dialog.historyProgress.setVisible(False)
        self._update_buttons()

    def _on_done(self, result: ImportResult) -> None:
        self._finish()
        if result.added:
            text = tr("Added {plays} plays to %n librar(y/ies).", "", result.libraries).format(
                plays=f"{result.added:,}",
            )
        else:
            text = tr("No new plays: your play history already has all of them.")
        known = result.plays - result.elsewhere
        text += " " + tr("{matched} of the {total} plays are of songs in your libraries.").format(
            matched=f"{known:,}", total=f"{result.plays:,}",
        )
        if result.elsewhere:
            text += " " + tr(
                "The other {count} are kept for the statistics, and are counted for their songs "
                "once those are in a library and you import again.", "", result.elsewhere,
            ).format(count=f"{result.elsewhere:,}")
        self.dialog.historyStatus.setText(text)
        self.on_imported(result)

    def _on_failed(self, message: str) -> None:
        self._finish()
        self.dialog.historyStatus.setText(tr("Import failed: {message}").format(message=message))

    def shutdown(self) -> None:
        self._pool.waitForDone(3000)
