"""Per-library SQLite databases, stored in a hidden folder in the Music folder.

Everything lives in ~/Music/.musichive/. Each library gets its own subfolder
there, ~/Music/.musichive/<library name>/, holding its database (musichive.db)
and any other files MusicHive keeps for that library.
"""

import hashlib
import json
import os
import shutil
import sqlite3
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSettings

from src.i18n import tr
from src.track_metadata import TrackInfo

SCHEMA_VERSION = 13
DB_NAME = "musichive.db"
DATA_DIR_NAME = ".musichive"
DATA_FOLDER_KEY = "dataFolder"  # empty means the default folder inside Music
PENDING_DATA_FOLDER_KEY = "dataFolderPending"

# Every text tag of every track, one row per tag (see track_metadata.read_all_tags).
_TRACK_TAGS_TABLE = """
CREATE TABLE IF NOT EXISTS track_tags (
    rel_path TEXT NOT NULL,
    name     TEXT NOT NULL,
    value    TEXT NOT NULL,
    PRIMARY KEY (rel_path, name)
) WITHOUT ROWID;
"""

# When each song first joined the library. Rescans rebuild the tracks table, so
# this lives apart from it, as the play counts do.
_TRACK_ADDED_TABLE = """
CREATE TABLE IF NOT EXISTS track_added (
    rel_path TEXT PRIMARY KEY,
    added_at REAL NOT NULL
);
"""

# Star ratings, kept apart from the tracks table so that rescans leave them alone.
_RATINGS_TABLE = """
CREATE TABLE IF NOT EXISTS ratings (
    rel_path TEXT PRIMARY KEY,
    rating   INTEGER NOT NULL
);
"""

# A song's own equaliser and visualiser presets (song_settings.py), kept apart
# from the tracks table so that rescans leave them alone. "" means no preset.
_TRACK_SETTINGS_TABLE = """
CREATE TABLE IF NOT EXISTS track_settings (
    rel_path      TEXT PRIMARY KEY,
    equaliser     TEXT NOT NULL DEFAULT '',
    visualiser    TEXT NOT NULL DEFAULT '',
    over_playlist INTEGER NOT NULL DEFAULT 0
);
"""

# Every play with the time it started, one row each: the plays table only keeps
# the count and the last one. Kept apart from the tracks table so that rescans
# leave it alone, and it follows a song when its file moves. time_known is 0 for a
# play whose time was made up (an old Rockbox play re-dated for Last.fm).
_PLAY_LOG_TABLE = """
CREATE TABLE IF NOT EXISTS play_log (
    rel_path   TEXT NOT NULL,
    played_at  REAL NOT NULL,
    time_known INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS play_log_by_path ON play_log (rel_path);
"""

# Imported plays (play_history.py) of songs this library does not have, kept for
# statistics by artist and album. Importing again moves those whose song has
# arrived since into the play log.
_OTHER_PLAYS_TABLE = """
CREATE TABLE IF NOT EXISTS other_plays (
    artist       TEXT NOT NULL,
    title        TEXT NOT NULL,
    album        TEXT NOT NULL DEFAULT '',
    recording_id TEXT NOT NULL DEFAULT '',
    played_at    REAL NOT NULL,
    time_known   INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (artist, title, played_at)
) WITHOUT ROWID;
"""

# Imported plays the user linked to a song by hand (its tags changed since, say):
# subsonic.match_key(artist, title) as the plays name it, and the song they belong
# to. Importing again goes by these before artist and title.
_SONG_LINKS_TABLE = """
CREATE TABLE IF NOT EXISTS song_links (
    play_key TEXT PRIMARY KEY,
    rel_path TEXT NOT NULL
);
"""

_SCHEMA = """
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE covers (
    cover_key TEXT PRIMARY KEY,
    thumbnail BLOB NOT NULL
);
CREATE TABLE tracks (
    position     INTEGER PRIMARY KEY,
    rel_path     TEXT NOT NULL UNIQUE,
    title        TEXT NOT NULL,
    artist       TEXT NOT NULL,
    album_artist TEXT NOT NULL DEFAULT '',
    album        TEXT NOT NULL,
    year         TEXT NOT NULL,
    genre        TEXT NOT NULL DEFAULT '',
    track_number INTEGER,
    disc_number  INTEGER,
    duration_ms  INTEGER,
    file_size    INTEGER,
    modified     REAL,
    cover_key    TEXT REFERENCES covers(cover_key)
);

CREATE TABLE plays (
    rel_path    TEXT PRIMARY KEY,
    count       INTEGER NOT NULL,
    last_played REAL
);
""" + _TRACK_TAGS_TABLE + _TRACK_ADDED_TABLE + _RATINGS_TABLE + _TRACK_SETTINGS_TABLE + _PLAY_LOG_TABLE + _OTHER_PLAYS_TABLE + _SONG_LINKS_TABLE


@dataclass(frozen=True)
class LibraryInfo:
    id: str
    name: str
    root: Path  # the folder that holds the music
    db_path: Path  # <Music folder>/<library name>/musichive.db
    scanned_at: str | None  # ISO timestamp of the last scan; None if never scanned
    track_count: int


@dataclass
class ScannedTrack:
    rel_path: str  # path relative to the library root, with "/" separators
    info: TrackInfo
    file_size: int | None
    modified: float | None


@dataclass
class LoadedLibrary:
    paths: list[Path]  # full paths, in list order
    infos: list[TrackInfo]  # same order as paths
    covers: dict[str, bytes]  # cover_key -> JPEG thumbnail bytes


@dataclass(frozen=True)
class LibraryStats:
    file_count: int
    total_bytes: int
    total_ms: int


@dataclass
class SavedSession:
    rel_path: str  # the playing track, relative to the library root
    position_ms: int  # how far into the track
    order: list[int]  # library rows in play order (a row can appear more than once)
    order_position: int  # where the playing track is within `order`
    queued: list[bool] = field(default_factory=list)  # which entries the user queued
    stop_after_index: int = -1  # entry playback ends after, or -1
    playlist: str = ""  # the playlist the order comes from ("" means the library)


def track_key(artist: str, title: str) -> str:
    """A normalised "artist + title", for matching tracks with Last.fm's.

    Ignores case, accents, extra spaces and typographic apostrophes.
    """

    def clean(text: str) -> str:
        text = text.replace("\u2019", "'").replace("\u2018", "'")
        decomposed = unicodedata.normalize("NFKD", text.casefold())
        plain = "".join(char for char in decomposed if not unicodedata.combining(char))
        return " ".join(plain.split())

    return f"{clean(artist)}\x00{clean(title)}"


# ----- where things live -----


def music_dir() -> Path:
    """The user's Music folder: the XDG setting, or ~/Music."""
    home = Path.home()
    config_home = os.environ.get("XDG_CONFIG_HOME") or str(home / ".config")
    try:
        text = (Path(config_home) / "user-dirs.dirs").read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.startswith("XDG_MUSIC_DIR="):
                value = line.split("=", 1)[1].strip().strip('"')
                path = Path(value.replace("$HOME", str(home)))
                if path != home:  # "$HOME/" means the Music folder is disabled
                    return path
    except OSError:
        pass
    return home / "Music"

def _settings() -> QSettings:
    return QSettings("MusicHive", "MusicHive")


def data_dir() -> Path:
    """The folder where MusicHive keeps its data: hidden in Music unless moved."""
    chosen = _settings().value(DATA_FOLDER_KEY, "", type=str)
    return Path(chosen) if chosen else music_dir() / DATA_DIR_NAME


def pending_data_move() -> str:
    """The folder the data will be moved to at the next start, or ""."""
    return _settings().value(PENDING_DATA_FOLDER_KEY, "", type=str)


def check_new_data_folder(target: Path) -> str | None:
    """Why the data cannot be moved to `target`, or None if it can."""
    source = data_dir()
    if target == source or source in target.parents or target in source.parents:
        return tr("The new folder cannot be inside the current data folder, or contain it.")
    if target.exists():
        if not target.is_dir() or not os.access(target, os.W_OK):
            return tr("MusicHive cannot write to that folder.")
        if any(target.iterdir()):
            return tr("Please choose an empty folder.")
    return None


def request_data_move(target: Path) -> None:
    """Move the data to `target` at the next start (the current folder cancels a move)."""
    if target == data_dir():
        _settings().remove(PENDING_DATA_FOLDER_KEY)
    else:
        _settings().setValue(PENDING_DATA_FOLDER_KEY, str(target))


def _file_sizes(folder: Path) -> dict[str, int]:
    return {
        str(file.relative_to(folder)): file.lstat().st_size
        for file in folder.rglob("*")
        if not file.is_dir() or file.is_symlink()
    }


def _empty_folder(folder: Path) -> None:
    """Remove what a failed copy left behind."""
    for entry in folder.iterdir() if folder.is_dir() else ():
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            entry.unlink(missing_ok=True)


def finish_data_move() -> tuple[bool, str] | None:
    """Carry out a requested move. Run this before anything opens the data folder.

    The old folder is only deleted once the copy is complete and in use.
    Returns None if no move was requested, otherwise (succeeded, message).
    """
    pending = pending_data_move()
    if not pending:
        return None
    settings = _settings()
    settings.remove(PENDING_DATA_FOLDER_KEY)  # one attempt: a failure must not repeat every start
    target = Path(pending)
    source = data_dir()
    problem = check_new_data_folder(target)
    if problem is not None:
        return False, tr("The data folder was not moved. {problem}").format(problem=problem)
    try:
        target.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target, symlinks=True, dirs_exist_ok=True)
            if _file_sizes(source) != _file_sizes(target):
                raise OSError("the copy is incomplete")
    except OSError as error:
        _empty_folder(target)
        return False, tr("The data folder was not moved, and nothing was lost.\n\n{error}").format(
            error=error,
        )
    settings.setValue(DATA_FOLDER_KEY, str(target))
    settings.sync()
    shutil.rmtree(source, ignore_errors=True)
    return True, tr("Data folder moved to {target}").format(target=target)


def old_libraries_dir() -> Path:
    """Where earlier versions kept the databases (see migrate_old_libraries)."""
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "musichive" / "libraries"


def _id_for(root_text: str) -> str:
    """Stable id for a library, derived from its music folder's path."""
    return hashlib.sha1(root_text.encode("utf-8")).hexdigest()[:16]


def _free_folder(name: str) -> Path:
    """A folder inside the data folder for a new library called `name`.

    "Name" if no other library uses it, otherwise "Name (2)", "Name (3)", ...
    """
    base = data_dir()
    name = name.strip() or tr("Library")
    folder = base / name
    number = 2
    while (folder / DB_NAME).exists():
        folder = base / f"{name} ({number})"
        number += 1
    return folder


@contextmanager
def connect(db_path: Path):
    """Open a short-lived connection. Each thread opens its own."""
    conn = sqlite3.connect(db_path, timeout=10)
    try:
        _upgrade_schema(conn)
        yield conn
    finally:
        conn.close()


def _upgrade_schema(conn: sqlite3.Connection) -> None:
    """Bring a database made by an older version up to the current schema."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version in (0, SCHEMA_VERSION):
        return  # a brand-new database, or one that is already current
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(tracks)")}
        for name in ("album_artist", "genre"):
            if name not in columns:
                conn.execute(
                    f"ALTER TABLE tracks ADD COLUMN {name} TEXT NOT NULL DEFAULT ''"
                )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS plays "
            "(rel_path TEXT PRIMARY KEY, count INTEGER NOT NULL)"
        )
        play_columns = {row[1] for row in conn.execute("PRAGMA table_info(plays)")}
        if "last_played" not in play_columns:
            conn.execute("ALTER TABLE plays ADD COLUMN last_played REAL")
        conn.execute(_TRACK_TAGS_TABLE)
        conn.execute(_TRACK_ADDED_TABLE)
        conn.execute(_RATINGS_TABLE)
        conn.execute(_TRACK_SETTINGS_TABLE)
        conn.executescript(_PLAY_LOG_TABLE)
        conn.execute(_OTHER_PLAYS_TABLE)
        conn.execute(_SONG_LINKS_TABLE)
        for table in ("play_log", "other_plays"):
            if "time_known" not in {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN time_known INTEGER NOT NULL DEFAULT 1")
        # Nobody noted when existing songs arrived: their file date is the best guess.
        conn.execute(
            "INSERT OR IGNORE INTO track_added (rel_path, added_at) "
            "SELECT rel_path, COALESCE(modified, ?) FROM tracks",
            (datetime.now().timestamp(),),
        )
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # another connection upgraded it at the same moment


# ----- libraries -----


def add_library(root: Path) -> tuple[LibraryInfo, bool]:
    """Create a library for the music folder `root`.

    Returns (library, created). `created` is False if that folder already is
    a library. Raises OSError or sqlite3.Error on failure.
    """
    root = root.resolve()
    for existing in list_libraries():
        if existing.root == root:
            return existing, False

    name = root.name or tr("Library")
    folder = _free_folder(name)
    db_path = folder / DB_NAME
    folder_is_new = not folder.exists()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with connect(db_path) as conn:
            conn.executescript(_SCHEMA)
            with conn:
                conn.executemany(
                    "INSERT INTO meta (key, value) VALUES (?, ?)",
                    [("name", name), ("root", str(root))],
                )
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    except Exception:
        db_path.unlink(missing_ok=True)  # never leave a half-made database
        if folder_is_new:
            try:
                folder.rmdir()
            except OSError:
                pass
        raise

    info = _read_info(db_path)
    if info is None:
        raise sqlite3.DatabaseError(f"Library database is unreadable: {db_path}")
    return info, True


def list_libraries() -> list[LibraryInfo]:
    """All readable libraries, sorted by name.

    A library is any folder directly inside the data folder that contains a
    musichive.db file.
    """
    try:
        folders = [entry for entry in data_dir().iterdir() if entry.is_dir()]
    except OSError:
        return []

    libraries = []
    for folder in folders:
        db_path = folder / DB_NAME
        if db_path.is_file():
            info = _read_info(db_path)
            if info is not None:
                libraries.append(info)
    return sorted(libraries, key=lambda library: library.name.lower())


def remove_library(info: LibraryInfo) -> None:
    """Delete a library's database and its folder. Music files are never touched."""
    info.db_path.unlink(missing_ok=True)
    try:
        info.db_path.parent.rmdir()  # fails, harmlessly, if anything else is in it
    except OSError:
        pass


def _old_database_paths() -> list[Path]:
    """Databases left over from earlier versions' storage locations."""
    paths: list[Path] = []

    # First layout: ~/.local/share/musichive/libraries/<id>.db
    try:
        paths += sorted(old_libraries_dir().glob("*.db"))
    except OSError:
        pass

    # Second layout: ~/Music/<library name>/musichive.db
    try:
        for folder in sorted(music_dir().iterdir()):
            if folder.is_dir() and not folder.name.startswith("."):
                candidate = folder / DB_NAME
                if candidate.is_file():
                    paths.append(candidate)
    except OSError:
        pass

    return paths


def migrate_old_libraries() -> int:
    """Move databases from earlier locations into the data folder.

    Returns how many were moved. Anything that cannot be moved is left where
    it is, untouched.
    """
    known_roots = {library.root for library in list_libraries()}
    moved = 0
    for old_path in _old_database_paths():
        info = _read_info(old_path)
        if info is None or info.root in known_roots:
            continue
        folder = _free_folder(info.name)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            shutil.move(str(old_path), str(folder / DB_NAME))
        except OSError:
            continue
        known_roots.add(info.root)
        moved += 1

        # Remove the old folder if the move left it empty. This fails,
        # harmlessly, for a folder that still holds music.
        try:
            old_path.parent.rmdir()
        except OSError:
            pass
    return moved


# ----- tracks -----


def all_tag_names(db_path: Path) -> list[str]:
    """The name of every tag found in a library's files."""
    with connect(db_path) as conn:
        return [name for (name,) in conn.execute("SELECT DISTINCT name FROM track_tags")]


def load_search_text(db_path: Path) -> dict[str, str]:
    """All of each song's tags as one text, without its lyrics: {relative path: text}."""
    with connect(db_path) as conn:
        return dict(
            conn.execute(
                "SELECT rel_path, group_concat(value, ' ') FROM track_tags "
                "WHERE name != 'lyrics' GROUP BY rel_path"
            )
        )


def load_tag_values(db_path: Path, names: list[str]) -> dict[str, dict[str, str]]:
    """The values of these tags: {relative path: {tag name: value}}."""
    if not names:
        return {}
    values: dict[str, dict[str, str]] = {}
    marks = ", ".join("?" * len(names))
    with connect(db_path) as conn:
        for rel_path, name, value in conn.execute(
            f"SELECT rel_path, name, value FROM track_tags WHERE name IN ({marks})", names
        ):
            values.setdefault(rel_path, {})[name] = value
    return values


def track_tag_values(db_path: Path, rel_path: str, names: list[str]) -> dict[str, str]:
    """The values of these tags for one song: {tag name: value}."""
    if not names:
        return {}
    marks = ", ".join("?" * len(names))
    with connect(db_path) as conn:
        return dict(conn.execute(
            f"SELECT name, value FROM track_tags WHERE rel_path = ? AND name IN ({marks})",
            [rel_path, *names],
        ))


def load_library(info: LibraryInfo, tag_names: list[str] | None = None) -> LoadedLibrary:
    """Read every saved track and cover thumbnail of a library, with these tags."""
    tag_values = load_tag_values(info.db_path, tag_names or [])
    paths: list[Path] = []
    infos: list[TrackInfo] = []
    with connect(info.db_path) as conn:
        rows = conn.execute(
            "SELECT t.rel_path, t.title, t.artist, t.album_artist, t.album, "
            "t.year, t.genre, t.track_number, t.disc_number, t.duration_ms, "
            "t.cover_key, COALESCE(p.count, 0), t.file_size, a.added_at, p.last_played, r.rating "
            "FROM tracks t LEFT JOIN plays p ON p.rel_path = t.rel_path "
            "LEFT JOIN track_added a ON a.rel_path = t.rel_path "
            "LEFT JOIN ratings r ON r.rel_path = t.rel_path "
            "ORDER BY t.position"
        )
        for (
            rel_path,
            title,
            artist,
            album_artist,
            album,
            year,
            genre,
            track,
            disc,
            duration,
            cover_key,
            plays,
            file_size,
            added_at,
            last_played,
            rating,
        ) in rows:
            paths.append(info.root / rel_path)
            infos.append(
                TrackInfo(
                    title=title,
                    artist=artist,
                    album_artist=album_artist,
                    album=album,
                    year=year,
                    genre=genre,
                    track_number=track,
                    disc_number=disc,
                    duration_ms=duration,
                    cover_key=cover_key,
                    play_count=plays,
                    file_size=file_size,
                    added_at=added_at,
                    last_played=last_played,
                    rating=rating or 0,
                    tags=tag_values.get(rel_path, {}),
                )
            )
        covers = {
            key: bytes(blob)
            for key, blob in conn.execute("SELECT cover_key, thumbnail FROM covers")
        }
    return LoadedLibrary(paths, infos, covers)


def library_stats(db_path: Path) -> LibraryStats:
    """The number of tracks in a library, their total size and total length."""
    with connect(db_path) as conn:
        count, size, duration = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(file_size), 0), "
            "COALESCE(SUM(duration_ms), 0) FROM tracks"
        ).fetchone()
    return LibraryStats(count, size, duration)

def increment_play_count(
    db_path: Path, rel_path: str, played_at: float, started_at: float | None = None
) -> int:
    """Add one play to a track, note when, and return its new play count. The play
    log keeps when it started (`started_at`, else `played_at`)."""
    with connect(db_path) as conn:
        with conn:
            conn.execute(
                "INSERT INTO plays (rel_path, count, last_played) VALUES (?, 1, ?) "
                "ON CONFLICT(rel_path) DO UPDATE SET "
                "count = count + 1, last_played = excluded.last_played",
                (rel_path, played_at),
            )
            conn.execute(
                "INSERT INTO play_log (rel_path, played_at) VALUES (?, ?)",
                (rel_path, started_at or played_at),
            )
            return conn.execute(
                "SELECT count FROM plays WHERE rel_path = ?", (rel_path,)
            ).fetchone()[0]


def add_plays(db_path: Path, plays: list[tuple[str, float]]) -> dict[str, tuple[int, float]]:
    """Count plays from elsewhere (a portable player's log): [(relative path, when)].
    "Last played" only moves forward, as those plays are often older than the ones
    here. Returns each song's play count and last play: {relative path: (count, when)}."""
    if not plays:
        return {}
    with connect(db_path) as conn:
        with conn:
            conn.executemany(
                "INSERT INTO plays (rel_path, count, last_played) VALUES (?, 1, ?) "
                "ON CONFLICT(rel_path) DO UPDATE SET count = count + 1, "
                "last_played = MAX(COALESCE(last_played, 0), excluded.last_played)",
                plays,
            )
            # Only plays with a time go in the log (the player may not have known it).
            conn.executemany(
                "INSERT INTO play_log (rel_path, played_at) VALUES (?, ?)",
                [(rel_path, when) for rel_path, when in plays if when > 0],
            )
            paths = list(dict.fromkeys(rel_path for rel_path, _when in plays))
            marks = ", ".join("?" * len(paths))
            return {
                rel_path: (count, last_played or 0.0)
                for rel_path, count, last_played in conn.execute(
                    f"SELECT rel_path, count, last_played FROM plays WHERE rel_path IN ({marks})",
                    paths,
                )
            }


def set_rating(db_path: Path, rel_path: str, rating: int) -> None:
    """Save a track's star rating (0 removes it)."""
    with connect(db_path) as conn:
        with conn:
            if rating:
                conn.execute(
                    "INSERT OR REPLACE INTO ratings (rel_path, rating) VALUES (?, ?)",
                    (rel_path, rating),
                )
            else:
                conn.execute("DELETE FROM ratings WHERE rel_path = ?", (rel_path,))


def load_track_settings(db_path: Path, rel_paths: list[str]) -> dict[str, tuple[str, str, bool]]:
    """The (equaliser, visualiser, over_playlist) of those songs that have any."""
    found = {}
    with connect(db_path) as conn:
        for rel_path in rel_paths:
            row = conn.execute(
                "SELECT equaliser, visualiser, over_playlist FROM track_settings "
                "WHERE rel_path = ?",
                (rel_path,),
            ).fetchone()
            if row is not None:
                found[rel_path] = (row[0], row[1], bool(row[2]))
    return found


def save_track_settings(db_path: Path, settings: dict[str, tuple[str, str, bool]]) -> None:
    """Store songs' (equaliser, visualiser, over_playlist); all empty removes them."""
    with connect(db_path) as conn:
        with conn:
            for rel_path, (equaliser, visualiser, over_playlist) in settings.items():
                if equaliser or visualiser or over_playlist:
                    conn.execute(
                        "INSERT OR REPLACE INTO track_settings "
                        "(rel_path, equaliser, visualiser, over_playlist) VALUES (?, ?, ?, ?)",
                        (rel_path, equaliser, visualiser, int(over_playlist)),
                    )
                else:
                    conn.execute("DELETE FROM track_settings WHERE rel_path = ?", (rel_path,))


def load_play_counts(db_path: Path) -> dict[str, int]:
    """Every stored play count of a library, by relative path."""
    with connect(db_path) as conn:
        return dict(conn.execute("SELECT rel_path, count FROM plays"))


def apply_lastfm_counts(db_path: Path, counts: dict[str, int]) -> int:
    """Replace play counts with Last.fm's. Returns how many tracks changed.

    `counts` maps track_key(artist, title) to Last.fm's play count. A track
    that Last.fm has no plays for keeps its local count.
    """
    with connect(db_path) as conn:
        rows = conn.execute("SELECT rel_path, artist, title FROM tracks").fetchall()
        changes = []
        for rel_path, artist, title in rows:
            count = counts.get(track_key(artist, title), 0)
            if count > 0:
                changes.append((rel_path, count))
        with conn:
            conn.executemany(
                "INSERT INTO plays (rel_path, count) VALUES (?, ?) "
                "ON CONFLICT(rel_path) DO UPDATE SET count = excluded.count",
                changes,
            )
    return len(changes)

def apply_listen_counts(db_path: Path, listens: list) -> int:
    """Replace play counts with ListenBrainz's. Returns how many tracks changed.

    `listens` are listenbrainz.ListenCount: a song's artist and title, the
    MusicBrainz recordings it was matched to, and how often it was listened to.
    A song whose recording ID one of the tracks has counts for that track;
    otherwise artist and title decide, as with Last.fm. A track that ListenBrainz
    has no listens for keeps its local count.
    """
    with connect(db_path) as conn:
        rows = conn.execute("SELECT rel_path, artist, title FROM tracks ORDER BY position").fetchall()
        by_key: dict[str, str] = {}
        for rel_path, artist, title in rows:
            by_key.setdefault(track_key(artist, title), rel_path)
        by_recording: dict[str, str] = {}
        for rel_path, value in conn.execute(
            "SELECT rel_path, value FROM track_tags WHERE name = 'musicbrainztrackid'"
        ):
            for recording in value.split(";"):
                if recording.strip():
                    by_recording.setdefault(recording.strip().lower(), rel_path)
        counts: dict[str, int] = {}
        for listen in listens:
            rel_path = next(
                (by_recording[i] for i in listen.recording_ids if i in by_recording), None
            ) or by_key.get(track_key(listen.artist, listen.title))
            if rel_path is not None:
                counts[rel_path] = counts.get(rel_path, 0) + listen.count
        with conn:
            conn.executemany(
                "INSERT INTO plays (rel_path, count) VALUES (?, ?) "
                "ON CONFLICT(rel_path) DO UPDATE SET count = excluded.count",
                counts.items(),
            )
    return len(counts)


def save_scan(
    db_path: Path, tracks: list[ScannedTrack], covers: dict[str, bytes]
) -> None:
    """Replace a library's contents with a new scan, all in one transaction.

    If anything fails, the previous contents stay exactly as they were.
    """
    rows = (
        (
            position,
            track.rel_path,
            track.info.title,
            track.info.artist,
            track.info.album_artist,
            track.info.album,
            track.info.year,
            track.info.genre,
            track.info.track_number,
            track.info.disc_number,
            track.info.duration_ms,
            track.file_size,
            track.modified,
            track.info.cover_key,
        )
        for position, track in enumerate(tracks)
    )
    tag_rows = (
        (track.rel_path, name, value)
        for track in tracks
        for name, value in track.info.tags.items()
    )
    with connect(db_path) as conn:
        with conn:  # commits on success, rolls back on error
            conn.execute("DELETE FROM tracks")
            conn.execute("DELETE FROM covers")
            conn.execute("DELETE FROM track_tags")
            conn.executemany(
                "INSERT INTO covers (cover_key, thumbnail) VALUES (?, ?)",
                covers.items(),
            )
            conn.executemany(
                "INSERT INTO tracks (position, rel_path, title, artist, "
                "album_artist, album, year, genre, track_number, disc_number, "
                "duration_ms, file_size, modified, cover_key) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            conn.executemany(
                "INSERT INTO track_tags (rel_path, name, value) VALUES (?, ?, ?)",
                tag_rows,
            )
            # A rating in a file wins; a song without one keeps the rating it has here.
            conn.executemany(
                "INSERT OR REPLACE INTO ratings (rel_path, rating) VALUES (?, ?)",
                ((track.rel_path, track.info.rating) for track in tracks if track.info.rating),
            )
            # On a library's first scan nothing is "new", so file dates tell songs apart.
            first_scan = conn.execute("SELECT COUNT(*) FROM track_added").fetchone()[0] == 0
            now = datetime.now().timestamp()
            conn.executemany(
                "INSERT OR IGNORE INTO track_added (rel_path, added_at) VALUES (?, ?)",
                (
                    (track.rel_path, track.modified if first_scan and track.modified else now)
                    for track in tracks
                ),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('scanned_at', ?)",
                (datetime.now().isoformat(timespec="seconds"),),
            )


def add_tracks(db_path: Path, tracks: list[ScannedTrack], covers: dict[str, bytes]) -> None:
    """Add new songs after the others, without a whole scan (imported songs).
    A song already there by its path is updated instead."""
    with connect(db_path) as conn:
        with conn:
            conn.executemany(
                "INSERT OR IGNORE INTO covers (cover_key, thumbnail) VALUES (?, ?)",
                covers.items(),
            )
            now = datetime.now().timestamp()
            for track in tracks:
                info = track.info
                conn.execute("DELETE FROM tracks WHERE rel_path = ?", (track.rel_path,))
                position = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM tracks").fetchone()[0]
                conn.execute(
                    "INSERT INTO tracks (position, rel_path, title, artist, "
                    "album_artist, album, year, genre, track_number, disc_number, "
                    "duration_ms, file_size, modified, cover_key) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        position, track.rel_path, info.title, info.artist, info.album_artist,
                        info.album, info.year, info.genre, info.track_number, info.disc_number,
                        info.duration_ms, track.file_size, track.modified, info.cover_key,
                    ),
                )
                conn.execute("DELETE FROM track_tags WHERE rel_path = ?", (track.rel_path,))
                conn.executemany(
                    "INSERT INTO track_tags (rel_path, name, value) VALUES (?, ?, ?)",
                    [(track.rel_path, name, value) for name, value in info.tags.items()],
                )
                if info.rating:
                    conn.execute(
                        "INSERT OR REPLACE INTO ratings (rel_path, rating) VALUES (?, ?)",
                        (track.rel_path, info.rating),
                    )
                conn.execute(
                    "INSERT OR IGNORE INTO track_added (rel_path, added_at) VALUES (?, ?)",
                    (track.rel_path, now),
                )


def update_tracks(db_path: Path, tracks: list[ScannedTrack], covers: dict[str, bytes]) -> None:
    """Store new tags for some tracks, after their files were edited."""
    with connect(db_path) as conn:
        with conn:
            conn.executemany(
                "INSERT OR IGNORE INTO covers (cover_key, thumbnail) VALUES (?, ?)",
                covers.items(),
            )
            for track in tracks:
                info = track.info
                conn.execute(
                    "UPDATE tracks SET title = ?, artist = ?, album_artist = ?, album = ?, "
                    "year = ?, genre = ?, track_number = ?, disc_number = ?, duration_ms = ?, "
                    "file_size = ?, modified = ?, cover_key = ? WHERE rel_path = ?",
                    (
                        info.title, info.artist, info.album_artist, info.album, info.year,
                        info.genre, info.track_number, info.disc_number, info.duration_ms,
                        track.file_size, track.modified, info.cover_key, track.rel_path,
                    ),
                )
                conn.execute("DELETE FROM track_tags WHERE rel_path = ?", (track.rel_path,))
                conn.executemany(
                    "INSERT INTO track_tags (rel_path, name, value) VALUES (?, ?, ?)",
                    [(track.rel_path, name, value) for name, value in info.tags.items()],
                )
            conn.execute(
                "DELETE FROM covers WHERE cover_key NOT IN "
                "(SELECT cover_key FROM tracks WHERE cover_key IS NOT NULL)"
            )


def move_tracks(db_path: Path, moves: dict[str, str]) -> None:
    """Note that files moved ({old relative path: new one}), keeping all they had here."""
    pairs = [(new, old) for old, new in moves.items()]
    with connect(db_path) as conn:
        with conn:
            for table in (
                "tracks", "plays", "ratings", "track_tags", "track_added", "track_settings"
            ):
                # REPLACE: the song that moved in wins over old rows left under that path.
                conn.executemany(
                    f"UPDATE OR REPLACE {table} SET rel_path = ? WHERE rel_path = ?", pairs
                )
            conn.executemany("UPDATE play_log SET rel_path = ? WHERE rel_path = ?", pairs)
            conn.executemany("UPDATE song_links SET rel_path = ? WHERE rel_path = ?", pairs)


def added_times(db_path: Path, rel_paths: list[str]) -> dict[str, float]:
    """When these tracks joined the library ({relative path: seconds since 1970})."""
    with connect(db_path) as conn:
        found: dict[str, float] = {}
        for start in range(0, len(rel_paths), 500):  # SQLite limits the number of "?"
            part = rel_paths[start : start + 500]
            marks = ", ".join("?" * len(part))
            found.update(conn.execute(
                f"SELECT rel_path, added_at FROM track_added WHERE rel_path IN ({marks})", part
            ).fetchall())
        return found


def file_states(db_path: Path) -> dict[str, tuple[int | None, float | None]]:
    """Each track's file size and date as last read ({relative path: (size, date)}),
    for telling which files changed since."""
    with connect(db_path) as conn:
        return {
            rel_path: (size, modified)
            for rel_path, size, modified in conn.execute(
                "SELECT rel_path, file_size, modified FROM tracks"
            )
        }


def track_paths(db_path: Path) -> list[str]:
    """The relative path of every track of a library."""
    with connect(db_path) as conn:
        return [row[0] for row in conn.execute("SELECT rel_path FROM tracks ORDER BY position")]


def load_level_target(db_path: Path) -> float | None:
    """The library's remembered volume (a track gain in dB), if it has been levelled."""
    with connect(db_path) as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = 'level_target'").fetchone()
    try:
        return float(row[0]) if row else None
    except ValueError:
        return None


def save_level_target(db_path: Path, target: float) -> None:
    with connect(db_path) as conn:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('level_target', ?)",
                (str(target),),
            )


def clear_level_target(db_path: Path) -> None:
    with connect(db_path) as conn:
        with conn:
            conn.execute("DELETE FROM meta WHERE key = 'level_target'")


def merge_plays(db_path: Path, keep: str, merged: list[str]) -> tuple[int, float | None, float | None]:
    """Give one track the plays of others that are about to be removed (copies of
    the same song): their counts are added, and the latest play and the earliest
    "added" are kept. Returns the track's (play count, last played, added at)."""
    rel_paths = [keep, *merged]
    marks = ", ".join("?" * len(rel_paths))
    with connect(db_path) as conn:
        count, last_played = conn.execute(
            f"SELECT COALESCE(SUM(count), 0), MAX(last_played) FROM plays WHERE rel_path IN ({marks})",
            rel_paths,
        ).fetchone()
        (added_at,) = conn.execute(
            f"SELECT MIN(added_at) FROM track_added WHERE rel_path IN ({marks})", rel_paths
        ).fetchone()
        with conn:
            if count or last_played is not None:
                conn.execute(
                    "INSERT INTO plays (rel_path, count, last_played) VALUES (?, ?, ?) "
                    "ON CONFLICT(rel_path) DO UPDATE SET "
                    "count = excluded.count, last_played = excluded.last_played",
                    (keep, count, last_played),
                )
            if added_at is not None:
                conn.execute(
                    "INSERT OR REPLACE INTO track_added (rel_path, added_at) VALUES (?, ?)",
                    (keep, added_at),
                )
            conn.executemany(
                "UPDATE play_log SET rel_path = ? WHERE rel_path = ?",
                ((keep, rel_path) for rel_path in merged),
            )
            conn.executemany(
                "UPDATE song_links SET rel_path = ? WHERE rel_path = ?",
                ((keep, rel_path) for rel_path in merged),
            )
    return count, last_played, added_at


def drop_tracks(db_path: Path, rel_paths: list[str]) -> None:
    """Take tracks whose files are gone out of the library, as a rescan does: their
    plays, ratings and settings stay, in case the files come back."""
    with connect(db_path) as conn:
        with conn:
            conn.executemany("DELETE FROM tracks WHERE rel_path = ?", ((rel,) for rel in rel_paths))
            conn.executemany("DELETE FROM track_tags WHERE rel_path = ?", ((rel,) for rel in rel_paths))
            conn.execute(
                "DELETE FROM covers WHERE cover_key NOT IN "
                "(SELECT cover_key FROM tracks WHERE cover_key IS NOT NULL)"
            )


def remove_track(db_path: Path, rel_path: str) -> None:
    """Drop one track from a library (after its file was deleted)."""
    with connect(db_path) as conn:
        with conn:
            conn.execute("DELETE FROM tracks WHERE rel_path = ?", (rel_path,))
            conn.execute("DELETE FROM plays WHERE rel_path = ?", (rel_path,))
            conn.execute("DELETE FROM play_log WHERE rel_path = ?", (rel_path,))
            conn.execute("DELETE FROM song_links WHERE rel_path = ?", (rel_path,))
            conn.execute("DELETE FROM ratings WHERE rel_path = ?", (rel_path,))
            conn.execute("DELETE FROM track_tags WHERE rel_path = ?", (rel_path,))
            conn.execute("DELETE FROM track_added WHERE rel_path = ?", (rel_path,))
            conn.execute("DELETE FROM track_settings WHERE rel_path = ?", (rel_path,))
            conn.execute(
                "DELETE FROM covers WHERE cover_key NOT IN "
                "(SELECT cover_key FROM tracks WHERE cover_key IS NOT NULL)"
            )


# ----- saved session -----


def save_session(db_path: Path, session: SavedSession) -> None:
    """Remember what was playing, in the library's own database."""
    values = [
        ("session_track", session.rel_path),
        ("session_position_ms", str(session.position_ms)),
        ("session_order", json.dumps(session.order, separators=(",", ":"))),
        ("session_order_position", str(session.order_position)),
        (
            "session_queued",
            json.dumps([1 if flag else 0 for flag in session.queued], separators=(",", ":")),
        ),
        ("session_stop_after", str(session.stop_after_index)),
        ("session_playlist", session.playlist),
    ]
    with connect(db_path) as conn:
        with conn:
            conn.executemany(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", values
            )


def load_session(db_path: Path) -> SavedSession | None:
    """The saved session, or None if there is none or it is unreadable."""
    with connect(db_path) as conn:
        meta = dict(conn.execute("SELECT key, value FROM meta"))
    try:
        order = [int(row) for row in json.loads(meta["session_order"])]
        queued_text = meta.get("session_queued")
        queued = (
            [bool(int(flag)) for flag in json.loads(queued_text)]
            if queued_text
            else [False] * len(order)
        )
        return SavedSession(
            rel_path=meta["session_track"],
            position_ms=max(0, int(meta["session_position_ms"])),
            order=order,
            order_position=int(meta["session_order_position"]),
            queued=queued,
            stop_after_index=int(meta.get("session_stop_after", -1)),
            playlist=meta.get("session_playlist", ""),
        )
    except (KeyError, ValueError, TypeError):
        return None


def clear_session(db_path: Path) -> None:
    with connect(db_path) as conn:
        with conn:
            conn.execute(
                "DELETE FROM meta WHERE key IN ('session_track', "
                "'session_position_ms', 'session_order', 'session_order_position', "
                "'session_queued', 'session_stop_after', 'session_playlist')"
            )


# ----- internal -----


def _read_info(db_path: Path) -> LibraryInfo | None:
    try:
        with connect(db_path) as conn:
            meta = dict(conn.execute("SELECT key, value FROM meta"))
            count = conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
    except sqlite3.Error:
        return None
    if "root" not in meta:
        return None
    root = Path(meta["root"])
    return LibraryInfo(
        id=_id_for(meta["root"]),
        name=meta.get("name") or root.name or str(root),
        root=root,
        db_path=db_path,
        scanned_at=meta.get("scanned_at"),
        track_count=count,
    )