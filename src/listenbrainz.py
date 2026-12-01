"""Sending what is listened to ListenBrainz (listenbrainz.org), the free and open
alternative to Last.fm scrobbling.

It needs a user token (listenbrainz.org/settings), kept in the secrets file as
"listenbrainz_token". The same plays as for Last.fm are sent (half the song or
four minutes, played from the library, a Subsonic server or the radio), plus the
plays of an imported portable player log. Plays that cannot be sent wait in a
queue in the data folder and are sent later.
"""

import json
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSettings, QThreadPool, QTimer, Signal

from src.i18n import tr
from src.net_errors import connection_problem
from src.version import VERSION
from src.web_api import USER_AGENT

API_URL = "https://api.listenbrainz.org/1"
REQUEST_TIMEOUT = 20  # seconds
BATCH = 100  # listens per request; ListenBrainz takes up to 1000
RETRY_SECONDS = 300  # when to try again after a failed send
SENDING_KEY = "listenbrainz/sending"

# The token's state.
NO_TOKEN, CHECKING, VALID, REFUSED, UNCHECKED = "none", "checking", "valid", "refused", "unchecked"


class ListenBrainzError(Exception):
    """`status` is the HTTP status (0: no connection); the message can be shown."""

    def __init__(self, status: int, message: str, wait: int = 0) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.wait = wait  # seconds ListenBrainz asked to wait before the next request


def _request(token: str, path: str, body: dict | None = None) -> dict:
    """GET (no body) or POST (a JSON body) to the API. Raises ListenBrainzError."""
    headers = {"Authorization": f"Token {token}", "User-Agent": USER_AGENT}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(f"{API_URL}/{path}", data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            answer = json.loads(response.read() or b"{}")
            return answer if isinstance(answer, dict) else {}
    except urllib.error.HTTPError as error:
        try:
            detail = str(json.loads(error.read() or b"{}").get("error") or "")
        except ValueError:
            detail = ""
        wait = 0
        if error.code == 429 and error.headers:
            reset = (error.headers.get("X-RateLimit-Reset-In") or "").strip()
            wait = int(reset) if reset.isdigit() else 10
        if error.code == 401:
            message = tr("ListenBrainz did not accept the token; check it in the secrets file")
        elif error.code == 429:
            message = tr("ListenBrainz asks to slow down")
        else:
            message = tr("ListenBrainz answered {code}: {detail}").format(
                code=error.code, detail=detail or error.reason,
            )
        raise ListenBrainzError(error.code, message, wait) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise ListenBrainzError(0, tr("Cannot reach ListenBrainz: {problem}.").format(
            problem=connection_problem(error),
        )) from error
    except ValueError as error:
        raise ListenBrainzError(0, tr("ListenBrainz sent something unexpected")) from error


def _metadata(entry: dict) -> dict:
    """ListenBrainz's track_metadata for a play as the Last.fm queue keeps it:
    {"artist", "title", "album", "duration" (seconds)}."""
    info: dict = {
        "media_player": "MusicHive",
        "submission_client": "MusicHive",
        "submission_client_version": VERSION,
    }
    duration = int(entry.get("duration") or 0)
    if duration > 0:
        info["duration_ms"] = duration * 1000
    metadata = {
        "artist_name": str(entry.get("artist") or ""),
        "track_name": str(entry.get("title") or ""),
        "additional_info": info,
    }
    if entry.get("album"):
        metadata["release_name"] = str(entry["album"])
    return metadata


def validate_token(token: str) -> str:
    """The user name the token belongs to; "" if ListenBrainz does not know it.
    Raises ListenBrainzError when it cannot be asked."""
    answer = _request(token, "validate-token")
    return str(answer.get("user_name") or "") if answer.get("valid") else ""


def submit(token: str, entries: list[dict], kind: str) -> None:
    """Send plays: kind "single" (one), "import" (several) or "playing_now" (one,
    without a time). Raises ListenBrainzError."""
    payload = []
    for entry in entries:
        listen = {"track_metadata": _metadata(entry)}
        if kind != "playing_now":
            listen["listened_at"] = int(entry.get("timestamp") or 0) or int(time.time())
        payload.append(listen)
    _request(token, "submit-listens", {"listen_type": kind, "payload": payload})


class _Signals(QObject):
    done = Signal(str, object)  # what was asked, the result
    failed = Signal(str, object)  # what was asked, the ListenBrainzError


class _Task(QRunnable):
    def __init__(self, tag: str, function: Callable, signals: _Signals) -> None:
        super().__init__()
        self._tag = tag
        self._function = function
        self._signals = signals

    def run(self) -> None:
        try:
            self._signals.done.emit(self._tag, self._function())
        except ListenBrainzError as error:
            self._signals.failed.emit(self._tag, error)
        except Exception as error:  # never let a thread die silently
            self._signals.failed.emit(self._tag, ListenBrainzError(0, str(error)))


class ListenBrainzClient(QObject):
    """Sends plays to ListenBrainz in the background, keeping those it cannot send."""

    state_changed = Signal()  # the token's state, or the number of waiting plays, changed
    status_message = Signal(str)  # something worth telling the user

    def __init__(self, token: str, settings: QSettings, queue_path: Path,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._token = token.strip()
        self._settings = settings
        self._queue_path = queue_path
        self.user_name = ""
        self.token_state = CHECKING if self._token else NO_TOKEN
        self._queue: list[dict] = self._load_queue()
        self._sending = 0  # how many plays are being sent; 0 when none
        self._told_refused = False

        self._signals = _Signals(self)
        self._signals.done.connect(self._on_done)
        self._signals.failed.connect(self._on_failed)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)  # one request after the other, in order
        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self.flush)

        if self._token:
            self._run("validate", lambda: validate_token(self._token))

    # ----- state -----

    @property
    def has_token(self) -> bool:
        return bool(self._token)

    @property
    def enabled(self) -> bool:
        """Whether plays are to be sent (the user's choice; a token is needed too)."""
        return self._settings.value(SENDING_KEY, True, type=bool)

    def set_enabled(self, enabled: bool) -> None:
        self._settings.setValue(SENDING_KEY, enabled)
        self.state_changed.emit()
        if enabled:
            self.flush()

    @property
    def usable(self) -> bool:
        return self.enabled and bool(self._token) and self.token_state != REFUSED

    @property
    def pending_count(self) -> int:
        return len(self._queue)

    def describe(self) -> str:
        """The state in a few words, for Settings."""
        if not self._token:
            return tr('No token yet: add one after "listenbrainz_token" in the secrets file (see Online Services).')
        if self.token_state == REFUSED:
            return tr("ListenBrainz did not accept the token; check it in the secrets file.")
        if self.token_state == CHECKING:
            text = tr("Checking the token…")
        elif self.token_state == VALID:
            text = tr("Connected as {name}.").format(name=self.user_name)
        else:
            text = tr("The token could not be checked yet (no connection).")
        if self._queue:
            text += " " + tr("%n play(s) waiting to be sent.", "", len(self._queue))
        return text

    # ----- sending -----

    def now_playing(self, entry: dict) -> None:
        """Tell ListenBrainz what is playing now. Nothing is kept if that fails."""
        if self.usable and entry.get("artist") and entry.get("title"):
            self._run("playing_now", lambda e=dict(entry): submit(self._token, [e], "playing_now"))

    def enqueue(self, entry: dict) -> None:
        """A play to send: {"artist", "title", "album", "duration", "timestamp"}."""
        if not self.usable or not entry.get("artist") or not entry.get("title"):
            return
        self._queue.append(dict(entry))
        self._save_queue()
        self.state_changed.emit()
        self.flush()

    def enqueue_many(self, entries: list[dict]) -> None:
        """Plays of an imported player log. Plays without a time (the player did not
        know it) are left out: ListenBrainz needs to know when a play was."""
        if not self.usable:
            return
        self._queue.extend(
            dict(e) for e in entries if e.get("artist") and e.get("title") and int(e.get("timestamp") or 0) > 0
        )
        self._save_queue()
        self.state_changed.emit()
        self.flush()

    def flush(self) -> None:
        """Send the waiting plays, a batch at a time."""
        if self._sending or not self._queue or not self.usable or self.token_state == CHECKING:
            return
        batch = self._queue[:BATCH]
        self._sending = len(batch)
        kind = "single" if len(batch) == 1 else "import"
        self._run("submit", lambda: submit(self._token, batch, kind))

    def _run(self, tag: str, function: Callable) -> None:
        self._pool.start(_Task(tag, function, self._signals))

    def _on_done(self, tag: str, result) -> None:
        if tag == "validate":
            self.user_name = str(result or "")
            self.token_state = VALID if self.user_name else REFUSED
            if self.token_state == REFUSED:
                self._tell_refused()
            self.state_changed.emit()
            self.flush()
        elif tag == "submit":
            del self._queue[: self._sending]
            self._sending = 0
            self._save_queue()
            self.state_changed.emit()
            if self._queue:
                QTimer.singleShot(1000, self.flush)  # the rest, kindly paced

    def _on_failed(self, tag: str, error: ListenBrainzError) -> None:
        print(f"MusicHive: ListenBrainz {tag} failed ({error.status}): {error.message}", file=sys.stderr)
        if error.status == 401:
            self.token_state = REFUSED
            self._tell_refused()
        if tag == "validate":
            if error.status != 401:
                self.token_state = UNCHECKED  # offline: send anyway, ListenBrainz will say
                self.flush()
            self.state_changed.emit()
            return
        if tag != "submit":
            return  # "playing now" is not worth retrying
        sent, self._sending = self._sending, 0
        if error.status == 400:
            # The batch itself is bad (ListenBrainz refused what is in it): drop it, so
            # it cannot hold back the plays after it.
            del self._queue[:sent]
            self._save_queue()
            self.status_message.emit(tr("ListenBrainz refused some plays: {message}").format(
                message=error.message,
            ))
            self.flush()
        elif error.status != 401:
            wait = error.wait if error.status == 429 else RETRY_SECONDS
            if error.status != 429:
                self.status_message.emit(
                    tr("{message} %n play(s) will be sent to ListenBrainz later.", "", len(self._queue)).format(
                        message=error.message,
                    )
                )
            self._retry_timer.start(max(wait, 1) * 1000)
        self.state_changed.emit()

    def _tell_refused(self) -> None:
        if not self._told_refused:
            self._told_refused = True
            self.status_message.emit(
                tr("ListenBrainz did not accept the token; check it in the secrets file.")
            )

    # ----- saving -----

    def _load_queue(self) -> list[dict]:
        try:
            data = json.loads(self._queue_path.read_text(encoding="utf-8"))
            return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _save_queue(self) -> None:
        try:
            self._queue_path.parent.mkdir(parents=True, exist_ok=True)
            self._queue_path.write_text(json.dumps(self._queue), encoding="utf-8")
        except OSError as error:
            print(f"MusicHive: cannot save the ListenBrainz queue: {error}", file=sys.stderr)

    def shutdown(self) -> None:
        self._retry_timer.stop()
        self._save_queue()
        self._pool.waitForDone(3000)
