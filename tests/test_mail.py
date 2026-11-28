"""
Tests for the e-mail channel: TLS, STARTTLS, no credential before TLS, the bounds (spec 005, RF-10).

Every test runs :class:`~tlsvigil.mail.MailChannel` against a
:class:`~smtp_server.LocalSMTPServer` on ``127.0.0.1``, so the session is real SMTP over real TLS.
The server records every line it receives: the tests that refuse a session assert that ``AUTH``
never came, and the controls that ``AUTH`` came after TLS. The network guard refuses any lookup of
the machine's own name, which :mod:`smtplib` would make without a ``local_hostname``.
"""

from __future__ import annotations

import base64
import email
import email.policy
import io
import socket
import ssl
import threading
import time
from collections.abc import Buffer, Callable, Iterator
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from types import SimpleNamespace

import pytest

from network_guard import NetworkGuard
from smtp_server import PASSWORD, USERNAME, LocalSMTPServer
from tlsvigil import https, mail
from tlsvigil.alerts import Event, EventKind, Finding, Plan
from tlsvigil.certificate import create_context
from tlsvigil.config import Channel, SmtpSecurity, SmtpServer
from tlsvigil.delivery import Delivery, DeliveryOutcome
from tlsvigil.environment import SmtpSettings
from tlsvigil.i18n import Lang
from tlsvigil.mail import MailChannel
from tlsvigil.messages import mail_body, mail_subject
from tlsvigil.state import ChannelState

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)

WARN = Finding(
    "certificate:example.com:443", "example.com:443", "expiring", None, NOW + timedelta(days=9)
)

NEW = Plan((Event(EventKind.NEW, WARN),), (WARN,))
QUIET = Plan((), (WARN,))

SENDER = "tlsvigil@example.com"
RECIPIENTS = ("first@example.org", "second@example.org")

# What the channel was told before the run; a failure that sent nothing gives it back.
BEFORE = ChannelState({"domain:example.org": WARN})
AFTER = ChannelState({WARN.key: WARN})

# The verbs of a whole session over STARTTLS, in order.
STARTTLS_SESSION = ["EHLO", "STARTTLS", "EHLO", "AUTH", "MAIL", "RCPT", "RCPT", "DATA", "QUIT"]

# What the `smtp` fixture gives: start a server with these keywords.
type Start = Callable[..., LocalSMTPServer]


@pytest.fixture
def smtp(https_context: ssl.SSLContext) -> Iterator[Start]:
    """
    Start local SMTP servers for the test, and stop them when it ends.

    Args:
        https_context (ssl.SSLContext): The server context, with a leaf for ``127.0.0.1`` from
            the test CA.

    Yields:
        Start: ``start(**settings)``, which starts a :class:`~smtp_server.LocalSMTPServer`
            with those settings and returns it.
    """
    with ExitStack() as stack:

        def start(**settings: object) -> LocalSMTPServer:
            """
            Start a server; it stops when the test ends.

            Args:
                **settings (object): The keyword arguments of the server.

            Returns:
                LocalSMTPServer: The running server.
            """
            # The settings are the server's own keywords; mypy cannot match them to `object`.
            server = LocalSMTPServer(https_context, **settings)  # type: ignore[arg-type]
            return stack.enter_context(server)

        yield start


def _channel(
    server: LocalSMTPServer,
    context: ssl.SSLContext,
    *,
    timeout: float = 5.0,
    sender: str = SENDER,
    password: str = PASSWORD,
) -> MailChannel:
    """
    Build the channel for a local server.

    Args:
        server (LocalSMTPServer): The running server; its ``security`` picks the channel's.
        context (ssl.SSLContext): The client context.
        timeout (float): Seconds for the whole session.
        sender (str): The ``From`` address.
        password (str): The password to sign in with.

    Returns:
        MailChannel: The channel.
    """
    security = SmtpSecurity(server.security)
    settings = SmtpSettings(
        SmtpServer(server.host, server.port, security), USERNAME, password, sender, RECIPIENTS
    )
    return MailChannel(settings, timeout=timeout, context=context)


def _read_back(raw: bytes) -> EmailMessage:
    """
    Parse a message as a mail client would.

    Args:
        raw (bytes): The message as the server took it.

    Returns:
        EmailMessage: The parsed message.
    """
    message = email.message_from_bytes(raw, policy=email.policy.default)
    assert isinstance(message, EmailMessage)
    return message


def _b64(text: str) -> str:
    """
    Encode a text in base64, as ``AUTH`` sends it.

    Args:
        text (str): The text.

    Returns:
        str: Its base64 form.
    """
    return base64.b64encode(text.encode()).decode("ascii")


# Every form in which the credentials can travel: as they are, and in base64 as AUTH LOGIN sends
# each one and AUTH PLAIN sends the two together.
SECRET_FORMS = (
    USERNAME,
    PASSWORD,
    _b64(USERNAME),
    _b64(PASSWORD),
    _b64(f"\0{USERNAME}\0{PASSWORD}"),
)


def _secrets_sent(server: LocalSMTPServer) -> list[str]:
    """
    Give the forms of the credentials found in what the client sent.

    Args:
        server (LocalSMTPServer): The server, with what it recorded.

    Returns:
        list[str]: Each form of :data:`SECRET_FORMS` found in a command line, in that order.
    """
    return [form for form in SECRET_FORMS if any(form in line for line in server.commands)]


def _no_secret(server: LocalSMTPServer) -> None:
    """
    Assert that the client sent neither ``AUTH`` nor any form of the credentials.

    Args:
        server (LocalSMTPServer): The server, with what it recorded.
    """
    assert "AUTH" not in server.verbs
    assert _secrets_sent(server) == []


# ---------------------------------------------------------------------------
# A message delivered
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("lang", [Lang.EN, Lang.PT_BR])
def test_a_message_over_starttls_signs_in_after_tls_and_reads_back_as_utf_8_text(
    smtp: Start, client_context: ssl.SSLContext, lang: Lang
) -> None:
    server = smtp(security="starttls")

    delivery, state = _channel(server, client_context).deliver(NEW, BEFORE, NOW, lang)

    assert delivery == Delivery(Channel.SMTP, DeliveryOutcome.SENT)
    assert state == AFTER
    # AUTH only after the second EHLO, which only comes over TLS: the positive control of the
    # tests that refuse a session before it.
    assert server.verbs == STARTTLS_SESSION
    assert server.envelopes == [(SENDER, RECIPIENTS)]
    [raw] = server.messages
    message = _read_back(raw)
    assert message.get_content_type() == "text/plain"
    assert message.get_content_charset() == "utf-8"
    # SMTP's line breaks are CRLF; the text is the body, line for line.
    assert message.get_content().replace("\r\n", "\n") == mail_body(NEW, NOW, lang)
    assert message["From"] == SENDER
    assert message["To"] == ", ".join(RECIPIENTS)
    assert message["Subject"] == mail_subject(NEW, lang)
    assert parsedate_to_datetime(message["Date"]) == NOW
    assert message["Message-ID"].endswith("@example.com>")
    # 7-bit on the wire, so a server without 8BITMIME takes it too.
    assert raw.isascii()


def test_a_message_over_implicit_tls_signs_in_at_once(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    server = smtp(security="tls")

    delivery, state = _channel(server, client_context).deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery == Delivery(Channel.SMTP, DeliveryOutcome.SENT)
    assert state == AFTER
    assert server.verbs == ["EHLO", "AUTH", "MAIL", "RCPT", "RCPT", "DATA", "QUIT"]
    assert len(server.messages) == 1


@pytest.mark.parametrize("mechanism", ["PLAIN", "LOGIN"])
def test_each_mechanism_the_server_offers_signs_in(
    smtp: Start, client_context: ssl.SSLContext, mechanism: str
) -> None:
    server = smtp(mechanisms=(mechanism,))

    delivery, _ = _channel(server, client_context).deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery.outcome is DeliveryOutcome.SENT
    assert any(line.upper().startswith(f"AUTH {mechanism}") for line in server.commands)
    # The control of `_no_secret`: a session that signed in sent the credentials in base64.
    own = SECRET_FORMS[4] if mechanism == "PLAIN" else SECRET_FORMS[2]
    assert own in _secrets_sent(server)


def test_a_plan_without_events_opens_no_session(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    server = smtp()

    delivery, state = _channel(server, client_context).deliver(QUIET, BEFORE, NOW, Lang.EN)

    assert delivery == Delivery(Channel.SMTP, DeliveryOutcome.UNCHANGED)
    assert state == AFTER
    assert server.commands == []


def test_the_machine_s_own_name_is_never_looked_up(
    smtp: Start, client_context: ssl.SSLContext, network_guard: NetworkGuard
) -> None:
    server = smtp()

    delivery, _ = _channel(server, client_context).deliver(NEW, BEFORE, NOW, Lang.EN)

    # The guard refuses any other lookup, so the session would have failed with an
    # AssertionError; the record shows the only name used.
    assert delivery.outcome is DeliveryOutcome.SENT
    assert set(network_guard.lookups) == {server.host}
    assert server.commands[0] == "ehlo localhost"


# ---------------------------------------------------------------------------
# No credential before TLS
# ---------------------------------------------------------------------------


def test_a_server_without_starttls_is_left_before_anything_secret_is_sent(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    # The server still offers AUTH in clear, as one whose STARTTLS was stripped would.
    server = smtp(offer_starttls=False)

    delivery, state = _channel(server, client_context).deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery == Delivery(
        Channel.SMTP,
        DeliveryOutcome.FAILED,
        "the SMTP server does not offer STARTTLS, so the user name was not sent",
    )
    assert state == BEFORE
    assert server.verbs == ["EHLO"]
    _no_secret(server)


@pytest.mark.parametrize("security", ["starttls", "tls"])
def test_a_server_whose_certificate_is_not_trusted_is_left_before_anything_secret_is_sent(
    smtp: Start, security: str
) -> None:
    server = smtp(security=security)
    # The context of the check without the test CA: the server's leaf does not verify.
    channel = _channel(server, create_context())

    delivery, state = channel.deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery.outcome is DeliveryOutcome.FAILED
    assert delivery.message is not None
    assert delivery.message.startswith(
        "the SMTP server could not be reached: the TLS connection failed ("
    )
    assert "CERTIFICATE_VERIFY_FAILED" in delivery.message
    assert state == BEFORE
    _no_secret(server)


def test_a_wrong_password_fails_with_the_server_s_reply_and_not_the_password(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    server = smtp()
    channel = _channel(server, client_context, password="another-password-entirely")

    delivery, state = channel.deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery == Delivery(
        Channel.SMTP,
        DeliveryOutcome.FAILED,
        "the SMTP server refused the user name or the password "
        "(535 5.7.8 Authentication credentials invalid)",
    )
    assert state == BEFORE
    assert server.messages == []


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        (
            {"behaviour": "busy"},
            "the SMTP server answered 554 (5.3.2 localhost Service not available)",
        ),
        ({"behaviour": "hangup"}, "the SMTP server closed the connection"),
        (
            {"refuse": frozenset({SENDER})},
            "the SMTP server refused the sender (553 5.7.1 <tlsvigil@example.com>: "
            "Sender address rejected)",
        ),
    ],
    ids=["busy", "hangup", "sender"],
)
def test_a_server_that_turns_the_session_down_fails_with_its_reply(
    smtp: Start, client_context: ssl.SSLContext, settings: dict[str, object], message: str
) -> None:
    server = smtp(**settings)

    delivery, state = _channel(server, client_context).deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery == Delivery(Channel.SMTP, DeliveryOutcome.FAILED, message)
    assert state == BEFORE
    assert server.messages == []


# ---------------------------------------------------------------------------
# The bounds of the session (ADR-6)
# ---------------------------------------------------------------------------


def test_a_silent_server_is_bounded_by_the_deadline(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    server = smtp(behaviour="silent")
    started = time.monotonic()

    delivery, state = _channel(server, client_context, timeout=0.3).deliver(
        NEW, BEFORE, NOW, Lang.EN
    )

    assert time.monotonic() - started < 2
    assert delivery.message is not None
    assert delivery.message.startswith(
        "the SMTP server could not be reached: the server did not answer within the timeout"
    )
    assert state == BEFORE


def test_a_reply_that_never_ends_is_refused_at_the_line_cap(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    server = smtp(behaviour="endless")
    started = time.monotonic()

    # Without the cap, the deadline would end the session instead, with another message.
    delivery, state = _channel(server, client_context, timeout=3.0).deliver(
        NEW, BEFORE, NOW, Lang.EN
    )

    assert time.monotonic() - started < 3
    assert delivery == Delivery(
        Channel.SMTP,
        DeliveryOutcome.FAILED,
        "the SMTP server sent a reply longer than 100 lines",
    )
    assert state == BEFORE


@pytest.mark.parametrize(("padding", "sent"), [(98, True), (99, False)])
def test_a_reply_of_100_lines_is_read_and_one_of_101_is_refused(
    smtp: Start, client_context: ssl.SSLContext, padding: int, sent: bool
) -> None:
    # Over TLS the EHLO reply is the name, the padding and AUTH: 100 lines, then 101.
    server = smtp(security="tls", padding=padding)

    delivery, _ = _channel(server, client_context).deliver(NEW, BEFORE, NOW, Lang.EN)

    if sent:
        assert delivery == Delivery(Channel.SMTP, DeliveryOutcome.SENT)
    else:
        assert delivery.message == "the SMTP server sent a reply longer than 100 lines"


@pytest.mark.parametrize(
    ("greeting", "message"),
    [
        (b"220 " + b"x" * 8186 + b"\r\n", None),
        (b"220 " + b"x" * 8187 + b"\r\n", "the SMTP server answered 500 (Line too long.)"),
        (b"220 " + b"x" * 20_000, "the SMTP server answered 500 (Line too long.)"),
    ],
    ids=["8192-bytes", "8193-bytes", "no-line-break"],
)
def test_a_reply_line_is_read_up_to_8192_bytes(
    smtp: Start, client_context: ssl.SSLContext, greeting: bytes, message: str | None
) -> None:
    # The longest line counts its line break, as smtplib's own limit does; a line that never
    # ends is refused at the cap, not left to the deadline.
    server = smtp(greeting=greeting)

    delivery, _ = _channel(server, client_context, timeout=3.0).deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery.message == message


def test_a_reply_with_a_broken_code_ends_at_that_line(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    # The line says a continuation follows, but no reply code can be read: nothing more is read,
    # so the session ends at once instead of waiting for the deadline.
    server = smtp(greeting=b"2x0-first line\r\n")
    started = time.monotonic()

    delivery, state = _channel(server, client_context, timeout=3.0).deliver(
        NEW, BEFORE, NOW, Lang.EN
    )

    assert time.monotonic() - started < 2
    assert delivery == Delivery(
        Channel.SMTP, DeliveryOutcome.FAILED, "the SMTP server answered -1 (first line)"
    )
    assert state == BEFORE


def test_a_reset_connection_is_a_closed_connection(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    server = smtp(behaviour="reset")

    delivery, state = _channel(server, client_context).deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery == Delivery(
        Channel.SMTP, DeliveryOutcome.FAILED, "the SMTP server closed the connection"
    )
    assert state == BEFORE


def test_a_goodbye_left_unanswered_changes_nothing(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    server = smtp(behaviour="noquit")

    delivery, state = _channel(server, client_context).deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery == Delivery(Channel.SMTP, DeliveryOutcome.SENT)
    assert state == AFTER
    assert server.verbs[-1] == "QUIT"
    assert len(server.messages) == 1


class _ScriptedDeadline:
    """
    A deadline whose time left is a script: the values given, then the deadline passed.

    It stands for :class:`~tlsvigil.https.Deadline`, of which the session calls
    ``remaining`` and the connection reads ``at``; it does not subclass it, since a frozen
    dataclass with slots cannot be subclassed with a constructor of its own on every Python the
    project supports. :func:`_script` stops the clock of :mod:`tlsvigil.https` at ``0``, so the
    time left the connection counts from ``at`` is the value of the script itself.

    Attributes:
        given (list[float]): The values :meth:`remaining` returned, in order.
    """

    def __init__(self, values: list[float]) -> None:
        """
        Keep the values to give.

        Args:
            values (list[float]): The time left at each call, in order.
        """
        self._values = values
        self.given: list[float] = []

    def remaining(self) -> float:
        """
        Give the next value of the script, or fail once it ran out.

        Returns:
            float: The time left.

        Raises:
            https.RequestError: Once every value was given, as a deadline that passed.
        """
        if not self._values:
            raise https.RequestError("timeout", "the request took longer than 5.0 s")
        self.given.append(self._values.pop(0))
        return self.given[-1]

    @property
    def at(self) -> float:
        """
        Give the moment of the deadline on the stopped clock: the next value of the script.

        Returns:
            float: The next value, or ``0``, a deadline that has passed, once they ran out.
        """
        return self.remaining() if self._values else 0.0


def _script(monkeypatch: pytest.MonkeyPatch, values: list[float]) -> _ScriptedDeadline:
    """
    Give every session a scripted deadline, on a clock stopped at ``0``.

    Args:
        monkeypatch (pytest.MonkeyPatch): Undoes the replacements when the test ends.
        values (list[float]): The time left at each look at the deadline, in order.

    Returns:
        _ScriptedDeadline: The deadline the session gets.
    """
    deadline = _ScriptedDeadline(values)
    monkeypatch.setattr(https, "deadline_after", lambda timeout: deadline)
    monkeypatch.setattr(https, "time", SimpleNamespace(monotonic=lambda: 0.0))
    return deadline


class _Chunks(io.RawIOBase):
    """
    A raw stream that gives one chunk per read, as a socket gives what has arrived so far.

    Attributes:
        seen (list[int]): How many times the deadline had been asked at each read.
    """

    def __init__(self, chunks: list[bytes], deadline: _ScriptedDeadline) -> None:
        """
        Keep the chunks to give.

        Args:
            chunks (list[bytes]): What each read gives, in order; then the end of the stream.
            deadline (_ScriptedDeadline): The deadline of the session, to see it asked first.
        """
        self._chunks = chunks
        self._deadline = deadline
        self.seen: list[int] = []

    def readable(self) -> bool:
        """
        Tell that the stream can be read.

        Returns:
            bool: Always ``True``.
        """
        return True

    def readinto(self, buffer: Buffer) -> int:
        """
        Give the next chunk, or nothing once they ran out.

        Args:
            buffer (Buffer): Where to write it; larger than any chunk of the tests.

        Returns:
            int: The length of the chunk.
        """
        self.seen.append(len(self._deadline.given))
        chunk = self._chunks.pop(0) if self._chunks else b""
        memoryview(buffer).cast("B")[: len(chunk)] = chunk
        return len(chunk)


@pytest.mark.parametrize(
    ("chunks", "lines"),
    [
        ([b"220 o", b"k\r\n"], [b"220 ok\r\n"]),
        ([b"220 ok\r", b"\n250 next\r\n"], [b"220 ok\r\n", b"250 next\r\n"]),
        ([b"220 " + b"x" * 8188, b"\r\n"], [b"220 " + b"x" * 8188 + b"\r", b"\n"]),
        ([b"220 par"], [b"220 par"]),
    ],
    ids=["split", "line-break-first", "cap-between-reads", "ended"],
)
def test_a_line_is_read_across_reads_of_the_socket_up_to_the_cap(
    chunks: list[bytes], lines: list[bytes]
) -> None:
    # One read of the socket per round, with the time left set before each: a line split over
    # reads is joined, a line break at the start of a read ends the line before it, and the
    # line stops at 8,193 bytes even when 8,192 came in one read (getreply refuses it then).
    deadline = _ScriptedDeadline([5.0] * 20)
    raw = _Chunks(chunks, deadline)
    session = mail._Bounded.__new__(mail._Bounded)
    session.deadline = deadline  # type: ignore[assignment]  # it reads only `remaining`
    session.sock = None
    session.file = io.BufferedReader(raw, buffer_size=16_384)

    read = []
    while line := session._readline():
        read.append(line)

    assert read == lines
    # Every read of the stream came after one more look at the deadline than the read before.
    assert raw.seen and raw.seen[0] >= 1
    assert all(later > earlier for earlier, later in zip(raw.seen, raw.seen[1:], strict=False))


@pytest.mark.parametrize("security", ["starttls", "tls"])
def test_the_time_left_is_set_before_the_connection_and_each_line(
    smtp: Start,
    client_context: ssl.SSLContext,
    monkeypatch: pytest.MonkeyPatch,
    security: str,
) -> None:
    server = smtp(security=security)
    deadline = _script(monkeypatch, [5.0 - index / 100 for index in range(200)])
    timeouts: list[float | None] = []
    settimeout = socket.socket.settimeout

    def recording(sock: socket.socket, value: float | None) -> None:
        """
        Record a timeout of the client's socket, and set it.

        Args:
            sock (socket.socket): The socket.
            value (float | None): The timeout.
        """
        # The server's sockets, in its own threads, set a timeout of their own.
        if threading.current_thread() is threading.main_thread():
            timeouts.append(value)
        settimeout(sock, value)

    monkeypatch.setattr(socket.socket, "settimeout", recording)

    delivery, _ = _channel(server, client_context).deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery.outcome is DeliveryOutcome.SENT
    # The first value is the timeout smtplib keeps and never uses; the connection takes the next
    # two (before and after it connects) and every read or write the next one: each of those
    # became a socket timeout of the client, and no other value did.
    assert len(deadline.given) > 10
    assert set(timeouts) == set(deadline.given[1:])


@pytest.mark.parametrize("security", ["starttls", "tls"])
def test_a_deadline_that_passes_between_two_lines_ends_the_session(
    smtp: Start,
    client_context: ssl.SSLContext,
    monkeypatch: pytest.MonkeyPatch,
    security: str,
) -> None:
    # Time for the session to start and connect (the timeout smtplib keeps, then a look before
    # and after the connection): the deadline has passed when the greeting is read.
    server = smtp(security=security)
    _script(monkeypatch, [5.0, 5.0, 5.0])

    delivery, state = _channel(server, client_context).deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery == Delivery(
        Channel.SMTP,
        DeliveryOutcome.FAILED,
        "the SMTP server could not be reached: the server did not answer within the timeout "
        "(the request took longer than 5.0 s)",
    )
    assert state == BEFORE
    _no_secret(server)


def test_a_reply_that_drips_lines_is_bounded_by_the_deadline_of_the_whole_session(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    # Each line comes well inside the timeout, so only the time left before each line, not a
    # timeout per read, ends the session before the line cap does (100 lines take 5 s).
    server = smtp(behaviour="endless", interval=0.05)
    started = time.monotonic()

    delivery, _ = _channel(server, client_context, timeout=0.4).deliver(NEW, BEFORE, NOW, Lang.EN)

    assert time.monotonic() - started < 2
    assert delivery.message is not None
    assert delivery.message.startswith(
        "the SMTP server could not be reached: the server did not answer within the timeout"
    )


def test_a_line_that_drips_bytes_is_bounded_by_the_deadline_of_the_whole_session(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    # Each byte comes well inside the timeout, so only the time left before each read of the
    # socket, not before each line, ends the session: the greeting alone takes 5 s.
    server = smtp(behaviour="drip", interval=0.05, greeting=b"220 " + b"x" * 96 + b"\r\n")
    started = time.monotonic()

    delivery, state = _channel(server, client_context, timeout=0.4).deliver(
        NEW, BEFORE, NOW, Lang.EN
    )

    assert time.monotonic() - started < 2
    assert delivery.message is not None
    assert delivery.message.startswith(
        "the SMTP server could not be reached: the server did not answer within the timeout"
    )
    assert state == BEFORE
    _no_secret(server)


def test_a_closed_port_is_refused(client_context: ssl.SSLContext) -> None:
    # A port that was free a moment ago; nothing listens on it now. The timeout is 5 seconds,
    # because a refused connection on the Windows loopback takes about two.
    with socket.create_server(("127.0.0.1", 0)) as probe:
        port = int(probe.getsockname()[1])
    settings = SmtpSettings(
        SmtpServer("127.0.0.1", port, SmtpSecurity.STARTTLS), USERNAME, PASSWORD, SENDER, RECIPIENTS
    )

    delivery, state = MailChannel(settings, timeout=5.0, context=client_context).deliver(
        NEW, BEFORE, NOW, Lang.EN
    )

    assert delivery.message is not None
    assert delivery.message.startswith(
        "the SMTP server could not be reached: the server refused the connection"
    )
    assert state == BEFORE


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (
            socket.gaierror(11001, "getaddrinfo failed"),
            "the SMTP server could not be reached: the name of the server does not resolve "
            "([Errno 11001] getaddrinfo failed)",
        ),
        (
            ConnectionRefusedError(111, "refused"),
            "the SMTP server could not be reached: the server refused the connection "
            "([Errno 111] refused)",
        ),
        (
            TimeoutError("timed out"),
            "the SMTP server could not be reached: the server did not answer within the timeout "
            "(timed out)",
        ),
        (
            ssl.SSLError(1, "handshake"),
            "the SMTP server could not be reached: the TLS connection failed (handshake)",
        ),
        (
            OSError(22, "invalid argument"),
            "the SMTP server could not be reached: an unexpected failure "
            "([Errno 22] invalid argument)",
        ),
        (OSError(), "the SMTP server could not be reached: an unexpected failure"),
        (
            OSError("odd\x1b[31m\n" + "y" * 300),
            "the SMTP server could not be reached: an unexpected failure "
            "(" + ("odd\\x1b[31m\\n" + "y" * 300)[:200] + ")",
        ),
    ],
    ids=["dns", "refused", "timeout", "tls", "other", "no-text", "escaped-and-cut"],
)
def test_each_failure_to_connect_is_named_by_its_kind(
    client_context: ssl.SSLContext,
    monkeypatch: pytest.MonkeyPatch,
    error: OSError,
    message: str,
) -> None:
    def failing(*args: object, **kwargs: object) -> socket.socket:
        """
        Fail as the connection would.

        Args:
            *args (object): Unused.
            **kwargs (object): Unused.

        Raises:
            OSError: The error of the case.
        """
        raise error

    monkeypatch.setattr(https, "open_connection", failing)
    settings = SmtpSettings(
        SmtpServer("127.0.0.1", 25, SmtpSecurity.STARTTLS), USERNAME, PASSWORD, SENDER, RECIPIENTS
    )

    delivery, state = MailChannel(settings, timeout=5.0, context=client_context).deliver(
        NEW, BEFORE, NOW, Lang.EN
    )

    assert delivery == Delivery(Channel.SMTP, DeliveryOutcome.FAILED, message)
    assert state == BEFORE


@pytest.mark.parametrize("security", [SmtpSecurity.STARTTLS, SmtpSecurity.TLS])
def test_the_addresses_of_the_server_share_the_deadline_of_the_session(
    slow_addresses: list[float | None], client_context: ssl.SSLContext, security: SmtpSecurity
) -> None:
    # Three addresses: the first refuses after 1 s, the second uses all the time it is given, and
    # the third is never tried, since none is left (smtplib alone gives each the whole 5 s).
    settings = SmtpSettings(
        SmtpServer("127.0.0.1", 587, security), USERNAME, PASSWORD, SENDER, RECIPIENTS
    )

    delivery, state = MailChannel(settings, timeout=5.0, context=client_context).deliver(
        NEW, BEFORE, NOW, Lang.EN
    )

    assert delivery == Delivery(
        Channel.SMTP,
        DeliveryOutcome.FAILED,
        "the SMTP server could not be reached: the server did not answer within the timeout "
        "(timed out)",
    )
    assert slow_addresses == [5.0, 4.0]
    assert state == BEFORE


def test_an_auth_challenge_that_is_not_base64_fails_the_delivery_only(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    # LOGIN sends the user name at once, then reads the password prompt as base64.
    server = smtp(mechanisms=("LOGIN",), behaviour="garbled")

    delivery, state = _channel(server, client_context).deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery == Delivery(
        Channel.SMTP,
        DeliveryOutcome.FAILED,
        "the SMTP server sent a reply TLSVigil cannot read",
    )
    assert state == BEFORE
    # The prompt was read: the user name went with AUTH, the password never did.
    assert server.verbs[-1] == "AUTH"
    assert _secrets_sent(server) == [_b64(USERNAME)]


def test_a_session_failure_of_smtplib_names_the_session(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    # AUTH offered with no mechanism: smtplib gives up with a plain SMTPException.
    server = smtp(mechanisms=())

    delivery, state = _channel(server, client_context).deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery == Delivery(
        Channel.SMTP,
        DeliveryOutcome.FAILED,
        "the SMTP session failed (No suitable authentication method found.)",
    )
    assert state == BEFORE


def test_the_default_context_is_the_one_of_every_check(
    smtp: Start, client_context: ssl.SSLContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[ssl.SSLContext] = []

    def context() -> ssl.SSLContext:
        """
        Stand for create_context, with the test CA trusted.

        Returns:
            ssl.SSLContext: The client context of the tests.
        """
        made.append(client_context)
        return client_context

    monkeypatch.setattr(mail, "create_context", context)
    settings = _channel(smtp(), client_context).settings

    delivery, _ = MailChannel(settings, timeout=5.0).deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery.outcome is DeliveryOutcome.SENT
    assert made == [client_context]


# ---------------------------------------------------------------------------
# Recipients and headers
# ---------------------------------------------------------------------------


def test_a_refused_recipient_is_counted_never_named_and_the_others_are_told(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    server = smtp(refuse=frozenset({RECIPIENTS[1]}))

    delivery, state = _channel(server, client_context).deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery == Delivery(
        Channel.SMTP, DeliveryOutcome.FAILED, "the SMTP server refused 1 recipient"
    )
    # The first recipient got it: told once, so the next run does not send it again.
    assert state == AFTER
    assert server.envelopes == [(SENDER, RECIPIENTS[:1])]


def test_every_recipient_refused_fails_and_keeps_the_old_part(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    server = smtp(refuse=frozenset(RECIPIENTS))

    delivery, state = _channel(server, client_context).deliver(NEW, BEFORE, NOW, Lang.PT_BR)

    assert delivery == Delivery(
        Channel.SMTP, DeliveryOutcome.FAILED, "o servidor SMTP recusou 2 destinatários"
    )
    assert state == BEFORE
    assert server.messages == []
    assert not any(address in str(delivery.message) for address in RECIPIENTS)


def test_a_header_value_with_a_line_break_is_refused_before_any_connection(
    smtp: Start, client_context: ssl.SSLContext
) -> None:
    server = smtp()
    channel = _channel(server, client_context, sender=SENDER + "\r\nBcc: spy@example.net")

    delivery, state = channel.deliver(NEW, BEFORE, NOW, Lang.EN)

    assert delivery == Delivery(
        Channel.SMTP,
        DeliveryOutcome.FAILED,
        "a header of the e-mail would hold a line break, so nothing was sent",
    )
    assert state == BEFORE
    assert server.commands == []
