# CLAUDE.md

This file guides Claude Code (claude.ai/code) when working in this repository.

## Project overview

TLSVigil is an open-source TLS certificate and domain expiry monitor: a command-line tool and a
GitHub Action that warn before the certificate of a host or the registration of a domain expires.
Python `>=3.12`, standard library only (zero runtime dependencies). The certificate is read from a
verified TLS handshake; the domain expiry comes from RDAP, through the IANA bootstrap. The default
channel is one GitHub issue in the user's own repository, opened, updated and closed through the
workflow's `GITHUB_TOKEN`; Telegram and SMTP are optional.

Version `1.0.0`; the `v0.x` milestones of the build are in the roadmap of
[specs/README.md](specs/README.md). What SemVer promises is in [docs/stability.md](docs/stability.md),
and how a release goes in [docs/releasing.md](docs/releasing.md). Everything is specified in
[specs/](specs/) first. Releasing and announcing are the maintainer's acts.

Everything in the repository is English, except `README.pt-BR.md` (see Conventions).

## Common commands

```bash
# Create/update the environment from pyproject.toml + uv.lock (includes the dev group)
uv sync

# Run the CLI from the source tree (exit 0 all fine, 1 needs attention, 2 nothing checked, 3 bug,
# 4 a notification not delivered)
uv run tlsvigil --version
uv run tlsvigil check --host example.com --domain example.com
uv run tlsvigil check --config tlsvigil.local.toml --json --lang pt-BR

# Deliver to the channels of [notifications] (their variables below must be set)
uv run tlsvigil check --config tlsvigil.local.toml --notify --state .tlsvigil-state.json

# Run the tests (one file, then one test)
uv run pytest
uv run pytest tests/test_cli.py
uv run pytest tests/test_cli.py::test_version_prints_the_installed_version_and_exits_zero

# The quality gate, in the same order as the pre-commit hook and the CI
uv run ruff check .
uv run black --check .
uv run mypy
uv run pytest --cov

# Format what you changed (the Claude hook does this on every edit)
uv run ruff check --fix . && uv run black .

# Activate the versioned pre-commit hook (once per clone)
git config core.hooksPath .githooks

# Build the sdist and wheel locally and check them (the CI `package` job does the same)
uv build && uv run --no-project python scripts/check-package.py dist
```

## Environment variables

Configuration is a TOML file, `tlsvigil.toml` or `--config PATH` (spec 004). With `--notify`, the
channels listed in `[notifications]` read their secrets and addresses from the environment (spec
005, RF-03), and only those channels' variables are read; a key in the file that looks like one of
them is a configuration error.

| Variable | Channel | Form |
|---|---|---|
| `GITHUB_TOKEN` | `github` | the workflow's token, with `permissions: issues: write` |
| `GITHUB_REPOSITORY` | `github` | `owner/name`; set by GitHub Actions |
| `TLSVIGIL_TELEGRAM_TOKEN` | `telegram` | `<digits>:<letters, digits, _ and ->` |
| `TLSVIGIL_TELEGRAM_CHAT_ID` | `telegram` | an integer, possibly negative, or `@name` |
| `TLSVIGIL_SMTP_USERNAME`, `TLSVIGIL_SMTP_PASSWORD` | `smtp` | ASCII, no control character |
| `TLSVIGIL_SMTP_FROM`, `TLSVIGIL_SMTP_TO` | `smtp` | one bare address; one or more, separated by commas |

In CI they come from the secret store, never from a file in the repository. A local
`tlsvigil.local.toml`, `.env` and the default state file `.tlsvigil-state.json` are ignored.

## Architecture

`tlsvigil check` validates the whole configuration first (`config.py`, spec 004), then runs the
certificate checks (`certificate.py`, spec 002) and the domain checks over RDAP (`rdap.py`, spec
003), both through the bounded HTTPS and connection helpers of `https.py`, and renders the report
(`output.py`, with every sentence in `i18n.py`). With `--notify` (spec 005), `notify.py` loads the
state, asks `alerts.py` what each channel has to hear, delivers through `github.py`, `telegram.py`
and `mail.py`, and saves the state once. `action.yml` and `action.py` (spec 006) run the same
command in a workflow; `template/` holds the files of the `tlsvigil-template` repository. The module
tree, the flow of a run and the detailed map of what to read are in
[docs/referencia/architecture.md](docs/referencia/architecture.md).

```text
src/tlsvigil/   # the package (standard library only)
tests/          # pytest; local TLS, HTTPS and SMTP servers and fake APIs; the network guard (autouse)
specs/          # spec-driven development: requirements → design → tasks per feature
docs/           # stack.md, stability.md, releasing.md, referencia/, images/, demo/
scripts/        # check-package.py: the sdist, the wheel and the PyPI README (CI and release);
                #   audit_severity.py: the severity filter of the pip-audit report (CI and weekly)
action.yml      # the composite Action: restore the state, run action.py, save the state
template/       # the template repository's files (workflow pinned to this Action, READMEs, LICENSE)
.githooks/      # versioned pre-commit hook (core.hooksPath)
.claude/        # Claude Code hooks: format on edit, validate at turn end, guard uv.lock
.github/        # CI, release (PyPI), CodeQL, dependency review, weekly pip-audit, Dependabot, templates
CHANGELOG.md    # Keep a Changelog; a user-visible change adds its entry to [Unreleased]
uv.lock         # never edit by hand (generated; a hook blocks it)
```

### Before you touch…

The ADRs and deviations behind each line are in the table of
[docs/referencia/architecture.md](docs/referencia/architecture.md#before-you-touch).

| You are changing | Read first |
|---|---|
| `pyproject.toml` (dependencies, the PyPI README) | spec `001` (ADR-1) |
| `certificate.py` | spec `002` |
| `rdap.py`, `https.py` | specs `003` and `005` (ADR-1); every socket read goes through `_DeadlineReader`, every connection through `open_connection` |
| `config.py`, `cli.py`, `output.py`, `i18n.py` | spec `004`, and `005` for `--notify`, exit `4` and the Redactor |
| `alerts.py`, `state.py`, `notify.py`, `environment.py`, `messages.py` | spec `005` |
| `github.py`, `telegram.py`, `mail.py` | spec `005` (RF-08 to RF-10); STARTTLS is required, never opportunistic |
| the test servers and the network guard (`tests/`) | specs `002`, `003` and `005` |
| `action.yml`, `action.py`, `template/` | spec `006`; the workflow and the inputs tables are copied word for word into both READMEs (`tests/test_action_files.py`) |
| `README.md`, `README.pt-BR.md` | the two READMEs rule below and the README tests |
| `.github/workflows/`, `release.yml`, `scripts/check-package.py` | [docs/releasing.md](docs/releasing.md); the ruleset requires the `Quality` checks by name |

### Do not regress

- ⚠️ **Zero runtime dependencies** is the product promise: `dependencies = []`, and the CI
  `package` job fails if the wheel declares one (ADR-1).
- ⚠️ **The certificate date comes from a verified chain only.** A failed verification is a
  finding, never a reason to retry without verification (`CERT_NONE`) to read the date.
- ⚠️ **The network reaches only what the configuration names**: the hosts listed, and the RDAP
  server the IANA bootstrap names for the top-level domain, over HTTPS, with a timeout and a cap on
  the size of the answer, and no redirect to another host.
- ⚠️ **Secrets never reach an output**: the GitHub token, a Telegram token or an SMTP password
  appear in no text, JSON, log line, issue or error message.
- ⚠️ **External text is data**: what comes from a certificate, an RDAP answer or the configuration
  reaches an issue or a notification as plain text, never as markup, a link or a mention.
- ⚠️ **Tests never reach the network**: a local server on `127.0.0.1` or a recorded answer.
  The autouse guard in `tests/network_guard.py` fails any other lookup or connection.
- ⚠️ **Every `ssl.SSLContext` sets `minimum_version` explicitly**, in the tests too (CodeQL
  `py/insecure-protocol`); the TLS 1.1 test triggers that alert on purpose.

## Conventions

- **Language:** code, commits, branches, docstrings and docs in English (open source). User-facing
  CLI text: English (default) and Brazilian Portuguese, chosen by `--lang` (spec 004). The one
  documentation exception is `README.pt-BR.md`, the Portuguese README for the Brazilian audience:
  keep it in step with `README.md` in the same PR; `tests/test_readme_pt_br.py` compares their
  headings and tables, `tests/test_readme_config.py` loads the example `tlsvigil.toml` of both,
  and `tests/test_readme_links.py` checks that the links of `README.md` still
  resolve after the build rewrites them for PyPI.
- **Impersonal text:** what is versioned speaks to whoever cloned the repository; the maintainer's
  name appears only in authorship, `CLAUDE.md`, `.claude/`, `specs/` and `template/` name no
  personal command, and no file points at one machine or at an AI session
  (`tests/test_impersonality.py`).
- **File style:** follow the file you are editing: docstrings with `Args:` / `Returns:`, full
  annotations and `# why` comments.
- **Python floor:** 3.12, tested in CI with 3.13, 3.14 and the newest stable release (3.15), on
  Linux and on Windows. Ruff and black target `py312` and mypy runs with `python_version = "3.12"`,
  so syntax newer than the floor fails the lint. Review when 3.12 reaches end of life
  (2028-10-31).
- **Changelog:** a user-visible change adds its entry under `[Unreleased]` in `CHANGELOG.md` in
  the same PR; [docs/stability.md](docs/stability.md) says what is public surface and what breaks it.
- **Commits:** Conventional Commits (`feat`, `fix`, `docs`, `chore`, `ci`, `deps`…), squash-merged.

## Quality and automation

- **Gate:** `ruff` → `black --check` → `mypy` (strict) → `pytest --cov`, the same sequence in
  `.githooks/pre-commit` and in `.github/workflows/ci.yml`; squash merges only, and the ruleset
  requires the `Quality` checks. The CI jobs, the release, the hooks and the weekly `pip-audit` are
  in [docs/referencia/quality-and-automation.md](docs/referencia/quality-and-automation.md).

## Spec-driven workflow

Features are written down in `specs/NNN-name/` (`requirements.md` → `design.md` → `tasks.md`)
with a human approval gate between phases (see [specs/README.md](specs/README.md)). Each PR has its own
branch. A change to the architecture, the commands or the configuration updates both
READMEs, this file, `docs/referencia/` and `docs/stack.md` in the same PR.

**Issue, PR or spec, depending on the size of the change:**

- **Simple** (scope evident from the diff, nothing to decide: wording, docs, dependency, CI, a
  point fix): straight to a PR.
- **Complex** (needs context, has more than one reasonable solution, changes visible behavior or
  spans more than one PR): an issue first, closed by the PR with `Closes #N`.
- **Large** (new feature, architecture, public contract, migration): a spec in `specs/`
  (requirements → design → tasks, each phase approved before the next), tracked by an issue.

When in doubt, pick the higher level.

## Dependencies

`uv` manages everything: `pyproject.toml` holds the floors (`>=`) and `uv.lock` the exact
versions of the dev tooling. Commit both together (`uv lock --check` must pass).
`exclude-newer = "7 days"` keeps a release younger than a week out of the lock, and the CI runs
`uv sync --locked`. Dependabot (`uv` and `github-actions`, Sundays, 7-day cooldown) opens the
routine PRs.

> Publishing (PyPI, GitHub Releases, the Marketplace) is the maintainer's act. A vulnerability in a
> published version is reported privately (private vulnerability reporting), never in a public
> issue, PR or commit.
