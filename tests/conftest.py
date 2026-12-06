"""
Shared fixtures of the test suite: the network guard, the test CA and the local test servers.

No test reaches a real network (``specs/README.md``, "How a spec is tested"): the autouse
``network_guard`` installs :mod:`network_guard` for every test. The certificates are made during
the test with ``trustme`` (spec 002, ADR-4), ``serve`` starts a :class:`~tls_server.LocalServer`
on ``127.0.0.1`` for one of them, and ``client_context`` is the context of the check with the test
CA added as a trust anchor. ``https_server`` is a :class:`~http_server.LocalHTTPServer` on
``127.0.0.1`` with a leaf from the same CA, the registry and bootstrap host of the RDAP tests
(spec 003, ADR-7). ``slow_addresses`` gives every name three addresses that fail slowly on a fake
clock, so a test can see a deadline shared by the addresses of a name.
"""

from __future__ import annotations

import itertools
import socket
import ssl
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

import pytest
import trustme

from certs import PemLeaf
from http_server import LocalHTTPServer
from network_guard import NetworkGuard, install
from tls_server import LocalServer
from tlsvigil import https
from tlsvigil.certificate import create_context

# What `serve` accepts: a trustme leaf, or one of the certificates of `certs.py`.
Leaf = trustme.LeafCert | PemLeaf


# ---------------------------------------------------------------------------
# Network guard
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def network_guard(monkeypatch: pytest.MonkeyPatch) -> NetworkGuard:
    """
    Refuse, for the whole test, any lookup or connection outside the loopback interface.

    Args:
        monkeypatch (pytest.MonkeyPatch): Undoes the wrappers when the test ends.

    Returns:
        NetworkGuard: The record of the lookups and connections the test made; a test asks for
            this fixture by name to assert on it.
    """
    return install(monkeypatch)


# ---------------------------------------------------------------------------
# Test CA and local TLS server
# ---------------------------------------------------------------------------


@pytest.fixture
def ca() -> trustme.CA:
    """
    Make a fresh certificate authority for one test.

    Returns:
        trustme.CA: A root CA no system trust store knows; a client trusts it only when the
            test adds it (``ca.configure_trust(context)``).
    """
    return trustme.CA()


@pytest.fixture
def client_context(ca: trustme.CA) -> ssl.SSLContext:
    """
    Build the context the check uses, trusting the test CA as well.

    Args:
        ca (trustme.CA): The test's CA, added as one more trust anchor.

    Returns:
        ssl.SSLContext: :func:`~tlsvigil.certificate.create_context` with ``ca`` trusted, so
            the tests run the real settings of the check (spec 002, ADR-7).
    """
    context = create_context()
    ca.configure_trust(context)
    return context


def _pem_files(leaf: Leaf, *, full_chain: bool, directory: Path) -> tuple[Path, Path]:
    """
    Write the certificate chain and the private key of ``leaf`` to two PEM files.

    Args:
        leaf (Leaf): The certificate to serve.
        full_chain (bool): ``True`` to write the leaf and its intermediates, ``False`` for the
            leaf alone (a server that forgets its intermediate).
        directory (Path): Where to write the files.

    Returns:
        tuple[Path, Path]: The certificate file and the key file.
    """
    if isinstance(leaf, PemLeaf):
        chain = leaf.chain_pem if full_chain else leaf.chain_pem[:1]
        key = leaf.private_key_pem
    else:
        blobs = leaf.cert_chain_pems if full_chain else leaf.cert_chain_pems[:1]
        chain = [blob.bytes() for blob in blobs]
        key = leaf.private_key_pem.bytes()
    cert_file = directory / "chain.pem"
    key_file = directory / "key.pem"
    cert_file.write_bytes(b"".join(chain))
    key_file.write_bytes(key)
    return cert_file, key_file


@pytest.fixture
def serve(tmp_path: Path) -> Iterator[Callable[..., LocalServer]]:
    """
    Start local TLS servers for the test, and stop them when it ends.

    Args:
        tmp_path (Path): Holds the PEM files the servers load.

    Yields:
        Callable[..., LocalServer]: ``start(leaf, full_chain=True, configure=None)``, which
            starts a server on ``127.0.0.1`` presenting ``leaf`` and returns it.
    """
    numbers = itertools.count()
    with ExitStack() as stack:

        def start(
            leaf: Leaf,
            *,
            full_chain: bool = True,
            configure: Callable[[ssl.SSLContext], None] | None = None,
        ) -> LocalServer:
            """
            Start a server presenting ``leaf``; it stops when the test ends.

            Args:
                leaf (Leaf): The certificate to serve.
                full_chain (bool): ``False`` to send the leaf without its intermediates.
                configure (Callable[[ssl.SSLContext], None] | None): Changes the server
                    context before the server starts, such as the TLS versions it accepts.

            Returns:
                LocalServer: The running server.
            """
            directory = tmp_path / f"server-{next(numbers)}"  # one folder per server
            directory.mkdir()
            cert_file, key_file = _pem_files(leaf, full_chain=full_chain, directory=directory)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert_file, key_file)
            if configure is not None:
                configure(context)
            return stack.enter_context(LocalServer("tls", context))

        yield start


# ---------------------------------------------------------------------------
# Local HTTPS server
# ---------------------------------------------------------------------------


@pytest.fixture
def https_context(ca: trustme.CA) -> ssl.SSLContext:
    """
    Build a server context that presents a leaf for ``127.0.0.1``.

    Args:
        ca (trustme.CA): Issues the leaf, so ``client_context`` trusts it and a context without
            the test CA does not.

    Returns:
        ssl.SSLContext: The context of ``https_server``; a test that needs a second server, or
            to stop one before it ends, starts a :class:`~http_server.LocalHTTPServer` with it.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    # Written out so static analysis sees no TLS 1.0 or 1.1 (CodeQL `py/insecure-protocol`).
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    ca.issue_cert("127.0.0.1").configure_cert(context)
    return context


@pytest.fixture
def https_server(https_context: ssl.SSLContext) -> Iterator[LocalHTTPServer]:
    """
    Start a local HTTPS server with no routes yet, and stop it when the test ends.

    Args:
        https_context (ssl.SSLContext): The server context, with the leaf for ``127.0.0.1``.

    Yields:
        LocalHTTPServer: The running server; the test adds its routes, and builds the URLs it
            needs from ``url(path)`` once the port is known.
    """
    with LocalHTTPServer(https_context) as server:
        yield server


@pytest.fixture
def slow_addresses(monkeypatch: pytest.MonkeyPatch) -> list[float | None]:
    """
    Resolve every name to three addresses whose connections fail slowly, on a fake clock.

    The clock of the deadlines (:mod:`tlsvigil.https`) stands at ``0`` and only the connections
    move it: the first refuses after 1 s, and every later one uses all of its timeout, then times
    out. Nothing is connected for real, so a deadline over the whole connection gives the second
    address only what the first left, and the third none (spec 002, deviation 8).

    Args:
        monkeypatch (pytest.MonkeyPatch): Undoes the replacements when the test ends.

    Returns:
        list[float | None]: The timeout of the socket at each connection, in order.
    """
    clock = [0.0]
    given: list[float | None] = []
    info = (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 8443))

    def resolve(*args: object, **kwargs: object) -> list[object]:
        """Resolve any name to the three addresses."""
        return [info] * 3

    def connect(self: socket.socket, address: object) -> None:
        """Record the timeout, spend time on the clock, then fail."""
        timeout = self.gettimeout()
        given.append(timeout)
        if len(given) == 1:
            clock[0] += 1.0
            raise ConnectionRefusedError(61, "Connection refused")
        clock[0] += timeout or 0.0
        raise TimeoutError("timed out")

    monkeypatch.setattr(https, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket.socket, "connect", connect)
    return given
