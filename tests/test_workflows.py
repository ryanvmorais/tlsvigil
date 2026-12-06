"""
Tests for the repository's own workflows, ``.github/workflows/``, the release above all.

A workflow is code that runs with the repository's permissions, and the release one publishes
what cannot be taken back, so the properties a review would look for are held here: every
``uses:`` is pinned to a full commit SHA, pypi.org is reached only from a published Release and
TestPyPI only by hand, only the two publish jobs can ask for an OIDC token, and the build that is
published passes the same package check as CI. The lock audit also goes through the filter that
fails only on high, critical or unknown severity. Isolation: only the workflow files are read, with
:func:`yaml.safe_load`; nothing runs.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, cast

import yaml

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------


_ROOT = Path(__file__).resolve().parents[1]
_WORKFLOWS = _ROOT / ".github" / "workflows"
_RELEASE = _WORKFLOWS / "release.yml"
_CI = _WORKFLOWS / "ci.yml"
# The workflows that run pip-audit over the lock.
_AUDITS = ("ci.yml", "pip-audit.yml")

# A `uses:` line pinned to a full commit SHA and followed by its version comment: a tag or a
# branch can be moved to other code; a SHA cannot.
_PINNED = re.compile(r"^\s*(?:-\s+)?uses:\s+[\w.-]+/[\w./-]+@[0-9a-f]{40} # v\d+(?:\.\d+)*$")
_USES = re.compile(r"^\s*(?:-\s+)?uses:")
# The CI runs the Action of its own checkout, which has no version to pin.
_LOCAL = re.compile(r"^\s*(?:-\s+)?uses:\s+\./$")

_PUBLISH = "pypa/gh-action-pypi-publish@"
_PACKAGE_CHECK = "uv run --no-project python scripts/check-package.py dist"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _jobs(path: Path) -> dict[str, dict[str, Any]]:
    """
    Read the jobs of a workflow.

    Args:
        path (Path): The workflow file.

    Returns:
        dict[str, dict[str, Any]]: Each job by its id.
    """
    document = cast(dict[str, Any], yaml.safe_load(path.read_text(encoding="utf-8")))
    return cast(dict[str, dict[str, Any]], document["jobs"])


def _runs(job: dict[str, Any]) -> str:
    """
    Join the scripts of a job's steps.

    Args:
        job (dict[str, Any]): The job.

    Returns:
        str: Every `run:` of the job, one after another.
    """
    return "\n".join(str(step["run"]) for step in job["steps"] if "run" in step)


# ---------------------------------------------------------------------------
# Every workflow
# ---------------------------------------------------------------------------


def test_every_uses_of_the_workflows_is_pinned_to_a_full_sha() -> None:
    lines = [
        (path.name, line)
        for path in sorted(_WORKFLOWS.glob("*.yml"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if _USES.match(line) and not _LOCAL.match(line)
    ]
    # Positive control: the release's publish steps are among the lines, so the check ran on them.
    assert sum(name == "release.yml" and _PUBLISH in line for name, line in lines) == 2
    assert [(name, line) for name, line in lines if not _PINNED.match(line)] == []


def test_only_the_job_that_runs_the_local_action_skips_the_pin() -> None:
    local = [
        path.name
        for path in sorted(_WORKFLOWS.glob("*.yml"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if _LOCAL.match(line)
    ]
    assert local and set(local) == {"ci.yml"}


# ---------------------------------------------------------------------------
# The release
# ---------------------------------------------------------------------------


def test_pypi_is_reached_only_from_a_published_release() -> None:
    pypi = _jobs(_RELEASE)["pypi"]
    assert pypi["if"] == "github.event_name == 'release'"
    assert pypi["environment"]["name"] == "pypi"
    publish = [step for step in pypi["steps"] if str(step.get("uses", "")).startswith(_PUBLISH)]
    # The default index of the publish Action is pypi.org: no other is named.
    assert len(publish) == 1 and "with" not in publish[0]


def test_testpypi_is_reached_only_by_hand() -> None:
    testpypi = _jobs(_RELEASE)["testpypi"]
    assert testpypi["if"] == "github.event_name == 'workflow_dispatch'"
    assert testpypi["environment"]["name"] == "testpypi"
    publish = [step for step in testpypi["steps"] if str(step.get("uses", "")).startswith(_PUBLISH)]
    assert len(publish) == 1
    assert publish[0]["with"] == {"repository-url": "https://test.pypi.org/legacy/"}


def test_only_the_publish_jobs_can_ask_for_an_oidc_token() -> None:
    document = cast(dict[str, Any], yaml.safe_load(_RELEASE.read_text(encoding="utf-8")))
    assert document["permissions"] == {"contents": "read"}
    minting = {
        name
        for name, job in _jobs(_RELEASE).items()
        if job.get("permissions", {}).get("id-token") == "write"
    }
    assert minting == {"testpypi", "pypi"}


def test_both_publish_jobs_publish_the_checked_build() -> None:
    jobs = _jobs(_RELEASE)
    assert jobs["pypi"]["needs"] == "build" and jobs["testpypi"]["needs"] == "build"
    build = _runs(jobs["build"])
    assert '"v${version}" != "${GITHUB_REF_NAME}"' in build
    assert _PACKAGE_CHECK in build
    assert "twine check --strict dist/*" in build


def test_the_ci_package_job_runs_the_same_package_check() -> None:
    assert _PACKAGE_CHECK in _runs(_jobs(_CI)["package"])


def test_lock_audit_goes_through_the_severity_filter() -> None:
    for name in _AUDITS:
        # The long command is broken with a trailing `\`; join it before searching.
        text = re.sub(r" \\\n\s+", " ", (_WORKFLOWS / name).read_text(encoding="utf-8"))
        audits = [line for line in text.splitlines() if "pip-audit --requirement" in line]

        # pip-audit writes the JSON and the filter decides; without the filter, any advisory fails.
        assert len(audits) == 1, name
        assert "--format json --output audit.json" in audits[0], name
        assert "run: uv run --no-project scripts/audit_severity.py audit.json" in text, name
