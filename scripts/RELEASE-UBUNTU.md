# Build/release from Ubuntu

```bash
# Local, non-mutating checks; no workflow run and no version edit.
bash scripts/build.sh --dry-run --no-publish --v 2.0.5

# Build on native GitHub Actions runners and fetch the verified artifacts.
bash scripts/build.sh --no-publish --force --v 2.0.5
```

`build.sh` dispatches the manual workflow `.github/workflows/windows-installer.yml`
and waits for Windows x64, Ubuntu 24.04, and macOS builds. It downloads
`M4SPEECH.exe`, `M4SPEECH-Setup.exe`, `M4Speech_X.Y.Z_all.deb`,
`M4Speech-X.Y.Z-macOS.dmg`, and `SHA256SUMS` only after all platform manifests,
versions, architectures, and package contents pass validation.

The workflow is manual-only; pushes and tags do not launch a release. Its
`publish` input defaults to `false`; the CLI also defaults to no publication.
Only pass `--publish` when a public Release is intended. Publication is last,
requires a complete verified artifact set, and refuses an existing version tag
or Release. No retry overwrites an already published Release.

The Ubuntu checkout must be `main` and match `origin/main`. GitHub CLI must be
authorized for `themaltsev/M4Speech`; local preflight test dependencies from the
project requirements must already be installed (the script does not install
Ubuntu software). Commit and push the build-system changes before dispatch.
Existing uncommitted local changes are preserved and are not included in the
remote build. `--dry-run` never edits the version or starts Actions. `--force`
only replaces the exact expected local output filenames and leaves other files
alone.
