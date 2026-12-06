"""
Certificate check: the result type, the context, the check and the classification (spec 002).

A check opens one verified TLS handshake to ``host:port`` and turns every way it can end into a
:class:`CertificateResult` value: a verified certificate with its days left, an ``invalid`` one
with the reason of the failed verification, or an ``error`` when the host could not be checked
(ADR-1). The warning threshold stays out of the network code: :func:`classify` applies it to a
result afterwards.

The date comes from a verified chain only. A failed verification is itself the finding, and the
check never retries without verification to read the date (RF-03).
"""

from __future__ import annotations

import ipaddress
import math
import socket
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from tlsvigil.https import cap_message, deadline_after, exception_message, open_connection

__all__ = [
    "CertificateResult",
    "ErrorKind",
    "HostProblem",
    "InvalidHost",
    "InvalidReason",
    "Outcome",
    "Status",
    "check_certificate",
    "classify",
    "create_context",
    "validate_host",
]


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------


class Outcome(StrEnum):
    """
    What the handshake gave.

    Attributes:
        VERIFIED (str): The chain and the name verified; the result carries the days left.
        INVALID (str): The verification failed; the result carries the reason.
        ERROR (str): The host could not be checked; the result carries the kind of failure.
    """

    VERIFIED = "verified"
    INVALID = "invalid"
    ERROR = "error"


class Status(StrEnum):
    """
    What :func:`classify` gives for a result and a threshold (RF-02).

    Attributes:
        OK (str): Verified, with the threshold's number of days left or more.
        EXPIRING (str): Verified, with fewer days left than the threshold.
        INVALID (str): The verification failed, whatever the threshold.
        ERROR (str): The host could not be checked, whatever the threshold.
    """

    OK = "ok"
    EXPIRING = "expiring"
    INVALID = "invalid"
    ERROR = "error"


class InvalidReason(StrEnum):
    """
    Why the verification failed, read from the OpenSSL verification code (RF-03, ADR-3).

    Attributes:
        EXPIRED (str): The validity period of a certificate in the chain has ended.
        NOT_YET_VALID (str): The validity period has not started.
        HOSTNAME_MISMATCH (str): The certificate does not name the host that was checked.
        UNTRUSTED (str): The chain does not lead to a trusted root (self-signed, unknown CA,
            missing intermediate).
        OTHER (str): Any other verification code.
    """

    EXPIRED = "expired"
    NOT_YET_VALID = "not_yet_valid"
    HOSTNAME_MISMATCH = "hostname_mismatch"
    UNTRUSTED = "untrusted"
    OTHER = "other"


class ErrorKind(StrEnum):
    """
    Why the host could not be checked (RF-04).

    Attributes:
        DNS (str): The name did not resolve.
        REFUSED (str): The connection was refused.
        TIMEOUT (str): The connection or the handshake did not finish within the timeout.
        TLS (str): The handshake failed for a reason other than the verification.
        OTHER (str): Any other failure.
    """

    DNS = "dns"
    REFUSED = "refused"
    TIMEOUT = "timeout"
    TLS = "tls"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class CertificateResult:
    """
    The outcome of one certificate check.

    The enum values are the strings the JSON output prints, so no mapping is needed there. The
    result is frozen: later stages read it and never change it.

    Attributes:
        host (str): The host that was checked, as given.
        port (int): The TCP port that was checked.
        checked_at (datetime): Aware, in UTC: the time the days left are counted from.
        outcome (Outcome): What the handshake gave.
        not_after (datetime | None): The expiry date, in UTC; ``VERIFIED`` only.
        days_left (int | None): Whole days until ``not_after``, rounded down and never negative;
            ``VERIFIED`` only.
        issuer_organization (str | None): The issuer's first organization name, as read.
        issuer_common_name (str | None): The issuer's first common name, as read.
        reason (InvalidReason | None): Why the verification failed; ``INVALID`` only.
        error_kind (ErrorKind | None): Why the host could not be checked; ``ERROR`` only.
        message (str | None): The library's text, as read and cut at ``https.MESSAGE_CAP``;
            ``INVALID`` and ``ERROR``.
    """

    host: str
    port: int
    checked_at: datetime
    outcome: Outcome
    not_after: datetime | None = None
    days_left: int | None = None
    issuer_organization: str | None = None
    issuer_common_name: str | None = None
    reason: InvalidReason | None = None
    error_kind: ErrorKind | None = None
    message: str | None = None


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------


# A host is a name or an IP address, never a URL, a path, a bracketed address or user info.
_FORBIDDEN_IN_HOST = frozenset("/[]@")


class HostProblem(StrEnum):
    """
    Which rule a host or a port broke (RF-06; spec 004, ADR-2).

    The configuration maps each member to a translated sentence, so a rule lives here once.

    Attributes:
        EMPTY (str): The host is not a string, or is empty.
        WHITESPACE (str): The host contains whitespace.
        URL_OR_PATH (str): The host contains ``/``, ``[``, ``]`` or ``@``: a URL, a path, a
            bracketed address or user information.
        PORT_IN_HOST (str): The host contains ``:`` and is not an IPv6 address.
        NOT_A_NAME (str): The host holds a character that cannot be printed, or a label the
            resolver and the SNI name cannot encode: an empty label (``a..b``, ``.``) or one
            longer than 63 characters.
        PORT (str): The port is not an integer from ``1`` to ``65535``.
    """

    EMPTY = "empty"
    WHITESPACE = "whitespace"
    URL_OR_PATH = "url_or_path"
    PORT_IN_HOST = "port_in_host"
    NOT_A_NAME = "not_a_name"
    PORT = "port"


class InvalidHost(ValueError):
    """
    A host or a port the check refuses (RF-06).

    A subclass of :class:`ValueError`, so every caller that catches the base keeps working; the
    message stays the English text of spec 002.

    Attributes:
        code (HostProblem): The rule that was broken.
    """

    def __init__(self, code: HostProblem, message: str) -> None:
        """
        Keep the code beside the message.

        Args:
            code (HostProblem): The rule that was broken.
            message (str): The English text, naming the bad value.
        """
        super().__init__(message)
        self.code = code


def _encodes_as_idna(host: str) -> bool:
    """
    Tell whether the "idna" codec encodes ``host``, as the resolver and the SNI name do.

    Args:
        host (str): The host, already free of whitespace, URL characters and a port.

    Returns:
        bool: ``False`` for an empty label (``a..b``, ``.``) or one of 64 characters or more.
    """
    try:
        host.encode("idna")
    except UnicodeError:
        return False
    return True


def validate_host(host: str, port: int) -> None:
    """
    Refuse a host or a port the check would refuse, without any lookup (RF-06).

    The configuration calls it too (spec 004, ADR-2), so the file accepts exactly the hosts the
    check accepts.

    Args:
        host (str): A DNS name or an IP address, without scheme, path, brackets or port.
        port (int): The TCP port, from ``1`` to ``65535``.

    Raises:
        InvalidHost: Naming the bad value, with the rule as its code.
    """
    if type(host) is not str or not host:
        raise InvalidHost(HostProblem.EMPTY, "host must be a non-empty string")
    if any(char.isspace() for char in host):
        raise InvalidHost(HostProblem.WHITESPACE, f"host must not contain whitespace: {host!r}")
    # "://" is covered by "/": a URL is refused whatever its scheme.
    if any(char in _FORBIDDEN_IN_HOST for char in host):
        raise InvalidHost(
            HostProblem.URL_OR_PATH,
            f"host must be a name or an IP address, not a URL or a path: {host!r}",
        )
    if ":" in host:
        # Only an IPv6 address may contain ":"; "example.com:443" passes the port in the host.
        try:
            ipaddress.ip_address(host)
        except ValueError:
            raise InvalidHost(
                HostProblem.PORT_IN_HOST,
                f"host must not contain a port or a ':' unless it is an IPv6 address: {host!r}",
            ) from None
    # A character that cannot be printed (NUL, a zero-width or a direction mark) would hide what
    # is checked; a host the "idna" codec refuses would raise UnicodeError inside the check.
    if not host.isprintable() or not _encodes_as_idna(host):
        raise InvalidHost(
            HostProblem.NOT_A_NAME,
            f"host must be a name with labels of 1 to 63 characters, or an IP address: {host!r}",
        )

    # `type(...) is` and not isinstance: bool is a subclass of int, and True is not a port.
    if type(port) is not int or not 1 <= port <= 65535:
        raise InvalidHost(HostProblem.PORT, f"port must be an integer from 1 to 65535: {port!r}")


def _validate(host: str, port: int, timeout: float, now: datetime | None) -> None:
    """
    Refuse bad arguments before any socket exists (RF-06).

    Args:
        host (str): A DNS name or an IP address, without scheme, path, brackets or port.
        port (int): The TCP port, from ``1`` to ``65535``.
        timeout (float): Seconds, a finite number greater than ``0``.
        now (datetime | None): The time to count from; when given, it must be aware.

    Raises:
        InvalidHost: For the host or the port, naming the bad value.
        ValueError: For the timeout or ``now``, naming the bad argument.
    """
    validate_host(host, port)

    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError(f"timeout must be a finite number of seconds greater than 0: {timeout!r}")

    # A naive time would make the days left depend on the machine's time zone.
    if now is not None and now.utcoffset() is None:
        raise ValueError(f"now must be an aware datetime: {now!r}")


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------


def create_context() -> ssl.SSLContext:
    """
    Build the client context every check uses (RF-05, RNF-02).

    It starts from :func:`ssl.create_default_context` (the system trust store, ``CERT_REQUIRED``,
    ``check_hostname``) and sets three things explicitly, because the defaults of the running
    Python changed in 3.13 and the verdict must be the same on every supported version (ADR-2).

    Returns:
        ssl.SSLContext: A context that requires TLS 1.2 or newer, verifies the chain as Python
            3.12 does, and matches the host against the subject alternative names only.
    """
    context = ssl.create_default_context()
    # The default since 3.10, pinned so it cannot drift (RF-05).
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    # 3.13 added both to the defaults; STRICT refuses valid leaves without an Authority Key
    # Identifier, and PARTIAL_CHAIN would trust an intermediate as an anchor (ADR-2).
    context.verify_flags &= ~(ssl.VERIFY_X509_STRICT | ssl.VERIFY_X509_PARTIAL_CHAIN)
    # Browsers ignore the subject common name; only the SAN names the host.
    context.hostname_checks_common_name = False
    return context


# ---------------------------------------------------------------------------
# The check
# ---------------------------------------------------------------------------


# The OpenSSL `X509_V_ERR_*` number of a failed verification picks the reason, because the
# message text changes between OpenSSL releases and the number does not (ADR-3). A code missing
# here gives `OTHER`.
_REASON_BY_VERIFY_CODE: dict[int, InvalidReason] = {
    10: InvalidReason.EXPIRED,  # CERT_HAS_EXPIRED, for the leaf or any certificate of the chain
    9: InvalidReason.NOT_YET_VALID,  # CERT_NOT_YET_VALID
    62: InvalidReason.HOSTNAME_MISMATCH,  # HOSTNAME_MISMATCH
    64: InvalidReason.HOSTNAME_MISMATCH,  # IP_ADDRESS_MISMATCH
    2: InvalidReason.UNTRUSTED,  # UNABLE_TO_GET_ISSUER_CERT
    18: InvalidReason.UNTRUSTED,  # DEPTH_ZERO_SELF_SIGNED_CERT
    19: InvalidReason.UNTRUSTED,  # SELF_SIGNED_CERT_IN_CHAIN
    20: InvalidReason.UNTRUSTED,  # UNABLE_TO_GET_ISSUER_CERT_LOCALLY
    21: InvalidReason.UNTRUSTED,  # UNABLE_TO_VERIFY_LEAF_SIGNATURE
}

_ONE_DAY = timedelta(days=1)
# datetime.fromtimestamp stops at the year 3000 on Windows, and a certificate may name 9999.
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _first_issuer_value(issuer: object, key: str) -> str | None:
    """
    Give the first value of ``key`` in an issuer name as :mod:`ssl` decoded it (RNF-03).

    Args:
        issuer (object): The ``issuer`` entry of :meth:`ssl.SSLSocket.getpeercert`: a tuple of
            relative distinguished names, each a tuple of ``(name, value)`` pairs.
        key (str): An attribute name, such as ``organizationName`` or ``commonName``.

    Returns:
        str | None: The value as read, or ``None`` when the issuer has none.
    """
    if not isinstance(issuer, tuple):
        return None
    for rdn in issuer:
        for name, value in rdn:
            if name == key and isinstance(value, str):
                return value
    return None


def check_certificate(
    host: str,
    port: int = 443,
    *,
    timeout: float = 10.0,
    now: datetime | None = None,
    context: ssl.SSLContext | None = None,
) -> CertificateResult:
    """
    Open one verified TLS handshake to ``host:port`` and report what it gave (RF-01, RF-03).

    Every way a check can end comes back as a value: the function raises only for bad
    arguments. One connection is made, to the first address of the name that accepts; nothing
    is retried, nothing is written after the handshake, and both sockets are closed on every
    path.

    Args:
        host (str): A DNS name or an IP address, without scheme, path, brackets or port. It is
            sent as the SNI name and matched against the certificate's alternative names.
        port (int): The TCP port, from ``1`` to ``65535``.
        timeout (float): Seconds for the whole check, the connection to every address tried and
            the handshake, a finite number greater than ``0``; name resolution keeps the system
            resolver's own timeout (ADR-6, deviation 8).
        now (datetime | None): The time to count the days left from, aware; ``None`` means the
            current time. The verification itself always uses the system clock.
        context (ssl.SSLContext | None): The client context; ``None`` means
            :func:`create_context`. The tests pass one that also trusts their own CA (ADR-7).

    Returns:
        CertificateResult: ``VERIFIED`` with the expiry and the days left, ``INVALID`` with the
            reason of the failed verification, or ``ERROR`` with the kind of failure.

    Raises:
        ValueError: When an argument is bad; no socket exists yet then (RF-06). A bad host or
            port raises the subclass :class:`InvalidHost`.
    """
    _validate(host, port, timeout, now)
    checked_at = datetime.now(UTC) if now is None else now.astimezone(UTC)
    if context is None:
        context = create_context()

    def error(kind: ErrorKind, exc: BaseException) -> CertificateResult:
        """Build the result of a host that could not be checked."""
        return CertificateResult(
            host, port, checked_at, Outcome.ERROR, error_kind=kind, message=exception_message(exc)
        )

    try:
        # Every address tried and the handshake share one deadline (deviation 8); the socket
        # comes back with the time left as its timeout.
        sock = open_connection(host, port, deadline_after(timeout))
    except socket.gaierror as exc:
        return error(ErrorKind.DNS, exc)
    except ConnectionRefusedError as exc:
        return error(ErrorKind.REFUSED, exc)
    except TimeoutError as exc:
        return error(ErrorKind.TIMEOUT, exc)
    except OSError as exc:
        return error(ErrorKind.OTHER, exc)

    with sock:
        try:
            # The handshake runs inside wrap_socket, bounded as a whole by the socket's timeout.
            with context.wrap_socket(sock, server_hostname=host) as tls:
                cert = tls.getpeercert()
        except ssl.SSLCertVerificationError as exc:
            return CertificateResult(
                host,
                port,
                checked_at,
                Outcome.INVALID,
                reason=_REASON_BY_VERIFY_CODE.get(exc.verify_code, InvalidReason.OTHER),
                message=(
                    cap_message(exc.verify_message)
                    if exc.verify_message
                    else exception_message(exc)
                ),
            )
        except TimeoutError as exc:
            return error(ErrorKind.TIMEOUT, exc)
        except OSError as exc:  # ssl.SSLError is an OSError: a protocol or version failure
            return error(ErrorKind.TLS, exc)

    not_after_text = cert.get("notAfter") if cert else None
    if cert is None or not isinstance(not_after_text, str):
        # A verified handshake carries the expiry; a peer certificate without one is reported,
        # never guessed.
        return error(ErrorKind.OTHER, ValueError("the certificate carries no expiry date"))
    not_after = _EPOCH + timedelta(seconds=ssl.cert_time_to_seconds(not_after_text))
    issuer = cert.get("issuer")
    return CertificateResult(
        host,
        port,
        checked_at,
        Outcome.VERIFIED,
        not_after=not_after,
        # Rounded down, so the last 24 hours read as 0; the max only matters when `now` is later
        # than an expiry the system clock still accepts (RF-01).
        days_left=max(0, (not_after - checked_at) // _ONE_DAY),
        issuer_organization=_first_issuer_value(issuer, "organizationName"),
        issuer_common_name=_first_issuer_value(issuer, "commonName"),
    )


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def classify(result: CertificateResult, warn_days: int) -> Status:
    """
    Apply a warning threshold to a result (RF-02).

    Args:
        result (CertificateResult): The result of a check.
        warn_days (int): Warn when fewer days than this are left; ``0`` never warns by date.

    Returns:
        Status: ``INVALID`` or ``ERROR`` for those outcomes, whatever the threshold; for a
            verified result, ``EXPIRING`` when ``days_left < warn_days`` and ``OK`` otherwise.

    Raises:
        ValueError: When ``warn_days`` is not an integer or is negative, or when a verified
            result carries no days left.
    """
    # `type(...) is` and not isinstance: bool is a subclass of int.
    if type(warn_days) is not int or warn_days < 0:
        raise ValueError(f"warn_days must be an integer, 0 or more: {warn_days!r}")
    if result.outcome is Outcome.INVALID:
        return Status.INVALID
    if result.outcome is Outcome.ERROR:
        return Status.ERROR
    if result.days_left is None:
        raise ValueError("a verified result must carry its days left")
    return Status.EXPIRING if result.days_left < warn_days else Status.OK
