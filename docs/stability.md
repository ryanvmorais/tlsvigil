# Stability and versioning

From `1.0.0` TLSVigil follows [Semantic Versioning](https://semver.org/): `MAJOR.MINOR.PATCH`.
This page says what that promises, what it does not, and how a change is announced. Every release
is described in the [changelog](../CHANGELOG.md).

| Release | What it may contain |
|---|---|
| **Patch** (`1.0.x`) | Bug fixes, security fixes, documentation. |
| **Minor** (`1.x.0`) | New flags, configuration keys, Action inputs and JSON keys; new channels; tuned defaults (see below); everything backward compatible with the promise on this page. |
| **Major** (`x.0.0`) | A change that breaks something promised below. Always marked **Breaking:** in the changelog. |

## What is stable

Within one major version these do not change in a way that breaks a script, a workflow or a
configuration file:

| Surface | The promise |
|---|---|
| **Command line** | The `check` command, `--version`, and the options in `--help`. A flag is renamed or removed only in a major release. |
| **Exit codes** | `0` every result is `ok` or `unknown` · `1` at least one result needs attention · `2` nothing was checked (usage, configuration, nothing to check) · `3` an internal error · `4` a notification was not delivered. |
| **Configuration** | The keys of `tlsvigil.toml` and the forms of their values, as the README lists them. A key is not renamed or removed within a major version; an unknown key is an error, so a typo never passes silently. |
| **Environment variables** | The names the channels read (`GITHUB_TOKEN`, `GITHUB_REPOSITORY` and the `TLSVIGIL_*` variables) and the forms of their values. |
| **Statuses** | A result is one of `ok`, `expiring`, `invalid`, `error` or `unknown`, and which of them need attention does not change. |
| **JSON output** | The document `--json` writes carries `schema_version`. Within a schema version a key is never renamed, removed or given another type; new keys may be added, so a consumer ignores keys it does not know. The values of `reason` and `error_kind` may gain new members in a minor release. Changing the shape raises `schema_version` and is a major release. |
| **The Action** | Its inputs, their defaults, and the `exit-code` output. An input is not renamed or removed within a major version, and a run goes red for the same exit codes. |
| **The GitHub issue** | An upgrade within a major version keeps finding, updating and closing the issue an earlier version opened, so a warning that lasts across an upgrade stays one issue. |
| **Safety defaults** | What decides what TLSVigil connects to and what it trusts never gets looser: the certificate date is read only from a verified chain, the network reaches only the hosts listed and the RDAP server the IANA bootstrap names, and a secret never reaches an output. |

## What may change in a minor or patch release

- **The text of the output and of the notifications.** The terminal lines, the error messages, and
  the title, body and comments of the issue, the Telegram message and the e-mail are written for
  people and can be reworded. Use the JSON output or the exit code to automate.
- **Tuned defaults,** such as the default `timeout` or a `warn_days`. They are listed in the
  changelog under **Changed**.
- **The reminder days** of a warning (today 14, 7, 3, 1 and 0). A change is listed in the
  changelog.
- **The state file.** Its format is internal and carries a version. A release that changes it
  raises that version, and the first run after the upgrade starts from an empty state: each
  current warning is told once more, never hidden. Such a release says so under **Changed**.
- **Supported Python versions.** The minimum is `3.12`; a Python version that has reached its end
  of life can be dropped in a minor release, with notice in the changelog.
- **A security fix** may change behaviour in any release if that is what the fix needs.

## What is not covered

- **The Python API.** The package is typed (`py.typed`) and its modules can be imported, but only
  the command line, the configuration, the JSON output and the Action are the compatibility
  surface. Module and function names can change in any release.
- **Files in `docs/`, `specs/` and `tests/`** describe the project; they are not an interface.

## Deprecations and breaking changes

A feature that is going away is first **deprecated**: it keeps working for at least one minor
release, a warning says what replaces it, and the changelog lists it under **Deprecated**. It is
removed in the next major release and marked **Breaking:**. A breaking change never lands in a
minor or patch release, except a security fix that cannot be done any other way.

## Supported platforms

The test suite runs in CI on Linux and on Windows, with Python 3.12, 3.13, 3.14 and 3.15. The
Action is run in CI on GitHub-hosted Linux, Windows and macOS runners. A platform-specific bug is
welcome as an [issue](https://github.com/ryanvmorais/tlsvigil/issues).
