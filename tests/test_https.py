"""
Tests of the bounded HTTPS exchange (spec 005, Stage 0).

Every request goes to a :class:`~http_server.LocalHTTPServer` on ``127.0.0.1`` that trusts the
test CA, so nothing reaches the network (spec 005, RF-14). The RDAP tests of spec 003 cover the
same exchange through the client; these cover what the channels rely on: any status returned as
is, a redirect never followed, a request body sent whole, and the deadline and the cap on their
own (RNF-02, RNF-05).
"""

from __future__ import annotations

import http.client
import json
import socket
import ssl
import threading
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, Final

import pytest

from http_server import LocalHTTPServer, RecordedRequest, Route
from tls_server import LocalServer
from tlsvigil import https
from tlsvigil.certificate import create_context
from tlsvigil.https import Deadline, RequestError, Response, deadline_after, request

# A timeout long enough for a loaded CI machine; the timeout tests use a fraction of a second.
TIMEOUT: Final = 5.0
# A cap small enough to cross in a test, large enough for every fixed answer here.
CAP: Final = 1024


def send(
    server: LocalHTTPServer,
    context: ssl.SSLContext,
    path: str = "/",
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    cap: int = CAP,
    timeout: float = TIMEOUT,
) -> Response:
    """
    Send one request to a path of the local server.

    Args:
        server (LocalHTTPServer): The running server.
        context (ssl.SSLContext): The client context.
        path (str): The path to ask.
        method (str): The method.
        headers (dict[str, str] | None): The caller's headers.
        body (bytes | None): The body to send.
        cap (int): The largest body accepted.
        timeout (float): The seconds of the deadline, set now.

    Returns:
        Response: The answer.
    """
    return request(
        method,
        server.url(path),
        headers=headers,
        body=body,
        cap=cap,
        deadline=deadline_after(timeout),
        context=context,
    )


def bounded_error(call: Callable[[], Response], limit: float) -> RequestError:
    """
    Run a request in a thread, fail the test when it is still running after ``limit``, and give
    the error it raised.

    A request that its deadline does not end would otherwise hold the test until the server
    stops; this turns it into a failure.

    Args:
        call (Callable[[], Response]): The request.
        limit (float): The seconds it may take.

    Returns:
        RequestError: The error the request raised; the test fails when it returned instead.
    """
    outcome: list[Response | RequestError] = []

    def run() -> None:
        """Keep what the request gave or raised."""
        try:
            outcome.append(call())
        except RequestError as error:
            outcome.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(limit)
    assert not thread.is_alive(), f"the request was still running after {limit} s"
    assert isinstance(outcome[0], RequestError), f"the request returned {outcome[0]!r}"
    return outcome[0]


# ---------------------------------------------------------------------------
# Answers
# ---------------------------------------------------------------------------


def test_a_2xx_gives_its_status_body_and_lowercase_headers(
    https_server: LocalHTTPServer, client_context: ssl.SSLContext
) -> None:
    https_server.routes["/"] = Route(200, b"hello", {"X-Request-Id": "abc"})

    response = send(https_server, client_context)

    assert response.status == 200
    assert response.body == b"hello"
    assert response.headers["x-request-id"] == "abc"
    assert response.headers["content-length"] == "5"
    assert all(name == name.lower() for name in response.headers)


@pytest.mark.parametrize("status", [404, 422, 500])
def test_a_status_outside_2xx_is_returned_with_its_body(
    https_server: LocalHTTPServer, client_context: ssl.SSLContext, status: int
) -> None:
    https_server.routes["/"] = Route(status, b'{"message": "no"}')

    response = send(https_server, client_context)

    assert response.status == status
    assert response.body == b'{"message": "no"}'


def test_a_redirect_is_returned_and_not_followed(
    https_server: LocalHTTPServer, client_context: ssl.SSLContext
) -> None:
    https_server.routes["/old"] = Route.redirect(301, "/new")
    https_server.routes["/new"] = Route(200, b"moved here")

    response = send(https_server, client_context, "/old")

    assert response.status == 301
    assert response.headers["location"] == "/new"
    assert [recorded.path for recorded in https_server.requests] == ["/old"]


def test_the_query_is_sent_and_the_fragment_is_not(
    https_server: LocalHTTPServer, client_context: ssl.SSLContext
) -> None:
    https_server.routes["/search?q=1"] = Route(200, b"found")

    response = send(https_server, client_context, "/search?q=1#part")

    assert response.body == b"found"
    assert [recorded.path for recorded in https_server.requests] == ["/search?q=1"]


def test_a_repeated_header_keeps_its_first_value(
    https_server: LocalHTTPServer, client_context: ssl.SSLContext
) -> None:
    # The route's `Connection` goes out first, and the server's own `Connection: close` after it.
    https_server.routes["/"] = Route(200, b"ok", {"Connection": "keep-alive"})

    response = send(https_server, client_context)

    assert response.headers["connection"] == "keep-alive"
    assert response.body == b"ok"


def test_a_body_of_exactly_the_cap_is_read_whole(
    https_server: LocalHTTPServer, client_context: ssl.SSLContext
) -> None:
    https_server.routes["/"] = Route(200, b"x" * CAP)

    response = send(https_server, client_context)

    assert response.body == b"x" * CAP


# ---------------------------------------------------------------------------
# Requests with a body
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("method", ["POST", "PATCH"])
def test_a_request_body_and_its_headers_arrive_as_sent(
    https_server: LocalHTTPServer, client_context: ssl.SSLContext, method: str
) -> None:
    body = json.dumps({"title": "TLSVigil", "body": "ação"}).encode()

    def echo(recorded: RecordedRequest) -> Route:
        """Answer with the body that arrived, so the round trip is seen from both sides."""
        return Route(201, recorded.body, {"Content-Type": "application/json"})

    https_server.routes["/issues"] = Route.handled(echo)

    response = send(
        https_server,
        client_context,
        "/issues",
        method=method,
        # The caller's `Connection` and `Accept-Encoding` lose to the ones the exchange always
        # sends.
        headers={
            "Content-Type": "application/json",
            "Connection": "keep-alive",
            "Accept-Encoding": "gzip",
        },
        body=body,
    )

    assert response.status == 201
    assert response.body == body
    [recorded] = https_server.requests
    assert recorded.method == method
    assert recorded.body == body
    assert recorded.header("Content-Type") == "application/json"
    assert recorded.header("Content-Length") == str(len(body))
    assert recorded.header("Accept-Encoding") == "identity"
    assert recorded.header("Connection") == "close"


# ---------------------------------------------------------------------------
# The deadline and the cap
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "route",
    [
        pytest.param(Route.silent(), id="silent"),
        # One byte every 50 ms resets a socket timeout of 0.3 s forever; only the deadline ends it.
        pytest.param(Route.drip(0.05), id="drip"),
        # The same, in a header: http.client reads the headers in one call, read after read.
        pytest.param(Route.drip_head(0.05), id="drip head"),
        # Complete interim answers, which http.client skips one after another before 3.15.
        pytest.param(Route.interim(0.05), id="interim"),
    ],
)
def test_a_server_slower_than_the_deadline_is_a_timeout(
    https_server: LocalHTTPServer, client_context: ssl.SSLContext, route: Route
) -> None:
    https_server.routes["/"] = route

    started = time.monotonic()
    error = bounded_error(lambda: send(https_server, client_context, timeout=0.3), limit=3)

    assert error.kind == "timeout"
    assert time.monotonic() - started < 2


def test_a_deadline_already_passed_sends_nothing(
    https_server: LocalHTTPServer, client_context: ssl.SSLContext
) -> None:
    https_server.routes["/"] = Route(200, b"ok")
    passed = Deadline(time.monotonic() - 1, TIMEOUT)

    with pytest.raises(RequestError) as caught:
        request("GET", https_server.url("/"), cap=CAP, deadline=passed, context=client_context)

    assert caught.value.kind == "timeout"
    assert caught.value.message == f"the request took longer than {TIMEOUT} s"
    assert https_server.requests == []
    # Positive control: the same request with a deadline ahead reaches the server.
    assert send(https_server, client_context).status == 200
    assert len(https_server.requests) == 1


def test_a_server_that_never_answers_the_handshake_is_a_timeout(
    client_context: ssl.SSLContext,
) -> None:
    # The handshake runs inside the request, under the time left on the deadline.
    with LocalServer("silent") as server:
        error = bounded_error(
            lambda: request(
                "GET",
                f"https://{server.host}:{server.port}/",
                cap=CAP,
                deadline=deadline_after(0.3),
                context=client_context,
            ),
            limit=3,
        )

    assert error.kind == "timeout"


def test_the_addresses_of_a_name_share_the_deadline(
    slow_addresses: list[float | None], client_context: ssl.SSLContext
) -> None:
    # Three addresses: the first refuses after 1 s, the second uses all the time it is given, and
    # the third is never tried, since none is left.
    with pytest.raises(RequestError) as caught:
        request(
            "GET",
            "https://127.0.0.1:8443/",
            cap=CAP,
            deadline=deadline_after(5),
            context=client_context,
        )

    assert caught.value.kind == "timeout"
    assert slow_addresses == [5.0, 4.0]


def test_a_connection_that_takes_the_whole_deadline_sends_nothing(
    monkeypatch: pytest.MonkeyPatch, https_server: LocalHTTPServer, client_context: ssl.SSLContext
) -> None:
    # The connection succeeds, but only once the 5 seconds of the deadline are spent.
    https_server.routes["/"] = Route(200, b"ok")
    clock = [0.0]
    slow = [True]
    real_connect = socket.socket.connect

    def slow_connect(self: socket.socket, address: Any) -> None:
        """Connect, then, while ``slow``, spend the whole deadline on the clock."""
        real_connect(self, address)
        if slow[0]:
            clock[0] = 5.0

    monkeypatch.setattr(https, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(socket.socket, "connect", slow_connect)

    with pytest.raises(RequestError) as caught:
        send(https_server, client_context, timeout=5)

    assert caught.value.kind == "timeout"
    assert caught.value.message == "timed out"
    assert https_server.requests == []
    # Positive control: the same request, with a connection that spends nothing, reaches the server.
    slow[0], clock[0] = False, 0.0
    assert send(https_server, client_context).status == 200
    assert len(https_server.requests) == 1


def test_an_address_the_machine_cannot_open_a_socket_for_is_skipped(
    monkeypatch: pytest.MonkeyPatch, https_server: LocalHTTPServer, client_context: ssl.SSLContext
) -> None:
    # As create_connection does: a first address whose socket cannot be made (here a protocol no
    # system has; in practice, IPv6 on a machine without it) gives way to the next one.
    https_server.routes["/"] = Route(200, b"ok")
    address = (https_server.host, https_server.port)
    unusable = (socket.AF_INET, socket.SOCK_STREAM, 9999, "", address)
    usable = (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", address)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [unusable, usable])

    response = send(https_server, client_context)

    assert response.status == 200
    with pytest.raises(OSError):  # positive control: that first socket really cannot be made
        socket.socket(*unusable[:3])


def test_the_status_line_gets_only_the_time_left_once_the_request_is_sent(
    monkeypatch: pytest.MonkeyPatch, https_server: LocalHTTPServer, client_context: ssl.SSLContext
) -> None:
    # The clock of the exchange only: it stands at 0 until the request is sent, then jumps to 6,
    # past the 5 seconds, before the first read of the status line.
    https_server.routes["/"] = Route(200, b"ok")
    clock = [0.0]
    sent: list[bytes] = []
    real_sendall = ssl.SSLSocket.sendall

    def send_then_wait(self: ssl.SSLSocket, data: Any, flags: int = 0) -> None:
        """Send, then move the clock past the deadline."""
        real_sendall(self, data, flags)
        sent.append(bytes(data))
        clock[0] = 6.0

    monkeypatch.setattr(https, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(ssl.SSLSocket, "sendall", send_then_wait)

    with pytest.raises(RequestError) as caught:
        send(https_server, client_context, timeout=5)

    assert caught.value.kind == "timeout"
    assert caught.value.message == "the request took longer than 5 s"
    assert b"".join(sent).startswith(b"GET / HTTP/1.1\r\n")  # sent; only its answer was not read


def test_a_deadline_runs_from_the_moment_it_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [100.0]
    monkeypatch.setattr(https, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    deadline = deadline_after(5)
    clock[0] = 104.5
    left = deadline.remaining()
    clock[0] = 105.0

    assert deadline == Deadline(105.0, 5)
    assert left == 0.5
    with pytest.raises(RequestError, match=r"^the request took longer than 5 s$"):
        deadline.remaining()  # exactly at the deadline, no time is left


def test_a_body_that_never_ends_is_too_large(
    https_server: LocalHTTPServer, client_context: ssl.SSLContext
) -> None:
    https_server.routes["/"] = Route.endless()

    error = bounded_error(lambda: send(https_server, client_context, timeout=1), limit=3)

    assert error.kind == "too_large"
    assert error.message == f"the answer is larger than {CAP // 1024} KiB"


def test_an_announced_body_over_the_cap_is_refused_before_it_is_read(
    https_server: LocalHTTPServer, client_context: ssl.SSLContext
) -> None:
    # Two bytes sent, one more than the cap announced: a read of the body would wait for the
    # missing bytes until the deadline, so `too_large` here means the body was never read.
    https_server.routes["/"] = Route(200, b"{}", {"Content-Length": str(CAP + 1)})

    error = bounded_error(lambda: send(https_server, client_context), limit=3)

    assert error.kind == "too_large"


# ---------------------------------------------------------------------------
# Failures to connect
# ---------------------------------------------------------------------------


def test_a_server_the_context_does_not_trust_is_a_tls_error(
    https_server: LocalHTTPServer,
) -> None:
    https_server.routes["/"] = Route(200, b"ok")

    # The system store only: the test CA is not in it.
    with pytest.raises(RequestError) as caught:
        send(https_server, create_context())

    assert caught.value.kind == "tls"
    assert "certificate" in caught.value.message.lower()


def test_a_closed_port_is_refused(client_context: ssl.SSLContext) -> None:
    # A port that was free a moment ago; nothing listens on it now.
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    # 5 seconds, because a refused connection on the Windows loopback takes about two.
    with pytest.raises(RequestError) as caught:
        request(
            "GET",
            f"https://127.0.0.1:{port}/",
            cap=CAP,
            deadline=deadline_after(TIMEOUT),
            context=client_context,
        )

    assert caught.value.kind == "refused"


def _record_connect(monkeypatch: pytest.MonkeyPatch, failure: OSError) -> list[object]:
    """
    Replace the connection with one that records its address and fails with ``failure``.

    Args:
        monkeypatch (pytest.MonkeyPatch): Undoes the replacement when the test ends.
        failure (OSError): What the connection raises.

    Returns:
        list[object]: The address of every connection asked for, in order.
    """
    addresses: list[object] = []

    def connect(self: socket.socket, address: object) -> None:
        """Record the address, then fail the way the connection would."""
        addresses.append(address)
        raise failure

    monkeypatch.setattr(socket.socket, "connect", connect)
    return addresses


@pytest.mark.parametrize(
    ("url", "address"),
    [
        ("https://127.0.0.1/", ("127.0.0.1", 443)),
        ("https://127.0.0.1:8443/", ("127.0.0.1", 8443)),
        ("https://127.0.0.1:0/", ("127.0.0.1", 0)),  # port 0 is not 443
    ],
)
def test_the_port_is_443_unless_the_url_names_one(
    monkeypatch: pytest.MonkeyPatch, client_context: ssl.SSLContext, url: str, address: object
) -> None:
    addresses = _record_connect(monkeypatch, ConnectionRefusedError("refused"))

    with pytest.raises(RequestError):
        request("GET", url, cap=CAP, deadline=deadline_after(TIMEOUT), context=client_context)

    assert addresses == [address]


@pytest.mark.parametrize(
    ("failure", "kind", "message"),
    [
        (socket.gaierror(socket.EAI_NONAME, "Name or service not known"), "dns", None),
        (ConnectionRefusedError(61, "Connection refused"), "refused", None),
        (TimeoutError("timed out"), "timeout", None),
        (ssl.SSLError(1, "[SSL] wrong version number"), "tls", None),
        (OSError(51, "Network is unreachable"), "other", None),
        # A failure without text is named by its type, so the message is never empty.
        (OSError(), "other", "OSError"),
    ],
    ids=["dns", "refused", "timeout", "tls", "other", "no text"],
)
def test_each_failure_to_connect_has_its_kind_and_its_text(
    monkeypatch: pytest.MonkeyPatch,
    client_context: ssl.SSLContext,
    failure: OSError,
    kind: str,
    message: str | None,
) -> None:
    _record_connect(monkeypatch, failure)

    with pytest.raises(RequestError) as caught:
        request(
            "GET",
            "https://127.0.0.1:8443/",
            cap=CAP,
            deadline=deadline_after(TIMEOUT),
            context=client_context,
        )

    assert caught.value.kind == kind
    assert caught.value.message == (message or str(failure))


def test_a_port_out_of_range_is_another_error(client_context: ssl.SSLContext) -> None:
    # urllib raises ValueError for the port; the exchange turns it into a RequestError.
    with pytest.raises(RequestError) as caught:
        request(
            "GET",
            "https://127.0.0.1:99999/",
            cap=CAP,
            deadline=deadline_after(TIMEOUT),
            context=client_context,
        )

    assert caught.value.kind == "other"
    assert caught.value.message == "Port out of range 0-65535"


def test_an_answer_http_client_cannot_parse_is_another_error(
    https_server: LocalHTTPServer, client_context: ssl.SSLContext
) -> None:
    # http.client refuses an answer with more than 100 headers: an HTTPException, not an OSError.
    https_server.routes["/"] = Route(200, b"", {f"X-Header-{n}": "v" for n in range(101)})

    with pytest.raises(RequestError) as caught:
        send(https_server, client_context)

    assert caught.value.kind == "other"
    assert caught.value.message == "got more than 100 headers"


# ---------------------------------------------------------------------------
# The text of a failure
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (ValueError("bad"), "bad"),
        (ValueError(), "ValueError"),
        (RecursionError(), "RecursionError"),
    ],
    ids=["text", "no-text", "no-text-recursion"],
)
def test_a_failure_without_text_is_named_by_its_type(exc: BaseException, expected: str) -> None:
    """The message of an error result is never empty."""
    assert https.exception_message(exc) == expected


@pytest.mark.parametrize(
    ("length", "kept"),
    [
        pytest.param(https.MESSAGE_CAP, https.MESSAGE_CAP, id="at the cap"),
        pytest.param(https.MESSAGE_CAP + 1, https.MESSAGE_CAP - 3, id="one over the cap"),
    ],
)
def test_a_text_over_the_cap_is_cut_and_marked(length: int, kept: int) -> None:
    """A text of the cap is kept whole; one character more cuts it, the mark inside the cap."""
    cut = https.cap_message("x" * length)

    assert cut == "x" * kept + ("..." if kept < length else "")
    assert len(cut) <= https.MESSAGE_CAP


def test_a_long_status_line_reaches_the_error_cut_at_the_cap(
    monkeypatch: pytest.MonkeyPatch, client_context: ssl.SSLContext
) -> None:
    # http.client quotes the status line it could not parse, up to 64 KiB of the server's bytes.
    def exchange(*args: object) -> Response:
        """Fail the way http.client does on a status line of 70,000 characters."""
        raise http.client.BadStatusLine("x" * 70_000)

    monkeypatch.setattr(https, "_exchange", exchange)

    with pytest.raises(RequestError) as caught:
        request(
            "GET",
            "https://127.0.0.1/",
            cap=CAP,
            deadline=deadline_after(TIMEOUT),
            context=client_context,
        )

    assert caught.value.kind == "other"
    assert len(caught.value.message) == https.MESSAGE_CAP
    assert caught.value.message.endswith("...")
