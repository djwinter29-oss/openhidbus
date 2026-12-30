# GitHub Actions tests

This guide describes the automated checks in [`.github/workflows`](../../.github/workflows),
when they run and what a passing run establishes. Hosted runners have no
OpenHIDBus adapter, so every result here is regression evidence, not hardware
or conformance evidence.

## Workflows at a glance

| Workflow | Runs when | Purpose |
|---|---|---|
| [PR Check](../../.github/workflows/pr-check.yml) | A pull request targets `main`, or someone starts it manually | Merge gate: firmware and host validation |
| [Release](../../.github/workflows/release.yml) | A `vMAJOR.MINOR.PATCH` tag is pushed, or someone starts a rehearsal manually | Revalidates and publishes the release files |
| [Firmware validation](../../.github/workflows/firmware-validation.yml) | Called by PR Check and Release | Ceedling tests and Pico / Pico 2 builds |
| [Host validation](../../.github/workflows/host-validation.yml) | Called by PR Check and Release | Python, .NET and Rust host checks |
| [Package release firmware](../../.github/workflows/release-firmware.yml) | Called by Release | Builds, names and checksums the release UF2 files |
| [Publish Python to PyPI](../../.github/workflows/publish-pypi.yml) | A tag Release completes successfully | Verifies the released Python files and publishes them to PyPI |

Branch pushes, including merges to `main`, do not start PR Check. A pull
request is how code reaches `main`, so it is where the checks run, and Release
runs them again on the tagged commit. To test a work branch
before opening a pull request, open **Actions → PR Check → Run workflow** and
select the branch.

## Design rules

These rules define the workflow design. The workflow layout and names follow
[suf2](https://github.com/djwinter29-oss/suf2/tree/main/.github/workflows).
Follow them when adding or changing a workflow, and update this guide in the
same change.

### Triggers

- **Pull requests are the merge gate.** PR Check runs on pull requests to
  `main`. Code reaches `main` only through a pull request, so pushes,
  including merges to `main`, start no checks.
- **Other branches run on demand.** Test a work branch by starting PR Check
  manually (`workflow_dispatch`). Do not add `push` triggers for branches.
- **Releases run on tags.** Release runs when a `vMAJOR.MINOR.PATCH` tag is
  pushed, and can be rehearsed manually. A rehearsal publishes nothing.
- **Publishing follows a successful release.** A `publish-*.yml` workflow
  starts from `workflow_run` on Release and publishes only after a successful
  tag release from this repository.

### Workflow names and structure

| File | Role |
|---|---|
| `pr-check.yml` | Pull-request entry point; calls the validation workflows |
| `release.yml` | Tag entry point; validates, packages and creates the GitHub release |
| `firmware-validation.yml` | Reusable firmware tests and builds |
| `host-validation.yml` | Reusable host checks |
| `release-firmware.yml` | Reusable release firmware packaging |
| `publish-<registry>.yml` | Publishes released files to one package registry |

- Put each check in exactly one reusable validation workflow. PR Check and
  Release call the same workflows, so a release runs the same checks as a
  pull request.
- Write the steps directly in the workflow so each stage (tests, build,
  install, CLI checks) appears as its own named step in the run log. Cover
  several platforms with one matrix job rather than copying steps into
  separate jobs.
- Each release package job uploads a `release-*` artifact containing its files
  and its own `SHA256SUMS-*.txt`. The publish job releases every `release-*`
  artifact.
- A publish workflow verifies the files attached to the GitHub release and
  publishes those files. It does not rebuild them.

### Runners and matrix size

- **One host job per platform.** Each Ubuntu, Windows and macOS job runs the
  Python, .NET and Rust checks in sequence instead of in separate parallel
  jobs. Add a new host check to these jobs, not as a new job.
- **Exactly one macOS job.** macOS runners are scarce, so every macOS check
  runs in sequence in the one macOS host job. It uses the `macos-host-validation`
  concurrency group with `queue: max`, so only one macOS job runs at a time
  across all workflows and later ones queue instead of being cancelled. Do not
  add another macOS matrix entry or job.
- **Two Python versions.** Test the newest supported Python on Ubuntu, Windows
  and macOS, and the oldest supported Python once on Ubuntu with the oldest
  supported `hidapi`. Do not add intermediate versions.
- **Runner-independent checks run once.** Python lint and type checks, Rust
  formatting and the embedded `no_std` check run only in the Ubuntu job with
  the newest Python.
- **Every host builds and tests on every platform.** A host with
  platform-limited features still builds and runs its tests on Ubuntu, Windows
  and macOS, so its unsupported-platform behavior stays tested.

### Cancellation and concurrency

- A new push to a pull request, or a new manual run on the same branch,
  cancels the unfinished PR Check run for it.
- Release and publish runs are never cancelled; each is grouped by its tag.

### Security

- Grant `contents: read` by default. Give write or `id-token` permissions only
  to the job that needs them.
- Pin every third-party action to a full commit SHA with the version in a
  comment.
- Check out with `persist-credentials: false`.
- Publish with registry Trusted Publishing from a protected environment; do
  not store registry tokens.

### Evidence

- Hosted runners have no adapter. A passing run is regression evidence only;
  do not describe it as hardware or conformance evidence.

## PR Check

PR Check runs the two validation workflows in parallel. A new push to a pull
request, or a new manual run on the same branch, cancels the earlier,
unfinished run.

### Firmware validation

| Job | Runner | Checks |
|---|---|---|
| Ceedling unit tests and USB descriptor check | Ubuntu | [`tools/validation/test-firmware.sh`](../../tools/validation/test-firmware.sh) with Ceedling 1.1.10 |
| Build pico (rp2040) | Ubuntu | [`tools/firmware/build.sh`](../../tools/firmware/build.sh) with Pico SDK 2.3.0 and the FreeRTOS submodule |
| Build pico2 (rp2350) | Ubuntu | The same build for Pico 2 |

Each build uploads its UF2 file as a workflow artifact
(`firmware-rp2040`, `firmware-rp2350`) for seven days. The firmware is built
but not run on a board.

### Host validation

| Job | Runner | Checks |
|---|---|---|
| Python + .NET + Rust (ubuntu-latest, Python 3.14) | Ubuntu | Python, .NET and Rust checks (below), plus the runner-independent checks |
| Python + .NET + Rust (windows-latest, Python 3.14) | Windows | Python, .NET and Rust checks |
| Python + .NET + Rust (macos-latest, Python 3.14) | macOS | Python, .NET and Rust checks |
| Python (ubuntu-latest, Python 3.10, minimum hidapi) | Ubuntu | Python checks only, with the oldest supported Python and `hidapi==0.15.*` |

The four jobs are entries of one matrix job. Each platform job runs every
host's checks one after another, so host validation needs four runners
instead of one per host and platform.
**There is exactly one macOS job.** macOS runners are scarce and often
queue, so the macOS checks run one after another in one longer job instead of
several parallel ones. The job also uses the `macos-host-validation`
concurrency group with `queue: max`, so only one macOS job runs at a time
across PR Check and Release; later macOS jobs wait in a queue (up to 100)
instead of replacing each other. A queued macOS job can therefore delay a
run's result. Add any future macOS check to that job, not as a new job or
matrix entry.

Each job runs the Python steps first, in order:

| Step | What it checks |
|---|---|
| Install the development environment | Installs the package in editable mode with its `test` and `quality` extras, and the pinned `hidapi` if any |
| Lint, format and type check | Ubuntu / Python 3.14 only (see below) |
| Run unit tests with coverage | `pytest` with at least 92% line coverage of `openhidbus`, including the real-HIDAPI runtime test |
| Build the wheel and sdist | `python -m build` |
| Install the sdist and the wheel into fresh virtual environments | [`install-python-dist.py`](../../tools/validation/install-python-dist.py) installs each with its runtime dependencies; later steps use the wheel environment |
| Check the installed CLI version and help | `ohbp --version`, `ohbp --help` and the help of every command |
| Check that the installed CLI rejects invalid arguments | Seven invalid commands must fail with the expected exit status and message before an adapter is opened |
| Run the installed library and CLI with fake adapters | [`tests/installed_smoke.py`](../../host/python/tests/installed_smoke.py) exercises the installed API and CLI against fake adapters |
| Discover adapters through the native HID backend | `ohbp device list` and `ohbp device info`; without an adapter, `device info` must report that none was found |

CI tests the newest and oldest supported Python versions only. Python 3.11 to
3.13 are not run; the mypy checks below cover the language level of the
oldest version.

Ruff and mypy results do not depend on the runner, so only the Ubuntu /
Python 3.14 job runs them. mypy checks the `linux`, `win32` and `darwin`
platforms with Python 3.10 and 3.14.

The three platform jobs then run the .NET and Rust steps:

| Step | What it checks |
|---|---|
| Build and test the .NET solution | `dotnet build` and `dotnet test` for `host/dotnet/OpenHidBus.slnx` with .NET 10 |
| Install the Rust toolchain | Stable Rust with clippy and rustfmt; on Ubuntu also the system `libhidapi-dev`. Windows and macOS compile the HIDAPI sources bundled with the `hidapi` crate |
| Check Rust formatting and the no_std protocol crate | Ubuntu only: `cargo fmt --check` and a `thumbv7em-none-eabihf` check of `openhidbus-protocol` |
| Run the Rust tests and clippy | `cargo test --workspace` and `cargo clippy --all-targets -D warnings` |

The Rust HID backend and CLI support Linux only. On Windows and macOS the
Rust tests check the shared protocol and host code, and that `ohbp` reports
that it requires Linux.

## Release

Release runs when a tag such as `v1.2.3` is pushed. It:

1. checks that the tag is `vMAJOR.MINOR.PATCH` without leading zeros and that
   the tagged commit is on `main`;
2. runs firmware and host validation again;
3. after both pass, builds the release firmware through
   [Package release firmware](../../.github/workflows/release-firmware.yml);
4. after host validation passes, builds the Python wheel and sdist for that
   version and checks that the installed `ohbp --version` reports it;
5. creates the GitHub release with generated notes from every `release-*`
   artifact.

Each package job writes its own checksum file and uploads a `release-*`
artifact (`release-firmware-rp2040`, `release-firmware-rp2350` and
`release-python`).

The release contains:

- `openhidbus-<version>-py3-none-any.whl` and `openhidbus-<version>.tar.gz`;
- `openhidbus-firmware-v<version>-rp2040.uf2` and
  `openhidbus-firmware-v<version>-rp2350.uf2`;
- `SHA256SUMS-python.txt`, `SHA256SUMS-firmware-rp2040.txt` and
  `SHA256SUMS-firmware-rp2350.txt`.

To release, merge a pull request whose PR Check passed, then tag the merged
commit on `main`:

```sh
git tag v1.2.3 <commit-on-main>
git push origin v1.2.3
```

If validation fails, fix the problem on `main` and tag the corrected commit
with a new version. Do not move a published tag.

To rehearse, open **Actions → Release → Run workflow**, choose a branch and
enter a version such as `v1.2.3`. The rehearsal builds and validates every
release file and uploads the `release-*` artifacts, but creates no tag or
release.

## Publish to PyPI

[Publish Python to PyPI](../../.github/workflows/publish-pypi.yml) starts when
Release completes. It publishes only after a successful release from a pushed
tag in this repository, never after a rehearsal or a failed release. It:

1. checks that the tag is `vMAJOR.MINOR.PATCH` and still points to the
   released commit;
2. downloads the wheel, sdist and `SHA256SUMS-python.txt` from the GitHub
   release and checks the checksums and file names;
3. runs `twine check --strict` and checks the installed `ohbp --version`;
4. publishes the verified files with PyPI Trusted Publishing in the `pypi`
   environment.

Before the first release, add a Trusted Publisher for the `openhidbus`
project on PyPI with workflow `publish-pypi.yml` and environment `pypi`, and
create the `pypi` environment in the repository settings. The workflow stores
no PyPI token. If publishing fails, rerun the workflow; PyPI rejects a file
that was already uploaded, so a release version cannot be replaced.

The .NET and Rust hosts are not published: their projects are not packaged
for NuGet, and the Rust crates set `publish = false`.

## Run the same checks locally

| Component | Command |
|---|---|
| Firmware tests | `tools/validation/test-firmware.sh` |
| Firmware build | `PICO_SDK_PATH=/path/to/pico-sdk tools/firmware/build.sh --board pico2` |
| Python host | See the [Python development guide](../../host/python/DEVELOPMENT.md) |
| .NET host | `dotnet test OpenHidBus.slnx` in `host/dotnet` |
| Rust host | `cargo test --workspace` and `cargo clippy --workspace --all-targets -- -D warnings` in `host/rust` |

