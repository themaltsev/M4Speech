#!/usr/bin/env python3
"""Set or verify the single CURRENT_VERSION assignment in a build copy."""
from __future__ import annotations

import argparse
import ast
import os
import re
import tempfile
from pathlib import Path

VERSION_RE = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")


def current_version(path: Path) -> tuple[str, ast.Constant, list[str]]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    matches = [
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "CURRENT_VERSION" for target in node.targets)
    ]
    if len(matches) != 1 or not isinstance(matches[0], ast.Constant) or not isinstance(matches[0].value, str):
        raise ValueError(f"{path}: expected exactly one string CURRENT_VERSION assignment")
    if not VERSION_RE.fullmatch(matches[0].value):
        raise ValueError(f"{path}: CURRENT_VERSION must use X.Y.Z")
    return matches[0].value, matches[0], source.splitlines(keepends=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify without writing")
    parser.add_argument("file", type=Path)
    parser.add_argument("version")
    args = parser.parse_args()
    if not VERSION_RE.fullmatch(args.version):
        parser.error("version must be X.Y.Z without leading zeroes")
    path = args.file
    old, node, lines = current_version(path)
    if args.check:
        if old != args.version:
            raise SystemExit(f"{path}: embedded version is {old}, expected {args.version}")
        print(f"{path}: CURRENT_VERSION={old}")
        return 0
    if old == args.version:
        print(f"{path}: CURRENT_VERSION already {old}")
        return 0
    line = lines[node.lineno - 1]
    lines[node.lineno - 1] = line[: node.col_offset] + repr(args.version) + line[node.end_col_offset :]
    content = "".join(lines)
    mode = path.stat().st_mode
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"{path}: CURRENT_VERSION {old} -> {args.version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
