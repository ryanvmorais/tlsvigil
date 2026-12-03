"""
Pin the text of the recording's SVG to its character grid.

``svg-term`` places each run of text at a column but lets the browser space the letters, so a
monospace font whose glyphs are narrower or wider than the 0.6 em the tool assumes (Consolas is
0.55 em) shows words with gaps that do not line up. This script gives every ``<text>`` element a
``textLength`` of one cell per character, so any monospace font fills the same grid, and puts the
fonts that match 0.6 em first in the stack. For a reader who asks for reduced motion, it also
holds the animation on its last frame, where the whole run is on screen. Run it on the SVG that
``svg-term`` wrote:

    uv run python docs/demo/tidy_svg.py \
        docs/images/tlsvigil-tls-certificate-domain-expiry-check-terminal-demo.svg
"""

from __future__ import annotations

import html
import re
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------


#: The fonts of the page, those closest to 0.6 em first; ``svg-term`` writes Monaco and Consolas.
FONT_STACK = (
    "SFMono-Regular,Menlo,'DejaVu Sans Mono','Liberation Mono','Cascadia Mono',Consolas,monospace"
)

#: A text element with its attributes and its (already escaped) content.
TEXT = re.compile(r"<text([^>]*)>([^<]+)</text>")

#: The font-family attribute that ``svg-term`` puts on the group around every line.
FONT_FAMILY = re.compile(r'font-family="[^"]*"')

#: Holds the film strip ``svg-term`` animates on its last frame, for a reader who asks for reduced
#: motion. The ``to`` keyframe is the seam back to the first frame, so the strip is paused a
#: hundredth of a second before the end of the cycle, where the last frame is still on screen.
REDUCED_MOTION = (
    "@media (prefers-reduced-motion:reduce){{[style*='animation-name:h']"
    "{{animation-play-state:paused!important;animation-delay:-{delay:.2f}s!important}}}}"
)

#: The length of one cycle of the animation, in seconds.
DURATION = re.compile(r"animation-duration:([\d.]+)s")


# ---------------------------------------------------------------------------
# Rewrite
# ---------------------------------------------------------------------------


def _pin(match: re.Match[str]) -> str:
    """
    Add the grid width to one text element.

    Args:
        match (re.Match[str]): A ``<text>`` element found by ``TEXT``.

    Returns:
        str: The same element with ``textLength`` and ``lengthAdjust`` set.
    """
    attributes, content = match.groups()
    if "textLength" in attributes:  # already pinned: a second run leaves the element as it is
        return match.group(0)
    cells = len(html.unescape(content))
    return f'<text{attributes} textLength="{cells}" lengthAdjust="spacing">{content}</text>'


def tidy(svg: str) -> str:
    """
    Pin every text run of the SVG to the grid, replace its font stack and add the still frame.

    Args:
        svg (str): The SVG written by ``svg-term``.

    Returns:
        str: The SVG with the fixed spacing and the reduced-motion rule (added once).
    """
    svg = FONT_FAMILY.sub(f'font-family="{FONT_STACK}"', svg)
    duration = DURATION.search(svg)
    if duration is not None and "prefers-reduced-motion" not in svg:
        rule = REDUCED_MOTION.format(delay=float(duration.group(1)) - 0.01)
        svg = svg.replace("</style>", rule + "</style>", 1)
    return TEXT.sub(_pin, svg)


def main() -> None:
    """Rewrite the SVG named on the command line in place."""
    path = Path(sys.argv[1])
    path.write_text(tidy(path.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    print(f"tidied {path}")


if __name__ == "__main__":
    main()
