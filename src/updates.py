"""Telling the user when a newer MusicHive has been released.

The releases are on GitHub: pushing a version tag makes one (see
.github/workflows/build.yml), with every package and the changelog as its text.
GitHub's API says which release is the newest; drafts and pre-releases are left
out. The check only reads that answer and downloads nothing, so it does not
count as a download of any package.

The check runs once a day at most, a while after the start, unless it is turned
off in Settings > Online; Help > Check for Updates asks at once. A version the
user chose to skip is not offered again by the daily check, only when asked.

Two kinds of install can update themselves; the download is always checked
against the release's SHA256SUMS first:
- The Windows installer's: it downloads the new installer, runs it silently and
  quits; the installer starts the new version when it is done (the relaunch
  parameter in packaging/windows/musichive.iss).
- The AppImage: the new AppImage takes the place of the old file, under the
  same name, so that shortcuts and menu entries keep working; then MusicHive
  starts again from it. The running copy is unaffected, as it keeps the old
  file open.
Every other kind only gets the release page: the portable zip has nothing to
run, and the Linux packages belong to the system's package manager.
"""

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, Signal

from src.i18n import tr
from src.version import VERSION

REPOSITORY = "music-hive-dev/MusicHive"
LATEST_RELEASE_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{REPOSITORY}/releases/"
DOWNLOAD_URL_PREFIX = f"https://github.com/{REPOSITORY}/releases/download/"
USER_AGENT = f"MusicHive/{VERSION} ( https://github.com/{REPOSITORY} )"
REQUEST_TIMEOUT = 15  # seconds

CHECK_KEY = "checkForUpdates"  # bool, the daily check is on
LAST_CHECK_KEY = "updateLastCheck"  # float, time.time() of the last answer
SKIPPED_KEY = "updateSkippedVersion"  # str, the version the user does not want
CHECK_INTERVAL_SECONDS = 24 * 60 * 60
STARTUP_DELAY_MS = 20_000  # the start is busy enough without it

INSTALLER_NAME = "MusicHive-{version}-windows-x64-setup.exe"  # as build.sh names it
APPIMAGE_NAME = "MusicHive-{version}-x86_64.AppImage"  # as build-appimage.sh names it
CHECKSUMS_NAME = "SHA256SUMS"
DOWNLOAD_DIR = Path(tempfile.gettempdir()) / "MusicHive-update"
DOWNLOAD_TIMEOUT = 30  # seconds without any data before giving up
CHUNK_BYTES = 256 * 1024

_VERSION = re.compile(r"v?(\d+(?:\.\d+)*)")


class UpdateError(Exception):
    pass


@dataclass(frozen=True)
class Release:
    version: str  # without a leading "v", such as "1.12.1"
    notes: str  # Markdown
    page_url: str
    assets: dict[str, str] = field(default_factory=dict)  # file name -> download URL


def version_key(text: str) -> tuple[int, ...]:
    """(1, 12, 1) for "1.12.1" or "v1.12.1"; () for something that is no version."""
    match = _VERSION.fullmatch(text.strip())
    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def is_newer(version: str, than: str = VERSION) -> bool:
    """Whether `version` comes after `than`; 1.12 and 1.12.0 are the same."""
    new, old = version_key(version), version_key(than)
    if not new or not old:
        return False
    length = max(len(new), len(old))
    return new + (0,) * (length - len(new)) > old + (0,) * (length - len(old))


def fetch_latest() -> Release:
    """The newest release on GitHub. Raises UpdateError. Runs on a background thread."""
    request = urllib.request.Request(
        LATEST_RELEASE_URL,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            data = json.loads(response.read())
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise UpdateError(tr("No release has been published yet")) from error
        if error.code in (403, 429):
            raise UpdateError(tr("GitHub is busy; try again later")) from error
        raise UpdateError(f"HTTP {error.code} {error.reason}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise UpdateError(tr("Cannot reach GitHub: {error}").format(error=error)) from error
    except ValueError as error:
        raise UpdateError(tr("GitHub sent something unexpected")) from error
    try:
        tag = str(data["tag_name"])
        version = _VERSION.fullmatch(tag.strip()).group(1)
    except (KeyError, TypeError, AttributeError) as error:
        raise UpdateError(tr("GitHub sent something unexpected")) from error
    page_url = str(data.get("html_url") or "")
    if not page_url.startswith(RELEASES_PAGE_URL):  # only ever send the user to our own page
        page_url = RELEASES_PAGE_URL + "latest"
    assets = {}
    for asset in data.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        # The browser address counts as a download on GitHub, like a click on the page.
        if name and url.startswith(DOWNLOAD_URL_PREFIX):
            assets[name] = url
    return Release(version, str(data.get("body") or ""), page_url, assets)


class UpdateChecker(QObject):
    """Asks GitHub for the newest release, never waiting for the answer.

    Each signal carries `manual`: True when the user asked (Help > Check for
    Updates), so that "nothing new" and errors are only shown then.
    """

    found = Signal(object, bool)  # Release newer than this version, manual
    up_to_date = Signal(bool)  # manual
    failed = Signal(str, bool)  # what went wrong, manual

    # From the background thread; Qt hands them to this object's own thread.
    _answered = Signal(object, bool)  # Release, manual
    _went_wrong = Signal(str, bool)

    def __init__(self, settings: QSettings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._busy = False
        self._answered.connect(self._on_answered)
        self._went_wrong.connect(self._on_went_wrong)

    @property
    def enabled(self) -> bool:
        return self._settings.value(CHECK_KEY, True, type=bool)

    def set_enabled(self, enabled: bool) -> None:
        self._settings.setValue(CHECK_KEY, enabled)

    def check_if_due(self) -> None:
        """The daily check: asks only when it is on and a day has passed."""
        if not self.enabled:
            return
        last = self._settings.value(LAST_CHECK_KEY, 0.0, type=float)
        if 0 <= time.time() - last < CHECK_INTERVAL_SECONDS:
            return
        self.check(manual=False)

    def check(self, manual: bool = True) -> None:
        if self._busy:
            return
        self._busy = True
        threading.Thread(target=self._run, args=(manual,), name="update check", daemon=True).start()

    def skip(self, version: str) -> None:
        """Do not offer `version` again in the daily check."""
        self._settings.setValue(SKIPPED_KEY, version)

    def _run(self, manual: bool) -> None:
        try:
            release = fetch_latest()
        except UpdateError as error:
            self._went_wrong.emit(str(error), manual)
        except Exception as error:  # never let a thread die silently
            self._went_wrong.emit(repr(error), manual)
        else:
            self._answered.emit(release, manual)

    def _on_answered(self, release: Release, manual: bool) -> None:
        self._busy = False
        self._settings.setValue(LAST_CHECK_KEY, time.time())
        if not is_newer(release.version):
            self.up_to_date.emit(manual)
        elif not manual and release.version == self._settings.value(SKIPPED_KEY, "", type=str):
            pass  # the user said no to this one
        else:
            self.found.emit(release, manual)

    def _on_went_wrong(self, message: str, manual: bool) -> None:
        self._busy = False
        self.failed.emit(message, manual)


# ----- updating itself -----


INSTALLER = "installer"
APPIMAGE = "appimage"


@dataclass(frozen=True)
class SelfUpdate:
    """How this copy of MusicHive can update itself to a release."""

    kind: str  # INSTALLER or APPIMAGE
    asset: str  # the file's name in the release
    target: Path  # where the checked download goes
    app_dir: Path | None = None  # INSTALLER: the folder MusicHive is installed in


def installer_app_dir() -> Path | None:
    """The folder MusicHive was installed in by the Windows installer, or None.

    The portable zip has the same MusicHive.exe but no uninstaller beside it.
    """
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return None
    folder = Path(sys.executable).resolve().parent
    return folder if any(folder.glob("unins*.exe")) else None


def running_appimage() -> Path | None:
    """The AppImage file this MusicHive runs from, or None.

    The AppImage's runtime names it in APPIMAGE, and APPDIR is where it is
    mounted; this file must be inside that, or another program started from
    the AppImage left them behind.
    """
    if not sys.platform.startswith("linux"):
        return None
    appimage, appdir = os.environ.get("APPIMAGE"), os.environ.get("APPDIR")
    if not appimage or not appdir:
        return None
    try:
        inside = Path(__file__).resolve().is_relative_to(Path(appdir).resolve())
    except OSError:
        return None
    path = Path(appimage)
    return path if inside and path.is_file() else None


def self_update(release: Release) -> SelfUpdate | None:
    """How to install `release` here, or None when only the release page helps."""
    app_dir = installer_app_dir()
    if app_dir is not None:
        name = INSTALLER_NAME.format(version=release.version)
        if name in release.assets:
            return SelfUpdate(INSTALLER, name, DOWNLOAD_DIR / name, app_dir)
        return None
    appimage = running_appimage()
    if appimage is not None:
        name = APPIMAGE_NAME.format(version=release.version)
        if name in release.assets:
            return SelfUpdate(APPIMAGE, name, appimage)
    return None


def remove_old_downloads() -> None:
    """The installer of an earlier update, which is no longer needed once it ran."""
    if DOWNLOAD_DIR.is_dir():
        shutil.rmtree(DOWNLOAD_DIR, ignore_errors=True)


def run_installer(installer: Path, app_dir: Path) -> None:
    """Start the installer, silently, in the same place and for the same users.

    The caller quits right after: the installer would otherwise close MusicHive
    itself, since its files are in use. os.startfile, not subprocess, so that
    Windows can ask for administrator rights when the installer needs them.
    """
    local = os.environ.get("LOCALAPPDATA", "")
    # Installed only for this user (in AppData\Local\Programs) or for everyone.
    for_whom = "/CURRENTUSER" if local and app_dir.is_relative_to(Path(local).resolve()) else "/ALLUSERS"
    arguments = f"/SILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS {for_whom} /relaunch=yes"
    os.startfile(str(installer), "open", arguments)  # type: ignore[attr-defined]  # Windows only


def _read_checksums(url: str) -> dict[str, str]:
    """{file name: SHA-256 in lower case} from a SHA256SUMS file."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
        text = response.read().decode("utf-8", errors="replace")
    checksums = {}
    for line in text.splitlines():
        # "<hash>  <name>", or "<hash> *<name>" for files read as binary.
        match = re.fullmatch(r"([0-9a-fA-F]{64}) [ *](.+)", line.strip())
        if match:
            checksums[match.group(2)] = match.group(1).lower()
    return checksums


class UpdateDownload(QObject):
    """Downloads the file of a SelfUpdate on a background thread and checks it.

    The download is written beside the target and only takes its place once its
    checksum matches the one in the release's SHA256SUMS; without that file, or
    with another checksum, it is deleted and `failed` says why.
    """

    progress = Signal(int, int)  # bytes so far, all bytes (0 while unknown)
    finished = Signal(object)  # the SelfUpdate, its target now in place
    failed = Signal(str)  # what went wrong

    def __init__(self, release: Release, update: SelfUpdate, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._release = release
        self._update = update
        self._cancel = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, name="update download", daemon=True).start()

    def cancel(self) -> None:
        self._cancel.set()

    def _run(self) -> None:
        try:
            done = self._download()
        except UpdateError as error:
            if not self._cancel.is_set():
                self.failed.emit(str(error))
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if not self._cancel.is_set():
                self.failed.emit(tr("Cannot download the update: {error}").format(error=error))
        except Exception as error:  # never let a thread die silently
            if not self._cancel.is_set():
                self.failed.emit(repr(error))
        else:
            if done and not self._cancel.is_set():
                self.finished.emit(self._update)

    def _download(self) -> bool:
        """True once the checked file is in place; False when cancelled."""
        update = self._update
        checksums_url = self._release.assets.get(CHECKSUMS_NAME)
        if checksums_url is None:
            raise UpdateError(tr("This release has no checksums to check the download against"))
        expected = _read_checksums(checksums_url).get(update.asset)
        if expected is None:
            raise UpdateError(tr("The release's checksums leave out {name}").format(name=update.asset))

        if update.kind == INSTALLER:
            remove_old_downloads()
            DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
        part = update.target.with_name("." + update.target.name + ".part")
        try:
            out = part.open("wb")
        except PermissionError as error:
            raise UpdateError(tr(
                "MusicHive may not write in {folder}; download the new version from the release page"
            ).format(folder=update.target.parent)) from error
        try:
            digest = hashlib.sha256()
            request = urllib.request.Request(
                self._release.assets[update.asset], headers={"User-Agent": USER_AGENT}
            )
            with out, urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
                total = int(response.headers.get("Content-Length") or 0)
                done = 0
                self.progress.emit(0, total)
                while chunk := response.read(CHUNK_BYTES):
                    if self._cancel.is_set():
                        break
                    out.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    self.progress.emit(done, total)
            if self._cancel.is_set():
                return False
            if total and done != total:
                raise UpdateError(tr("The download stopped before the end; try again"))
            if digest.hexdigest() != expected:
                raise UpdateError(tr("The download is not the file that was released, so it was deleted"))
            if update.kind == APPIMAGE:
                # As runnable as the old one; at least by everyone who could read it.
                mode = update.target.stat().st_mode & 0o777
                part.chmod(mode | (mode & 0o444) >> 2)
            part.replace(update.target)
            return True
        finally:
            part.unlink(missing_ok=True)  # anything still here was not used
