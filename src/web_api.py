"""Asking the small web services MusicHive gets tags from (Discogs, TheAudioDB,
GetSongBPM): JSON over HTTPS, each with its own pace so it is not asked too often.

Everything here runs on background threads.
"""

import json
import threading
import time
import urllib.error
import urllib.request

from src.i18n import tr
from src.net_errors import connection_problem
from src.version import VERSION

USER_AGENT = f"MusicHive/{VERSION} +https://github.com/music-hive-dev/MusicHive"
REQUEST_TIMEOUT = 20  # seconds
BUSY_WAITS = (5, 15, 30)  # seconds, when a service says it is busy; then give up


class WebApiError(Exception):
    """A service could not be asked, or refused. The message can be shown as it is."""


class Throttle:
    """At most one request per `seconds`, across all threads."""

    def __init__(self, seconds: float) -> None:
        self._seconds = seconds
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self, cancel: threading.Event | None) -> bool:
        """Wait for this service's turn. False if cancelled meanwhile."""
        with self._lock:
            wait = self._last + self._seconds - time.monotonic()
            if wait > 0:
                if cancel is not None:
                    if cancel.wait(wait):
                        return False
                else:
                    time.sleep(wait)
            self._last = time.monotonic()
        return True


def _pause(seconds: float, cancel: threading.Event | None) -> bool:
    """Wait; False if cancelled meanwhile."""
    if cancel is not None:
        return not cancel.wait(seconds)
    time.sleep(seconds)
    return True


def get_json(
    url: str,
    service: str,
    throttle: Throttle,
    headers: dict[str, str] | None = None,
    cancel: threading.Event | None = None,
) -> dict | None:
    """The JSON answer of `service` (its name, for messages) at `url`. None if
    cancelled. Raises WebApiError."""
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}
    )
    for attempt in range(len(BUSY_WAITS) + 1):
        if not throttle.wait(cancel):
            return None
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                answer = json.loads(response.read())
                return answer if isinstance(answer, dict) else {}
        except urllib.error.HTTPError as error:
            if error.code in (429, 502, 503) and attempt < len(BUSY_WAITS):
                retry = (error.headers.get("Retry-After") or "").strip() if error.headers else ""
                if not _pause(int(retry) if retry.isdigit() else BUSY_WAITS[attempt], cancel):
                    return None
                continue
            if error.code in (429, 502, 503):
                raise WebApiError(tr("{service} is busy; try again later").format(service=service)) from error
            if error.code in (401, 403, 404):
                raise WebApiError(
                    tr("{service} did not accept the API key; check it in the secrets file").format(
                        service=service,
                    )
                ) from error
            raise WebApiError(f"{service}: HTTP {error.code} {error.reason}") from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise WebApiError(tr("Cannot reach {service}: {problem}.").format(
                service=service, problem=connection_problem(error),
            )) from error
        except ValueError as error:
            raise WebApiError(tr("{service} sent something unexpected").format(service=service)) from error
    return None
