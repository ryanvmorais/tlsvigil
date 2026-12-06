"""
Check that the built sdist and wheel are what a release should ship.

``uv build`` succeeding says the package builds, not that it is the right package. This asserts
what a release promises: the sdist holds the source and the files a packager reads, and nothing
else of the repository; the wheel holds every module of ``src/tlsvigil`` and nothing more, the
licence, and no runtime dependency (ADR-1 of spec 001); and the README that PyPI shows has no
relative image or link, which PyPI cannot resolve. The CI ``package`` job and the release workflow
run it on the same build they check and publish.

Usage: ``uv build && uv run --no-project python scripts/check-package.py dist``
"""

from __future__ import annotations

import re
import sys
import tarfile
import zipfile
from email import message_from_string
from pathlib import Path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------


# The top-level names an sdist may hold: the include list of pyproject.toml, plus what Hatchling
# adds on its own (PKG-INFO, pyproject.toml, .gitignore). Anything else, a test, a spec, a cache,
# is repository content that leaked in.
SDIST_ALLOWED: frozenset[str] = frozenset(
    {".gitignore", "LICENSE", "PKG-INFO", "README.md", "SECURITY.md", "pyproject.toml", "src"}
)

# The release must be stable on PyPI's listing, not the Pre-Alpha of the development versions.
STABLE_CLASSIFIER = "Development Status :: 5 - Production/Stable"

# A relative Markdown link or image (`](path)`), or a relative HTML `src` or `href`: the README
# shown on PyPI resolves neither. An anchor (`#...`) and `mailto:` are fine.
_RELATIVE_MARKDOWN = re.compile(r"\]\((?!https?://|#|mailto:)[^)\s]+\)")
_RELATIVE_HTML = re.compile(r"""\b(?:src|href)=["'](?!https?://|#|mailto:)[^"']+["']""")


# ---------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------


def _package_files(source: Path) -> set[str]:
    """
    List the files the wheel must hold, as the wheel names them.

    Args:
        source (Path): The package directory, ``src/tlsvigil``.

    Returns:
        set[str]: ``tlsvigil/<path>`` for every file under it, the bytecode caches left out.
    """
    return {
        f"{source.name}/{path.relative_to(source).as_posix()}"
        for path in source.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }


def problems(dist: Path, source: Path) -> list[str]:
    """
    Find everything wrong with the sdist, the wheel and the README they carry.

    Args:
        dist (Path): The directory ``uv build`` wrote to.
        source (Path): The package directory the wheel is built from, ``src/tlsvigil``.

    Returns:
        list[str]: One line per problem; empty when the package is what a release should ship.
    """
    sdists = sorted(dist.glob("*.tar.gz"))
    wheels = sorted(dist.glob("*.whl"))
    if len(sdists) != 1 or len(wheels) != 1:
        return [
            f"expected one sdist and one wheel in {dist}, found {len(sdists)} and {len(wheels)}"
        ]

    found: list[str] = []

    # 1. The sdist: every member sits under one `name-version/` folder, so its second part is
    #    the top-level name in the repository.
    with tarfile.open(sdists[0]) as tar:
        top = {member.name.split("/")[1] for member in tar.getmembers() if "/" in member.name}
    found += [f"the sdist ships repository content: {name}" for name in sorted(top - SDIST_ALLOWED)]
    found += [
        f"the sdist is missing {name}"
        for name in ("LICENSE", "README.md", "src")
        if name not in top
    ]

    # 2. The wheel: the package files exactly, the licence, and the metadata.
    with zipfile.ZipFile(wheels[0]) as wheel:
        names = set(wheel.namelist())
        metadata_names = [name for name in names if name.endswith(".dist-info/METADATA")]
        metadata_text = wheel.read(metadata_names[0]).decode("utf-8") if metadata_names else ""
    package = {name for name in names if not name.split("/")[0].endswith(".dist-info")}
    expected = _package_files(source)
    found += [f"the wheel is missing {name}" for name in sorted(expected - package)]
    found += [
        f"the wheel ships a file not in {source}: {name}" for name in sorted(package - expected)
    ]
    if not any(name.endswith(".dist-info/licenses/LICENSE") for name in names):
        found.append("the wheel does not carry the LICENSE")
    if not metadata_names:
        return [*found, "the wheel has no METADATA"]

    # 3. The metadata: no runtime dependency, the stable classifier, a README PyPI can render.
    metadata = message_from_string(metadata_text)
    found += [
        f"the wheel declares a runtime dependency: {requirement}"
        for requirement in metadata.get_all("Requires-Dist", [])
    ]
    if STABLE_CLASSIFIER not in metadata.get_all("Classifier", []):
        found.append(f"the classifiers do not include {STABLE_CLASSIFIER!r}")
    readme = str(metadata.get_payload() or "")
    found += [
        f"the README shown on PyPI has a relative link: {match}"
        for pattern in (_RELATIVE_MARKDOWN, _RELATIVE_HTML)
        for match in pattern.findall(readme)
    ]
    return found


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main(argv: list[str]) -> int:
    """
    Check the build in the directory given, against the package source of this repository.

    Args:
        argv (list[str]): The arguments after the script's name; the first, if any, is the
            directory ``uv build`` wrote to (default ``dist``).

    Returns:
        int: ``0`` when the package is right, ``1`` after printing what is wrong.
    """
    dist = Path(argv[0] if argv else "dist")
    source = Path(__file__).resolve().parents[1] / "src" / "tlsvigil"
    found = problems(dist, source)
    for line in found:
        print(f"error: {line}")
    if found:
        return 1
    print(f"ok: {dist} holds a lean sdist, a complete wheel and a README PyPI can render")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
