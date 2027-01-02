# Build M4Speech from Ubuntu

The release build is no longer performed under Wine or on an ad-hoc server. The
Ubuntu entry point dispatches `.github/workflows/windows-installer.yml` and waits
for its Windows, Ubuntu, and macOS jobs. The workflow downloads and verifies all
four actual artifacts before the local command installs them in `dist/release/`.

```bash
bash scripts/build.sh --dry-run --no-publish --v 2.0.5
bash scripts/build.sh --no-publish --force --v 2.0.5
```

The first command runs local tests/syntax checks only. The second runs the
manual workflow on `windows-latest`, `ubuntu-24.04`, and `macos-latest`, waits
for completion, verifies SHA256 and package metadata, then downloads the
artifacts. `--force` only allows replacement of the exact five expected local
files; it never replaces or edits a published GitHub Release.

Requirements on the Ubuntu machine: Git, Python 3, GitHub CLI (`gh`) logged into
`themaltsev/M4Speech` with workflow/repository access, `jq`, `sha256sum`, and
network access. The local Python environment must already have the dependencies
needed by the project preflight tests (Piper/ONNX Runtime, Edge TTS, PyAV,
pygame, Pillow and the other listed app packages); the command does not install
software on Ubuntu. Platform build dependencies are installed on the hosted
runners. The local checkout must be `main` and its `HEAD` must equal
`origin/main`. Uncommitted local changes are left untouched and are not sent to
GitHub; the workflow builds the committed `main` source with the explicitly
requested version.

Publishing is off by default. To explicitly allow a public Release after all
three jobs and checksum verification pass:

```bash
bash scripts/build.sh --publish --v X.Y.Z
```

The workflow refuses to replace an existing tag or Release. A run with
`--no-publish` (or no `--publish`) does not create a public Release.
