"""
Tests for ``scripts/check-package.py``, the check the CI and the release run on a build.

Each test writes a small sdist and wheel by hand in ``tmp_path``, from a fake package source of
two files, so no build runs and nothing is read from the network. A package with nothing wrong is
the positive control: it yields no problem, and each other test breaks exactly one thing in it and
expects exactly that problem. The script is loaded from its path, since a name with a hyphen
cannot be imported.
"""

from __future__ import annotations

import importlib.util
import io
import tarfile
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# The script under test
# ---------------------------------------------------------------------------


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "check-package.py"

_spec = importlib.util.spec_from_file_location("check_package", _SCRIPT)
assert _spec is not None and _spec.loader is not None
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)

problems: Callable[[Path, Path], list[str]] = _module.problems
main: Callable[[list[str]], int] = _module.main


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


_STABLE = "Development Status :: 5 - Production/Stable"

# A README with every link form PyPI can resolve: absolute, an anchor and mailto.
_GOOD_README = (
    "# TLSVigil\n\n"
    '<img alt="logo" src="https://example.com/logo.svg">\n'
    "![CI](https://example.com/ci.svg)\n"
    "See [the changelog](https://example.com/CHANGELOG.md), [Usage](#usage) "
    "and [mail](mailto:someone@example.com).\n"
)


def _source(tmp_path: Path) -> Path:
    """
    Write a fake package source of two files, with a bytecode cache the wheel must not need.

    Args:
        tmp_path (Path): The test's directory.

    Returns:
        Path: The package directory, ``src/tlsvigil``.
    """
    package = tmp_path / "src" / "tlsvigil"
    (package / "__pycache__").mkdir(parents=True)
    (package / "__init__.py").write_bytes(b"")
    (package / "py.typed").write_bytes(b"")
    (package / "__pycache__" / "__init__.cpython-312.pyc").write_bytes(b"")
    return package


def _metadata(
    *,
    classifiers: tuple[str, ...] = (_STABLE,),
    requires: tuple[str, ...] = (),
    readme: str = _GOOD_README,
) -> str:
    """
    Write the METADATA of a wheel.

    Args:
        classifiers (tuple[str, ...]): The ``Classifier`` lines.
        requires (tuple[str, ...]): The ``Requires-Dist`` lines.
        readme (str): The long description, the body after the headers.

    Returns:
        str: The METADATA text.
    """
    headers = ["Metadata-Version: 2.4", "Name: tlsvigil", "Version: 1.0.0"]
    headers += [f"Classifier: {value}" for value in classifiers]
    headers += [f"Requires-Dist: {value}" for value in requires]
    return "\n".join(headers) + "\n\n" + readme


def _dist(
    tmp_path: Path,
    *,
    sdist_top: tuple[str, ...] = ("LICENSE", "PKG-INFO", "README.md", "pyproject.toml", "src"),
    wheel_files: tuple[str, ...] = ("tlsvigil/__init__.py", "tlsvigil/py.typed"),
    licence: bool = True,
    metadata: str | None = None,
) -> Path:
    """
    Write one sdist and one wheel the way ``uv build`` lays them out.

    Args:
        tmp_path (Path): The test's directory.
        sdist_top (tuple[str, ...]): The top-level names under the sdist's ``name-version/``.
        wheel_files (tuple[str, ...]): The package files of the wheel.
        licence (bool): Whether the wheel carries ``licenses/LICENSE``.
        metadata (str | None): The METADATA text; ``None`` for the default, nothing wrong.

    Returns:
        Path: The directory holding the two files.
    """
    dist = tmp_path / "dist"
    dist.mkdir()
    with tarfile.open(dist / "tlsvigil-1.0.0.tar.gz", "w:gz") as tar:
        for name in sdist_top:
            info = tarfile.TarInfo(f"tlsvigil-1.0.0/{name}")
            tar.addfile(info, io.BytesIO(b""))
    info_dir = "tlsvigil-1.0.0.dist-info"
    with zipfile.ZipFile(dist / "tlsvigil-1.0.0-py3-none-any.whl", "w") as wheel:
        for name in wheel_files:
            wheel.writestr(name, "")
        wheel.writestr(f"{info_dir}/METADATA", _metadata() if metadata is None else metadata)
        wheel.writestr(f"{info_dir}/RECORD", "")
        if licence:
            wheel.writestr(f"{info_dir}/licenses/LICENSE", "")
    return dist


# ---------------------------------------------------------------------------
# The positive control
# ---------------------------------------------------------------------------


def test_a_package_with_nothing_wrong_has_no_problem(tmp_path: Path) -> None:
    assert problems(_dist(tmp_path), _source(tmp_path)) == []


# ---------------------------------------------------------------------------
# The files of the sdist and of the wheel
# ---------------------------------------------------------------------------


def test_one_sdist_and_one_wheel_are_expected(tmp_path: Path) -> None:
    dist = _dist(tmp_path)
    (dist / "tlsvigil-0.9.0-py3-none-any.whl").write_bytes(b"")
    assert problems(dist, _source(tmp_path)) == [
        f"expected one sdist and one wheel in {dist}, found 1 and 2"
    ]


def test_repository_content_in_the_sdist_is_named(tmp_path: Path) -> None:
    dist = _dist(tmp_path, sdist_top=("LICENSE", "README.md", "src", "tests", "uv.lock"))
    assert problems(dist, _source(tmp_path)) == [
        "the sdist ships repository content: tests",
        "the sdist ships repository content: uv.lock",
    ]


def test_an_sdist_without_the_licence_is_named(tmp_path: Path) -> None:
    dist = _dist(tmp_path, sdist_top=("README.md", "src"))
    assert problems(dist, _source(tmp_path)) == ["the sdist is missing LICENSE"]


def test_a_module_missing_from_the_wheel_is_named(tmp_path: Path) -> None:
    dist = _dist(tmp_path, wheel_files=("tlsvigil/__init__.py",))
    assert problems(dist, _source(tmp_path)) == ["the wheel is missing tlsvigil/py.typed"]


def test_a_file_in_the_wheel_that_is_not_in_the_source_is_named(tmp_path: Path) -> None:
    files = ("tlsvigil/__init__.py", "tlsvigil/py.typed", "tlsvigil/local.toml")
    source = _source(tmp_path)
    assert problems(_dist(tmp_path, wheel_files=files), source) == [
        f"the wheel ships a file not in {source}: tlsvigil/local.toml"
    ]


def test_a_wheel_without_the_licence_is_named(tmp_path: Path) -> None:
    dist = _dist(tmp_path, licence=False)
    assert problems(dist, _source(tmp_path)) == ["the wheel does not carry the LICENSE"]


# ---------------------------------------------------------------------------
# The metadata
# ---------------------------------------------------------------------------


def test_a_runtime_dependency_is_named(tmp_path: Path) -> None:
    dist = _dist(tmp_path, metadata=_metadata(requires=("idna>=3",)))
    assert problems(dist, _source(tmp_path)) == ["the wheel declares a runtime dependency: idna>=3"]


def test_a_classifier_other_than_stable_is_named(tmp_path: Path) -> None:
    dist = _dist(tmp_path, metadata=_metadata(classifiers=("Development Status :: 2 - Pre-Alpha",)))
    assert problems(dist, _source(tmp_path)) == [f"the classifiers do not include {_STABLE!r}"]


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ("See [the specs](specs/README.md).", "](specs/README.md)"),
        ("![logo](docs/images/logo.svg)", "](docs/images/logo.svg)"),
        ('<img alt="logo" src="docs/images/logo.svg">', 'src="docs/images/logo.svg"'),
        ('<a href="CONTRIBUTING.md">Contributing</a>', 'href="CONTRIBUTING.md"'),
    ],
)
def test_a_relative_link_in_the_readme_is_named(tmp_path: Path, line: str, found: str) -> None:
    dist = _dist(tmp_path, metadata=_metadata(readme=_GOOD_README + line + "\n"))
    assert problems(dist, _source(tmp_path)) == [
        f"the README shown on PyPI has a relative link: {found}"
    ]


# ---------------------------------------------------------------------------
# The entry point
# ---------------------------------------------------------------------------


def _real_wheel_files() -> tuple[str, ...]:
    """
    Name the package files of this repository the way the wheel names them.

    Returns:
        tuple[str, ...]: ``tlsvigil/<path>`` for every file of ``src/tlsvigil``, caches left out.
    """
    source = _ROOT / "src" / "tlsvigil"
    return tuple(
        f"tlsvigil/{path.relative_to(source).as_posix()}"
        for path in source.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    )


def test_main_accepts_a_build_of_this_repository(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dist = _dist(tmp_path, wheel_files=_real_wheel_files())
    assert main([str(dist)]) == 0
    assert capsys.readouterr().out.startswith(f"ok: {dist} holds")


def test_main_prints_each_problem_and_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dist = _dist(tmp_path, wheel_files=_real_wheel_files(), licence=False)
    assert main([str(dist)]) == 1
    assert capsys.readouterr().out == "error: the wheel does not carry the LICENSE\n"
