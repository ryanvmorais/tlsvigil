# Releasing

How a version of TLSVigil reaches PyPI and the GitHub Action users pin. Publishing is an
irreversible, public act, so it belongs to the maintainer: the workflow in
[`.github/workflows/release.yml`](../.github/workflows/release.yml) builds and checks the package,
and runs only when a Release is published or when it is started by hand. No token is stored
anywhere: PyPI [Trusted Publishing](https://docs.pypi.org/trusted-publishers/) exchanges a
short-lived OpenID Connect token from the workflow for an upload credential.

## What the workflow expects

The account side is set up once by the maintainer and is not part of this repository. What
[`release.yml`](../.github/workflows/release.yml) relies on:

- **PyPI and TestPyPI** each have a trusted publisher for this repository, the workflow
  `release.yml` and the environment `pypi` (PyPI) or `testpypi` (TestPyPI).
- **GitHub** has the environments `pypi` and `testpypi`. `pypi` requires a reviewer, so the
  publish job waits for an approval, a second gate after the Release.

## When to release

A release ships what reached `main`, at one of two paces:

- **As soon as the fix is ready:** a vulnerability in a published version (through a private
  advisory, see [SECURITY.md](../SECURITY.md)), and a release that broke installs, broke the
  Action or brought a regression.
- **On a four-week cycle:** other fixes and changes wait under `[Unreleased]` in the
  [changelog](../CHANGELOG.md) and ship together, no more than four weeks after the oldest of them
  reached `main`. A minor release with new features can ship when its spec is done, and takes
  everything that was waiting with it.

TLSVigil has no runtime dependencies, so a dependency update never makes a release on its own.
Changes to development dependencies, CI or documentation alone do not make a release either; they
ship with the next one.

## Every release

1. **Changelog.** Every pull request that changes what a user sees has already added its entry
   under `[Unreleased]` in the [changelog](../CHANGELOG.md); the version number follows from those
   entries and [stability.md](stability.md): a breaking change is a major release, an addition a
   minor one, fixes alone a patch.
2. **Version.** One pull request sets `version` in `pyproject.toml` (and `uv.lock`), moves
   `[Unreleased]` to the new version with its date, and updates the comparison links.
3. **Dry run.** *Actions → Release → Run workflow* builds, checks and publishes the build to
   TestPyPI, and never touches pypi.org. Then, in a clean environment:

   ```bash
   uvx --refresh --isolated --default-index https://pypi.org/simple \
     --index https://test.pypi.org/simple/ --index-strategy unsafe-best-match \
     --from tlsvigil==X.Y.Z tlsvigil --version
   ```

   TestPyPI refuses a version it has already seen, so a second dry run needs a new version. It
   also takes about a minute to list a version after the upload says `200 OK`, so retry before
   deciding the upload failed.
4. **Release.** Publish a GitHub Release with a new tag `vX.Y.Z` on `main`, with the
   [notes](#release-notes) below. The workflow builds again, refuses to continue if the tag and
   `pyproject.toml` disagree, checks the package and, once the `pypi` environment is approved,
   uploads it.
5. **Verify.** In a clean environment:

   ```bash
   uvx --refresh --isolated --from tlsvigil==X.Y.Z tlsvigil --version
   ```

6. **The template's pin.** One pull request moves the Action that
   [`template/.github/workflows/tlsvigil.yml`](../template/.github/workflows/tlsvigil.yml) pins to
   the commit of the new tag, with its version as the comment (`@<sha> # vX.Y.Z`), and copies the
   workflow into the `GitHub Actions` section of both READMEs, which
   `tests/test_action_files.py` compares word for word. Dependabot then offers the new release to
   every repository made from the template.

A wrong release is not undone by deleting it: PyPI never accepts the same version twice, and a
published tag stays what workflows pinned. *Yank* the release on pypi.org (installs that pin it
still work, new installs skip it) and publish a patch.

## Release notes

The notes of a GitHub Release are short and written for someone who has not read the
[changelog](../CHANGELOG.md), which keeps the full list. The title is `TLSVigil X.Y.Z`, and the
body has four parts, in this order:

1. **One sentence** saying what the release is (the first release, a patch, a minor) or what it
   brings. For a patch, what no longer happens.
2. **Up to five bullets,** only what a user notices. Anything that can break an upgrade goes in
   bold with what to do before upgrading. A patch adds what does not change: the command line,
   the exit codes, the configuration keys, the JSON output and the Action's inputs, the surface
   [stability.md](stability.md) promises. The last bullet is the install line
   (`pipx install tlsvigil`, or `uv tool install tlsvigil`) or, for a patch, the upgrade line.
3. **One line of scope** and the link to `docs/stability.md`.
4. **The changelog link**, to the section of the tag:
   `Full list of what is in X.Y.Z: [CHANGELOG](https://github.com/ryanvmorais/tlsvigil/blob/vX.Y.Z/CHANGELOG.md#xyz---yyyy-mm-dd)`.

Every claim comes from the changelog entry, nothing that was not measured. A security fix is
described by what the user gets, without naming an advisory that is still a draft: the advisory is
published after the release, and only then does anything link to it.

## What CI already guarantees

The `package` job of [CI](../.github/workflows/ci.yml) builds the package on every pull request and
fails when it is not what a release should ship
([`scripts/check-package.py`](../scripts/check-package.py)): the sdist holds the source and the
files a packager reads, and nothing else of the repository; the wheel holds every module of
`src/tlsvigil` and the licence, and declares no runtime dependency; the README PyPI shows has no
relative link; `twine check --strict` passes; and the wheel installs in a clean environment and
starts. The release's `build` job runs the same checks on the build it publishes.
`tests/test_workflows.py` holds the release workflow to its shape: every `uses:` pinned to a full
commit SHA, pypi.org reached only from a published Release, and only the two publish jobs able to
ask for an OIDC token.
