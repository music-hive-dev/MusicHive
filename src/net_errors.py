"""Network errors as short sentences people can read, instead of the likes of
"<urlopen error [Errno 104] Connection reset by peer>"."""

import errno
import socket
import ssl
import urllib.error

from src.i18n import tr


def connection_problem(error: BaseException) -> str:
    """What went wrong when connecting, as a short phrase that fits after
    "Cannot reach MusicBrainz: ", such as "the connection was cut off"."""
    reason = error.reason if isinstance(error, urllib.error.URLError) else error
    if isinstance(reason, str):  # urllib sometimes gives a plain text
        return tr("the connection failed ({reason})").format(reason=reason)
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return tr("it took too long to answer")
    if isinstance(reason, socket.gaierror):
        return tr("its address could not be found; is the internet connection working?")
    if isinstance(reason, ConnectionResetError):
        return tr("the connection was cut off")
    if isinstance(reason, ConnectionRefusedError):
        return tr("the connection was refused")
    if isinstance(reason, ssl.SSLError):
        return tr("the secure connection could not be set up")
    if isinstance(reason, OSError) and reason.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN):
        return tr("there is no internet connection")
    return tr("the connection failed")
