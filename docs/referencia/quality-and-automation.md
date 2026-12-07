# Quality and automation

The gate, the ruleset, the CI jobs, the release workflow and the Claude Code hooks, in detail.
[CLAUDE.md](../../CLAUDE.md) keeps the gate in one line.

- **Gate:** `ruff check` → `ruff format --check` → `mypy` (strict, over `src`, `tests` and
  `.claude/hooks`) → `pytest --cov`. The same sequence runs in `.githooks/pre-commit` and in
  `.github/workflows/ci.yml`. The repository allows squash merges only, and the `proteger-main`
  ruleset requires a pull request, linear history and the `Quality (Python 3.12)` and
  `Quality (Python 3.15)` checks; `pip-audit`, CodeQL and dependency review are not required, so a
  new CVE cannot block the PR that fixes it. The CI also runs a `package` job (build,
  `scripts/check-package.py`, `twine check`, a clean install) and an `Action` job, which runs
  `uses: ./` five times on Linux, Windows and macOS against `tests/data/action/` and compares each
  outcome and `exit-code`; neither is required by the ruleset.
- **Release:** `release.yml` publishes to PyPI from a published GitHub Release (tag `vX.Y.Z`,
  checked against `pyproject.toml`) and to TestPyPI when started by hand, with Trusted Publishing
  and no stored token; the steps are in [docs/releasing.md](../releasing.md).
- **Claude Code hooks** (`.claude/`, run with `python`): `project_format` (PostToolUse: ruff
  `--fix` + `ruff format` on the edited `.py`), `validate` (Stop: ruff + mypy when a `.py`
  changed; pytest is left to the pre-commit hook), `guard_generated` (PreToolUse: blocks editing
  `uv.lock`), `session_start` (warns about a missing or stale `.venv` or an inactive
  `core.hooksPath`).
- **CI minutes:** free, because the repository is public. CI runs on pull requests, on pushes to
  `main` and by hand; CodeQL (as a workflow) on `main`, PRs and weekly; dependency review on PRs.
- **Weekly `pip-audit.yml`** audits `uv.lock` every Monday 09:00 (São Paulo). The CI `security` job
  and this workflow pass the pip-audit report through `scripts/audit_severity.py`, which looks the
  severity up in OSV and fails only on high, critical or unknown severity; low and moderate go to
  the log and wait for the normal update. A red run means such a vulnerability in the lock: update
  the locked version of the affected dependency.
