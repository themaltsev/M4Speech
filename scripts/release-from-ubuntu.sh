#!/usr/bin/env bash
# Start the existing Windows + Ubuntu + macOS release pipeline from Ubuntu.
# Usage: bash scripts/release-from-ubuntu.sh [--dry-run] [--yes]
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
dry_run=false
assume_yes=false
for arg in "$@"; do
  case "$arg" in
    --dry-run) dry_run=true ;;
    --yes) assume_yes=true ;;
    -h|--help)
      echo "Usage: bash scripts/release-from-ubuntu.sh [--dry-run] [--yes]"
      echo "Creates and pushes v<updates.py CURRENT_VERSION>, triggering all 3 platform builds and GitHub Release."
      exit 0 ;;
    *) echo "Unknown argument: $arg" >&2; exit 2 ;;
  esac
done

for command in git gh python3; do
  command -v "$command" >/dev/null || { echo "Missing: $command" >&2; exit 1; }
done

version="$(python3 - <<'PY'
import ast
from pathlib import Path
module = ast.parse(Path("updates.py").read_text(encoding="utf-8"))
for node in module.body:
    if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "CURRENT_VERSION" for t in node.targets):
        print(ast.literal_eval(node.value))
        break
else:
    raise SystemExit("CURRENT_VERSION not found")
PY
)"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Invalid version: $version" >&2; exit 1; }
tag="v$version"

[[ "$(git branch --show-current)" == "main" ]] || { echo "Switch to main before releasing" >&2; exit 1; }
[[ -z "$(git status --porcelain)" ]] || { echo "Working tree is dirty" >&2; exit 1; }
git remote get-url origin >/dev/null
gh auth status >/dev/null
git fetch origin main --tags
[[ "$(git rev-parse HEAD)" == "$(git rev-parse origin/main)" ]] || {
  echo "Local main differs from origin/main; pull or push first" >&2; exit 1;
}
if git rev-parse -q --verify "refs/tags/$tag" >/dev/null || git ls-remote --exit-code --tags origin "refs/tags/$tag" >/dev/null 2>&1; then
  echo "Tag $tag already exists; bump CURRENT_VERSION in updates.py before publishing" >&2
  exit 1
fi

echo "Release: $tag"
echo "Commit: $(git rev-parse --short HEAD)"
echo "Builds: Windows portable + setup, Ubuntu .deb, macOS .dmg"
echo "GitHub workflow: .github/workflows/windows-installer.yml"
if "$dry_run"; then
  echo "Dry run completed: no tag pushed."
  exit 0
fi
if ! "$assume_yes"; then
  read -r -p "Create and push $tag? [y/N] " answer
  [[ "$answer" == [yY] ]] || { echo "Cancelled"; exit 0; }
fi

git tag -a "$tag" -m "M4Speech $tag"
if ! git push origin "refs/tags/$tag"; then
  git tag -d "$tag" >/dev/null
  echo "Push failed; local release tag rolled back" >&2
  exit 1
fi
echo "Release pipeline triggered for $tag."
echo "Track builds: gh run list --workflow windows-installer.yml --limit 5"
echo "After success: https://github.com/themaltsev/M4Speech/releases/tag/$tag"
