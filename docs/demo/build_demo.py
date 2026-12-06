r"""
Build the README demo: a real run of ``tlsvigil check`` against local servers, and its recording.

The script starts one local TLS server per host, each presenting a certificate for that name with
a chosen expiry, and a local RDAP registry for ``com`` and ``org``; then it runs the command's own
``main()`` on a ``tlsvigil.toml`` that lists them and writes ``check.cast`` (asciinema v2) from
what the command really printed. The handshakes, the verification of each chain and the RDAP
requests are the real ones: only the network is local. The names are documentation names
(RFC 2606), the authority is a throwaway one made by ``trustme``, and the dates count from the
moment the script runs.

The picture is made from the recording with a tool that is not part of the project (nothing is
added to ``pyproject.toml``):

    uv run python docs/demo/build_demo.py
    npx svg-term-cli --in docs/demo/check.cast --out docs/images/<name>.svg \
        --window --no-cursor --width 80 --height 21
    uv run python docs/demo/tidy_svg.py docs/images/<name>.svg    # pins the letters to the grid
"""

from __future__ import annotations

import io
import json
import math
import os
import socket
import ssl
import sys
import tempfile
from collections.abc import Callable
from contextlib import ExitStack, redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import trustme

# The local servers are the ones the tests use, and the tests folder is no package: it goes on the
# path first, so the imports below come after this line on purpose.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))

from http_server import LocalHTTPServer, Route
from tls_server import LocalServer
from tlsvigil.certificate import create_context
from tlsvigil.cli import main as tlsvigil_main

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------


#: Each host and the time from now to the expiry of its certificate; negative is expired.
HOSTS = {
    "example.com": timedelta(days=61, hours=12),
    "shop.example.com": timedelta(days=9, hours=12),
    "old.example.com": timedelta(days=-3),
}

#: Each domain and the time from now to the expiry of its registration.
DOMAINS = {
    "example.com": timedelta(days=301, hours=12),
    "example.org": timedelta(days=21, hours=12),
}

#: The configuration the recording shows and the command reads.
CONFIG = """[certificates]
warn_days = 14
hosts = ["example.com", "shop.example.com", "old.example.com"]

[domains]
warn_days = 30
names = ["example.com", "example.org"]
"""

#: The RDAP answer every domain's record is made from.
RECORD = Path(__file__).resolve().parents[2] / "tests" / "data" / "rdap" / "example.com.json"

#: Seconds between two typed characters, and before a command's output appears. With the Enter,
#: the screen stays still for at least a second between the command and what it prints.
TYPING_STEP = 0.045
ENTER_DELAY = 0.35
RUN_PAUSE = 0.9
PRINT_PAUSE = 0.7

#: Seconds the screen stays still after an output, before the next command is typed: the time to
#: find what changed. A long output (over 120 characters) is not read whole, but the eyes still
#: need two seconds to take it in.
LONG_OUTPUT = 120
PAUSE_AFTER_SHORT = 1.0
PAUSE_AFTER_LONG = 2.0

#: The last screen holds long enough to read the verdict line at a slow subtitle pace
#: (15 characters a second), plus three seconds to look at the report above it.
READING_SPEED = 15
LOOK_AT_REPORT = 3.0


# ---------------------------------------------------------------------------
# The local network
# ---------------------------------------------------------------------------


def _server_context(
    ca: trustme.CA, name: str, start: datetime, valid_for: timedelta
) -> ssl.SSLContext:
    """
    Build a server context presenting a leaf for ``name`` that expires ``valid_for`` from start.

    Args:
        ca (trustme.CA): The authority the client context trusts.
        name (str): The host name the leaf is for.
        start (datetime): The moment the run counts from.
        valid_for (timedelta): From ``start`` to the expiry.

    Returns:
        ssl.SSLContext: The server context.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    leaf = ca.issue_cert(name, not_before=start - timedelta(days=60), not_after=start + valid_for)
    leaf.configure_cert(context)
    return context


def _serve_registry(server: LocalHTTPServer, start: datetime) -> str:
    """
    Serve a bootstrap that names ``server`` for ``com`` and ``org``, and one record per domain.

    Args:
        server (LocalHTTPServer): The running registry.
        start (datetime): The moment the run counts from.

    Returns:
        str: The URL of the bootstrap.
    """
    bootstrap = {
        "version": "1.0",
        "publication": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "services": [[["com", "org"], [server.url("/rdap/")]]],
    }
    server.routes["/dns.json"] = Route(
        200, json.dumps(bootstrap).encode(), {"Content-Type": "application/json"}
    )
    for domain, valid_for in DOMAINS.items():
        record = json.loads(RECORD.read_bytes())
        record["ldhName"] = domain.upper()
        expires = (start + valid_for).strftime("%Y-%m-%dT%H:%M:%SZ")
        record["events"] = [{"eventAction": "expiration", "eventDate": expires}]
        server.routes[f"/rdap/domain/{domain}"] = Route(
            200, json.dumps(record).encode(), {"Content-Type": "application/rdap+json"}
        )
    return server.url("/dns.json")


def _resolver(ports: dict[str, int]) -> Callable[..., Any]:
    """
    Build a ``getaddrinfo`` that sends each demo host on port 443 to its local server.

    Args:
        ports (dict[str, int]): From each host to the loopback port of its server.

    Returns:
        Callable[..., Any]: The replacement; any other name goes to the real lookup.
    """
    real = socket.getaddrinfo

    def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        """Answer a demo host on 443 with its loopback port; ask the real lookup otherwise."""
        if host in ports and int(port) == 443:
            return [
                (
                    socket.AF_INET,
                    socket.SOCK_STREAM,
                    socket.IPPROTO_TCP,
                    "",
                    ("127.0.0.1", ports[host]),
                )
            ]
        return real(host, port, *args, **kwargs)

    return getaddrinfo


def run_check(workdir: Path) -> tuple[str, int]:
    """
    Run ``tlsvigil check`` in ``workdir`` against the local servers.

    Args:
        workdir (Path): Where ``tlsvigil.toml`` is written and the command runs.

    Returns:
        tuple[str, int]: What the command printed on standard output, and its exit code.
    """
    ca = trustme.CA()
    start = datetime.now(UTC).replace(microsecond=0)
    (workdir / "tlsvigil.toml").write_text(CONFIG, encoding="utf-8", newline="\n")

    with ExitStack() as stack:
        ports = {}
        for host, valid_for in HOSTS.items():
            server = LocalServer("tls", _server_context(ca, host, start, valid_for))
            ports[host] = stack.enter_context(server).port
        registry_context = _server_context(ca, "127.0.0.1", start, timedelta(days=90))
        registry = stack.enter_context(LocalHTTPServer(registry_context))
        bootstrap_url = _serve_registry(registry, start)

        client = create_context()
        ca.configure_trust(client)
        # The run resolves the demo names to the local servers; the script ends right after it.
        socket.getaddrinfo = _resolver(ports)  # type: ignore[assignment]  # a looser signature
        previous = Path.cwd()
        os.chdir(workdir)
        out = io.StringIO()
        try:
            with redirect_stdout(out):
                code = tlsvigil_main(["check"], context=client, bootstrap_url=bootstrap_url)
        finally:
            os.chdir(previous)
    return out.getvalue(), code


# ---------------------------------------------------------------------------
# The recording
# ---------------------------------------------------------------------------


class Cast:
    """
    An asciinema v2 recording being written.

    Attributes:
        events (list[tuple[float, str]]): The ``(time, text)`` pairs written so far.
        clock (float): The time of the last event, in seconds.
    """

    PROMPT = "$ "

    def __init__(self) -> None:
        """Start an empty recording."""
        self.events: list[tuple[float, str]] = []
        self.clock = 0.4

    def write(self, text: str, after: float = 0.0) -> None:
        """
        Add one event.

        Args:
            text (str): What the terminal receives.
            after (float, optional): Seconds since the previous event.
        """
        self.clock += after
        self.events.append((round(self.clock, 3), text))

    def hold(self, output: str) -> None:
        """
        Keep the screen still after an output, long enough to take it in.

        Args:
            output (str): What the command printed.
        """
        self.clock += PAUSE_AFTER_LONG if len(output) > LONG_OUTPUT else PAUSE_AFTER_SHORT

    def type_command(self, command: str) -> None:
        """
        Show a prompt and type a command one character at a time, then press Enter.

        Args:
            command (str): The text typed.
        """
        self.write(self.PROMPT)
        for char in command:
            self.write(char, TYPING_STEP)
        self.write("\r\n", ENTER_DELAY)

    def print_output(self, text: str, pause: float = RUN_PAUSE) -> None:
        """
        Show the output of a command, one line at a time.

        Args:
            text (str): What the command printed.
            pause (float, optional): Seconds before the first line.
        """
        self.clock += pause
        for line in text.rstrip("\n").split("\n"):
            self.write(line + "\r\n", 0.06)

    def dump(self, width: int, height: int) -> str:
        """
        Render the recording as the text of a ``.cast`` file.

        Args:
            width (int): Columns of the terminal.
            height (int): Rows of the terminal.

        Returns:
            str: The header and one JSON line per event.
        """
        header = {"version": 2, "width": width, "height": height, "title": "tlsvigil check"}
        lines = [json.dumps(header)]
        lines += [json.dumps([time, "o", text]) for time, text in self.events]
        return "\n".join(lines) + "\n"


def record(out: str, code: int) -> str:
    """
    Write the recording: the configuration, the check and its exit code.

    Args:
        out (str): What ``tlsvigil check`` printed.
        code (int): Its exit code.

    Returns:
        str: The text of the ``.cast`` file.
    """
    cast = Cast()
    cast.type_command("cat tlsvigil.toml")
    cast.print_output(CONFIG, pause=PRINT_PAUSE)
    cast.write("\r\n")
    cast.hold(CONFIG)
    cast.type_command("tlsvigil check")
    cast.print_output(out)
    cast.hold(out)
    cast.type_command("echo $?")
    cast.print_output(str(code), pause=PRINT_PAUSE)
    cast.write(Cast.PROMPT, 0.2)
    # The verdict is the report's last line; the hold rounds up to half a second.
    verdict = out.rstrip("\n").rsplit("\n", 1)[-1]
    final_hold = math.ceil((len(verdict) / READING_SPEED + LOOK_AT_REPORT) * 2) / 2
    cast.write("", final_hold)
    return cast.dump(width=80, height=21)


def main() -> None:
    """Run the check against the local servers and write ``check.cast`` next to this script."""
    with tempfile.TemporaryDirectory() as workdir:
        out, code = run_check(Path(workdir))
    target = Path(__file__).with_name("check.cast")
    target.write_text(record(out, code), encoding="utf-8", newline="\n")
    sys.stdout.write(out + f"exit code {code}\nrecording in {target}\n")


if __name__ == "__main__":
    main()
