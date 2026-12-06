# Changelog

All notable changes to TLSVigil are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/2.0.0/) and the project follows
[Semantic Versioning](https://semver.org/); what that promises is in
[docs/stability.md](docs/stability.md).

The `v0.1` to `v0.6` milestones are the steps the project was built in, each designed as a spec
under [`specs/`](specs/). None of them was released on its own: `1.0.0` is the first release and
contains all six.

## [Unreleased]

### Added

- A license for the template repository's files, [MIT No Attribution](template/LICENSE), so a
  repository made from the template can use, change or delete them with no notice to keep.

### Changed

- The README title shows the logo in white on a violet square, the colour of the TLSVigil site.
- The two README animations give time to read them: the terminal demo pauses after each output
  and holds on the verdict, and the template walkthrough stays longer on each step, with a larger
  one-line caption at the bottom that is readable on a phone.
- The template repository's README opens with the same walkthrough of its four steps, with a still
  frame for readers who prefer reduced motion.
- The README shows how to use TLSVigil (the template, the install command and the website) before
  the demo, and a status line that links to the stability promise.

## [1.0.0] - 2026-11-28

The first release.

### Added

**Checks**

- `tlsvigil check` reads the certificate of each host from a verified TLS handshake (TLS 1.2 or
  later) and reports the days left, or the reason it fails verification: expired, a name that does
  not match, an untrusted chain.
- The expiry of each domain comes from the `expiration` event of its RDAP record, at the server
  the IANA bootstrap names for the top-level domain.
- Each check is bounded by one deadline over every address of the host, each RDAP answer by a cap
  on its size, and no request follows a redirect to another host.

**Configuration and output**

- A `tlsvigil.toml` file, or `--host` and `--domain` for a quick check without one. The whole file
  is validated before any connection, every problem is printed with its place, and a token, a
  password or an address written in the file is refused.
- The result as text or as one JSON document (`--json`, schema version `1`), in English or
  Brazilian Portuguese (`--lang pt-BR`), with exit codes `0` to `4` for scripts.

**Notifications** (`--notify`)

- One GitHub issue in the repository of the run, opened when something needs attention, kept up
  to date and closed when everything is fine again, through the workflow's own token. Telegram and
  e-mail (SMTP over STARTTLS or TLS) are optional channels.
- A warning is told once, then again when it changes, as a reminder at 14, 7, 3, 1 and 0 days, and
  when it ends. The state file (`--state`) keeps what each channel was told.
- Tokens, the password and the addresses come from environment variables only, and none of them
  reaches the output, the JSON, the state file or a message.

**GitHub Action**

- A composite Action (`action.yml`) that runs the check with the runner's own Python, installs
  nothing, keeps the state in the Actions cache and writes the report to the run's summary, with
  an `exit-code` output.
- The files of a template repository under [`template/`](template/): a `tlsvigil.toml` and a daily
  workflow that pins the Action by commit SHA.

[Unreleased]: https://github.com/ryanvmorais/tlsvigil/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/ryanvmorais/tlsvigil/releases/tag/v1.0.0
