# Architecture: the module tree

Every module of `src/tlsvigil/`, the test helpers and the other folders of the repository, with what
each one does, the flow of a run, and the specs to read before touching each part.
[CLAUDE.md](../../CLAUDE.md) keeps the short map and the lines that must not regress.

## The tree

```text
src/tlsvigil/       # the package: __main__.py (python -m tlsvigil),
                    #   cli.py (argparse, check and --notify, exit codes 0 to 4, the Redactor)
                    #   config.py (tlsvigil.toml or the flags → a validated Config, every problem)
                    #   runner.py (run(): the checks in order, one shared RdapClient → a Report)
                    #   output.py (render_text(), render_json(), printable() for outside text)
                    #   i18n.py (the two languages: the catalogue, translate() and plural())
                    #   certificate.py (the verified TLS check, its result type and classify()),
                    #   rdap.py (the domain check: IANA bootstrap, RdapClient, its redirects)
                    #   https.py (request(): one bounded HTTPS exchange, any status, no redirect;
                    #     open_connection(): every address of a name under one deadline)
                    #   environment.py (the channels' variables → settings; the Redactor)
                    #   alerts.py (findings(), plan(): what a channel hears; the reminder days)
                    #   state.py (the state file: load_state(), save_state(), reset_for())
                    #   messages.py (the words of the issue, the comment, Telegram, e-mail)
                    #   github.py (GitHubChannel: find, tell, bring the issue up to date)
                    #   telegram.py (TelegramChannel: one plain-text sendMessage)
                    #   mail.py (MailChannel: smtplib bounded by one deadline and a line cap)
                    #   delivery.py (Delivery, DeliveryOutcome: what a channel did)
                    #   notify.py (notify(): state in, one plan per channel, state out)
                    #   action.py (the Action's Check step: inputs, the fenced log, summary, outputs)
tests/              # pytest; the CLI is driven through main(argv), and the docs have tests too
  runs.py           # the clock, the leaves and the RDAP registry shared by the run tests
  reports.py        # hand-built reports for the output and CLI tests (no network)
  conftest.py       # installs the network guard (autouse) and the CA and local-server fixtures
  network_guard.py  # resolve and connect on loopback only (older lookups too); else the test fails
  tls_server.py     # LocalServer: a TLS, silent or plain-text server on 127.0.0.1 and ::1
  http_server.py    # LocalHTTPServer: HTTPS routes (fixed, silent, drip, drip_head, interim,
                    #   endless, handled)
  fake_apis.py      # FakeGitHub and FakeTelegram: state in memory, headers and token checked
  smtp_server.py    # LocalSMTPServer: TLS or STARTTLS, AUTH, the commands recorded, misbehaving modes
  data/rdap/        # the hand-written RDAP answers the tests read and serve
  data/action/      # the configurations the CI "Action" job runs (a closed loopback port)
  certs.py          # the test certificates trustme does not make (self-signed, no AKI)
specs/              # spec-driven development: requirements → design → tasks per feature
docs/               # stack.md: each technology and why it was chosen;
                    #   stability.md: what SemVer promises (the public surface);
                    #   images/: the logo (one evenodd <path>), the social preview, the
                    #     terminal demo and the template's GIF (one per README, each with a
                    #     still frame for reduced motion); demo/: the recording of the terminal
                    #     demo and its two scripts
CHANGELOG.md        # Keep a Changelog; a user-visible change adds its entry to [Unreleased]
scripts/            # check-package.py: the sdist, the wheel and the PyPI README (CI and release);
                    #   audit_severity.py: the severity filter of the pip-audit report (CI and weekly)
.githooks/          # versioned pre-commit hook (core.hooksPath)
.claude/            # Claude Code hooks: format on edit, validate at turn end, guard uv.lock
.github/            # CI, release (PyPI), CodeQL, dependency review, weekly pip-audit, Dependabot,
                    #   templates
action.yml          # the composite Action: restore the state, run action.py, save the state
template/           # the template repository's files: tlsvigil.toml, the daily workflow pinned
                    #   to this Action, Dependabot, README.md, README.pt-BR.md and LICENSE (MIT-0)
uv.lock             # never edit by hand (generated; a hook blocks it)
```

## The flow of a run

`tlsvigil check` (spec 004) loads and validates the whole configuration before any connection,
runs the certificate checks (spec 002) and then the domain checks over RDAP (spec 003), and
renders the report. With `--notify` (spec 005), it also reads the channels' settings from the
environment before any check, and after the run `notify()` loads the state, asks `alerts.py` what
each channel has to hear, delivers, and saves the state once. The composite Action in `action.yml`
(spec 006) runs the source of its own commit with the runner's Python 3.12 or later, installs
nothing, passes every input as a `TLSVIGIL_INPUT_*` variable to `tlsvigil.action`, which calls the
command's `main()`, and keeps the state in the Actions cache between runs. The template's workflow
(`template/.github/workflows/tlsvigil.yml`) pins the Action by SHA, and both READMEs show it word
for word.

## Before you touch…

| You are changing | Read first |
|---|---|
| `pyproject.toml` (`dependencies`, the README rewrite for PyPI) | spec `001` (ADR-1 and the packaging decisions) |
| `src/tlsvigil/certificate.py` | spec `002` (ADR-2 on the explicit context, ADR-3 on the reasons; deviation 9 on the `idna` rule of a host, deviation 10 on the expiry counted from the epoch, deviation 11 on the cap of a failure's text) |
| `src/tlsvigil/rdap.py` | spec `003` (ADR-2 on `http.client`, ADR-3 on the deadline, ADR-4 on the size caps, ADR-5 on redirects) |
| `src/tlsvigil/https.py` | spec `005` (ADR-1) and spec `003` (ADR-3, ADR-4, deviation 9); every read of the socket, the headers included, goes through `_DeadlineReader`, and every connection through `open_connection` (spec `002`, deviation 8); the text of every failure a result keeps goes through `exception_message` or `cap_message` (spec `003`, deviation 10) |
| `tests/conftest.py`, `tests/network_guard.py`, `tests/tls_server.py` | spec `002` (ADR-4, ADR-5, deviation 7 on `::1` and deviation 8 on `slow_addresses`) |
| `tests/http_server.py`, `tests/data/rdap/` | spec `003` (ADR-7 and deviation 3 on the routes); spec `005` (RF-14) for `POST`, `PATCH` and `Route.handled` |
| `src/tlsvigil/alerts.py` (a status, an event, a reminder day) | spec `005` (RF-04 to RF-06, ADR-8; the two tables of "Findings and events") |
| `src/tlsvigil/state.py` (a field, the version, the write) | spec `005` (RF-07, ADR-2); `tests/test_state.py` lists the fields a saved file may hold |
| `src/tlsvigil/messages.py` (a message, an escape, a cap) | spec `005` (RF-11, ADR-5); `tests/test_messages.py` fails when a notification sentence holds a Markdown character |
| `src/tlsvigil/github.py` (a step, a request, a failure) | spec `005` (RF-08, ADR-3, ADR-4; the table of "The GitHub issue"); four requests at most |
| `src/tlsvigil/telegram.py` (the request, a refusal) | spec `005` (RF-09, ADR-5); no `parse_mode`, and the URL holds the token, so no part of it reaches a message |
| `src/tlsvigil/mail.py` (the session, a failure) | spec `005` (RF-10, ADR-6); `getreply` is copied from `smtplib` and must follow it; STARTTLS is required, never opportunistic |
| `tests/smtp_server.py` | spec `005` (ADR-11); it offers `AUTH` in clear on purpose, so a client that skips STARTTLS is caught |
| `src/tlsvigil/environment.py` (a variable, a form, the Redactor) | spec `005` (RF-03, ADR-7, ADR-10); `config.py` names the same variables in its secret-like keys |
| `src/tlsvigil/notify.py` (the order, the state, a channel's failure) | spec `005` (RF-01, RF-07, ADR-2; deviation 4 on `warn`); the state is saved once, in a `finally` |
| `src/tlsvigil/cli.py` (flags, exit codes, streams) | spec `004` (ADR-3 on exit `3`, ADR-7 on the test seams, deviation 5 on `--config` with `--host`); spec `005` (ADR-7 on the Redactor over every stream, ADR-9 on the new seams, exit `4`) |
| `src/tlsvigil/config.py` (keys, defaults, places) | spec `004` (ADR-2 on the validators' codes, ADR-6 on the size cap, ADR-8 on host forms); both READMEs show the keys |
| `src/tlsvigil/output.py`, the JSON shape | spec `004` (ADR-4 on escaping outside text, ADR-5 on the JSON schema version); spec `005` (RF-12) for the delivery lines and the `notifications` key |
| `src/tlsvigil/i18n.py` (a sentence or a key) | spec `004` (ADR-1); `tests/test_i18n.py` fails when a language or a key is missing |
| `README.md` or `README.pt-BR.md` | the two READMEs rule below, `tests/test_readme_pt_br.py` (headings and table rows, the variables and the Action's inputs too), `tests/test_readme_config.py` (the one `toml` block, `[notifications]` included) and `tests/test_action_files.py` (the workflow block and the inputs and output tables) |
| `action.yml` or `src/tlsvigil/action.py` | spec `006` (ADR-1 to ADR-5, ADR-8); `tests/test_action_files.py` holds the inputs to `action.INPUTS`, every `uses:` to a SHA, no `${{` in a `run:`; an input added or renamed changes the inputs table of both READMEs |
| `template/` (the workflow, `tlsvigil.toml`, its READMEs) | spec `006` (RF-08, RF-09, ADR-7; deviations 6 and 7); a change to the workflow is copied into the `## GitHub Actions` block of both READMEs, which `tests/test_action_files.py` compares word for word |
| `.github/workflows/` | the comments at the top of each workflow; the ruleset requires the `Quality` checks by name; `tests/test_workflows.py` holds every `uses:` to a SHA and the release's publish jobs to their events and environments |
| `.github/workflows/release.yml`, `scripts/check-package.py`, `[tool.hatch.build]` | `docs/releasing.md`; the trusted publishers on PyPI and TestPyPI name `release.yml` and the environments `pypi` and `testpypi`, so renaming either breaks the release |
