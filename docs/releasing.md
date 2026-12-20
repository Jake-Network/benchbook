# Releasing

benchbook is published to PyPI by `.github/workflows/release.yml` when a `v*` tag is pushed. No maintainer machine
uploads anything and the repository stores no PyPI token: PyPI trusts the workflow itself (Trusted Publishing, OIDC).

## What a tag does

| job | what it runs | it stops the release when |
|---|---|---|
| `build` | `uv build --no-sources` on the tagged tree: the sdist, then the wheel from that sdist | the files are not exactly `benchbook-<tag without v>` (the tag is not this commit's version) |
| `smoke` | `scripts/smoke_wheel.sh` on Ubuntu and macOS with the wheel from `build` | a file is missing from the wheel, or the embedded Postgres does not install or start |
| `publish` | `uv publish` in the `pypi` environment, with `id-token: write` and nothing else | PyPI has no trusted publisher for this repository, workflow file and environment |

The version is not written in any file. hatch-vcs derives it from git, from `v*` tags only: the commit tagged `v0.1.0`
builds `0.1.0`, a later commit builds `0.1.1.devN+g<commit>`, and other tags (`bench-*`) are ignored.
`benchbook --version` and the first line of `benchbook doctor` print it.

These checks run long before a tag:

- `ci.yml` has the same `smoke` job on every pull request and push to main. It builds the wheel and runs
  `uvx --from dist/*.whl benchbook doctor`, `benchbook init` in an empty directory and `doctor` again, on runners that
  have never had benchbook. This is what shows that the embedded Postgres wheel (`pixeltable-pgserver`) installs on
  both systems.
- `tests/test_packaging.py` builds both distributions and compares them with git: every tracked file of the package
  is in the wheel (SQL, packs, templates, static files, `py.typed`, the generated `_version.py`), the sdist is the
  tracked tree, and a file that only a local or global git exclude hides is reported instead of shipped.
  `tests/test_release.py` reads the two workflows: no stored token, the publishing permission in the `publish` job
  alone, both systems in the smoke run, the names in this document equal to the ones in `release.yml`, and every
  action pinned by commit SHA.

To run the smoke check yourself (it moves `HOME` to a temp directory, so it never touches your ledger):

```bash
uv build --no-sources && bash scripts/smoke_wheel.sh
```

## Publishing setup

PyPI publishes through a trusted publisher; the repository and the PyPI project are configured once, outside the
repository, and only the owner changes them.

| PyPI trusted publisher field | value |
|---|---|
| PyPI Project Name | `benchbook` |
| Owner | `Jake-Network` |
| Repository name | `benchbook` |
| Workflow name | `release.yml` |
| Environment name | `pypi` |

The `pypi` environment (*Settings → Environments*) has the owner as a required reviewer, so the `publish` job waits
for an approval click in the Actions run after `build` and `smoke` have passed: that click is the confirmation right
before the upload. Without a required reviewer a pushed `v*` tag would publish with no further question.

Still open. Each acts outside the repository and no commit undoes it. The owner confirms each one right before it is
done. Neither CI nor an agent working in this repository runs them.

- **Trademark search.** Search `benchbook` in the USPTO trademark search, the WIPO Global Brand Database and KIPRIS
  for Nice classes 9 and 42, and write the date and result in `DECISIONS.md`, "Trademark".
- **Name reservations.** The GitHub organisation `benchbook` (github.com/account/organizations/new), and npm and
  crates.io, where a name is held only by publishing a placeholder that points at this repository; both registries
  may reclaim names held without use, so read their current policy first.
- **A tag ruleset** that limits who may create `v*` tags, the second guard after the required reviewer.
## Every release

- [ ] `main` is green in CI, `smoke` included on both systems.
- [ ] `CHANGELOG.md`: the `Unreleased` heading carries the version and the date.
- [ ] `integrations/mcp-registry/server.json` carries the same version, in `version` and in its package
  (`tests/test_release.py` compares them with the CHANGELOG heading).
- [ ] `uv build --no-sources && bash scripts/smoke_wheel.sh` passes locally.
- [ ] **Owner confirms**, then tag the commit CI ran on and push only that tag:

  ```bash
  git tag -a v0.1.0 -m v0.1.0 <commit>
  git push origin v0.1.0
  ```

- [ ] Watch the `release` run; approve the `pypi` environment when `publish` asks.
- [ ] https://pypi.org/project/benchbook/ shows the version and renders the README, and its links open on GitHub.
- [ ] **Owner:** publish the [MCP Registry](https://github.com/modelcontextprotocol/registry) entry. The registry
  checks the `mcp-name` line of the README that PyPI shows for this version, so it comes after the upload:
  `mcp-publisher login github`, then `mcp-publisher publish integrations/mcp-registry/server.json`.
- [ ] The check under "Phase 0 exit condition" passes on a machine that installs from PyPI.

A release candidate (`v0.1.0rc1`) goes through the same three jobs and is a way to rehearse the pipeline. It is a
real upload: it creates the PyPI project, and that version number is used for good. uv and pip install a
pre-release only when asked for one or when the project has no final release.

The install lines install from PyPI and name no Python (`uv tool install benchbook`, `uvx benchbook`): `README.md`,
`README.ko.md`, `docs/claude-code.md`, `docs/autoresearch.md`, `integrations/autoresearch/template/README.md`,
`integrations/codex/README.md`, `integrations/cursor/README.md`, the fix lines of the `path` and `hook cli` checks in
`src/benchbook/cli/doctor.py` and the message in `integrations/claude-code/bin/benchbook-hook` (a plugin version
bump). The README's "If the first re-run does not start" names `--python 3.13` for the one case that fails: a
free-threaded Python (3.14t) that uv finds first, for which the embedded server's `pixeltable-pgserver` has no wheel.
The MCP Registry entry keeps `--python 3.13`, since an MCP client starts it with nobody to read that error.
`benchbook install` installs a release from PyPI under the interpreter it runs on, and a development build from its
git commit.

## Phase 0 exit condition

On a macOS machine and a Linux machine that have never had benchbook (no data directory, nothing in uv's cache),
with only uv installed:

```bash
uvx benchbook doctor      # ok: benchbook build, connect, postgres >= 15, python
mkdir bb-empty && cd bb-empty
uvx benchbook init --goal "Smoke test" --metric score --direction max
uvx benchbook doctor      # every line ok, exit code 0
uvx benchbook db stop     # the embedded server keeps running otherwise
```

The first `doctor` exits 1 on such a machine, by design of `doctor`: the database has no schema and the directory
has no project yet, and it prints the fix (`benchbook migrate`, `benchbook init`) for each. What it already proves
is that the package installed and that the embedded Postgres started. The second `doctor` is the one that passes.

CI runs these commands from the built wheel on `ubuntu-latest` and `macos-latest` (Apple silicon) for every pull
request and push to main, which covers the packaging and the Postgres dependency. It does not cover installing by
name from PyPI, an Intel Mac (no CI job runs there) or a Linux that is not glibc-based. The exit condition is
checked by hand on real machines after the first upload.

## When a release goes wrong

| what happened | what to do |
|---|---|
| `build` fails at "Check that the build is the tagged version" | The tag does not spell the version the way the build does (`v0.1.0-rc1` builds `0.1.0rc1`), is not a version (`vnext`), or shares its commit with another version tag. Nothing was uploaded: delete the tag and push a correct one. |
| `smoke` fails | Nothing was uploaded. Fix on `main`, delete the tag, tag the fixed commit. |
| `publish` fails with an invalid-publisher error | A field of the trusted publisher does not match (repository renamed, workflow file renamed, environment name). Correct it on PyPI and re-run the failed job: the built files are kept as the run's artifact. |
| `publish` stops halfway | Re-run the job. PyPI ignores files that are already there and identical. |
| a bad version is on PyPI | A version number is never reusable. Yank it on PyPI and release the next patch version. Do not move a tag that was published. |

## Not done yet

- PEP 740 attestations. The uv guide adds `astral-sh/attest-action` before `uv publish`; it is left out until it has
  a stable release, because it would run in the one job that holds the publishing permission.
