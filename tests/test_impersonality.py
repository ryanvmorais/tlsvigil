"""
Tests that what is versioned speaks to whoever cloned the repository, not to one person.

Three rules are guarded. The maintainer's first name appears only where authorship says it (the
license and the package metadata). The files written for an AI assistant (``CLAUDE.md`` and
``.claude/``), the specs (``specs/``) and the template's files (``template/``) do not point at
commands only one person has. And no versioned file points at one machine: a personal folder, a
Windows user folder, a rule that lives outside the repository, or the link of an AI session.

Each pattern is also held to cases written here: one text each part of it must find, and a near
miss it must let pass. The rules expect no match in the repository, and a pattern that finds
nothing passes them too, so a word dropped from a pattern is caught by these cases only.

Isolation: the tests ask ``git ls-files`` which files are versioned and read them as text, so
nothing is created and nothing is written. When ``git`` is missing or the tree has no ``.git``
(an export of the repository), they are skipped; inside a clone, a failing ``git ls-files`` fails
them.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------


# The repository root, one level above the tests folder.
_ROOT = Path(__file__).resolve().parents[1]

# This file spells every pattern it looks for, so every rule skips it.
_SELF = "tests/test_impersonality.py"

# The first name as a whole word: a URL such as ``github.com/ryanvmorais`` is lower case and one
# word, so it does not match.
_NAME = re.compile(r"\bRyan\b")

# Authorship (the licenses, the package's and the Action's metadata) and this file. The template's
# license is the one the template repository and every repository made from it receive.
_NAME_ALLOWED = frozenset({"LICENSE", "template/LICENSE", "action.yml", "pyproject.toml", _SELF})

# Commands of personal skills. A slash command is a name after a slash that no word, dot or slash
# precedes, so ``docs/stack.md`` is not one; a dot after the name ends a sentence unless a letter
# follows it, as in a file name (``/stack.md``). The families (``auditoria-``, ``atualizar-``,
# ``enxugar-``) are matched by prefix, so a new member is covered; ``qualidade-python`` comes
# before ``qualidade``, which the lookahead would otherwise refuse at the hyphen.
_PERSONAL_TOOLS = re.compile(
    r"(?<![\w/.~-])/(?:idioma|spec|estilo-arquivos|fechar-sessao|revisar-dependabot|"
    r"nova-interface|stack|novo-projeto|preparar-release|qualidade-python|qualidade|"
    r"limpar-branches|retrospectiva|auditoria-[a-z]+|atualizar-[a-z]+|enxugar-[a-z]+)"
    r"(?![\w/-]|\.\w)"
)

# The folders held to the rule on personal tools, besides CLAUDE.md: the assistant's own files,
# the specs, which an assistant reads before it works, and the template, which other repositories
# copy.
_SCOPED = (".claude/", "specs/", "template/")

# What exists on one machine only: the folder of personal notes, the personal configuration
# folder of the assistant, a Windows user folder, the maintainer's home folder on Linux, a rule
# kept outside the repository, the link of an AI session, and a note of the assistant's memory (a
# wikilink or a ``memory/`` path whose name has a hyphen). A path such as ``.claude/hooks`` has
# no ``~`` before it, so it does not match; a TOML table array (``[[entry]]``) has no hyphen, and
# ``in-memory/`` has a hyphen before ``memory/``, so neither matches.
_MACHINE_ONLY = re.compile(
    r"orientacoes-pessoais|~[\\/]\.claude\b|\b[a-z]:[\\/]+users[\\/]+|/home/ryan|"
    r"claude\.md global|global claude\.md|regra global|claude\.ai/(?:code/)?artifacts?/|"
    r"\[\[[a-z0-9]+(?:-[a-z0-9]+)+\]\]|(?<![\w/-])memory/[a-z0-9]+(?:-[a-z0-9]+)+",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _versioned_files() -> list[str]:
    """
    List the versioned files, as paths with ``/`` relative to the repository root.

    Returns:
        list[str]: The paths Git tracks; the test is skipped when Git cannot list them.
    """
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")
    # A worktree has a .git file, not a folder; either way the tree is a clone.
    if not (_ROOT / ".git").exists():
        pytest.skip("not a Git repository")
    result = subprocess.run(
        [git, "ls-files", "-z"],
        cwd=_ROOT,
        check=False,
        capture_output=True,
    )
    # Inside a clone a failure is a fault to see, not a reason to skip: a skip would hide it.
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    return [name for name in result.stdout.decode("utf-8").split("\0") if name]


def _read_text(name: str) -> str | None:
    """
    Read a versioned file as text.

    Args:
        name (str): A path relative to the repository root.

    Returns:
        str | None: The text, or ``None`` for a file that is gone from the working tree or is not
            UTF-8 (an image).
    """
    try:
        return (_ROOT / name).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


# ---------------------------------------------------------------------------
# The rules
# ---------------------------------------------------------------------------


def test_the_name_of_the_maintainer_is_only_in_authorship() -> None:
    """No versioned file but the licenses and the package metadata names the maintainer."""
    found: list[str] = []
    for name in _versioned_files():
        if name == "uv.lock" or name in _NAME_ALLOWED:
            continue
        text = _read_text(name)
        if text is not None and _NAME.search(text):
            found.append(name)
    assert found == []


def test_assistant_files_specs_and_the_template_do_not_point_at_personal_tools() -> None:
    """
    ``CLAUDE.md``, ``.claude/``, ``specs/`` and ``template/`` name no personal skill.

    ``template/`` is copied whole into the template repository, and from there into every
    repository made from it, so what it says reaches people who never cloned this one.
    """
    names = [
        n for n in _versioned_files() if (n == "CLAUDE.md" or n.startswith(_SCOPED)) and n != _SELF
    ]
    found = [
        n for n in names if (text := _read_text(n)) is not None and _PERSONAL_TOOLS.search(text)
    ]

    # Guards the check against an empty selection: each scoped folder holds versioned files.
    assert "CLAUDE.md" in names
    for folder in _SCOPED:
        assert any(n.startswith(folder) for n in names), folder
    assert found == []


def test_no_versioned_file_points_at_one_machine() -> None:
    """No versioned file names a personal folder, a user folder, an outside rule or a session."""
    names = [n for n in _versioned_files() if n not in ("uv.lock", _SELF)]
    found = [n for n in names if (text := _read_text(n)) is not None and _MACHINE_ONLY.search(text)]

    # Guards the check against an empty selection: the files a stray path would most likely
    # reach are read.
    assert {"CLAUDE.md", "README.md", "README.pt-BR.md"} <= set(names)
    assert found == []


# ---------------------------------------------------------------------------
# The patterns: one case per part, written here, and the near misses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pattern", "text"),
    [
        pytest.param(_NAME, "written by Ryan.", id="name"),
        # Each personal command, in the order of the pattern; the families by one member.
        pytest.param(_PERSONAL_TOOLS, "run /idioma first", id="idioma"),
        pytest.param(_PERSONAL_TOOLS, "run /spec first", id="spec"),
        pytest.param(_PERSONAL_TOOLS, "run /estilo-arquivos first", id="estilo-arquivos"),
        pytest.param(_PERSONAL_TOOLS, "run /fechar-sessao first", id="fechar-sessao"),
        pytest.param(_PERSONAL_TOOLS, "run /revisar-dependabot first", id="revisar-dependabot"),
        pytest.param(_PERSONAL_TOOLS, "run /nova-interface first", id="nova-interface"),
        pytest.param(_PERSONAL_TOOLS, "run /stack first", id="stack"),
        pytest.param(_PERSONAL_TOOLS, "run /novo-projeto first", id="novo-projeto"),
        pytest.param(_PERSONAL_TOOLS, "run /preparar-release first", id="preparar-release"),
        pytest.param(_PERSONAL_TOOLS, "run /qualidade-python first", id="qualidade-python"),
        pytest.param(_PERSONAL_TOOLS, "run /qualidade first", id="qualidade"),
        pytest.param(_PERSONAL_TOOLS, "run /limpar-branches first", id="limpar-branches"),
        pytest.param(_PERSONAL_TOOLS, "run /retrospectiva first", id="retrospectiva"),
        pytest.param(_PERSONAL_TOOLS, "run /auditoria-testes first", id="auditoria-family"),
        pytest.param(_PERSONAL_TOOLS, "run /atualizar-docs first", id="atualizar-family"),
        pytest.param(_PERSONAL_TOOLS, "run /enxugar-skill first", id="enxugar-family"),
        pytest.param(_PERSONAL_TOOLS, "then run /stack.", id="command-ends-a-sentence"),
        # Each place on one machine, in the order of the pattern.
        pytest.param(_MACHINE_ONLY, "see orientacoes-pessoais/notes.md", id="personal-folder"),
        pytest.param(_MACHINE_ONLY, "see ~/.claude/rules.md", id="assistant-folder"),
        pytest.param(_MACHINE_ONLY, r"see ~\.claude\rules.md", id="assistant-folder-backslash"),
        pytest.param(_MACHINE_ONLY, r"see C:\Users\someone\notes", id="user-folder"),
        pytest.param(_MACHINE_ONLY, "see c:/users/someone/notes", id="user-folder-slash"),
        pytest.param(_MACHINE_ONLY, "see /home/ryan/notes", id="linux-home-folder"),
        pytest.param(_MACHINE_ONLY, "como diz o CLAUDE.md global", id="claude-md-global"),
        pytest.param(_MACHINE_ONLY, "as the global CLAUDE.md says", id="global-claude-md"),
        pytest.param(_MACHINE_ONLY, "segue a regra global", id="regra-global"),
        pytest.param(_MACHINE_ONLY, "https://claude.ai/artifact/abc", id="artifact-link"),
        pytest.param(
            _MACHINE_ONLY, "https://claude.ai/code/artifacts/abc", id="code-artifact-link"
        ),
        pytest.param(_MACHINE_ONLY, "see [[project-decisions]]", id="memory-wikilink"),
        pytest.param(_MACHINE_ONLY, "in memory/known-gaps.md", id="memory-path"),
    ],
)
def test_each_part_of_a_pattern_finds_its_case(pattern: re.Pattern[str], text: str) -> None:
    assert pattern.search(text)


@pytest.mark.parametrize(
    ("pattern", "text"),
    [
        pytest.param(_NAME, "github.com/ryanvmorais", id="name-in-a-url"),
        pytest.param(_NAME, "Ryanair", id="name-inside-a-word"),
        pytest.param(_PERSONAL_TOOLS, "read docs/stack.md", id="a-path-not-a-command"),
        pytest.param(_PERSONAL_TOOLS, "read /stack.md", id="a-file-not-a-command"),
        pytest.param(_PERSONAL_TOOLS, "read specs/README.md and /specs/", id="a-longer-word"),
        pytest.param(_PERSONAL_TOOLS, "run /auditoria first", id="a-family-without-a-member"),
        pytest.param(_PERSONAL_TOOLS, "open file:///stack", id="a-slash-before-the-slash"),
        pytest.param(_MACHINE_ONLY, "edit .claude/hooks/validate.py", id="the-repository-folder"),
        pytest.param(_MACHINE_ONLY, "see ~/.claudex", id="a-longer-folder"),
        pytest.param(_MACHINE_ONLY, r"see C:\Program Files\Git", id="not-a-user-folder"),
        pytest.param(_MACHINE_ONLY, "see /home/app/data", id="another-home-folder"),
        pytest.param(_MACHINE_ONLY, "https://claude.ai/new", id="not-a-session-link"),
        pytest.param(_MACHINE_ONLY, "[[entry]]", id="a-toml-table-array"),
        pytest.param(_MACHINE_ONLY, "an in-memory/cache-store path", id="an-in-memory-path"),
    ],
)
def test_a_near_miss_is_let_pass(pattern: re.Pattern[str], text: str) -> None:
    assert pattern.search(text) is None
