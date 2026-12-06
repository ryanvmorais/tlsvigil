"""
Tests for the files of the GitHub Action and of its template (spec 006, RF-08 to RF-10, RF-12,
RNF-01, RNF-02, RNF-06; ADR-2, ADR-6, ADR-7).

``action.yml`` and the template's workflow are read with :func:`yaml.safe_load` for their structure
and as text for what the parser drops: the version comment after each pinned ``uses:`` and the
commented channel inputs. The template's ``tlsvigil.toml`` is loaded like any configuration, and
its two READMEs are compared by shape. The READMEs of this repository are held to both files: the
workflow they show is the template's, and their tables name the inputs and the output of
``action.yml``. The bootstrap of the Check step is taken from the file itself and run in a
subprocess, from a directory that holds a planted ``json.py``, so the test runs the very line a
runner runs; the whole script of that step runs in ``bash`` too, against stand-ins for
``python3`` and ``python``, and the version check alone against a faked ``sys.version_info``.
Isolation: only the repository's files are read; every subprocess stops at the inputs, before any
check, so nothing reaches the network. The tests run from a clone only (neither the sdist nor the
wheel holds them), so a file that is missing or renamed fails them by its name.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

from tlsvigil.action import CHANNEL_INPUTS, INPUT_PREFIX, INPUTS, input_variable
from tlsvigil.config import Channel, load_config

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------


# The repository root, one level above the tests folder.
_ROOT = Path(__file__).resolve().parents[1]
_ACTION = _ROOT / "action.yml"
_SOURCE = _ROOT / "src"
_DATA = Path(__file__).resolve().parent / "data" / "action"
_TEMPLATE = _ROOT / "template"
_WORKFLOW = _TEMPLATE / ".github" / "workflows" / "tlsvigil.yml"
# The two READMEs of this repository, each with a "GitHub Actions" section (RF-11).
_READMES = {"en": _ROOT / "README.md", "pt-BR": _ROOT / "README.pt-BR.md"}

# A `uses:` line pinned to a full commit SHA and followed by its version comment (RNF-01): a tag
# or a branch can be moved to other code; a SHA cannot.
_PINNED = re.compile(r"^\s*(?:-\s+)?uses:\s+[\w.-]+/[\w./-]+@[0-9a-f]{40} # v\d+(?:\.\d+)*$")
_USES = re.compile(r"^\s*(?:-\s+)?uses:")

# The Actions the composite runs, in order; GitHub's own only (RNF-01).
_RESTORE = "actions/cache/restore@"
_SAVE = "actions/cache/save@"

# This Action, as the template names it: the commit of a release and its tag (ADR-7). Before
# 1.0.0 it pinned a commit of main; a release exists now, so a pin never goes back to one.
_OWN = "ryanvmorais/tlsvigil"
_SELF = re.compile(r"^\s*(?:-\s+)?uses:\s+" + re.escape(_OWN) + r"@[0-9a-f]{40} # v\d+\.\d+\.\d+$")

# A commented channel input of the template: its name and the secret it reads.
_OFFERED = re.compile(r"^\s*#\s+([a-z-]+): \$\{\{ secrets\.([A-Z_]+) \}\}$", re.MULTILINE)

# An ATX heading; the run of "#" is its level.
_HEADING = re.compile(r"^(#{1,6}) ")

# The first cell of a table row that names an input or an output: its name in backticks.
_NAMED_ROW = re.compile(r"^\| `([a-z-]+)` \|")

# The first header cell of the inputs and of the output table, in each README's language.
_TABLE_HEADERS = {"en": ("Input", "Output"), "pt-BR": ("Entrada", "Saída")}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _action() -> dict[str, Any]:
    """
    Read ``action.yml``.

    Returns:
        dict[str, Any]: The parsed file.
    """
    return cast(dict[str, Any], yaml.safe_load(_ACTION.read_text(encoding="utf-8")))


def _steps() -> list[dict[str, Any]]:
    """
    Give the steps of the composite Action.

    Returns:
        list[dict[str, Any]]: The steps, in order.
    """
    return cast(list[dict[str, Any]], _action()["runs"]["steps"])


def _step(prefix: str) -> dict[str, Any]:
    """
    Give the one step that uses an Action.

    Args:
        prefix (str): The start of its ``uses:``, up to the ``@``.

    Returns:
        dict[str, Any]: The step.
    """
    found = [step for step in _steps() if str(step.get("uses", "")).startswith(prefix)]
    assert len(found) == 1, prefix
    return found[0]


def _check_step() -> dict[str, Any]:
    """
    Give the Check step, the one with ``id: run``.

    Returns:
        dict[str, Any]: The step.
    """
    found = [step for step in _steps() if step.get("id") == "run"]
    assert len(found) == 1
    return found[0]


def _bootstrap(source: Path) -> list[str]:
    """
    Build the command line of the Check step's last line, with this test's Python.

    Args:
        source (Path): What ``$TLSVIGIL_SOURCE`` holds on a runner.

    Returns:
        list[str]: The arguments of the ``exec`` line, ``$python`` and ``$TLSVIGIL_SOURCE``
            replaced; the code after ``-c`` is the file's own.
    """
    lines = [line for line in _check_step()["run"].splitlines() if line.startswith("exec ")]
    assert len(lines) == 1
    words = shlex.split(lines[0])
    assert words[:2] == ["exec", "$python"]
    assert words[-1] == "$TLSVIGIL_SOURCE"
    return [sys.executable, *words[2:-1], str(source)]


def _run(argv: list[str], cwd: Path, output: Path) -> subprocess.CompletedProcess[str]:
    """
    Run the bootstrap with an invalid ``notify``, so the module stops at the inputs.

    Args:
        argv (list[str]): The command line, from :func:`_bootstrap`.
        cwd (Path): The working directory, the workspace of a runner.
        output (Path): The file ``GITHUB_OUTPUT`` names.

    Returns:
        subprocess.CompletedProcess[str]: The finished run, its streams captured.
    """
    environ = {name: value for name, value in os.environ.items() if not name.startswith("GITHUB_")}
    environ = {name: value for name, value in environ.items() if not name.startswith(INPUT_PREFIX)}
    environ[input_variable("notify")] = "maybe"
    environ[input_variable("fail-on-attention")] = "false"
    environ["GITHUB_OUTPUT"] = str(output)
    return subprocess.run(
        argv,
        cwd=cwd,
        env=environ,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )


# ---------------------------------------------------------------------------
# The metadata (RF-10)
# ---------------------------------------------------------------------------


def test_the_metadata_has_what_the_marketplace_lists() -> None:
    action = _action()
    assert action["name"] == "TLSVigil"
    assert action["description"].strip()
    assert action["author"].strip()
    assert action["branding"] == {"icon": "shield", "color": "blue"}
    assert action["runs"]["using"] == "composite"


def test_the_inputs_are_the_modules_in_order_each_with_a_description() -> None:
    inputs = _action()["inputs"]
    assert tuple(inputs) == INPUTS
    for name, spec in inputs.items():
        assert str(spec.get("description", "")).strip(), name
        assert "default" in spec, name


def test_the_defaults_are_those_of_the_design() -> None:
    inputs = _action()["inputs"]
    assert inputs["config"]["default"] == "tlsvigil.toml"
    assert inputs["notify"]["default"] == "true"
    assert inputs["fail-on-attention"]["default"] == "false"
    assert inputs["github-token"]["default"] == "${{ github.token }}"
    empty = {"lang", *INPUTS[INPUTS.index("telegram-token") :]}
    assert {name for name in INPUTS if inputs[name]["default"] == ""} == empty


def test_the_output_is_the_exit_code_of_the_check_step() -> None:
    outputs = _action()["outputs"]
    assert list(outputs) == ["exit-code"]
    assert outputs["exit-code"]["description"].strip()
    assert outputs["exit-code"]["value"] == "${{ steps.run.outputs.exit-code }}"
    assert _check_step()["id"] == "run"


# ---------------------------------------------------------------------------
# The pins and the shell (RNF-01, RNF-02)
# ---------------------------------------------------------------------------


def test_every_uses_is_pinned_to_a_full_sha_with_its_version() -> None:
    lines = [line for line in _ACTION.read_text(encoding="utf-8").splitlines() if _USES.match(line)]
    # Positive control: the restore and the save are both found, so the check ran on them.
    assert len(lines) == 2
    assert [line for line in lines if not _PINNED.match(line)] == []


def test_only_actions_of_github_are_used() -> None:
    used = [str(step["uses"]) for step in _steps() if "uses" in step]
    assert used and all(uses.startswith("actions/") for uses in used)


def test_no_run_holds_an_expression() -> None:
    runs = [str(step["run"]) for step in _steps() if "run" in step]
    # Positive control: the Check step's script is among them.
    assert len(runs) == 1 and "exec " in runs[0]
    assert [run for run in runs if "${{" in run] == []
    assert all(step.get("shell") == "bash" for step in _steps() if "run" in step)


def test_every_input_reaches_the_check_step_by_its_variable() -> None:
    env = _check_step()["env"]
    expected = {input_variable(name): f"${{{{ inputs.{name} }}}}" for name in INPUTS}
    assert {name: value for name, value in env.items() if name.startswith(INPUT_PREFIX)} == expected
    assert env["TLSVIGIL_SOURCE"] == "${{ github.action_path }}/src"
    assert env["TLSVIGIL_STATE_DIR"] == "${{ runner.temp }}/tlsvigil-state"


# ---------------------------------------------------------------------------
# The state (RF-05; ADR-4)
# ---------------------------------------------------------------------------


def test_the_steps_are_restore_check_save_in_that_order() -> None:
    steps = _steps()
    assert len(steps) == 3
    assert str(steps[0]["uses"]).startswith(_RESTORE)
    assert steps[1]["id"] == "run"
    assert str(steps[2]["uses"]).startswith(_SAVE)


def test_the_restore_runs_with_notify_and_by_the_prefix() -> None:
    restore = _step(_RESTORE)
    assert restore["if"] == "inputs.notify == 'true'"
    assert restore["with"]["restore-keys"] == "tlsvigil-state-"
    assert str(restore["with"]["key"]).startswith("tlsvigil-state-")


def test_the_save_runs_always_and_only_for_a_written_state() -> None:
    # The whole expression: each term found apart would let an `&&` become an `||`.
    assert _step(_SAVE)["if"] == (
        "always() && inputs.notify == 'true' && steps.run.outputs.state == 'written'"
    )


def test_the_save_keeps_the_path_and_the_key_of_the_restore() -> None:
    restore, save = _step(_RESTORE)["with"], _step(_SAVE)["with"]
    assert save["path"] == restore["path"] == "${{ runner.temp }}/tlsvigil-state"
    key = "tlsvigil-state-${{ github.run_id }}-${{ github.run_attempt }}"
    assert save["key"] == restore["key"] == key


# ---------------------------------------------------------------------------
# The bootstrap (ADR-2)
# ---------------------------------------------------------------------------


def test_the_bootstrap_ignores_a_json_py_planted_in_the_workspace(tmp_path: Path) -> None:
    """The module runs, not the workspace's ``json.py``: ``-I`` keeps it off ``sys.path``."""
    (tmp_path / "json.py").write_text('raise SystemExit("planted json.py ran")\n', encoding="utf-8")
    output = tmp_path / "output.txt"
    result = _run(_bootstrap(_SOURCE), tmp_path, output)
    assert "planted" not in result.stdout + result.stderr
    assert result.returncode == 2
    assert "::error title=TLSVigil::" in result.stdout
    assert output.read_text(encoding="utf-8") == "exit-code=2\n"


def test_the_planted_json_py_runs_without_isolation(tmp_path: Path) -> None:
    """Positive control: the same line without ``-I`` runs the planted file."""
    (tmp_path / "json.py").write_text('raise SystemExit("planted json.py ran")\n', encoding="utf-8")
    argv = [word for word in _bootstrap(_SOURCE) if word != "-I"]
    result = _run(argv, tmp_path, tmp_path / "output.txt")
    assert "planted json.py ran" in result.stderr
    assert result.returncode == 1


def test_the_bootstrap_runs_the_module_isolated_and_in_utf8_mode() -> None:
    # -I is proven above by what it does; -X utf8 matters on a Windows log only, so its words
    # are held here.
    assert _bootstrap(_SOURCE)[1:5] == ["-I", "-X", "utf8", "-c"]


# ---------------------------------------------------------------------------
# The script of the Check step: the version check and the choice of Python (ADR-2)
# ---------------------------------------------------------------------------


# The version check of the Check step: the code after `-c` in the loop over the candidates.
_PROBE = re.compile(r"-c '([^']*version_info[^']*)'")


@pytest.mark.parametrize(
    ("version", "too_old"),
    [
        pytest.param((3, 11, 9, "final", 0), True, id="3.11.9"),
        pytest.param((3, 12, 0, "alpha", 1), False, id="3.12.0a1"),
        pytest.param((3, 12, 0, "final", 0), False, id="3.12.0"),
        pytest.param((4, 0, 0, "final", 0), False, id="4.0.0"),
    ],
)
def test_the_version_check_refuses_a_python_older_than_3_12(
    monkeypatch: pytest.MonkeyPatch, version: tuple[int | str, ...], too_old: bool
) -> None:
    (probe,) = _PROBE.findall(_check_step()["run"])
    monkeypatch.setattr(sys, "version_info", version)

    with pytest.raises(SystemExit) as caught:
        exec(probe, {})

    # sys.exit(True) is exit 1, a refusal; sys.exit(False) is exit 0.
    assert caught.value.code is too_old


def _bash() -> str:
    """
    Find the bash that runs the Check step's script.

    Returns:
        str: Its path; the test is skipped when there is none, or only the launcher of WSL,
            which runs the bash of another system.
    """
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not installed")
    if Path(bash).parent.name.lower() == "system32":
        pytest.skip("the bash on the path is the launcher of WSL")
    return bash


def _run_script(tmp_path: Path, stand_ins: dict[str, str]) -> tuple[int, list[str], str]:
    """
    Run the whole script of the Check step with only some stand-ins on the path.

    Args:
        tmp_path (Path): The workspace.
        stand_ins (dict[str, str]): Each command name and the shell lines it runs.

    Returns:
        tuple[int, list[str], str]: The exit code, the lines of the log, and ``GITHUB_OUTPUT``.
    """
    folder = tmp_path / "bin"
    folder.mkdir()
    for name, body in stand_ins.items():
        path = folder / name
        # The shebang makes the file a command for bash on every system, Git Bash included.
        path.write_bytes(f"#!/bin/sh\n{body}\n".encode())
        path.chmod(0o755)
    script = tmp_path / "check.sh"
    script.write_bytes(_check_step()["run"].encode())
    output = tmp_path / "output.txt"
    environ = {name: value for name, value in os.environ.items() if not name.startswith("GITHUB_")}
    environ = {name: value for name, value in environ.items() if not name.startswith(INPUT_PREFIX)}
    environ |= {
        "PATH": str(folder),
        "TLSVIGIL_SOURCE": str(_SOURCE),
        "GITHUB_OUTPUT": str(output),
        input_variable("notify"): "maybe",
        input_variable("fail-on-attention"): "false",
    }
    result = subprocess.run(
        [_bash(), str(script)],
        cwd=tmp_path,
        env=environ,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    written = output.read_bytes().decode("utf-8") if output.exists() else ""
    return result.returncode, result.stdout.splitlines(), written


# A stand-in that runs this test's Python, which is 3.12 or later.
_REAL = f'exec "{Path(sys.executable).as_posix()}" "$@"'

# What the module writes for the invalid notify of _run_script: proof that it ran.
_MODULE_RAN = ["::error title=TLSVigil::the input notify must be true or false"]


def test_without_a_python_the_step_fails_with_exit_code_two(tmp_path: Path) -> None:
    code, log, output = _run_script(tmp_path, {})

    assert code == 2
    assert log == [
        "::error title=TLSVigil::Python 3.12 or later was not found on the runner. "
        "Add a step with actions/setup-python before this one."
    ]
    assert output == "exit-code=2\n"


def test_a_python3_that_fails_the_version_check_gives_way_to_python(tmp_path: Path) -> None:
    code, log, output = _run_script(tmp_path, {"python3": "exit 1", "python": _REAL})

    assert (code, log, output) == (2, _MODULE_RAN, "exit-code=2\n")


def test_python3_is_tried_before_python(tmp_path: Path) -> None:
    # The python stand-in passes the version check too, so only the order decides.
    code, log, output = _run_script(
        tmp_path, {"python3": _REAL, "python": "echo wrong python; exit 0"}
    )

    assert (code, log, output) == (2, _MODULE_RAN, "exit-code=2\n")


# ---------------------------------------------------------------------------
# The configurations of the CI job (RF-12)
# ---------------------------------------------------------------------------


def test_the_refused_configuration_names_only_a_closed_loopback_port() -> None:
    config = load_config(_DATA / "refused.toml")
    assert [(entry.host, entry.port) for entry in config.hosts] == [("127.0.0.1", 1)]
    assert config.domains == () and config.notifications is None


def test_the_telegram_configuration_turns_on_telegram_only() -> None:
    config = load_config(_DATA / "telegram.toml")
    assert [(entry.host, entry.port) for entry in config.hosts] == [("127.0.0.1", 1)]
    assert config.domains == ()
    assert config.notifications is not None
    assert config.notifications.channels == (Channel.TELEGRAM,)


# ---------------------------------------------------------------------------
# The template's workflow (RF-08, RF-09, RNF-06, RNF-07)
# ---------------------------------------------------------------------------


def _workflow() -> dict[Any, Any]:
    """
    Read the template's workflow.

    Returns:
        dict[Any, Any]: The parsed file; YAML 1.1 reads the key ``on`` as ``True``, so the keys
            are not all strings.
    """
    return cast(dict[Any, Any], yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8")))


def _triggers() -> dict[str, Any]:
    """
    Give the triggers of the template's workflow.

    Returns:
        dict[str, Any]: The ``on:`` mapping, by event name.
    """
    workflow = _workflow()
    return cast(dict[str, Any], workflow.get("on", workflow.get(True)))


def _template_steps() -> list[dict[str, Any]]:
    """
    Give the steps of the template's one job.

    Returns:
        list[dict[str, Any]]: The steps, in order.
    """
    jobs = _workflow()["jobs"]
    assert list(jobs) == ["check"]
    return cast(list[dict[str, Any]], jobs["check"]["steps"])


def test_every_uses_of_the_template_is_pinned_to_a_full_sha() -> None:
    lines = [
        line for line in _WORKFLOW.read_text(encoding="utf-8").splitlines() if _USES.match(line)
    ]
    # Positive control: the checkout and the Action are both found, so the check ran on them.
    assert len(lines) == 2
    assert [line for line in lines if not (_PINNED.match(line) or _SELF.match(line))] == []


def test_the_template_checks_out_without_credentials_and_runs_this_action() -> None:
    steps = _template_steps()
    assert [str(step["uses"]).split("@")[0] for step in steps] == ["actions/checkout", _OWN]
    assert steps[0]["with"] == {"persist-credentials": False}
    assert all(str(step.get("name", "")).strip() for step in steps)
    assert [step for step in steps if "run" in step] == []


def test_the_template_runs_daily_by_hand_and_on_a_change_of_the_configuration() -> None:
    triggers = _triggers()
    assert set(triggers) == {"schedule", "workflow_dispatch", "push"}
    assert triggers["push"] == {"branches": ["main"], "paths": ["tlsvigil.toml"]}
    crons = [str(entry["cron"]) for entry in triggers["schedule"]]
    assert len(crons) == 1
    minute, hour, *days = crons[0].split()
    # Once a day, at a minute off the top of the hour, when the scheduler is busiest.
    assert minute.isdigit() and int(minute) != 0 and hour.isdigit()
    assert days == ["*", "*", "*"]


def test_the_template_never_runs_on_a_pull_request() -> None:
    assert {"pull_request", "pull_request_target"} & set(_triggers()) == set()


def test_the_template_asks_for_two_permissions_only() -> None:
    assert _workflow()["permissions"] == {"contents": "read", "issues": "write"}
    assert "permissions" not in _workflow()["jobs"]["check"]


def test_the_template_queues_a_second_run_instead_of_cancelling() -> None:
    assert _workflow()["concurrency"] == {"group": "tlsvigil", "cancel-in-progress": False}


def test_the_template_job_has_a_timeout() -> None:
    timeout = _workflow()["jobs"]["check"]["timeout-minutes"]
    assert isinstance(timeout, int) and 0 < timeout <= 30


def test_the_template_offers_every_channel_input_commented() -> None:
    """The commented ``with:`` lists the channel inputs of ``action.yml``, in order."""
    text = _WORKFLOW.read_text(encoding="utf-8")
    offered = [(match.group(1), match.group(2)) for match in _OFFERED.finditer(text)]
    # Each secret is named after the variable the input becomes (spec 005, RF-03), the default
    # token excepted: the Action passes the workflow's own.
    expected = [
        (name, variable) for name, variable in CHANNEL_INPUTS.items() if name != "github-token"
    ]
    assert offered == expected
    assert {name for name, _ in expected} <= set(_action()["inputs"])


# ---------------------------------------------------------------------------
# The template's configuration and READMEs (RF-08)
# ---------------------------------------------------------------------------


def _headings(path: Path) -> list[int]:
    """
    List the heading levels of a Markdown file, outside fenced code blocks.

    Args:
        path (Path): The Markdown file.

    Returns:
        list[int]: One level (1 to 6) per heading, in order.
    """
    levels: list[int] = []
    fenced = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced and (match := _HEADING.match(line)):
            levels.append(len(match.group(1)))
    return levels


def _table_lines(path: Path) -> int:
    """
    Count the table lines of a Markdown file.

    Args:
        path (Path): The Markdown file.

    Returns:
        int: The lines that start with ``|``, header and separator included.
    """
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("|"))


def test_the_template_configuration_loads_with_the_github_channel() -> None:
    config = load_config(_TEMPLATE / "tlsvigil.toml")
    assert [(entry.host, entry.port) for entry in config.hosts] == [("example.com", 443)]
    assert [entry.domain for entry in config.domains] == ["example.com"]
    assert config.notifications is not None
    assert config.notifications.channels == (Channel.GITHUB,)


def test_both_template_readmes_have_the_same_headings() -> None:
    english = _headings(_TEMPLATE / "README.md")
    # Positive control: the title and the five sections are found.
    assert len(english) == 6
    assert _headings(_TEMPLATE / "README.pt-BR.md") == english


def test_both_template_readmes_have_the_same_table() -> None:
    english = _table_lines(_TEMPLATE / "README.md")
    assert english > 2
    assert _table_lines(_TEMPLATE / "README.pt-BR.md") == english


# ---------------------------------------------------------------------------
# The READMEs of this repository (RF-11, RF-12)
# ---------------------------------------------------------------------------


def _yaml_blocks(path: Path) -> list[str]:
    """
    Collect the fenced YAML blocks of a Markdown file.

    Args:
        path (Path): The Markdown file.

    Returns:
        list[str]: The text of each block, without its fences, every line ending in a newline.
    """
    blocks: list[str] = []
    current: list[str] | None = None
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        if current is None:
            if line.rstrip("\n") == "```yaml":
                current = []
        elif line.startswith("```"):
            blocks.append("".join(current))
            current = None
        else:
            current.append(line)
    return blocks


def _named_rows(path: Path, first_cell: str) -> list[str]:
    """
    Give the names in the first column of the table whose header starts with a given cell.

    Args:
        path (Path): The Markdown file.
        first_cell (str): The text of the first header cell.

    Returns:
        list[str]: The backticked name of each data row, in order; a row without one ends the
            list, so that it shows up as a difference.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"| {first_cell} |"))
    names: list[str] = []
    for line in lines[start + 2 :]:
        match = _NAMED_ROW.match(line)
        if not match:
            break
        names.append(match.group(1))
    return names


@pytest.mark.parametrize("lang", list(_READMES))
def test_the_readme_workflow_is_the_templates_word_for_word(lang: str) -> None:
    blocks = [block for block in _yaml_blocks(_READMES[lang]) if f"uses: {_OWN}@" in block]
    assert blocks == [_WORKFLOW.read_text(encoding="utf-8")]


@pytest.mark.parametrize("lang", list(_READMES))
def test_the_readme_inputs_table_names_every_input_in_order(lang: str) -> None:
    header = _TABLE_HEADERS[lang][0]
    assert tuple(_named_rows(_READMES[lang], header)) == INPUTS


@pytest.mark.parametrize("lang", list(_READMES))
def test_the_readme_output_table_names_every_output(lang: str) -> None:
    header = _TABLE_HEADERS[lang][1]
    assert _named_rows(_READMES[lang], header) == list(_action()["outputs"])
