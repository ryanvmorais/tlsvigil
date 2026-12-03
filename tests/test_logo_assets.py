"""
The TLSVigil logo is one drawing in two files, and the two must stay the same drawing.

The path is written in the logo file and in the README title icon, which shows the same drawing in
white on a square of the brand colour. Isolation: the tests only read those two files from the
source tree (no render, no network).
"""

from __future__ import annotations

import re
from pathlib import Path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------


# ``tests/`` is one level below the repository root.
_IMAGES = Path(__file__).resolve().parents[1] / "docs" / "images"
_LOGO = _IMAGES / "tlsvigil-tls-certificate-expiry-monitor-logo.svg"
_README_ICON = _IMAGES / "tlsvigil-tls-certificate-expiry-monitor-icon.svg"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _path_of_svg(file: Path) -> str:
    """
    Read the ``d`` attribute of the logo path, the one drawn with ``fill-rule="evenodd"``.

    Args:
        file (Path): An SVG file that draws the logo.

    Returns:
        str: The path data.
    """
    found = re.search(r'fill-rule="evenodd"[^>]* d="([^"]+)"', file.read_text("utf-8"))
    assert found is not None, f"no logo path in {file.name}"
    return found.group(1)


# ---------------------------------------------------------------------------
# One drawing
# ---------------------------------------------------------------------------


def test_the_readme_icon_draws_the_path_of_the_logo() -> None:
    """The README title icon draws the padlock of the logo file, not a copy that drifted."""
    assert _path_of_svg(_README_ICON) == _path_of_svg(_LOGO)
