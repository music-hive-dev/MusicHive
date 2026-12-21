"""MusicHive: application startup and UI wiring."""

import base64
import datetime
import faulthandler
import signal
import hashlib
import html
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
import random
import re
import json
import secrets
from collections import deque
from dataclasses import dataclass

STARTUP_HANG_SECONDS = 30  # see log_to_file


def log_to_file() -> None:
    """The Windows build has no console, so keep what would be printed in a log file.

    This runs before anything else is imported, so that a crash while starting
    Qt or GStreamer is written down too.
    """
    folder = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "MusicHive"
    folder.mkdir(parents=True, exist_ok=True)
    log = open(folder / "musichive.log", "w", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = log
    faulthandler.enable(log)  # also a crash inside Qt or GStreamer, which Python cannot catch
    # If the window has not appeared after this long, write down where startup is stuck.
    faulthandler.dump_traceback_later(STARTUP_HANG_SECONDS)
    if getattr(sys, "frozen", False):
        # PyInstaller keeps GStreamer's list of plugins in the program's folder,
        # which several copies would share and which may not be writable.
        os.environ["GST_REGISTRY"] = str(folder / "gstreamer-registry.bin")


if __name__ == "__main__" and (sys.stdout is None or sys.stderr is None):
    log_to_file()

# Before Qt and GStreamer start their threads (see memory.py).
from src import memory  # noqa: E402

memory.limit_pools()

import shiboken6
from PySide6.QtCore import (
    QByteArray,
    QDate,
    QDir,
    QEvent,
    QFile,
    QIODevice,
    QItemSelection,
    QItemSelectionModel,
    QLocale,
    QMimeData,
    QModelIndex,
    QObject,
    QRect,
    QRegularExpression,
    QSettings,
    QSize,
    QStandardPaths,
    QThreadPool,
    QTimer,
    QUrl,
    Qt,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QCursor,
    QDesktopServices,
    QFont,
    QFontDatabase,
    QIcon,
    QIconEngine,
    QImage,
    QPainter,
    QPalette,
    QPixmap,
    QRegularExpressionValidator,
    QTextDocumentFragment,
)
if sys.platform != "win32":  # the Windows build's Qt has no D-Bus, and nothing there uses it
    from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSlider,
    QApplication,
    QColorDialog,
    QComboBox,
    QDialogButtonBox,
    QFileDialog,
    QHeaderView,
    QLabel,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QProxyStyle,
    QSlider,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolTip,
    QInputDialog,
    QStackedWidget,
    QTabWidget,
    QWidget,
)

from src import i18n, library_db, theme
from src.i18n import QT_TR_NOOP, tr
from src.artist_info import ArtistInfoService
from src.audio_player import AudioPlayer
from src.cast import BROWSER, CHROMECAST, CastDevice, CastError, CastFinder
from src.cast_browser import screen_style
from src.cast_screen import CastScreen
from src.cover_view import SquareCover, decode_cover
from src.drag_label import LabelDragUiLoader
from src.formatting import format_long_duration, format_size, format_time
from src.library_db import LibraryInfo, SavedSession
from src.columns_dialog import ColumnsDialog
from src.filter_bar import FilterBar
from src.genre_groups import main_genre_icon, main_genres
from src.library_groups import GROUPERS, TrackGroup, add_genres, group_key, split_genres
from src.side_list import (
    COMPUTER_SECTION,
    DEVICE,
    DEVICES_SECTION,
    FOLDER,
    PIN,
    PLAYLIST,
    PLAYLISTS_SECTION,
    PODCAST,
    PODCASTS_SECTION,
    SECTION,
    SECTION_OF,
    STATION,
    STATIONS_SECTION,
    SectionDragger,
    SideListDelegate,
    SideListModel,
    entry_id,
)
from src.library_scanner import ScanSignals, ScanTask
from src.play_order import Placeholder, PlayOrder
from src.discord_cover import DiscordCovers
from src.discord_rpc import DiscordPresence, make_activity
from src.elided_label import ElidedLabel
from src.tab_strip import MiddleClickFilter, TabManager, TabStrip
from src.header_box import HeaderBox, box_colour
from src.lastfm import LastFmClient
from src.listenbrainz import MBID_FIELDS, ListenBrainzClient
from src.media_keys import NEXT, PLAY_PAUSE, PREVIOUS, STOP, MediaKeys
from src.library_watcher import ChangesSignals, FolderScanTask, LibraryWatcher
from src.scrobbling_dialog import ScrobblingDialog, load_dialog
from src.listening import ListenTracker
from src.m3u import M3uTrack, read_m3u, write_m3u
from src.mpris import NO_TRACK, MprisService, cover_file_url, file_url
from src.track_list import (
    all_columns,
    built_in_column,
    columns_from_keys,
    sort_rows,
    text_key,
    tag_column,
    QueueModel,
    SortedTrackModel,
    TrackDelegate,
    TrackListModel,
    setup_track_view,
)
from src.online_search import (
    EMBEDDED,
    HAS_LYRICS_TAG,
    LRC,
    SAVE_TO_LRC,
    AutoLyricsSong,
    OnlineKeys,
    OnlineSearch,
)
from src.auto_tag import CHECKED_TAG, AutoTagSong, ask_auto_tag, remembered_options
from src.import_songs import FileDropFilter, ImportSignals, ImportTask, ask_import, collect
from src.music_library import SUPPORTED_EXTENSIONS
from src.check_covers import CheckCoversTool
from src.check_tags import CheckTagsTool
from src.find_duplicates import FindDuplicatesTool
from src.tag_history_dialog import TagHistoryWindow
from src.convert_files import ConvertFilesTool, ConvertSong
from src.device_sync import DeviceSyncPanel
from src.background_writes import BackgroundWrites
from src.devices import DeviceEjector, DevicesTab, connected_devices, open_in_dolphin
from src.equaliser import (
    EqualiserWindow,
    equaliser_preset,
    equaliser_preset_names,
    load_equaliser,
)
from src.level_volume import ALL_GAIN_TAGS, LevelVolumeTool, album_gain
from src.fix_listens import FixListensDialog
from src.link_plays import LinkPlaysDialog
from src.play_history import ImportResult, PlayHistoryDialog
from src.stats_view import CUSTOM_WIDGETS as STATS_WIDGETS, StatsTab
from src.song_card import SongCard, SongCardDialog, rank_of
from src.year_review import YearReviewDialog
from src.settings_transfer import export_settings, import_settings
from src.sound_settings import CROSSFADE_KEY, SoundSettingsTab, load_sound_settings
from src.organise_files import FileMove, OrganiseDialog, OrganiseResult
from src.tag_editor import LyricsSyncLink, TagEditorDialog
from src.tag_writer import SaveResult, TagJob, TagWriter
from src.mini_player import MiniPlayer
from src.window_place import WindowPlace
from src.updates import (
    INSTALLER,
    PACKAGE_KINDS,
    STARTUP_DELAY_MS,
    PackageInstall,
    Release,
    SelfUpdate,
    UpdateChecker,
    UpdateDownload,
    remove_old_downloads,
    run_installer,
    self_update,
)
from src.version import VERSION
from src.now_playing import LyricsView, Visualizer, colours_of
from src.podcast_view import PodcastSettingsTab, PodcastsTab, format_date
from src.radio import RadioManager
from src.radio_stream import RadioStream, split_title
from src.radio_view import RadioSettingsTab, RadioTab
from src.subsonic import LEVEL_KEY as SUBSONIC_LEVEL_KEY
from src.subsonic import LYRICS_KEY as SUBSONIC_LYRICS_KEY
from src.subsonic import (
    SubsonicConfig,
    artist_key,
    SubsonicService,
    SubsonicSong,
    load_config,
    match_key,
    save_password,
)
from src.subsonic_view import SubsonicPartySource, SubsonicTab
from src.same_name import ID_TAGS, identity
from src.same_name import mark as mark_shared_names
from src.new_releases import NewRelease, NewReleases, library_artists, titles
from src.nyan_bar import NyanBar
from src.on_this_day import DATE_TAGS, albums_on
from src.suggestions_view import SuggestionsTab
from src.letter_bar import LetterBar
from src.sleep_timer import DEFAULT_FADE_SECONDS, FADE_KEY, SleepTimer
from src.podcasts import PodcastManager
from src.auto_dj import KEEP_AHEAD, NOTHING_FOUND_WAIT_MS, SEEDS, AutoDj, Candidate, Seed
from src.party import (
    Guest,
    new_code,
    valid_code,
    LibrarySource,
    PartyError,
    PartyHost,
    PartySong,
    PartyState,
    genres_of,
    qr_image,
    qr_png,
)
from src.shortcuts import Shortcuts, ShortcutsSettingsTab
from src.lyrics_settings import LyricsSettings, LyricsSettingsTab, load_lyrics_settings
from src.number_field import NumberField
from src.type_ahead import (
    DEFAULT_RESET_SECONDS,
    FIND_RESET_KEY,
    add_type_ahead,
    set_reset_seconds,
)
from src.visualiser_settings import (
    VisualiserSettings,
    VisualiserSettingsTab,
    for_mini_player,
    load_visualiser_presets,
    load_visualiser_settings,
    visualiser_preset_names,
)
from src.song_settings import SoundPresets, chosen_presets
from src.star_rating import StarRating
from src.tray import TrayMinimizer
from src.track_metadata import (
    LATIN_TAGS,
    TagChanges,
    TrackInfo,
    read_editable_file,
    read_track_details,
)
from src.playlist_models import (
    ClickFilter,
    HistoryTrackModel,
    PlaylistSortedModel,
    PlaylistTrackModel,
    IconAnimation,
    is_animated_gif,
    make_square_icon,
)
from src.auto_playlist import (
    MAIN_GENRE_TAG, PLAYS_TAG, TIME_TAG, apply_limit, song_matches, with_added,
)
from src.song_table import SongEntry, ask_add_matching
from src.playlist_dialog import AutoPlaylistEditDialog, PlaylistDetails, PlaylistEditDialog
from src.playlists import Playlist, PlaylistStore


UI_DIR = Path(__file__).parent / "ui"
UI_FILE = UI_DIR / "player.ui"
DEVICE_CHECK_MS = 3000  # how often to look for devices being plugged in or removed
# The Application ID of your Discord application (public, not a secret).
# Leave it empty to disable the Discord menu item.
DISCORD_CLIENT_ID = "1568612126409498656"
DISCORD_PREUPLOAD_COUNT = 2  # how many of the next tracks get their cover uploaded early
# Your Last.fm API account (see the setup steps). The secret is not meant to be public.
SECRETS_FILE_NAME = "secrets"
# What a new secrets file holds: the keys to fill in (Settings, Online).
SECRETS_TEMPLATE = {
    "lastfm_api_key": "",
    "lastfm_api_secret": "",
    "discogs_token": "",
    "theaudiodb_api_key": "",
    "getsongbpm_api_key": "",
    "listenbrainz_token": "",
}


def load_secrets() -> dict:
    """Read API secrets from ~/Music/.musichive/secrets (kept out of the code)."""
    path = library_db.data_dir() / SECRETS_FILE_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}
# Before anything below opens a file in the data folder.
DATA_MOVE_RESULT = library_db.finish_data_move()
_SECRETS = load_secrets()
LASTFM_API_KEY = _SECRETS.get("lastfm_api_key", "")
LASTFM_API_SECRET = _SECRETS.get("lastfm_api_secret", "")
ONLINE_KEYS = OnlineKeys(
    lastfm=LASTFM_API_KEY,
    discogs=str(_SECRETS.get("discogs_token", "")).strip(),
    theaudiodb=str(_SECRETS.get("theaudiodb_api_key", "")).strip(),
    getsongbpm=str(_SECRETS.get("getsongbpm_api_key", "")).strip(),
)
SCROBBLING_UI_FILE = UI_DIR / "scrobbling.ui"
IMPORT_HISTORY_UI_FILE = UI_DIR / "import_history.ui"
LINK_PLAYS_UI_FILE = UI_DIR / "link_plays.ui"
FIX_LISTENS_UI_FILE = UI_DIR / "fix_listens.ui"
PLAYLIST_EDIT_UI_FILE = UI_DIR / "playlist_edit.ui"
AUTO_PLAYLIST_EDIT_UI_FILE = UI_DIR / "auto_playlist_edit.ui"
AUTO_PLAYLIST_RULE_UI_FILE = UI_DIR / "auto_playlist_rule.ui"
COLUMNS_EDIT_UI_FILE = UI_DIR / "columns_edit.ui"
TAG_EDIT_UI_FILE = UI_DIR / "tag_edit.ui"
SETTINGS_UI_FILE = UI_DIR / "settings.ui"
AUTO_TAG_UI_FILE = UI_DIR / "auto_tag.ui"
ORGANISE_UI_FILE = UI_DIR / "organise_files.ui"
WATCH_LIBRARY_KEY = "library/watchFolder"
MEDIA_KEYS_KEY = "shortcuts/globalMediaKeys"  # Windows: the media keys work everywhere
LIBRARY_REFRESH_DELAY_MS = 400  # tabs are rebuilt this long after the last library change
WATCH_RETRY_MS = 5000  # how soon to look again while MusicHive itself works on the library
EQUALISER_UI_FILE = UI_DIR / "equaliser.ui"
LEVEL_VOLUME_UI_FILE = UI_DIR / "level_volume.ui"
IMPORT_UI_FILE = UI_DIR / "import.ui"
CONVERT_UI_FILE = UI_DIR / "convert_files.ui"
CHECK_COVERS_UI_FILE = UI_DIR / "check_covers.ui"
CHECK_TAGS_UI_FILE = UI_DIR / "check_tags.ui"
FIND_DUPLICATES_UI_FILE = UI_DIR / "find_duplicates.ui"
MUSICBRAINZ_UI_FILE = UI_DIR / "musicbrainz_lookup.ui"
TAG_HISTORY_UI_FILE = UI_DIR / "tag_history.ui"
COVER_WINDOW_UI_FILE = UI_DIR / "cover_window.ui"
CAST_WINDOW_UI_FILE = UI_DIR / "cast_window.ui"
PARTY_WINDOW_UI_FILE = UI_DIR / "party.ui"
YEAR_REVIEW_UI_FILE = UI_DIR / "year_review.ui"
SONG_CARD_UI_FILE = UI_DIR / "song_card.ui"
PARTY_RECAP_UI_FILE = UI_DIR / "party_recap.ui"
REMOTE_WINDOW_UI_FILE = UI_DIR / "remote.ui"
PARTY_CODE_KEY = "partyAddressCode"  # + "/party" or "/remote": the code in the address
REMOTE_QR_SIDE = 280  # points; the QR code in the Phone Remote window
AUTO_DJ_ID = "auto-dj"  # the Auto-DJ's "guest id", for its songs from the server
RECENT_KEPT = 50  # songs played lately, which the Suggestions tab leaves out
NYAN_CAT_KEY = "view/nyanCat"
NYAN_CAT_NAME = re.compile(r"nyan[\s_-]*cat", re.IGNORECASE)
DISCOVER_KEY = "suggestions/weeklyDiscover"
DISCOVER_WEEK_KEY = "suggestions/discoverWeek"  # per library: the week it was made last
DISCOVER_CHECK_MS = 60 * 60 * 1000  # how often to see whether a new week began
DISCOVER_FIRST_CHECK_MS = 15_000  # after starting, once the library is open
DISCOVER_SEED_DAYS = 7  # the songs it goes by: played this long ago at most
DISCOVER_SEEDS = 12
DISCOVER_FRESH_DAYS = 30  # songs played this lately aren't picked
DISCOVER_LIBRARY_SONGS = 25
DISCOVER_SERVER_SONGS = 5
OTHER_SPELLINGS_SEARCHED = 3  # other ways a searched name is written, asked of the server too
# What the search field searches in each tab (by the tab's name in player.ui).
TAB_SEARCH = {
    "nowPlayingTab": "nowplaying",
    "songsTab": "songs",
    "playlistsTab": "playlists",
    "artistsTab": "artists",
    "albumsTab": "albums",
    "historyTab": "history",
    "radioTab": "radio",
    "podcastsTabPage": "podcasts",
    "subsonicTab": "subsonic",
}
LIVE_SEARCHES = {"songs", "playlists", "artists", "albums", "history"}  # search while typing
SEARCH_PLACEHOLDERS = {
    "nowplaying": QT_TR_NOOP("Search your songs…"),
    "songs": QT_TR_NOOP("Search your songs…"),
    "playlists": QT_TR_NOOP("Search this playlist…"),
    "artists": QT_TR_NOOP("Search artists and their songs…"),
    "albums": QT_TR_NOOP("Search albums and their songs…"),
    "history": QT_TR_NOOP("Search what you played…"),
    "radio": QT_TR_NOOP("Search stations, or paste a stream address…"),
    "podcasts": QT_TR_NOOP("Search podcasts, or paste a feed address…"),
    "subsonic": QT_TR_NOOP("Search your Subsonic server…"),
}
NOTHING_TO_SEARCH = QT_TR_NOOP("Nothing to search here")


@dataclass
class PartyImport:
    """A party guest's song on its way from the Subsonic server."""

    root: Path  # the library it goes into
    guest: Guest
    placeholder: str  # the key of its place in the queue ("" if it has none)

SERVER_COVER_SIDE = 600  # pixels asked of the Subsonic server for the playing song's cover
def is_host_pin(pin: str) -> bool:
    """4 to 8 digits: enough not to be guessed in the tries a phone gets."""
    return re.fullmatch(r"[0-9]{4,8}", pin) is not None


PARTY_QR_SIDE = 320  # points; the QR code in the Party Mode window
PARTY_TV_QR_SIDE = 200  # pixels; the QR code on a cast video (cast_screen.ui)
PARTY_PAGE_QR_SIDE = 600  # pixels; the QR code on a TV's browser page
ABOUT_UI_FILE = UI_DIR / "about.ui"
UPDATE_UI_FILE = UI_DIR / "update.ui"
MINI_PLAYER_UI_FILE = UI_DIR / "mini_player.ui"
CAST_SCREEN_UI_FILE = UI_DIR / "cast_screen.ui"
CAST_VIDEO_KEY = "castWithPictures"
CAST_BROWSER_CODE_KEY = "castBrowserCode"  # the number in the browser page's address

# How long after a track starts before Last.fm is told what is playing.
NOW_PLAYING_DELAY_MS = 3000

# If the track is further in than this, Previous restarts it instead of
# going back to the previous track.
PREVIOUS_RESTART_THRESHOLD_MS = 5000
EPISODE_SAVE_SECONDS = 5  # how often the place in an episode is written down
SESSION_SAVE_SECONDS = 30  # how often the place in a song is written down while playing

GROUP_ICON_SIDE = 128  # pixels, the image at the top of the Artists and Albums tabs
# Starts a saved play source that is an artist or album. Playlist names cannot
# contain "/", so this can never be mistaken for one.
GROUP_SOURCE_PREFIX = "/"

SONGS_FILTER_OWNER = "songs"  # the Songs tab, in the saved filters
# Each tab remembers its filter (see capture_tab): the owner it is saved under.
TAB_FILTER_OWNERS = {"songsTab": SONGS_FILTER_OWNER, "artistsTab": "artist", "albumsTab": "album"}
# The Artists and Albums pages can show any kind of filter (the Genres tab is the
# Artists page on genres): for each kind, its icon (in assets), the tab's name
# while nothing is chosen, and what the search field looks through.
FILTER_KIND_ICONS = {
    "album": "disc",
    "artist": "user",
    "album_artist": "user",
    "genre": "tag",
    "main_genre": "tags",
    "year": "calendar",
    "decade": "calendar",
}
FILTER_KIND_TITLES = {
    "album": QT_TR_NOOP("Albums"),
    "artist": QT_TR_NOOP("Artists"),
    "album_artist": QT_TR_NOOP("Album Artists"),
    "genre": QT_TR_NOOP("Genres"),
    "main_genre": QT_TR_NOOP("Main Genres"),
    "year": QT_TR_NOOP("Years"),
    "decade": QT_TR_NOOP("Decades"),
}
FILTER_KIND_SEARCHES = {
    "album": QT_TR_NOOP("Search albums and their songs…"),
    "artist": QT_TR_NOOP("Search artists and their songs…"),
    "album_artist": QT_TR_NOOP("Search album artists and their songs…"),
    "genre": QT_TR_NOOP("Search genres and their songs…"),
    "main_genre": QT_TR_NOOP("Search main genres and their songs…"),
    "year": QT_TR_NOOP("Search years and their songs…"),
    "decade": QT_TR_NOOP("Search decades and their songs…"),
}
# The song table of a page, whose scroll position each tab remembers.
TAB_TABLES = {
    "songsTab": "libraryList",
    "playlistsTab": "playlistSongList",
    "historyTab": "historyList",
    "artistsTab": "artistSongList",
    "albumsTab": "albumSongList",
}
SONG_SEARCH_DELAY_MS = 200
SEARCH_CLEAR_ICON_SCALE = 0.55  # how much of its button the search bar's clear icon fills
HISTORY_SOURCE = "history"  # the History tab, as a list that can be played from
# Offered in an auto-playlist's rules even before a library has been rescanned.
COMMON_RULE_TAGS = (
    "album", "albumartist", "artist", "date", "genre", "maingenre", "plays", "rating", "time", "title"
)

# What MPRIS calls the playback states and repeat modes.
MPRIS_STATUS = {"playing": "Playing", "paused": "Paused", "stopped": "Stopped"}
MPRIS_LOOP_STATUS = {"off": "None", "one": "Track", "all": "Playlist"}

# Volume change for one notch of the mouse wheel, in percent.
VOLUME_WHEEL_STEP = 1
VOLUME_WHEEL_SHIFT_STEP = 10
# Qt reports one wheel notch as this much angle delta.
WHEEL_NOTCH = 120
# Qt closes a tooltip after 10 seconds by default. The volume tooltip should
# wait for the mouse to move, so it gets a limit it will not reach in practice.
VOLUME_TOOLTIP_MS = 3_600_000
# How far (in pixels) the mouse can drift before the volume tooltip closes.
VOLUME_TOOLTIP_DRIFT = 2

REPEAT_STATUS = {
    "off": QT_TR_NOOP("Repeat off"),
    "all": QT_TR_NOOP("Repeat all songs"),
    "one": QT_TR_NOOP("Repeat current song"),
}

# Icon (a file name in assets/, without ".svg") for each context menu entry.
MENU_ICONS = {
    "play_now": "play",
    "play_next": "list-start",
    "add_to_queue": "list-plus",
    "add_to_end": "list-end",
    "add_to_playlist": "list-music",
    "cut": "scissors",
    "copy": "clipboard-copy",
    "paste": "clipboard-paste",
    "select_all": "list-check",
    "save_image": "save",
    "song_card": "image",
    "edit": "pencil",
    "delete_from_playlist": "x",
    "exclude_from_playlist": "circle-x",
    "delete_file": "trash",
    "go_to": "library",
    "remove_from_upcoming": "minus",
    "end_after": "eject",
    "new_playlist": "plus",
    "new_auto_playlist": "list-sparkle",
    "edit_playlist": "pencil",
    "play_playlist": "play",
    "playlist_icon": "library",
    "remove_playlist_icon": "x",
    "delete_playlist": "trash",
    "lock_playlist": "lock",
    "import_playlist": "list-plus",
    "export_playlist": "list-music",
    "duplicate_playlist": "clipboard-copy",
    "new_folder": "folder-plus",
    "rename_folder": "pencil",
    "delete_folder": "trash",
    "move_to_folder": "list-start",
    "pin_folder": "pin",
    "open_folder": "door-open",
    "show_in_files": "folder",
    "unpin_folder": "pin-off",
    "pin_playlist": "pin",
    "unpin_playlist": "pin-off",
    "sync_device": "refresh-cw",
    "open_device": "folder-output",
    "remove_device": "eject",
}

# "Go to" entries: (menu label, name of the TrackInfo field to match)
GO_TO_FIELDS = (
    (QT_TR_NOOP("Title"), "title"),
    (QT_TR_NOOP("Artist"), "artist"),
    (QT_TR_NOOP("Album artist"), "album_artist"),
    (QT_TR_NOOP("Album"), "album"),
    (QT_TR_NOOP("Year"), "year"),
    (QT_TR_NOOP("Genre"), "genre"),
    (QT_TR_NOOP("Main genre"), "main_genre"),
)

# Go to › On Subsonic: what each entry searches the server for. Its search
# matches names, so a year or a genre would find little.
SUBSONIC_LOOKUPS = (
    (QT_TR_NOOP("Title"), "title"),
    (QT_TR_NOOP("Artist"), "artist"),
    (QT_TR_NOOP("Album"), "album"),
)

NO_PLAYLIST_TEXT = QT_TR_NOOP("No playlist selected")
M3U8_FILTER = QT_TR_NOOP("M3U8 playlist (*.m3u8)")
M3U_FILTER = QT_TR_NOOP("M3U playlist (*.m3u)")
SETTINGS_FILTER = QT_TR_NOOP("MusicHive settings (*.ini)")
DAYS_FILE = Path(__file__).parent / "days.json"
EMOJI_FONT_FILE = Path(__file__).parent / "assets" / "fonts" / "Twemoji.Mozilla.ttf"
# Japanese and Korean drawn to match Inter, which has neither. Without it Qt takes
# kana and hangul from one system font (heavier than Inter) and kanji from another.
# One step lighter than Inter's (Light for Regular, SemiBold for Bold): the same
# weights look heavier in Japanese and Korean. Qt takes the nearest one it has.
CJK_FONT_FILES = [
    Path(__file__).parent / "assets" / "fonts" / f"PretendardJP-{weight}.otf"
    for weight in ("Light", "SemiBold")
]
CJK_FONT = "Pretendard JP"
APP_ICON_FILE = Path(__file__).parent / "musichive_colour.svg"
WINDOWS = sys.platform == "win32"
EMOJI_FONTS = ["Twemoji Mozilla", "Segoe UI Emoji", "Noto Emoji"]  # the first with the emoji is used
NOTHING_TO_PASTE = QT_TR_NOOP("There are no songs from this library on the clipboard")


def todays_greeting() -> str:
    """ "Happy ...!" if today is listed in days.json, otherwise ""."""
    try:
        days = json.loads(DAYS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    today = datetime.date.today().strftime("%m-%d")
    names = [day["name"] for day in days if day["date"] == today]
    return tr("Happy {days}!").format(days=tr(" and ").join(names)) if names else ""


def load_ui(path: Path):
    """Load a Qt Designer .ui file and return the window it describes."""
    ui_file = QFile(str(path))
    if not ui_file.open(QIODevice.ReadOnly):
        raise RuntimeError(f"Cannot open UI file {path}: {ui_file.errorString()}")
    try:
        loader = LabelDragUiLoader()  # its views drag a short label, not the rows
        loader.registerCustomWidget(TabStrip)
        for widget_class in STATS_WIDGETS:
            loader.registerCustomWidget(widget_class)
        loader.setWorkingDirectory(QDir(str(theme.ui_dir(path.parent))))
        window = loader.load(ui_file)
    finally:
        ui_file.close()
    if window is None:
        raise RuntimeError(f"Failed to load {path}: {loader.errorString()}")
    theme.apply(window)
    return window


def asset_icon(name: str) -> QIcon:
    """An icon from the assets folder: asset_icon("play") loads assets/play.svg."""
    path = theme.asset_path(f"{name}.svg")
    icon = QIcon(str(path))
    if icon.isNull():
        print(f"MusicHive: missing or unreadable icon: {path}", file=sys.stderr)
    return icon


def small_asset_icon(name: str, scale: float) -> QIcon:
    """An icon from the assets folder, drawn smaller on a transparent square.

    For places where Qt always draws an icon at one size.
    """
    side = 64
    pixmap = QPixmap(side, side)
    pixmap.fill(Qt.GlobalColor.transparent)
    glyph = round(side * scale)
    margin = (side - glyph) // 2
    painter = QPainter(pixmap)
    asset_icon(name).paint(painter, QRect(margin, margin, glyph, glyph))
    painter.end()
    return QIcon(pixmap)


class FitColumnsToWidth(QObject):
    """Keeps a table's columns exactly as wide as the table, so it never scrolls sideways.

    Resizing the table scales every column. Dragging a column's edge makes the
    columns to its right give way or grow.
    """

    def __init__(self, view) -> None:
        super().__init__(view)
        self._view = view
        self._header = header = view.horizontalHeader()
        self._adjusting = False  # True while the widths are being changed from here
        self._fit_pending = False
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        view.viewport().installEventFilter(self)
        header.sectionResized.connect(self._on_section_resized)
        header.sectionCountChanged.connect(lambda _old, _new: self._schedule_fit())

    def eventFilter(self, watched, event) -> bool:
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self._schedule_fit()
        return False

    def _schedule_fit(self) -> None:
        # Later, so that several changes in a row (a whole new layout) fit only once.
        if not self._fit_pending:
            self._fit_pending = True
            QTimer.singleShot(0, self._fit)

    def _fit(self) -> None:
        self._fit_pending = False
        if self._view.isVisible():  # a hidden table has no real width yet
            self._scale(self._shown_sections(), self._view.viewport().width())

    def _shown_sections(self) -> list[int]:
        """The visible columns, from left to right."""
        header = self._header
        sections = (header.logicalIndex(position) for position in range(header.count()))
        return [section for section in sections if not header.isSectionHidden(section)]

    def _scale(self, sections: list[int], space: int) -> None:
        """Make these columns fill `space`, keeping their proportions."""
        header = self._header
        total = sum(header.sectionSize(section) for section in sections)
        if not sections or total <= 0 or total == space:
            return
        minimum = header.minimumSectionSize()
        widths = {
            section: max(minimum, round(header.sectionSize(section) * space / total))
            for section in sections[:-1]
        }
        widths[sections[-1]] = max(minimum, space - sum(widths.values()))
        self._adjusting = True
        for section, width in widths.items():
            header.resizeSection(section, width)
        self._adjusting = False

    def _on_section_resized(self, section: int, _old: int, new: int) -> None:
        if self._adjusting:
            return
        dragging = QApplication.mouseButtons() & Qt.MouseButton.LeftButton
        sections = self._shown_sections()
        if not dragging or not self._view.isVisible() or section not in sections:
            self._schedule_fit()
            return
        header = self._header
        position = sections.index(section)
        after = sections[position + 1 :]
        space = self._view.viewport().width() - sum(
            header.sectionSize(other) for other in sections[:position]
        )
        minimum = header.minimumSectionSize()
        width = max(minimum, min(new, space - minimum * len(after))) if after else space
        if width != new:
            self._adjusting = True
            header.resizeSection(section, width)
            self._adjusting = False
        self._scale(after, space - width)


def setup_library_table(view, model) -> None:
    """Give the library table its model, look and column widths."""
    view.setModel(model)
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    view.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
    view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    view.setAlternatingRowColors(True)
    view.setItemDelegate(RoundedRowDelegate(view))
    view.setShowGrid(False)
    view.setWordWrap(False)
    view.setTextElideMode(Qt.TextElideMode.ElideRight)
    view.verticalHeader().hide()
    view.verticalHeader().setDefaultSectionSize(26)

    header = view.horizontalHeader()
    header.setHighlightSections(False)
    header.setStretchLastSection(False)
    for index, column in enumerate(model.columns):
        view.setColumnWidth(index, column.width)

    # Click a column title to sort by it; click it again to reverse the order.
    view.setSortingEnabled(True)
    view.sortByColumn(-1, Qt.SortOrder.AscendingOrder)  # start in library order
    view.fit_columns = FitColumnsToWidth(view)


class RoundedRowDelegate(QStyledItemDelegate):
    """Tells each table cell where it is in its row, for the stylesheet's rounded row ends."""

    Position = QStyleOptionViewItem.ViewItemPosition

    def __init__(self, view) -> None:
        super().__init__(view)
        self._header = view.horizontalHeader()

    def _only_hidden(self, visual_columns) -> bool:
        header = self._header
        return all(header.isSectionHidden(header.logicalIndex(c)) for c in visual_columns)

    def initStyleOption(self, option, index) -> None:
        super().initStyleOption(option, index)
        visual = self._header.visualIndex(index.column())
        first = self._only_hidden(range(visual))
        last = self._only_hidden(range(visual + 1, self._header.count()))
        if first and last:
            option.viewItemPosition = self.Position.OnlyOne
        elif first:
            option.viewItemPosition = self.Position.Beginning
        elif last:
            option.viewItemPosition = self.Position.End
        else:
            option.viewItemPosition = self.Position.Middle


class ComboItemDelegate(QStyledItemDelegate):
    """Draws a dropdown's rows with the stylesheet's ::item rules, which Qt's own ignores.

    Qt's delegate also draws the separator lines, so that is done here too.
    """

    SEPARATOR_HEIGHT = 9

    @staticmethod
    def is_separator(index) -> bool:
        return index.data(Qt.ItemDataRole.AccessibleDescriptionRole) == "separator"

    def paint(self, painter, option, index) -> None:
        if not self.is_separator(index):
            # The text colours come from the theme: the dropdown is its own window,
            # and its palette does not reliably have the stylesheet's colours.
            option = QStyleOptionViewItem(option)
            option.palette.setColor(QPalette.ColorRole.Text, QColor(theme.colour(theme.TEXT)))
            option.palette.setColor(QPalette.ColorRole.HighlightedText, QColor(theme.on_highlight()))
            super().paint(painter, option, index)
            return
        y = option.rect.center().y()
        painter.save()
        painter.setPen(QColor(theme.colour("#433d47")))
        painter.drawLine(option.rect.left() + 8, y, option.rect.right() - 8, y)
        painter.restore()

    def sizeHint(self, option, index) -> QSize:
        if self.is_separator(index):
            return QSize(0, self.SEPARATOR_HEIGHT)
        return super().sizeHint(option, index)


TOOLTIP_DELAY_MS = 1500  # Qt's own 700 brings them up while the mouse only passes by


class AssetIconStyle(QProxyStyle):
    """Replaces the icons Qt takes from the system theme with the app's own.

    These appear on dialog buttons, in message boxes and in the search box. It also
    holds tooltips back a while, also after another one was shown, so they don't
    pop up while the mouse only passes by, and keeps the mouse wheel from changing
    a dropdown that is not open.
    """

    ICONS = {
        QStyle.StandardPixmap.SP_DialogOkButton: "check",
        QStyle.StandardPixmap.SP_DialogYesButton: "check",
        QStyle.StandardPixmap.SP_DialogApplyButton: "check",
        QStyle.StandardPixmap.SP_DialogCancelButton: "x",
        QStyle.StandardPixmap.SP_DialogNoButton: "x",
        QStyle.StandardPixmap.SP_DialogCloseButton: "x",
        QStyle.StandardPixmap.SP_DialogDiscardButton: "trash",
        QStyle.StandardPixmap.SP_DialogResetButton: "rotate-ccw",
        QStyle.StandardPixmap.SP_DialogOpenButton: "folder",
        QStyle.StandardPixmap.SP_DialogSaveButton: "save",
        QStyle.StandardPixmap.SP_DialogHelpButton: "circle-question-mark",
        QStyle.StandardPixmap.SP_MessageBoxInformation: "info",
        QStyle.StandardPixmap.SP_MessageBoxWarning: "triangle-alert",
        QStyle.StandardPixmap.SP_MessageBoxCritical: "circle-x",
        QStyle.StandardPixmap.SP_MessageBoxQuestion: "circle-question-mark",
        QStyle.StandardPixmap.SP_LineEditClearButton: "x",
    }

    def __init__(self):
        # Always Fusion: left to itself Qt picks the desktop's style, which is Breeze
        # with Fedora's PySide6 (the RPM) but Fusion with the pip one, so row heights,
        # spacing and highlights differed between the two.
        super().__init__("Fusion")

    def polish(self, target):
        if isinstance(target, QMenu) or (isinstance(target, QLabel) and target.inherits("QTipLabel")):
            # The corners outside a rounded edge must show what is behind it.
            target.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        elif isinstance(target, QComboBox):
            # Done here because Qt creates the list's window before polishing it,
            # and a window can only be made see-through before it is created.
            target.view().window().setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            if not isinstance(target.itemDelegate(), ComboItemDelegate):
                target.setItemDelegate(ComboItemDelegate(target))
            # The chosen entry's text comes from the palette, which may not have
            # the stylesheet's colour; so do the list's, in its own window.
            if not theme.is_default():
                for widget in (target, target.view()):
                    palette = widget.palette()
                    # Not the disabled colours: a disabled dropdown stays dimmed.
                    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
                        for role in (
                            QPalette.ColorRole.ButtonText,
                            QPalette.ColorRole.Text,
                            QPalette.ColorRole.WindowText,
                        ):
                            palette.setColor(group, role, QColor(theme.colour(theme.TEXT)))
                        palette.setColor(
                            group, QPalette.ColorRole.HighlightedText, QColor(theme.on_highlight())
                        )
                    widget.setPalette(palette)
        return super().polish(target)

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.StyleHint.SH_ToolTip_WakeUpDelay:
            return TOOLTIP_DELAY_MS
        if hint == QStyle.StyleHint.SH_ToolTip_FallAsleepDelay:
            return 0  # the next tooltip waits as long, not a moment as Qt would have it
        if hint == QStyle.StyleHint.SH_ComboBox_AllowWheelScrolling:
            return 0  # the wheel over a closed dropdown scrolls the page, not the choice
        return super().styleHint(hint, option, widget, returnData)

    def standardIcon(self, standardIcon, option=None, widget=None):
        name = self.ICONS.get(standardIcon)
        if name is None:
            return super().standardIcon(standardIcon, option, widget)
        return QIcon(str(theme.asset_path(f"{name}.svg")))


class JumpToClickStyle(AssetIconStyle):
    """Makes a left click on a slider's groove jump straight to that position."""

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.StyleHint.SH_Slider_AbsoluteSetButtons:
            return Qt.MouseButton.LeftButton.value
        return super().styleHint(hint, option, widget, returnData)


class CenteredTabIconStyle(AssetIconStyle):
    """Centres the icon of a tab with no text, where Qt would keep it at the left.

    The selected tab, the pill, is drawn by the stylesheet instead (its padding
    in player.ui puts the icon in the pill's round left end); see LoweredIconEngine.
    """

    def drawControl(self, element, option, painter, widget=None):
        if (
            element != QStyle.ControlElement.CE_TabBarTabLabel
            or option.text
            or option.icon.isNull()
        ):
            super().drawControl(element, option, painter, widget)
            return
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        area = option.rect
        if not selected:  # styles draw inactive tabs slightly lower
            shift = self.pixelMetric(QStyle.PixelMetric.PM_TabBarTabShiftVertical, option, widget)
            area = area.adjusted(0, shift, 0, 0)
        icon_rect = QRect(0, 0, option.iconSize.width(), option.iconSize.height())
        icon_rect.moveCenter(area.center())
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)
        option.icon.paint(
            painter,
            icon_rect,
            Qt.AlignmentFlag.AlignCenter,
            QIcon.Mode.Normal if enabled else QIcon.Mode.Disabled,
            QIcon.State.On if selected else QIcon.State.Off,
        )


class LoweredIconEngine(QIconEngine):
    """An icon whose "on" look (a selected tab's) is drawn `drop` pixels lower.

    Qt puts a selected tab's icon a pixel above the middle of the pill, since it
    rounds the middle up, and the stylesheet's drawing of that tab cannot be
    changed from a style. Moving the picture inside the icon puts it back.
    """

    def __init__(self, icon: QIcon, drop: int) -> None:
        super().__init__()
        self._icon = icon
        self._drop = drop

    def _offset(self, state) -> int:
        return self._drop if state == QIcon.State.On else 0

    def paint(self, painter, rect, mode, state) -> None:
        self._icon.paint(
            painter, rect.translated(0, self._offset(state)), Qt.AlignmentFlag.AlignCenter, mode, state
        )

    def actualSize(self, size, mode, state):
        return self._icon.actualSize(size, mode, state)

    def pixmap(self, size, mode, state):
        return self.scaledPixmap(size, mode, state, 1.0)

    def scaledPixmap(self, size, mode, state, scale):
        source = self._icon.pixmap(size, scale, mode, state)
        offset = self._offset(state)
        if offset == 0 or source.isNull():
            return source
        moved = QPixmap(source.size())
        moved.setDevicePixelRatio(source.devicePixelRatio())
        moved.fill(Qt.GlobalColor.transparent)
        painter = QPainter(moved)
        painter.drawPixmap(0, offset, source)
        painter.end()
        return moved

    def clone(self):
        return LoweredIconEngine(self._icon, self._drop)


class DragSelectFilter(QObject):
    """Lets dragging across a song list select songs.

    A drag that starts on a selected song still moves the selection, as before.
    A drag that starts anywhere else selects the rows it passes over.
    """

    def __init__(self, view: QAbstractItemView) -> None:
        super().__init__(view)
        self._view = view
        view.viewport().installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            view = self._view
            index = view.indexAt(event.position().toPoint())
            view.setDragEnabled(index.isValid() and view.selectionModel().isSelected(index))
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            self._view.setDragEnabled(True)
        return False


class VolumeWheelFilter(QObject):
    """Changes the volume when the mouse wheel is used on a watched widget.

    One notch is 1%, or 10% with Shift held. The new value is shown next to
    the cursor until the mouse moves.
    """

    def __init__(self, slider: QSlider) -> None:
        super().__init__(slider)
        self._slider = slider
        self._leftover = 0  # touchpads report fractions of a notch

    def eventFilter(self, watched, event) -> bool:
        if event.type() != QEvent.Type.Wheel:
            return False

        angle = event.angleDelta()
        self._leftover += angle.y() or angle.x()
        notches = int(self._leftover / WHEEL_NOTCH)
        self._leftover -= notches * WHEEL_NOTCH

        shift = event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        step = VOLUME_WHEEL_SHIFT_STEP if shift else VOLUME_WHEEL_STEP
        self._slider.setValue(self._slider.value() + notches * step)

        # Qt has already closed any open tooltip because of this wheel event,
        # so it is always shown again. It closes once the mouse leaves `area`.
        pos = event.position().toPoint()
        drift = VOLUME_TOOLTIP_DRIFT
        area = QRect(pos, pos).adjusted(-drift, -drift, drift, drift)
        QToolTip.showText(
            event.globalPosition().toPoint(),
            f"{self._slider.value()}%",
            watched,
            area,
            VOLUME_TOOLTIP_MS,
        )
        event.accept()
        return True


@dataclass
class GroupPage:
    """The Artists or Albums tab: its filter bar picks what its table shows."""

    source: str  # "artist" or "album"
    tracks: PlaylistTrackModel
    proxy: SortedTrackModel
    view: QAbstractItemView
    header_key: str  # the setting that holds the table's column layout
    filter_bar: FilterBar
    kind: str = ""  # the tag its filter bar is showing
    current: TrackGroup | None = None  # the filter entry on screen


class MusicHive:
    """Connects the widgets from player.ui to the application logic."""

    def __init__(self) -> None:
        self.window = load_ui(UI_FILE)
        self.player = AudioPlayer()
        self.settings = QSettings("MusicHive", "MusicHive")
        w = self.window
        # Long names are cut off with "…" rather than widening the window.
        self.header_labels: dict[str, ElidedLabel] = {}
        for name in (
            "playlistsTabPlaylistName",
            "playlistsTabStats",
            "artistsTabArtistName",
            "artistsTabStats",
            "albumsTabAlbumName",
            "albumsTabArtist",
            "albumsTabYear",
            "albumsTabStats",
        ):
            label = getattr(w, name)
            self.header_labels[name] = ElidedLabel(
                label,
                max_lines=1,
                hide_when_empty=False,
                as_wide_as_text=name.endswith("Name"),  # the play button comes right after it
            )
            self.header_labels[name].set_text(label.text())
        # No wider than its text, so the stars come right after it; in player.ui
        # trackTitleBalance, on its other side, is as wide as the stars and the
        # gap before them, so the title itself stays centred.
        self.track_title = ElidedLabel(
            w.currentTrackLabel, max_lines=1, hide_when_empty=False, as_wide_as_text=True
        )
        self.track_title.set_text(w.currentTrackLabel.text())
        # Its place on Wayland, where restoreGeometry() only brings back the size.
        self.window_place = WindowPlace(w, self.settings)

        # Libraries
        self.libraries: list[LibraryInfo] = []
        self.current_library: LibraryInfo | None = None  # chosen in the drop-down
        self.loaded_library: LibraryInfo | None = None  # whose tracks are shown
        self.tracks: list[Path] = []  # indexed by library row
        self.current_index = -1  # library row of the playing track, or -1 if none
        # Podcast mode: an episode plays instead of the music, which waits.
        self.episode_id: int | None = None  # the episode playing (or last played), if any
        self.music_row_before = -1  # the song put aside for it, and where it was
        self.music_position_before = 0
        self._episode_saved_at = 0.0  # when its position was last written down
        self._session_saved_at = 0.0  # when the session was last written down
        # Radio mode: a station plays instead of the music.
        self.station_id: int | None = None
        self.radio_stream: RadioStream | None = None  # None while a station is played directly
        self.radio_title = ""  # "Artist - Title" as heard now
        self._radio_song_position = 0  # the player's position when that title was first heard
        self._radio_song_started_at = 0  # and the time, for scrobbling
        # Subsonic mode: a song plays from the server instead of the library's music.
        self.server_song: SubsonicSong | None = None
        self.sleep_at_end = False  # the sleep timer waits for the song or episode to end

        # Which track plays next (play order, queue, shuffle, repeat)
        self.play_order = PlayOrder()

        # Playback
        self.playback_state = "stopped"  # "playing", "paused" or "stopped"
        self.restoring_session = False  # True while the last session's song is put back
        self.position_ms = 0  # last reported playback position

        #Discord
        self.duration_ms = 0  # length of the loaded track, as the player reports it
        self.discord_active = False  # True once playback has started this session

        #LastFm
        self.listening = ListenTracker()  # measures how long the current track is heard
        self.listen_entry: dict | None = None  # what the current play is, captured when it began

        # Play counts and Last.fm scrobbling
        self.lastfm = LastFmClient(
            LASTFM_API_KEY,
            LASTFM_API_SECRET,
            self.settings,
            library_db.data_dir() / "lastfm-queue.json",
            w,
        )
        self.lastfm.status_message.connect(self.show_status)
        self.lastfm.log_imported.connect(self.on_player_log_imported)
        self.listenbrainz = ListenBrainzClient(
            str(_SECRETS.get("listenbrainz_token", "")),
            self.settings,
            library_db.data_dir() / "listenbrainz-queue.json",
            w,
        )
        self.listenbrainz.status_message.connect(self.show_status)
        w.actionListenBrainz.setChecked(self.listenbrainz.enabled)
        w.actionListenBrainz.toggled.connect(self.listenbrainz.set_enabled)
        self._scrobbling_dialog: ScrobblingDialog | None = None
        self._history_dialog: PlayHistoryDialog | None = None  # made when first opened
        w.actionScrobbling.triggered.connect(self.show_scrobbling_dialog)

        # Saving the session and play counts happens on a thread of its own, so a
        # library scan holding the database never makes the window wait.
        self.db_writes = BackgroundWrites(w)
        self.listen_timer = QTimer(w)  # checks once a second whether a play now counts
        self.listen_timer.setInterval(1000)
        self.listen_timer.timeout.connect(self.check_listening)
        self.listen_timer.start()
        self.now_playing_timer = QTimer(w)
        self.now_playing_timer.setSingleShot(True)
        self.now_playing_timer.timeout.connect(self.send_now_playing)

        # Background scanning (one scan at a time)
        self.scan_pool = QThreadPool(self.window)
        self.scan_pool.setMaxThreadCount(1)
        self.scan_signals = ScanSignals(self.window)
        self.scan_task: ScanTask | None = None
        self.scan_library: LibraryInfo | None = None

        # Watching the library folder: changed folders are looked at again on their own.
        self.library_watcher = LibraryWatcher(self.window)
        self.library_watcher.folders_changed.connect(self.on_library_folders_changed)
        self.watched_changes: set[Path] = set()  # folders still to look at
        self.folder_scan: FolderScanTask | None = None
        self.folder_scan_signals = ChangesSignals(self.window)
        self.folder_scan_signals.found.connect(self.on_folder_changes)
        self.organising = False  # Organise Files is moving files


        # Discord Rich Presence (off until the user turns it on in the menu)
        # Lets desktop widgets show and control the player
        self.mpris = MprisService(w)
        self.mpris_art_url = ""
        self.mpris.raise_requested.connect(self.raise_window)
        self.mpris.quit_requested.connect(self.quit_app)
        self.mpris.next_requested.connect(self.play_next)
        self.mpris.previous_requested.connect(self.play_previous)
        self.mpris.play_requested.connect(self.on_mpris_play)
        self.mpris.pause_requested.connect(self.on_mpris_pause)
        self.mpris.play_pause_requested.connect(self.on_play_pause)
        self.mpris.stop_requested.connect(self.player.stop)
        self.mpris.seek_requested.connect(self.on_mpris_seek)
        self.mpris.shuffle_requested.connect(w.shuffleButton.setChecked)
        self.mpris.loop_requested.connect(self.on_mpris_loop)
        self.mpris.volume_requested.connect(self.on_mpris_volume)
        # Windows: the keyboard's media keys, wherever the focus is (Linux has MPRIS).
        self.media_keys = MediaKeys(w)
        self.media_keys.pressed.connect(self.on_media_key)
        self.media_keys.taken_elsewhere.connect(
            lambda keys: self.show_status(tr(
                "Another program uses these media keys: {keys}. MusicHive gets them "
                "only while it is in front."
            ).format(keys=", ".join(keys)))
        )
        if self.media_keys.available() and self.settings.value(MEDIA_KEYS_KEY, True, type=bool):
            self.media_keys.start(int(w.winId()))

        self.discord = DiscordPresence(DISCORD_CLIENT_ID, self.build_discord_activity, w)
        self.discord.status_message.connect(self.show_status)
        self.discord_covers = DiscordCovers(self.settings, w)
        self.discord_covers.uploaded.connect(self.on_discord_cover_uploaded)
        discord_on =bool(DISCORD_CLIENT_ID) and self.settings.value(
            "discordPresence", False, type=bool
        )
        w.actionDiscordPresence.setCheckable(True)
        w.actionDiscordPresence.setChecked(discord_on)
        if not DISCORD_CLIENT_ID:
            w.actionDiscordPresence.setEnabled(False)
            w.actionDiscordPresence.setToolTip(tr("Set DISCORD_CLIENT_ID in main.py first"))
        self.discord.set_enabled(discord_on)
        w.actionDiscordPresence.toggled.connect(self.on_discord_toggled)

        # Icons used from code. (The rest are set in Qt Designer.)
        self.icon_play = asset_icon("play")
        self.icon_pause = asset_icon("pause")
        self.repeat_icons = {
            "off": asset_icon("repeat-off"),
            "all": asset_icon("repeat"),
            "one": asset_icon("repeat-1"),
        }
        self.shuffle_icons = {
            False: asset_icon("shuffle_off"),
            True: asset_icon("shuffle"),
        }
        self.menu_icons = {key: asset_icon(name) for key, name in MENU_ICONS.items()}

        self.volume_icons = {
            "muted": asset_icon("volume-off"),
            "silent": asset_icon("volume"),
            "low": asset_icon("volume-1"),
            "high": asset_icon("volume-2"),
        }

        self.mini_player = MiniPlayer(load_ui(MINI_PLAYER_UI_FILE), w.styleSheet(), self.settings)

        # Left-click on a slider bar jumps to that position (instead of nudging).
        self._slider_style = JumpToClickStyle()
        w.progressSlider.setStyle(self._slider_style)
        w.volumeSlider.setStyle(self._slider_style)
        self.mini_player.slider.setStyle(self._slider_style)
        # Just for fun: Nyan Cat as the seek bar's handle, in the window and the mini player.
        self.nyan_bars = [NyanBar(w.progressSlider), NyanBar(self.mini_player.slider)]
        w.actionNyanCat.setChecked(self.settings.value(NYAN_CAT_KEY, False, type=bool))
        self.nyan_song = False  # a song named after Nyan Cat is playing
        w.actionNyanCat.toggled.connect(self.set_nyan_cat)
        self.show_nyan_cat()

        # Library table: the model holds the tracks (row n is library row n),
        # and the sorted model on top decides the order they are shown in.
        self.library_model = TrackListModel(w)
        self.library_model.set_columns(columns_from_keys(self.load_json_setting("tableColumns")))
        self.library_proxy = SortedTrackModel(w)
        self.library_proxy.setSourceModel(self.library_model)
        setup_library_table(w.libraryList, self.library_proxy)
        self.restore_table_layout()
        w.libraryList.doubleClicked.connect(self.play_item)
        # Early: the Upcoming list and the player tell the party what changed.
        self.setup_party()

        # Upcoming tracks: the playing track first, then the tracks that will
        # follow it in play order. It reads its data from the library model.
        self.queue_model = QueueModel(self.library_model, w)
        setup_track_view(w.upcomingList, self.queue_model)
        # Songs dragged from the other lists can be dropped between its rows,
        # and songs dragged within it are moved.
        w.upcomingList.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        w.upcomingList.setDragDropOverwriteMode(False)
        w.upcomingList.setDropIndicatorShown(True)
        w.upcomingList.doubleClicked.connect(self.play_upcoming_item)
        # Delete removes the selected songs (never the playing one) from the list.
        # The action only works while the list has focus (shortcutContext in player.ui).
        w.upcomingList.addAction(w.actionRemoveFromUpcoming)
        w.actionRemoveFromUpcoming.triggered.connect(
            lambda _checked=False: self.remove_from_upcoming(
                [o for o in self.selected_upcoming_offsets() if o > 0]
            )
        )
        w.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, w.upcomingDock)
        self.setup_dock_toggles()

        # Right-click menus and drag-selecting on the song lists
        self._drag_select_filters = []
        for view, source in (
            (w.libraryList, "library"),
            (w.upcomingList, "upcoming"),
            (w.playlistSongList, "playlist"),
            (w.artistSongList, "artist"),
            (w.albumSongList, "album"),
            (w.historyList, HISTORY_SOURCE),
        ):
            self._drag_select_filters.append(DragSelectFilter(view))
            view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            view.customContextMenuRequested.connect(
                lambda pos, v=view, s=source: self.show_track_menu(v, pos, s)
            )

        # Playlists: saved in the library's data folder, one file per playlist
        self.playlist_store: PlaylistStore | None = None
        self.current_playlist: str | None = None  # the one on screen
        # While a playlist that its settings sort is shown, its table's own sort
        # (column key, order) waits here, to come back for the other playlists.
        self.playlist_table_sort: tuple[str | None, Qt.SortOrder] | None = None
        self.play_source: str | None = None  # the one being played (None = the library)
        self.source_group: str | None = None  # or the tab being played ("artist", "album")
        self.playlist_placeholder = asset_icon("list-music")  # for playlists without an icon
        self.auto_playlist_placeholder = asset_icon("list-sparkle")  # the same, for auto-playlists
        self.auto_playlist_cache: dict[str, list[int]] = {}  # rules as text -> library rows
        # What each random limit was drawn with, so that excluding a song only replaces it.
        self.auto_playlist_seeds: dict[str, int] = {}  # rules as text -> seed

        # The side list: Playlists and Computer, which open and close when clicked.
        self.side_model = SideListModel(
            asset_icon("chevron-right"),
            asset_icon("chevron-down"),
            asset_icon("list-music"),
            asset_icon("list-sparkle"),
            asset_icon("folder"),
            asset_icon("external_device"),
            w,
        )
        w.sideList.setItemDelegate(SideListDelegate(w.sideList))
        self.side_expanded: set[str] = set(self.load_json_setting("sideListExpanded"))
        self.pinned_folders: list[str] = self.load_json_setting("pinnedFolders")
        # Podcasts and stations pinned to the sidebar, as "podcast:12" or "station:5".
        self.pinned_media: list[str] = self.load_json_setting("pinnedMedia")
        saved_order = self.load_json_setting("sideSectionOrder")
        if saved_order:
            self.side_model.section_order = saved_order
        w.sideList.setModel(self.side_model)
        # Several playlists can be selected (Ctrl/Shift), to delete or move them
        # together; the one clicked last is the one shown.
        w.sideList.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.playlist_selection = w.sideList.selectionModel()
        self.playlist_selection.currentChanged.connect(self.on_playlist_selected)
        w.sideList.clicked.connect(self.on_side_list_clicked)
        w.sideList.doubleClicked.connect(self.on_side_list_double_clicked)
        w.sideList.expanded.connect(lambda index: self.on_side_list_toggled(index, True))
        w.sideList.collapsed.connect(lambda index: self.on_side_list_toggled(index, False))
        w.sideList.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        w.sideList.customContextMenuRequested.connect(self.show_side_menu)
        # Dropping on a row always means "on this row", never "insert between": songs
        # are added to the playlist, and a section or pinned row takes the row's place.
        w.sideList.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        w.sideList.setDefaultDropAction(Qt.DropAction.MoveAction)
        w.sideList.setDragDropOverwriteMode(True)
        self.section_dragger = SectionDragger(w.sideList)  # sections cannot be selected

        self.playlist_tracks = PlaylistTrackModel(self.library_model, w)
        self.playlist_proxy = PlaylistSortedModel(w)
        self.playlist_proxy.setSourceModel(self.playlist_tracks)
        setup_library_table(w.playlistSongList, self.playlist_proxy)
        self.restore_table_layout(w.playlistSongList, "playlistHeaderState")
        w.playlistSongList.doubleClicked.connect(self.play_playlist_item)
        w.playlistSongList.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        w.playlistSongList.setDragDropOverwriteMode(False)

        # Next to each song table: pick a tag, then one of its values, to show
        # only those songs. Each playlist remembers its own choice, and so does each tab.
        self.playlist_filter = self.make_filter_bar(
            w.thisComboBox, w.thisList, w.playlistFilterButton, "playlistFilterVisible"
        )
        self.playlist_filter.chosen.connect(self.save_playlist_filter)
        self.song_filter = self.make_filter_bar(
            w.songFilterCombo, w.songFilterList, w.songFilterButton, "songFilterVisible"
        )
        self.song_filter.chosen.connect(self.on_song_filter_chosen)

        # The search bar of the Songs tab, which waits for a pause in the typing
        self.song_search_index: list[str] | None = None  # one text per library row
        # The Localised tab's tags of every song, and artists' other names: read when
        # first needed, forgotten when the library or its tags change.
        self._latin_tags: dict[str, dict[str, str]] | None = None
        self._latin_artists: dict[str, str] | None = None
        self._artist_ids: dict[str, str] = {}  # by name, for names of a single artist
        self._latin_pairs: list[tuple[str, str, str, str]] | None = None
        self.song_search_timer = QTimer(w)
        self.song_search_timer.setSingleShot(True)
        self.song_search_timer.setInterval(SONG_SEARCH_DELAY_MS)
        self.song_search_timer.timeout.connect(self.run_tab_search)
        w.lineEdit.textChanged.connect(self.on_tab_search_typed)
        w.lineEdit.returnPressed.connect(self.run_tab_search)
        clear_action = w.lineEdit.findChild(QAction, "_q_qlineeditclearaction")  # Qt's own
        if clear_action is not None:
            clear_action.setIcon(small_asset_icon("x", SEARCH_CLEAR_ICON_SCALE))
        w.pushButton.clicked.connect(lambda _checked=False: self.run_tab_search())

        # The Artists and Albums tabs: the filter bar picks an artist or album.
        self.artist_info = ArtistInfoService(LASTFM_API_KEY, library_db.data_dir() / "artists", w)
        self.artist_info.other_name = self.other_artist_name  # its name written another way
        self.artist_info.artist_id = self.artist_mbid
        self.artist_info.albums_of = self.albums_by
        self.artist_info.artist_updated.connect(self.on_artist_updated)
        # The boxes behind those headers, coloured from their pictures.
        self.playlist_header = HeaderBox(w.playlistHeaderBox, w.playlistsTabIcon)
        self.playlist_colour: QColor | None = None  # chosen for the playlist shown; None: automatic
        self.artist_header = HeaderBox(w.artistHeaderBox, w.artistsTabIcon)
        self.album_header = HeaderBox(w.albumHeaderBox, w.albumsTabIcon)
        self.artist_description = ElidedLabel(
            w.artistsTabDescription, max_lines=4, fit_beside=w.artistsTabIcon
        )
        self.group_pages = {
            "artist": self.make_group_page(
                "artist",
                w.artistSongList,
                "artistHeaderState",
                self.make_filter_bar(
                    w.artistFilterCombo, w.artistFilterList, w.artistFilterButton, "artistFilterVisible"
                ),
            ),
            "album": self.make_group_page(
                "album",
                w.albumSongList,
                "albumHeaderState",
                self.make_filter_bar(
                    w.albumFilterCombo, w.albumFilterList, w.albumFilterButton, "albumFilterVisible"
                ),
            ),
        }
        # The History tab: songs in the order they were last played
        self.history_tracks = HistoryTrackModel(self.library_model, w)
        self.history_proxy = SortedTrackModel(w)
        self.history_proxy.setSourceModel(self.history_tracks)
        setup_library_table(w.historyList, self.history_proxy)
        self.restore_table_layout(w.historyList, "historyHeaderState")
        w.historyList.doubleClicked.connect(self.play_history_item)

        # Songs added or taken out one batch at a time (imports, the folder watcher)
        # set this, so the tabs are rebuilt once after the burst rather than each time.
        self.library_change_burst = False
        self.library_model.modelReset.connect(self.on_library_model_reset)

        for button in (
            w.songColumnsButton,
            w.playlistColumnsButton,
            w.artistColumnsButton,
            w.albumColumnsButton,
        ):
            button.clicked.connect(lambda _checked=False: self.edit_table_columns())

        # Queued, so the views finish handling the drop before their models change.
        queued = Qt.ConnectionType.QueuedConnection
        self.side_model.songs_dropped.connect(self.add_to_playlist, queued)
        self.playlist_proxy.songs_added.connect(self.add_to_shown_playlist, queued)
        self.playlist_proxy.songs_rearranged.connect(self.rearrange_playlist, queued)
        self.queue_model.songs_dropped.connect(self.drop_into_upcoming, queued)
        self.queue_model.songs_moved.connect(self.move_in_upcoming, queued)
        self.side_model.drop_refused.connect(self.show_status)
        # Queued: the list is built again, which must not happen during the drop.
        self.side_model.section_moved.connect(self.on_side_section_moved, queued)
        self.playlist_proxy.drop_refused.connect(self.show_status)

        self._tab_style = CenteredTabIconStyle()
        w.tabStrip.setStyle(self._tab_style)

        w.actionSelectAll.triggered.connect(lambda _checked=False: self.select_all_in_table())
        w.playlistLockButton.clicked.connect(self.on_playlist_lock_clicked)
        w.playlistPlayButton.clicked.connect(lambda _checked=False: self.play_shown_playlist())
        for button, source in ((w.artistPlayButton, "artist"), (w.albumPlayButton, "album")):
            button.clicked.connect(
                lambda _checked=False, s=source: self.play_group_page(self.group_pages[s])
            )
        w.playlistEditButton.setToolTip(tr("Edit this playlist's title, image and description"))
        w.playlistEditButton.clicked.connect(lambda _checked=False: self.edit_playlist())
        self.playlist_description = ElidedLabel(
            w.playlistsTabDescription, fit_beside=w.playlistsTabIcon
        )
        self.tab_icon_animation: IconAnimation | None = None

        # Track info panel (filled whenever a track starts playing)
        self.cover_view = SquareCover(w.trackInfoCoverImg, asset_icon("eighth-notes"))
        # The playing track's cover as stored in the file. Everything on screen uses a
        # copy shrunk for the screen; only the cover window decodes it at full size.
        self.full_cover_data: bytes | None = None
        self.track_audio_format = ""  # for example "FLAC 44.1 kHz @ 906k Stereo"
        self.cover_window = None  # created the first time a cover is opened
        self._cover_click = ClickFilter(w.trackInfoCoverImg)
        self._cover_click.clicked.connect(self.show_full_cover)
        self.visualizer = Visualizer(w.nowPlayingVisualizer)
        self.player.audio_buffer_ready.connect(self.visualizer.add_buffer)
        self.lyrics_view = LyricsView(w.nowPlayingLyrics)
        self.lyrics_view.set_style(load_lyrics_settings(self.settings))
        # What a TV shows while casting with pictures: its own visualiser and lyrics.
        self.cast_screen = CastScreen(load_ui(CAST_SCREEN_UI_FILE), w.styleSheet())
        self.player.audio_buffer_ready.connect(self.cast_screen.visualizer.add_buffer)
        self.cast_screen.lyrics.set_style(load_lyrics_settings(self.settings))
        # What a browser page cast to is told about the look and the lyrics.
        self.current_lyrics: str | None = None  # the song's, as stored; None: not a song
        self.current_lyrics_style = load_lyrics_settings(self.settings)
        self.current_visualiser_style = VisualiserSettings()
        self.current_cover_colours = None
        w.nowPlayingLyrics.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        w.nowPlayingLyrics.customContextMenuRequested.connect(self.show_lyrics_menu)
        for widget in (
            w.trackInfoTitle,
            w.trackInfoArtistAlbumArtist,
            w.trackInfoAlbumYear,
            w.trackInfoFile,
            w.trackInfoCoverImg,
        ):
            widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            widget.customContextMenuRequested.connect(
                lambda pos, widget=widget: self.show_playing_track_menu(widget, pos)
            )
        self.rating_stars = StarRating(
            w.trackRatingStars, asset_icon("star"), asset_icon("star_full"), side=12
        )
        self.rating_stars.rated.connect(self.on_track_rated)
        self.online_search = OnlineSearch(ONLINE_KEYS, w)
        self.online_search.auto_tag_progress.connect(self.on_auto_tag_progress)
        self.online_search.auto_tag_finished.connect(self.on_auto_tag_finished)
        self.auto_tag_library: LibraryInfo | None = None  # set while auto-tagging runs
        self.auto_tag_current: dict[Path, str] | None = None  # genres to add to; None: replace
        self.auto_tag_text = w.actionAutoTag.text()
        self.tags_saved_note = ""  # added to the next "saved" message
        # The lyrics to look up once the other tags are done: (songs, LyricsOptions).
        self.auto_tag_lyrics: tuple[list, object] | None = None
        w.actionAutoTag.triggered.connect(lambda _checked=False: self.on_auto_tag_clicked())
        self.online_search.auto_lyrics_progress.connect(self.on_auto_lyrics_progress)
        self.online_search.auto_lyrics_finished.connect(self.on_auto_lyrics_finished)
        self.online_search.auto_lyrics_checking.connect(
            lambda done, total: self.show_status(
                tr("Checking which songs need lyrics: {done} of {total}…").format(
                    done=done,
                    total=total,
                )
            )
        )
        self.online_search.auto_lyrics_waiting.connect(
            lambda seconds: self.show_status(
                tr("LRCLIB asks to slow down: waiting {seconds} seconds, then carrying on…").format(
                    seconds=seconds,
                )
            )
        )
        self.auto_lyrics_library: LibraryInfo | None = None  # set while lyrics are looked up
        self.auto_lyrics_save_to = SAVE_TO_LRC
        self.organise_error = ""  # why the library could not follow the moved files
        w.actionOrganiseFiles.triggered.connect(lambda _checked=False: self.on_organise_clicked())
        self.level_tool: LevelVolumeTool | None = None  # made when first opened
        w.actionLevelVolume.triggered.connect(lambda _checked=False: self.show_level_volume())
        self.convert_tool: ConvertFilesTool | None = None  # made when first opened
        w.actionConvertFiles.triggered.connect(lambda _checked=False: self.show_convert_files())
        self.check_covers_tool: CheckCoversTool | None = None  # made when first opened
        w.actionCheckCovers.triggered.connect(lambda _checked=False: self.show_check_covers())
        self.check_tags_tool: CheckTagsTool | None = None  # made when first opened
        w.actionCheckTags.triggered.connect(lambda _checked=False: self.show_check_tags())
        self.duplicates_tool: FindDuplicatesTool | None = None  # made when first opened
        w.actionFindDuplicates.triggered.connect(lambda _checked=False: self.show_find_duplicates())
        self.tag_history_window: TagHistoryWindow | None = None  # made when first opened
        w.actionTagHistory.triggered.connect(lambda _checked=False: self.show_tag_history())
        self.tag_writer = TagWriter(w)
        self.tag_writer.rating_failed.connect(self.on_rating_write_failed)
        self.tag_writer.tags_saved.connect(self.on_tags_saved)
        for label in (
            w.trackInfoTitle,
            w.trackInfoArtistAlbumArtist,
            w.trackInfoAlbumYear,
            w.trackInfoFile,
        ):
            label.setWordWrap(True)
        for label in (w.trackInfoTitle, w.trackInfoArtistAlbumArtist, w.trackInfoAlbumYear):
            label.linkActivated.connect(self.on_track_info_link)

        self.settings_window = None  # created the first time it is opened
        self.restart_requested = False  # start again after quitting (a new look)
        self.restart_into: Path | None = None  # ...from this program: an updated AppImage
        self.package_install = None  # a Linux package being installed by an update
        self.language_at_start = i18n.saved(self.settings)  # a change needs a restart

        # Shuffle and repeat buttons (settings are remembered between sessions)
        w.shuffleButton.setCheckable(True)
        w.repeatButton.setCheckable(True)

        shuffle_on = self.settings.value("shuffle", False, type=bool)
        w.shuffleButton.setChecked(shuffle_on)
        w.shuffleButton.setIcon(self.shuffle_icons[shuffle_on])
        self.play_order.group_of = self.shuffle_group
        self.player.album_gain_of = self.album_gain_of
        self.album_gains: dict[tuple, tuple[float, float | None] | None] = {}  # (database, album_key)
        self.play_order.smart_shuffle = self.settings.value("smartShuffle", False, type=bool)
        self.play_order.set_shuffle(shuffle_on)
        w.shuffleButton.toggled.connect(self.on_shuffle_toggled)

        self.play_order.set_repeat(self.settings.value("repeat", "off", type=str))
        self.update_repeat_button()
        w.repeatButton.clicked.connect(self.cycle_repeat)

        # Library selector and buttons
        w.libraryCombo.setPlaceholderText(tr("No library yet"))
        w.libraryCombo.activated.connect(self.on_library_chosen)
        w.addLibraryButton.clicked.connect(self.add_library)
        w.rescanButton.clicked.connect(self.rescan)

        # Menu actions (created in Qt Designer)
        w.actionAddLibrary.triggered.connect(self.add_library)
        w.actionRescanLibrary.triggered.connect(self.rescan)
        w.actionRemoveLibrary.triggered.connect(self.remove_library)
        w.actionImportPlaylist.triggered.connect(self.import_playlist)
        # Importing songs: File menu, or files and folders dropped on the window.
        w.actionImportSongs.triggered.connect(lambda _checked=False: self.choose_songs_to_import())
        w.actionImportFolder.triggered.connect(lambda _checked=False: self.choose_folder_to_import())
        w.actionImportPlayHistory.triggered.connect(lambda _checked=False: self.show_play_history_import())
        w.actionRelinkFiles.triggered.connect(lambda _checked=False: self.show_link_plays())
        self._fix_listens_dialog: FixListensDialog | None = None  # made when first opened
        w.actionFixListens.triggered.connect(lambda _checked=False: self.show_fix_listens())
        w.setAcceptDrops(True)
        self.file_drop_filter = FileDropFilter(w, w)
        self.file_drop_filter.dropped.connect(self.import_paths)
        QApplication.instance().installEventFilter(self.file_drop_filter)
        self.import_signals = ImportSignals(w)
        self.import_signals.progress.connect(
            lambda done, total: self.show_status(
                tr("Importing songs: {done} of {total}…").format(done=done, total=total)
            )
        )
        self.import_signals.finished.connect(self.on_import_finished)
        self.import_task: ImportTask | None = None
        self.library_refresh_timer = QTimer(w)  # see schedule_library_refresh
        self.library_refresh_timer.setSingleShot(True)
        self.library_refresh_timer.setInterval(LIBRARY_REFRESH_DELAY_MS)
        self.library_refresh_timer.timeout.connect(self.run_library_refresh)
        w.actionExportPlaylist.triggered.connect(lambda: self.export_playlist())
        w.actionQuit.triggered.connect(lambda _checked=False: self.quit_app())
        # Like the window's own close button: to the tray when that is on.
        w.actionCloseWindow.triggered.connect(lambda _checked=False: w.close())
        w.actionSettings.triggered.connect(lambda _checked=False: self.show_settings())
        self.setup_tray()
        w.actionPlayPause.triggered.connect(self.on_play_pause)
        w.actionPrevious.triggered.connect(self.play_previous)
        w.actionNext.triggered.connect(self.play_next)
        w.actionAbout.triggered.connect(self.show_about)
        self.updates = UpdateChecker(self.settings, w)
        self.updates.found.connect(self.on_update_found)
        self.updates.up_to_date.connect(self.on_up_to_date)
        self.updates.failed.connect(self.on_update_failed)
        w.actionCheckForUpdates.triggered.connect(lambda _checked=False: self.updates.check())
        QTimer.singleShot(STARTUP_DELAY_MS, self.updates.check_if_due)
        remove_old_downloads()  # the installer of the update that started this version

        # Transport buttons
        w.playButton.clicked.connect(self.on_play_pause)
        w.previousButton.clicked.connect(self.play_previous)
        w.nextButton.clicked.connect(self.play_next)

        # Seek slider (user interaction)
        w.progressSlider.sliderMoved.connect(self.on_slider_moved)
        w.progressSlider.sliderReleased.connect(self.on_slider_released)
        w.progressSlider.actionTriggered.connect(self.on_slider_action)

        # Volume slider and mute button (the volume is remembered between sessions)
        w.muteButton.setCheckable(True)
        saved_volume = self.settings.value("volume", w.volumeSlider.value(), type=int)
        w.volumeSlider.setValue(saved_volume)
        self.player.set_volume(w.volumeSlider.value())
        self.player.set_equalizer(load_equaliser(self.settings))
        # The presets of the playing song or playlist in use; empty means the
        # equaliser and visualiser are as the user set them.
        self.active_presets = SoundPresets()
        self.player.set_sound_settings(load_sound_settings(self.settings))
        self.equaliser_window: EqualiserWindow | None = None  # made when first opened
        w.equalizerButton.clicked.connect(lambda _checked=False: self.show_equaliser())
        self.setup_menu_actions()
        self.update_volume_ui()
        w.volumeSlider.valueChanged.connect(self.on_volume_changed)
        w.muteButton.toggled.connect(self.on_mute_toggled)
        self._volume_wheel = VolumeWheelFilter(w.volumeSlider)
        w.volumeSlider.installEventFilter(self._volume_wheel)
        w.muteButton.installEventFilter(self._volume_wheel)
        self.setup_mini_player()
        # After every action exists: the user's own shortcuts replace player.ui's.
        self.shortcuts = Shortcuts(w, self.settings)
        self.setup_podcasts()
        self.setup_radio()
        self.setup_subsonic()
        self.setup_suggestions()
        self.stats_tab = StatsTab(
            self.window, self.library_model, self.settings, self.rows_by_relative_path,
            self.artist_info.thumbnail, self.window,
        )
        self.stats_tab.play_rows.connect(self.play_rows)
        self.stats_tab.link_requested.connect(self.show_link_plays)
        self._year_review: YearReviewDialog | None = None  # made when first opened
        self._song_card: SongCardDialog | None = None  # made when first opened
        w.statsYearReview.clicked.connect(self.show_year_review)
        self._link_dialog: LinkPlaysDialog | None = None  # made when first opened
        if self.loaded_library is not None:
            self.stats_tab.set_library(self.loaded_library.db_path)
        self.setup_tab_search()
        self.setup_letter_bars()
        self.setup_pinned_media()
        self.setup_sleep_timer()
        self.setup_casting()
        self.type_ahead = add_type_ahead(w)  # typing in a list or table finds a song
        set_reset_seconds(self.settings.value(FIND_RESET_KEY, DEFAULT_RESET_SECONDS, type=float))

        # Player -> UI
        self.player.track_started.connect(self.on_track_started)
        self.player.track_finished.connect(self.on_track_finished)
        self.player.track_ending.connect(self.on_track_ending)
        self.player.next_track_wanted.connect(self.update_gapless_next)
        self.player.state_changed.connect(self.on_state_changed)
        self.player.position_changed.connect(self.on_position_changed)
        self.player.duration_changed.connect(self.on_duration_changed)
        self.player.error_occurred.connect(self.on_player_error)

        # Scanner -> UI
        self.scan_signals.progress.connect(self.on_scan_progress)
        self.scan_signals.finished.connect(self.on_scan_finished)
        self.scan_signals.failed.connect(self.on_scan_failed)
        self.scan_signals.cancelled.connect(self.on_scan_cancelled)

        # Library totals, at the right end of the status bar
        self.stats_label = QLabel()
        self.stats_label.setContentsMargins(0, 0, 8, 0)
        w.statusBar().addPermanentWidget(self.stats_label)

        # The playlist icon at the top of the tab can be clicked to change it
        icon_widget = w.playlistsTabIcon
        icon_widget.setToolTip(tr("Click to choose an icon for this playlist"))
        if hasattr(icon_widget, "clicked"):  # a button
            icon_widget.clicked.connect(self.choose_playlist_icon)
        else:  # a label
            self._icon_click = ClickFilter(icon_widget)
            self._icon_click.clicked.connect(self.choose_playlist_icon)
        self.device_sync = DeviceSyncPanel(
            w, self.settings, self.device_sync_source, self.show_status
        )
        self.refresh_playlist_list()
        self.refresh_filter_bars()
        self.devices: list[tuple[str, str]] = []
        self.device_ejector = DeviceEjector(w)
        self.device_ejector.finished.connect(self.on_device_ejected)
        self.devices_tab = DevicesTab(w, self.device_sync.set_device)
        self.refresh_devices()
        self.device_timer = QTimer(w)
        self.device_timer.setInterval(DEVICE_CHECK_MS)
        self.device_timer.timeout.connect(self.refresh_devices)
        self.device_timer.start()

        self.setup_tabs()
        self.on_state_changed("stopped")
        self.clear_track_info()
        self.restore_libraries()
        self.tabs.restore_tabs()
        self.update_mpris()
        self.mpris.start()

    def show(self) -> None:
        # Only hidden if there is a tray icon to bring the window back with.
        stays_hidden = (
            self.settings.value("startMinimized", False, type=bool)
            and self.window.actionMinimizeToTray.isChecked()
            and TrayMinimizer.is_available()
        )
        # The size and place it had last time (Qt keeps it on a screen that is
        # there now; on Wayland the place comes from WindowPlace); the first time, the size in player.ui, made smaller on a
        # screen that has less room (leaving some for the title bar, which is
        # not part of the size).
        geometry = self.settings.value("windowGeometry")
        if not (isinstance(geometry, QByteArray) and self.window.restoreGeometry(geometry)):
            screen = self.window.screen().availableGeometry()
            self.window.resize(
                min(self.window.width(), screen.width()),
                min(self.window.height(), screen.height() - 40),
            )
        if not stays_hidden:
            self.window.show()
        self.window.actionMiniPlayer.setChecked(self.settings.value("miniPlayer", False, type=bool))
        greeting = todays_greeting()
        if greeting:
            self.show_status(greeting)
        if DATA_MOVE_RESULT is not None:
            moved, message = DATA_MOVE_RESULT
            if moved:
                self.show_status(message)
            else:
                QMessageBox.warning(self.window, tr("Data folder"), message)

    @staticmethod
    def quit_app() -> None:
        """End the program, also if the window would rather hide itself to the tray."""
        # Not quit(), which gives up when a window refuses to close.
        QApplication.exit()

    def show_settings(self) -> None:
        if self.settings_window is None:
            self.settings_window = d = load_dialog(SETTINGS_UI_FILE, self.window)
            self.sound_settings_tab = SoundSettingsTab(
                d, self.settings, self.on_sound_settings_changed
            )
            self.visualiser_settings_tab = VisualiserSettingsTab(
                d, self.settings, self.set_visualiser_style
            )
            self.shortcuts_settings_tab = ShortcutsSettingsTab(d, self.shortcuts)
            self.podcast_settings_tab = PodcastSettingsTab(d, self.podcasts)
            self.radio_settings_tab = RadioSettingsTab(d, self.radio)
            self._sleep_fade = NumberField(d.playbackSleepFade)
            self._sleep_fade.setValue(self.settings.value(FADE_KEY, DEFAULT_FADE_SECONDS, type=int))
            self._sleep_fade.valueChanged.connect(lambda value: self.settings.setValue(FADE_KEY, value))
            self.lyrics_settings_tab = LyricsSettingsTab(
                d, self.settings, self.set_lyrics_style
            )
            d.visualiserMiniPlayer.setChecked(self.mini_visualizer.enabled)
            d.visualiserMiniPlayer.toggled.connect(self.set_mini_visualizer)
            self._find_reset = NumberField(d.generalFindReset)
            self._find_reset.setValue(
                self.settings.value(FIND_RESET_KEY, DEFAULT_RESET_SECONDS, type=float)
            )
            self._find_reset.valueChanged.connect(self.set_find_reset)
            self.connect_settings_tabs(d)
            d.settingsButtonBox.rejected.connect(d.reject)
            # Enter confirms a typed number; it must not press Close as well.
            d.settingsButtonBox.button(QDialogButtonBox.StandardButton.Close).setAutoDefault(False)
        else:
            self.visualiser_settings_tab.reload_flags()  # flag files may have been added
        self.settings_window.show()
        self.settings_window.raise_()
        self.settings_window.activateWindow()

    def connect_settings_tabs(self, d) -> None:
        """Connect the settings window's controls that mirror menu items."""
        w = self.window
        for checkbox, action in (
            (d.playbackShuffle, w.actionShuffle),
            (d.playbackMiniPlayer, w.actionMiniPlayer),
            (d.soundVolumeAdjustment, w.actionVolumeAdjustment),
            (d.lastFmScrobble, w.actionScrobble),
            (d.listenBrainzSend, w.actionListenBrainz),
            (d.onlineDiscordPresence, w.actionDiscordPresence),
            (d.generalMinimizeToTray, w.actionMinimizeToTray),
            (d.generalShowUpcoming, w.actionShowUpcoming),
            (d.generalShowLibrary, w.actionShowLibrary),
            (d.generalShowPlayer, w.actionShowPlayer),
        ):
            if not action.isEnabled():  # no Discord application id, or no system tray
                checkbox.setEnabled(False)
                checkbox.setToolTip(action.toolTip())
            checkbox.setChecked(action.isChecked())
            checkbox.toggled.connect(action.setChecked)
            action.toggled.connect(checkbox.setChecked)

        d.playbackSmartShuffle.setChecked(self.play_order.smart_shuffle)
        d.playbackSmartShuffle.toggled.connect(self.set_smart_shuffle)
        d.playbackRepeat.setCurrentIndex(PlayOrder.REPEAT_MODES.index(self.play_order.repeat))
        d.playbackRepeat.activated.connect(
            lambda index: self.set_repeat_mode(PlayOrder.REPEAT_MODES[index])
        )
        d.generalStartMinimized.setChecked(self.settings.value("startMinimized", False, type=bool))
        d.generalStartMinimized.toggled.connect(
            lambda enabled: self.settings.setValue("startMinimized", enabled)
        )
        d.generalStartMinimized.setEnabled(w.actionMinimizeToTray.isChecked())
        d.onlineCheckForUpdates.setChecked(self.updates.enabled)
        d.onlineCheckForUpdates.toggled.connect(self.updates.set_enabled)
        w.actionMinimizeToTray.toggled.connect(d.generalStartMinimized.setEnabled)
        style = self.settings.value("trayIcon", TrayMinimizer.AUTOMATIC)
        if style in TrayMinimizer.STYLES:
            d.generalTrayIcon.setCurrentIndex(TrayMinimizer.STYLES.index(style))
        d.generalTrayIcon.activated.connect(self.on_tray_icon_chosen)
        for button, action in (
            (d.librariesAddButton, w.actionAddLibrary),
            (d.librariesRescanButton, w.actionRescanLibrary),
            (d.librariesRemoveButton, w.actionRemoveLibrary),
            (d.onlineScrobblingButton, w.actionScrobbling),
        ):
            button.clicked.connect(lambda _checked=False, a=action: a.trigger())

        self.connect_interface_tab(d)
        self.show_data_folder()
        d.generalDataFolderButton.clicked.connect(lambda _checked=False: self.choose_data_folder())
        d.soundEqualiserButton.clicked.connect(lambda _checked=False: self.show_equaliser())
        d.backupImportButton.clicked.connect(lambda _checked=False: self.import_settings_file())
        d.backupExportButton.clicked.connect(lambda _checked=False: self.export_settings_file())
        d.onlineSecretsButton.clicked.connect(lambda _checked=False: self.open_secrets_file())
        d.librariesWatch.setChecked(self.settings.value(WATCH_LIBRARY_KEY, True, type=bool))
        d.librariesWatch.toggled.connect(self.on_watch_library_toggled)
        d.shortcutsGlobalMediaKeys.setVisible(self.media_keys.available())
        d.shortcutsGlobalMediaKeys.setChecked(self.settings.value(MEDIA_KEYS_KEY, True, type=bool))
        d.shortcutsGlobalMediaKeys.toggled.connect(self.on_media_keys_toggled)
        d.listenBrainzStatus.setText(self.listenbrainz.describe())
        self.listenbrainz.state_changed.connect(
            lambda: d.listenBrainzStatus.setText(self.listenbrainz.describe())
        )
        self.connect_subsonic_settings(d)

    def open_secrets_file(self, parent: QWidget | None = None) -> None:
        """Open the secrets file, made with empty keys if it is missing.

        Used by Settings, Online and by the Last.fm window; `parent` is the
        window any message appears over (the main window if None).
        """
        parent = parent or self.window
        path = library_db.data_dir() / SECRETS_FILE_NAME
        try:
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(SECRETS_TEMPLATE, indent=2) + "\n", encoding="utf-8")
                os.chmod(path, 0o600)  # only you can read it
            else:  # keys added to MusicHive since the file was made get empty places
                secrets = load_secrets()
                missing = {name: "" for name in SECRETS_TEMPLATE if name not in secrets}
                if secrets and missing:
                    path.write_text(json.dumps({**secrets, **missing}, indent=2) + "\n", encoding="utf-8")
        except OSError as error:
            QMessageBox.warning(parent, tr("Secrets file"), tr("Cannot make the file: {error}").format(
                error=error,
            ))
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.information(
                parent, tr("Secrets file"), tr("Open this file in a text editor:\n{path}").format(
                    path=path,
                )
            )

    def connect_interface_tab(self, d) -> None:
        """Settings, Interface: dark or light mode and the highlight colour.
        Both are used from the next start, so the tab says so once they change."""
        d.interfaceMode.setCurrentIndex(theme.MODES.index(theme.saved_mode(self.settings)))
        d.interfaceMode.activated.connect(self.set_interface_mode)
        d.interfaceLanguage.addItem(tr("System default"), i18n.SYSTEM)
        for code, name in i18n.available():
            d.interfaceLanguage.addItem(name, code)
        index = d.interfaceLanguage.findData(i18n.saved(self.settings))
        d.interfaceLanguage.setCurrentIndex(max(index, 0))
        d.interfaceLanguage.activated.connect(
            lambda index: self.set_language(d.interfaceLanguage.itemData(index))
        )
        d.interfaceHighlight.editingFinished.connect(
            lambda: self.set_highlight_colour(d.interfaceHighlight.text())
        )
        d.interfaceHighlightChoose.clicked.connect(lambda _checked=False: self.choose_highlight_colour())
        d.interfaceHighlightReset.clicked.connect(
            lambda _checked=False: self.set_highlight_colour(
                theme.default_highlight(theme.saved_mode(self.settings))
            )
        )
        self.show_interface_settings()

    def show_interface_settings(self) -> None:
        d = self.settings_window
        highlight = theme.saved_highlight(self.settings)
        d.interfaceHighlight.setText(highlight)
        d.interfaceHighlightSwatch.setStyleSheet(
            f"background-color: {highlight}; border-radius: 12px;"
        )
        d.interfaceHighlightReset.setEnabled(
            highlight != theme.default_highlight(theme.saved_mode(self.settings))
        )
        changed = (
            theme.saved_mode(self.settings) != theme.active_mode()
            or highlight != theme.active_highlight()
            or i18n.saved(self.settings) != self.language_at_start
        )
        d.interfaceRestartNote.setVisible(changed)

    def set_interface_mode(self, index: int) -> None:
        mode = theme.MODES[index]
        if mode == theme.saved_mode(self.settings):
            return
        self.settings.setValue(theme.MODE_KEY, mode)
        self.show_interface_settings()
        self.offer_restart()

    def set_language(self, code: str) -> None:
        if code == i18n.saved(self.settings):
            return
        self.settings.setValue(i18n.LANGUAGE_KEY, code)
        self.show_interface_settings()
        self.offer_restart()

    def set_highlight_colour(self, text: str) -> None:
        """Save a typed or chosen highlight colour; anything else is put back."""
        colour = theme.valid_highlight(text)
        if colour is None:
            self.show_status(tr("'{text}' is not a colour: type it as #rrggbb").format(text=text))
        elif colour != theme.saved_highlight(self.settings):
            theme.save_highlight(self.settings, colour)
            self.show_interface_settings()
            self.offer_restart()
            return
        self.show_interface_settings()

    def offer_restart(self) -> None:
        """A new look or language was chosen: ask whether to restart now to see it."""
        if not self.settings_window.interfaceRestartNote.isVisible():
            return  # back to the look in use, so nothing to restart for
        answer = QMessageBox.question(
            self.settings_window,
            tr("Restart MusicHive"),
            tr("The new look and language are used once MusicHive restarts. Restart now?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.restart_requested = True
            self.quit_app()

    def choose_highlight_colour(self) -> None:
        d = self.settings_window
        current = QColor(theme.saved_highlight(self.settings))
        chosen = QColorDialog.getColor(current, d, tr("Highlight colour"))
        if chosen.isValid():
            self.set_highlight_colour(chosen.name())

    def show_data_folder(self) -> None:
        d = self.settings_window
        d.generalDataFolder.setText(str(library_db.data_dir()))
        pending = library_db.pending_data_move()
        d.generalDataFolderPending.setText(
            tr("It will move to {pending} the next time MusicHive starts.").format(
                pending=pending,
            ) if pending else ""
        )

    def choose_data_folder(self) -> None:
        """Settings: pick a new data folder. The move happens at the next start."""
        d = self.settings_window
        chosen = QFileDialog.getExistingDirectory(d, tr("Choose an empty folder for MusicHive's data"))
        if not chosen:
            return
        target = Path(chosen)
        if target == library_db.data_dir():
            library_db.request_data_move(target)  # cancels a move that was waiting
            self.show_data_folder()
            return
        problem = library_db.check_new_data_folder(target)
        if problem is not None:
            QMessageBox.warning(d, tr("Data folder"), problem)
            return
        library_db.request_data_move(target)
        self.show_data_folder()
        QMessageBox.information(
            d,
            tr("Data folder"),
            tr(
                "Everything in the data folder will be moved to:\n{target}\n\n"
                "This happens the next time MusicHive starts, so please restart it."
            ).format(target=target),
        )

    def setup_menu_actions(self) -> None:
        """Connect the Edit and Playback menu items that mirror other controls."""
        w = self.window
        w.actionCut.triggered.connect(lambda _checked=False: self.on_clipboard_action("cut"))
        w.actionCopy.triggered.connect(lambda _checked=False: self.on_clipboard_action("copy"))
        w.actionPaste.triggered.connect(lambda _checked=False: self.on_clipboard_action("paste"))
        w.actionExportSettings.triggered.connect(lambda _checked=False: self.export_settings_file())
        w.actionImportSettings.triggered.connect(lambda _checked=False: self.import_settings_file())
        w.actionEqualiser.triggered.connect(lambda _checked=False: self.show_equaliser())
        w.addAction(w.actionMute)  # in no menu, so it needs the window to hear its keys
        w.actionMute.triggered.connect(lambda _checked=False: w.muteButton.toggle())

        w.actionShuffle.setChecked(w.shuffleButton.isChecked())
        w.actionShuffle.toggled.connect(w.shuffleButton.setChecked)
        w.shuffleButton.toggled.connect(w.actionShuffle.setChecked)
        w.actionRepeat.triggered.connect(lambda _checked=False: self.cycle_repeat())
        w.actionStopAfterCurrentSong.setEnabled(False)  # until something is playing
        w.actionStopAfterCurrentSong.triggered.connect(
            lambda _checked=False: self.toggle_stop_after(0)
        )
        w.actionStopAfterAlbum.setEnabled(False)
        w.actionStopAfterAlbum.triggered.connect(lambda _checked=False: self.toggle_stop_after_album())

        w.actionCrossfade.setChecked(load_sound_settings(self.settings).crossfade)
        w.actionCrossfade.toggled.connect(self.on_crossfade_toggled)

        w.actionScrobble.setChecked(self.settings.value("lastfm/scrobbling", True, type=bool))
        w.actionScrobble.toggled.connect(
            lambda enabled: self.settings.setValue("lastfm/scrobbling", enabled)
        )

        adjust_volume = self.settings.value("volumeAdjustment", True, type=bool)
        w.actionVolumeAdjustment.setChecked(adjust_volume)
        self.player.set_level_enabled(adjust_volume)
        w.actionVolumeAdjustment.toggled.connect(self.on_volume_adjustment_toggled)

    def on_sound_settings_changed(self, sound) -> None:
        self.player.set_sound_settings(sound)
        self.update_gapless_next()  # a crossfade, or none, may take over now
        self.player.refresh_gains()  # album volume may have been switched
        self.window.actionCrossfade.setChecked(sound.crossfade)

    def on_crossfade_toggled(self, enabled: bool) -> None:
        if self.settings_window is not None:
            self.settings_window.soundCrossfade.setChecked(enabled)  # this saves and applies it
            return
        self.settings.setValue(CROSSFADE_KEY, enabled)
        self.player.set_sound_settings(load_sound_settings(self.settings))
        self.update_gapless_next()

    def on_volume_adjustment_toggled(self, enabled: bool) -> None:
        self.settings.setValue("volumeAdjustment", enabled)
        self.player.set_level_enabled(enabled)

    def on_clipboard_action(self, name: str) -> None:
        """Cut, Copy or Paste: on the text being used, otherwise on songs."""
        focus = QApplication.focusWidget()
        text_action = getattr(focus, name, None)
        if name == "copy" and isinstance(focus, QLabel) and focus.hasSelectedText():
            self.copy_text(focus.selectedText(), tr("Text copied"))
        elif callable(text_action):
            text_action()
        elif name == "paste":
            self.paste_songs()
        else:
            self.copy_songs(cut=name == "cut")

    def copy_songs(self, cut: bool) -> None:
        """Edit menu: copy or cut the songs selected in the list being used."""
        w = self.window
        if w.upcomingList.hasFocus():
            offsets = self.selected_upcoming_offsets()
            if not offsets:
                self.show_status(tr("Select some songs first"))
            elif cut:
                self.cut_from_upcoming([offset for offset in offsets if offset > 0])
            else:
                self.copy_rows(self.selected_library_rows("upcoming"))
            return
        rows = self.selected_song_rows()
        if not rows:
            self.show_status(tr("Select some songs first"))
        elif not cut:
            self.copy_rows(rows)
        elif (
            w.playlistSongList.isVisible()
            and self.shows_normal_playlist()
            and not self.side_model.is_locked(self.current_playlist)
        ):
            self.cut_songs(rows)
        else:
            self.show_status(tr("Songs can only be cut from an unlocked normal playlist or Upcoming"))

    def paste_songs(self) -> None:
        """Edit menu: paste into the list being used."""
        if self.window.upcomingList.hasFocus():
            self.paste_into("upcoming")
        elif not self.window.playlistSongList.isVisible() or self.current_playlist is None:
            self.show_status(tr("Open a playlist to paste songs into"))
        else:
            self.paste_into("playlist")

    def copy_text(self, text: str, message: str) -> None:
        QApplication.clipboard().setText(text)
        self.show_status(message)

    def put_songs_on_clipboard(self, rows: list[int]) -> None:
        """Put songs on the clipboard as files, so other programs can paste them too."""
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(self.tracks[row])) for row in rows])
        QApplication.clipboard().setMimeData(data)

    def clipboard_rows(self) -> list[int]:
        """The library rows of the songs on the clipboard."""
        data = QApplication.clipboard().mimeData()
        urls = data.urls() if data is not None and data.hasUrls() else []
        if not urls:
            return []
        row_of = {path: row for row, path in enumerate(self.tracks)}
        paths = (Path(url.toLocalFile()) for url in urls if url.isLocalFile())
        return [row_of[path] for path in paths if path in row_of]

    def copy_rows(self, rows: list[int]) -> None:
        self.put_songs_on_clipboard(rows)
        self.show_status(tr("Copied {songs}").format(
            songs=self.describe_songs(rows),
        ))

    def cut_songs(self, rows: list[int]) -> None:
        """Copy songs and remove them from the playlist on screen."""
        self.put_songs_on_clipboard(rows)
        self.remove_from_playlist(rows)
        self.show_status(tr("Cut {songs}").format(
            songs=self.describe_songs(rows),
        ))

    def cut_from_upcoming(self, offsets: list[int]) -> None:
        """Copy these entries of the Upcoming list, and take them out of it."""
        if not offsets:
            self.show_status(tr("The playing song cannot be removed"))
            return
        model = self.queue_model
        rows = [model.library_row(model.index(offset, 0)) for offset in sorted(offsets)]
        self.put_songs_on_clipboard(rows)
        self.remove_from_upcoming(offsets)
        self.show_status(tr("Cut {songs}").format(
            songs=self.describe_songs(rows),
        ))

    def paste_into(self, source: str, before: int = -1) -> None:
        """Add the songs on the clipboard to the Upcoming list or the playlist on screen."""
        rows = self.clipboard_rows()
        if not rows:
            self.show_status(tr(NOTHING_TO_PASTE))
        elif source == "upcoming":
            self.queue_tracks(rows, play_next=False)
        else:
            self.add_to_playlist(self.current_playlist, rows, before)

    def export_settings_file(self) -> None:
        start_dir = Path(QStandardPaths.writableLocation(QStandardPaths.HomeLocation))
        chosen, _filter = QFileDialog.getSaveFileName(
            self.window, tr("Export settings"), str(start_dir / "musichive-settings.ini"), tr(SETTINGS_FILTER)
        )
        if not chosen:
            return
        file = Path(chosen) if chosen.lower().endswith(".ini") else Path(f"{chosen}.ini")
        try:
            export_settings(self.settings, file)
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot export settings"), str(error))
            return
        self.show_status(tr("Settings exported to {name}").format(name=file.name))

    def import_settings_file(self) -> None:
        start_dir = QStandardPaths.writableLocation(QStandardPaths.HomeLocation)
        chosen, _filter = QFileDialog.getOpenFileName(
            self.window, tr("Import settings"), start_dir, tr(SETTINGS_FILTER)
        )
        if not chosen:
            return
        try:
            import_settings(self.settings, Path(chosen))
        except ValueError as error:
            QMessageBox.warning(self.window, tr("Cannot import settings"), str(error))
            return
        QMessageBox.information(
            self.window, tr("Settings imported"), tr("Restart MusicHive to use the imported settings.")
        )

    def show_equaliser(self) -> None:
        if self.equaliser_window is None:
            self.equaliser_window = EqualiserWindow(
                EQUALISER_UI_FILE, self.window, self.settings, self.player.set_equalizer
            )
        self.equaliser_window.show()

    def setup_tray(self) -> None:
        """Create the tray icon and connect the checkbox in the View menu."""
        w = self.window
        menu = QMenu(w)
        for label, icon, callback in (
            (tr("Show MusicHive"), "library", self.raise_window),
            (tr("Play/Pause"), "play", self.on_play_pause),
            (tr("Next"), "skip-forward", self.play_next),
            (tr("Previous"), "skip-back", self.play_previous),
            (tr("Quit"), "door-open", self.quit_app),
        ):
            action = menu.addAction(asset_icon(icon), label)
            action.triggered.connect(lambda _checked=False, c=callback: c())
        # A plain item, not the checkable action: the desktop draws this menu and
        # would leave an empty space for the checkbox.
        mini_item = QAction(asset_icon("picture-in-picture-2"), tr("Open Mini Player"), menu)
        mini_item.triggered.connect(lambda _checked=False: w.actionMiniPlayer.toggle())
        w.actionMiniPlayer.toggled.connect(
            lambda shown: mini_item.setText(tr("Close Mini Player") if shown else tr("Open Mini Player"))
        )
        menu.insertAction(action, mini_item)  # above Quit, the last item
        folder = Path(__file__).parent
        self.tray = TrayMinimizer(
            w,
            {  # the files are named for the desktop mode they suit
                "dark": QIcon(str(folder / "musichive_light.svg")),
                "light": QIcon(str(folder / "musichive_dark.svg")),
                "colour": QIcon(str(folder / "musichive_colour.svg")),
            },
            menu,
            self.raise_window,
        )
        self.tray.set_icon_style(self.settings.value("trayIcon", TrayMinimizer.AUTOMATIC))

        action = w.actionMinimizeToTray
        if not TrayMinimizer.is_available():
            action.setEnabled(False)
            action.setToolTip(tr("Your desktop has no system tray"))
        action.setChecked(self.settings.value("minimizeToTray", False, type=bool))
        action.toggled.connect(self.on_minimize_to_tray_toggled)
        self.tray.set_enabled(action.isChecked())

    def setup_mini_player(self) -> None:
        """Connect the mini player's controls to the same actions as the main window's."""
        w = self.window
        mini = self.mini_player
        controls = mini.window
        controls.miniPreviousButton.clicked.connect(lambda _checked=False: self.play_previous())
        controls.miniPlayButton.clicked.connect(lambda _checked=False: self.on_play_pause())
        controls.miniNextButton.clicked.connect(lambda _checked=False: self.play_next())
        controls.miniMuteButton.clicked.connect(lambda _checked=False: w.muteButton.toggle())
        controls.miniMuteButton.installEventFilter(self._volume_wheel)
        mini.follow(w.progressSlider)
        mini.slider.sliderReleased.connect(lambda: self.on_slider_released(mini.slider))
        mini.slider.actionTriggered.connect(
            lambda action: self.on_slider_action(action, mini.slider)
        )
        controls.customContextMenuRequested.connect(self.show_mini_player_menu)
        # 13: the panel's 14px corners, less its outline.
        self.mini_visualizer = Visualizer(
            controls.miniPlayerContents, corner_radius=13
        )
        self.player.audio_buffer_ready.connect(self.mini_visualizer.add_buffer)
        # The player only makes sound for the visualisers while one is on screen.
        for visualizer in (self.visualizer, self.mini_visualizer, self.cast_screen.visualizer):
            visualizer.wanted_changed.connect(self.on_visualiser_wanted)
        self.on_visualiser_wanted()
        self.mini_visualizer.set_enabled(
            self.settings.value("miniPlayerVisualizer", True, type=bool)
        )
        self.set_visualiser_style(load_visualiser_settings(self.settings))
        mini.set_text_shadow(load_lyrics_settings(self.settings))
        mini.connect_action(w.actionMiniPlayer)
        w.actionMiniPlayer.toggled.connect(lambda on: self.settings.setValue("miniPlayer", on))
        self.update_volume_ui()

    def show_mini_player_menu(self, position) -> None:
        """Right-click menu of the mini player."""
        w = self.window
        controls = self.mini_player.window
        menu = QMenu(controls)
        close = menu.addAction(asset_icon("x"), tr("Close Mini Player"))
        close.triggered.connect(lambda _checked=False: w.actionMiniPlayer.setChecked(False))
        big_player = menu.addAction(asset_icon("library"), tr("Open Big Player"))
        big_player.triggered.connect(lambda _checked=False: self.raise_window())
        menu.addSeparator()
        # With the same icons as the main window's buttons, which show the current state.
        shuffle = menu.addAction(w.shuffleButton.icon(), tr("Shuffle"))
        shuffle.triggered.connect(lambda _checked=False: w.shuffleButton.toggle())
        repeat = menu.addAction(w.repeatButton.icon(), tr("Repeat"))
        repeat.triggered.connect(lambda _checked=False: self.cycle_repeat())
        shown = self.mini_visualizer.enabled
        visualiser = menu.addAction(
            asset_icon("audio-lines" if shown else "audio-lines-off"), tr("Visualiser")
        )
        visualiser.triggered.connect(lambda _checked=False: self.set_mini_visualizer(not shown))
        menu.exec(controls.mapToGlobal(position))

    def on_visualiser_wanted(self) -> None:
        visualizers = (self.visualizer, self.mini_visualizer, self.cast_screen.visualizer)
        self.player.set_visualiser_wanted(any(v.is_wanted() for v in visualizers))

    def set_mini_visualizer(self, enabled: bool) -> None:
        self.mini_visualizer.set_enabled(enabled)
        self.settings.setValue("miniPlayerVisualizer", enabled)
        if self.settings_window is not None:
            self.settings_window.visualiserMiniPlayer.setChecked(enabled)

    def set_lyrics_style(self, style: LyricsSettings) -> None:
        """The text shadow (lyrics and mini player) and the "No lyrics" fade."""
        self.lyrics_view.set_style(style)
        self.cast_screen.lyrics.set_style(style)
        self.mini_player.set_text_shadow(style)
        self.current_lyrics_style = style
        self.send_screen_style()

    def set_find_reset(self, seconds: float) -> None:
        set_reset_seconds(seconds)
        self.settings.setValue(FIND_RESET_KEY, seconds)

    def set_visualiser_cover(self, cover: QImage | None) -> None:
        """The playing song's cover, for the visualisers' album art background and
        the colours taken from it (bars, background and lyrics)."""
        colours = colours_of(cover)  # worked out once, then kept (cover_colours.py)
        self.visualizer.set_cover(cover, colours)
        self.mini_visualizer.set_cover(cover, colours)
        self.cast_screen.visualizer.set_cover(cover, colours)
        self.lyrics_view.set_cover_colour(colours.lyrics if colours is not None else None)
        self.cast_screen.lyrics.set_cover_colour(colours.lyrics if colours is not None else None)
        self.current_cover_colours = colours
        self.send_screen_style()
        memory.trim_soon()  # the previous song's cover and sound are freed by now
        self.party.changed()  # a new song, or what the radio plays changed

    def set_visualiser_style(self, style: VisualiserSettings) -> None:
        """How the bars of both visualisers look (Settings, Visualiser)."""
        self.visualizer.set_style(style)
        self.mini_visualizer.set_style(for_mini_player(style))  # its own bars and background
        self.cast_screen.set_visualiser_style(style)
        self.current_visualiser_style = style
        self.send_screen_style()

    def on_tray_icon_chosen(self, index: int) -> None:
        style = TrayMinimizer.STYLES[index]
        self.settings.setValue("trayIcon", style)
        self.tray.set_icon_style(style)

    def on_minimize_to_tray_toggled(self, enabled: bool) -> None:
        self.settings.setValue("minimizeToTray", enabled)
        self.tray.set_enabled(enabled)

    def setup_dock_toggles(self) -> None:
        """Connect the View menu's dock items, and remember which docks are shown."""
        w = self.window
        for dock, action in (
            (w.upcomingDock, w.actionShowUpcoming),
            (w.libraryDock, w.actionShowLibrary),
            (w.controlsWidget, w.actionShowPlayer),
        ):
            dock.setTitleBarWidget(QWidget(dock))  # an empty one: no title bar
            key = f"dockVisible/{dock.objectName()}"
            visible = self.settings.value(key, True, type=bool)
            action.setChecked(visible)
            dock.setVisible(visible)
            action.toggled.connect(dock.setVisible)
            action.toggled.connect(
                lambda visible, key=key: self.settings.setValue(key, visible)
            )

    def setup_tabs(self) -> None:
        """The tabs the user opens and closes (see src/tab_strip.py). They show only
        their icon, and their name (from player.ui) once selected."""
        w = self.window
        pages = w.podcastsTab
        for index in range(pages.count()):
            # A pixel lower when selected, so it is centred in the pill (see LoweredIconEngine).
            pages.setTabIcon(index, QIcon(LoweredIconEngine(pages.tabIcon(index), 1)))
        self.tabs = TabManager(
            pages,
            w.tabStrip,
            w.newTabButton,
            w.newTabChoices,
            self.settings,
            self.capture_tab,
            self.restore_tab,
            self.on_tab_changed,
            self.tab_name,
            self.tab_icon,
            self.tab_title,
        )
        # The Artists and Albums tabs can show another tag: their tab takes its icon.
        self.filter_tab_icons = {
            kind: QIcon(LoweredIconEngine(asset_icon(name), 1)) for kind, name in FILTER_KIND_ICONS.items()
        }
        self.podcast_tab.shown.connect(self.tabs.update_names)
        self.radio_tab.shown.connect(self.tabs.update_names)
        w.podcastPages.currentChanged.connect(lambda _index: self.tabs.update_names())
        w.radioPages.currentChanged.connect(lambda _index: self.tabs.update_names())
        # A middle click on a playlist, podcast, station or device opens it in a new tab.
        self._side_middle_click = MiddleClickFilter(w.sideList.viewport())
        self._side_middle_click.clicked.connect(self.open_side_item_in_new_tab)

    def tab_names_changed(self) -> None:
        """What a page shows has another name: its tab shows it."""
        if hasattr(self, "tabs"):  # (pages are filled before the tabs exist)
            self.tabs.update_names()
            self.update_search_placeholder()

    def tab_name(self, page: str) -> str:
        """The name of what a page shows now, for its tab ("": the page's title)."""
        w = self.window
        chosen = self.chosen_name(page)
        if chosen:
            return chosen
        if page in ("artistsTab", "albumsTab"):
            source = "artist" if page == "artistsTab" else "album"
            kind = self.group_pages[source].kind or source
            # Showing every value of another tag: "Genres" in an Artists tab, say.
            return "" if kind == source or kind not in FILTER_KIND_TITLES else tr(FILTER_KIND_TITLES[kind])
        if page == "podcastsTabPage" and w.podcastPages.currentWidget() is w.podcastShowPage:
            podcast = self.podcasts.store.podcast(self.podcast_tab.shown_podcast or -1)
            return podcast.title if podcast is not None else ""
        if page == "radioTab" and w.radioPages.currentWidget() is w.radioStationPage:
            station = self.radio.store.station(self.radio_tab.shown_station or -1)
            return station.name if station is not None else ""
        return ""

    def chosen_name(self, page: str) -> str:
        """The playlist, artist, album or filter value a page shows ("" if none)."""
        if page == "playlistsTab":
            return self.current_playlist or ""
        if page in ("artistsTab", "albumsTab"):
            group = self.group_pages["artist" if page == "artistsTab" else "album"].current
            return group.name if group is not None and group.key else ""
        if page == "songsTab":
            _kind, value = self.load_filter(SONGS_FILTER_OWNER)
            group = self.song_filter.group(value) if value else None
            return group.name if group is not None and group.key else ""
        return ""

    def page_filter(self, page: str, state: dict | None) -> tuple[str, str] | None:
        """The (kind, value) of an Artists or Albums tab's filter: from what the page
        shows now (state None) or what the tab showed. None for other tabs."""
        source = {"artistsTab": "artist", "albumsTab": "album"}.get(page)
        if source is None:
            return None
        if state is None:
            group_page = self.group_pages[source]
            group = group_page.current
            return group_page.kind or source, group.key if group is not None else ""
        saved = state.get("filter")
        if isinstance(saved, list) and len(saved) == 2 and saved[0]:
            return str(saved[0]), str(saved[1])
        return source, ""

    def tab_icon(self, page: str, state: dict | None) -> QIcon | None:
        """An Artists or Albums tab that shows another tag takes that tag's icon, and
        one main genre its own picture. None: the page's icon."""
        shown = self.page_filter(page, state)
        if shown is None:
            return None
        kind, value = shown
        if kind == "main_genre" and value:
            return QIcon(LoweredIconEngine(asset_icon(main_genre_icon(value)), 1))
        if kind == {"artistsTab": "artist", "albumsTab": "album"}[page]:
            return None
        return getattr(self, "filter_tab_icons", {}).get(kind)

    def tab_title(self, page: str, state: dict | None) -> str:
        """What kind of tab it is, for its tooltip ("Main Genres: Jazz"): an Artists or
        Albums tab goes by its filter's kind. "": the page's title."""
        shown = self.page_filter(page, state)
        if shown is None or shown[0] not in FILTER_KIND_TITLES:
            return ""
        return tr(FILTER_KIND_TITLES[shown[0]])

    def open_side_item_in_new_tab(self, pos) -> None:
        """Middle click in the side list: open what was clicked in a tab of its own."""
        model = self.side_model
        index = self.window.sideList.indexAt(pos)
        kind, value = model.kind(index), model.value(index)
        if kind == PLAYLIST:
            self.tabs.new_tab("playlistsTab")
            self.select_playlist(value)
        elif kind == PODCAST:
            self.tabs.new_tab("podcastsTabPage")
            self.show_pinned(kind, value)
        elif kind == STATION:
            self.tabs.new_tab("radioTab")
            self.show_pinned(kind, value)
        elif kind == DEVICE:
            self.tabs.new_tab("devicesTab")
            self.show_device_tab(value)

    def capture_tab(self, page: str) -> dict:
        """What a page shows now, for the tab that is being left."""
        w = self.window
        state: dict = {}
        kind = TAB_SEARCH.get(page)
        if kind and kind != "nowplaying" and self.tab_search.get(kind):
            state["search"] = self.tab_search[kind]
        if page == "playlistsTab" and self.current_playlist:
            state["playlist"] = self.current_playlist
        if page == "podcastsTabPage" and w.podcastPages.currentWidget() is w.podcastShowPage:
            state["podcast"] = self.podcast_tab.shown_podcast
        if page == "radioTab" and w.radioPages.currentWidget() is w.radioStationPage:
            state["station"] = self.radio_tab.shown_station
        name = self.tab_name(page)
        if name:
            state["name"] = name
        owner = TAB_FILTER_OWNERS.get(page)
        if owner:
            filter_kind, value = self.load_filter(owner)
            if filter_kind:
                state["filter"] = [filter_kind, value]
        table = TAB_TABLES.get(page)
        if table:
            state["scroll"] = getattr(w, table).verticalScrollBar().value()
        return state

    def restore_tab(self, page: str, state: dict) -> None:
        """Show again what a tab showed (see capture_tab). Called before its page opens."""
        w = self.window
        kind = TAB_SEARCH.get(page)
        if kind and kind != "nowplaying":
            self.tab_search[kind] = str(state.get("search", ""))
        owner = TAB_FILTER_OWNERS.get(page)
        saved_filter = state.get("filter")
        if owner and isinstance(saved_filter, list) and len(saved_filter) == 2:
            self.save_filter(owner, str(saved_filter[0]), str(saved_filter[1]))
        elif owner:  # none of its own: it starts on its default (Artists on artists, say)
            self.save_filter(owner, "", "")
        playlist = state.get("playlist")
        if page == "playlistsTab" and isinstance(playlist, str):
            self.select_playlist(playlist)
        podcast = state.get("podcast")
        if page == "podcastsTabPage" and isinstance(podcast, int):
            self.podcast_tab.show_podcast(podcast)
        station = state.get("station")
        if page == "radioTab" and isinstance(station, int):
            self.radio_tab.show_station(station)
        if page == "songsTab":
            self.show_song_filter()
        elif page in ("artistsTab", "albumsTab"):
            self.show_group_songs(self.group_pages["artist" if page == "artistsTab" else "album"])
            self.apply_table_search(kind)
        elif page in ("playlistsTab", "historyTab"):
            self.apply_table_search(kind)
        table = TAB_TABLES.get(page)
        scroll = state.get("scroll")
        if table and isinstance(scroll, int):
            bar = getattr(w, table).verticalScrollBar()
            # After the table is filled again (a queued search may still change it).
            QTimer.singleShot(0, lambda: bar.setValue(scroll))

    def shutdown(self) -> None:
        """Save the session, stop background work and playback. Called on quit."""
        self.check_listening()  # a play that has just reached its threshold still counts
        if self.scan_task is not None:
            self.scan_task.cancel()
        self.scan_pool.waitForDone()  # a scan must be finished before we save
        self.save_table_layouts()
        self.settings.setValue("windowGeometry", self.window.saveGeometry())
        self.tabs.save()
        self.db_writes.wait()  # a play just counted, or a session saved, goes first
        self.save_session()
        self.save_episode_position()
        self.stop_station()  # finishes a tape and a scrobble
        self.podcasts.shutdown()
        self.radio.shutdown()
        if self.party.running:
            party = self.party.mode == "party"
            self.party.stop()
            if party and self.keeps_party_playlist():
                self.save_party_playlist()
        self.subsonic.shutdown()
        if self.auto_dj is not None:
            self.auto_dj.shutdown()
        self.artist_info.shutdown()
        if hasattr(self, "new_releases"):
            self.new_releases.shutdown()
        self.online_search.shutdown()
        if self.level_tool is not None:
            self.level_tool.shutdown()
        if self.convert_tool is not None:
            self.convert_tool.shutdown()
        if self.check_covers_tool is not None:
            self.check_covers_tool.shutdown()
        self.device_sync.shutdown()
        self.tag_writer.shutdown()
        self.mpris.shutdown()
        self.discord.shutdown()
        self.discord_covers.shutdown()
        self.lastfm.shutdown()
        self.listenbrainz.shutdown()
        if self._history_dialog is not None:
            self._history_dialog.shutdown()
        if self._fix_listens_dialog is not None:
            self._fix_listens_dialog.shutdown()
        if self.import_task is not None:
            self.import_task.cancel.set()
        self.media_keys.stop()
        self.library_watcher.shutdown()
        if self.folder_scan is not None:
            self.folder_scan.cancel.set()
        self.player.shutdown()
        self.cast_finder.shutdown()

    def show_status(self, text: str) -> None:
        self.window.statusBar().showMessage(text)

    def show_about(self) -> None:
        dialog = load_dialog(ABOUT_UI_FILE, self.window)
        dialog.aboutVersion.setText(dialog.aboutVersion.text().replace("%VERSION%", VERSION))
        # The translators are kept apart in about.ui, so that adding one does not
        # change the translated text; shown in the same label, they get the same
        # spacing as the other sections.
        text = dialog.aboutText.text() + dialog.aboutTranslationsTitle.text()
        dialog.aboutText.setText(text + dialog.aboutTranslators.text())
        dialog.aboutTranslationsTitle.hide()
        dialog.aboutTranslators.hide()
        dialog.aboutButtonBox.rejected.connect(dialog.reject)
        dialog.exec()

    # ----- updates -----

    def on_update_found(self, release: Release, _manual: bool) -> None:
        """A newer version is out: its changelog, and a way to get it."""
        dialog = load_dialog(UPDATE_UI_FILE, self.window)
        dialog.updateTitle.setText(
            dialog.updateTitle.text()
            .replace("%VERSION%", release.version)
            .replace("%CURRENT%", VERSION)
        )
        dialog.updateNotes.setMarkdown(release.notes)
        dialog.updateStatus.hide()
        dialog.updateProgress.hide()
        dialog.updateCancelButton.hide()
        # Installed with the Windows installer, as an AppImage or a Linux package,
        # and the release has a new one: MusicHive can install it itself.
        # Otherwise (the portable zip, or running from a clone): the release page.
        can_install = self_update(release) is not None
        dialog.updateInstallButton.setVisible(can_install)
        dialog.updateDownloadButton.setVisible(not can_install)
        (dialog.updateInstallButton if can_install else dialog.updateDownloadButton).setDefault(True)

        open_page_after: list[bool] = []

        def open_page() -> None:
            # Opened once this window is gone (below): the desktop is told which
            # window asks, and one that closes at once can make it drop the request.
            open_page_after.append(True)
            dialog.accept()

        def skip() -> None:
            self.updates.skip(release.version)
            dialog.reject()

        def install() -> None:
            update = self_update(release)
            if update is None:
                return
            download = UpdateDownload(release, update, dialog)
            for button in (dialog.updateInstallButton, dialog.updateSkipButton, dialog.updateLaterButton):
                button.hide()
            dialog.updateCancelButton.show()
            dialog.updateStatus.show()
            dialog.updateProgress.setRange(0, 0)  # busy until the size is known
            dialog.updateProgress.show()

            def on_progress(done: int, total: int) -> None:
                if total > 0:  # in kB, so that big files stay within an int
                    dialog.updateProgress.setRange(0, total // 1024)
                    dialog.updateProgress.setValue(done // 1024)

            def on_finished(update: SelfUpdate) -> None:
                if update.kind in PACKAGE_KINDS:
                    install_package(update)
                    return
                if update.kind == INSTALLER:
                    try:
                        run_installer(update.target, update.app_dir)
                    except OSError as error:
                        on_failed(tr("Cannot start the installer: {error}").format(error=error))
                        return
                else:  # the new AppImage is in place: start again from it
                    self.restart_requested = True
                    self.restart_into = update.target
                dialog.accept()
                QTimer.singleShot(0, self.quit_app)  # the installer needs MusicHive's files free

            def install_package(update: SelfUpdate) -> None:
                """The package manager installs it as root, after asking for the password."""
                dialog.updateCancelButton.hide()  # pkexec cannot be stopped halfway safely
                dialog.updateProgress.setRange(0, 0)
                dialog.updateStatus.setText(
                    tr("Installing the update… Your system asks for the administrator's password.")
                )
                # Kept by the main window: closing this window must not stop the install.
                self.package_install = installer = PackageInstall(update, self.window)

                def on_installed(ok: bool, message: str) -> None:
                    self.package_install = None
                    installer.deleteLater()
                    if ok:  # the new files are in place: start again from them
                        self.restart_requested = True
                        if dialog.isVisible():
                            dialog.accept()
                        QTimer.singleShot(0, self.quit_app)
                    elif dialog.isVisible():
                        on_failed(message)
                    else:
                        QMessageBox.warning(
                            self.window,
                            tr("Check for Updates"),
                            tr("The update could not be installed: {error}").format(error=message),
                        )

                installer.finished.connect(on_installed)
                installer.start()

            def on_failed(message: str) -> None:
                dialog.updateStatus.setText(
                    tr("The update could not be installed: {error}").format(error=message)
                )
                dialog.updateProgress.hide()
                dialog.updateCancelButton.hide()
                dialog.updateLaterButton.show()
                dialog.updateDownloadButton.show()  # the release page still works
                dialog.updateDownloadButton.setDefault(True)

            download.progress.connect(on_progress)
            download.finished.connect(on_finished)
            download.failed.connect(on_failed)
            dialog.rejected.connect(download.cancel)  # Cancel, Escape or the window's close button
            download.start()

        dialog.updateDownloadButton.clicked.connect(open_page)
        dialog.updateInstallButton.clicked.connect(install)
        dialog.updateSkipButton.clicked.connect(skip)
        dialog.updateLaterButton.clicked.connect(dialog.reject)
        dialog.updateCancelButton.clicked.connect(dialog.reject)
        dialog.exec()
        if open_page_after and not QDesktopServices.openUrl(QUrl(release.page_url)):
            # No browser could be started: the address, to click or copy.
            print(f"Cannot open {release.page_url} in a browser", file=sys.stderr)
            box = QMessageBox(self.window)
            box.setWindowTitle(tr("Check for Updates"))
            box.setTextFormat(Qt.TextFormat.RichText)
            box.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            box.setText(tr("No browser could be opened. The new version is here: {link}").format(
                link=f'<a href="{release.page_url}">{release.page_url}</a>'
            ))
            box.exec()

    def on_up_to_date(self, manual: bool) -> None:
        if manual:
            QMessageBox.information(
                self.window,
                tr("Check for Updates"),
                tr("MusicHive {version} is the newest version.").format(version=VERSION),
            )

    def on_update_failed(self, message: str, manual: bool) -> None:
        if manual:
            QMessageBox.warning(
                self.window,
                tr("Check for Updates"),
                tr("Could not check for updates: {error}").format(error=message),
            )

    # ----- volume and window title -----

    def on_volume_changed(self, value: int) -> None:
        """The volume slider moved (dragged, clicked, scrolled or by keyboard)."""
        w = self.window
        self.player.set_volume(value)
        if not self.player.casting:  # a TV's volume is not this computer's
            self.settings.setValue("volume", value)
        if w.muteButton.isChecked():
            w.muteButton.setChecked(False)  # changing the volume unmutes
        self.update_volume_ui()
        self.update_mpris()
        if w.volumeSlider.isSliderDown():
            # Show the value next to the cursor while dragging.
            QToolTip.showText(QCursor.pos(), f"{value}%", w.volumeSlider)

    def on_mute_toggled(self, muted: bool) -> None:
        self.player.set_muted(muted)
        self.update_volume_ui()
        self.update_mpris()

    def update_volume_ui(self) -> None:
        """Match the mute button's icon and both tooltips to the volume."""
        w = self.window
        volume = w.volumeSlider.value()
        muted = w.muteButton.isChecked()

        w.volumeSlider.setToolTip(tr("Volume: {volume}%").format(volume=volume))
        if muted:
            key = "muted"
            w.muteButton.setToolTip(tr("Muted ({volume}%) – click to unmute").format(volume=volume))
        else:
            key = "silent" if volume == 0 else "low" if volume <= 50 else "high"
            w.muteButton.setToolTip(tr("Volume: {volume}% – click to mute").format(volume=volume))
        w.muteButton.setIcon(self.volume_icons[key])
        self.mini_player.show_volume(w.muteButton.icon(), w.muteButton.toolTip())

    # ----- MPRIS (desktop widgets) -----

    def mpris_metadata(self) -> dict:
        """What MPRIS shows about the current track."""
        if self.station_id is not None:
            return self.radio_mpris_metadata()
        if self.episode_id is not None:
            return self.episode_mpris_metadata()
        if self.server_song is not None:
            return self.server_song_mpris_metadata()
        row = self.current_index
        info = self.library_model.info(row)
        if info is None or not 0 <= row < len(self.tracks):
            return {"mpris:trackid": ("o", NO_TRACK)}
        metadata = {
            "mpris:trackid": ("o", f"/org/musichive/track/{row}"),
            "xesam:title": ("s", info.title),
            "xesam:url": ("s", file_url(self.tracks[row])),
        }
        duration_ms = self.duration_ms or info.duration_ms or 0
        if duration_ms:
            metadata["mpris:length"] = ("x", duration_ms * 1000)
        if self.mpris_art_url:
            metadata["mpris:artUrl"] = ("s", self.mpris_art_url)
        if info.artist:
            metadata["xesam:artist"] = ("as", [info.artist])
        if info.album_artist:
            metadata["xesam:albumArtist"] = ("as", [info.album_artist])
        if info.album:
            metadata["xesam:album"] = ("s", info.album)
        if info.genre:
            metadata["xesam:genre"] = ("as", [info.genre])
        if info.track_number:
            metadata["xesam:trackNumber"] = ("i", info.track_number)
        if info.disc_number:
            metadata["xesam:discNumber"] = ("i", info.disc_number)
        return metadata

    def update_mpris(self) -> None:
        """Tell the desktop the player's current state."""
        w = self.window
        metadata = self.mpris_metadata()
        self.mpris.set_properties(
            PlaybackStatus=MPRIS_STATUS[self.playback_state],
            LoopStatus=MPRIS_LOOP_STATUS[self.play_order.repeat],
            Shuffle=w.shuffleButton.isChecked(),
            Volume=0.0 if w.muteButton.isChecked() else w.volumeSlider.value() / 100,
            Metadata=metadata,
            CanSeek=metadata["mpris:trackid"][1] != NO_TRACK and self.station_id is None,
        )

    def raise_window(self) -> None:
        w = self.window
        w.setWindowState(w.windowState() & ~Qt.WindowState.WindowMinimized)
        w.show()
        w.raise_()
        w.activateWindow()

    def on_mpris_play(self) -> None:
        if self.playback_state != "playing":
            self.on_play_pause()

    def on_mpris_pause(self) -> None:
        if self.playback_state == "playing":
            self.player.pause()

    def on_mpris_seek(self, position_ms: int) -> None:
        self.player.seek(position_ms)
        self.discord.request_update()

    def on_mpris_loop(self, status: str) -> None:
        for mode, name in MPRIS_LOOP_STATUS.items():
            if name == status:
                self.set_repeat_mode(mode)

    def on_mpris_volume(self, volume: float) -> None:
        self.window.volumeSlider.setValue(round(volume * 100))

    def update_window_title(self, title: str = "", artist: str = "", *more: str) -> None:
        """The window title: "MusicHive", or "MusicHive – Title – Artist" while
        a track is loaded. `more`: the album and such, only for the Nyan Cat check."""
        parts = ["MusicHive"] + [part for part in (title, artist) if part]
        self.window.setWindowTitle(" – ".join(parts))
        self.mini_player.show_track(title, artist)
        # A Nyan Cat song brings out the cat for as long as it plays.
        self.nyan_song = any(NYAN_CAT_NAME.search(part or "") for part in (title, artist, *more))
        self.show_nyan_cat()

    # ----- the library table -----

    def song_tables(self) -> list[tuple[QAbstractItemView, str]]:
        """Every song table, with the setting that holds its layout."""
        w = self.window
        pages = [(page.view, page.header_key) for page in self.group_pages.values()]
        return [
            (w.libraryList, "libraryHeaderState"),
            (w.playlistSongList, "playlistHeaderState"),
            (w.historyList, "historyHeaderState"),
            *pages,
        ]

    def save_table_layouts(self) -> None:
        # Save the sort the user chose, not the one a playlist's settings lend the table.
        fixed = built_in_column(self.playlist_proxy.fixed_key)
        if fixed is not None:
            self.lock_playlist_sorting(None)
        for view, key in self.song_tables():
            self.settings.setValue(key, view.horizontalHeader().saveState())
        if fixed is not None:
            self.lock_playlist_sorting(fixed)

    def edit_table_columns(self) -> None:
        """Open the column window and apply what the user chooses."""
        library = self.loaded_library
        try:
            names = library_db.all_tag_names(library.db_path) if library else []
        except sqlite3.Error:
            names = []
        shown = self.library_model.columns
        shown_keys = {column.key for column in shown}
        available = [column for column in all_columns(names) if column.key not in shown_keys]
        keys = ColumnsDialog(COLUMNS_EDIT_UI_FILE, self.window, shown, available).run()
        if keys is not None and keys != [column.key for column in shown]:
            self.apply_table_columns(keys)

    def apply_table_columns(self, keys: list[str]) -> None:
        """Show these columns in every song table, keeping widths and sorting."""
        before = []
        for view, _key in self.song_tables():
            header = view.horizontalHeader()
            old_columns = view.model().columns
            widths = {
                column.key: view.columnWidth(index) for index, column in enumerate(old_columns)
            }
            section = header.sortIndicatorSection()
            sort_key = old_columns[section].key if 0 <= section < len(old_columns) else None
            before.append((view, widths, sort_key, header.sortIndicatorOrder()))

        columns = columns_from_keys(keys)
        self.load_column_tags(columns)
        self.library_model.set_columns(columns)

        for view, widths, sort_key, order in before:
            view_columns = view.model().columns  # History adds a column of its own
            view_keys = [column.key for column in view_columns]
            for index, column in enumerate(view_columns):
                view.setColumnWidth(index, widths.get(column.key, column.width))
            view.sortByColumn(view_keys.index(sort_key) if sort_key in view_keys else -1, order)

        self.settings.setValue("tableColumns", json.dumps([column.key for column in columns]))
        self.save_table_layouts()
        if self.current_index >= 0:
            self.select_in_table(self.current_index)

    def shown_tag_names(self) -> list[str]:
        """The tags that have a column in the song tables."""
        return [column.tag for column in self.library_model.columns if column.tag]

    def load_column_tags(self, columns) -> None:
        """Read the values of these columns' tags into the loaded tracks."""
        library = self.loaded_library
        if library is None:
            return
        names = [column.tag for column in columns if column.tag]
        try:
            values = library_db.load_tag_values(library.db_path, names)
        except sqlite3.Error:
            values = {}
        for row, path in enumerate(self.tracks):
            self.library_model.info(row).tags = values.get(self.relative_path(path), {})

    def restore_table_layout(self, view=None, key: str = "libraryHeaderState") -> None:
        """Bring back a table's column widths and sort order from the last session."""
        if view is None:
            view = self.window.libraryList
        header = view.horizontalHeader()
        minimum_width = header.minimumSectionSize()  # as set in player.ui
        state = self.settings.value(key)
        if state:
            header.restoreState(state)
            header.setMinimumSectionSize(minimum_width)  # a saved layout has its own
        # Layouts saved by older versions can bring back a column that stretches.
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)

    def display_rows(self) -> list[int]:
        """Library rows in the order the table currently shows them."""
        return self.library_proxy.source_rows()

    def table_index(self, row: int) -> QModelIndex:
        """The table's index for library row `row` (it accounts for sorting)."""
        return self.library_proxy.mapFromSource(self.library_model.index(row, 0))

    def select_in_table(self, row: int, at_top: bool = False) -> None:
        """Highlight library row `row` in the table and scroll it into view.

        `at_top` means the user asked to go there; otherwise (a new track
        started, say) a selection of several songs is left alone.
        """
        index = self.table_index(row)
        view = self.window.libraryList
        if not index.isValid() or (not at_top and self.has_multi_selection(view)):
            return
        view.setCurrentIndex(index)
        hint = (
            QAbstractItemView.ScrollHint.PositionAtTop
            if at_top
            else QAbstractItemView.ScrollHint.EnsureVisible
        )
        view.scrollTo(index, hint)

    @staticmethod
    def has_multi_selection(view) -> bool:
        return len(view.selectionModel().selectedRows()) > 1

    def selected_library_rows(self, source: str) -> list[int]:
        """Library rows selected in a table ("library" or "playlist"), as shown."""
        w = self.window
        if source == "upcoming":
            model = self.queue_model
            return [
                model.library_row(model.index(offset, 0))
                for offset in self.selected_upcoming_offsets()
            ]
        if source == "library":
            view, shown = w.libraryList, self.display_rows()
        elif source in self.group_pages:
            page = self.group_pages[source]
            view, shown = page.view, self.group_display_rows(page)
        elif source == HISTORY_SOURCE:
            view, shown = w.historyList, self.history_display_rows()
        else:
            view, shown = w.playlistSongList, self.playlist_display_rows()
        positions = sorted(index.row() for index in view.selectionModel().selectedRows())
        return [shown[position] for position in positions]

    def select_all_in_table(self) -> None:
        """Ctrl+A: select everything in the list or field that has the keyboard, or
        else every song in the table on screen. (The menu's shortcut takes the keys
        from every widget of the window, so it has to do their job too.)"""
        focus = QApplication.focusWidget()
        if isinstance(focus, QAbstractItemView):
            modes = (
                QAbstractItemView.SelectionMode.ExtendedSelection,
                QAbstractItemView.SelectionMode.MultiSelection,
            )
            if focus.selectionMode() in modes:
                focus.selectAll()
            return  # a list that picks one thing at a time (the side list) has nothing more
        if hasattr(focus, "selectAll"):
            focus.selectAll()  # a text field
            return
        w = self.window
        group_views = [page.view for page in self.group_pages.values()]
        for view in (w.libraryList, w.playlistSongList, w.historyList, *group_views):
            if view.isVisible():
                view.setFocus()
                view.selectAll()

    # ----- play counts and Last.fm -----

    def begin_listening(self) -> None:
        """A track was loaded: start measuring how long it is listened to."""
        self.check_listening()  # settle the previous play first
        library = self.loaded_library
        if self.server_song is not None:
            self.begin_listening_to_server_song()
            return
        info = self.library_model.info(self.current_index)
        if library is None or info is None or not 0 <= self.current_index < len(self.tracks):
            self.listening.reset()
            self.listen_entry = None
            return
        path = self.tracks[self.current_index]
        rel_path = self.relative_path(path)
        self.listen_entry = {
            "db_path": library.db_path,
            "path": path,
            "rel_path": rel_path,
            "artist": info.artist,
            "title": info.title,
            "album": info.album,
            "album_artist": info.album_artist,
            "duration": (info.duration_ms or 0) // 1000,
            "mbids": self.musicbrainz_ids(library.db_path, rel_path),
        }
        self.listening.begin(info.duration_ms or 0, self.playback_state == "playing")

    def begin_listening_to_server_song(self) -> None:
        """A song from the Subsonic server: it is scrobbled like any other, and if the
        library has the same song (by its names, other spellings too), that copy's
        play count and history go up as well."""
        song = self.server_song
        library = self.loaded_library
        row = self.library_row_of(song)
        path = self.tracks[row] if library is not None and 0 <= row < len(self.tracks) else None
        rel_path = self.relative_path(path) if path is not None else None
        self.listen_entry = {
            "db_path": library.db_path if path is not None else None,
            "path": path,
            "rel_path": rel_path,
            "artist": song.artist,
            "title": song.title,
            "album": song.album,
            "album_artist": "",
            "duration": song.duration_s,
            # The library's copy, if it is the same song: its IDs name the recording.
            "mbids": self.musicbrainz_ids(library.db_path, rel_path) if rel_path else {},
        }
        self.listening.begin(song.duration_s * 1000, self.playback_state == "playing")

    @staticmethod
    def musicbrainz_ids(db_path: Path, rel_path: str) -> dict[str, str]:
        """The MusicBrainz IDs a library song's tags have, for ListenBrainz."""
        try:
            return library_db.track_tag_values(db_path, rel_path, list(MBID_FIELDS))
        except sqlite3.Error:
            return {}

    def check_listening(self) -> None:
        """Count the current play if it has been listened to for long enough."""
        if self.listening.check() and self.listen_entry is not None:
            self.count_play(self.listen_entry, self.listening.started_at)

    def count_play(self, entry: dict, started_at: int | None) -> None:
        """A play counts: raise the play count and scrobble it to Last.fm."""
        played_at = time.time()
        db_path, rel_path = entry["db_path"], entry["rel_path"]
        if db_path is not None:  # (a server song the library hasn't got: no count)
            self.db_writes.run(
                lambda: library_db.increment_play_count(db_path, rel_path, played_at, started_at),
                lambda count: self.on_play_counted(entry, count, played_at),
            )

        play = {
            "artist": entry["artist"],
            "title": entry["title"],
            "album": entry["album"],
            "album_artist": entry["album_artist"],
            "duration": entry["duration"],
            "timestamp": started_at or int(time.time()),
            "mbids": entry.get("mbids") or {},
        }
        scrobbling = self.window.actionScrobble.isChecked()
        if scrobbling and entry["artist"] and entry["title"]:  # Last.fm needs both
            self.lastfm.enqueue_scrobble(dict(play))
        self.listenbrainz.enqueue(play)  # if sending to ListenBrainz is on

    def on_play_counted(self, entry: dict, count: int, played_at: float) -> None:
        """The play count was raised in the database: show it, if that library is open."""
        library = self.loaded_library
        if library is None or library.db_path != entry["db_path"]:
            return
        try:
            row = self.tracks.index(entry["path"])
        except ValueError:
            return
        self.library_model.set_play_count(row, count)
        self.library_model.set_last_played(row, played_at)
        self.refresh_history()
        self.update_playlists_using(PLAYS_TAG)
        self.stats_tab.mark_stale()

    def on_player_log_imported(self, plays: list[dict]) -> None:
        """A portable player's .scrobbler.log (Rockbox) was imported for Last.fm: its
        plays count in the library too, matched by artist and title (names written
        another way included). Plays imported before are not in `plays` again."""
        self.listenbrainz.enqueue_many(plays)  # if sending to ListenBrainz is on
        library = self.loaded_library
        if library is None or not plays:
            return
        counted: list[tuple[str, float]] = []
        missing = 0
        for entry in plays:
            row = self.library_match.get(match_key(entry.get("artist", ""), entry.get("title", "")), -1)
            if not 0 <= row < len(self.tracks):
                missing += 1  # (still scrobbled: only the library hasn't got it)
                continue
            # A player that didn't know the time: the play counts, but isn't "last".
            counted.append((self.relative_path(self.tracks[row]), float(entry.get("timestamp") or 0)))
        try:
            totals = library_db.add_plays(library.db_path, counted)
        except sqlite3.Error as error:
            self.show_status(tr("Cannot count the player's plays: {error}").format(error=error))
            return
        rows = self.rows_by_relative_path()
        for rel_path, (count, last_played) in totals.items():
            row = rows.get(rel_path, -1)
            if row >= 0:
                self.library_model.set_play_count(row, count)
                self.library_model.set_last_played(row, last_played)
        if totals:
            self.refresh_history()
            self.update_playlists_using(PLAYS_TAG)
        self.stats_tab.mark_stale()
        message = tr("Player log: %n play(s) counted in your library", "", len(counted))
        if missing:
            message += " · " + tr("%n not in your library", "", missing)
        self.show_status(message)

    def send_now_playing(self) -> None:
        if self.listen_entry is not None and self.playback_state == "playing":
            scrobbling = self.window.actionScrobble.isChecked()
            if scrobbling and self.listen_entry["artist"] and self.listen_entry["title"]:
                self.lastfm.now_playing(self.listen_entry)
            self.listenbrainz.now_playing(self.listen_entry)

    def show_scrobbling_dialog(self) -> None:
        if self._scrobbling_dialog is None:
            w = self.window
            self._scrobbling_dialog = ScrobblingDialog(
                SCROBBLING_UI_FILE,
                self.lastfm,
                self.listenbrainz,
                w,
                self.apply_lastfm_counts,
                self.apply_listenbrainz_counts,
                self.open_secrets_file,
                w.actionScrobble,
                w.actionListenBrainz,
            )
        self._scrobbling_dialog.open_dialog()

    def show_play_history_import(self) -> None:
        if self._history_dialog is None:
            self._history_dialog = PlayHistoryDialog(
                IMPORT_HISTORY_UI_FILE,
                self.lastfm,
                self.listenbrainz,
                self.window,
                self.on_play_history_imported,
            )
        self._history_dialog.open_dialog()

    def show_fix_listens(self) -> None:
        if self._fix_listens_dialog is None:
            self._fix_listens_dialog = FixListensDialog(
                FIX_LISTENS_UI_FILE,
                self.window,
                self.listenbrainz,
                self.library_model,
                lambda: self.loaded_library.db_path if self.loaded_library is not None else None,
                lambda row: self.relative_path(self.tracks[row]),
            )
        self._fix_listens_dialog.open_dialog()

    def show_year_review(self) -> None:
        if self._year_review is None:
            self._year_review = YearReviewDialog(
                YEAR_REVIEW_UI_FILE, self.window, self.stats_tab,
                lambda row: decode_cover(read_track_details(self.tracks[row]).cover),
                self.artist_info.image,
            )
        self._year_review.open_dialog()

    def set_nyan_cat(self, on: bool) -> None:
        self.settings.setValue(NYAN_CAT_KEY, on)
        self.show_nyan_cat()

    def show_nyan_cat(self) -> None:
        """The cat flies when chosen in the View menu, or while a Nyan Cat song plays;
        the menu's choice is left alone, so the cat goes again after that song."""
        if not hasattr(self, "nyan_bars"):
            return
        on = self.window.actionNyanCat.isChecked() or self.nyan_song
        for bar in self.nyan_bars:
            if bar.is_on != on:
                bar.set_on(on)

    def show_song_card(self, row: int) -> None:
        """A song as a picture to share, with how much it has been listened to."""
        info = self.library_model.info(row)
        library = self.loaded_library
        if info is None or library is None or not 0 <= row < len(self.tracks):
            return
        first = None
        try:
            with library_db.connect(library.db_path) as conn:
                found = conn.execute(
                    "SELECT MIN(played_at) FROM play_log WHERE rel_path = ? AND time_known = 1",
                    (self.relative_path(self.tracks[row]),),
                ).fetchone()
            if found and found[0]:
                first = datetime.datetime.fromtimestamp(found[0])
        except (sqlite3.Error, OSError, ValueError):
            pass
        model = self.library_model
        counts = [i.play_count for r in range(model.rowCount()) if (i := model.info(r)) is not None]
        card = SongCard(
            title=info.title, artist=info.artist, album=info.album, year=info.year,
            plays=info.play_count, seconds=info.play_count * (info.duration_ms or 0) // 1000,
            first_played=first,
            added=datetime.datetime.fromtimestamp(info.added_at) if info.added_at else None,
            rank=rank_of(info.play_count, counts),
        )
        if self._song_card is None:
            self._song_card = SongCardDialog(SONG_CARD_UI_FILE, self.window, QIcon(str(APP_ICON_FILE)))
        self._song_card.open_dialog(card, decode_cover(read_track_details(self.tracks[row]).cover))

    def show_link_plays(self, artist: str = "", title: str = "") -> None:
        if self._link_dialog is None:
            self._link_dialog = LinkPlaysDialog(
                LINK_PLAYS_UI_FILE,
                self.window,
                self.library_model,
                lambda: self.loaded_library.db_path if self.loaded_library is not None else None,
                lambda row: self.relative_path(self.tracks[row]),
                self.search_index,
                self.show_new_play_counts,
            )
        self._link_dialog.open_dialog(artist, title)

    def on_play_history_imported(self, result: ImportResult) -> None:
        """Show the new play counts and last plays of the open library's songs."""
        library = self.loaded_library
        if library is not None:
            self.show_new_play_counts(library.db_path, result.songs.get(library.db_path, {}))

    def show_new_play_counts(self, db_path: Path, changed: dict[str, tuple[int, float]]) -> None:
        """Plays were added to a library's log: show its songs' counts and last plays."""
        self.stats_tab.mark_stale()
        library = self.loaded_library
        if library is None or library.db_path != db_path or not changed:
            return
        rows = self.rows_by_relative_path()
        for rel_path, (count, last_played) in changed.items():
            row = rows.get(rel_path, -1)
            if row >= 0:
                self.library_model.set_play_count(row, count)
                self.library_model.set_last_played(row, last_played)
        self.refresh_history()
        self.update_playlists_using(PLAYS_TAG)

    def apply_lastfm_counts(self, counts: dict) -> tuple[int, int]:
        """Put Last.fm's play counts into every library. Returns (songs, libraries)."""
        updated = 0
        libraries = 0
        for library in library_db.list_libraries():
            try:
                changed = library_db.apply_lastfm_counts(library.db_path, counts)
            except sqlite3.Error:
                continue
            if changed:
                updated += changed
                libraries += 1
        self.reload_play_counts()
        return updated, libraries

    def apply_listenbrainz_counts(self, listens: list) -> tuple[int, int]:
        """Put ListenBrainz's play counts into every library. Returns (songs, libraries)."""
        updated = 0
        libraries = 0
        for library in library_db.list_libraries():
            try:
                changed = library_db.apply_listen_counts(library.db_path, listens)
            except sqlite3.Error:
                continue
            if changed:
                updated += changed
                libraries += 1
        self.reload_play_counts()
        return updated, libraries

    def reload_play_counts(self) -> None:
        """Refresh the Plays column from the database, without touching playback."""
        library = self.loaded_library
        if library is None:
            return
        try:
            stored = library_db.load_play_counts(library.db_path)
        except sqlite3.Error:
            return
        self.library_model.set_all_play_counts(
            [stored.get(self.relative_path(path), 0) for path in self.tracks]
        )
        self.update_playlists_using(PLAYS_TAG)


    # ----- Discord -----

    def build_discord_activity(self) -> dict | None:
        """What Discord should show right now, or None to show nothing."""
        song = self.server_song
        if song is not None:
            if not self.discord_active:
                return None
            return make_activity(
                title=song.title,
                artist=song.artist,
                album=song.album,
                audio_format="",
                position_ms=self.position_ms,
                duration_ms=self.duration_ms or song.duration_s * 1000,
                paused=self.playback_state == "paused",
                cover_url="",
            )
        if self.discord_active and self.station_id is not None:
            station = self.radio.store.station(self.station_id)
            if station is None:
                return None
            artist, song = split_title(self.radio_title)
            cover_url = ""
            if self.discord.is_ready and self.station_cover_key():
                cover_url = self.discord_covers.link_for(
                    self.radio.logo_file(station.id), self.station_cover_key(), is_image=True
                )
            return make_activity(
                title=song or self.radio_title or station.name,
                artist=artist or station.name,
                album=tr("Radio: {name}").format(name=station.name),
                audio_format="",
                position_ms=self.position_ms,
                duration_ms=0,
                paused=self.playback_state == "paused",
                cover_url=cover_url,
            )
        if self.discord_active and self.episode_id is not None:
            episode = self.podcasts.store.episode(self.episode_id)
            podcast = self.podcasts.store.podcast(episode.podcast_id) if episode else None
            if episode is None or podcast is None:
                return None
            cover_url = ""
            if self.discord.is_ready:  # nothing is uploaded while Discord isn't running
                cover_url = self.discord_covers.link_for(
                    self.podcasts.cover_file(podcast.id), self.episode_cover_key(), is_image=True
                )
            return make_activity(
                title=episode.title,
                artist=podcast.title,
                album=tr("Podcast"),
                audio_format="",
                position_ms=self.position_ms,
                duration_ms=self.duration_ms or episode.duration_ms,
                paused=self.playback_state == "paused",
                cover_url=cover_url,
            )
        if not self.discord_active or self.current_index < 0:
            return None
        info = self.library_model.info(self.current_index)
        if info is None:
            return None
        cover_url = ""
        if self.discord.is_ready:  # nothing is uploaded while Discord isn't running
            cover_url = self.discord_covers.link_for(
                self.tracks[self.current_index], info.cover_key
            )
            self.preupload_discord_covers()
        return make_activity(
            title=info.title,
            artist=info.artist,
            album=info.album_line,
            audio_format=self.track_audio_format,
            position_ms=self.position_ms,
            duration_ms=self.duration_ms or info.duration_ms or 0,
            paused=self.playback_state == "paused",
            cover_url=cover_url,
        )

    def preupload_discord_covers(self) -> None:
        """Upload the next tracks' covers, so they are ready when those tracks start."""
        for row in self.play_order.upcoming_rows()[1 : 1 + DISCORD_PREUPLOAD_COUNT]:
            info = self.library_model.info(row)
            if info is not None:
                self.discord_covers.link_for(self.tracks[row], info.cover_key)

    def on_discord_cover_uploaded(self, cover_key: str) -> None:
        if self.station_id is not None:
            if cover_key == self.station_cover_key():
                self.discord.request_update()
            return
        if self.episode_id is not None:
            if cover_key == self.episode_cover_key():
                self.discord.request_update()
            return
        info = self.library_model.info(self.current_index)
        if info is not None and info.cover_key == cover_key:
            self.discord.request_update()

    def episode_cover_key(self) -> str:
        """Names the playing episode's podcast cover for the Discord uploads ("" for none).
        It changes when the podcast gets a new cover, so the new one is uploaded."""
        episode = self.podcasts.store.episode(self.episode_id) if self.episode_id else None
        if episode is None or not self.podcasts.cover_file(episode.podcast_id).is_file():
            return ""
        return f"podcast:{episode.podcast_id}:{self.podcasts.store.cover_url(episode.podcast_id)}"

    def on_discord_toggled(self, enabled: bool) -> None:
        self.settings.setValue("discordPresence", enabled)
        self.discord.set_enabled(enabled)
        self.show_status(tr("Discord Rich Presence on") if enabled else tr("Discord Rich Presence off"))


    # ----- track info panel -----

    def update_track_info(self, track: Path) -> None:
        """Fill the track info panel from the file that just started playing."""
        details = read_track_details(track)
        w = self.window
        self.track_title.set_text(details.title)
        w.trackInfoTitle.ensurePolished()  # its text colour is needed for the links
        link = lambda text, field: self.track_info_link(text, field)
        w.trackInfoTitle.setText(link(details.title, "title"))
        artist, album_artist = link(details.artist, "artist"), link(details.album_artist, "album_artist")
        w.trackInfoArtistAlbumArtist.setText(
            f"{artist} ({album_artist})" if artist and album_artist else artist or album_artist
        )
        album, year = link(details.album, "album"), link(details.year, "year")
        w.trackInfoAlbumYear.setText(
            f"{album} ({year})" if album and year else album or (f"({year})" if year else "")
        )
        self.track_audio_format = details.audio_format
        # Rich text, like the other labels here: a selectable plain label loses
        # its stylesheet colour and size once it is clicked.
        w.trackInfoFile.setText(
            f'<span style="color: {theme.dimmed_text_on_panel()}; font-size: 8pt">'
            f"{html.escape(details.audio_format)}</span>"
            if details.audio_format
            else ""
        )
        self.update_window_title(details.title, details.artist, details.album, details.album_artist)
        cover = decode_cover(details.cover)
        self.set_visualiser_cover(cover)
        self.full_cover_data = details.cover if cover is not None else None
        self.mpris_art_url = cover_file_url(details.cover) if details.cover else ""
        self.lyrics_view.set_lyrics(details.lyrics)
        self.lyrics_view.set_position(self.position_ms)
        self.cast_screen.lyrics.set_lyrics(details.lyrics)
        self.current_lyrics = details.lyrics
        self.cast_screen.lyrics.set_position(self.position_ms)
        self.adopt_file_rating(details.rating)
        self.show_current_rating()
        self.cover_view.set_image(cover)

    def adopt_file_rating(self, rating: int) -> None:
        """Use the rating found in the file that started, if another program changed it."""
        library = self.loaded_library
        info = self.library_model.info(self.current_index)
        if library is None or info is None or not rating or rating == info.rating:
            return
        self.library_model.set_rating(self.current_index, rating)
        try:
            path = self.relative_path(self.tracks[self.current_index])
            library_db.set_rating(library.db_path, path, rating)
        except sqlite3.Error:
            pass  # the next rescan reads it from the file again
        self.update_playlists_using("rating")

    def update_playlists_using(self, tag: str) -> None:
        """A rating or play count changed: auto-playlists with a rule on it must look again."""
        for key in [key for key in self.auto_playlist_cache if f'"tag": "{tag}"' in key]:
            del self.auto_playlist_cache[key]
        store = self.playlist_store
        if store is None:
            return
        for name in {self.current_playlist, self.play_source} - {None}:
            playlist = store.load(name)
            if playlist.is_auto and any(rule["tag"] == tag for rule in playlist.rules):
                self.playlist_edited(name)

    def show_current_rating(self) -> None:
        info = self.library_model.info(self.current_index)
        self.rating_stars.set_rating(info.rating if info else 0, enabled=info is not None)

    def on_track_rated(self, rating: int) -> None:
        """The user clicked a star: save the rating of the playing track."""
        library = self.loaded_library
        info = self.library_model.info(self.current_index)
        if library is None or info is None:
            return
        path = self.relative_path(self.tracks[self.current_index])
        try:
            library_db.set_rating(library.db_path, path, rating)
        except sqlite3.Error as error:
            self.show_status(tr("Cannot save the rating: {error}").format(error=error))
            return
        self.library_model.set_rating(self.current_index, rating)
        self.show_current_rating()
        self.tag_writer.write_rating(self.tracks[self.current_index], rating)
        self.update_playlists_using("rating")
        if rating:
            self.show_status(tr("Rated '{title}' %n star(s)", "", rating).format(title=info.title))
        else:
            self.show_status(tr("Cleared the rating of '{title}'").format(title=info.title))

    def on_rating_write_failed(self, file_name: str, message: str) -> None:
        self.show_status(tr("Could not write the rating to {file_name}: {message}").format(
            file_name=file_name,
            message=message,
        ))

    def show_full_cover(self) -> None:
        """Open the playing track's cover at its full resolution."""
        data = self.full_cover_data
        image = QImage.fromData(data) if data else None
        if image is None or image.isNull():
            return
        if self.cover_window is None:
            self.cover_window = load_dialog(COVER_WINDOW_UI_FILE, self.window)
            label = self.cover_window.coverWindowImage
            label.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            label.customContextMenuRequested.connect(self.show_cover_window_menu)
            # The full-size picture is only kept while the window is open.
            self.cover_window.finished.connect(lambda _result: label.clear())
        window = self.cover_window
        # What the window keeps showing, even after the song changes.
        self.shown_cover = (data, self.cover_file_name())
        title = self.track_title.text()
        window.setWindowTitle(f"{title} – {image.width()} × {image.height()}")

        # One pixel of the image on one pixel of the screen, also on HiDPI screens.
        ratio = window.devicePixelRatioF()
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(ratio)
        window.coverWindowImage.setPixmap(pixmap)

        # A cover bigger than the screen can be scrolled.
        screen = window.screen().availableGeometry()
        window.resize(
            min(round(image.width() / ratio), int(screen.width() * 0.9)),
            min(round(image.height() / ratio), int(screen.height() * 0.9)),
        )
        window.show()
        window.raise_()
        window.activateWindow()

    def cover_file_name(self) -> str:
        """A file name, without extension, for the playing track's cover."""
        info = self.library_model.info(self.current_index)
        name = (info.album or info.title) if info is not None else ""
        return name.replace("/", "-") or "cover"

    def show_cover_window_menu(self, pos) -> None:
        """Right-click menu of the large cover window."""
        data, name = self.shown_cover
        label = self.cover_window.coverWindowImage
        menu = QMenu(label)
        add = self.add_menu_item
        add(menu, tr("Save image…"), "save_image", lambda: self.save_cover(data, name))
        add(menu, tr("Copy image"), "copy", lambda: self.copy_cover(data))
        menu.exec(label.mapToGlobal(pos))

    def save_cover(self, data: bytes, name: str) -> None:
        """Save a cover exactly as it is stored, so it loses no quality."""
        if data.startswith(b"\x89PNG"):
            extension, kind = "png", tr("PNG image")
        elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            extension, kind = "webp", tr("WebP image")
        else:
            extension, kind = "jpg", tr("JPEG image")
        start_dir = Path(QStandardPaths.writableLocation(QStandardPaths.PicturesLocation))
        chosen, _filter = QFileDialog.getSaveFileName(
            self.window, tr("Save image"), str(start_dir / f"{name}.{extension}"), f"{kind} (*.{extension})"
        )
        if not chosen:
            return
        file = Path(chosen)
        if file.suffix.lower().lstrip(".") != extension:
            file = file.with_name(f"{file.name}.{extension}")
        try:
            file.write_bytes(data)
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot save image"), str(error))
            return
        self.show_status(tr("Image saved as {name}").format(name=file.name))

    def track_info_link(self, text: str, field: str) -> str:
        """A link that looks like the label's normal text ("" if there is no text)."""
        if not text:
            return ""
        color = theme.colour(theme.TEXT)  # the label's palette may not have the stylesheet's colour
        style = f"color: {color}; text-decoration: none"
        return f'<a href="{field}" style="{style}">{html.escape(text)}</a>'

    def on_track_info_link(self, field: str) -> None:
        """A label of the track info panel was clicked: go to what it names."""
        self.go_to(self.current_index, field)

    def clear_track_info(self) -> None:
        w = self.window
        for label in (
            w.trackInfoTitle,
            w.trackInfoArtistAlbumArtist,
            w.trackInfoAlbumYear,
            w.trackInfoFile,
        ):
            label.clear()
        self.set_visualiser_cover(None)
        self.full_cover_data = None
        self.track_audio_format = ""
        self.mpris_art_url = ""
        self.lyrics_view.set_lyrics("")
        self.cast_screen.lyrics.set_lyrics("")
        self.current_lyrics = ""
        self.rating_stars.set_rating(0, enabled=False)
        self.cover_view.set_image(None)
        self.update_window_title()

    def show_nothing_playing(self) -> None:
        """Nothing is playing: reset the now-playing label, the info panel and Discord."""
        self.track_title.set_text(tr("Nothing playing"))
        self.clear_track_info()
        self.discord_active = False
        self.discord.request_update()
        self.update_mpris()

    # ----- play order, shuffle and repeat -----

    def refresh_upcoming(self, keep_scroll: bool = False) -> None:
        """Show the playing track and the ones after it in the Upcoming list.

        With `keep_scroll`, the list stays where it was scrolled to (used when
        the user edits the queue); otherwise it goes back to the top.
        """
        view = self.window.upcomingList
        scroll_bar = view.verticalScrollBar()
        scroll = scroll_bar.value()

        self.queue_model.set_rows(
            self.play_order.upcoming_rows(),
            self.play_order.stop_after_offset(),
            self.play_order.upcoming_guests(),
            self.play_order.upcoming_placeholders(),
        )
        self.update_stop_after_action()
        self.update_gapless_next()
        self.party.changed()
        QTimer.singleShot(0, self.auto_dj_check)  # the queue may have run dry
        if self.queue_model.rowCount() > 0:
            # The playing track is always the first row of the Upcoming list.
            view.setCurrentIndex(self.queue_model.index(0, 0))

        if keep_scroll:
            QTimer.singleShot(0, lambda: scroll_bar.setValue(scroll))
        else:
            view.scrollToTop()

    def update_stop_after_action(self) -> None:
        """Make the Playback menu's item match the playing track's stop marker."""
        action = self.window.actionStopAfterCurrentSong
        action.setEnabled(bool(self.play_order.upcoming_rows()))
        action.setChecked(self.play_order.stop_after_offset() == 0)
        album_end = self.album_end_offset()
        album_action = self.window.actionStopAfterAlbum
        album_action.setEnabled(album_end >= 0)
        album_action.setChecked(album_end >= 0 and self.play_order.stop_after_offset() == album_end)

    def album_end_offset(self) -> int:
        """How far down the Upcoming list the playing song's album ends: the last of
        the songs that follow it from the same album. -1 if no album is playing."""
        rows = self.play_order.upcoming_rows()
        album = self.album_key(rows[0]) if rows else ""
        if not album:
            return -1
        end = 0
        for offset, row in enumerate(rows[1:], start=1):
            if not 0 <= row < len(self.tracks) or self.album_key(row) != album:
                break
            end = offset
        return end

    # ----- Tap to Sync, in the tag editor -----

    def playing_library_path(self) -> Path | None:
        """The library song playing (or paused), or None if it is something else."""
        if self.episode_id is not None or self.station_id is not None or self.server_song is not None:
            return None
        if not 0 <= self.current_index < len(self.tracks):
            return None
        return self.tracks[self.current_index]

    def play_for_lyrics_sync(self, path: Path) -> None:
        """Play a song from its start, for tapping in its lyrics' timing."""
        if self.playing_library_path() == path:
            self.player.seek(0)
            if self.playback_state != "playing":
                self.player.play()
        elif path in self.tracks:
            self.play_now(self.tracks.index(path))

    def lyrics_sync_position(self, path: Path) -> int | None:
        if self.playing_library_path() != path or self.playback_state != "playing":
            return None
        return self.player.position_now()

    def lyrics_sync_seek(self, path: Path, position_ms: int) -> None:
        if self.playing_library_path() == path:
            self.player.seek(position_ms)

    def toggle_stop_after_album(self) -> None:
        """End playback after the playing album's last song in the Upcoming list."""
        offset = self.album_end_offset()
        if offset < 0:
            return
        if self.play_order.stop_after_offset() == offset:
            self.play_order.toggle_stop_after(offset)  # unmark it
            enabled = False
        else:
            enabled = self.play_order.toggle_stop_after(offset)  # moves any other mark here
        self.refresh_upcoming(keep_scroll=True)
        if enabled:
            self.show_status(tr("Playback will end after this album"))
        else:
            self.show_status(tr("Playback will no longer end after this album"))

    def reset_play_order(self) -> None:
        """Nothing is playing: start a fresh play order for the current tracks."""
        self.current_index = -1
        self.play_order.reset(len(self.tracks))
        self.refresh_upcoming()

    def on_shuffle_toggled(self, enabled: bool) -> None:
        self.window.shuffleButton.setIcon(self.shuffle_icons[enabled])
        self.play_order.set_shuffle(enabled)
        self.settings.setValue("shuffle", enabled)
        self.refresh_upcoming()
        self.show_status(tr("Shuffle on") if enabled else tr("Shuffle off"))
        self.update_mpris()

    def set_smart_shuffle(self, enabled: bool) -> None:
        """Settings, Playback: spread out songs of one artist or album when shuffling."""
        self.play_order.smart_shuffle = enabled
        self.settings.setValue("smartShuffle", enabled)
        if self.play_order.shuffle:  # shuffle what comes next again, the new way
            self.play_order.reshuffle()
            self.refresh_upcoming()
        self.show_status(tr("Smart shuffle on") if enabled else tr("Smart shuffle off"))

    # ----- albums that play in order -----

    def follows_in_album(self, first: int, second: int) -> bool:
        """Whether `second` is the track right after `first` on the same album
        (the next number, or track 1 of the next disc)."""
        if first < 0 or second < 0 or first == second:
            return False
        key = self.album_key(first)
        if not key or key != self.album_key(second):
            return False
        a, b = self.library_model.info(first), self.library_model.info(second)
        if a.track_number is None or b.track_number is None:
            return False
        disc_a, disc_b = a.disc_number or 1, b.disc_number or 1
        return (disc_b == disc_a and b.track_number == a.track_number + 1) or (
            disc_b == disc_a + 1 and b.track_number == 1
        )

    def album_gain_of(self, track: Path) -> tuple[float, float | None] | None:
        """For the player: one volume for the song's album, if that setting is on
        and the album plays in order around it; None for the song's own volume."""
        library = self.loaded_library
        if library is None or self.away_from_music:
            return None
        if not load_sound_settings(self.settings).album_volume:
            return None
        row = self.play_order.current_row
        if row < 0 or row >= len(self.tracks) or self.tracks[row] != track:
            return None  # not the song the play order is on (it is being put back)
        if not (
            self.follows_in_album(self.play_order.previous_row, row)
            or self.follows_in_album(row, self.play_order.next_row)
        ):
            return None
        album = self.album_key(row)
        key = (str(library.db_path), album)  # the same album name may be in two libraries
        if key not in self.album_gains:
            rows = [r for r in range(len(self.tracks)) if self.album_key(r) == album]
            try:
                tags = library_db.load_tag_values(library.db_path, ALL_GAIN_TAGS)
            except sqlite3.Error:
                return None
            self.album_gains[key] = album_gain([
                (tags.get(self.relative_path(self.tracks[r]), {}), self.library_model.info(r).duration_ms)
                for r in rows
            ])
        return self.album_gains[key]

    def shuffle_group(self, row: int) -> tuple[str, str]:
        """A song's (artist, album), for smart shuffle; "" for what is unknown."""
        info = self.library_model.info(row)
        if info is None:
            return "", ""
        artist = (info.artist or info.album_artist or "").strip().casefold()
        return artist, (info.album or "").strip().casefold()

    def cycle_repeat(self) -> None:
        """Repeat button: off -> all -> one -> off."""
        modes = PlayOrder.REPEAT_MODES
        self.set_repeat_mode(modes[(modes.index(self.play_order.repeat) + 1) % len(modes)])

    def set_repeat_mode(self, mode: str) -> None:
        self.play_order.set_repeat(mode)
        self.settings.setValue("repeat", mode)
        self.update_gapless_next()
        self.update_repeat_button()
        self.show_status(tr(REPEAT_STATUS[mode]))
        self.update_mpris()

    def update_repeat_button(self) -> None:
        """Make the repeat button show the current mode."""
        button = self.window.repeatButton
        mode = self.play_order.repeat
        button.setChecked(mode != "off")
        button.setIcon(self.repeat_icons[mode])
        button.setToolTip(tr(REPEAT_STATUS[mode]))
        self.window.actionRepeat.setChecked(mode != "off")
        if self.settings_window is not None:
            self.settings_window.playbackRepeat.setCurrentIndex(PlayOrder.REPEAT_MODES.index(mode))

    # ----- right-click menu -----

    def add_menu_item(self, target, label, icon_key, callback, enabled=True, tip=""):
        """Add one entry to a right-click menu."""
        action = target.addAction(self.menu_icons.get(icon_key, QIcon()), label)
        action.setEnabled(enabled)
        if tip:
            action.setToolTip(tip)
        action.triggered.connect(lambda _checked=False: callback())
        return action

    def add_playlist_submenu(self, menu: QMenu, rows: list[int], several: str = "") -> None:
        """The "Add to playlist" entry of a right-click menu."""
        names = self.playlist_store.names() if self.playlist_store else []
        submenu = menu.addMenu(self.menu_icons["add_to_playlist"], tr("Add to playlist{several}").format(
            several=several,
        ))
        submenu.setToolTipsVisible(True)
        for name in names:
            locked = self.side_model.is_locked(name)
            self.add_menu_item(
                submenu, name.replace("&", "&&"), None,
                lambda n=name: self.add_to_playlist(n, rows),
                enabled=not locked,
                tip=tr("This playlist is locked") if locked else "",
            )
        if names:
            submenu.addSeparator()
        self.add_menu_item(
            submenu, tr("New playlist…"), None,
            lambda: self.new_playlist(add_rows=rows),
            enabled=self.playlist_store is not None,
        )

    def add_go_to_submenu(self, menu: QMenu, row: int, info) -> None:
        """The "Go to" entry of a right-click menu."""
        go_menu = menu.addMenu(self.menu_icons["go_to"], tr("Go to"))
        go_menu.setToolTipsVisible(True)
        for label, field in GO_TO_FIELDS:
            # A main genre comes from the genre (see genre_groups): there is one if there is that.
            has_value = field == "title" or bool(getattr(info, "genre" if field == "main_genre" else field))
            self.add_menu_item(
                go_menu, tr(label), None, lambda f=field: self.go_to(row, f),
                enabled=has_value,
                tip="" if has_value else tr("This song has no such tag (rescan to read new ones)"),
            )
        if self.subsonic.configured:
            go_menu.addSeparator()
            server_menu = go_menu.addMenu(asset_icon("circle-letter-s"), tr("On Subsonic"))
            for label, field in SUBSONIC_LOOKUPS:
                text = self.subsonic_lookup_text(info, field)
                self.add_menu_item(
                    server_menu, tr(label), None, lambda t=text: self.search_subsonic(t),
                    enabled=bool(text),
                    tip=tr("Search the server for “{text}”").format(text=text) if text
                    else tr("This song has no such tag (rescan to read new ones)"),
                )

    @staticmethod
    def subsonic_lookup_text(info, field: str) -> str:
        """What Go to › On Subsonic searches for. A title or an album goes with its
        artist, so that a common name ("Intro", "Greatest Hits") finds this one."""
        artist = (info.artist or "").strip()
        if field == "title":
            title = (info.title or "").strip()
            return f"{artist} {title}".strip() if title else ""
        if field == "album":
            album = (info.album or "").strip()
            owner = (info.album_artist or "").strip() or artist
            return f"{owner} {album}".strip() if album else ""
        return artist

    def search_subsonic(self, text: str) -> None:
        """Open the Subsonic tab and search the server for `text`."""
        w = self.window
        self.tab_search["subsonic"] = text
        w.podcastsTab.setCurrentWidget(w.subsonicTab)  # (shows the text in the search field)
        w.subsonicSearch.setText(text)
        self.subsonic_tab.search()

    def show_playing_track_menu(self, widget, pos) -> None:
        """Right-click menu of the track info panel: about the song playing now."""
        row = self.current_index
        info = self.library_model.info(row)
        if info is None or not 0 <= row < len(self.tracks):
            return
        window = self.window
        menu = QMenu(window)  # not the label: its stylesheet would make the menu see-through
        menu.setToolTipsVisible(True)
        add = self.add_menu_item

        if widget is window.trackInfoCoverImg:
            data = self.full_cover_data
            add(
                menu, tr("Copy image"), "copy", lambda: self.copy_cover(data),
                enabled=data is not None,
                tip="" if data is not None else tr("This song has no cover"),
            )
            name = self.cover_file_name()
            add(
                menu, tr("Save image…"), "save_image", lambda: self.save_cover(data, name),
                enabled=data is not None,
                tip="" if data is not None else tr("This song has no cover"),
            )
        else:
            plain = QTextDocumentFragment.fromHtml(widget.text()).toPlainText()
            text = widget.selectedText() if widget.hasSelectedText() else plain
            add(menu, tr("Copy text"), "copy", lambda: self.copy_text(text, tr("Text copied")), enabled=bool(text))
        add(menu, tr("Copy song"), "copy", lambda: self.copy_rows([row]))
        menu.addSeparator()

        add(menu, tr("Play next"), "play_next", lambda: self.queue_tracks([row], play_next=True))
        add(menu, tr("Add to queue"), "add_to_queue", lambda: self.queue_tracks([row], play_next=False))
        add(menu, tr("Add to end of queue"), "add_to_end", lambda: self.queue_tracks([row], at_end=True))
        self.add_playlist_submenu(menu, [row])
        menu.addSeparator()

        scanning = self.scan_task is not None
        add(
            menu, tr("Edit…"), "edit", lambda: self.edit_tags([row]),
            enabled=not scanning,
            tip=tr("Wait for the scan to finish") if scanning else "",
        )
        self.add_go_to_submenu(menu, row, info)
        add(menu, tr("Show in File Manager"), "show_in_files",
            lambda: self.show_in_file_manager([self.tracks[row]]))
        add(menu, tr("Share Song Card…"), "song_card", lambda: self.show_song_card(row))
        menu.addSeparator()

        marked = self.play_order.stop_after_offset() == 0
        add(
            menu,
            tr("Don't end playback after song") if marked else tr("End playback after song"),
            "end_after",
            lambda: self.toggle_stop_after(0),
        )
        album_end = self.album_end_offset()
        if album_end >= 0:
            album_marked = self.play_order.stop_after_offset() == album_end
            add(
                menu,
                tr("Don't end playback after album") if album_marked
                else tr("End playback after album"),
                "end_after",
                lambda: self.toggle_stop_after_album(),
            )
        menu.exec(widget.mapToGlobal(pos))

    def copy_cover(self, data: bytes | None) -> None:
        """Copy a cover at its full size, decoded just for this."""
        image = QImage.fromData(data) if data else QImage()
        if image.isNull():
            return
        QApplication.clipboard().setImage(image)
        self.show_status(tr("Image copied"))

    def show_lyrics_menu(self, pos) -> None:
        """Right-click menu of the lyrics."""
        view = self.window.nowPlayingLyrics
        lyrics = self.lyrics_view.text
        if not lyrics:
            return
        item = view.itemAt(pos)
        line = item.text().strip() if item is not None else ""
        menu = QMenu(view)
        add = self.add_menu_item
        add(menu, tr("Copy line"), "copy", lambda: self.copy_text(line, tr("Line copied")), enabled=bool(line))
        add(menu, tr("Copy all lyrics"), "copy", lambda: self.copy_text(lyrics, tr("Lyrics copied")))
        menu.exec(view.viewport().mapToGlobal(pos))

    def shows_normal_playlist(self) -> bool:
        """True if the playlist on screen is a normal one: any of its songs can be removed."""
        name = self.current_playlist
        return name is not None and not self.is_auto_playlist(name)

    def added_by_hand(self, rows: list[int]) -> list[int]:
        """Those of these library rows that were added by hand to the playlist on screen."""
        if self.playlist_store is None or self.current_playlist is None:
            return []
        added = set(self.playlist_store.load(self.current_playlist).tracks)
        return [row for row in rows if self.relative_path(self.tracks[row]) in added]

    def show_empty_list_menu(self, view, pos, source: str) -> None:
        """Right-click on the empty part of a song list."""
        menu = QMenu(view)
        menu.setToolTipsVisible(True)
        add = self.add_menu_item
        pasted = bool(self.clipboard_rows())
        paste_tip = "" if pasted else tr(NOTHING_TO_PASTE)
        if source == "upcoming":
            add(menu, tr("Paste"), "paste", lambda: self.paste_into("upcoming"), enabled=pasted, tip=paste_tip)
        elif source == "playlist" and self.current_playlist is not None:
            locked = self.side_model.is_locked(self.current_playlist)
            add(
                menu, tr("Paste"), "paste", lambda: self.paste_into("playlist"),
                enabled=pasted and not locked,
                tip=tr("This playlist is locked") if locked else paste_tip,
            )
        add(menu, tr("Select all"), "select_all", view.selectAll, enabled=view.model().rowCount() > 0)
        menu.exec(view.viewport().mapToGlobal(pos))

    def show_track_menu(self, view, pos, source: str) -> None:
        """Right-click menu for a song. `source` is "library", "upcoming", "playlist",
        "artist", "album" or "history"."""
        index = view.indexAt(pos)
        if not index.isValid():
            self.show_empty_list_menu(view, pos, source)
            return
        context = None  # the songs that follow when this one is played from here
        group = None  # the artist or album it is played from
        if source in self.group_pages:
            offset = -1
            page = self.group_pages[source]
            row = page.tracks.library_row(page.proxy.mapToSource(index).row())
            context = self.group_display_rows(page)
            group = source
        elif source == HISTORY_SOURCE:
            offset = -1
            row = self.history_tracks.library_row(self.history_proxy.mapToSource(index).row())
            context = self.history_display_rows()
            group = source
        elif source == "upcoming":
            offset = index.row()  # places down the Upcoming list (0 = playing)
            row = self.queue_model.library_row(index)
        elif source == "playlist":
            offset = -1
            playlist_row = self.playlist_proxy.mapToSource(index).row()
            row = self.playlist_tracks.library_row(playlist_row)
            context = self.playlist_display_rows()
        else:
            offset = -1
            row = self.library_proxy.mapToSource(index).row()
        info = self.library_model.info(row)
        if info is None or not 0 <= row < len(self.tracks):
            return

        # Actions apply to the whole selection if the click was inside it.
        selected = self.selected_library_rows(source)
        rows = selected if row in selected else [row]
        several = tr(" (%n song(s))", "", len(rows)) if len(rows) > 1 else ""

        scanning = self.scan_task is not None
        menu = QMenu(view)
        menu.setToolTipsVisible(True)

        add = self.add_menu_item
        add(menu, tr("Play now"), "play_now", lambda: self.play_now(row, offset, context, group))
        add(
            menu, tr("Play next{several}").format(several=several), "play_next",
            lambda: self.queue_tracks(rows, play_next=True),
        )
        add(
            menu, tr("Add to queue{several}").format(several=several), "add_to_queue",
            lambda: self.queue_tracks(rows, play_next=False),
        )
        add(
            menu, tr("Add to end of queue{several}").format(several=several), "add_to_end",
            lambda: self.queue_tracks(rows, at_end=True),
        )
        self.add_playlist_submenu(menu, rows, several)
        menu.addSeparator()

        # Hidden where it can never apply; greyed out while it temporarily cannot.
        in_playlist = source == "playlist" and self.shows_normal_playlist()
        in_auto_playlist = source == "playlist" and not in_playlist
        by_hand = self.added_by_hand(rows) if in_auto_playlist else []
        locked = in_playlist and self.side_model.is_locked(self.current_playlist)
        lock_tip = tr("This playlist is locked") if locked else ""
        offsets = self.selected_upcoming_offsets() if source == "upcoming" else []
        removable = [o for o in (offsets if offset in offsets else [offset]) if o > 0]
        removable_count = tr(" (%n song(s))", "", len(removable)) if len(removable) > 1 else ""
        pasted = bool(self.clipboard_rows())
        paste_tip = "" if pasted else tr(NOTHING_TO_PASTE)

        if in_playlist:
            add(menu, tr("Cut{several}").format(
                several=several,
            ), "cut", lambda: self.cut_songs(rows), enabled=not locked, tip=lock_tip)
        elif source == "upcoming":
            add(
                menu, tr("Cut{removable_count}").format(removable_count=removable_count), "cut",
                lambda: self.cut_from_upcoming(removable),
                enabled=bool(removable),
                tip="" if removable else tr("The playing song cannot be removed"),
            )
        add(menu, tr("Copy{several}").format(several=several), "copy", lambda: self.copy_rows(rows))
        if in_playlist or in_auto_playlist:
            add(
                menu, tr("Paste"), "paste", lambda: self.paste_into("playlist", before=row),
                enabled=pasted and not locked, tip=lock_tip or paste_tip,
            )
        elif source == "upcoming":
            add(menu, tr("Paste"), "paste", lambda: self.paste_into("upcoming"), enabled=pasted, tip=paste_tip)
        select_all = add(menu, tr("Select all"), "select_all", view.selectAll)
        menu.addSeparator()

        add(
            menu, tr("Edit…{several}").format(several=several), "edit",
            lambda: self.edit_tags(rows, self.track_menu_neighbours(source, context)),
            enabled=not scanning,
            tip=tr("Wait for the scan to finish") if scanning else "",
        )
        self.add_go_to_submenu(menu, row, info)
        add(
            menu, tr("Show in File Manager{several}").format(several=several), "show_in_files",
            lambda: self.show_in_file_manager([self.tracks[r] for r in rows]),
        )
        add(menu, tr("Share Song Card…"), "song_card", lambda: self.show_song_card(row))
        menu.addSeparator()

        if source == "upcoming":
            marked = self.play_order.stop_after_offset() == offset
            add(
                menu,
                tr("Don't end playback after song") if marked else tr("End playback after song"),
                "end_after",
                lambda: self.toggle_stop_after(offset),
            )
            add(
                menu, tr("Remove from upcoming{removable_count}").format(
                    removable_count=removable_count,
                ), "remove_from_upcoming",
                lambda: self.remove_from_upcoming(removable),
                enabled=bool(removable),
                tip="" if removable else tr("The playing song cannot be removed"),
            )
        if in_playlist:
            add(
                menu, tr("Remove from playlist{several}").format(
                    several=several,
                ), "delete_from_playlist",
                lambda: self.remove_from_playlist(rows),
                enabled=not locked, tip=lock_tip,
            )
        elif by_hand:
            add(
                menu, tr("Remove %n added song(s)", "", len(by_hand)), "delete_from_playlist",
                lambda: self.remove_from_playlist(by_hand),
            )
        if in_auto_playlist:
            add(
                menu, tr("Exclude from playlist{several}").format(several=several),
                "exclude_from_playlist", lambda: self.exclude_from_playlist(rows),
                tip=tr("Keep it out even if it matches the rules. The playlist's settings list what is excluded."),
            )
        add(
            menu, tr("Delete %n file(s)…", "", len(rows)), "delete_file", lambda: self.delete_files(rows),
            enabled=not scanning,
            tip=tr("Wait for the scan to finish") if scanning else "",
        )

        chosen = menu.exec(view.viewport().mapToGlobal(pos))

        if source == "upcoming" and self.queue_model.rowCount() > 0 and chosen != select_all:
            # The highlight in the Upcoming list marks the playing track.
            view.setCurrentIndex(self.queue_model.index(0, 0))

    def play_now(
        self,
        row: int,
        upcoming_offset: int = -1,
        context: list[int] | None = None,
        group: str | None = None,
    ) -> None:
        """Play a song. From the Upcoming list (offset >= 0) the order is kept.
        Otherwise a fresh order starts at `row`, following `context` (the rows of
        a playlist, or of the Artists or Albums tab named by `group`) or, by default,
        the library table's current sort order."""
        if upcoming_offset >= 0:
            row = self.play_order.jump_to_upcoming(upcoming_offset)
            if row < 0:
                return
        else:
            from_playlist = context is not None and group is None
            self.set_play_source(self.current_playlist if from_playlist else None)
            self.source_group = group
            self.play_order.start_at(
                row, context if context is not None else self.display_rows()
            )
        self.play_index(row)

    def queue_tracks(self, rows: list[int], play_next: bool = False, at_end: bool = False) -> None:
        """Play next / Add to queue / Add to end of queue, keeping the songs in
        the order given."""
        if self.current_index < 0:
            # Nothing is playing, so the first song starts and the rest queue behind it.
            self.play_order.start_at(rows[0], self.play_source_rows())
            self.play_index(rows[0])
            for row in rows[1:]:
                self.play_order.add_to_queue(row)
            self.refresh_upcoming(keep_scroll=True)
            return
        what = self.library_model.info(rows[0]).title if len(rows) == 1 else tr("%n song(s)", "", len(rows))
        if play_next:
            for row in reversed(rows):  # each one goes right after the playing track
                self.play_order.play_next(row)
            self.show_status(tr("Playing next: {what}").format(what=what))
        elif at_end:
            for row in rows:
                self.play_order.add_to_end(row)
            self.show_status(tr("Added to end of queue: {what}").format(what=what))
        else:
            for row in rows:
                self.play_order.add_to_queue(row)
            self.show_status(tr("Added to queue: {what}").format(what=what))
        self.refresh_upcoming(keep_scroll=True)

    def drop_into_upcoming(self, rows: list[int], offset: int) -> None:
        """Songs were dropped on the Upcoming list, `offset` places down it."""
        rows = [row for row in rows if 0 <= row < len(self.tracks)]
        if not rows:
            return
        if self.current_index < 0:
            self.queue_tracks(rows)  # nothing is playing: the first song starts
            return
        self.play_order.insert_upcoming(offset, rows)
        what = self.library_model.info(rows[0]).title if len(rows) == 1 else tr("%n song(s)", "", len(rows))
        self.show_status(tr("Added to queue: {what}").format(what=what))
        self.refresh_upcoming(keep_scroll=True)

    def move_in_upcoming(self, offsets: list[int], offset: int) -> None:
        """Songs dragged within the Upcoming list were dropped `offset` places down it."""
        if self.play_order.move_upcoming(offsets, offset):
            self.refresh_upcoming(keep_scroll=True)

    def selected_upcoming_offsets(self) -> list[int]:
        """The selected rows of the Upcoming list, top to bottom."""
        selection = self.window.upcomingList.selectionModel()
        return sorted(index.row() for index in selection.selectedRows())

    def remove_from_upcoming(self, offsets: list[int]) -> None:
        # From the bottom up, so the offsets still to come stay correct.
        results = [self.play_order.remove_upcoming(o) for o in sorted(offsets, reverse=True)]
        if any(results):
            self.refresh_upcoming(keep_scroll=True)

    def toggle_stop_after(self, offset: int) -> None:
        enabled = self.play_order.toggle_stop_after(offset)
        self.refresh_upcoming(keep_scroll=True)
        if enabled:
            self.show_status(tr("Playback will end after that song"))
        else:
            self.show_status(tr("Playback will no longer end after that song"))

    def go_to(self, row: int, field: str) -> None:
        """Open the tab for a song's `field`, with that value picked in its filter bar.

        Artists and album artists open the Artists tab and albums the Albums tab;
        a year or genre filters the Songs tab, and a title selects the song there.
        """
        info = self.library_model.info(row)
        if info is None or not 0 <= row < len(self.tracks):
            return
        page = self.group_pages.get("album" if field == "album" else "artist")
        if field in ("artist", "album_artist", "album"):
            self.show_tab_of(page.view)
            self.on_group_filter_chosen(page, field, group_key(field, info, self.tracks[row].parent))
            self.highlight_row(page.tracks, page.proxy, page.view, row)
            self.show_status(tr("Went to '{name}'").format(name=page.current.name))
            return

        library_view = self.window.libraryList
        self.show_tab_of(library_view)
        self.clear_song_search()  # it could be hiding the song
        if field == "title":
            if not self.table_index(row).isValid():  # the Songs filter hides this track
                self.on_song_filter_chosen(self.load_filter(SONGS_FILTER_OWNER)[0], "")
            self.show_status(tr("Went to '{title}'").format(title=info.title))
        else:
            key = group_key(field, info, self.tracks[row].parent)
            self.on_song_filter_chosen(field, key)
            self.show_status(tr("Went to '{name}'").format(name=self.song_filter.group(key).name))
        self.select_in_table(row, at_top=True)
        library_view.setFocus()

    def delete_file(self, row: int) -> None:
        self.delete_files([row])

    def delete_files(self, rows: list[int]) -> None:
        """Move songs' files to the Trash (after one question) and drop them from the library."""
        library = self.loaded_library
        rows = list(dict.fromkeys(row for row in rows if 0 <= row < len(self.tracks)))
        if library is None or not rows:
            return
        paths = [self.tracks[row] for row in rows]
        if len(paths) == 1:
            question = tr("Move this file to the Trash?\n\n{path}").format(path=paths[0])
        else:
            shown = "\n".join(f"• {path.name}" for path in paths[:10])
            if len(paths) > 10:
                shown += "\n" + tr("…and {count} more").format(count=len(paths) - 10)
            question = tr("Move these %n file(s) to the Trash?\n\n{names}", "", len(paths)).format(names=shown)
        answer = QMessageBox.question(
            self.window,
            tr("Delete files") if len(paths) > 1 else tr("Delete file"),
            question,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        what = self.describe_songs(rows)
        gone = self.trash_files(paths)
        if not gone:
            return
        self.forget_songs(gone)
        if len(gone) == len(paths):
            self.show_status(tr("Deleted {songs}").format(songs=what))
        else:
            self.show_status(tr("Deleted %n of the songs", "", len(gone)))

    def trash_files(self, paths: list[Path]) -> list[Path]:
        """Move files to the Trash; where that cannot be done, offer to delete them
        for good. Returns the files that are gone (a missing file counts as gone)."""
        gone: list[Path] = []
        stuck: list[Path] = []
        for path in paths:
            if not path.exists():
                gone.append(path)
                continue
            result = QFile.moveToTrash(str(path))
            trashed = result[0] if isinstance(result, tuple) else bool(result)
            (gone if trashed else stuck).append(path)
        if not stuck:
            return gone
        if len(stuck) == 1:
            what = tr("'{name}' could not be moved to the Trash.").format(name=stuck[0].name)
        else:
            what = tr("%n file(s) could not be moved to the Trash.", "", len(stuck))
        answer = QMessageBox.question(
            self.window,
            tr("Trash not available"),
            what + "\n\n" + tr("Delete permanently instead? This cannot be undone."),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return gone
        for path in stuck:
            try:
                path.unlink()
                gone.append(path)
            except OSError as error:
                QMessageBox.warning(self.window, tr("Cannot delete file"), f"{path.name}: {error}")
        return gone

    def forget_songs(self, paths: list[Path], replacements: dict[Path, Path] | None = None) -> None:
        """Drop songs whose files were deleted from the library, its playlists and
        the play order. With `replacements` ({deleted: kept}), playlists get the kept
        song instead of the deleted one."""
        library = self.loaded_library
        if library is None:
            return
        for path in paths:
            try:
                library_db.remove_track(library.db_path, self.relative_path(path))
            except sqlite3.Error:
                pass  # the next rescan will bring the library data up to date
        self.update_library_stats()

        if self.playlist_store is not None:
            replacements = replacements or {}
            try:
                self.playlist_store.replace_tracks(
                    {
                        self.relative_path(old): self.relative_path(new)
                        for old, new in replacements.items()
                    }
                )
                for path in paths:
                    if path not in replacements:
                        self.playlist_store.remove_track_everywhere(self.relative_path(path))
            except OSError:
                pass

        self.drop_rows_of(paths)

    def drop_rows_of(self, paths: list[Path]) -> None:
        """Take these songs out of the library table and the play order."""
        row_of = {path: row for row, path in enumerate(self.tracks)}
        rows = sorted({row_of[path] for path in paths if path in row_of}, reverse=True)
        if not rows:
            return
        was_playing = self.current_index in rows
        table_bar = self.window.libraryList.verticalScrollBar()
        table_scroll = table_bar.value()

        self.library_change_burst = True
        try:
            for row in rows:  # from the last, so the rows still to go keep their numbers
                del self.tracks[row]
                self.library_model.remove_row(row)  # resets the table
                self.play_order.library_row_removed(row)
                if not was_playing and self.current_index > row:
                    self.current_index -= 1
        finally:
            self.library_change_burst = False
        self.refresh_playlist_list(select=self.current_playlist)
        if was_playing:
            # The song after it in Upcoming takes its place; the rest of Upcoming stays.
            playing = self.playback_state == "playing"
            self.player.unload()
            following = self.play_order.current_row
            if 0 <= following < len(self.tracks):
                if playing:
                    self.play_index(following)
                else:
                    self.load_track_paused(following)
            else:
                self.current_index = -1
                self.show_nothing_playing()
                self.refresh_upcoming()
        else:
            if self.current_index >= 0:
                self.select_in_table(self.current_index)
            self.refresh_upcoming(keep_scroll=True)
        QTimer.singleShot(0, lambda: table_bar.setValue(table_scroll))

    def remove_duplicates(self, keep: Path, others: list[Path]) -> int:
        """Keep one copy of a song: the others go to the Trash, and their plays,
        rating and places in playlists pass to the kept one. Returns how many went."""
        library = self.loaded_library
        if library is None:
            return 0
        row_of = {path: row for row, path in enumerate(self.tracks)}
        keep_row = row_of.get(keep)
        if keep_row is None:
            self.show_status(tr("That song is no longer in the library"))
            return 0
        best_rating = max(
            (self.library_model.info(row_of[path]).rating for path in others if path in row_of),
            default=0,
        )
        gone = self.trash_files(others)
        if not gone:
            return 0
        try:
            count, last_played, _added = library_db.merge_plays(
                library.db_path,
                self.relative_path(keep),
                [self.relative_path(path) for path in gone],
            )
        except sqlite3.Error as error:
            self.show_status(tr("Could not pass on the play counts: {error}").format(error=error))
        else:
            self.library_model.set_play_count(keep_row, count)
            if last_played is not None:
                self.library_model.set_last_played(keep_row, last_played)
        kept_info = self.library_model.info(keep_row)
        if kept_info is not None and not kept_info.rating and best_rating:
            try:
                library_db.set_rating(library.db_path, self.relative_path(keep), best_rating)
                self.library_model.set_rating(keep_row, best_rating)
                self.tag_writer.write_rating(keep, best_rating)
            except sqlite3.Error:
                pass
        self.forget_songs(gone, {path: keep for path in gone})
        self.update_playlists_using("rating")
        self.update_playlists_using(PLAYS_TAG)
        return len(gone)

    # ----- saving and restoring the session -----

    def relative_path(self, path: Path) -> str:
        """A track's path relative to the library folder, as stored in the database."""
        return path.relative_to(self.loaded_library.root).as_posix()

    def save_progress(self, background: bool = True) -> None:
        """Write the session and the settings down now, not only when quitting, so
        that switching the computer off with MusicHive open loses little."""
        self._session_saved_at = time.monotonic()
        self.save_session(background)
        self.settings.sync()

    def save_session(self, background: bool = False) -> None:
        """Remember the playing track, its position, the play order and the queue.
        In the background (see BackgroundWrites), or now, as when quitting."""
        library = self.loaded_library
        if library is None:
            return
        row, position_ms = self.current_index, self.position_ms
        if self.away_from_music:  # the music put aside for the episode or station
            row, position_ms = self.music_row_before, self.music_position_before
        db_path = library.db_path
        if 0 <= row < len(self.tracks):
            rows, queued, order_position, stop_index = self.play_order.snapshot()
            session = SavedSession(
                rel_path=self.relative_path(self.tracks[row]),
                position_ms=position_ms,
                order=list(rows),
                order_position=order_position,
                queued=list(queued),
                stop_after_index=stop_index,
                playlist=self.saved_play_source(),
            )
            write = lambda: library_db.save_session(db_path, session)
        else:
            write = lambda: library_db.clear_session(db_path)
        if background:
            self.db_writes.run(write)
            return
        try:
            write()
        except (sqlite3.Error, OSError):
            pass  # failing to save must never get in the way of quitting

    def restore_session(self, info: LibraryInfo) -> bool:
        """Put back what was playing when the app last quit, paused.

        Returns False if there is nothing usable to restore.
        """
        try:
            session = library_db.load_session(info.db_path)
        except sqlite3.Error:
            return False
        if session is None or not self.tracks:
            return False

        # Go back to the list the song was played from, if it still exists.
        store = self.playlist_store
        if session.playlist.startswith(GROUP_SOURCE_PREFIX):
            self.restore_group_source(session.playlist)
        elif session.playlist and store is not None and session.playlist in store.names():
            self.select_playlist(session.playlist)
            self.set_play_source(session.playlist)

        queued = session.queued
        if len(queued) != len(session.order):
            queued = [False] * len(session.order)

        # Normal case: the saved order still fits this library.
        row = -1
        if self.play_order.restore(
            session.order, queued, session.order_position, session.stop_after_index
        ):
            row = self.play_order.current_row
            if self.relative_path(self.tracks[row]) != session.rel_path:
                row = -1

        # Otherwise the library changed since then: keep the song if it still
        # exists, and rebuild the order from it.
        if row < 0:
            self.play_order.reset(len(self.tracks))
            row = next(
                (
                    index
                    for index, path in enumerate(self.tracks)
                    if self.relative_path(path) == session.rel_path
                ),
                -1,
            )
            if row < 0:
                return False
            self.play_order.start_at(row, self.play_source_rows())

        self.play_order.set_context(self.play_source_rows())
        # Coming back paused at startup is not news, so it gets no status message.
        self.restoring_session = True
        try:
            return self.load_track_paused(row, session.position_ms)
        finally:
            self.restoring_session = False

    def load_track_paused(self, row: int, position_ms: int = 0) -> bool:
        """Make `row` the current track, loaded but paused at `position_ms`."""
        self.current_index = row
        self.position_ms = position_ms
        self.select_in_table(row)
        self.refresh_upcoming()
        info = self.library_model.info(row)
        duration_ms = (info.duration_ms or 0) if info is not None else 0
        if not self.player.load_file(self.tracks[row], position_ms, duration_ms):
            self.reset_play_order()  # the song file is gone
            return False
        return True


    # ----- artists and albums -----

    def make_filter_bar(self, combo, view, button, visible_key: str) -> FilterBar:
        bar = FilterBar(
            combo, view, button, self.filter_groups, self.filter_cover, self.settings, visible_key
        )
        bar.group_menu_requested.connect(self.show_group_menu)
        return bar

    # ----- the tag editor -----

    def show_group_menu(self, rows: list[int], position) -> None:
        """Right-click menu of an entry in a filter list (an artist, an album, a genre...)."""
        menu = QMenu(self.window)
        menu.setToolTipsVisible(True)
        add = self.add_menu_item
        add(menu, tr("Play now"), "play_now", lambda: self.play_rows(rows))
        add(menu, tr("Play next"), "play_next", lambda: self.queue_tracks(rows, play_next=True))
        add(menu, tr("Add to queue"), "add_to_queue", lambda: self.queue_tracks(rows, play_next=False))
        self.add_playlist_submenu(menu, rows)
        menu.addSeparator()
        add(menu, tr("Copy"), "copy", lambda: self.copy_rows(rows))
        menu.addSeparator()
        scanning = self.scan_task is not None
        add(
            menu, tr("Edit…"), "edit", lambda: self.edit_tags(rows),
            enabled=not scanning,
            tip=tr("Wait for the scan to finish") if scanning else "",
        )
        menu.exec(position)

    def play_rows(self, rows: list[int]) -> None:
        """Start playing these songs, in this order."""
        self.set_play_source(None)
        self.source_group = None
        self.play_order.start_at(rows[0], rows)
        self.play_index(rows[0])

    def track_menu_neighbours(self, source: str, context: list[int] | None) -> list[int]:
        """The songs around one in the list it was right-clicked in, in shown order."""
        if context is not None:
            return context
        return self.play_order.upcoming_rows() if source == "upcoming" else self.display_rows()

    def edit_tags(
        self, rows: list[int], neighbours: list[int] | None = None, find_cover: bool = False
    ) -> None:
        """Open the tag editor for these songs and write what the user changes.

        The editor's arrow buttons go through `neighbours`. With `find_cover`, it
        searches the internet for a cover as soon as it opens.
        """
        library = self.loaded_library
        if library is None:
            return
        paths = [self.tracks[row] for row in rows]
        editor = TagEditorDialog(
            TAG_EDIT_UI_FILE,
            self.window,
            paths,
            [read_editable_file(path) for path in paths],
            asset_icon("image"),
            asset_icon("star"),
            asset_icon("star_full"),
            self.online_search,
            [self.tracks[row] for row in dict.fromkeys(neighbours or [])],
            self.load_song_presets,
            equaliser_preset_names(self.settings),
            visualiser_preset_names(self.settings),
            find_cover=find_cover,
            lyrics_sync=LyricsSyncLink(
                self.play_for_lyrics_sync, self.lyrics_sync_position, self.lyrics_sync_seek
            ),
        )
        jobs = editor.run()
        if editor.preset_changes:
            self.save_song_presets(editor.preset_changes)
        if jobs:
            self.show_status(tr("Saving tags of %n song(s)…", "", len(jobs)))
            what = jobs[0].path.stem if len(jobs) == 1 else tr("%n song(s)", "", len(jobs))
            self.tag_writer.save_tags(
                jobs, library.root, library.db_path, tr("Tag editor: {what}").format(what=what)
            )

    def load_song_presets(self, paths: list[Path]) -> dict[Path, SoundPresets]:
        """The equaliser and visualiser presets of these songs (Edit, Settings)."""
        library = self.loaded_library
        if library is None:
            return {}
        by_rel_path = {self.relative_path(path): path for path in paths}
        try:
            stored = library_db.load_track_settings(library.db_path, list(by_rel_path))
        except sqlite3.Error:
            return {}
        return {by_rel_path[rel]: SoundPresets(*values) for rel, values in stored.items()}

    def save_song_presets(self, presets: dict[Path, SoundPresets]) -> None:
        library = self.loaded_library
        if library is None:
            return
        rows = {
            self.relative_path(path): (p.equaliser, p.visualiser, p.over_playlist)
            for path, p in presets.items()
        }
        try:
            library_db.save_track_settings(library.db_path, rows)
        except sqlite3.Error as error:
            self.show_status(tr("Cannot save the song settings: {error}").format(error=error))
            return
        if 0 <= self.current_index < len(self.tracks) and self.tracks[self.current_index] in presets:
            self.apply_sound_presets()  # the playing song changed

    def selected_song_rows(self) -> list[int]:
        """The songs selected in the song table on screen."""
        w = self.window
        pages = [(page.view, page.source) for page in self.group_pages.values()]
        tables = [
            (w.libraryList, "library"),
            (w.playlistSongList, "playlist"),
            (w.historyList, HISTORY_SOURCE),
            *pages,
        ]
        for view, source in tables:
            if view.isVisible():
                return self.selected_library_rows(source)
        return []

    def on_auto_tag_clicked(self) -> None:
        """Tools menu: auto-tag the selected songs, or stop if it is running."""
        if self.auto_tag_library is not None or self.auto_lyrics_library is not None:
            self.auto_tag_lyrics = None
            self.online_search.stop_auto_tag()
            self.online_search.stop_auto_lyrics()
            return
        rows = self.selected_song_rows()
        if self.loaded_library is None or not rows:
            self.show_status(tr("Select the songs to tag in a table first"))
            return
        self.ask_and_auto_tag(rows, self.window)

    def auto_tag_paths(self, paths: list[Path], parent: QWidget) -> None:
        """Check Tags: auto-tag these songs of the open library."""
        if self.auto_tag_library is not None or self.auto_lyrics_library is not None:
            QMessageBox.information(parent, tr("Auto-Tag"), tr("Auto-Tag is already running."))
            return
        wanted = set(paths)
        rows = [row for row, path in enumerate(self.tracks) if path in wanted]
        if rows:
            self.ask_and_auto_tag(rows, parent)

    def ask_and_auto_tag(self, rows: list[int], parent: QWidget) -> None:
        """Ask what to look up for these library rows, and start."""
        if self.scan_task is not None:
            self.show_status(tr("Wait for the scan to finish"))
            return
        options = ask_auto_tag(
            AUTO_TAG_UI_FILE, parent, len(rows), self.settings, self.online_search.can_find_tempo,
            len(self.checked_rows(rows)),
        )
        if options is None:
            return
        self.start_auto_tag(rows, options)

    def checked_rows(self, rows: list[int]) -> set[int]:
        """Those of these library rows Auto-Tag has looked up before."""
        library = self.loaded_library
        if library is None:
            return set()
        try:
            dates = library_db.load_tag_values(library.db_path, [CHECKED_TAG])
        except sqlite3.Error:
            return set()
        return {row for row in rows if self.relative_path(self.tracks[row]) in dates}

    def start_auto_tag(self, rows: list[int], options) -> None:
        """Auto-tag these library rows as `options` (an AutoTagOptions) asks."""
        library = self.loaded_library
        if library is None or not rows or self.auto_tag_library is not None or self.auto_lyrics_library is not None:
            return
        if options.skip_checked:
            checked = self.checked_rows(rows)
            rows = [row for row in rows if row not in checked]
            if not rows:
                self.show_status(tr("These songs were all checked before"))
                return
        songs = []
        lyrics_songs = []
        # The genres the songs have now, to add the found ones to; None: replace them.
        self.auto_tag_current = None if options.replace_genres else {}
        for row in rows:
            info = self.library_model.info(row)
            artist = info.artist or info.album_artist
            also = self.latin_also(row)
            songs.append(AutoTagSong(
                self.tracks[row], artist, info.title, info.album, also, info.album_artist, info.duration_ms or 0
            ))
            lyrics_songs.append(AutoLyricsSong(
                self.tracks[row], artist, info.title, info.album, (info.duration_ms or 0) / 1000, also
            ))
            if self.auto_tag_current is not None:
                self.auto_tag_current[self.tracks[row]] = info.genre
        self.window.actionAutoTag.setText(tr("Stop Auto-Tagging"))
        # Lyrics come after the other tags, so the two never save at the same time.
        self.auto_tag_lyrics = (lyrics_songs, options.lyrics) if options.lyrics else None
        if options.tags:
            self.auto_tag_library = library
            self.online_search.auto_tag(songs, options)
        else:
            self.start_auto_lyrics(library)

    def start_auto_lyrics(self, library) -> None:
        """Look up the lyrics Auto-Tag was asked for, if any."""
        pending, self.auto_tag_lyrics = self.auto_tag_lyrics, None
        if pending is None or library is None:
            self.window.actionAutoTag.setText(self.auto_tag_text)
            return
        songs, lyrics = pending
        self.auto_lyrics_save_to = lyrics.save_to
        self.auto_lyrics_library = library
        self.window.actionAutoTag.setText(tr("Stop Auto-Tagging"))
        self.online_search.auto_lyrics(songs, lyrics.preference, lyrics.skip_existing, lyrics.upgrade_plain)

    def on_auto_tag_progress(self, done: int, total: int) -> None:
        self.show_status(tr("Looking up tags: {done} of {total}…").format(done=done, total=total))

    def on_auto_tag_finished(self, results: list, not_found: int, error: str, stopped: bool,
                             checked: list) -> None:
        library = self.auto_tag_library
        self.auto_tag_library = None
        current, self.auto_tag_current = self.auto_tag_current, None
        self.window.actionAutoTag.setText(self.auto_tag_text)
        if stopped:
            self.auto_tag_lyrics = None
            self.show_status(tr("Stopped auto-tagging. No files were changed."))
            return
        if error:
            QMessageBox.warning(
                self.window, tr("Auto-Tag"),
                tr("Not everything could be looked up.\n\n{error}").format(error=error),
            )
        self.tags_saved_note = tr(" (no genres found for {not_found})").format(
            not_found=not_found,
        ) if not_found else ""
        today = datetime.date.today().isoformat()
        wanted = {path: {CHECKED_TAG: today} for path in checked}
        new_tags = 0
        for path, genres, extra in results:
            changes = dict(extra)  # all but genres: only where the song has none
            if genres and current is not None:  # keep the songs' own genres
                had = current.get(path, "")
                genres = add_genres(had, genres)
                if "; ".join(genres) == had:
                    genres = []  # it has all of them already
            if genres:
                changes["genre"] = "; ".join(genres)
            if changes:
                new_tags += 1
                wanted.setdefault(path, {}).update(changes)
        jobs = [TagJob(path, TagChanges(changes)) for path, changes in wanted.items()]
        if not new_tags:
            self.tags_saved_note += tr(" (nothing new was found)")
        if not jobs:
            self.tags_saved_note = ""
            self.show_status(tr("Nothing new was found for the selected songs"))
            self.start_auto_lyrics(library)
            return
        self.show_status(tr("Saving the tags of %n song(s)…", "", len(jobs)))
        self.tag_writer.save_tags(
            jobs, library.root, library.db_path, tr("Auto-Tag: %n song(s)", "", len(jobs))
        )
        self.start_auto_lyrics(library)  # the tag writer saves one batch after the other

    # ----- finding lyrics for many songs -----

    def on_auto_lyrics_progress(self, done: int, total: int) -> None:
        self.show_status(tr("Looking up lyrics: {done} of {total}…").format(done=done, total=total))

    def on_auto_lyrics_finished(
        self, results: list, not_found: int, skipped: int, upgraded: int, error: str, stopped: bool,
        checked: list,
    ) -> None:
        library = self.auto_lyrics_library
        self.auto_lyrics_library = None
        self.window.actionAutoTag.setText(self.auto_tag_text)
        if stopped:
            self.show_status(tr("Stopped finding lyrics. No files were changed."))
            return
        if error:
            QMessageBox.warning(self.window, tr("Auto-Tag"), tr("The lyrics lookup stopped early: {error}").format(
                error=error,
            ))
        instrumentals = sum(1 for _path, text, _where in results if text is None)
        notes = []
        if instrumentals:
            notes.append(tr("{instrumentals} marked as instrumental").format(
                instrumentals=instrumentals,
            ))
        if upgraded:
            notes.append(tr("{upgraded} upgraded to timed lyrics").format(upgraded=upgraded))
        if not_found:
            notes.append(tr("none found for {not_found}").format(not_found=not_found))
        if skipped:
            notes.append(tr("{skipped} already had lyrics").format(skipped=skipped))
        if not results and not checked:
            self.show_status(tr("No lyrics were saved") + (f" ({', '.join(notes)})" if notes else ""))
            return
        self.tags_saved_note = f" ({', '.join(notes)})" if notes else ""
        default = LRC if self.auto_lyrics_save_to == SAVE_TO_LRC else EMBEDDED
        jobs = []
        for path, text, where in results:  # upgrades go where the plain lyrics were
            if text is None:  # an instrumental: no lyrics to save
                jobs.append(TagJob(path, TagChanges({HAS_LYRICS_TAG: "false"})))
            elif (where or default) == LRC:
                jobs.append(TagJob(path, TagChanges({HAS_LYRICS_TAG: "true"}), lrc_text=text))
            else:
                jobs.append(TagJob(path, TagChanges({"lyrics": text, HAS_LYRICS_TAG: "true"})))
        today = datetime.date.today().isoformat()
        found = {job.path: job for job in jobs}
        for path in checked:
            if path not in found:
                jobs.append(TagJob(path, TagChanges({CHECKED_TAG: today})))
            else:
                found[path].changes.tags[CHECKED_TAG] = today
        count = len(results)
        if count:
            self.show_status(tr("Saving the lyrics of %n song(s)…", "", count))
        self.tag_writer.save_tags(
            jobs, library.root, library.db_path, tr("Find lyrics: %n song(s)", "", count)
        )

    # ----- organising files -----

    def on_organise_clicked(self) -> None:
        """Tools menu: move the library's files to where a naming template says."""
        library = self.loaded_library
        if library is None:
            self.show_status(tr("Open a library first"))
            return
        if self.scan_task is not None:
            self.show_status(tr("Wait for the scan to finish"))
            return
        if self.auto_tag_library is not None or self.auto_lyrics_library is not None or (
            self.tag_writer.is_busy()
        ):
            self.show_status(tr("Wait for the tags to finish saving"))
            return
        if self.level_tool is not None and self.level_tool.is_running:
            self.show_status(tr("Wait for the volume levelling to finish"))
            return
        if self.convert_tool is not None and self.convert_tool.is_running:
            self.show_status(tr("Wait for the conversion to finish"))
            return
        if self.device_sync.is_running:
            self.show_status(tr("Wait for the synchronisation to finish"))
            return
        try:
            titled = set(library_db.load_tag_values(library.db_path, ["title"]))
        except sqlite3.Error as error:
            self.show_status(tr("Cannot read library '{name}': {error}").format(
                name=library.name,
                error=error,
            ))
            return
        self.organise_error = ""
        self.organising = True
        try:
            result = self.run_organise_dialog(library, titled)
        finally:
            self.organising = False
        self.show_organise_result(result)

    def run_organise_dialog(self, library, titled):
        return OrganiseDialog(
            ORGANISE_UI_FILE,
            self.window,
            self.settings,
            library.root,
            [self.relative_path(path) for path in self.tracks],
            [self.library_model.info(row) for row in range(len(self.tracks))],
            titled,
            self.apply_file_moves,
        ).run()

    def library_songs(self) -> list[ConvertSong] | None:
        """Every song of the open library, for sending elsewhere. None if there is no library."""
        library = self.loaded_library
        if library is None:
            self.show_status(tr("Open a library first"))
            return None
        try:
            titled = set(library_db.load_tag_values(library.db_path, ["title"]))
        except sqlite3.Error as error:
            self.show_status(tr("Cannot read library '{name}': {error}").format(
                name=library.name,
                error=error,
            ))
            return None
        songs = []
        for row, path in enumerate(self.tracks):
            rel_path = self.relative_path(path)
            songs.append(
                ConvertSong(path, rel_path, self.library_model.info(row), rel_path in titled)
            )
        return songs

    def device_sync_source(self) -> tuple[list[ConvertSong], dict[str, list[Path]]] | None:
        """The open library's songs, and the song files of each of its playlists."""
        songs = self.library_songs()
        if songs is None:
            return None
        names = self.playlist_store.names() if self.playlist_store is not None else []
        return songs, {
            name: [self.tracks[row] for row in self.playlist_rows(name)] for name in names
        }

    def show_convert_files(self) -> None:
        songs = self.library_songs()
        if songs is None:
            return
        selected_rows = list(dict.fromkeys(self.selected_song_rows()))
        if self.convert_tool is None:
            self.convert_tool = ConvertFilesTool(
                CONVERT_UI_FILE, self.window, self.settings, self.show_status
            )
        self.convert_tool.show(songs, [songs[row] for row in selected_rows])

    def show_check_covers(self) -> None:
        library = self.loaded_library
        if library is None:
            self.show_status(tr("Open a library first"))
            return
        if self.check_covers_tool is None:
            self.check_covers_tool = CheckCoversTool(
                CHECK_COVERS_UI_FILE,
                self.window,
                self.tag_writer,
                self.check_covers_songs,
                self.edit_song_paths,
                self.save_tag_jobs,
                self.show_status,
            )
        self.check_covers_tool.show(library)

    def show_check_tags(self) -> None:
        library = self.loaded_library
        if library is None:
            self.show_status(tr("Open a library first"))
            return
        if self.check_tags_tool is None:
            self.check_tags_tool = CheckTagsTool(
                CHECK_TAGS_UI_FILE,
                self.window,
                self.tag_writer,
                MUSICBRAINZ_UI_FILE,
                self.check_covers_songs,
                self.edit_song_paths,
                self.save_tag_jobs,
                self.show_status,
                self.auto_tag_paths,
            )
        self.check_tags_tool.show(library)

    def show_find_duplicates(self) -> None:
        library = self.loaded_library
        if library is None:
            self.show_status(tr("Open a library first"))
            return
        if self.duplicates_tool is None:
            self.duplicates_tool = FindDuplicatesTool(
                FIND_DUPLICATES_UI_FILE,
                self.window,
                self.tag_writer,
                self.check_covers_songs,
                self.edit_song_paths,
                self.save_tag_jobs,
                self.play_song_path,
                self.remove_duplicates,
                self.show_status,
            )
        self.duplicates_tool.show(library)

    def play_song_path(self, path: Path) -> None:
        """Play one song of the library, given by its file."""
        row = next((row for row, track in enumerate(self.tracks) if track == path), None)
        if row is None:
            self.show_status(tr("That song is no longer in the library"))
            return
        self.play_rows([row])

    def check_covers_songs(self) -> tuple[LibraryInfo, list[tuple[Path, TrackInfo]]] | None:
        """The open library and each of its songs, for the tools that check them."""
        library = self.loaded_library
        if library is None:
            return None
        return library, [(path, self.library_model.info(row)) for row, path in enumerate(self.tracks)]

    def save_tag_jobs(self, jobs: list[TagJob], description: str = "") -> None:
        """Write these tag changes to songs of the open library, keeping them in
        the tag history under `description` so they can be undone."""
        library = self.loaded_library
        if library is None or not jobs:
            return
        self.show_status(tr("Saving tags of %n song(s)…", "", len(jobs)))
        self.tag_writer.save_tags(
            jobs, library.root, library.db_path, description or tr("Tag changes")
        )

    def show_tag_history(self) -> None:
        if self.tag_history_window is None:
            self.tag_history_window = TagHistoryWindow(
                TAG_HISTORY_UI_FILE, self.window, self.tag_writer, self.show_status
            )
        self.tag_history_window.show()

    def edit_song_paths(self, paths: list[Path], find_cover: bool = False) -> None:
        """Open the tag editor for these songs of the library."""
        row_of = {path: row for row, path in enumerate(self.tracks)}
        rows = [row_of[path] for path in paths if path in row_of]
        if not rows:
            self.show_status(tr("Those songs are no longer in the library"))
            return
        self.edit_tags(rows, find_cover=find_cover)

    def show_level_volume(self) -> None:
        library = self.loaded_library
        if library is None:
            self.show_status(tr("Open a library first"))
            return
        if self.level_tool is None:
            self.level_tool = LevelVolumeTool(
                LEVEL_VOLUME_UI_FILE,
                self.window,
                self.tag_writer,
                self.level_volume_busy_reason,
                self.on_level_volume_finished,
                self.show_status,
            )
        self.level_tool.show(library)

    def level_volume_busy_reason(self) -> str | None:
        """Why levelling cannot start right now, or None if it can."""
        if self.scan_task is not None:
            return tr("Wait for the scan to finish.")
        if self.auto_tag_library is not None:
            return tr("Wait for the auto-tagging to finish.")
        if self.auto_lyrics_library is not None:
            return tr("Wait for the lyrics to be found.")
        return None

    def on_level_volume_finished(self, library: LibraryInfo, message: str) -> None:
        self.show_status(message)
        loaded = self.loaded_library
        if loaded is not None and loaded.id == library.id:
            self.apply_library_volume(library)

    def apply_library_volume(self, library: LibraryInfo) -> None:
        """Play this library at its own remembered volume, if it has one."""
        try:
            target = library_db.load_level_target(library.db_path)
        except sqlite3.Error:
            target = None
        self.player.set_level_offset(-target if target is not None else 0.0)

    def apply_file_moves(self, moves: list[FileMove]) -> bool:
        """Some files moved: follow them. Returns False if they could not be saved."""
        library = self.loaded_library
        renamed = {move.old: move.new for move in moves}
        for move in moves:
            path = library.root / move.new
            self.tracks[move.row] = path
            self.library_model.set_path(move.row, path)
        entry = self.listen_entry
        if entry is not None and entry["rel_path"] in renamed:
            entry["rel_path"] = renamed[entry["rel_path"]]
            entry["path"] = library.root / entry["rel_path"]
        try:
            library_db.move_tracks(library.db_path, renamed)
            if self.playlist_store is not None:
                self.playlist_store.rename_tracks(renamed)
        except (sqlite3.Error, OSError) as error:
            self.organise_error = str(error)
            return False
        return True

    def show_organise_result(self, result: OrganiseResult) -> None:
        if result.moved:
            self.refresh_filter_bars()
            self.refresh_playlist_list(select=self.current_playlist)
            self.refresh_upcoming(keep_scroll=True)
            if self.current_index in {move.row for move in result.moved}:
                self.update_track_info(self.tracks[self.current_index])
                self.update_mpris()
                self.discord.request_update()
        if self.organise_error:
            QMessageBox.warning(
                self.window,
                tr("Organise files"),
                tr(
                    "Files were moved, but the library could not be updated:\n"
                    "{organise_error}"
                ).format(organise_error=self.organise_error),
            )
        if result.failures:
            lines = [f"{name}: {reason}" for name, reason in result.failures[:10]]
            if len(result.failures) > len(lines):
                lines.append(tr("…and {count} more").format(
                    count=len(result.failures) - len(lines),
                ))
            QMessageBox.warning(
                self.window, tr("Some files could not be moved"), "\n".join(lines)
            )
        if result.moved or result.failures:
            count = len(result.moved)
            message = tr("Moved %n file(s)", "", count)
            if result.stopped:
                message += tr(" before stopping")
            if result.failures:
                message += tr(", {count} failed").format(count=len(result.failures))
            self.show_status(message)

    def on_tags_saved(self, result: SaveResult) -> None:
        """Files were edited: bring the database and everything on screen up to date."""
        self.album_gains.clear()  # levelled or retagged songs change albums' volume
        try:
            library_db.update_tracks(result.db_path, result.tracks, result.covers)
        except sqlite3.Error as error:
            self.show_status(tr("Tags were written, but the library could not be updated: {error}").format(
                error=error,
            ))
            return
        library = self.loaded_library
        if library is not None and library.db_path == result.db_path:
            self.show_saved_tags(result)
        if self.level_tool is not None and self.level_tool.owns(result):
            return  # the levelling tool reports its own progress
        if result.failures:
            name, reason = result.failures[0]
            if len(result.failures) > 1:
                message = tr("Could not save {name} and %n more: {reason}", "", len(result.failures) - 1)
            else:
                message = tr("Could not save {name}: {reason}")
            self.show_status(message.format(name=name, reason=reason))
        else:
            self.show_status(
                tr("Saved tags of %n song(s)", "", len(result.tracks)) + self.tags_saved_note
            )
        self.tags_saved_note = ""

    def show_saved_tags(self, result: SaveResult) -> None:
        rows = self.rows_by_relative_path()
        new_ratings = {
            self.relative_path(job.path): job.changes.rating
            for job in result.jobs
            if job.changes.rating is not None
        }
        shown_tags = self.shown_tag_names()
        for track in result.tracks:
            row = rows.get(track.rel_path, -1)
            old = self.library_model.info(row)
            if old is None:
                continue
            info = track.info
            info.tags = {name: info.tags[name] for name in shown_tags if name in info.tags}
            info.play_count, info.added_at, info.last_played = (
                old.play_count, old.added_at, old.last_played,
            )
            info.file_size = track.file_size
            if track.rel_path in new_ratings:
                info.rating = new_ratings[track.rel_path]
                library_db.set_rating(result.db_path, track.rel_path, info.rating)
            else:
                info.rating = old.rating
            self.library_model.update_track(row, info, result.covers)

        self.schedule_library_refresh()
        self.refresh_upcoming(keep_scroll=True)
        if 0 <= self.current_index < len(self.tracks):
            edited = {job.path for job in result.jobs}
            if self.tracks[self.current_index] in edited:
                self.update_track_info(self.tracks[self.current_index])
                self.update_mpris()
                self.discord.request_update()

    def make_group_page(
        self, source: str, view, header_key: str, filter_bar: FilterBar
    ) -> GroupPage:
        """Set up the song table of one tab."""
        w = self.window
        tracks = PlaylistTrackModel(self.library_model, w)
        proxy = SortedTrackModel(w)
        proxy.setSourceModel(tracks)
        setup_library_table(view, proxy)
        self.restore_table_layout(view, header_key)

        page = GroupPage(source, tracks, proxy, view, header_key, filter_bar)
        view.doubleClicked.connect(lambda index, p=page: self.play_group_item(p, index))
        filter_bar.chosen.connect(
            lambda kind, value, p=page: self.on_group_filter_chosen(p, kind, value)
        )
        return page

    def on_library_model_reset(self) -> None:
        if self.library_change_burst:
            self.schedule_library_refresh()
        else:
            self.refresh_filter_bars()

    def schedule_library_refresh(self) -> None:
        """The library changed (tags saved, songs imported or followed from the folder):
        what goes by the library's contents is forgotten at once, and the tabs and
        playlists are rebuilt once, a moment after the last of a burst of changes
        (levelling and Auto-Tag save in batches)."""
        self.auto_playlist_cache.clear()
        self.song_search_index = None
        self.forget_latin_names()
        self.library_refresh_timer.start()

    def run_library_refresh(self) -> None:
        self.refresh_filter_bars()
        self.refresh_playlist_list(select=self.current_playlist)

    def refresh_filter_bars(self) -> None:
        """The library changed: rebuild the filter bars of every tab."""
        if hasattr(self, "library_refresh_timer"):  # (made after the first refresh, at startup)
            self.library_refresh_timer.stop()  # done now
        self.auto_playlist_seeds.clear()
        self.auto_playlist_cache.clear()  # library rows and tags may be different now
        self.song_search_index = None
        self.forget_latin_names()
        self.mark_same_names()
        if hasattr(self, "subsonic_tab"):  # (made after the first refresh, at startup)
            # Tags may have changed without the library being read again, such as names
            # written another way: which songs the library has is worked out again.
            self.refresh_library_match()
            self.subsonic_tab.relabel()
        self.refresh_history()
        for bar in self.filter_bars():
            bar.forget()
        for page in self.group_pages.values():
            self.show_group_songs(page)
        self.show_song_filter()

    def show_group_songs(self, page: GroupPage) -> None:
        """Fill the Artists or Albums tab from its filter, over the whole library."""
        rows = list(range(len(self.tracks)))
        kind, value = self.load_filter(page.source)
        kind = kind or page.source  # a new tab starts on its own tag
        shown = page.filter_bar.show(page.source, rows, kind, value)
        group = page.filter_bar.group(value)
        if group.key:
            shown = group.rows  # sorted by album and track; positions are library rows here
        page.kind, page.current = kind, group
        self.tab_names_changed()
        page.tracks.set_rows(shown)
        stats = self.describe_playlist(shown)
        w = self.window
        button = w.artistPlayButton if page.source == "artist" else w.albumPlayButton
        button.setEnabled(bool(shown))
        if page.source == "artist":
            self.header_labels["artistsTabStats"].set_text(stats)
            self.show_artist_header(page)
        else:
            self.header_labels["albumsTabStats"].set_text(stats)
            self.show_album_header(page)

    # ----- the filter bars -----

    def filter_bars(self) -> list[FilterBar]:
        pages = [page.filter_bar for page in self.group_pages.values()]
        return [self.playlist_filter, self.song_filter, *pages]

    def filter_groups(self, kind: str, rows: list[int]) -> list[TrackGroup]:
        """The values of a tag among these songs. Each group's rows are positions in `rows`."""
        infos = [self.library_model.info(row) for row in rows]
        folders = [self.tracks[row].parent for row in rows]
        return GROUPERS[kind](infos, folders)

    def filter_cover(self, kind: str, group: TrackGroup, rows: list[int]) -> QImage | None:
        """The picture of a filter row: the artist's (or else the cover of one of its
        songs), or the album's cover. `rows` are its songs' library rows."""
        if kind in ("artist", "album_artist"):
            picture = self.artist_info.thumbnail(identity(group.name, group.artist_id))
            row = self.covered_row(rows) if picture is None else -1
            if row < 0:
                return picture
            return self.library_model.data(self.library_model.index(row, 0), TrackListModel.CoverRole)
        if kind == "album":
            index = self.library_model.index(rows[0], 0)
            return self.library_model.data(index, TrackListModel.CoverRole)
        if kind == "main_genre":
            return self.main_genre_image(group.key)
        return None

    def covered_row(self, rows: list[int]) -> int:
        """The first of these library rows whose song has a cover, or -1."""
        infos = ((row, self.library_model.info(row)) for row in rows)
        return next((row for row, info in infos if info is not None and info.cover_key), -1)

    def main_genre_image(self, key: str) -> QImage:
        """A main genre's picture (see genre_groups), for its row in a filter list."""
        images = self.__dict__.setdefault("_main_genre_images", {})
        if key not in images:
            side = 2 * TrackDelegate.COVER_SIZE  # sharp on screens that scale by 2
            images[key] = asset_icon(main_genre_icon(key)).pixmap(side, side).toImage()
        return images[key]

    def filter_setting(self, owner: str) -> str | None:
        """The setting that holds a filter, or None if no library is loaded."""
        if self.loaded_library is None:
            return None
        digest = hashlib.sha1(owner.encode("utf-8")).hexdigest()  # owners can hold any text
        return f"filters/{self.loaded_library.id}/{digest}"

    def load_filter(self, owner: str) -> tuple[str, str]:
        """The saved (kind, value) of the Songs, Artists or Albums tab."""
        key = self.filter_setting(owner)
        text = self.settings.value(key, "", type=str) if key else ""
        kind, _, value = text.partition("\n")
        return kind, value

    def save_filter(self, owner: str, kind: str, value: str) -> None:
        key = self.filter_setting(owner)
        if key:
            self.settings.setValue(key, f"{kind}\n{value}")

    def show_song_filter(self) -> None:
        """Fill the Songs tab's filter bar and apply it to the table."""
        rows = list(range(len(self.tracks)))
        shown = self.song_filter.show(SONGS_FILTER_OWNER, rows, *self.load_filter(SONGS_FILTER_OWNER))
        shown = self.song_search_matches(shown)
        self.library_proxy.set_shown_rows(None if len(shown) == len(rows) else shown)
        self.tab_names_changed()

    def search_songs_now(self) -> None:
        self.song_search_timer.stop()
        self.show_song_filter()

    def song_search_matches(self, rows: list[int]) -> list[int]:
        """The rows containing every word searched for in the Songs tab, in any tag."""
        words = self.search_words("songs")
        if not words:
            return rows
        index = self.search_index()
        return [row for row in rows if all(word in index[row] for word in words)]

    def search_index(self) -> list[str]:
        """Each library row's tags as one searchable text, made when first needed."""
        if self.song_search_index is None:
            self.song_search_index = self.build_song_search_index()
        return self.song_search_index

    def build_song_search_index(self) -> list[str]:
        library = self.loaded_library
        try:
            stored = library_db.load_search_text(library.db_path) if library else {}
        except sqlite3.Error:
            stored = {}
        index = []
        for row, path in enumerate(self.tracks):
            info = self.library_model.info(row)
            fields = (info.title, info.artist, info.album_artist, info.album, info.year, info.genre)
            index.append(text_key(" ".join((*fields, stored.get(self.relative_path(path), "")))))
        return index

    def clear_song_search(self) -> None:
        """Forget the Songs tab's search, so that it hides no songs."""
        if not self.tab_search.get("songs"):
            return
        self.tab_search["songs"] = ""
        if self.search_kind() == "songs":
            field = self.window.lineEdit
            field.blockSignals(True)
            field.clear()
            field.blockSignals(False)
        self.search_songs_now()  # at once: the caller wants to show a song it hid

    def on_song_filter_chosen(self, kind: str, value: str) -> None:
        self.save_filter(SONGS_FILTER_OWNER, kind, value)
        self.show_song_filter()
        if self.current_index >= 0:
            self.select_in_table(self.current_index)
            if self.play_source is None and self.source_group is None:
                self.update_play_context()

    def on_group_filter_chosen(self, page: GroupPage, kind: str, value: str) -> None:
        self.save_filter(page.source, kind, value)
        self.show_group_songs(page)
        if self.current_index >= 0 and self.source_group == page.source:
            self.update_play_context()

    def update_play_context(self) -> None:
        """The list being played now shows other songs: follow it."""
        self.play_order.context_changed(self.play_source_rows())
        self.refresh_upcoming(keep_scroll=True)

    def show_artist_header(self, page: GroupPage) -> None:
        """Picture and description only make sense when one artist is chosen."""
        w = self.window
        info = self.artist_info
        group = page.current
        is_artist = bool(group.key) and page.kind in ("artist", "album_artist")
        artist = identity(group.name, group.artist_id)
        self.header_labels["artistsTabArtistName"].set_text(group.name)
        description = info.description(artist) if is_artist else ""
        if description and info.source_url(artist):
            description = tr("From Wikipedia: {text}").format(text=description)  # CC BY-SA asks for it
        self.artist_description.set_text(description)
        placeholder = self.group_placeholder(page, "user")  # a tag for a genre, say
        picture = info.image(artist) if is_artist else None
        row = self.covered_row(group.rows) if is_artist and picture is None else -1
        if row >= 0:  # no picture of the artist: the cover the list shows
            picture = decode_cover(read_track_details(self.tracks[row]).cover)
            if picture is None:
                index = self.library_model.index(row, 0)
                picture = self.library_model.data(index, TrackListModel.CoverRole)
        self.set_group_icon(self.artist_header, picture, placeholder, circle=True)

    def show_album_header(self, page: GroupPage) -> None:
        """The cover only makes sense when one album is chosen."""
        w = self.window
        group = page.current
        is_album = bool(group.key) and page.kind == "album"
        self.header_labels["albumsTabAlbumName"].set_text(group.name)
        self.header_labels["albumsTabArtist"].set_text(group.artist)
        self.header_labels["albumsTabYear"].set_text(group.year)
        placeholder = self.group_placeholder(page, "disc")
        self.set_group_icon(self.album_header, self.album_image(group) if is_album else None, placeholder)

    @staticmethod
    def group_placeholder(page: GroupPage, default: str) -> str:
        """The header's picture when there is no photo or cover: the filter kind's icon,
        or the chosen main genre's own."""
        if page.kind == "main_genre" and page.current is not None and page.current.key:
            return main_genre_icon(page.current.key)
        return FILTER_KIND_ICONS.get(page.kind, default)

    @staticmethod
    def set_group_icon(
        header: HeaderBox, image: QImage | None, placeholder: str, circle: bool = False
    ) -> None:
        """An artist's or album's picture, and its box in the picture's colour."""
        if image is None:
            header.set_picture(asset_icon(placeholder).pixmap(GROUP_ICON_SIDE, GROUP_ICON_SIDE), None)
        else:
            header.set_picture(QPixmap.fromImage(make_square_icon(image)), image, circle)

    def album_image(self, group: TrackGroup) -> QImage | None:
        """The album's cover, read from its first song, at a size for the screen."""
        return decode_cover(read_track_details(self.tracks[group.rows[0]]).cover)

    def on_artist_updated(self, name: str) -> None:
        """A picture or description arrived from the internet."""
        key = name.casefold()
        for bar in self.filter_bars():
            bar.refresh(key)
        self.stats_tab.artist_updated(name)
        if self._year_review is not None:
            self._year_review.artist_updated()
        page = self.group_pages["artist"]
        if page.current is not None and page.current.key == key:
            self.show_artist_header(page)

    def group_display_rows(self, page: GroupPage) -> list[int]:
        """Library rows of the group on screen, in the order its table shows them."""
        return [page.tracks.library_row(row) for row in page.proxy.source_rows()]

    def play_group_item(self, page: GroupPage, model_index: QModelIndex) -> None:
        """The user double-clicked a song in the artist or album table."""
        row = page.tracks.library_row(page.proxy.mapToSource(model_index).row())
        if row >= 0:
            self.play_now(row, context=self.group_display_rows(page), group=page.source)

    def play_group_page(self, page: GroupPage) -> None:
        """The play button after an artist's or album's name: play the songs in the
        table from the first one (a random one if shuffle is on)."""
        rows = self.group_display_rows(page)
        if rows:
            first = random.choice(rows) if self.play_order.shuffle else rows[0]
            self.play_now(first, context=rows, group=page.source)

    def source_group_rows(self) -> list[int]:
        """Library rows of the tab being played, as its table shows them."""
        if self.source_group == HISTORY_SOURCE:
            return self.history_display_rows()
        return self.group_display_rows(self.group_pages[self.source_group])

    # ----- the History tab -----

    def refresh_history(self) -> None:
        """Show every song that has been played, the most recent first."""
        library = self.library_model
        rows = [row for row in range(library.rowCount()) if library.info(row).last_played]
        rows.sort(key=lambda row: library.info(row).last_played, reverse=True)
        bar = self.window.historyList.verticalScrollBar()
        scroll = bar.value()
        self.history_tracks.set_rows(rows)
        QTimer.singleShot(0, lambda: bar.setValue(scroll))

    def history_display_rows(self) -> list[int]:
        """Library rows of the History table, in the order it shows them."""
        return [self.history_tracks.library_row(row) for row in self.history_proxy.source_rows()]

    def play_history_item(self, model_index: QModelIndex) -> None:
        """The user double-clicked a song in the History table."""
        row = self.history_tracks.library_row(self.history_proxy.mapToSource(model_index).row())
        if row >= 0:
            self.play_now(row, context=self.history_display_rows(), group=HISTORY_SOURCE)

    def saved_play_source(self) -> str:
        """What the session remembers as being played ("" means the library)."""
        if self.source_group is not None:
            return f"{GROUP_SOURCE_PREFIX}{self.source_group}"
        return self.play_source or ""

    def restore_group_source(self, saved: str) -> None:
        """Go back to playing from the tab named by saved_play_source."""
        source = saved[len(GROUP_SOURCE_PREFIX):].partition("/")[0]
        if source in self.group_pages or source == HISTORY_SOURCE:
            self.set_play_source(None)
            self.source_group = source

    # ----- the side list -----

    def load_json_setting(self, key: str) -> list[str]:
        """A list of text saved as JSON (QSettings mangles lists of one item)."""
        try:
            data = json.loads(self.settings.value(key, "[]", type=str))
        except ValueError:
            return []
        return [item for item in data if isinstance(item, str)] if isinstance(data, list) else []

    def save_side_expanded(self) -> None:
        self.settings.setValue("sideListExpanded", json.dumps(sorted(self.side_expanded)))

    def open_side_entries(self, *entries: str) -> None:
        """Make these rows open the next time the list is built."""
        self.side_expanded.update(entries)
        self.save_side_expanded()

    def apply_side_expansion(self) -> None:
        view = self.window.sideList
        for index in self.side_model.opening_indexes():
            view.setExpanded(index, self.side_model.id_of(index) in self.side_expanded)

    def on_side_list_toggled(self, index: QModelIndex, is_open: bool) -> None:
        """A row opened or closed: update its arrow and remember it."""
        self.side_model.set_open(index, is_open)
        entry = self.side_model.id_of(index)
        if is_open != (entry in self.side_expanded):
            (self.side_expanded.add if is_open else self.side_expanded.discard)(entry)
            self.save_side_expanded()

    def refresh_devices(self) -> None:
        """Show the storage devices that are plugged in, if that has changed."""
        devices = connected_devices()
        if devices != self.devices:
            self.devices = devices
            self.side_model.set_devices(devices)
            self.apply_side_expansion()
            self.devices_tab.set_devices(devices)
        elif self.window.devicesTab.isVisible() and not self.device_sync.is_running:
            self.devices_tab.refresh_levels()  # a sync must not be interrupted by these checks

    def show_device_tab(self, folder: str) -> None:
        self.window.podcastsTab.setCurrentWidget(self.window.devicesTab)
        self.devices_tab.select(folder)

    def device_name(self, folder: str) -> str:
        return next((name for name, path in self.devices if path == folder), folder)

    def open_device(self, folder: str) -> None:
        if not open_in_dolphin(folder):
            self.show_status(tr("Could not open {folder}").format(
                folder=folder,
            ) if WINDOWS else tr("Could not start Dolphin"))

    def safely_remove_device(self, folder: str) -> None:
        if self.device_sync.is_running:
            self.show_status(tr("Wait for the synchronisation to finish"))
            return
        self.show_status(tr("Safely removing {device_name}…").format(
            device_name=self.device_name(folder),
        ))
        self.device_ejector.eject(self.device_name(folder), folder)

    def on_device_ejected(self, message: str) -> None:
        self.show_status(message)
        self.refresh_devices()

    def on_side_list_clicked(self, index: QModelIndex) -> None:
        model = self.side_model
        kind = model.kind(index)
        if kind == PLAYLIST:
            self.show_tab_of(self.window.playlistSongList)
            return
        if kind in (PODCAST, STATION):
            self.show_pinned(kind, model.value(index))
        if kind in (SECTION, FOLDER):
            view = self.window.sideList
            view.setExpanded(index, not view.isExpanded(index))
        # Clicking a row that cannot be selected clears the highlight: put it back.
        if self.current_playlist is not None:
            self.playlist_selection.select(
                model.playlist_index(self.current_playlist),
                QItemSelectionModel.SelectionFlag.ClearAndSelect,
            )

    def show_side_menu(self, pos) -> None:
        """Right-click menu of the side list."""
        view = self.window.sideList
        model = self.side_model
        index = view.indexAt(pos)
        kind, value = model.kind(index), model.value(index)
        menu = QMenu(view)

        def add(label, icon_key, callback, enabled=True, target=menu):
            action = target.addAction(self.menu_icons.get(icon_key, QIcon()), label)
            action.setEnabled(enabled)
            action.triggered.connect(lambda _checked=False: callback())

        if kind == PIN or (kind == SECTION and value == COMPUTER_SECTION):
            add(tr("Pin a folder…"), "pin_folder", self.pin_folder)
            if kind == PIN:
                menu.addSeparator()
                add(tr("Open"), "open_folder", lambda: self.open_pinned_folder(value))
                add(tr("Copy path"), "copy", lambda: self.copy_text(value, tr("Path copied")))
                add(tr("Unpin"), "unpin_folder", lambda: self.unpin_folder(value))
        elif kind == DEVICE:
            add(tr("Synchronise…"), "sync_device", lambda: self.show_device_tab(value))
            add(tr("Open in Dolphin"), "open_device", lambda: self.open_device(value))
            add(tr("Safely Remove"), "remove_device", lambda: self.safely_remove_device(value))
        elif kind == SECTION and value == DEVICES_SECTION:
            pass  # nothing to offer yet
        elif kind in (PODCAST, STATION):
            menu.addAction(asset_icon("play"), tr("Play")).triggered.connect(
                lambda _checked=False: self.play_pinned(kind, value)
            )
            menu.addAction(asset_icon("mic" if kind == PODCAST else "radio"), tr("Show")).triggered.connect(
                lambda _checked=False: self.show_pinned(kind, value)
            )
            menu.addSeparator()
            menu.addAction(asset_icon("pin-off"), tr("Unpin from Sidebar")).triggered.connect(
                lambda _checked=False: self.toggle_pin(kind, int(value))
            )
        elif kind == SECTION and value in (PODCASTS_SECTION, STATIONS_SECTION):
            if value == PODCASTS_SECTION:
                hint = menu.addAction(tr("Pin podcasts from their right-click menus"))
            else:
                hint = menu.addAction(tr("Pin stations from their right-click menus"))
            hint.setEnabled(False)
            menu.addAction(tr("Drag a section's title onto another to move it there")).setEnabled(False)
        elif self.playlist_store is not None:
            self.fill_playlist_menu(menu, add, kind, value)
        if not menu.isEmpty():
            menu.exec(view.viewport().mapToGlobal(pos))

    def fill_playlist_menu(self, menu: QMenu, add, kind: str | None, value: str | None) -> None:
        """The menu entries for the Playlists section, a folder or a playlist."""
        name = value if kind == PLAYLIST else None
        chosen = self.selected_playlist_names()
        if name is not None and name in chosen and len(chosen) > 1:
            self.fill_several_playlists_menu(menu, add, chosen)
            return
        if name is not None and name != self.current_playlist:
            self.select_playlist(name)

        if name is not None:
            self.fill_single_playlist_menu(menu, add, name)
            menu.addSeparator()

        folder = value if kind == FOLDER else ""
        add(tr("New playlist…"), "new_playlist", lambda: self.new_playlist(folder=folder))
        add(tr("New auto-playlist…"), "new_auto_playlist", lambda: self.new_auto_playlist(folder=folder))
        add(tr("New folder…"), "new_folder", self.new_playlist_folder)
        add(tr("Import playlist…"), "import_playlist", self.import_playlist)
        if kind == FOLDER:
            menu.addSeparator()
            add(tr("Rename folder…"), "rename_folder", lambda: self.rename_playlist_folder(value))
            add(tr("Delete folder"), "delete_folder", lambda: self.delete_playlist_folder(value))

    def selected_playlist_names(self) -> list[str]:
        """The playlists selected in the side list, in its order."""
        model = self.side_model
        indexes = sorted(self.window.sideList.selectionModel().selectedRows(), key=lambda i: i.row())
        return [model.value(index) for index in indexes if model.kind(index) == PLAYLIST]

    def fill_several_playlists_menu(self, menu: QMenu, add, names: list[str]) -> None:
        """The entries for several selected playlists at once."""
        store = self.playlist_store
        move_menu = menu.addMenu(
            self.menu_icons["move_to_folder"], tr("Move %n playlist(s) to folder", "", len(names))
        )
        add(tr("No folder"), None, lambda: self.move_playlists_to_folder(names, ""), target=move_menu)
        for target in store.folders():
            add(
                target.replace("&", "&&"), None,
                lambda t=target: self.move_playlists_to_folder(names, t), target=move_menu,
            )
        menu.addSeparator()
        add(tr("Delete %n playlist(s)…", "", len(names)), "delete_playlist", lambda: self.delete_playlists(names))

    def move_playlists_to_folder(self, names: list[str], folder: str) -> None:
        for name in names:
            self.move_to_folder(name, folder)

    def delete_playlists(self, names: list[str]) -> None:
        """Delete several playlists after one question."""
        store = self.playlist_store
        if store is None or not names:
            return
        shown = "\n".join(f"• {name}" for name in names[:10])
        if len(names) > 10:
            shown += "\n" + tr("…and {count} more").format(count=len(names) - 10)
        answer = QMessageBox.question(
            self.window,
            tr("Delete playlists"),
            tr("Delete these %n playlist(s)?\n\n{names}\n\nThe songs themselves are not deleted.", "", len(names)).format(
                names=shown,
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        failed = []
        for name in names:
            try:
                store.delete(name)
            except OSError as error:
                failed.append(f"{name}: {error}")
                continue
            if self.play_source == name:
                self.play_source = None
            if self.saved_last_playlist() == name:
                self.settings.remove(self.last_playlist_key(self.loaded_library))
        self.refresh_playlist_list()
        if failed:
            QMessageBox.warning(self.window, tr("Cannot delete playlist"), "\n".join(failed))
        self.show_status(tr("Deleted %n playlist(s)", "", len(names) - len(failed)))

    def fill_single_playlist_menu(self, menu: QMenu, add, name: str) -> None:
        """The entries about one playlist: playing it, its songs, and managing it."""
        store = self.playlist_store
        playlist = store.load(name)
        rows = self.playlist_rows(name)
        has_songs = bool(rows)
        locked = self.side_model.is_locked(name)

        add(tr("Play"), "play_playlist", lambda: self.play_playlist(name), enabled=has_songs)
        add(
            tr("Play next"), "play_next",
            lambda: self.queue_tracks(rows, play_next=True), enabled=has_songs,
        )
        add(
            tr("Add to queue"), "add_to_queue",
            lambda: self.queue_tracks(rows, play_next=False), enabled=has_songs,
        )
        menu.addSeparator()

        add(tr("Copy songs"), "copy", lambda: self.copy_rows(rows), enabled=has_songs)
        add(
            tr("Paste"), "paste",
            lambda: self.add_to_playlist(name, self.clipboard_rows()),
            enabled=bool(self.clipboard_rows()) and not locked,
        )
        menu.addSeparator()

        add(tr("Edit…"), "edit_playlist", lambda: self.edit_playlist(name))
        add(tr("Duplicate"), "duplicate_playlist", lambda: self.duplicate_playlist(name))
        add(tr("Change icon…"), "playlist_icon", self.choose_playlist_icon)
        add(
            tr("Remove icon"), "remove_playlist_icon",
            lambda: self.remove_playlist_icon(name),
            enabled=store.icon_file(name).exists(),
        )
        if not playlist.is_auto:
            add(
                tr("Unlock playlist") if locked else tr("Lock playlist"), "lock_playlist",
                lambda: self.set_playlist_locked(name, not locked),
            )
        add(
            tr("Unpin from top") if playlist.pinned else tr("Pin to top"),
            "unpin_playlist" if playlist.pinned else "pin_playlist",
            lambda: self.set_playlist_pinned(name, not playlist.pinned),
        )
        add(tr("Export playlist…"), "export_playlist", lambda: self.export_playlist(name))

        move_menu = menu.addMenu(self.menu_icons["move_to_folder"], tr("Move to folder"))
        add(
            tr("No folder"), None, lambda: self.move_to_folder(name, ""),
            enabled=bool(playlist.folder), target=move_menu,
        )
        for target in store.folders():
            add(
                target.replace("&", "&&"), None,
                lambda t=target: self.move_to_folder(name, t),
                enabled=target != playlist.folder, target=move_menu,
            )
        menu.addSeparator()
        add(tr("Delete playlist…"), "delete_playlist", lambda: self.delete_playlist(name))

    def ask_folder_name(self, title: str, initial: str = "", ignore: str | None = None) -> str | None:
        """Ask for a folder name until it is valid. None if the user cancels."""
        text = initial
        while True:
            text, accepted = QInputDialog.getText(self.window, title, tr("Folder name:"), text=text)
            if not accepted:
                return None
            problem = self.playlist_store.check_folder_name(text, ignore)
            if problem is None:
                return text.strip()
            QMessageBox.warning(self.window, tr("Folder name"), problem)

    def change_playlist_folders(self, change) -> None:
        """Run a change to the folders and show the result."""
        try:
            change()
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot update folders"), str(error))
            return
        self.refresh_playlist_list(select=self.current_playlist)

    def new_playlist_folder(self) -> None:
        name = self.ask_folder_name(tr("New folder"))
        if name is not None:
            self.open_side_entries(entry_id(SECTION, PLAYLISTS_SECTION))
            self.change_playlist_folders(lambda: self.playlist_store.create_folder(name))

    def rename_playlist_folder(self, old: str) -> None:
        new = self.ask_folder_name(tr("Rename folder"), initial=old, ignore=old)
        if new is None or new == old:
            return
        if entry_id(FOLDER, old) in self.side_expanded:
            self.side_expanded.discard(entry_id(FOLDER, old))
            self.open_side_entries(entry_id(FOLDER, new))
        self.change_playlist_folders(lambda: self.playlist_store.rename_folder(old, new))

    def delete_playlist_folder(self, name: str) -> None:
        answer = QMessageBox.question(
            self.window,
            tr("Delete folder"),
            tr("Delete the folder '{name}'?\n\nThe playlists in it are kept, outside any folder.").format(
                name=name,
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.change_playlist_folders(lambda: self.playlist_store.delete_folder(name))

    def move_to_folder(self, name: str, folder: str) -> None:
        if folder:
            self.open_side_entries(entry_id(FOLDER, folder))
        self.change_playlist_folders(lambda: self.playlist_store.set_folder(name, folder))

    def save_pinned_folders(self) -> None:
        self.settings.setValue("pinnedFolders", json.dumps(self.pinned_folders))
        self.refresh_playlist_list(select=self.current_playlist)

    def pin_folder(self) -> None:
        start_dir = QStandardPaths.writableLocation(QStandardPaths.HomeLocation)
        path = QFileDialog.getExistingDirectory(self.window, tr("Pin a folder"), start_dir)
        if path and path not in self.pinned_folders:
            self.pinned_folders.append(path)
            self.open_side_entries(entry_id(SECTION, COMPUTER_SECTION))
            self.save_pinned_folders()

    def unpin_folder(self, path: str) -> None:
        self.pinned_folders.remove(path)
        self.save_pinned_folders()

    def show_in_file_manager(self, paths: list[Path]) -> None:
        """Open the songs' folder in the file manager with the songs selected.

        Uses the desktop's standard request (org.freedesktop.FileManager1), which
        Dolphin, Files (Nautilus) and others understand; otherwise just the folder.
        """
        existing = [path for path in paths if path.exists()]
        if not existing:
            self.show_status(tr("The file no longer exists"))
            return
        if WINDOWS:
            # Explorer selects one file; it wants the command line exactly like this.
            subprocess.Popen(f'explorer /select,"{existing[0]}"')
            return
        call = QDBusMessage.createMethodCall(
            "org.freedesktop.FileManager1",
            "/org/freedesktop/FileManager1",
            "org.freedesktop.FileManager1",
            "ShowItems",
        )
        call.setArguments([[QUrl.fromLocalFile(str(p)).toString() for p in existing], ""])
        reply = QDBusConnection.sessionBus().call(call, QDBus.CallMode.Block, 3000)
        if reply.type() == QDBusMessage.MessageType.ErrorMessage:
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(existing[0].parent))):
                self.show_status(tr("Could not open {parent}").format(parent=existing[0].parent))

    def open_pinned_folder(self, path: str) -> None:
        """Open a pinned folder in the system's file manager."""
        if not Path(path).is_dir():
            self.show_status(tr("This folder no longer exists: {path}").format(path=path))
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            self.show_status(tr("Could not open {path}").format(path=path))

    # ----- playlists -----

    def load_playlists(self) -> None:
        """Open the playlists of the loaded library (none if no library is loaded)."""
        library = self.loaded_library
        self.playlist_store = (
            PlaylistStore(library.db_path.parent / "playlists") if library else None
        )
        self.current_playlist = None
        self.play_source = None
        self.source_group = None
        self.refresh_playlist_list(select=self.saved_last_playlist())

    def last_playlist_key(self, library: LibraryInfo) -> str:
        """The setting that holds a library's last played playlist."""
        return f"lastPlaylist/{library.id}"

    def saved_last_playlist(self) -> str | None:
        """The last playlist played in the loaded library, if any."""
        if self.loaded_library is None:
            return None
        key = self.last_playlist_key(self.loaded_library)
        return self.settings.value(key, "", type=str) or None

    def set_play_source(self, name: str | None) -> None:
        """Note which list is being played: a playlist's name, or None for the library."""
        self.play_source = name
        self.source_group = None
        if name is not None and self.loaded_library is not None:
            self.settings.setValue(self.last_playlist_key(self.loaded_library), name)

    def play_source_rows(self) -> list[int]:
        """Library rows of the list being played, in the order they are played."""
        if self.source_group is not None:
            rows = self.source_group_rows()
            if rows:
                return rows
        name = self.play_source
        if name is None:
            return self.display_rows()
        rows = (
            self.playlist_display_rows()  # on screen, so its sort order applies
            if name == self.current_playlist
            else self.filtered_playlist_rows(name)
        )
        return rows or self.display_rows()

    def rows_by_relative_path(self) -> dict[str, int]:
        if self.loaded_library is None:
            return {}
        return {self.relative_path(path): row for row, path in enumerate(self.tracks)}

    def playlist_rows(self, name: str) -> list[int]:
        """Library rows of a playlist's songs, in the order it was saved, or in the
        one its settings always sort it in."""
        if self.playlist_store is None:
            return []
        playlist = self.playlist_store.load(name)
        if playlist.is_auto:
            rows = self.auto_playlist_rows(playlist)
        else:
            rows_by_rel = self.rows_by_relative_path()
            rows = [rows_by_rel[rel] for rel in playlist.tracks if rel in rows_by_rel]
        return self.sorted_playlist_rows(rows, playlist.sort)

    def sorted_playlist_rows(self, rows: list[int], sort: dict | None) -> list[int]:
        """Library rows in the order a playlist's settings sort it in (see Playlist.sort)."""
        column = built_in_column(sort["by"]) if sort else None
        if column is None:
            return rows
        info = self.library_model.info
        then = (lambda row: column.then_key(info(row))) if column.then_key else None
        group = (lambda row: column.group_key(info(row))) if column.group_key else None
        return sort_rows(
            rows, lambda row: column.sort_key(info(row)), then, sort["descending"], group
        )

    @staticmethod
    def main_genre_text(info) -> str:
        """A song's main genres for an auto-playlist rule, as in "Jazz; Rock": each
        in English and in the chosen language, so a rule can name it either way."""
        names = main_genres(split_genres(info.genre))
        shown = dict.fromkeys([*names, *(tr(name) for name in names)])
        return "; ".join(shown)

    def auto_playlist_rows(self, playlist: Playlist) -> list[int]:
        """Library rows of a playlist's songs: in library order, or as its limit chose
        them. The songs added by hand are among them, or come after a limit's."""
        library = self.loaded_library
        if library is None:
            return []
        rules = playlist.rules
        key = json.dumps(
            [rules, playlist.match_any, playlist.no_duplicates, playlist.limit], sort_keys=True
        )
        seed = self.auto_playlist_seeds.setdefault(key, random.getrandbits(32))
        key += json.dumps(sorted(playlist.excluded))
        if key not in self.auto_playlist_cache:
            names = sorted(
                {rule["tag"] for rule in rules} - {"rating", TIME_TAG, PLAYS_TAG, MAIN_GENRE_TAG}
            )
            uses_main_genre = any(rule["tag"] == MAIN_GENRE_TAG for rule in rules)

            def tags_of(row: int, path: Path) -> dict[str, str]:
                """The song's tags, plus what MusicHive itself knows about it."""
                info = self.library_model.info(row)
                return {
                    **values.get(self.relative_path(path), {}),
                    "rating": str(info.rating),  # 0 for an unrated song
                    TIME_TAG: str((info.duration_ms or 0) // 1000),
                    PLAYS_TAG: str(info.play_count),  # 0 for a song never played
                    MAIN_GENRE_TAG: self.main_genre_text(info) if uses_main_genre else "",
                }

            try:
                values = library_db.load_tag_values(library.db_path, names)
            except sqlite3.Error:
                values = {}
            rows = [
                row
                for row, path in enumerate(self.tracks)
                if song_matches(rules, tags_of(row, path), playlist.match_any)
            ]
            if playlist.excluded:
                rows = self.without_excluded(rows, playlist)
            if playlist.no_duplicates:
                rows = self.without_duplicates(rows)
            if playlist.limit is not None:
                rows = apply_limit(
                    rows, self.library_model.info, self.album_key, playlist.limit, seed
                )
            self.auto_playlist_cache[key] = rows
        matching = self.auto_playlist_cache[key]
        if not playlist.tracks:
            return list(matching)
        rows_by_rel = self.rows_by_relative_path()
        added = [rows_by_rel[rel] for rel in playlist.tracks if rel in rows_by_rel]
        if playlist.no_duplicates:  # the copy added by hand is the one to keep
            chosen = set(added)
            kept = set(self.without_duplicates(added + [r for r in matching if r not in chosen]))
            matching = [row for row in matching if row in kept or row in chosen]
        return with_added(matching, added, in_order=playlist.limit is None)

    def album_key(self, row: int) -> str:
        """Which album a song is on, as the Albums tab groups them: the album's name,
        and its album artist or else its folder. "" for a song without an album."""
        info = self.library_model.info(row)
        if info is None or not 0 <= row < len(self.tracks):
            return ""
        return group_key("album", info, self.tracks[row].parent)

    def without_excluded(self, rows: list[int], playlist: Playlist) -> list[int]:
        """The rows without the songs an auto-playlist excludes. If it filters out
        duplicates, their copies on other albums go too: they are the same song."""
        excluded = set(playlist.excluded)
        left_out = {row for row in rows if self.relative_path(self.tracks[row]) in excluded}

        def song_key(row: int):
            info = self.library_model.info(row)
            return library_db.track_key(info.artist, info.title) if info.artist else None

        keys = set()
        if playlist.no_duplicates:
            keys = {song_key(row) for row in left_out} - {None}
        return [
            row for row in rows
            if row not in left_out and not (keys and song_key(row) in keys)
        ]

    def without_duplicates(self, rows: list[int]) -> list[int]:
        """Keep the first of the songs with the same artist and title.

        Without an artist there is too little to tell two songs are the same.
        """
        seen: set[str] = set()
        kept = []
        for row in rows:
            info = self.library_model.info(row)
            key = library_db.track_key(info.artist, info.title) if info.artist else None
            if key is None or key not in seen:
                kept.append(row)
            if key is not None:
                seen.add(key)
        return kept

    def is_auto_playlist(self, name: str | None) -> bool:
        store = self.playlist_store
        return store is not None and name is not None and store.load(name).is_auto

    def refresh_playlist_list(self, select: str | None = None) -> None:
        """Re-read the playlists (names, icons, song counts) and show one of them."""
        store = self.playlist_store
        names = store.names() if store is not None else []
        entries = []
        for name in names:
            playlist = store.load(name)
            entries.append(
                (name, playlist.folder, playlist.read_only, playlist.is_auto, playlist.pinned)
            )
        self.device_sync.set_playlists(names)
        folders = store.folders() if store is not None else []
        self.side_model.rebuild(folders, entries, self.pinned_folders)
        self.apply_side_expansion()

        target = select if select in names else (names[0] if names else None)
        if target is None:
            self.show_playlist(None)
        else:
            self.select_playlist(target)

    def on_playlist_selected(self, current: QModelIndex, previous: QModelIndex) -> None:
        if self.side_model.kind(current) == PLAYLIST:
            self.show_playlist(self.side_model.value(current))

    def select_playlist(self, name: str) -> None:
        index = self.side_model.playlist_index(name)
        if not index.isValid():
            return
        self.playlist_selection.setCurrentIndex(
            index, QItemSelectionModel.SelectionFlag.ClearAndSelect
        )
        if self.current_playlist != name:  # the selection did not change on its own
            self.show_playlist(name)

    def show_playlist(self, name: str | None) -> None:
        """Show a playlist's name, icon, stats and songs (None shows an empty tab)."""
        self.current_playlist = name
        self.tab_names_changed()
        w = self.window
        store = self.playlist_store
        w.playlistEditButton.setEnabled(bool(name) and store is not None)
        w.playlistPlayButton.setEnabled(bool(name) and store is not None)
        if not name or store is None:
            self.playlist_tracks.set_playlist(None, [], False)
            self.lock_playlist_sorting(None)
            self.playlist_filter.clear()
            self.header_labels["playlistsTabPlaylistName"].set_text(tr(NO_PLAYLIST_TEXT))
            self.header_labels["playlistsTabStats"].set_text("")
            self.playlist_description.set_text("")
            self.show_playlist_icon(None)
            self.show_lock_state(None, False)
            return

        rows = self.playlist_rows(name)
        playlist = store.load(name)
        shown = self.playlist_filter.show(name, rows, playlist.filter_kind, playlist.filter_value)
        sorted_by = built_in_column(playlist.sort["by"]) if playlist.sort else None
        self.lock_playlist_sorting(sorted_by)
        self.playlist_tracks.set_playlist(
            name,
            shown,
            playlist.read_only,
            sorted_by.label if sorted_by else "",
            playlist.is_auto,
        )
        self.show_lock_state(name, playlist.read_only)
        w.playlistLockButton.setVisible(not playlist.is_auto)  # there is no locking one
        self.header_labels["playlistsTabPlaylistName"].set_text(name)
        self.header_labels["playlistsTabStats"].set_text(self.describe_playlist(shown))
        self.playlist_description.set_text(playlist.description)
        self.show_playlist_icon(name)

    def lock_playlist_sorting(self, column) -> None:
        """While a playlist that its settings sort (by built-in `column`) is shown,
        the table shows that order and clicking a column title does not change
        it. None gives the table its own sort back."""
        view = self.window.playlistSongList
        header = view.horizontalHeader()
        if column is not None:
            if self.playlist_table_sort is None:
                section = header.sortIndicatorSection()
                columns = self.playlist_proxy.columns
                key = columns[section].key if 0 <= section < len(columns) else None
                self.playlist_table_sort = (key, header.sortIndicatorOrder())
                view.sortByColumn(-1, Qt.SortOrder.AscendingOrder)  # the order it is given
            header.setSectionsClickable(False)
            header.setToolTip(
                tr("Always sorted by {field}; change that in the playlist's settings").format(
                    field=column.label
                )
            )
            self.playlist_proxy.fixed_key = column.key
            return
        self.playlist_proxy.fixed_key = ""
        if self.playlist_table_sort is not None:
            key, order = self.playlist_table_sort
            self.playlist_table_sort = None
            header.setSectionsClickable(True)
            header.setToolTip("")
            keys = [c.key for c in self.playlist_proxy.columns]
            view.sortByColumn(keys.index(key) if key in keys else -1, order)

    def filtered_playlist_rows(self, name: str) -> list[int]:
        """Library rows of a playlist's songs that pass its filter."""
        if self.playlist_store is None:
            return []
        playlist = self.playlist_store.load(name)
        return self.playlist_filter.filtered(
            self.playlist_rows(name), playlist.filter_kind, playlist.filter_value
        )

    def save_playlist_filter(self, kind: str, value: str) -> None:
        store = self.playlist_store
        name = self.current_playlist
        if store is None or name is None:
            return
        try:
            store.set_filter(name, kind, value)
        except OSError as error:
            self.show_status(tr("Cannot save the filter: {error}").format(error=error))
            return
        self.playlist_edited(name)

    def describe_playlist(self, rows: list[int]) -> str:
        total_ms = sum(self.library_model.info(row).duration_ms or 0 for row in rows)
        return tr("%n Song(s), {duration}", "", len(rows)).format(
            duration=format_long_duration(total_ms, seconds=True)
        )

    def playlist_pixmap(self, name: str | None, side: int) -> QPixmap:
        """The playlist's icon at `side` pixels, or the placeholder if it has none."""
        store = self.playlist_store
        if name and store is not None and store.icon_file(name).exists():
            image = QImage(str(store.icon_file(name)))
            if not image.isNull():
                scaled = image.scaled(
                    side,
                    side,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                return QPixmap.fromImage(scaled)
        placeholder = (
            self.auto_playlist_placeholder if self.is_auto_playlist(name) else self.playlist_placeholder
        )
        return placeholder.pixmap(side, side)

    def show_playlist_icon(self, name: str | None) -> None:
        """Show the playlist's icon in the widget at the top of the tab."""
        store = self.playlist_store
        gif = store.animated_icon(name) if name and store is not None else None
        chosen = store.load(name).colour if name and store is not None else ""
        self.playlist_colour = QColor(chosen) if chosen and QColor(chosen).isValid() else None
        playing = self.tab_icon_animation
        if playing is not None:
            if playing.matches(gif):
                # Already on screen: don't restart it, but its colour may have changed.
                automatic = box_colour(QImage(str(store.icon_file(name))))
                self.playlist_header.set_colour(self.playlist_colour or automatic)
                return
            playing.dispose()
            self.tab_icon_animation = None

        widget = self.window.playlistsTabIcon
        side = min(widget.width(), widget.height()) - (0 if hasattr(widget, "setPixmap") else 8)
        if side < 32:  # the tab has not been laid out yet
            side = 96
        pixmap = self.playlist_pixmap(name, side)
        own_icon = bool(name and store is not None and store.icon_file(name).exists())
        self.set_tab_icon(pixmap, colour_from=pixmap.toImage() if own_icon else None)

        if gif is not None:
            self.tab_icon_animation = IconAnimation(gif)
            self.tab_icon_animation.frame_ready.connect(
                lambda frame: self.set_tab_icon(QPixmap.fromImage(frame), recolour=False)
            )
            self.tab_icon_animation.start()

    def set_tab_icon(
        self, pixmap: QPixmap, colour_from: QImage | None = None, recolour: bool = True
    ) -> None:
        """Show the playlist's picture. Its box takes a colour from `colour_from`
        (None: the usual colour), unless `recolour` is off (a frame of a GIF)."""
        widget = self.window.playlistsTabIcon
        if hasattr(widget, "setPixmap"):
            if recolour:
                self.playlist_header.set_picture(pixmap, colour_from)
                if self.playlist_colour is not None:  # chosen in the playlist window
                    self.playlist_header.set_colour(self.playlist_colour)
            else:
                self.playlist_header.set_frame(pixmap)
        else:
            widget.setIcon(QIcon(pixmap))
            widget.setIconSize(pixmap.size())

    def choose_playlist_icon(self) -> None:
        store = self.playlist_store
        name = self.current_playlist
        if store is None or name is None:
            self.show_status(tr("Select or create a playlist first"))
            return
        start_dir = QStandardPaths.writableLocation(QStandardPaths.PicturesLocation)
        path, _ = QFileDialog.getOpenFileName(
            self.window,
            tr("Choose an icon for the playlist"),
            start_dir,
            tr("Images (*.png *.jpg *.jpeg *.webp *.bmp *.gif)"),
        )
        if not path:
            return
        image = QImage(path)
        if image.isNull():
            QMessageBox.warning(self.window, tr("Playlist icon"), tr("That image could not be read."))
            return
        animation = Path(path) if is_animated_gif(path) else None
        if self.save_playlist_icon(name, make_square_icon(image), animation):
            self.refresh_playlist_list(select=name)

    def save_playlist_icon(
        self, name: str, image: QImage, animation: Path | None = None
    ) -> bool:
        """Store a playlist's icon, telling the user if that fails.

        `image` is the still icon; `animation` is the GIF to play, if there is one.
        """
        store = self.playlist_store
        try:
            store.folder.mkdir(parents=True, exist_ok=True)
            saved = image.save(str(store.icon_file(name)), "PNG")
            if saved:
                store.set_animated_icon(name, animation)
        except OSError:
            saved = False
        if not saved:
            QMessageBox.warning(self.window, tr("Playlist icon"), tr("The icon could not be saved."))
        return saved

    def remove_playlist_icon(self, name: str) -> None:
        if self.playlist_store is not None:
            self.playlist_store.remove_icon(name)
            self.refresh_playlist_list(select=name)

    def ask_playlist_name(
        self, title: str, label: str, initial: str = "", ignore: str | None = None
    ) -> str | None:
        """Ask for a playlist name until it is valid. None if the user cancels."""
        text = initial
        while True:
            text, accepted = QInputDialog.getText(self.window, title, label, text=text)
            if not accepted:
                return None
            problem = self.playlist_store.check_name(text, ignore)
            if problem is None:
                return text.strip()
            QMessageBox.warning(self.window, tr("Playlist name"), problem)

    def new_playlist(self, add_rows: list[int] | None = None, folder: str = "") -> None:
        """Create a playlist, in `folder` if given, and add songs if `add_rows` is given."""
        store = self.playlist_store
        if store is None:
            return
        details = self.ask_playlist_details(tr("New playlist"))
        if details is None:
            return
        name = details.name
        try:
            store.save(Playlist(name, self.relative_paths(add_rows or []), folder=folder))
            self.save_playlist_details(name, details)
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot create playlist"), str(error))
            return
        self.open_side_entries(entry_id(SECTION, PLAYLISTS_SECTION))
        if folder:
            self.open_side_entries(entry_id(FOLDER, folder))
        self.refresh_playlist_list(select=name)
        if add_rows:
            self.show_status(tr("Added {songs} to {name}").format(
                songs=self.describe_songs(add_rows),
                name=name,
            ))

    def ask_playlist_details(
        self,
        window_title: str,
        name: str = "",
        description: str = "",
        rules: list[dict] | None = None,
        match_any: bool = False,
        no_duplicates: bool = False,
        limit: dict | None = None,
        equaliser: str = "",
        visualiser: str = "",
        colour: str = "",
        sort: dict | None = None,
        added: list[str] | None = None,
        excluded: list[str] | None = None,
    ) -> PlaylistDetails | None:
        """Open the playlist window, or the auto-playlist one if `rules` is given
        (`added` and `excluded` then hold the songs added to it and kept out by hand).

        None if the user cancels.
        """
        store = self.playlist_store
        icon = None
        if name and store.icon_file(name).exists():
            loaded = QImage(str(store.icon_file(name)))
            icon = loaded if not loaded.isNull() else None
        arguments = (
            self.window,
            self.playlist_placeholder if rules is None else self.auto_playlist_placeholder,
            lambda text: store.check_name(text, name or None),
            window_title,
            name,
            description,
            icon,
            store.animated_icon(name) if name else None,
            equaliser,
            visualiser,
            equaliser_preset_names(self.settings),
            visualiser_preset_names(self.settings),
            colour,
            sort,
        )
        if rules is None:
            return PlaylistEditDialog(PLAYLIST_EDIT_UI_FILE, *arguments).run()
        row_of = self.rows_by_relative_path() if added or excluded else {}
        added_songs, excluded_songs = (
            [self.song_entry(rel, row_of.get(rel, -1)) for rel in paths or []]
            for paths in (added, excluded)
        )
        return AutoPlaylistEditDialog(
            AUTO_PLAYLIST_EDIT_UI_FILE,
            AUTO_PLAYLIST_RULE_UI_FILE,
            self.rule_tag_choices(rules),
            rules,
            match_any,
            no_duplicates,
            limit,
            added_songs,
            excluded_songs,
            self.find_song_entries,
            self.rules_match_song,
            *arguments,
        ).run()

    def song_entry(self, rel_path: str, row: int) -> SongEntry:
        """A song as the auto-playlist window lists it."""
        info = self.library_model.info(row)
        if info is None:  # no longer in the library: its file name has to do
            return SongEntry(rel_path, Path(rel_path).name)
        return SongEntry(
            rel_path, info.title or Path(rel_path).stem, info.artist or "", info.album or ""
        )

    def find_song_entries(self, text: str, limit: int) -> list[SongEntry]:
        """The first songs containing every word of `text` in any tag, like the Songs
        tab's search; those whose title starts with it come first. It runs while
        typing, so only the songs it gives are looked up."""
        words = text_key(text).split()
        start = " ".join(words)
        by_title, others = [], []
        for row, tags in enumerate(self.search_index()):  # each text starts with the title
            if all(word in tags for word in words):
                (by_title if tags.startswith(start) else others).append(row)
        return [
            self.song_entry(self.relative_path(self.tracks[row]), row)
            for row in (by_title + others)[:limit]
        ]

    def rules_match_song(
        self,
        rel_path: str,
        excluded: list[str],
        rules: list[dict],
        match_any: bool,
        no_duplicates: bool,
        limit: dict | None,
    ) -> bool:
        """Whether an auto-playlist with these rules has the song, without adding it."""
        path = self.loaded_library.root / rel_path
        playlist = Playlist(
            "", rules=rules, match_any=match_any, no_duplicates=no_duplicates, limit=limit,
            excluded=excluded,
        )
        return any(self.tracks[row] == path for row in self.auto_playlist_rows(playlist))

    def rule_tag_choices(self, rules: list[dict]) -> list[tuple[str, str]]:
        """The tags an auto-playlist's rules can use, as (name, title) by title."""
        library = self.loaded_library
        try:
            names = library_db.all_tag_names(library.db_path) if library else []
        except sqlite3.Error:
            names = []
        names = {*names, *COMMON_RULE_TAGS, *(rule["tag"] for rule in rules)}
        titled = [(name, tag_column(name).title) for name in names]
        return sorted(titled, key=lambda choice: choice[1].casefold())

    def new_auto_playlist(self, folder: str = "") -> None:
        """Create a playlist that fills itself from rules."""
        store = self.playlist_store
        if store is None:
            return
        details = self.ask_playlist_details(tr("New auto-playlist"), rules=[])
        if details is None:
            return
        try:
            store.save(Playlist(details.name, folder=folder, rules=details.rules))
            self.save_playlist_details(details.name, details)
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot create playlist"), str(error))
            return
        self.open_side_entries(entry_id(SECTION, PLAYLISTS_SECTION))
        if folder:
            self.open_side_entries(entry_id(FOLDER, folder))
        self.refresh_playlist_list(select=details.name)

    def save_playlist_details(self, name: str, details: PlaylistDetails) -> None:
        """Store the description and image from the playlist window. Raises OSError."""
        store = self.playlist_store
        store.set_description(name, details.description)
        store.set_presets(name, details.equaliser, details.visualiser)
        store.set_colour(name, details.colour)
        store.set_sort(name, details.sort)
        if details.rules is not None:
            store.set_rules(
                name, details.rules, details.match_any, details.no_duplicates, details.limit
            )
        if details.added is not None:
            store.set_by_hand(name, details.added, details.excluded or [])
        if details.icon_changed:
            if details.icon is None:
                store.remove_icon(name)
            else:
                self.save_playlist_icon(name, details.icon, details.animation)

    def edit_playlist(self, name: str | None = None) -> None:
        """Open the playlist window for a playlist (by default the one on screen)."""
        store = self.playlist_store
        name = name or self.current_playlist
        if store is None or name is None:
            self.show_status(tr("Select or create a playlist first"))
            return
        playlist = store.load(name)
        details = self.ask_playlist_details(
            tr("Edit auto-playlist") if playlist.is_auto else tr("Edit playlist"),
            name,
            playlist.description,
            playlist.rules,
            playlist.match_any,
            playlist.no_duplicates,
            playlist.limit,
            playlist.equaliser,
            playlist.visualiser,
            playlist.colour,
            playlist.sort,
            playlist.tracks,
            playlist.excluded,
        )
        if details is None:
            return
        current = name
        try:
            if details.name != name:
                self.move_playlist(name, details.name)
                current = details.name
            self.save_playlist_details(current, details)
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot update playlist"), str(error))
        bar = self.window.playlistSongList.verticalScrollBar()
        scroll = bar.value()
        self.refresh_playlist_list(select=current)
        QTimer.singleShot(0, lambda: bar.setValue(scroll))
        changed_order = details.rules is not None or details.sort != playlist.sort
        if changed_order and current == self.play_source and self.current_index >= 0:
            self.update_play_context()  # the rules or sorting may have changed what comes next
        if current == self.play_source:
            self.apply_sound_presets()  # its presets may have changed

    def move_playlist(self, old: str, new: str) -> None:
        """Rename a playlist and everything that refers to it. Raises OSError."""
        self.playlist_store.rename(old, new)
        if self.play_source == old:
            self.play_source = new
        if self.saved_last_playlist() == old:
            self.settings.setValue(self.last_playlist_key(self.loaded_library), new)

    def duplicate_playlist(self, name: str) -> None:
        """Make a copy of a playlist, next to it, and show the copy."""
        store = self.playlist_store
        if store is None:
            return
        new = store.copy_name(name)
        try:
            store.duplicate(name, new)
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot duplicate playlist"), str(error))
            return
        self.refresh_playlist_list(select=new)
        self.show_status(tr("Created '{new}'").format(new=new))

    def delete_playlist(self, name: str) -> None:
        store = self.playlist_store
        if store is None:
            return
        answer = QMessageBox.question(
            self.window,
            tr("Delete playlist"),
            tr("Delete the playlist '{name}'?\n\nThe songs themselves are not deleted.").format(
                name=name,
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            store.delete(name)
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot delete playlist"), str(error))
            return
        if self.play_source == name:
            self.play_source = None
        if self.saved_last_playlist() == name:
            self.settings.remove(self.last_playlist_key(self.loaded_library))
        self.refresh_playlist_list()

    def relative_paths(self, rows: list[int]) -> list[str]:
        """Library-relative paths of these library rows (rows that no longer exist are left out)."""
        return [self.relative_path(self.tracks[row]) for row in rows if 0 <= row < len(self.tracks)]

    def describe_songs(self, rows: list[int]) -> str:
        """For messages: a song's title in quotes, or "3 songs"."""
        if len(rows) == 1:
            return f"'{self.library_model.info(rows[0]).title}'"
        return tr("%n song(s)", "", len(rows))

    def add_to_playlist(self, name: str, rows: list[int], before: int = -1) -> None:
        """Add songs to a playlist, in front of library row `before` (-1 means the end).
        Warns about songs that are in it already."""
        store = self.playlist_store
        if store is None:
            return
        if self.side_model.is_locked(name):
            self.show_status(tr("'{name}' is locked").format(name=name))
            return
        paths = self.relative_paths(rows)
        anchor = self.relative_paths([before])
        playlist = store.load(name)
        if playlist.is_auto:
            by_hand = set(playlist.tracks)
            in_it = set(self.playlist_rows(name))
            matching = [
                row for row, path in zip(rows, paths) if row in in_it and path not in by_hand
            ]
            if matching and not ask_add_matching(
                self.window, self.already_in_text(matching, name)
            ):
                left_out = set(matching)
                rows = [row for row in rows if row not in left_out]
                paths = self.relative_paths(rows)
                if not rows:
                    return
        present = set(playlist.tracks)
        repeated = [row for row, path in zip(rows, paths) if path in present]
        try:
            added = store.add_tracks(name, paths, anchor[0] if anchor else None)
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot add to playlist"), str(error))
            return
        if added == len(paths):
            self.show_status(tr("Added {songs} to {name}").format(
                songs=self.describe_songs(rows),
                name=name,
            ))
        elif added:
            self.show_status(tr("Added {added} songs to {name} ({already} already there)").format(
                added=added,
                name=name,
                already=len(paths) - added,
            ))
        self.playlist_edited(name)
        if repeated:
            QMessageBox.warning(
                self.window, tr("Already in the playlist"), self.already_in_text(repeated, name)
            )

    def already_in_text(self, rows: list[int], name: str) -> str:
        if len(rows) == 1:
            message = tr("{what} is already in {name}")
        else:
            message = tr("{what} are already in {name}")
        return message.format(what=self.describe_songs(rows), name=name)

    def add_to_shown_playlist(self, rows: list[int], before: int) -> None:
        """Songs from elsewhere were dropped on the playlist table."""
        if self.current_playlist is not None:
            self.add_to_playlist(self.current_playlist, rows, before)

    def rearrange_playlist(self, rows: list[int], before: int) -> None:
        """Songs were dragged within the playlist table."""
        store = self.playlist_store
        name = self.current_playlist
        if store is None or name is None:
            return
        anchor = self.relative_paths([before])
        try:
            store.move_tracks(name, self.relative_paths(rows), anchor[0] if anchor else None)
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot update playlist"), str(error))
            return
        self.playlist_edited(name, select=rows)

    def playlist_edited(self, name: str, select: list[int] | None = None) -> None:
        """A playlist's songs changed: update what is on screen and what plays next.

        The song table keeps its scroll position, and its selection (or, if
        `select` is given, those library rows become the selection).
        """
        self.refresh_playlist_entry(name)
        if name == self.current_playlist:
            bar = self.window.playlistSongList.verticalScrollBar()
            scroll = bar.value()
            keep = self.selected_library_rows("playlist") if select is None else select
            self.show_playlist(name)
            self.select_playlist_songs(keep)
            QTimer.singleShot(0, lambda: bar.setValue(scroll))
        if name == self.play_source and self.current_index >= 0:
            self.play_order.context_changed(self.play_source_rows())
            self.refresh_upcoming(keep_scroll=True)

    def refresh_playlist_entry(self, name: str) -> None:
        """Update a playlist's row in the side list."""
        self.side_model.set_locked(name, self.playlist_store.load(name).read_only)

    def select_playlist_songs(self, rows: list[int]) -> None:
        """Make these library rows the selection in the playlist table."""
        wanted = set(rows)
        selection = QItemSelection()
        first = QModelIndex()
        for position, row in enumerate(self.playlist_display_rows()):
            if row in wanted:
                index = self.playlist_proxy.index(position, 0)
                selection.select(index, index)
                first = first if first.isValid() else index
        model = self.window.playlistSongList.selectionModel()
        model.select(
            selection,
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )
        # The selection needs an anchor, or the next Shift-click starts from the top.
        model.setCurrentIndex(first, QItemSelectionModel.SelectionFlag.NoUpdate)

    def remove_from_playlist(self, rows: list[int]) -> None:
        """Remove songs from the playlist on screen (their files are not touched)."""
        store = self.playlist_store
        name = self.current_playlist
        if store is None or name is None:
            return
        try:
            store.remove_tracks(name, self.relative_paths(rows))
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot update playlist"), str(error))
            return
        self.playlist_edited(name, select=[])
        if self.is_auto_playlist(name):
            staying = set(self.playlist_rows(name))
            if any(row in staying for row in rows):
                self.show_status(tr("What matches the playlist's rules stays in it"))

    def exclude_from_playlist(self, rows: list[int]) -> None:
        """Keep songs out of the auto-playlist on screen, even if they match its rules."""
        store = self.playlist_store
        name = self.current_playlist
        if store is None or name is None:
            return
        try:
            store.exclude_tracks(name, self.relative_paths(rows))
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot update playlist"), str(error))
            return
        self.playlist_edited(name, select=[])
        self.show_status(tr("Excluded {songs} from {name}").format(
            songs=self.describe_songs(rows), name=name,
        ))

    # ----- locking -----

    def show_lock_state(self, name: str | None, locked: bool) -> None:
        """Match the lock button at the top of the Playlists tab to a playlist."""
        button = self.window.playlistLockButton
        button.setEnabled(name is not None)
        button.setChecked(locked)
        # The button has no background, so its icon shows whether the playlist is locked.
        button.setIcon(asset_icon("lock" if locked else "lock-open"))
        button.setToolTip(
            tr("Locked: songs cannot be added or rearranged. Click to unlock.")
            if locked
            else tr("Lock this playlist so songs cannot be added or rearranged.")
        )

    def on_playlist_lock_clicked(self, checked: bool) -> None:
        if self.current_playlist is not None:
            self.set_playlist_locked(self.current_playlist, checked)

    def set_playlist_pinned(self, name: str, pinned: bool) -> None:
        """Show a playlist at the top of the side list's playlists, or among the others."""
        store = self.playlist_store
        if store is None:
            return
        try:
            store.set_pinned(name, pinned)
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot update playlist"), str(error))
            return
        self.refresh_playlist_list(select=self.current_playlist or name)

    def set_playlist_locked(self, name: str, locked: bool) -> None:
        store = self.playlist_store
        if store is None:
            return
        try:
            store.set_locked(name, locked)
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot update playlist"), str(error))
        locked = store.load(name).locked  # what was really saved
        self.refresh_playlist_entry(name)
        if name == self.current_playlist:
            self.playlist_tracks.locked = locked
            self.show_lock_state(name, locked)
        if locked:
            self.show_status(tr("Locked '{name}'").format(name=name))
        else:
            self.show_status(tr("Unlocked '{name}'").format(name=name))

    # ----- importing and exporting -----

    def import_playlist(self) -> None:
        """Make a new playlist from the songs of an .m3u or .m3u8 file."""
        store = self.playlist_store
        if store is None:
            self.show_status(tr("Choose a library first"))
            return
        start_dir = QStandardPaths.writableLocation(QStandardPaths.MusicLocation)
        chosen, _ = QFileDialog.getOpenFileName(
            self.window, tr("Import playlist"), start_dir, tr("Playlists (*.m3u8 *.m3u);;All files (*)")
        )
        if not chosen:
            return
        file = Path(chosen)
        try:
            listed = list(dict.fromkeys(read_m3u(file)))
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot import playlist"), str(error))
            return

        rows_by_path = {path: row for row, path in enumerate(self.tracks)}
        rows = []
        for path in listed:
            row = rows_by_path.get(path, rows_by_path.get(path.resolve(), -1))
            if row >= 0:
                rows.append(row)
        rows = list(dict.fromkeys(rows))
        if not rows:
            QMessageBox.information(
                self.window,
                tr("Import playlist"),
                tr("None of the songs in that playlist are in the current library."),
            )
            return

        name = self.ask_playlist_name(tr("Import playlist"), tr("Name of the new playlist:"), file.stem)
        if name is None:
            return
        try:
            store.save(Playlist(name, self.relative_paths(rows)))
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot import playlist"), str(error))
            return
        self.refresh_playlist_list(select=name)
        self.show_tab_of(self.window.playlistSongList)
        missing = len(listed) - len(rows)
        message = tr("Imported %n song(s) into {name}", "", len(rows)).format(name=name)
        if missing:
            message += tr(" ({missing} not found in this library)").format(missing=missing)
        self.show_status(message)

    def export_playlist(self, name: str | None = None) -> None:
        """Save a playlist (by default the one on screen) as .m3u8 or .m3u."""
        name = name or self.current_playlist
        if name is None or self.playlist_store is None:
            self.show_status(tr("Select a playlist to export first"))
            return
        start_dir = Path(QStandardPaths.writableLocation(QStandardPaths.MusicLocation))
        chosen, used_filter = QFileDialog.getSaveFileName(
            self.window,
            tr("Export playlist"),
            str(start_dir / f"{name}.m3u8"),
            f"{tr(M3U8_FILTER)};;{tr(M3U_FILTER)}",
        )
        if not chosen:
            return
        file = Path(chosen)
        if file.suffix.lower() not in (".m3u", ".m3u8"):
            suffix = ".m3u" if used_filter == tr(M3U_FILTER) else ".m3u8"
            file = file.with_name(file.name + suffix)

        tracks = []
        for row in self.playlist_rows(name):
            info = self.library_model.info(row)
            seconds = info.duration_ms // 1000 if info.duration_ms else -1
            label = f"{info.artist} - {info.title}" if info.artist else info.title
            tracks.append(M3uTrack(self.tracks[row], seconds, label))
        try:
            write_m3u(file, tracks)
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot export playlist"), str(error))
            return
        self.show_status(tr("Exported {count} songs to {file}").format(
            count=len(tracks),
            file=file,
        ))

    def playlist_display_rows(self) -> list[int]:
        """Library rows of the playlist on screen, in the order its table shows them."""
        return [
            self.playlist_tracks.library_row(row)
            for row in self.playlist_proxy.source_rows()
        ]

    def play_playlist_item(self, model_index: QModelIndex) -> None:
        """The user double-clicked a song in the playlist table."""
        playlist_row = self.playlist_proxy.mapToSource(model_index).row()
        row = self.playlist_tracks.library_row(playlist_row)
        if row >= 0:
            self.play_now(row, context=self.playlist_display_rows())

    def play_playlist(self, name: str) -> None:
        """Play a playlist from its first song (a random one if shuffle is on)."""
        if name != self.current_playlist:
            self.select_playlist(name)
        rows = self.playlist_display_rows()
        if not rows:
            self.show_status(tr("'{name}' has no songs yet").format(name=name))
            return
        first = random.choice(rows) if self.play_order.shuffle else rows[0]
        self.play_now(first, context=rows)

    def play_shown_playlist(self) -> None:
        """The play button after the playlist's name: like double-clicking it in the side list."""
        if self.current_playlist is not None:
            self.play_playlist(self.current_playlist)

    def on_side_list_double_clicked(self, model_index: QModelIndex) -> None:
        """Double-clicking plays a playlist and opens a pinned folder."""
        kind = self.side_model.kind(model_index)
        if kind == PLAYLIST:
            self.show_tab_of(self.window.playlistSongList)
            self.play_playlist(self.side_model.value(model_index))
        elif kind == PIN:
            self.open_pinned_folder(self.side_model.value(model_index))
        elif kind in (PODCAST, STATION):
            self.play_pinned(kind, self.side_model.value(model_index))

    def select_in_playlist(self, row: int) -> None:
        """Highlight a library row in the playlist table, if it is in that playlist."""
        self.highlight_row(self.playlist_tracks, self.playlist_proxy, self.window.playlistSongList, row)

    def highlight_row(self, tracks, proxy, view, row: int) -> None:
        """Highlight a library row in a song table, if that table lists it."""
        position = tracks.playlist_row_of(row)
        if position < 0:
            return
        index = proxy.mapFromSource(tracks.index(position, 0))
        if index.isValid() and not self.has_multi_selection(view):
            view.setCurrentIndex(index)
            view.scrollTo(index, QAbstractItemView.ScrollHint.EnsureVisible)

    def show_tab_of(self, widget) -> None:
        """Switch to the tab that contains `widget`."""
        page = widget
        while page is not None:
            parent = page.parentWidget()
            if isinstance(parent, QStackedWidget) and isinstance(parent.parentWidget(), QTabWidget):
                parent.parentWidget().setCurrentWidget(page)
                return
            page = parent


    # ----- libraries -----

    def restore_libraries(self) -> None:
        """At startup: fill the drop-down and reopen the last used library."""
        library_db.migrate_old_libraries()
        libraries = library_db.list_libraries()
        ids = [library.id for library in libraries]
        last = self.settings.value("lastLibrary", "", type=str)
        select = last if last in ids else (ids[0] if ids else None)

        self.refresh_libraries(select)
        if self.current_library is not None:
            self.open_library(self.current_library, restore=True)
        else:
            self.show_status(tr("Add a library to get started (File → Add Library…)"))

    def refresh_libraries(self, select_id: str | None = None) -> None:
        """Re-read the saved libraries and rebuild the drop-down."""
        self.libraries = library_db.list_libraries()
        combo = self.window.libraryCombo
        combo.clear()
        for index, library in enumerate(self.libraries):
            combo.addItem(library.name, library.id)
            combo.setItemData(index, str(library.root), Qt.ItemDataRole.ToolTipRole)

        selected = next(
            (i for i, library in enumerate(self.libraries) if library.id == select_id),
            -1,
        )
        combo.setCurrentIndex(selected)
        self.current_library = self.libraries[selected] if selected >= 0 else None
        self.update_controls()

    def on_library_chosen(self, combo_index: int) -> None:
        """The user picked a library from the drop-down."""
        library_id = self.window.libraryCombo.itemData(combo_index)
        info = next((l for l in self.libraries if l.id == library_id), None)
        if info is not None:
            self.open_library(info)

    def open_library(self, info: LibraryInfo, restore: bool = False) -> None:
        """Show a library's saved tracks (scanning first if it never was).

        With `restore`, also put back the session saved when the app last quit.
        """
        self.player.unload()
        self.apply_library_volume(info)
        self.show_nothing_playing()
        self.current_library = info
        self.loaded_library = None

        try:
            loaded = library_db.load_library(info, self.shown_tag_names())
        except sqlite3.Error as error:
            self.tracks = []
            self.library_model.clear()
            self.reset_play_order()
            self.load_playlists()
            self.update_controls()
            self.update_library_stats()
            self.show_status(tr("Cannot read library '{name}': {error}").format(
                name=info.name,
                error=error,
            ))
            return

        self.loaded_library = info
        self.tracks = loaded.paths
        self.library_model.set_library(loaded.paths, loaded.infos, loaded.covers)
        self.reset_play_order()
        self.load_playlists()
        self.settings.setValue("lastLibrary", info.id)
        self.update_controls()
        self.update_library_stats()

        self.watch_library()
        if info.scanned_at is None:
            self.start_scan(info)
        elif not (restore and self.restore_session(info)):
            self.show_status(self.describe(info, len(self.tracks)))

    def reload_current_library(self) -> None:
        """Re-read the current library after a scan, without stopping playback."""
        info = self.current_library
        if info is None:
            return
        try:
            loaded = library_db.load_library(info, self.shown_tag_names())
        except sqlite3.Error as error:
            self.show_status(tr("Cannot read library '{name}': {error}").format(
                name=info.name,
                error=error,
            ))
            return

        playing = (
            self.tracks[self.current_index]
            if 0 <= self.current_index < len(self.tracks)
            else None
        )
        self.loaded_library = info
        self.tracks = loaded.paths
        self.library_model.set_library(loaded.paths, loaded.infos, loaded.covers)
        self.play_order.reset(len(self.tracks))
        self.refresh_playlist_list(select=self.current_playlist)

        # If the playing track is still there, rebuild the order from it so
        # Next/Previous keep working; otherwise nothing is "playing" any more.
        if playing in self.tracks:
            row = self.tracks.index(playing)
            self.play_order.start_at(row, self.play_source_rows())
            self.current_index = row
            self.select_in_table(row)
        else:
            self.current_index = -1
        self.refresh_upcoming()
        self.update_library_stats()
        self.watch_library()  # folders may have come or gone

    def add_library(self) -> None:
        start_dir = QStandardPaths.writableLocation(QStandardPaths.MusicLocation)
        folder = QFileDialog.getExistingDirectory(
            self.window, tr("Choose a music folder to add as a library"), start_dir
        )
        if not folder:  # the user cancelled the dialog
            return

        try:
            info, created = library_db.add_library(Path(folder))
        except (OSError, sqlite3.Error) as error:
            QMessageBox.warning(
                self.window,
                tr("Cannot add library"),
                tr("The library could not be created:\n{error}").format(error=error),
            )
            return

        self.refresh_libraries(select_id=info.id)
        self.open_library(info)  # starts the first scan if it was never scanned
        if not created:
            self.show_status(tr("'{name}' is already in your libraries").format(name=info.name))

    def remove_library(self) -> None:
        info = self.current_library
        if info is None:
            return
        answer = QMessageBox.question(
            self.window,
            tr("Remove library"),
            tr(
                "Remove the library '{name}'?\n\n"
                "This only deletes MusicHive's saved data for it. "
                "Your music files are not touched."
            ).format(name=info.name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        try:
            library_db.remove_library(info)
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot remove library"), str(error))
            return

        self.player.unload()
        self.show_nothing_playing()
        self.loaded_library = None  # its database is gone; nothing to save at quit
        self.library_watcher.watch(None)
        self.tracks = []
        self.library_model.clear()
        self.reset_play_order()
        self.load_playlists()
        self.settings.remove(self.last_playlist_key(info))
        self.settings.remove("lastLibrary")
        self.refresh_libraries(select_id=None)
        self.show_status(tr("Removed library '{name}'").format(name=info.name))

    def update_library_stats(self) -> None:
        """Show the library's file count, size and length at the right of the status bar."""
        label = self.stats_label
        library = self.loaded_library
        if hasattr(self, "stats_tab"):
            self.stats_tab.set_library(library.db_path if library is not None else None)
        if library is None or library.scanned_at is None:
            label.clear()
            label.setToolTip("")
            return
        try:
            stats = library_db.library_stats(library.db_path)
        except sqlite3.Error:
            label.clear()
            label.setToolTip("")
            return

        label.setText(
            tr("%n file(s), {size}, {duration}", "", stats.file_count).format(
                size=format_size(stats.total_bytes), duration=format_long_duration(stats.total_ms)
            )
        )
        label.setToolTip(
            tr("%n file(s)\n{bytes} bytes\n{duration}", "", stats.file_count).format(
                bytes=f"{stats.total_bytes:,}",
                duration=format_long_duration(stats.total_ms, seconds=True),
            )
        )

    def describe(self, info: LibraryInfo, track_count: int) -> str:
        scanned = info.scanned_at.replace("T", " ") if info.scanned_at else tr("never")
        return tr("{name}: {track_count} songs · last scanned {scanned}").format(
            name=info.name,
            track_count=track_count,
            scanned=scanned,
        )

    def update_controls(self) -> None:
        """Enable or disable the library controls to match the current state."""
        w = self.window
        scanning = self.scan_task is not None
        has_library = self.current_library is not None

        w.libraryCombo.setEnabled(not scanning and bool(self.libraries))
        w.addLibraryButton.setEnabled(not scanning)
        w.actionAddLibrary.setEnabled(not scanning)
        w.rescanButton.setEnabled(has_library and not scanning)
        w.actionRescanLibrary.setEnabled(has_library and not scanning)
        w.actionRemoveLibrary.setEnabled(has_library and not scanning)

    # ----- scanning -----

    def rescan(self) -> None:
        if self.current_library is None:
            self.show_status(tr("Add a library first (File → Add Library…)"))
            return
        self.start_scan(self.current_library)

    def start_scan(self, info: LibraryInfo) -> None:
        if self.scan_task is not None:
            return  # one scan at a time
        self.scan_library = info
        self.scan_task = ScanTask(info, self.scan_signals)
        self.update_controls()
        self.show_status(tr("Scanning '{name}'…").format(name=info.name))
        self.scan_pool.start(self.scan_task)

    def on_scan_progress(self, library_id: str, done: int, total: int) -> None:
        name = self.scan_library.name if self.scan_library else "library"
        self.show_status(tr("Scanning '{name}': {done} of {total} songs").format(
            name=name,
            done=done,
            total=total,
        ))

    def on_scan_finished(self, library_id: str, count: int) -> None:
        name = self.scan_library.name if self.scan_library else "library"
        self.scan_task = None
        self.scan_library = None

        current_id = self.current_library.id if self.current_library else None
        self.refresh_libraries(select_id=current_id)  # also refreshes the saved info
        if self.current_library is not None and self.current_library.id == library_id:
            self.reload_current_library()

        if count:
            self.show_status(tr("Scan complete: {count} songs in '{name}'").format(
                count=count,
                name=name,
            ))
        else:
            self.show_status(tr("Scan complete: no supported audio files in '{name}'").format(
                name=name,
            ))

    def on_scan_failed(self, library_id: str, message: str) -> None:
        self.scan_task = None
        self.scan_library = None
        self.update_controls()
        self.show_status(tr("Scan failed"))
        QMessageBox.warning(self.window, tr("Scan failed"), message)

    def on_scan_cancelled(self, library_id: str) -> None:
        self.scan_task = None
        self.scan_library = None
        self.update_controls()

    # ----- watching the library folder -----

    def watch_library(self) -> None:
        """Watch the open library's folder, if that setting is on."""
        library = self.loaded_library
        wanted = self.settings.value(WATCH_LIBRARY_KEY, True, type=bool)
        self.library_watcher.watch(library.root if library is not None and wanted else None)

    def on_watch_library_toggled(self, enabled: bool) -> None:
        self.settings.setValue(WATCH_LIBRARY_KEY, enabled)
        self.watch_library()

    def on_library_folders_changed(self, folders: set) -> None:
        self.watched_changes |= folders
        self.look_at_watched_changes()

    def look_at_watched_changes(self) -> None:
        """Look at the folders that changed, unless MusicHive itself is busy with the
        library (then a little later: its own work may be what changed them)."""
        library = self.loaded_library
        if not self.watched_changes or library is None:
            return
        if (
            self.folder_scan is not None
            or self.scan_task is not None
            or self.organising
            or self.import_task is not None
            or self.tag_writer.is_busy()
        ):
            QTimer.singleShot(WATCH_RETRY_MS, self.look_at_watched_changes)
            return
        folders, self.watched_changes = self.watched_changes, set()
        self.folder_scan = FolderScanTask(library, folders, self.folder_scan_signals.found.emit)
        self.scan_pool.start(self.folder_scan)

    def on_folder_changes(self, changes) -> None:
        """Bring the library up to date with what changed in its folder."""
        self.folder_scan = None
        library = self.loaded_library
        if library is None or library.db_path != changes.library.db_path or changes.empty:
            self.look_at_watched_changes()  # more may have come meanwhile
            return
        root = library.root
        rows = self.rows_by_relative_path()
        try:
            # Moved or renamed: the songs keep their plays, rating and playlists.
            moves = [
                FileMove(rows[old], old, new) for old, new in changes.moved.items() if old in rows
            ]
            if moves and not self.apply_file_moves(moves):
                raise sqlite3.Error(self.organise_error)
            # Changed: read again, keeping what only the library knows.
            if changes.changed:
                library_db.update_tracks(library.db_path, changes.changed, changes.covers)
                shown_tags = self.shown_tag_names()
                rows = self.rows_by_relative_path()
                for track in changes.changed:
                    row = rows.get(track.rel_path, -1)
                    old = self.library_model.info(row)
                    if old is None:
                        continue
                    info = track.info
                    info.tags = {name: info.tags[name] for name in shown_tags if name in info.tags}
                    info.play_count, info.added_at, info.last_played = (
                        old.play_count, old.added_at, old.last_played,
                    )
                    info.file_size = track.file_size
                    info.rating = info.rating or old.rating
                    self.library_model.update_track(row, info, changes.covers)
            # Gone: out of the table. Plays, ratings and playlists stay, as after a
            # rescan, in case the file comes back.
            if changes.removed:
                library_db.drop_tracks(library.db_path, changes.removed)
                self.drop_rows_of([root / rel for rel in changes.removed])
            # New: added at the end, as imported songs are.
            if changes.added:
                self.add_imported_songs(root, [(track, changes.covers) for track in changes.added])
        except sqlite3.Error as error:
            self.show_status(tr("The library could not follow the changes in its folder: {error}").format(
                error=error,
            ))
            self.look_at_watched_changes()
            return
        self.album_gains.clear()
        self.schedule_library_refresh()
        self.refresh_upcoming(keep_scroll=True)
        self.update_library_stats()
        if 0 <= self.current_index < len(self.tracks):
            touched = {root / rel for rel in changes.moved.values()} | {
                root / track.rel_path for track in changes.changed
            }
            if self.tracks[self.current_index] in touched:
                self.update_track_info(self.tracks[self.current_index])
                self.update_mpris()
                self.discord.request_update()
        parts = []
        if changes.added:
            parts.append(tr("%n added", "", len(changes.added)))
        if changes.changed:
            parts.append(tr("%n changed", "", len(changes.changed)))
        if changes.moved:
            parts.append(tr("%n moved", "", len(changes.moved)))
        if changes.removed:
            parts.append(tr("%n removed", "", len(changes.removed)))
        self.show_status(tr("The library followed its folder: {changes}").format(changes=", ".join(parts)))
        self.look_at_watched_changes()

    # ----- importing songs -----

    def choose_songs_to_import(self) -> None:
        start = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        patterns = " ".join(f"*{suffix}" for suffix in sorted(SUPPORTED_EXTENSIONS))
        files, _filter = QFileDialog.getOpenFileNames(
            self.window, tr("Import songs"), start, tr("Songs ({patterns})").format(patterns=patterns)
        )
        if files:
            self.import_paths([Path(file) for file in files])

    def choose_folder_to_import(self) -> None:
        start = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        folder = QFileDialog.getExistingDirectory(self.window, tr("Import a folder of songs"), start)
        if folder:
            self.import_paths([Path(folder)])

    def import_paths(self, paths: list) -> None:
        """Files and folders to import: ask how, then copy or move them in."""
        if self.import_task is not None:
            self.show_status(tr("Wait for the songs being imported"))
            return
        if not self.libraries:
            self.show_status(tr("Add a library first (File → Add Library…)"))
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)  # a big folder takes a moment
        try:
            sources = collect(paths)
        finally:
            QApplication.restoreOverrideCursor()
        if not sources:
            self.show_status(tr("There are no songs MusicHive can play in what was dropped"))
            return
        playlists = []
        if self.playlist_store is not None:
            for name in self.playlist_store.names():
                try:
                    playlist = self.playlist_store.load(name)
                except (OSError, ValueError):
                    continue
                if playlist.rules is None and not playlist.locked:
                    playlists.append(name)
        options = ask_import(
            IMPORT_UI_FILE,
            self.window,
            self.settings,
            sources,
            self.libraries,
            self.loaded_library,
            playlists,
            lambda count: ask_auto_tag(
                AUTO_TAG_UI_FILE, self.window, count, self.settings, self.online_search.can_find_tempo
            ),
        )
        if options is None:
            return
        self.import_task = ImportTask(sources, options, self.import_signals)
        self.show_status(tr("Importing songs…"))
        self.scan_pool.start(self.import_task)

    def on_import_finished(self, result) -> None:
        """The songs are in the library folder: add them, then do what was asked."""
        self.import_task = None
        options = result.options
        library = options.library
        loaded = self.loaded_library
        is_open = loaded is not None and loaded.id == library.id
        rows: list[int] = []
        if result.tracks:
            if is_open:
                rows = self.add_imported_songs(library.root, [(t, result.covers) for t in result.tracks])
            else:
                try:
                    library_db.add_tracks(library.db_path, result.tracks, result.covers)
                except sqlite3.Error as error:
                    result.failures.append((library.name, str(error)))
            self.refresh_libraries(select_id=self.current_library.id if self.current_library else None)
        self.look_at_watched_changes()  # (its own copies changed the folder: nothing new)

        message = tr("Imported %n song(s) into '{library}'", "", len(result.tracks)).format(
            library=library.name
        )
        if result.already:
            message += " · " + tr("%n were in the library already", "", result.already)
        if result.stopped:
            message += " · " + tr("stopped")
        self.show_status(message)
        if result.failures:
            lines = [f"{name}: {reason}" for name, reason in result.failures[:10]]
            if len(result.failures) > len(lines):
                lines.append(tr("…and {count} more").format(count=len(result.failures) - len(lines)))
            QMessageBox.warning(self.window, tr("Some songs could not be imported"), "\n".join(lines))
        if not result.tracks:
            return

        # Afterwards, as the Import window asked.
        if is_open and options.playlist and self.playlist_store is not None:
            store = self.playlist_store
            try:
                if options.new_playlist and options.playlist not in store.names():
                    problem = store.check_name(options.playlist)
                    if problem:
                        raise OSError(problem)
                    store.save(Playlist(options.playlist))
                store.add_tracks(options.playlist, [track.rel_path for track in result.tracks])
                self.refresh_playlist_list(select=self.current_playlist)
            except (OSError, ValueError) as error:
                self.show_status(tr("Cannot add the songs to '{playlist}': {error}").format(
                    playlist=options.playlist, error=error,
                ))
        if options.level:
            # Before Auto-Tag: levelling does not start while it runs.
            if self.level_tool is None:
                self.level_tool = LevelVolumeTool(
                    LEVEL_VOLUME_UI_FILE,
                    self.window,
                    self.tag_writer,
                    self.level_volume_busy_reason,
                    self.on_level_volume_finished,
                    self.show_status,
                )
            self.level_tool.level_new(
                library, [track.rel_path for track in result.tracks] if options.relevel else None
            )
        if is_open and options.auto_tag and rows:
            if self.auto_tag_library is not None or self.auto_lyrics_library is not None:
                self.show_status(tr("Auto-Tag is busy: tag the imported songs once it is done"))
            else:
                self.start_auto_tag(
                    rows, remembered_options(self.settings, self.online_search.can_find_tempo)
                )

    # ----- choosing what to play -----

    def play_index(self, row: int) -> None:
        """Play library row `row`. The play order must already point at it."""
        if not 0 <= row < len(self.tracks):
            return
        # Back from a podcast to the song that was put aside: carry on where it was.
        resume_at = 0
        if self.away_from_music:
            if row == self.music_row_before:
                resume_at = self.music_position_before
            self.leave_side_modes()
        self.current_index = row
        self.position_ms = resume_at
        self.select_in_table(row)
        self.select_in_playlist(row)
        for page in self.group_pages.values():
            self.highlight_row(page.tracks, page.proxy, page.view, row)
        self.refresh_upcoming()
        if resume_at > 0:
            info = self.library_model.info(row)
            duration_ms = (info.duration_ms or 0) if info is not None else 0
            if self.player.load_file(self.tracks[row], resume_at, duration_ms):
                self.player.play()
            return
        self.player.play_file(self.tracks[row])

    # ----- podcasts -----

    def setup_podcasts(self) -> None:
        w = self.window
        self.podcasts = PodcastManager(self.settings, w)
        self.podcast_tab = PodcastsTab(
            w,
            self.podcasts,
            RoundedRowDelegate,
            asset_icon("mic"),
            self.show_status,
            asset_icon,
            self.settings,
        )
        self.podcast_tab.play_requested.connect(self.play_episode)
        self.podcasts.status.connect(lambda text: self.show_status(text) if text else None)
        self.podcasts.failed.connect(self.show_status)

    def play_episode(self, episode_id: int) -> None:
        """Play a podcast episode where it was left off. The music waits meanwhile."""
        episode = self.podcasts.store.episode(episode_id)
        if episode is None:
            return
        self.save_episode_position()
        self.enter_side_mode()
        self.stop_station()
        self.server_song = None
        self.episode_id = episode_id
        self.podcasts.playing_episode = episode_id
        self.podcast_tab.set_playing(episode_id)
        source = self.podcasts.source_for(episode)
        if isinstance(source, str):
            # Streamed; the download runs alongside in case the connection drops.
            self.podcasts.download(episode_id, first=True)
        position = 0 if episode.played else episode.position_ms
        self.position_ms = position
        self.player.play_episode(source, position)

    @property
    def away_from_music(self) -> bool:
        """A podcast episode, a radio station or a song from the Subsonic server
        plays (or was the last thing played)."""
        return (
            self.episode_id is not None
            or self.station_id is not None
            or self.server_song is not None
        )

    def enter_side_mode(self) -> None:
        """An episode or a station takes over: coming from the music, remember where it was."""
        if not self.away_from_music:
            self.check_listening()
            self.music_row_before = self.current_index
            self.music_position_before = self.position_ms
        self.current_index = -1

    def stop_episode(self) -> None:
        """The episode stops being the one playing; it keeps its place for next time."""
        if self.episode_id is None:
            return
        self.save_episode_position()
        self.episode_id = None
        self.podcasts.playing_episode = None
        self.podcast_tab.set_playing(None)
        self.podcasts.tidy_up()  # the episode may wait to be deleted

    def leave_side_modes(self) -> None:
        """Music is played again."""
        self.stop_episode()
        self.stop_station()
        self.server_song = None
        self.music_row_before = -1
        self.music_position_before = 0

    def save_episode_position(self) -> None:
        if self.episode_id is None:
            return
        self._episode_saved_at = time.monotonic()
        if self.playback_state == "stopped" and self.position_ms == 0:
            return  # stopping resets the position; that is no reason to forget it
        self.podcasts.set_position(self.episode_id, self.position_ms, self.duration_ms)
        self.podcast_tab.update_episode(self.episode_id)

    def episode_beside(self, newer: bool) -> int | None:
        """The episode released just after (or before) the current one."""
        episode = self.podcasts.store.episode(self.episode_id) if self.episode_id else None
        if episode is None:
            return None
        episodes = self.podcasts.store.episodes(episode.podcast_id)  # newest first
        ids = [e.id for e in episodes]
        index = ids.index(episode.id) + (-1 if newer else 1)
        return ids[index] if 0 <= index < len(ids) else None

    def finish_episode(self) -> None:
        """The episode played to its end: it counts as played, and the next may follow."""
        finished = self.podcasts.store.episode(self.episode_id)
        self.podcasts.set_played([self.episode_id], True)
        self.podcast_tab.update_episode(self.episode_id)
        if self.sleep_at_end:
            self.sleep_now()
            return
        following = self.episode_beside(newer=True)
        if following is not None and self.podcasts.settings.continue_with_next:
            upcoming = self.podcasts.store.episode(following)
            if upcoming is not None and not upcoming.played:
                self.play_episode(following)
                return
        if finished is not None:
            self.show_status(tr("Finished “{title}”").format(title=finished.title))

    def show_episode_info(self) -> None:
        """Fill the track info panel for the episode that just started."""
        episode = self.podcasts.store.episode(self.episode_id)
        podcast = self.podcasts.store.podcast(episode.podcast_id) if episode else None
        if episode is None or podcast is None:
            return
        w = self.window
        self.track_title.set_text(episode.title)
        w.trackInfoTitle.setText(html.escape(episode.title))
        w.trackInfoArtistAlbumArtist.setText(html.escape(podcast.title))
        released = format_date(episode.published)
        w.trackInfoAlbumYear.setText(
            html.escape(
                tr("Podcast episode, {released}").format(released=released)
                if released
                else tr("Podcast episode")
            )
        )
        streaming = self.podcasts.file_path(episode) is None
        self.track_audio_format = ""
        source = tr("Streaming") if streaming else tr("Downloaded")
        w.trackInfoFile.setText(
            f'<span style="color: {theme.dimmed_text_on_panel()}; font-size: 8pt">{source}</span>'
        )
        self.update_window_title(episode.title, podcast.title)
        cover = self.podcast_tab.cover_image(podcast.id)
        self.set_visualiser_cover(cover)
        try:
            data = self.podcasts.cover_file(podcast.id).read_bytes() if cover else None
        except OSError:
            data = None
        self.full_cover_data = data
        self.mpris_art_url = cover_file_url(data) if data else ""
        self.lyrics_view.clear()
        self.cast_screen.lyrics.clear()
        self.current_lyrics = None
        self.rating_stars.set_rating(0, enabled=False)
        self.cover_view.set_image(cover)

    # ----- radio -----

    def setup_radio(self) -> None:
        w = self.window
        self.radio = RadioManager(self.settings, w)
        self.radio_tab = RadioTab(
            w,
            self.radio,
            RoundedRowDelegate,
            asset_icon("radio"),
            asset_icon,
            self.show_status,
            self.settings,
            self.find_in_library,
        )
        self.radio_tab.play_requested.connect(self.play_station)
        self.radio_tab.go_live_requested.connect(self.radio_go_live)
        self.radio_tab.tape_toggled.connect(self.set_taping)
        self.radio_tab.remember_requested.connect(self.remember_radio_song)
        self.radio.status.connect(lambda text: self.show_status(text) if text else None)
        self.radio.failed.connect(self.show_status)
        self.player.stream_title.connect(self.on_player_stream_title)
        self.radio_timer = QTimer(w)  # how far behind live, once a second
        self.radio_timer.setInterval(1000)
        self.radio_timer.timeout.connect(self.show_radio_delay)

    # ----- podcasts and stations pinned to the sidebar -----

    def setup_pinned_media(self) -> None:
        self.podcast_tab.is_pinned = lambda podcast_id: self.is_pinned(PODCAST, podcast_id)
        self.radio_tab.is_pinned = lambda station_id: self.is_pinned(STATION, station_id)
        self.podcast_tab.pin_toggled.connect(lambda podcast_id: self.toggle_pin(PODCAST, podcast_id))
        self.radio_tab.pin_toggled.connect(lambda station_id: self.toggle_pin(STATION, station_id))
        # Names and pictures change: show them as they are now.
        for signal in (
            self.podcasts.podcast_changed,
            self.podcasts.cover_ready,
            self.radio.station_changed,
            self.radio.logo_ready,
        ):
            signal.connect(lambda _id: self.refresh_pinned_media())
        self.refresh_pinned_media()

    def is_pinned(self, kind: str, item_id: int) -> bool:
        return f"{kind}:{item_id}" in self.pinned_media

    def toggle_pin(self, kind: str, item_id: int) -> None:
        key = f"{kind}:{item_id}"
        if key in self.pinned_media:
            self.pinned_media.remove(key)
            self.show_status(tr("Unpinned from the sidebar"))
        else:
            self.pinned_media.append(key)
            self.open_side_entries(entry_id(SECTION, SECTION_OF[kind]))
            self.show_status(tr("Pinned to the sidebar"))
        self.settings.setValue("pinnedMedia", json.dumps(self.pinned_media))
        self.refresh_pinned_media()
        self.apply_side_expansion()

    def refresh_pinned_media(self) -> None:
        """Show the pinned podcasts and stations in the sidebar, sorted by name."""
        entries = {PODCAST: [], STATION: []}
        icons = {PODCAST: asset_icon("mic"), STATION: asset_icon("radio")}
        for key in self.pinned_media:
            kind, _, value = key.partition(":")
            if not value.isdigit():
                continue
            if kind == PODCAST:
                podcast = self.podcasts.store.podcast(int(value))
                if podcast is not None:
                    entries[PODCAST].append((value, podcast.title, icons[PODCAST]))
            elif kind == STATION:
                station = self.radio.store.station(int(value))
                if station is not None:
                    entries[STATION].append((value, station.name, icons[STATION]))
        for kind, rows in entries.items():
            self.side_model.set_pinned(kind, sorted(rows, key=lambda row: row[1].casefold()))

    def on_side_section_moved(self, moved: str, target: str) -> None:
        """A section was dropped on another: it takes that one's place (after it when
        dragged down, before it when dragged up)."""
        model = self.side_model
        order = [model.value(model.index(row, 0)) for row in range(model.rowCount())]
        if moved not in order or target not in order:
            return
        moving_down = order.index(target) > order.index(moved)
        order.remove(moved)
        order.insert(order.index(target) + (1 if moving_down else 0), moved)
        model.section_order = order
        self.settings.setValue("sideSectionOrder", json.dumps(order))
        self.refresh_playlist_list(select=self.current_playlist)

    def show_pinned(self, kind: str, value: str) -> None:
        """Open a pinned podcast's or station's page."""
        w = self.window
        if kind == PODCAST:
            w.podcastsTab.setCurrentWidget(w.podcastsTabPage)
            self.podcast_tab.show_podcast(int(value))
        else:
            w.podcastsTab.setCurrentWidget(w.radioTab)
            self.radio_tab.show_station(int(value))

    def play_pinned(self, kind: str, value: str) -> None:
        if kind == PODCAST:
            self.podcast_tab.continue_podcast(int(value))
        else:
            self.play_station(int(value))

    def find_in_library(self, text: str) -> None:
        """Show the Songs tab, searching for `text` ("Artist - Title" works as words)."""
        self.tab_search["songs"] = text.replace(" - ", " ")
        self.window.podcastsTab.setCurrentWidget(self.window.songsTab)  # (shows the text)
        self.search_songs_now()

    def play_station(self, station_id: int) -> None:
        """Tune in to a station. The music waits meanwhile."""
        station = self.radio.store.station(station_id)
        if station is None:
            return
        if station_id == self.station_id and self.playback_state != "stopped":
            # Already tuned in: carry on (from where it was paused), do not reconnect.
            if self.playback_state == "paused":
                self.player.play()
            return
        self.save_episode_position()
        self.enter_side_mode()
        self.stop_episode()
        self.stop_station()
        self.server_song = None
        self.station_id = station_id
        self.radio.played(station_id)
        self.radio_title = ""
        self._radio_song_position = 0
        self.show_status(tr("Tuning in to {name}…").format(name=station.name))
        if station.hls:
            self.play_station_directly(station.url)
            return
        stream = RadioStream(station.url, station.name, self.radio.settings.keep_minutes * 60)
        stream.title_heard.connect(self.on_radio_title)
        stream.status.connect(self.show_status)
        stream.failed.connect(lambda message, s=stream: self.on_radio_failed(s, message))
        stream.tape_file_done.connect(self.on_tape_file_done)
        self.radio_stream = stream
        self.radio_tab.set_playing(station_id, can_tape=True)
        self.window.progressSlider.setEnabled(False)  # live radio cannot be seeked
        stream.start()
        self.player.play_radio(stream)
        self.radio_timer.start()

    def play_station_directly(self, url: str) -> None:
        """Some stations (HLS) can only be played by the player itself: no pausing
        back in time and no taping for those."""
        self.radio_stream = None
        self.radio_tab.set_playing(self.station_id, can_tape=False)
        self.radio_tab.set_behind(0)
        self.window.progressSlider.setEnabled(False)
        self.player.play_episode(url, 0)

    def stop_station(self) -> None:
        if self.station_id is None:
            return
        self.finish_radio_song()
        if self.radio_stream is not None:
            self.radio_stream.stop()
            self.radio_stream = None
        self.radio_timer.stop()
        self.window.progressSlider.setEnabled(True)
        self.station_id = None
        self.radio_title = ""
        self.radio_tab.set_playing(None)

    def on_radio_failed(self, stream: RadioStream, message: str) -> None:
        if stream is not self.radio_stream:
            return  # an old station's connection
        station = self.radio.store.station(self.station_id)
        stream.stop()
        if message == "hls" and station is not None:
            self.play_station_directly(station.url)
            return
        self.radio_stream = None
        self.player.stop()
        self.show_status(tr("{station} cannot be played: {message}").format(
            station=station.name if station else tr("The station"),
            message=message,
        ))

    def on_player_stream_title(self, title: str) -> None:
        """Titles from the player itself count only for a station it plays directly."""
        if self.station_id is not None and self.radio_stream is None:
            self.on_radio_title(title)

    def on_radio_title(self, title: str) -> None:
        """The listener now hears another song on the radio."""
        if self.station_id is None or title == self.radio_title:
            return
        ended = bool(self.radio_title)
        self.finish_radio_song()
        self.radio_title = title
        self._radio_song_position = self.position_ms
        self._radio_song_started_at = int(time.time())
        self.radio.heard(self.station_id, title)
        self.radio_tab.set_now_playing(title)
        self.show_station_info()
        self.discord.request_update()
        self.update_mpris()
        artist, song = split_title(title)
        if self.radio_scrobbling() and artist and song:
            self.lastfm.now_playing({"artist": artist, "title": song, "album": "", "duration": 0})
        if self.radio.settings.scrobble and artist and song:
            self.listenbrainz.now_playing({"artist": artist, "title": song, "album": "", "duration": 0})
        if ended and self.sleep_at_end:  # "at the end of this song": the song changed
            self.sleep_now()

    def radio_scrobbling(self) -> bool:
        return self.radio.settings.scrobble and self.window.actionScrobble.isChecked()

    def finish_radio_song(self) -> None:
        """The song heard on the radio ended: scrobble it if it was heard long enough."""
        if not self.radio_title or not self.radio.settings.scrobble:
            return
        artist, song = split_title(self.radio_title)
        heard_ms = self.position_ms - self._radio_song_position
        if artist and song and heard_ms >= self.radio.settings.scrobble_after_seconds * 1000:
            play = {
                "artist": artist,
                "title": song,
                "album": "",
                "album_artist": "",
                "duration": 0,
                "timestamp": self._radio_song_started_at,
            }
            if self.radio_scrobbling():
                self.lastfm.enqueue_scrobble(dict(play))
            self.listenbrainz.enqueue(play)

    def play_favourite_beside(self, step: int) -> None:
        """Next/Previous on the radio: the next or previous favourite station."""
        ids = [s.id for s in self.radio.store.favourites()]
        if not ids:
            self.show_status(tr("Add stations to your favourites to switch between them"))
            return
        index = ids.index(self.station_id) + step if self.station_id in ids else 0
        self.play_station(ids[index % len(ids)])

    def show_radio_delay(self) -> None:
        behind = self.radio_stream.behind_seconds() if self.radio_stream is not None else 0.0
        self.radio_tab.set_behind(behind)
        w = self.window
        w.durationLabel.setText(tr("LIVE") if behind < 2 else f"−{format_time(int(behind * 1000))}")

    def radio_go_live(self) -> None:
        stream = self.radio_stream
        if stream is None:
            return
        stream.go_live()
        self.player.play_radio(stream)  # starts afresh from the newest sound

    def set_taping(self, on: bool) -> None:
        stream = self.radio_stream
        if stream is None:
            self.radio_tab.set_taping(False)
            return
        if on:
            s = self.radio.settings
            stream.start_taping(s.tapes_folder(), s.tape_per_song, s.tape_from_song_start)
            self.show_status(tr("Taping into {tapes_folder}").format(tapes_folder=s.tapes_folder()))
        else:
            stream.stop_taping()
            self.show_status(tr("Taping stopped"))

    def on_tape_file_done(self, path: Path, title: str) -> None:
        """A taped file is finished: give it tags, so the library knows what it is."""
        station = self.radio.store.station(self.station_id) if self.station_id else None
        if self.radio.settings.tape_tags and path.suffix.lower() == ".mp3":
            try:
                from mutagen.easyid3 import EasyID3
                from mutagen.id3 import ID3NoHeaderError

                try:
                    tags = EasyID3(str(path))
                except ID3NoHeaderError:
                    tags = EasyID3()
                artist, song = split_title(title)
                if song:
                    tags["title"] = song
                if artist:
                    tags["artist"] = artist
                if station is not None:
                    tags["album"] = station.name
                tags.save(str(path))
            except Exception as error:  # a tape without tags is still a tape
                print(f"MusicHive: could not tag {path.name}: {error}", file=sys.stderr)
        self.show_status(tr("Taped “{title}”").format(title=title or path.stem))

    def remember_radio_song(self) -> None:
        if self.station_id is not None and self.radio_title:
            self.radio.remember(self.station_id, self.radio_title)
            self.show_status(tr("Remembered “{radio_title}”").format(radio_title=self.radio_title))

    def show_station_info(self) -> None:
        """Fill the track info panel for the station (and the song heard on it)."""
        station = self.radio.store.station(self.station_id) if self.station_id else None
        if station is None:
            return
        w = self.window
        artist, song = split_title(self.radio_title)
        title = song or self.radio_title or station.name
        self.track_title.set_text(title)
        w.trackInfoTitle.setText(html.escape(title))
        w.trackInfoArtistAlbumArtist.setText(html.escape(artist or (station.name if self.radio_title else "")))
        w.trackInfoAlbumYear.setText(html.escape(tr("Radio: {name}").format(name=station.name)))
        self.track_audio_format = ""
        quality = " ".join(p for p in (station.codec, f"{station.bitrate} kbps" if station.bitrate else "") if p)
        quality = html.escape(quality or tr("Live radio"))
        w.trackInfoFile.setText(
            f'<span style="color: {theme.dimmed_text_on_panel()}; font-size: 8pt">{quality}</span>'
        )
        self.update_window_title(title, artist or station.name)
        logo = self.radio_tab.logo_image(station.id)
        self.set_visualiser_cover(logo)
        try:
            data = self.radio.logo_file(station.id).read_bytes() if logo else None
        except OSError:
            data = None
        self.full_cover_data = data
        self.mpris_art_url = cover_file_url(data) if data else ""
        self.lyrics_view.clear()
        self.cast_screen.lyrics.clear()
        self.current_lyrics = None
        self.rating_stars.set_rating(0, enabled=False)
        self.cover_view.set_image(logo)

    def radio_mpris_metadata(self) -> dict:
        station = self.radio.store.station(self.station_id)
        if station is None:
            return {"mpris:trackid": ("o", NO_TRACK)}
        artist, song = split_title(self.radio_title)
        metadata = {
            "mpris:trackid": ("o", f"/org/musichive/radio/{station.id}"),
            "xesam:title": ("s", song or self.radio_title or station.name),
            "xesam:artist": ("as", [artist or station.name]),
            "xesam:album": ("s", station.name),
        }
        if self.mpris_art_url:
            metadata["mpris:artUrl"] = ("s", self.mpris_art_url)
        return metadata

    def station_cover_key(self) -> str:
        if self.station_id is None or not self.radio.logo_file(self.station_id).is_file():
            return ""
        return f"radio:{self.station_id}"

    # ----- sleep timer -----

    # ----- casting -----

    def setup_casting(self) -> None:
        """The Cast To window and button: play on a Chromecast, a DLNA TV or speaker,
        or in a web browser (cast_window.ui)."""
        w = self.window
        self.cast_finder = CastFinder(w)
        self.cast_finder.found.connect(self.on_cast_devices_found)
        self.cast_devices: list[CastDevice] = []
        self.cast_searched = False
        self.local_volume: int | None = None  # this computer's volume, kept while casting

        window = self.cast_window = load_dialog(CAST_WINDOW_UI_FILE, w)
        window.castBrowserBox.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        window.castBrowserBox.hide()
        window.castVideo.setChecked(self.settings.value(CAST_VIDEO_KEY, False, type=bool))
        window.castVideo.toggled.connect(self.on_cast_video_toggled)
        window.castDeviceList.itemClicked.connect(self.on_cast_item_clicked)
        window.castSearch.clicked.connect(self.search_cast_devices)
        window.castBrowserCopy.clicked.connect(
            lambda: self.copy_text(self.player.browser_address, tr("Address copied"))
        )
        window.castButtonBox.rejected.connect(window.close)
        window.castSearchStatus.setText(tr("No TVs or speakers found yet."))

        w.actionCastWindow.triggered.connect(lambda _checked=False: self.show_cast_window())
        w.castButton.clicked.connect(lambda _checked=False: self.show_cast_window())
        self.player.cast_volume.connect(self.on_cast_volume)
        self.player.cast_ended.connect(self.on_cast_ended)
        self.player.skip_requested.connect(self.on_cast_skip)
        self.player.cast_request.connect(self.on_cast_request)
        self.update_cast_ui()

    def show_cast_window(self) -> None:
        window = self.cast_window
        self.update_cast_ui()  # the button's click toggled it; casting decides
        window.show()
        window.raise_()
        window.activateWindow()
        if not self.cast_searched:  # the first time, look without being asked
            self.search_cast_devices()

    def on_cast_item_clicked(self, item: QListWidgetItem) -> None:
        """A place to play was picked in the Cast To window."""
        devices = self.cast_window.castDeviceList
        row = devices.row(item)
        if row == 0:
            self.cast_to(None)
        elif row == devices.count() - 1:
            self.cast_to_browser()
        elif 0 <= row - 1 < len(self.cast_devices):
            self.cast_to(self.cast_devices[row - 1])
        self.update_cast_ui()  # also when nothing changed, or casting failed

    def search_cast_devices(self) -> None:
        self.cast_searched = True
        if self.cast_finder.search():
            self.cast_window.castSearch.setEnabled(False)
            self.cast_window.castSearchStatus.setText(tr("Looking for TVs and speakers…"))
            self.show_status(tr("Looking for TVs and speakers…"))

    def on_cast_devices_found(self, devices: list[CastDevice]) -> None:
        window = self.cast_window
        window.castSearch.setEnabled(True)
        current = self.player.cast_device
        if (
            current is not None
            and current.kind != BROWSER
            and all(d.id != current.id for d in devices)
        ):
            devices = [current, *devices]  # still in use, even if it did not answer now
        # The found devices go between This Computer (first) and Web Browser (last).
        found = window.castDeviceList
        while found.count() > 2:
            found.takeItem(1)
        icon = asset_icon("cast")
        for offset, device in enumerate(devices, start=1):
            item = QListWidgetItem(icon, device.name)
            item.setToolTip("Chromecast" if device.kind == CHROMECAST else "DLNA")
            found.insertItem(offset, item)
        self.cast_devices = devices
        self.update_cast_ui()
        if devices:
            message = tr("Found %n TV(s) or speaker(s)", "", len(devices))
        else:
            message = tr("No TVs or speakers found. Are they switched on and on the same network?")
        if not self.cast_finder.chromecast_support:
            message += tr(" (Chromecasts need the PyChromecast package)")
        window.castSearchStatus.setText(message)
        self.show_status(message)

    def cast_to(self, device: CastDevice | None, again: bool = False) -> None:
        """Play on `device`, or on this computer again for None. `again`: start
        over on the same device (the "with pictures" choice changed)."""
        w = self.window
        player = self.player
        current = player.cast_device
        if device is None:
            if current is not None:
                player.stop_casting()
                self.cast_screen.stop()
                self.back_on_computer()
                self.show_status(tr("Stopped casting to {name}").format(name=current.name))
        elif again or current is None or current.id != device.id:
            video = self.cast_window.castVideo.isChecked() and device.kind != BROWSER
            try:
                player.start_casting(device, video=video)
            except CastError as error:
                if not player.casting_video:
                    self.cast_screen.stop()
                if current is not None and not player.casting:  # it was ended on the way
                    self.back_on_computer()
                self.show_status(tr("Cannot cast to {name}: {error}").format(
                    name=device.name,
                    error=error,
                ))
                self.update_cast_ui()
                return
            if current is None:
                self.local_volume = w.volumeSlider.value()
            if video:
                self.cast_screen.start(player.push_video_frame)
            else:
                self.cast_screen.stop()
            if w.muteButton.isChecked():
                player.set_muted(True)
            kind = "Chromecast" if device.kind == CHROMECAST else "DLNA"
            if device.kind == BROWSER:
                self.send_screen_style()
                self.send_party_to_tv()
                self.prepare_next_bars()
                self.show_status(
                    tr(
                        "Open {browser_address} in the TV's browser "
                        "(the Cast To window can copy it)"
                    ).format(browser_address=player.browser_address)
                )
            elif video:
                self.show_status(
                    tr(
                        "Casting to {name} ({kind}) with the visualiser and lyrics. "
                        "Pausing and skipping take a few seconds to reach the TV."
                    ).format(name=device.name, kind=kind)
                )
            else:
                self.show_status(
                    tr(
                        "Casting to {name} ({kind}). The equaliser, crossfade and "
                        "visualiser only work on this computer."
                    ).format(name=device.name, kind=kind)
                )
        self.update_cast_ui()

    def cast_to_browser(self) -> None:
        """Play in a web page that a TV's browser (or any browser) opens."""
        code = self.settings.value(CAST_BROWSER_CODE_KEY, "", type=str)
        if not (len(code) == 6 and code.isdigit()):
            code = f"{100000 + secrets.randbelow(900000)}"  # short, to type on a TV remote
            self.settings.setValue(CAST_BROWSER_CODE_KEY, code)
        self.cast_to(CastDevice(kind=BROWSER, id="browser", name=tr("the web browser"), host="", code=code))

    def prepare_next_bars(self) -> None:
        """While casting to a browser: the next song's bar map is made meanwhile,
        so the page has bars from the moment that song starts."""
        if not self.player.casting_to_browser or self.away_from_music:
            return
        upcoming = self.play_order.upcoming_rows()
        if len(upcoming) > 1 and 0 <= upcoming[1] < len(self.tracks):
            self.player.prepare_bars(self.tracks[upcoming[1]])

    def send_screen_style(self) -> None:
        """Tell a browser page cast to how the visualiser and lyrics look."""
        if self.player.casting:
            self.player.send_screen_style(screen_style(
                self.current_visualiser_style, self.current_lyrics_style, self.current_cover_colours
            ))

    def on_cast_video_toggled(self, video: bool) -> None:
        """Casting with pictures or without: start over if a device is in use."""
        self.settings.setValue(CAST_VIDEO_KEY, video)
        device = self.player.cast_device
        if device is not None and device.kind != BROWSER and video != self.player.casting_video:
            self.cast_to(device, again=True)

    def back_on_computer(self) -> None:
        """Casting ended: this computer's own volume and mute again."""
        w = self.window
        volume, self.local_volume = self.local_volume, None
        if volume is not None and volume != w.volumeSlider.value():
            w.volumeSlider.setValue(volume)  # sets the player's volume too
        else:
            self.player.set_volume(w.volumeSlider.value())
        self.player.set_muted(w.muteButton.isChecked())

    def update_cast_ui(self) -> None:
        """The cast button and the Cast To window show where the music plays."""
        w = self.window
        window = self.cast_window
        device = self.player.cast_device
        w.castButton.setChecked(device is not None)
        w.castButton.setToolTip(
            tr("Casting to {device}.").format(device=device.name)
            if device is not None
            else tr("Cast to a TV or speaker.")
        )
        browser = device is not None and device.kind == BROWSER
        found = window.castDeviceList
        if device is None:
            row = 0
            window.castStatus.setText(tr("Playing on this computer."))
        else:
            window.castStatus.setText(tr("Casting to {device}.").format(device=device.name))
            row = found.count() - 1 if browser else next(
                (offset for offset, d in enumerate(self.cast_devices, start=1) if d.id == device.id),
                -1,
            )
        found.blockSignals(True)
        found.setCurrentRow(row)
        found.blockSignals(False)
        address = self.player.browser_address if browser else ""
        window.castBrowserBox.setVisible(bool(address))
        window.castBrowserAddress.setText(address)

    def on_cast_volume(self, volume: int) -> None:
        """The device's own volume: the slider shows it, without changing it."""
        w = self.window
        w.volumeSlider.blockSignals(True)
        w.volumeSlider.setValue(volume)
        w.volumeSlider.blockSignals(False)
        self.update_volume_ui()
        self.update_mpris()

    def on_cast_skip(self, steps: int) -> None:
        """Previous or next, pressed on the TV, its phone notification or Google Home."""
        for _ in range(abs(steps)):
            if steps > 0:
                self.play_next()
            else:
                self.play_previous()

    def on_cast_request(self, action: str, value: int) -> None:
        """A button on the browser page cast to: the same as MusicHive's own."""
        if action == "playpause":
            self.on_play_pause()
        elif action == "next":
            self.play_next()
        elif action == "previous":
            self.play_previous()
        elif action == "seek" and self.station_id is None:  # live radio cannot be seeked
            self.player.seek(max(0, value))

    def on_cast_ended(self, reason: str) -> None:
        self.cast_screen.stop()
        self.back_on_computer()
        self.update_cast_ui()
        self.show_status(reason)

    def send_cast_details(self) -> None:
        """Tell the player what a TV or speaker cast to should show for this track."""
        metadata = self.mpris_metadata()
        title = metadata.get("xesam:title", ("s", ""))[1]
        artist = ", ".join(metadata.get("xesam:artist", ("as", []))[1])
        album = metadata.get("xesam:album", ("s", ""))[1]
        guest = self.playing_guest()
        added_by = tr("added by {name}").format(name=guest) if guest else ""
        self.player.set_cast_details(
            title, artist, album, self.full_cover_data, self.current_lyrics, added_by
        )
        self.cast_screen.set_details(title, artist, added_by)

    def playing_guest(self) -> str:
        """The party guest who asked for the playing song ("" for none)."""
        if self.away_from_music:
            return ""
        guests = self.play_order.upcoming_guests()
        return guests[0] if guests else ""

    # ----- one search field for every tab -----

    def setup_tab_search(self) -> None:
        """The search field sits next to the tabs and searches the tab that is open.
        Each tab keeps its own words; player.ui holds the field in tabSearchBox."""
        w = self.window
        self.tab_search: dict[str, str] = {}  # search kind -> its words
        self._shown_search_kind: str | None = self.search_kind()
        w.podcastsTab.currentChanged.connect(lambda _index: self.on_tab_changed())
        # A table that is filled again forgets its filter: the search goes back on.
        refills = [
            (self.playlist_tracks, "playlists"),
            (self.history_tracks, "history"),
            (self.group_pages["artist"].tracks, "artists"),
            (self.group_pages["album"].tracks, "albums"),
        ]
        for model, kind in refills:
            model.modelReset.connect(
                lambda k=kind: QTimer.singleShot(0, lambda: self.apply_table_search(k))
            )
        self.on_tab_changed()

    def search_kind(self) -> str | None:
        """What the search field searches in the open tab (None: nothing)."""
        name = self.window.podcastsTab.currentWidget().objectName()
        return TAB_SEARCH.get(name)

    def search_words(self, kind: str) -> list[str]:
        return text_key(self.tab_search.get(kind, "")).split()

    def on_tab_changed(self) -> None:
        """Another tab: the field shows that tab's words, and says what it searches."""
        w = self.window
        kind = self.search_kind()
        self._shown_search_kind = kind
        field = w.lineEdit
        field.blockSignals(True)
        field.setText(self.tab_search.get(kind, "") if kind else "")
        field.blockSignals(False)
        field.setEnabled(kind is not None)
        w.pushButton.setEnabled(kind is not None)
        self.update_search_placeholder()
        if hasattr(self, "stats_tab") and self.stats_tab.is_shown():
            self.stats_tab.shown()
        # The Suggestions tab looks again when it opens after new songs played.
        if w.podcastsTab.currentWidget() is w.suggestionsTab:
            self.refresh_suggestion_shelves(look_online=True)
            if self.suggestions_stale:
                self.refresh_suggestions()

    def update_search_placeholder(self) -> None:
        """The empty search field says what it searches: the playlist, artist, album
        or filter value the open tab shows, when it shows one."""
        field = self.window.lineEdit
        kind = self._shown_search_kind
        page = self.window.podcastsTab.currentWidget().objectName()
        name = self.chosen_name(page)
        if name and kind in LIVE_SEARCHES:
            room = max(40, field.width() - 60)  # (the padding and the clear button)
            name = field.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, room)
            text = tr("Search “{name}”…").format(name=name)
        elif page in ("artistsTab", "albumsTab"):  # it searches the filter's kind
            source = "artist" if page == "artistsTab" else "album"
            filter_kind = self.group_pages[source].kind or source
            text = tr(FILTER_KIND_SEARCHES.get(filter_kind, SEARCH_PLACEHOLDERS[kind]))
        else:
            text = tr(SEARCH_PLACEHOLDERS.get(kind, NOTHING_TO_SEARCH))
        field.setPlaceholderText(text)

    def on_tab_search_typed(self, text: str) -> None:
        kind = self._shown_search_kind
        if kind == "nowplaying":  # Now Playing has nothing to search: the songs do
            self.tab_search["songs"] = text
            self.window.podcastsTab.setCurrentWidget(self.window.songsTab)
            self.window.lineEdit.setFocus()
            self.window.lineEdit.end(False)
            kind = "songs"
        if kind is None:
            return
        self.tab_search[kind] = text
        if kind in LIVE_SEARCHES:  # the internet is only asked on Enter
            self.song_search_timer.start()

    def run_tab_search(self) -> None:
        """Search the open tab now (Enter, the search button, or a pause in typing)."""
        self.song_search_timer.stop()
        w = self.window
        kind = self._shown_search_kind
        text = self.tab_search.get(kind, "") if kind else ""
        if kind == "songs":
            self.show_song_filter()
        elif kind in ("playlists", "history", "artists", "albums"):
            self.apply_table_search(kind)
        elif kind == "radio":
            w.radioSearch.setText(text)
            if text.strip():
                self.radio_tab.search()
        elif kind == "podcasts":
            w.podcastSearch.setText(text)
            if text.strip():
                self.podcast_tab.search()
        elif kind == "subsonic":
            w.subsonicSearch.setText(text)
            if text.strip():
                self.subsonic_tab.search()

    def apply_table_search(self, kind: str) -> None:
        """Show only the songs of a tab's table that have every searched word; in the
        Artists and Albums tabs, the list on the left is narrowed too."""
        if kind in ("artists", "albums"):
            page = self.group_pages["artist" if kind == "artists" else "album"]
            proxy, model = page.proxy, page.tracks
            words = self.search_words(kind)
            index = self.search_index()
            page.filter_bar.narrow(
                words,
                text_key,
                lambda row: 0 <= row < len(index) and all(word in index[row] for word in words),
            )
        elif kind == "playlists":
            proxy, model = self.playlist_proxy, self.playlist_tracks
        elif kind == "history":
            proxy, model = self.history_proxy, self.history_tracks
        else:
            return
        words = self.search_words(kind)
        if not words:
            proxy.set_shown_rows(None)
            return
        index = self.search_index()
        shown = []
        for position in range(model.rowCount()):
            row = model.library_row(position)
            if 0 <= row < len(index) and all(word in index[row] for word in words):
                shown.append(position)
        proxy.set_shown_rows(shown)

    # ----- # A B C … Z 歌 beside the lists -----

    def setup_letter_bars(self) -> None:
        w = self.window
        self.letter_bars = [
            self.table_letters(w.songsLetters, w.libraryList, self.library_proxy),
            self.table_letters(w.playlistLetters, w.playlistSongList, self.playlist_proxy),
            self.table_letters(w.historyLetters, w.historyList, self.history_proxy),
            self.table_letters(
                w.artistSongLetters, w.artistSongList, self.group_pages["artist"].proxy
            ),
            self.table_letters(w.albumSongLetters, w.albumSongList, self.group_pages["album"].proxy),
        ]
        # Every filter list has one too, shown and hidden with it.
        for bar, strip, view, button in (
            (self.song_filter, w.songFilterLetters, w.songFilterList, w.songFilterButton),
            (self.playlist_filter, w.playlistFilterLetters, w.thisList, w.playlistFilterButton),
            (self.group_pages["artist"].filter_bar, w.artistLetters, w.artistFilterList, w.artistFilterButton),
            (self.group_pages["album"].filter_bar, w.albumLetters, w.albumFilterList, w.albumFilterButton),
        ):
            self.letter_bars.append(LetterBar(strip, view, bar.entry_count, bar.entry_name))
            strip.setVisible(button.isChecked())  # it goes with the list it jumps in
            button.toggled.connect(strip.setVisible)

    def table_letters(self, strip, view, proxy) -> LetterBar:
        """A strip for a song table: it jumps by the column the table is sorted by
        (by title while it isn't sorted)."""

        def text_at(row: int) -> str:
            column = proxy._sort_column
            if column < 0:
                keys = [c.key for c in proxy.columns]
                fixed = getattr(proxy, "fixed_key", "")  # a playlist its settings sort
                wanted = fixed if fixed in keys else "Title"
                column = keys.index(wanted) if wanted in keys else 0
            return str(proxy.index(row, column).data(Qt.ItemDataRole.DisplayRole) or "")

        return LetterBar(strip, view, proxy.rowCount, text_at)

    # ----- Suggestions: the Auto-DJ, asking first -----

    def setup_suggestions(self) -> None:
        self.recent_seeds: deque[Seed] = deque(maxlen=SEEDS)  # what played lately
        self.recent_keys: deque[str] = deque(maxlen=RECENT_KEPT)  # not suggested again soon
        self.suggestions_stale = True  # a new song played since the last suggestions
        self.suggestion_imports: dict[int, tuple[Path, list[SubsonicSong]]] = {}
        self.suggestions_tab = SuggestionsTab(
            self.window, self.library_model, self.subsonic, self.artist_info,
            lambda row: decode_cover(read_track_details(self.tracks[row]).cover), self.window
        )
        tab = self.suggestions_tab
        tab.play_next.connect(lambda rows: self.queue_tracks(rows, play_next=True))
        tab.add_to_queue.connect(lambda rows: self.queue_tracks(rows))
        tab.download.connect(self.download_suggestions)
        tab.open_album.connect(lambda row: self.go_to(row, "album"))
        tab.open_artist.connect(self.go_to)
        tab.open_server_artist.connect(self.show_server_artist)
        tab.refresh_requested.connect(self.refresh_suggestions)
        tab.open_artist_named.connect(self.open_artist_named)
        tab.find_release.connect(self.find_new_release)
        # New releases by the library's artists, looked for when the tab is opened.
        self.new_releases = NewReleases(library_db.data_dir(), self.window)
        tab.dismiss_releases.connect(self.new_releases.dismiss)
        self.new_releases.updated.connect(lambda _releases: self.show_new_releases())
        self.new_releases.cover_ready.connect(tab.release_cover)
        self.new_releases.failed.connect(
            lambda error: tab.set_status(tr("Cannot look for new releases: {error}").format(error=error))
        )
        self.auto_dj.suggested.connect(self.on_suggested)
        self.subsonic.job_done.connect(self.on_suggestion_download_done)
        # The weekly Discover playlist: looked at soon after starting, then every hour.
        w = self.window
        w.suggestionsWeekly.setChecked(self.settings.value(DISCOVER_KEY, True, type=bool))
        w.suggestionsWeekly.toggled.connect(self.set_weekly_discover)
        self.discover_timer = QTimer(w)
        self.discover_timer.setInterval(DISCOVER_CHECK_MS)
        self.discover_timer.timeout.connect(self.discover_check)
        self.discover_timer.start()
        QTimer.singleShot(DISCOVER_FIRST_CHECK_MS, self.discover_check)

    def note_listening(self) -> None:
        """A song started: the suggestions go by it from now on."""
        if self.server_song is not None:
            song = self.server_song
            self.recent_seeds.append(Seed(song.artist, song.title))
            self.recent_keys.append(match_key(song.artist, song.title))
        else:
            info = self.library_model.info(self.current_index)
            if self.away_from_music or info is None:
                return
            self.recent_seeds.append(Seed(info.artist, info.title, info.genre))
            self.recent_keys.append(match_key(info.artist, info.title))
        # Not looked for now: the list mustn't change under the user's eyes. The tab
        # looks again when it is opened, or when "Suggest Others" is clicked.
        self.suggestions_stale = True

    def refresh_suggestions(self) -> None:
        dj = self.auto_dj
        if dj is None or dj.suggesting:
            return
        seeds = list(self.recent_seeds)
        if not seeds:
            self.suggestions_tab.show([], [])
            return
        skip = set(self.recent_keys) | self.suggestions_tab.dismissed
        candidates, avoid = self.dj_candidates(skip)
        self.suggestions_stale = False
        self.suggestions_tab.set_status(tr("Looking for songs…"))
        dj.suggest(seeds, candidates, avoid, self.library_match)

    def show_server_artist(self, song: SubsonicSong) -> None:
        """A song's artist in the Subsonic tab."""
        w = self.window
        w.podcastsTab.setCurrentWidget(w.subsonicTab)
        self.subsonic_tab.open_artist_of(song)

    def refresh_suggestion_shelves(self, look_online: bool = False) -> None:
        """What the Suggestions tab shows besides the suggested songs: albums played
        lately, albums released on today's date, and new releases (looked for online
        if `look_online` and it is due)."""
        library = self.loaded_library
        albums, recent = [], []
        if library is not None:
            try:
                dates = library_db.load_tag_values(library.db_path, list(DATE_TAGS))
            except sqlite3.Error:
                dates = {}
            groups = self.filter_groups("album", list(range(len(self.tracks))))
            albums = albums_on(
                datetime.date.today(), groups,
                lambda row: dates.get(self.relative_path(self.tracks[row]), {}),
            )
            model = self.library_model
            played = []
            for group in groups:
                last = max((
                    info.last_played or 0 for row in group.rows if (info := model.info(row)) is not None
                ), default=0)
                if last and group.name:
                    played.append((last, group))
            played.sort(key=lambda entry: -entry[0])
            recent = [group for _last, group in played]
        self.suggestions_tab.show_albums(albums)
        self.suggestions_tab.show_recent(recent)
        self.show_new_releases()
        if look_online and library is not None and self.new_releases.due(library.id):
            self.look_for_new_releases()

    def look_for_new_releases(self) -> None:
        library = self.loaded_library
        try:
            tags = library_db.load_tag_values(library.db_path, [
                "musicbrainzartistid", "musicbrainzalbumartistid", "musicbrainzreleasegroupid",
            ])
        except sqlite3.Error:
            return
        songs, owned = [], set()
        for row, path in enumerate(self.tracks):
            info = self.library_model.info(row)
            if info is None:
                continue
            own = tags.get(self.relative_path(path), {})
            songs.append((info.artist, own.get("musicbrainzartistid", ""), info.album, info.title))
            if info.album_artist and info.album_artist.casefold() != info.artist.casefold():
                songs.append((info.album_artist, own.get("musicbrainzalbumartistid", ""), info.album, ""))
            owned.update(part.strip().lower() for part in own.get("musicbrainzreleasegroupid", "").split(";"))
        owned.discard("")
        self.new_releases.check(library.id, library_artists(songs), owned)

    def show_new_releases(self) -> None:
        """The new releases last found for this library, without those it has got since."""
        library = self.loaded_library
        releases = self.new_releases.releases(library.id) if library is not None else []
        if releases:
            had = set()
            for row in range(len(self.tracks)):
                info = self.library_model.info(row)
                if info is not None and info.album:
                    for name in {info.artist.casefold(), info.album_artist.casefold()}:
                        had.update((name, title) for title in titles(info.album))
            releases = [
                release for release in releases
                if not any((release.artist.casefold(), title) in had for title in titles(release.title))
            ]
        for release in releases:  # the covers already fetched; new ones come by cover_ready
            if path := self.new_releases.cover(release.id):
                self.suggestions_tab.release_cover(release.id, path)
        self.suggestions_tab.show_releases(releases)

    def open_artist_named(self, name: str) -> None:
        """A library artist, by name (from a new release)."""
        wanted = name.casefold()
        for field in ("album_artist", "artist"):
            for row in range(len(self.tracks)):
                info = self.library_model.info(row)
                if info is not None and getattr(info, field).casefold() == wanted:
                    self.go_to(row, field)
                    return

    def find_new_release(self, release: NewRelease) -> None:
        """Look for a new release on the Subsonic server, or else show it on MusicBrainz."""
        if self.subsonic.configured:
            self.search_subsonic(f"{release.artist} {release.title}")
        elif not QDesktopServices.openUrl(QUrl(release.url)):
            self.show_status(tr("Cannot open the web browser"))

    def on_suggested(self, rows: list[int], songs: list[SubsonicSong], purpose: str) -> None:
        if purpose == "discover":
            self.make_discover_playlist(rows, songs)
            return
        dismissed = self.suggestions_tab.dismissed
        songs = [s for s in songs if match_key(s.artist, s.title) not in dismissed]
        self.suggestions_tab.show(rows, songs)

    # The weekly Discover playlist.

    def set_weekly_discover(self, on: bool) -> None:
        self.settings.setValue(DISCOVER_KEY, on)
        if on:
            self.discover_check()

    def discover_week(self) -> str:
        year, week, _day = datetime.date.today().isocalendar()
        return f"{year}-{week}"  # a new one from each Monday on

    def discover_check(self) -> None:
        """Make this week's Discover playlist, if it is due and there is something to
        go by: the songs played in the week before."""
        library, dj = self.loaded_library, self.auto_dj
        if (
            library is None or dj is None or dj.suggesting or self.playlist_store is None
            or not self.settings.value(DISCOVER_KEY, True, type=bool)
            or self.settings.value(f"{DISCOVER_WEEK_KEY}/{library.id}", "", type=str) == self.discover_week()
        ):
            return
        now = time.time()
        model = self.library_model
        played = [
            (info.last_played, row) for row in range(model.rowCount())
            if (info := model.info(row)) is not None and info.last_played
        ]
        lately = sorted((p for p in played if now - p[0] < DISCOVER_SEED_DAYS * 86400), reverse=True)
        if not lately:
            return  # nothing played this week: there is nothing to go by (yet)
        seeds = []
        for _when, row in lately[:DISCOVER_SEEDS]:
            info = model.info(row)
            seeds.append(Seed(info.artist, info.title, info.genre))
        skip = {  # played this month already: not "discovered"
            match_key(model.info(row).artist, model.info(row).title)
            for when, row in played if now - when < DISCOVER_FRESH_DAYS * 86400
        } | self.suggestions_tab.dismissed
        candidates, avoid = self.dj_candidates(skip)
        dj.suggest(
            seeds, candidates, avoid, self.library_match,
            "discover", DISCOVER_LIBRARY_SONGS, DISCOVER_SERVER_SONGS,
        )

    def make_discover_playlist(self, rows: list[int], songs: list[SubsonicSong]) -> None:
        store, library = self.playlist_store, self.loaded_library
        rows = [row for row in rows if 0 <= row < len(self.tracks)]
        if store is None or library is None or not rows:
            return
        name = tr("Discover")
        try:
            playlist = store.load(name) if name in store.names() else Playlist(name)
        except (OSError, ValueError):
            playlist = Playlist(name)
        if playlist.is_auto:  # someone's own auto-playlist has the name: leave it be
            return
        playlist.tracks = [self.relative_path(self.tracks[row]) for row in rows]
        description = tr("Picked for you on {date}, from what you played the week before.").format(
            date=QLocale.system().toString(QDate.currentDate(), QLocale.FormatType.ShortFormat)
        )
        if songs:
            description += "\n" + tr("Also worth downloading (Suggestions tab): {songs}").format(
                songs=", ".join(f"{s.artist} – {s.title}" if s.artist else s.title for s in songs)
            )
        playlist.description = description
        try:
            store.save(playlist)
        except OSError as error:
            self.show_status(tr("Cannot save the Discover playlist: {error}").format(error=error))
            return
        self.settings.setValue(f"{DISCOVER_WEEK_KEY}/{library.id}", self.discover_week())
        self.refresh_playlist_list(select=self.current_playlist)
        if self.current_playlist == name:
            self.show_playlist(name)
        self.show_status(tr("Your Discover playlist has %n new song(s)", "", len(rows)))

    def download_suggestions(self, songs: list[SubsonicSong]) -> None:
        library = self.loaded_library
        if library is None:
            self.suggestions_tab.download_failed(songs, tr("Open a library first"))
            return
        self._party_import_job += 1  # the same numbers as the party's downloads
        job = self._party_import_job
        self.suggestion_imports[job] = (library.root, songs)
        self.subsonic.import_songs(job, songs, library.root)

    def on_suggestion_download_done(self, job: int, result, error: str) -> None:
        entry = self.suggestion_imports.pop(job, None)
        if entry is None:
            return  # someone else's
        root, songs = entry
        rows = self.add_imported_songs(root, result) if not error and result else []
        if not rows:
            self.suggestions_tab.download_failed(songs, error or tr("That song could not be fetched."))
            return
        self.queue_tracks(rows)
        self.suggestions_tab.downloaded(songs)

    def dj_candidates(self, skip: set[str]) -> tuple[list[Candidate], set[str]]:
        """The library songs the Auto-DJ may pick or suggest (not those in `skip`, by
        match_key, nor queued or playing ones), and every match_key it must avoid."""
        model = self.library_model
        queued = self.play_order.queued_rows()
        playing = self.play_order.current_row
        avoid = set(skip)
        candidates = []
        for row in range(model.rowCount()):
            info = model.info(row)
            key = match_key(info.artist, info.title)
            if row in queued or row == playing:
                avoid.add(key)
                continue
            if key in skip:
                continue
            genres = frozenset(genre.casefold() for genre in genres_of(info.genre))
            candidates.append(Candidate(row, artist_key(info.artist), genres))
        return candidates, avoid

    # ----- Subsonic -----

    def setup_subsonic(self) -> None:
        """The Subsonic tab, its settings, songs played from the server, and the
        party's way to the server (see subsonic.py and subsonic_view.py)."""
        self.subsonic = SubsonicService(self.settings, self.window)
        # The library's songs by match_key, to tell which server songs it has
        # already. Replaced whole when the library changes, so the party's server
        # threads can read it while the main thread makes a new one.
        self.library_match: dict[str, int] = {}
        # (A new library or changed songs: refresh_filter_bars works it out again.)
        self.refresh_library_match()
        self.subsonic_tab = SubsonicTab(
            self.window,
            self.subsonic,
            library_root=lambda: self.loaded_library.root if self.loaded_library else None,
            in_library=self.library_row_of,
            other_spellings=self.other_spellings,
            artists=self.artist_info,
            identity_of=self.server_artist_identity,
            parent=self.window,
        )
        self.subsonic_tab.play_song.connect(self.play_server_song)
        self.subsonic_tab.songs_imported.connect(self.on_songs_imported)
        self.subsonic_tab.open_settings.connect(self.show_subsonic_settings)
        self.subsonic.cover_ready.connect(self.on_server_cover)
        self.subsonic.tested.connect(self.on_subsonic_tested)
        self.subsonic.job_done.connect(self.on_party_import_done)
        self.party_imports: dict[int, PartyImport] = {}  # by job number
        self._party_import_job = 0
        self.subsonic_party_source = SubsonicPartySource(
            self.subsonic, self.party_import, lambda: self.library_match
        )
        self.auto_dj = AutoDj(LASTFM_API_KEY, self.subsonic, self.window)
        self.auto_dj.picked.connect(self.on_auto_dj_picked)
        self.use_subsonic_at_party(self.settings.value("subsonic/party", True, type=bool))

    def refresh_library_match(self) -> None:
        self.forget_latin_names()  # the library's rows changed
        model = self.library_model
        latin = self.latin_tags()
        match: dict[str, int] = {}
        for row in range(model.rowCount()):
            info = model.info(row)
            match.setdefault(match_key(info.artist, info.title), row)
            # The same song written another way (the Localised tab) is no new song.
            other = latin.get(self.relative_path(self.tracks[row]), {}) if row < len(self.tracks) else {}
            artist = other.get(LATIN_TAGS["artist"]) or other.get(LATIN_TAGS["albumartist"])
            title = other.get(LATIN_TAGS["title"])
            if artist or title:
                match.setdefault(match_key(artist or info.artist, title or info.title), row)
        self.library_match = match
        # The albums in the Suggestions tab are library rows, which have changed.
        if hasattr(self, "suggestions_tab"):
            self.refresh_suggestion_shelves()

    # ----- names written another way (the tag editor's Localised tab) -----

    def forget_latin_names(self) -> None:
        self._latin_tags = None
        self._latin_artists = None
        self._latin_pairs = None

    def other_spellings(self, text: str) -> list[str]:
        """The searched names written another way, as the library's songs have them:
        searching "ミラクルミュージカル" gives "Miracle Musical" if songs have that on
        their Localised tab, and the other way round. Only whole names count, so a
        search for a word doesn't fan out into many."""
        wanted = text_key(text).strip()
        if not wanted:
            return []
        if self._latin_pairs is None:
            pairs: dict[tuple[str, str], tuple[str, str, str, str]] = {}
            latin = self.latin_tags()
            for row, path in enumerate(self.tracks):
                tags = latin.get(self.relative_path(path))
                info = self.library_model.info(row)
                if not tags or info is None:
                    continue
                for field, tag in (
                    ("artist", "artist"), ("album_artist", "albumartist"),
                    ("album", "album"), ("title", "title"),
                ):
                    own, other = getattr(info, field), tags.get(LATIN_TAGS[tag], "")
                    if own and other and text_key(own) != text_key(other):
                        pairs.setdefault(
                            (text_key(own), text_key(other)), (text_key(own), own, text_key(other), other)
                        )
            self._latin_pairs = list(pairs.values())
        found: list[str] = []
        for own_key, own, other_key, other in self._latin_pairs:
            if wanted == own_key and other not in found:
                found.append(other)
            elif wanted == other_key and own not in found:
                found.append(own)
        return found[:OTHER_SPELLINGS_SEARCHED]

    def latin_tags(self) -> dict[str, dict[str, str]]:
        """Every song's Localised tags: {relative path: {tag name: value}}."""
        if self._latin_tags is None:
            library = self.loaded_library
            try:
                self._latin_tags = (
                    library_db.load_tag_values(library.db_path, list(LATIN_TAGS.values()))
                    if library is not None else {}
                )
            except sqlite3.Error:
                self._latin_tags = {}
        return self._latin_tags

    def latin_also(self, row: int) -> tuple[str, str, str] | None:
        """A song's (artist, title, album) written another way, for online lookups to
        try when its own names find nothing; None if it has none."""
        if not 0 <= row < len(self.tracks):
            return None
        tags = self.latin_tags().get(self.relative_path(self.tracks[row]), {})
        artist = tags.get(LATIN_TAGS["artist"]) or tags.get(LATIN_TAGS["albumartist"]) or ""
        names = (artist, tags.get(LATIN_TAGS["title"], ""), tags.get(LATIN_TAGS["album"], ""))
        return names if any(names) else None

    def other_artist_name(self, name: str) -> str:
        """An artist's name written another way, from its songs' Localised tab ("")."""
        if self._latin_artists is None:
            found: dict[str, str] = {}
            latin = self.latin_tags()
            for row, path in enumerate(self.tracks):
                tags = latin.get(self.relative_path(path))
                info = self.library_model.info(row)
                if not tags or info is None:
                    continue
                for field, tag in (("artist", "artist"), ("album_artist", "albumartist")):
                    own, other = getattr(info, field), tags.get(LATIN_TAGS[tag])
                    if own and other:
                        found.setdefault(own.casefold(), other)
            self._latin_artists = found
        return self._latin_artists.get(name.casefold(), "")

    def mark_same_names(self) -> None:
        """Tell artists with the same name apart, by the MusicBrainz IDs in the files."""
        library = self.loaded_library
        try:
            tags = (
                library_db.load_tag_values(library.db_path, list(ID_TAGS.values()))
                if library is not None else {}
            )
        except sqlite3.Error:
            tags = {}
        infos = [self.library_model.info(row) for row in range(len(self.tracks))]
        paths = [self.relative_path(path) for path in self.tracks] if library is not None else []
        if len(paths) != len(infos) or None in infos:
            return
        ids = mark_shared_names(infos, lambda row: tags.get(paths[row], {}))
        self._artist_ids = {name: next(iter(found)) for name, found in ids.items() if len(found) == 1}

    def artist_mbid(self, name: str) -> str:
        """An artist's MusicBrainz ID from the songs' tags, "" if they have none or disagree."""
        return self._artist_ids.get(name.casefold(), "")

    def server_artist_identity(self, name: str, mbid: str) -> str:
        """Whose description to show for an artist on the Subsonic server: by its ID if
        it is not the artist the library knows by that name (see same_name.py)."""
        mbid = mbid.lower()
        return name if not mbid or mbid == self.artist_mbid(name) else identity(name, mbid)

    def albums_by(self, artist: str) -> list[str]:
        """The titles of the albums with songs by an artist that shares its name, by its
        identity (see same_name.py)."""
        infos = (self.library_model.info(row) for row in range(self.library_model.rowCount()))
        key = artist.casefold()
        return list(dict.fromkeys(
            info.album for info in infos
            if info is not None and info.album and info.artist_id
            and identity(info.artist, info.artist_id).casefold() == key
        ))

    def library_row_of(self, song: SubsonicSong) -> int:
        """The library's copy of a server song, or -1 if it has none."""
        return self.library_match.get(match_key(song.artist, song.title), -1)

    def use_subsonic_at_party(self, enabled: bool) -> None:
        source = self.subsonic_party_source
        if enabled:
            self.party.sources[source.name] = source
        else:
            self.party.sources.pop(source.name, None)
        self.settings.setValue("subsonic/party", enabled)

    def show_subsonic_settings(self) -> None:
        self.show_settings()
        d = self.settings_window
        d.settingsTabs.setCurrentWidget(d.subsonicSettingsTab)

    def connect_subsonic_settings(self, d) -> None:
        """Settings, Subsonic: saved as soon as a field is left."""
        config = load_config(self.settings)
        d.subsonicUrl.setText(config.url)
        d.subsonicUser.setText(config.user)
        d.subsonicPassword.setText(config.password)
        for field in (d.subsonicUrl, d.subsonicUser, d.subsonicPassword):
            field.editingFinished.connect(self.save_subsonic_settings)
        d.subsonicTest.clicked.connect(lambda _checked=False: self.test_subsonic())
        d.subsonicParty.setChecked(self.settings.value("subsonic/party", True, type=bool))
        d.subsonicParty.toggled.connect(self.use_subsonic_at_party)
        for box, key in ((d.subsonicLevel, SUBSONIC_LEVEL_KEY), (d.subsonicLyrics, SUBSONIC_LYRICS_KEY)):
            box.setChecked(self.settings.value(key, True, type=bool))
            box.toggled.connect(lambda on, k=key: self.settings.setValue(k, on))

    def subsonic_fields(self) -> SubsonicConfig:
        d = self.settings_window
        url = d.subsonicUrl.text().strip().rstrip("/")
        if url and "://" not in url:
            url = f"http://{url}"
        return SubsonicConfig(url, d.subsonicUser.text().strip(), d.subsonicPassword.text())

    def save_subsonic_settings(self) -> None:
        config = self.subsonic_fields()
        old = load_config(self.settings)
        self.settings.setValue("subsonic/url", config.url)
        self.settings.setValue("subsonic/user", config.user)
        if config.password != old.password:
            try:
                save_password(config.password)
            except OSError as error:
                self.settings_window.subsonicTestResult.setText(
                    tr("Cannot save the password: {error}").format(error=error)
                )
        if config != old:
            self.subsonic.reload_config()
            self.subsonic_tab.refresh()

    def test_subsonic(self) -> None:
        self.save_subsonic_settings()
        self.settings_window.subsonicTest.setEnabled(False)
        self.settings_window.subsonicTestResult.setText(tr("Connecting…"))
        self.subsonic.test(self.subsonic_fields())

    def on_subsonic_tested(self, server: str, error: str) -> None:
        d = self.settings_window
        if d is None:
            return
        d.subsonicTest.setEnabled(True)
        d.subsonicTestResult.setText(
            error or tr("Connected to {server}").format(server=server)
        )

    # Playing a song from the server: like an episode, the library's music waits.

    def play_server_song(self, song: SubsonicSong) -> None:
        self.save_episode_position()
        self.enter_side_mode()
        self.stop_episode()
        self.stop_station()
        self.server_song = song
        self.position_ms = 0
        self.player.play_episode(self.subsonic.client.stream_url(song), 0)
        self.show_status(tr("Playing {title} from the server").format(title=song.title))

    def finish_server_song(self) -> None:
        """The server's song ended (or Next): the library's music carries on."""
        row = self.music_row_before
        if 0 <= row < len(self.tracks):
            self.play_index(row)  # where it was put aside
            return
        self.leave_side_modes()
        self.player.unload()
        self.show_nothing_playing()

    def show_server_song_info(self) -> None:
        song = self.server_song
        if song is None:
            return
        w = self.window
        self.track_title.set_text(song.title)
        w.trackInfoTitle.setText(html.escape(song.title))
        w.trackInfoArtistAlbumArtist.setText(html.escape(song.artist))
        album = f"{song.album} ({song.year})" if song.album and song.year else song.album
        w.trackInfoAlbumYear.setText(html.escape(album))
        self.track_audio_format = ""
        w.trackInfoFile.setText(
            f'<span style="color: {theme.dimmed_text_on_panel()}; font-size: 8pt">'
            f"{html.escape(tr('From the Subsonic server'))}</span>"
        )
        self.update_window_title(song.title, song.artist, song.album)
        self.set_visualiser_cover(None)
        self.full_cover_data = None
        self.mpris_art_url = ""
        self.cover_view.set_image(None)
        self.lyrics_view.clear()
        self.cast_screen.lyrics.clear()
        self.current_lyrics = None
        self.rating_stars.set_rating(0, enabled=False)
        self.subsonic.fetch_cover(song.cover, SERVER_COVER_SIDE)

    def on_server_cover(self, cover: str, data) -> None:
        """The playing server song's cover arrived."""
        song = self.server_song
        if song is None or song.cover != cover or not data:
            return
        image = decode_cover(data)
        if image is None:
            return
        self.set_visualiser_cover(image)
        self.full_cover_data = data
        self.mpris_art_url = cover_file_url(data)
        self.cover_view.set_image(image)
        self.update_mpris()
        self.send_cast_details()

    def server_song_mpris_metadata(self) -> dict:
        song = self.server_song
        metadata = {
            "mpris:trackid": ("o", "/org/musichive/subsonic"),
            "xesam:title": ("s", song.title),
        }
        duration_ms = self.duration_ms or song.duration_s * 1000
        if duration_ms:
            metadata["mpris:length"] = ("x", duration_ms * 1000)
        if self.mpris_art_url:
            metadata["mpris:artUrl"] = ("s", self.mpris_art_url)
        if song.artist:
            metadata["xesam:artist"] = ("as", [song.artist])
        if song.album:
            metadata["xesam:album"] = ("s", song.album)
        return metadata

    # Songs imported from the server join the library without a scan.

    def on_songs_imported(self, root: Path, results: list) -> None:
        rows = self.add_imported_songs(root, results)
        if rows:
            what = self.library_model.info(rows[0]).title if len(rows) == 1 else tr(
                "%n song(s)", "", len(rows)
            )
            self.show_status(tr("Imported {what} into the library").format(what=what))

    def add_imported_songs(self, root: Path, results: list) -> list[int]:
        """Add songs copied into the library folder `root`; returns their rows. Songs
        for a library that is no longer open wait for its next scan."""
        library = self.loaded_library
        if library is None or library.root != root or not results:
            return []
        tracks = [track for track, _covers in results]
        covers: dict[str, bytes] = {}
        for _track, found in results:
            covers.update(found)
        try:
            library_db.add_tracks(library.db_path, tracks, covers)
        except sqlite3.Error as error:
            self.show_status(tr("Cannot add the songs to the library: {error}").format(error=error))
            return []
        paths = [root / track.rel_path for track in tracks]
        # What the library recorded, which auto-playlists such as Recently Added go by:
        # when each song joined it, and its file size.
        try:
            added = library_db.added_times(library.db_path, [track.rel_path for track in tracks])
        except sqlite3.Error:
            added = {}
        now = time.time()
        for track in tracks:
            track.info.added_at = added.get(track.rel_path, now)
            track.info.file_size = track.file_size
        first = len(self.tracks)
        table_bar = self.window.libraryList.verticalScrollBar()
        table_scroll = table_bar.value()
        self.tracks.extend(paths)
        self.library_change_burst = True
        try:
            self.library_model.add_rows(paths, [track.info for track in tracks], covers)
        finally:
            self.library_change_burst = False
        self.play_order.library_rows_added(len(paths))
        # Everything a rescan would bring up to date: the tabs' filter bars (artists,
        # albums, genres…), the search, auto-playlists such as Recently Added.
        self.schedule_library_refresh()
        if self.current_index >= 0:
            self.select_in_table(self.current_index)
        self.refresh_upcoming(keep_scroll=True)
        self.update_library_stats()
        QTimer.singleShot(0, lambda: table_bar.setValue(table_scroll))
        return list(range(first, first + len(paths)))

    # A party guest's song from the server: imported, tagged, then queued.

    def party_import(self, song: SubsonicSong, guest: Guest) -> str:
        library = self.loaded_library
        if library is None:
            raise PartyError(tr("MusicHive has no library open."))
        row = self.library_row_of(song)
        if row >= 0:  # the library has it already: nothing to download
            return self.party_queue_song(row, guest.name)
        if guest.id != AUTO_DJ_ID:
            self.party_seeds.append(Seed(song.artist, song.title))
        self._party_import_job += 1
        job = self._party_import_job  # positive: the tab's own jobs are negative
        # Its place in the queue is kept from now on, so songs asked for later stay
        # behind it however long the download takes. While nothing plays there is
        # no queue: then it starts once it is there.
        key = f"party-{job}"
        placed = (
            self.station_id is None and self.episode_id is None
            and self.play_order.add_placeholder(Placeholder(key, song.title, song.artist), guest.name)
        )
        self.party_imports[job] = PartyImport(library.root, guest, key if placed else "")
        if placed:
            self.refresh_upcoming(keep_scroll=True)
        self.subsonic.import_songs(job, [song], library.root, guest_download=True)
        self.show_status(tr("{name} asked for {title}; fetching it from the server…").format(
            name=guest.name, title=song.title,
        ))
        if placed:
            return tr("Fetching {title}. Its place in the queue is kept.").format(title=song.title)
        return tr("Fetching {title}. It joins the queue when it's ready.").format(title=song.title)

    def on_party_import_done(self, job: int, result, error: str) -> None:
        entry = self.party_imports.pop(job, None)
        if entry is None:
            return  # one of the tab's
        guest = entry.guest
        rows = self.add_imported_songs(entry.root, result) if not error and result else []
        if not rows:
            if entry.placeholder:
                self.play_order.drop_placeholder(entry.placeholder)
                self.refresh_upcoming(keep_scroll=True)
            self.party.notify(guest.id, error or tr("That song could not be fetched."))
            return
        title = self.library_model.info(rows[0]).title
        if entry.placeholder:
            if self.play_order.fill_placeholder(entry.placeholder, rows[0]):
                self.refresh_upcoming(keep_scroll=True)
                message = tr("{title} is in the queue").format(title=title)
            else:  # the host took it out of the queue meanwhile
                message = tr("{title} was taken out of the queue").format(title=title)
        else:
            try:
                message = self.party_queue_song(rows[0], guest.name)
            except PartyError as problem:
                message = str(problem)
        self.party.notify(guest.id, message)

    # ----- Party Mode -----

    def setup_party(self) -> None:
        """Guests add songs to the queue from their phones (see party.py)."""
        self.party = PartyHost(
            state=self.party_state,
            skip=self.play_next,
            parent=self.window,
        )
        library = LibrarySource(self.party_songs, self.party_queue_song, self.library_model.cover_data)
        self.party.sources[library.name] = library
        # Search results name songs by their row; new rows make old results useless.
        self.library_model.modelReset.connect(
            lambda: setattr(library, "generation", library.generation + 1)
        )
        self.party.vote_skip = self.settings.value("partyVoteSkip", True, type=bool)
        self.party.guest_limit = self.settings.value("partyGuestLimit", 0, type=int)
        self.party.waiting_for = self.party_waiting_for
        self.party.host_command = self.party_host_command
        pin = self.settings.value("partyHostPin", "", type=str)
        self.party.set_host_pin(pin if is_host_pin(pin) else "")
        # The host's slider on the phone follows the volume however it changes.
        self.window.volumeSlider.valueChanged.connect(lambda _value: self.party.changed())
        self.party.guests_changed.connect(self.update_party_window)
        self.party.stopped.connect(self.send_party_to_tv)  # the TV's QR code goes away
        self.party_window = None  # made the first time it opens
        self.party_on_tv = False  # the QR code is shown on a TV cast to
        self.party.reacted.connect(self.on_party_reaction)
        # For the recap's playlist, and so the Auto-DJ never repeats a song.
        self.party_played: list[Path] = []  # library songs that played, in order
        self.party_played_keys: set[str] = set()  # their match_keys (and server songs')
        self.party_seeds: deque[Seed] = deque(maxlen=SEEDS)  # the guests' latest picks
        self.auto_dj: AutoDj | None = None  # made with the Subsonic service
        self.auto_dj_on = self.settings.value("partyAutoDj", False, type=bool)
        self.auto_dj_resting = QTimer(self.window)  # after a look that found nothing
        self.auto_dj_resting.setSingleShot(True)
        self.auto_dj_resting.setInterval(NOTHING_FOUND_WAIT_MS)
        self.window.actionPartyMode.triggered.connect(
            lambda _checked=False: self.show_party_window()
        )
        self.remote_window = None  # the Phone Remote window, made the first time
        self.window.actionPhoneRemote.triggered.connect(
            lambda _checked=False: self.show_remote_window()
        )

    def show_party_window(self) -> None:
        """Start the party, if it hasn't started, and show its QR code."""
        starting = not self.party.running or self.party.mode != "party"
        if self.remote_window is not None:
            self.remote_window.close()  # the remote becomes a party (the PIN still works)
        try:
            address = self.party.start("party", self.address_code("party"))
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot start Party Mode"), str(error))
            return
        self.send_party_to_tv()  # the TV's page gets its QR button
        if starting:  # a new party: a new recap
            self.party_played = []
            self.party_played_keys = set()
            self.party_seeds.clear()
            self.note_party_song()  # the song playing as it starts
            QTimer.singleShot(0, self.auto_dj_check)
        if self.party_window is None:
            window = self.party_window = load_dialog(PARTY_WINDOW_UI_FILE, self.window)
            window.partyCopyAddress.clicked.connect(
                lambda: self.copy_text(self.party.address(), tr("Address copied"))
            )
            window.partyNewAddress.clicked.connect(lambda: self.new_address("party"))
            window.partyVoteSkip.setChecked(self.party.vote_skip)
            window.partyVoteSkip.toggled.connect(self.set_party_vote_skip)
            window.partyEnd.clicked.connect(self.end_party)
            window.partyClose.clicked.connect(window.close)
            window.partyShowOnTv.toggled.connect(self.set_party_on_tv)
            self._party_limit = NumberField(window.partyGuestLimit)
            self._party_limit.setValue(self.party.guest_limit)
            self._party_limit.valueChanged.connect(self.set_party_guest_limit)
            window.partyHostPin.setValidator(
                QRegularExpressionValidator(QRegularExpression(r"\d{0,8}"), window.partyHostPin)
            )
            window.partyHostPin.setText(self.settings.value("partyHostPin", "", type=str))
            window.partyHostPin.editingFinished.connect(
                lambda: self.set_party_host_pin(window.partyHostPin.text())
            )
            window.partyAutoDj.setChecked(self.auto_dj_on)
            window.partyAutoDj.toggled.connect(self.set_auto_dj)
            window.partyKeepPlaylist.setChecked(self.keeps_party_playlist())
            window.partyKeepPlaylist.toggled.connect(
                lambda on: self.settings.setValue("partyKeepPlaylist", on)
            )
        window = self.party_window
        side = PARTY_QR_SIDE
        ratio = window.devicePixelRatioF()
        code = qr_image(address, round(side * ratio))
        window.partyNoQr.setVisible(code is None)
        window.partyQrImage.setVisible(code is not None)
        if code is not None:
            pixmap = QPixmap.fromImage(code)
            pixmap.setDevicePixelRatio(ratio)
            window.partyQrImage.setPixmap(pixmap)
        window.partyAddress.setText(address)
        self.update_party_window()
        window.show()
        window.raise_()
        window.activateWindow()

    # ----- the phone remote: the party's page with only the host's parts -----

    def show_remote_window(self) -> None:
        if self.party.running and self.party.mode == "party":
            self.show_status(tr("Party Mode is on: its host PIN works as a remote too"))
            self.show_party_window()
            return
        try:
            address = self.party.start("remote", self.address_code("remote"))
        except OSError as error:
            QMessageBox.warning(self.window, tr("Cannot start the remote"), str(error))
            return
        if self.remote_window is None:
            window = self.remote_window = load_dialog(REMOTE_WINDOW_UI_FILE, self.window)
            window.remoteCopyAddress.clicked.connect(
                lambda: self.copy_text(self.party.address(), tr("Address copied"))
            )
            window.remoteNewAddress.clicked.connect(lambda: self.new_address("remote"))
            window.remotePin.setValidator(
                QRegularExpressionValidator(QRegularExpression(r"\d{0,8}"), window.remotePin)
            )
            window.remotePin.editingFinished.connect(
                lambda: self.set_party_host_pin(window.remotePin.text())
            )
            window.remoteStop.clicked.connect(self.stop_remote)
            window.remoteClose.clicked.connect(window.close)
        window = self.remote_window
        window.remotePin.setText(self.settings.value("partyHostPin", "", type=str))
        ratio = window.devicePixelRatioF()
        code = qr_image(address, round(REMOTE_QR_SIDE * ratio))
        window.remoteNoQr.setVisible(code is None)
        window.remoteQrImage.setVisible(code is not None)
        if code is not None:
            pixmap = QPixmap.fromImage(code)
            pixmap.setDevicePixelRatio(ratio)
            window.remoteQrImage.setPixmap(pixmap)
        window.remoteAddress.setText(address)
        window.show()
        window.raise_()
        window.activateWindow()

    def address_code(self, mode: str) -> str:
        """The code in the party's (or the remote's) address. It is kept, so the
        address stays the same from one time to the next and can be bookmarked."""
        key = f"{PARTY_CODE_KEY}/{mode}"
        code = self.settings.value(key, "", type=str)
        if not valid_code(code):
            code = new_code()
            self.settings.setValue(key, code)
        return code

    def new_address(self, mode: str) -> None:
        """A new code: the old address (and bookmarks of it) stop working."""
        code = new_code()
        self.settings.setValue(f"{PARTY_CODE_KEY}/{mode}", code)
        if self.party.running and self.party.mode == mode:
            self.party.set_code(code)
            if mode == "party":
                self.show_party_window()  # the new QR code and address
                self.send_party_to_tv()
            else:
                self.show_remote_window()
        self.show_status(tr("New address made; the old one no longer works"))

    def stop_remote(self) -> None:
        if self.party.mode == "remote":
            self.party.stop()
        if self.remote_window is not None:
            self.remote_window.close()
        self.show_status(tr("The phone remote is off"))

    def end_party(self) -> None:
        self.party.stop()
        if self.party_window is not None:
            self.party_window.partyShowOnTv.setChecked(False)
            self.party_window.close()
        self.show_status(tr("The party has ended"))
        self.show_party_recap(self.save_party_playlist() if self.keeps_party_playlist() else "")

    # ----- the party recap -----

    def keeps_party_playlist(self) -> bool:
        """Whether the songs that played at a party are kept as a playlist (Party Mode)."""
        return self.settings.value("partyKeepPlaylist", True, type=bool)

    def save_party_playlist(self) -> str:
        """Keep the library songs that played at the party as a playlist; its name,
        or "" if there is none (no songs, or no library)."""
        store, library = self.playlist_store, self.loaded_library
        paths = list(dict.fromkeys(self.party_played))
        if store is None or library is None or not paths:
            return ""
        started = datetime.datetime.fromtimestamp(self.party.recap.started)
        base = tr("Party {date}").format(date=started.strftime("%Y-%m-%d %H.%M"))
        name, number = base, 2
        while store.check_name(name) is not None:  # taken (by another party that minute)
            name = f"{base} ({number})"
            number += 1
        playlist = Playlist(name, tracks=[self.relative_path(path) for path in paths])
        playlist.description = tr("The songs that played at the party.")
        try:
            store.save(playlist)
        except OSError as error:
            self.show_status(tr("Cannot save the party's playlist: {error}").format(error=error))
            return ""
        self.refresh_playlist_list(select=self.current_playlist)
        return name

    def show_party_recap(self, playlist: str) -> None:
        recap = self.party.recap
        if not recap.played:
            return  # nothing played: nothing to look back on
        d = load_dialog(PARTY_RECAP_UI_FILE, self.window)
        d.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        minutes = round((time.time() - recap.started) / 60)
        lines = [tr("%n song(s) played", "", len(recap.played)),
                 tr("%n minute(s) of party", "", minutes)]
        if recap.guests:
            lines.append(tr("%n guest(s) joined", "", len(recap.guests)))
        top = recap.added.most_common(1)
        if top:
            lines.append(tr("Top DJ: {name}, with %n song(s)", "", top[0][1]).format(name=top[0][0]))
        loved = recap.loved()
        if loved is not None:
            song = f"{loved.title} – {loved.artist}" if loved.artist else loved.title
            lines.append(tr("Most loved: {song}").format(song=song))
        if recap.reactions:
            emoji, count = recap.reactions.most_common(1)[0]
            lines.append(tr("Favourite reaction: {emoji} (%n time(s))", "", count).format(emoji=emoji))
        if recap.vote_skips:
            lines.append(tr("%n song(s) skipped by vote", "", recap.vote_skips))
        d.partyRecapText.setText("<br>".join(html.escape(line) for line in lines))
        d.partyRecapPlaylist.setText(
            tr("The songs are kept as the playlist “{name}”.").format(name=playlist) if playlist else ""
        )
        d.partyRecapOpen.setVisible(bool(playlist))
        d.partyRecapOpen.clicked.connect(lambda: (self.open_party_playlist(playlist), d.close()))
        d.partyRecapClose.clicked.connect(d.close)
        d.show()

    def open_party_playlist(self, name: str) -> None:
        self.window.podcastsTab.setCurrentWidget(self.window.playlistsTab)
        self.select_playlist(name)

    def note_party_song(self) -> None:
        """A song started during a party: remember it for the recap and the Auto-DJ."""
        if not self.party.running or self.party.mode != "party":
            return
        if self.server_song is not None:
            self.party_played_keys.add(match_key(self.server_song.artist, self.server_song.title))
            return
        info = self.library_model.info(self.current_index)
        if self.away_from_music or info is None:
            return
        self.party_played.append(self.tracks[self.current_index])
        self.party_played_keys.add(match_key(info.artist, info.title))

    # ----- emoji reactions -----

    def on_party_reaction(self, emoji: str, _name: str) -> None:
        """A guest reacted: the emoji floats up over the visualisers and the TV."""
        for visualizer in (self.visualizer, self.mini_visualizer, self.cast_screen.visualizer):
            visualizer.add_reaction(emoji)
        self.player.send_party_reaction(emoji)

    # ----- the Auto-DJ -----

    def set_auto_dj(self, on: bool) -> None:
        self.auto_dj_on = on
        self.settings.setValue("partyAutoDj", on)
        self.auto_dj_resting.stop()
        if on:
            self.auto_dj_check()

    def auto_dj_check(self) -> None:
        """At a party with the Auto-DJ on: if nothing is queued, it looks for a song."""
        dj = self.auto_dj
        if (
            dj is None or dj.busy or not self.auto_dj_on or not self.party.running
            or self.party.mode != "party"
            or self.auto_dj_resting.isActive()
            or self.station_id is not None or self.episode_id is not None
            or self.play_order.current_row < 0  # nothing to queue behind
            or self.play_order.queued_ahead() >= KEEP_AHEAD
            # A playlist, artist or album chosen to play goes first: the Auto-DJ only
            # takes over once it has run out. (The whole library never runs out, so
            # while that plays, it adds songs as before.)
            or (self.playing_a_list() and self.play_order.own_ahead() > 0)
        ):
            return
        model = self.library_model
        candidates, avoid = self.dj_candidates(self.party_played_keys)
        seeds = list(self.party_seeds)
        if not seeds:  # no guest picked anything yet: go by the playing song
            info = model.info(self.play_order.current_row)
            if info is not None:
                seeds = [Seed(info.artist, info.title, info.genre)]
        dj.pick(seeds, candidates, avoid, self.library_match)

    def playing_a_list(self) -> bool:
        """A playlist, or an artist's, album's or the history's songs, are playing,
        rather than the whole library."""
        return self.play_source is not None or self.source_group is not None

    def on_auto_dj_picked(self, picked) -> None:
        if not self.party.running or not self.auto_dj_on:
            return
        if self.playing_a_list() and self.play_order.own_ahead() > 0:
            return  # a playlist started while it looked: that goes first
        name = tr("Auto-DJ")
        if picked is None:
            self.auto_dj_resting.start()  # nothing fits now; it tries again in a while
            return
        kind, what = picked
        if kind == "library":
            info = self.library_model.info(what)
            if info is None or self.play_order.current_row < 0:
                return
            self.play_order.add_party_song(what, name)
            self.refresh_upcoming(keep_scroll=True)
            self.show_status(tr("Auto-DJ added {title}").format(title=info.title))
        else:
            try:
                self.party_import(what, Guest(AUTO_DJ_ID, name))
            except PartyError as problem:
                self.show_status(str(problem))
                self.auto_dj_resting.start()

    def set_party_on_tv(self, shown: bool) -> None:
        self.party_on_tv = shown
        self.send_party_to_tv()
        if shown and not self.player.casting:
            self.show_status(tr("The code shows on the TV once you cast to it"))

    def send_party_to_tv(self) -> None:
        """Show the party's QR code on the TV cast to, or take it away."""
        # "" once the party has ended (and for the phone remote: that is no party)
        address = self.party.address() if self.party.mode == "party" else ""
        shown = bool(address) and self.party_on_tv
        self.cast_screen.set_party(
            qr_image(address, PARTY_TV_QR_SIDE) if shown else None, address
        )
        # The browser page also gets the code while it is hidden, for its own QR
        # button; no code there means no party.
        png = qr_png(address, PARTY_PAGE_QR_SIDE) if address else None
        self.player.send_party_card({
            "shown": shown,
            "qr": f"data:image/png;base64,{base64.b64encode(png).decode()}" if png else "",
            "text": tr("Scan to add songs"),
            "address": address,
        })

    def set_party_host_pin(self, pin: str) -> None:
        pin = pin.strip()
        if pin and not is_host_pin(pin):
            self.show_status(tr("The host PIN needs 4 to 8 digits; host controls stay off"))
            pin = ""
        self.party.set_host_pin(pin)
        self.settings.setValue("partyHostPin", pin)
        for window, field in (
            (self.party_window, "partyHostPin"), (self.remote_window, "remotePin")
        ):
            if window is not None and getattr(window, field).text() != pin:
                getattr(window, field).setText(pin)

    def party_host_command(self, action: str, value: int) -> str:
        """A button on the host's phone: the same as MusicHive's own."""
        if action == "playpause":
            self.on_play_pause()
            return ""
        if action == "next":
            self.play_next()
            return tr("Skipped!")
        if action == "previous":
            self.play_previous()
            return ""
        if action == "volume":
            slider = self.window.volumeSlider
            slider.setValue(max(slider.minimum(), min(slider.maximum(), value)))
            return ""
        if action == "remove":
            offset = self.play_order.upcoming_offset_of(value)
            if offset < 1:  # gone already, or the playing song
                raise PartyError(tr("That song is no longer in the queue."))
            self.remove_from_upcoming([offset])
            return tr("Removed from the queue")
        raise PartyError(tr("That can't be done from here."))

    def set_party_guest_limit(self, limit: int) -> None:
        self.party.guest_limit = limit
        self.settings.setValue("partyGuestLimit", limit)

    def party_waiting_for(self, names: set[str], ids: set[str]) -> int:
        """Songs that haven't played yet, asked for under these guest names or ids
        (all those one phone used): in the queue after the playing one, or still
        coming from the Subsonic server."""
        queued = sum(1 for name in self.play_order.upcoming_guests()[1:] if name in names)
        # Songs on their way hold a place in the queue, so they are counted above,
        # except those asked for while nothing played (they had no queue to wait in).
        fetching = sum(
            1 for job in self.party_imports.values()
            if job.guest.id in ids and not job.placeholder
        )
        return queued + fetching

    def set_party_vote_skip(self, enabled: bool) -> None:
        self.party.set_vote_skip(enabled)
        self.settings.setValue("partyVoteSkip", enabled)

    def update_party_window(self) -> None:
        """Who is at the party, and the skip votes."""
        window = self.party_window
        if window is None:
            return
        names = self.party.guest_names()
        if names:
            window.partyGuests.setText(
                tr("%n guest(s): {names}", "", len(names)).format(names=", ".join(names))
            )
        else:
            window.partyGuests.setText(tr("No guests yet"))
        votes, needed = self.party.votes()
        window.partyVotes.setVisible(self.party.vote_skip and votes > 0)
        window.partyVotes.setText(
            tr("Votes to skip this song: {votes} of {needed}").format(votes=votes, needed=needed)
        )

    def party_state(self) -> PartyState:
        """What the guests' phones show: the playing song and what comes next."""
        w = self.window
        state = PartyState(
            cover=self.full_cover_data,
            playing=self.playback_state == "playing",
            volume=self.window.volumeSlider.value(),
        )
        if self.away_from_music:
            state.title = self.track_title.text()
            return state
        info = self.library_model.info(self.current_index)
        if info is None:
            return state
        state.title, state.artist = info.title, info.artist
        rows = self.play_order.upcoming_rows()
        guests = self.play_order.upcoming_guests()
        waiting = self.play_order.upcoming_placeholders()
        uids = self.play_order.upcoming_uids()  # for the host's remove buttons
        state.guest = guests[0] if guests else ""
        for row, guest, coming, uid in list(zip(rows, guests, waiting, uids))[1:]:
            if coming is not None:  # still on its way from the server
                state.upcoming.append({
                    "title": coming.title, "artist": coming.artist, "guest": guest,
                    "cover": "", "note": tr("fetching…"), "uid": uid,
                })
                continue
            song = self.library_model.info(row)
            if song is None:
                continue
            state.upcoming.append({
                "title": song.title,
                "artist": song.artist,
                "guest": guest,
                "cover": f"cover/library-{song.cover_key}" if song.cover_key else "",
                "uid": uid,
            })
        return state

    def party_songs(self) -> list[PartySong]:
        """Every song of the library, for the guests' search and Browse tab."""
        model = self.library_model
        index = self.search_index()  # all of each song's tags, as the Songs tab searches
        songs = []
        for row in range(model.rowCount()):
            info = model.info(row)
            songs.append(PartySong(
                row=row,
                title=info.title,
                artist=info.artist,
                album_artist=info.album_artist,
                album=info.album,
                genre=info.genre,
                year=info.year,
                disc=info.disc_number or 0,
                track=info.track_number or 0,
                cover=info.cover_key,
                search=index[row] if row < len(index) else "",
            ))
        return songs

    def party_queue_song(self, row: int, guest: str) -> str:
        """A guest asked for a song: it goes to the queue, or starts if nothing plays."""
        info = self.library_model.info(row)
        if info is None or not 0 <= row < len(self.tracks):
            raise PartyError(tr("That song is no longer there. Search again."))
        if not guest:  # the phone remote: the user's own song, as Add to queue does it
            self.queue_tracks([row])
            return tr("Added {title} to the queue").format(title=info.title)
        if self.station_id is not None or self.episode_id is not None:
            raise PartyError(tr("Songs can be added once music from the library plays again."))
        if self.server_song is not None:
            # The library's song waits meanwhile; the guest's song queues behind it.
            if self.play_order.current_row < 0:
                raise PartyError(tr("Songs can be added once music from the library plays again."))
            self.play_order.add_party_song(row, guest)
        elif self.current_index < 0:
            self.play_order.start_at(row, self.play_source_rows())
            self.play_index(row)
            self.play_order.set_current_guest(guest)
        else:
            self.play_order.add_party_song(row, guest)
        self.refresh_upcoming(keep_scroll=True)
        self.show_status(tr("{name} added {title}").format(name=guest, title=info.title))
        if guest != tr("Auto-DJ"):
            self.party_seeds.append(Seed(info.artist, info.title, info.genre))
        return tr("Added {title} to the queue").format(title=info.title)

    def setup_sleep_timer(self) -> None:
        w = self.window
        self.sleep_timer = SleepTimer(w)
        self.sleep_timer.volume_factor.connect(self.on_sleep_fade)
        self.sleep_timer.expired.connect(self.sleep_now)
        self.sleep_timer.remaining_changed.connect(self.show_sleep_remaining)
        self.sleep_label = QLabel()
        self.sleep_label.setContentsMargins(0, 0, 8, 0)
        w.statusBar().addPermanentWidget(self.sleep_label)
        self.sleep_label.hide()
        group = QActionGroup(w)
        group.setExclusive(True)
        for action, minutes in (
            (w.actionSleepOff, 0),
            (w.actionSleep15, 15),
            (w.actionSleep30, 30),
            (w.actionSleep45, 45),
            (w.actionSleep60, 60),
            (w.actionSleep90, 90),
            (w.actionSleep120, 120),
            (w.actionSleepEndOfTrack, -1),
        ):
            group.addAction(action)
            action.triggered.connect(lambda _checked=False, m=minutes: self.set_sleep_timer(m))

    def set_sleep_timer(self, minutes: int) -> None:
        """0: off. -1: at the end of the song, episode or (on the radio) the song heard."""
        self.sleep_at_end = minutes == -1  # first: cancelling updates the status bar
        self.update_gapless_next()  # "at the end of this song": nothing follows by itself
        self.sleep_timer.cancel()
        if minutes > 0:
            fade = self.settings.value(FADE_KEY, DEFAULT_FADE_SECONDS, type=int)
            self.sleep_timer.start(minutes, fade)
            self.show_status(tr("Sleep timer: playback pauses in {minutes} minutes").format(
                minutes=minutes,
            ))
        elif self.sleep_at_end:
            self.show_sleep_remaining(-1)
            self.show_status(tr("Sleep timer: playback pauses when this ends"))
        else:
            self.show_status(tr("Sleep timer off"))

    def show_sleep_remaining(self, minutes: int) -> None:
        label = self.sleep_label
        if minutes >= 0:
            label.setText(tr("Sleep in {minutes} min").format(minutes=minutes))
        elif self.sleep_at_end:
            label.setText(tr("Sleep at the end"))
        label.setVisible(minutes >= 0 or self.sleep_at_end)

    def on_sleep_fade(self, factor: float) -> None:
        w = self.window
        if not w.muteButton.isChecked():
            self.player.set_volume(round(w.volumeSlider.value() * factor))

    def sleep_now(self) -> None:
        """Time is up: pause, then put the volume back for next time."""
        self.sleep_at_end = False
        self.sleep_timer.cancel()
        if self.playback_state == "playing":
            self.player.pause()
        w = self.window
        if not w.muteButton.isChecked():
            self.player.set_volume(w.volumeSlider.value())
        w.actionSleepOff.setChecked(True)
        self.show_sleep_remaining(-1)
        self.show_status(tr("Sleep timer: paused. Good night!"))

    def episode_mpris_metadata(self) -> dict:
        episode = self.podcasts.store.episode(self.episode_id)
        podcast = self.podcasts.store.podcast(episode.podcast_id) if episode else None
        if episode is None or podcast is None:
            return {"mpris:trackid": ("o", NO_TRACK)}
        metadata = {
            "mpris:trackid": ("o", f"/org/musichive/episode/{episode.id}"),
            "xesam:title": ("s", episode.title),
            "xesam:artist": ("as", [podcast.author or podcast.title]),
            "xesam:album": ("s", podcast.title),
            "xesam:genre": ("as", ["Podcast"]),
        }
        duration_ms = self.duration_ms or episode.duration_ms
        if duration_ms:
            metadata["mpris:length"] = ("x", duration_ms * 1000)
        if self.mpris_art_url:
            metadata["mpris:artUrl"] = ("s", self.mpris_art_url)
        return metadata

    def play_item(self, model_index: QModelIndex) -> None:
        """Called when the user double-clicks a song in the library table."""
        row = self.library_proxy.mapToSource(model_index).row()
        if row >= 0:
            self.play_now(row)

    def play_upcoming_item(self, model_index: QModelIndex) -> None:
        """Called when the user double-clicks a song in the Upcoming list."""
        self.play_now(-1, upcoming_offset=model_index.row())

    def on_media_key(self, key: str) -> None:
        """A media key was pressed (Windows, MusicHive not in front)."""
        if key == PLAY_PAUSE:
            self.on_play_pause()
        elif key == NEXT:
            self.play_next()
        elif key == PREVIOUS:
            self.play_previous()
        elif key == STOP:
            self.player.stop()

    def on_media_keys_toggled(self, enabled: bool) -> None:
        self.settings.setValue(MEDIA_KEYS_KEY, enabled)
        if enabled:
            self.media_keys.start(int(self.window.winId()))
        else:
            self.media_keys.stop()

    def on_play_pause(self) -> None:
        """One button for both: pause while playing, resume while paused,
        otherwise start the highlighted track (or the first one shown)."""
        if self.playback_state == "playing":
            self.player.pause()
        elif self.playback_state == "paused":
            self.player.play()
        elif self.station_id is not None:
            self.play_station(self.station_id)
        elif self.episode_id is not None:
            self.play_episode(self.episode_id)  # the episode again, where it was left off
        elif self.server_song is not None:
            self.play_server_song(self.server_song)
        else:
            selected = self.window.libraryList.currentIndex()
            row = self.library_proxy.mapToSource(selected).row() if selected.isValid() else -1
            shown = self.play_source_rows()
            if row not in shown:
                row = shown[0] if shown else -1
            if row < 0:
                self.show_status(tr("Choose a library with music first"))
                return
            self.play_order.start_at(row, shown)
            self.play_index(row)

    def play_next(self) -> None:
        if self.station_id is not None:
            self.play_favourite_beside(1)
            return
        if self.server_song is not None:
            self.finish_server_song()  # back to the library
            return
        if self.episode_id is not None:
            following = self.episode_beside(newer=True)
            if following is None:
                self.show_status(tr("This is the newest episode"))
            else:
                self.play_episode(following)
            return
        if self.current_index < 0:
            shown = self.play_source_rows()
            if shown:  # nothing playing yet: start from the top of the list
                self.play_order.start_at(shown[0], shown)
                self.play_index(shown[0])
            return
        row = self.play_order.next()
        if row is None:
            self.show_status(tr("This is the last song"))
        else:
            self.play_index(row)

    def play_previous(self) -> None:
        """Restart the track if it is well underway, otherwise go back one."""
        if self.station_id is not None:
            self.play_favourite_beside(-1)
            return
        if self.server_song is not None:
            self.player.seek(0)
            return
        if self.episode_id is not None:
            earlier = self.episode_beside(newer=False)
            if self.position_ms > PREVIOUS_RESTART_THRESHOLD_MS or earlier is None:
                self.player.seek(0)
                self.discord.request_update()
            else:
                self.play_episode(earlier)
            return
        if self.current_index < 0:
            return
        if self.position_ms - self.player.sound_start_ms > PREVIOUS_RESTART_THRESHOLD_MS:
            self.player.seek(0)  # keeps the current play/pause state
            self.discord.request_update()
            return
        row = self.play_order.previous()
        if row is None:  # already at the start of the play order
            self.player.seek(0)
            self.discord.request_update()
        else:
            self.play_index(row)

    # ----- seek slider -----

    def on_slider_moved(self, value: int) -> None:
        """While dragging, only update the time label; seek on release."""
        self.window.currentTimeLabel.setText(format_time(value))

    def on_slider_released(self, slider: QSlider | None = None) -> None:
        self.player.seek((slider or self.window.progressSlider).value())
        self.discord.request_update()

    def on_slider_action(self, action: int, slider: QSlider | None = None) -> None:
        """Handle keyboard and wheel changes (arrows, PageUp/Down, Home/End).

        Slider-move actions come from clicks and drags; those are handled
        once, on release, by on_slider_released.
        """
        if action == QAbstractSlider.SliderAction.SliderMove.value:
            return
        slider = slider or self.window.progressSlider
        if not slider.isSliderDown():
            self.player.seek(slider.sliderPosition())
            self.discord.request_update()

    # ----- player -> UI -----

    def on_track_started(self, track: Path) -> None:
        self.apply_sound_presets(track)
        self.note_party_song()
        self.note_listening()
        if self.station_id is not None:
            self.show_station_info()
        elif self.episode_id is not None:
            self.show_episode_info()
        elif self.server_song is not None:
            self.show_server_song_info()
        else:
            self.update_track_info(track)
        self.duration_ms = 0  # the real length arrives from the player in a moment
        self.begin_listening()
        self.discord.request_update()
        self.update_mpris()
        self.send_cast_details()
        self.prepare_next_bars()
        self.update_gapless_next()
        if (
            self.episode_id is None
            and self.station_id is None
            and self.playback_state == "playing"  # not the paused song put back at startup
            and not self.restoring_session
        ):
            self.save_progress()  # a new song: remember it, in case the computer goes off

    def apply_sound_presets(self, track: Path | None = None) -> None:
        """Use the equaliser and visualiser presets of the playing song and its playlist.

        `track` is the song that starts; by default the current one. Episodes and
        stations use the equaliser and visualiser as the user set them.
        """
        presets = SoundPresets()
        library = self.loaded_library
        if track is None and 0 <= self.current_index < len(self.tracks):
            track = self.tracks[self.current_index]
        if library is not None and track is not None and not self.away_from_music:
            try:
                rel_path = self.relative_path(track)
                stored = library_db.load_track_settings(library.db_path, [rel_path]).get(rel_path)
            except (ValueError, sqlite3.Error):  # not in the library, or no database
                stored = None
            song = SoundPresets(*stored) if stored else None
            playlist = None
            if self.play_source is not None and self.playlist_store is not None:
                loaded = self.playlist_store.load(self.play_source)
                playlist = SoundPresets(loaded.equaliser, loaded.visualiser)
            presets = chosen_presets(song, playlist)
        old, self.active_presets = self.active_presets, presets
        # Only on a change, so that tweaks made while a song plays are kept.
        if presets.equaliser != old.equaliser:
            eq = equaliser_preset(self.settings, presets.equaliser) if presets.equaliser else None
            self.player.set_equalizer(eq or load_equaliser(self.settings))
        if presets.visualiser != old.visualiser:
            style = load_visualiser_presets(self.settings).get(presets.visualiser)
            self.set_visualiser_style(style or load_visualiser_settings(self.settings))

    def gapless_next_track(self) -> Path | None:
        """The song that follows the playing one by itself, for gapless playback; None
        when nothing simply follows (the end, stop after this song, the sleep timer,
        a crossfade, an episode, a station or a server song)."""
        if self.away_from_music or self.server_song is not None or self.sleep_at_end:
            return None
        order = self.play_order
        if order.ends_after_current():
            return None
        row = order.current_row if order.repeat == "one" else order.next_row
        if not 0 <= row < len(self.tracks) or not 0 <= self.current_index < len(self.tracks):
            return None  # (also the end of the list with Repeat all: the order is redrawn)
        sound = load_sound_settings(self.settings)
        if sound.crossfade and not (
            sound.no_crossfade_in_album and self.follows_in_album(self.current_index, row)
        ):
            return None  # a crossfade takes this song over
        return self.tracks[row]

    def update_gapless_next(self) -> None:
        """Tell the player what follows the playing song, for gapless playback."""
        self.player.set_next_track(self.gapless_next_track())

    def on_track_ending(self) -> None:
        """A crossfade is due. If nothing comes next, the track just plays to its end."""
        if self.away_from_music:
            return  # episodes play to their end and never crossfade; radio never ends
        if load_sound_settings(self.settings).no_crossfade_in_album and self.follows_in_album(
            self.current_index, self.play_order.next_row
        ):
            return  # the next track of this album: it starts when this one has ended
        if not self.play_order.ends_after_current():
            self.on_track_finished()

    def on_track_finished(self) -> None:
        if self.station_id is not None:
            # A station played directly ended its stream: tune in again.
            self.play_station(self.station_id)
            return
        if self.episode_id is not None:
            self.finish_episode()
            return
        if self.server_song is not None:
            self.finish_server_song()
            return
        if self.sleep_at_end:  # the sleep timer: the next song waits, paused
            row = self.play_order.next(ended_naturally=True)
            if row is not None:
                self.load_track_paused(row)
            self.sleep_now()
            return
        stop_here = self.play_order.take_stop_after()
        self.update_stop_after_action()
        row = self.play_order.next(ended_naturally=True)
        if row is None:
            self.show_status(tr("Reached the end of the library"))
        elif stop_here:
            # "End playback after song": the next track waits, paused.
            self.load_track_paused(row)
        else:
            self.play_index(row)

    def on_state_changed(self, state: str) -> None:
        self.playback_state = state
        self.party.changed()
        w = self.window
        if state == "paused":
            self.save_episode_position()
        if not self.restoring_session:
            self.save_progress()  # started, paused or stopped: remember where

        # Settle what was playing, then start or stop the listening clock.
        self.check_listening()
        self.listening.set_playing(state == "playing")
        if state == "playing":
            self.now_playing_timer.start(NOW_PLAYING_DELAY_MS)
        else:
            self.now_playing_timer.stop()

        # The single transport button shows what clicking it will do.
        if state == "playing":
            w.playButton.setIcon(self.icon_pause)
            w.playButton.setToolTip(tr("Pause"))
            self.show_status(tr("Playing {text}").format(text=self.track_title.text()))
        else:
            w.playButton.setIcon(self.icon_play)
            w.playButton.setToolTip(tr("Play"))
            if state == "paused" and not self.restoring_session:
                self.show_status(tr("Paused"))
            else:  # stopped
                self.position_ms = 0
                w.progressSlider.setValue(0)
                w.currentTimeLabel.setText(format_time(0))
        self.mini_player.show_playing(w.playButton.icon(), w.playButton.toolTip())

        # Discord only shows a track once playback has really started.
        if state == "playing":
            self.discord_active = True
        elif state == "stopped":
            self.discord_active = False
        self.discord.request_update()

        # Discord only shows a track once playback has really started.
        if state == "playing":
            self.discord_active = True
        elif state == "stopped":
            self.discord_active = False
        self.discord.hold_position(state == "paused")
        self.discord.request_update()
        self.update_mpris()

    def on_position_changed(self, position_ms: int) -> None:
        self.position_ms = position_ms
        if self.episode_id is not None and (
            time.monotonic() - self._episode_saved_at >= EPISODE_SAVE_SECONDS
        ):
            self.save_episode_position()
        if (
            self.playback_state == "playing"
            and time.monotonic() - self._session_saved_at >= SESSION_SAVE_SECONDS
        ):
            self.save_progress()
        self.mpris.set_position(position_ms)
        self.lyrics_view.set_position(position_ms)
        self.cast_screen.lyrics.set_position(position_ms)
        slider = self.window.progressSlider
        if slider.isSliderDown():  # the user is dragging; don't fight them
            return
        slider.setValue(position_ms)
        self.window.currentTimeLabel.setText(format_time(position_ms))

    def on_duration_changed(self, duration_ms: int) -> None:
        self.duration_ms = duration_ms
        self.listening.set_duration(duration_ms)
        if self.listen_entry is not None:
            self.listen_entry["duration"] = duration_ms // 1000
        self.window.progressSlider.setRange(0, duration_ms)
        self.window.durationLabel.setText(format_time(duration_ms))
        self.discord.request_update()
        self.update_mpris()

    def on_player_error(self, message: str) -> None:
        self.show_nothing_playing()
        self.show_status(message)


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyle(AssetIconStyle())
    # Qt draws nothing with this system's Noto Color Emoji, so use a font it can draw.
    QFontDatabase.addApplicationFont(str(EMOJI_FONT_FILE))
    # The Windows build brings Inter along; on Linux it comes with the system.
    for font_file in (Path(__file__).parent / "bundled_fonts").glob("*.ttf"):
        QFontDatabase.addApplicationFont(str(font_file))
    QFontDatabase.setApplicationEmojiFontFamilies(EMOJI_FONTS)
    for font_file in CJK_FONT_FILES:
        QFontDatabase.addApplicationFont(str(font_file))
    QFont.insertSubstitutions("Inter", [CJK_FONT])  # what Inter lacks comes from it
    app.setApplicationName("MusicHive")
    app.setDesktopFileName("musichive")  # must match musichive.desktop
    if WINDOWS:
        # Without its own id the taskbar groups MusicHive under Python, with Python's icon.
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MusicHive.MusicHive")
        app.setWindowIcon(QIcon(str(APP_ICON_FILE)))
    # The language, and dark or light mode and the highlight colour, before any
    # window is loaded.
    i18n.setup(QSettings("MusicHive", "MusicHive"))
    theme.setup(QSettings("MusicHive", "MusicHive"), UI_DIR)
    music_hive = MusicHive()
    # Menus and dialogs only see the application palette, so give them the
    # selection colours from player.ui instead of the system accent colour,
    # and in light mode all of its colours instead of the system's.
    window_palette = music_hive.window.palette()
    palette = app.palette()
    roles = [
        QPalette.ColorRole.Highlight,
        QPalette.ColorRole.HighlightedText,
        QPalette.ColorRole.Accent,
    ]
    if theme.active_mode() == "light":
        roles += [
            QPalette.ColorRole.Window,
            QPalette.ColorRole.WindowText,
            QPalette.ColorRole.Base,
            QPalette.ColorRole.AlternateBase,
            QPalette.ColorRole.Text,
            QPalette.ColorRole.Button,
            QPalette.ColorRole.ButtonText,
            QPalette.ColorRole.BrightText,
            QPalette.ColorRole.PlaceholderText,
            QPalette.ColorRole.Light,
            QPalette.ColorRole.Midlight,
            QPalette.ColorRole.Mid,
            QPalette.ColorRole.Dark,
        ]
    for role in roles:
        for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive, QPalette.ColorGroup.Disabled):
            palette.setColor(group, role, window_palette.color(group, role))
    app.setPalette(palette)
    app.aboutToQuit.connect(music_hive.shutdown)
    # Logging out or shutting down: save first. The desktop asks through the session
    # manager; the system may also just send SIGTERM (or SIGHUP), which would end the
    # app without saving, so those quit it the normal way instead.
    # The session is ending: save now, before the app may be stopped.
    app.commitDataRequest.connect(lambda _manager: music_hive.save_progress(background=False))
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda _number, _frame: QTimer.singleShot(0, app.quit))
    # Python only notices a signal when it runs, so let it run now and then.
    signal_wake = QTimer()
    signal_wake.timeout.connect(lambda: None)
    signal_wake.start(500)
    music_hive.show()
    QTimer.singleShot(0, faulthandler.cancel_dump_traceback_later)  # started fine
    exit_code = app.exec()
    # Delete the windows while the QApplication still exists. Otherwise Python
    # may free them after it on exit, which crashes (SIGSEGV).
    # Only windows without a parent: deleting one also deletes the windows it owns.
    for window in QApplication.topLevelWidgets():
        if shiboken6.isValid(window) and window.parent() is None:
            shiboken6.delete(window)
    if music_hive.restart_requested:
        # Start again in this process. Nothing after this runs, so save first.
        music_hive.settings.sync()
        sys.stdout.flush()
        sys.stderr.flush()
        # A built program is its own executable; otherwise Python runs this file.
        arguments = sys.argv[1:] if getattr(sys, "frozen", False) else sys.argv
        if music_hive.restart_into is not None:
            # An updated AppImage: its own runtime and AppRun set it up anew. Not exec,
            # so that this one ends and the old AppImage's mount goes with it.
            subprocess.Popen([str(music_hive.restart_into)], close_fds=True, start_new_session=True)
        elif WINDOWS:
            # Windows has no real exec: it would start the new copy before this one has quit.
            # The reset tells a built program it is a new start, not a helper of this one.
            environment = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
            subprocess.Popen([sys.executable, *arguments], close_fds=True, env=environment)
        else:
            os.execv(sys.executable, [sys.executable, *arguments])
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
