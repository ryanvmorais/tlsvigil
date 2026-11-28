"""
One bounded HTTPS exchange, shared by the RDAP client and the notification channels (spec 005).

:func:`request` sends one request over one connection and reads the whole answer within a cap on
its size and a deadline over the whole exchange, as the RDAP client of spec 003 did on its own
(ADR-3 and ADR-4 there): the connection to every address tried, the handshake and every read of
the socket, the status line and the headers included, share the deadline. It returns any status,
a redirect included, and never follows one: what to do with a status is the caller's policy (spec
005, ADR-1). Every failure to connect, to hand shake or to read becomes a :class:`RequestError`
with one of a few kinds. :func:`open_connection` is that connection on its own, which the
certificate check uses too.

No proxy variable is read, because :mod:`http.client` looks at none (spec 003, ADR-2).
"""

from __future__ import annotations

import http.client
import io
import socket
import ssl
import time
from collections.abc import Buffer, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal
from urllib.parse import urlsplit

__all__ = [
    "MESSAGE_CAP",
    "Deadline",
    "RequestError",
    "RequestErrorKind",
    "Response",
    "cap_message",
    "deadline_after",
    "exception_message",
    "open_connection",
    "request",
]

RequestErrorKind = Literal["dns", "refused", "timeout", "tls", "too_large", "other"]

# Sent on every request, over any header of the caller with the same name.
_FIXED_HEADERS: Final = {
    # No compression, so no compression bomb to bound (spec 003, ADR-4).
    "Accept-Encoding": "identity",
    # One request per connection: nothing is reused between two requests.
    "Connection": "close",
}
# A bounded read, so a body past the cap is refused after one chunk more at most (ADR-4).
_READ_SIZE: Final = 64 * 1024
# Named so that a URL with the port written out and one without reach the same port.
_HTTPS_PORT: Final = 443
# The longest text of a library's failure a result keeps, in characters: an OpenSSL reason or an
# operating system's sentence fits, while http.client quotes a status line of up to 64 KiB.
MESSAGE_CAP: Final = 300
# Ends a text cut at the cap, inside it.
_CUT_MARK: Final = "..."


# ---------------------------------------------------------------------------
# The answer, the failure and the deadline
# ---------------------------------------------------------------------------


class RequestError(Exception):
    """
    A request that ended without an answer, with the kind of failure.

    Attributes:
        kind (RequestErrorKind): ``dns``, ``refused``, ``timeout``, ``tls``, ``too_large`` or
            ``other``.
        message (str): The text of the failure, as plain text.
    """

    def __init__(self, kind: RequestErrorKind, message: str) -> None:
        """
        Keep the kind and the message.

        Args:
            kind (RequestErrorKind): The kind of failure.
            message (str): The text of the failure.
        """
        super().__init__(message)
        self.kind: RequestErrorKind = kind
        self.message = message


@dataclass(frozen=True, slots=True)
class Response:
    """
    The whole answer to one request, whatever its status.

    Attributes:
        status (int): The status code.
        headers (Mapping[str, str]): The headers, the names in lowercase and the first value of
            each.
        body (bytes): The whole body, within the cap of the request.
    """

    status: int
    headers: Mapping[str, str]
    body: bytes


@dataclass(frozen=True, slots=True)
class Deadline:
    """
    The moment a request, or a series of them, must have ended by (spec 003, ADR-3).

    Attributes:
        at (float): The moment, on the :func:`time.monotonic` clock.
        timeout (float): The seconds it was set for, named in the message of a timeout.
    """

    at: float
    timeout: float

    def remaining(self) -> float:
        """
        Give the seconds left, or fail once the deadline has passed.

        Returns:
            float: The seconds left, greater than ``0``.

        Raises:
            RequestError: ``timeout``, once the deadline has passed.
        """
        left = self.at - time.monotonic()
        if left <= 0:
            raise RequestError("timeout", f"the request took longer than {self.timeout} s")
        return left


def deadline_after(timeout: float) -> Deadline:
    """
    Set a deadline ``timeout`` seconds from now.

    One deadline can cover several requests, such as a request and the redirects that follow it.

    Args:
        timeout (float): The seconds, a finite number greater than ``0``; the caller validates it.

    Returns:
        Deadline: The deadline.
    """
    return Deadline(time.monotonic() + timeout, timeout)


# ---------------------------------------------------------------------------
# Helpers of the exchange
# ---------------------------------------------------------------------------


def cap_message(text: str) -> str:
    """
    Cut the text of a failure at :data:`MESSAGE_CAP` characters, marking the cut.

    Args:
        text (str): The text a library or a server wrote.

    Returns:
        str: ``text`` itself when it fits, or its start and ``...``, :data:`MESSAGE_CAP`
            characters in all.
    """
    if len(text) <= MESSAGE_CAP:
        return text
    return text[: MESSAGE_CAP - len(_CUT_MARK)] + _CUT_MARK


def exception_message(exc: BaseException) -> str:
    """
    Give the text of ``exc`` as the library wrote it, or its type when the text is empty.

    The certificate check and the RDAP client use it too, so every failure a result carries is cut
    at the same cap.

    Args:
        exc (BaseException): The exception that was caught.

    Returns:
        str: A non-empty message, cut by :func:`cap_message`.
    """
    return cap_message(str(exc) or type(exc).__name__)


def _too_large(cap: int) -> RequestError:
    """
    Give the failure of an answer over its cap.

    Args:
        cap (int): The cap, in bytes.

    Returns:
        RequestError: ``too_large``, with the cap in KiB in the message.
    """
    return RequestError("too_large", f"the answer is larger than {cap // 1024} KiB")


def _request_target(url: str) -> str:
    """
    Give the path and the query of a URL, as the request line sends them.

    Args:
        url (str): An absolute URL.

    Returns:
        str: The path (``/`` when empty) and, when there is one, ``?`` and the query; the
            fragment is never sent.
    """
    parts = urlsplit(url)
    target = parts.path or "/"
    return f"{target}?{parts.query}" if parts.query else target


# ---------------------------------------------------------------------------
# The connection and its reads, under the deadline
# ---------------------------------------------------------------------------


def open_connection(host: str, port: int, deadline: Deadline) -> socket.socket:
    """
    Connect to the first address of ``host`` that accepts, every attempt within one deadline.

    The addresses are tried in the order the resolver gives them, as
    :func:`socket.create_connection` does, but each attempt gets only the time left, so a name
    with many addresses that never answer cannot stretch the connection to one timeout per address
    (spec 002, deviation 8). Name resolution keeps the system resolver's own timeout.

    Args:
        host (str): A DNS name or an IP address.
        port (int): The TCP port.
        deadline (Deadline): The moment the connection, and what follows it, must have ended by.

    Returns:
        socket.socket: The connected socket, its timeout set to the time left.

    Raises:
        TimeoutError: When the deadline passes before an address accepts.
        OSError: The error of the last address tried, or :class:`socket.gaierror` from the
            resolver.
    """
    # Raised when every address was tried before the deadline: the last one's error says why.
    last_error = OSError("the name resolves to no address")
    for family, kind, proto, _, address in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM):
        left = _time_left(deadline)
        if left <= 0:
            raise TimeoutError("timed out")
        sock: socket.socket | None = None
        try:
            sock = socket.socket(family, kind, proto)
            sock.settimeout(left)
            sock.connect(address)
        except OSError as exc:
            if sock is not None:
                sock.close()
            last_error = exc
            continue
        left = _time_left(deadline)
        if left <= 0:
            sock.close()
            raise TimeoutError("timed out")
        sock.settimeout(left)
        return sock
    raise last_error


def _time_left(deadline: Deadline) -> float:
    """
    Give the seconds left before ``deadline``, without failing once it has passed.

    Args:
        deadline (Deadline): The deadline.

    Returns:
        float: The seconds left; ``0`` or less once the deadline has passed.
    """
    return deadline.at - time.monotonic()


class _DeadlineReader(io.RawIOBase):
    """
    The socket of an answer, read with the time left set before each read (spec 003, ADR-3).

    :mod:`http.client` reads the status line, the headers, any number of interim answers and the
    body through one file. A byte now and then resets a socket timeout, so the time left is set
    before every read of the socket under it, and the deadline bounds the sum.
    """

    def __init__(self, sock: socket.socket, deadline: Deadline) -> None:
        """
        Keep the socket and the deadline.

        Args:
            sock (socket.socket): The connected socket of the answer.
            deadline (Deadline): The deadline of the request.
        """
        super().__init__()
        self._sock = sock
        # A file of the socket's own, so the socket stays open until the answer closes it, as
        # with the file http.client makes; the connection closes its side after the headers.
        self._raw = sock.makefile("rb", buffering=0)
        self._deadline = deadline

    def readable(self) -> bool:
        """
        Say that the reader can be read.

        Returns:
            bool: Always ``True``.
        """
        return True

    def readinto(self, buffer: Buffer) -> int | None:
        """
        Read into ``buffer`` once, with the time left as the timeout of the socket.

        Args:
            buffer (Buffer): Where the bytes go.

        Returns:
            int | None: The number of bytes read, ``0`` at the end of the answer.

        Raises:
            RequestError: ``timeout``, once the deadline has passed.
        """
        self._sock.settimeout(self._deadline.remaining())
        return self._raw.readinto(buffer)

    def close(self) -> None:
        """Close the file of the socket, which closes the socket once the connection has too."""
        self._raw.close()  # a second close does nothing
        super().close()


def _bounded_response(deadline: Deadline) -> type[http.client.HTTPResponse]:
    """
    Give an answer class that reads its socket through a :class:`_DeadlineReader`.

    Args:
        deadline (Deadline): The deadline of the request.

    Returns:
        type[http.client.HTTPResponse]: The class :mod:`http.client` builds the answer with.
    """

    class _BoundedResponse(http.client.HTTPResponse):
        """An answer whose every read of the socket gets only the time left."""

        def __init__(self, sock: socket.socket, *args: Any, **kwargs: Any) -> None:
            """
            Build the answer, then read it through the deadline.

            Args:
                sock (socket.socket): The connected socket.
                *args (Any): The arguments of :class:`http.client.HTTPResponse`.
                **kwargs (Any): Its keyword arguments.
            """
            super().__init__(sock, *args, **kwargs)
            self.fp.close()  # the file http.client made, unread
            self.fp = io.BufferedReader(_DeadlineReader(sock, deadline))

    return _BoundedResponse


class _Connection(http.client.HTTPSConnection):
    """An HTTPS connection whose connection, handshake and every read share one deadline."""

    def __init__(
        self, host: str, port: int, *, deadline: Deadline, context: ssl.SSLContext
    ) -> None:
        """
        Prepare the connection; nothing is sent until the request.

        Args:
            host (str): The host of the URL.
            port (int): The port of the URL.
            deadline (Deadline): The deadline of the request.
            context (ssl.SSLContext): The client context.
        """
        super().__init__(host, port, timeout=deadline.remaining(), context=context)
        self._deadline = deadline
        self._tls_context = context
        self.response_class = _bounded_response(deadline)

    def connect(self) -> None:
        """
        Connect within the deadline, then hand shake under the time left (ADR-3).

        Raises:
            RequestError: ``timeout``, when the deadline has passed before the connection.
            OSError: From the connection or the handshake; :func:`request` maps it.
        """
        self._deadline.remaining()  # a deadline already passed connects nowhere
        sock = open_connection(self.host, self.port, self._deadline)
        try:
            # The handshake runs inside wrap_socket, bounded as a whole by the socket's timeout.
            tls = self._tls_context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise
        self.sock = tls
        tls.settimeout(self._deadline.remaining())


# ---------------------------------------------------------------------------
# The request
# ---------------------------------------------------------------------------


def _read_body(response: http.client.HTTPResponse, cap: int) -> bytes:
    """
    Read a body in chunks, within the cap (spec 003, ADR-4); the reader bounds the time (ADR-3).

    Args:
        response (http.client.HTTPResponse): The answer, its headers read.
        cap (int): The largest body accepted, in bytes.

    Returns:
        bytes: The whole body.

    Raises:
        RequestError: ``too_large`` past the cap, ``timeout`` once the deadline has passed.
    """
    chunks: list[bytes] = []
    total = 0
    # The answer closes itself, and the socket with it, at the end of the body: at its
    # Content-Length, its last chunk, or the close of the connection. An empty read always ends
    # it, and the deadline bounds the loop in any case.
    while not response.isclosed():
        chunk = response.read1(_READ_SIZE)
        total += len(chunk)
        if total > cap:
            raise _too_large(cap)
        chunks.append(chunk)
    return b"".join(chunks)


def _exchange(
    method: str,
    url: str,
    headers: Mapping[str, str],
    body: bytes | None,
    cap: int,
    deadline: Deadline,
    context: ssl.SSLContext,
) -> Response:
    """
    Send one request over one connection, closed on every path, and read its answer.

    Args:
        method (str): The method.
        url (str): The URL to ask.
        headers (Mapping[str, str]): Every header to send, ``Host`` aside.
        body (bytes | None): The body to send, or ``None``.
        cap (int): The largest body accepted, in bytes.
        deadline (Deadline): The deadline of the request.
        context (ssl.SSLContext): The client context.

    Returns:
        Response: The answer.

    Raises:
        RequestError: For a body over the cap or the deadline passed.
        OSError: From the connection, the handshake or a read; :func:`request` maps it.
        http.client.HTTPException: From the status line or the headers; :func:`request` maps it.
        ValueError: From a URL whose port is not a number in range, or a host or a path that
            :mod:`http.client` cannot encode; :func:`request` maps it.
    """
    parts = urlsplit(url)
    port = _HTTPS_PORT if parts.port is None else parts.port  # not `or`: port 0 is not 443
    connection = _Connection(parts.hostname or "", port, deadline=deadline, context=context)
    try:
        connection.request(method, _request_target(url), body=body, headers=dict(headers))
        with connection.getresponse() as response:
            # Refused before the body is read (ADR-4).
            if response.length is not None and response.length > cap:
                raise _too_large(cap)
            received: dict[str, str] = {}
            for name, value in response.getheaders():
                received.setdefault(name.lower(), value)
            return Response(response.status, received, _read_body(response, cap))
    finally:
        connection.close()


def request(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    body: bytes | None = None,
    cap: int,
    deadline: Deadline,
    context: ssl.SSLContext,
) -> Response:
    """
    Send one bounded HTTPS request and give its whole answer, whatever the status (ADR-1).

    A redirect is returned like any other status, never followed. ``Accept-Encoding: identity``
    and ``Connection: close`` are always sent; with a body, so is its ``Content-Length``.

    Args:
        method (str): The method, such as ``GET``, ``POST`` or ``PATCH``.
        url (str): An ``https://`` URL with a host; the scheme is not read, the request always
            goes over TLS.
        headers (Mapping[str, str] | None): The caller's headers, such as ``Accept`` and
            ``User-Agent``; two names that differ only in case are two headers.
        body (bytes | None): The body to send, or ``None`` for none.
        cap (int): The largest body accepted, in bytes.
        deadline (Deadline): The moment the whole exchange must have ended by.
        context (ssl.SSLContext): The client context; it verifies the server and sets the
            minimum TLS version.

    Returns:
        Response: The status, the headers and the body.

    Raises:
        RequestError: For every way the request can fail, with its kind and message.
    """
    sent = {**(headers or {}), **_FIXED_HEADERS}
    try:
        return _exchange(method, url, sent, body, cap, deadline, context)
    except RequestError:
        raise
    except socket.gaierror as exc:
        raise RequestError("dns", exception_message(exc)) from None
    except ConnectionRefusedError as exc:
        raise RequestError("refused", exception_message(exc)) from None
    except TimeoutError as exc:
        raise RequestError("timeout", exception_message(exc)) from None
    except ssl.SSLError as exc:  # before OSError, of which it is a subclass
        raise RequestError("tls", exception_message(exc)) from None
    except (http.client.HTTPException, OSError, ValueError) as exc:
        # ValueError: a port out of range, or a host or a path http.client cannot encode
        # (spec 003, deviation 7).
        raise RequestError("other", exception_message(exc)) from None
