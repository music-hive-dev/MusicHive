"""Sending what is listened to ListenBrainz (listenbrainz.org), the free and open
alternative to Last.fm scrobbling.

It needs a user token (listenbrainz.org/settings), kept in the secrets file as
"listenbrainz_token". The same plays as for Last.fm are sent (half the song or
four minutes, played from the library, a Subsonic server or the radio), plus the
plays of an imported portable player log. Plays that cannot be sent wait in a
queue in the data folder and are sent later.
"""

import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSettings, QThreadPool, QTimer, Signal

from src.i18n import tr
from src.net_errors import connection_problem
from src.version import VERSION
from src.web_api import USER_AGENT

API_URL = "https://api.listenbrainz.org/1"
REQUEST_TIMEOUT = 20  # seconds
BATCH = 100  # listens per request; ListenBrainz takes up to 1000
LISTENS_PAGE = 1000  # listens per page when reading them back, the most it gives
RATE_LIMIT_TRIES = 5  # when reading listens back, waits for the rate limit before giving up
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
            raw = response.read()
            if "html" in (response.headers.get("Content-Type") or "").lower():
                # An HTML page instead of an answer: ListenBrainz's gateway asks
                # for a browser check (JavaScript), which an app cannot pass.
                raise ListenBrainzError(0, tr(
                    "ListenBrainz is showing a browser check instead of answering; try again later"
                ))
            answer = json.loads(raw or b"{}")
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


# The MusicBrainz IDs a play may carry (as the song's tags name them), and what
# ListenBrainz calls them. With them it knows exactly which recording was played.
MBID_FIELDS = {
    "musicbrainztrackid": "recording_mbid",
    "musicbrainzreleasetrackid": "track_mbid",
    "musicbrainzalbumid": "release_mbid",
    "musicbrainzreleasegroupid": "release_group_mbid",
    "musicbrainzartistid": "artist_mbids",
}
_MBID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _mbids(text: str) -> list[str]:
    """The well-formed IDs in a tag value ("id; id"): ListenBrainz refuses a
    whole batch over one bad ID."""
    return [part for part in (p.strip().lower() for p in str(text).split(";")) if _MBID.match(part)]


def _metadata(entry: dict) -> dict:
    """ListenBrainz's track_metadata for a play as the Last.fm queue keeps it:
    {"artist", "title", "album", "duration" (seconds), "mbids" ({tag: ID})}."""
    info: dict = {
        "media_player": "MusicHive",
        "submission_client": "MusicHive",
        "submission_client_version": VERSION,
    }
    duration = int(entry.get("duration") or 0)
    if duration > 0:
        info["duration_ms"] = duration * 1000
    for tag, name in MBID_FIELDS.items():
        ids = _mbids((entry.get("mbids") or {}).get(tag, ""))
        if ids:
            info[name] = ids if name == "artist_mbids" else ids[0]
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


def delete_listen(token: str, listened_at: int, recording_msid: str) -> None:
    """Remove one listen from the user's history. ListenBrainz does it later (about
    once an hour); it cannot be undone. Raises ListenBrainzError."""
    _request(token, "delete-listen", {"listened_at": int(listened_at), "recording_msid": recording_msid})


@dataclass(frozen=True)
class ListenCount:
    """How often one song was listened to, as ListenBrainz knows it."""

    artist: str
    title: str
    recording_ids: tuple[str, ...]  # the MusicBrainz recording(s) it was matched to
    count: int


def iter_listens(token: str, user: str, progress: Callable[[int, int], None]):
    """Every listen in the user's history, newest first, as ListenBrainz gives them
    (dicts with "listened_at" and "track_metadata"). Raises ListenBrainzError."""
    total = int((_request(token, f"user/{user}/listen-count").get("payload") or {}).get("count") or 0)
    pages = max(1, -(-total // LISTENS_PAGE))
    seen: set[tuple] = set()
    max_ts = None
    page = 0
    while True:
        params = {"count": str(LISTENS_PAGE)}
        if max_ts is not None:
            # Up to and including the oldest listen so far: others from the same
            # second are not lost; the ones already given are recognised.
            params["max_ts"] = str(max_ts + 1)
        answer = with_rate_limit(
            lambda: _request(token, f"user/{user}/listens?" + urllib.parse.urlencode(params))
        )
        listens = (answer.get("payload") or {}).get("listens") or []
        new = 0
        for listen in listens:
            metadata = listen.get("track_metadata") or {}
            identity = (listen.get("listened_at"), listen.get("recording_msid") or metadata.get("track_name"))
            if identity in seen:
                continue
            seen.add(identity)
            new += 1
            yield listen
        page += 1
        progress(min(page, pages), pages)
        if not new:
            break
        max_ts = min(int(listen.get("listened_at") or 0) for listen in listens)


def recording_ids(metadata: dict) -> tuple[str, ...]:
    """The MusicBrainz recording(s) a listen names or was matched to."""
    info = metadata.get("additional_info") or {}
    mapping = metadata.get("mbid_mapping") or {}
    return tuple(dict.fromkeys(
        str(i).lower() for i in (info.get("recording_mbid"), mapping.get("recording_mbid")) if i
    ))


def fetch_listen_counts(
    token: str, user: str, progress: Callable[[int, int], None]
) -> list[ListenCount]:
    """Every song the user listened to, with how often: all their listens are read
    and counted (ListenBrainz's own statistics are only worked out once a day).
    Raises ListenBrainzError."""
    counts: dict[tuple, int] = {}
    for listen in iter_listens(token, user, progress):
        metadata = listen.get("track_metadata") or {}
        key = (
            str(metadata.get("artist_name") or ""),
            str(metadata.get("track_name") or ""),
            recording_ids(metadata),
        )
        counts[key] = counts.get(key, 0) + 1
    return [ListenCount(artist, title, ids, count) for (artist, title, ids), count in counts.items()]


def with_rate_limit(call: Callable[[], dict | None]) -> dict | None:
    """Make a request, waiting as long as ListenBrainz asks when it says to slow down,
    and trying again a few times when the answer does not come or is garbled."""
    for attempt in range(RATE_LIMIT_TRIES):
        try:
            return call()
        except ListenBrainzError as error:
            # 0: no answer, or a garbled one, which happens now and then: try again.
            # Sending or removing the same listen twice does no harm.
            if error.status not in (0, 429) or attempt == RATE_LIMIT_TRIES - 1:
                raise
            time.sleep(max(error.wait, 1) if error.status == 429 else 2 * (attempt + 1))
    return {}


class _Signals(QObject):
    done = Signal(str, object)  # what was asked, the result
    failed = Signal(str, object)  # what was asked, the ListenBrainzError
    progress = Signal(int, int)  # page, pages of a play count download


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
    counts_progress = Signal(int, int)  # page, pages
    counts_ready = Signal(object)  # list[ListenCount]
    counts_failed = Signal(str)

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
        self.is_downloading = False

        self._signals = _Signals(self)
        self._signals.done.connect(self._on_done)
        self._signals.failed.connect(self._on_failed)
        self._signals.progress.connect(self.counts_progress)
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
    def token(self) -> str:
        return self._token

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

    # ----- play counts -----

    @property
    def can_download(self) -> bool:
        return bool(self._token) and self.token_state != REFUSED and not self.is_downloading

    def download_play_counts(self) -> None:
        """Count every listen in the user's ListenBrainz history (counts_ready)."""
        if not self.can_download:
            return
        self.is_downloading = True
        self.state_changed.emit()
        token = self._token
        known_user = self.user_name
        progress = self._signals.progress.emit

        def work() -> list[ListenCount]:
            user = known_user or validate_token(token)
            if not user:
                raise ListenBrainzError(401, tr("ListenBrainz did not accept the token; check it in the secrets file"))
            return fetch_listen_counts(token, user, progress)

        self._run("counts", work)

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
        elif tag == "counts":
            self.is_downloading = False
            self.state_changed.emit()
            self.counts_ready.emit(result)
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
        if tag == "counts":
            self.is_downloading = False
            self.state_changed.emit()
            self.counts_failed.emit(error.message)
            return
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
