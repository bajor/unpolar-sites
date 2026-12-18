"""Git helpers and glob matching for tools/sites."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path


def run_git(root: Path, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    """Execute a git command rooted at `root`."""
    return subprocess.run(
        ["git", *args],
        cwd=root,
        check=check,
        capture_output=True,
    )


def _compile_glob(pattern: str) -> re.Pattern[str]:
    regex_parts: list[str] = ["^"]
    idx = 0
    length = len(pattern)
    while idx < length:
        if pattern[idx : idx + 3] == "**/":
            regex_parts.append("(?:.*/)?")
            idx += 3
        elif pattern[idx : idx + 2] == "**":
            regex_parts.append(".*")
            idx += 2
        elif pattern[idx] == "*":
            regex_parts.append("[^/]*")
            idx += 1
        elif pattern[idx] == "?":
            regex_parts.append("[^/]")
            idx += 1
        else:
            regex_parts.append(re.escape(pattern[idx]))
            idx += 1
    regex_parts.append("$")
    return re.compile("".join(regex_parts))


def match_glob(rel_path: str, pattern: str) -> bool:
    """Match a POSIX relative path against a glob supporting **."""
    normalized_path = rel_path.lstrip("./")
    normalized_pattern = pattern.lstrip("./")
    return bool(_compile_glob(normalized_pattern).match(normalized_path))


def list_target_files(
    root: Path,
    *,
    staged: bool = False,
    base: str | None = None,
) -> list[Path]:
    """Return tracked/untracked candidate files, optionally diff-scoped to staged or base."""
    if staged:
        proc = run_git(
            root,
            ["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
            check=False,
        )
        if proc.returncode == 0:
            return [
                root / item.decode("utf-8")
                for item in proc.stdout.split(b"\x00")
                if item and (root / item.decode("utf-8")).is_file()
            ]
    if base:
        proc = run_git(
            root,
            ["diff", "--name-only", "--diff-filter=ACMR", "-z", f"{base}...HEAD"],
            check=False,
        )
        if proc.returncode == 0:
            return [
                root / item.decode("utf-8")
                for item in proc.stdout.split(b"\x00")
                if item and (root / item.decode("utf-8")).is_file()
            ]

    proc = run_git(root, ["ls-files", "--cached", "--others", "--exclude-standard", "-z"], check=False)
    if proc.returncode == 0:
        return [
            root / item.decode("utf-8")
            for item in proc.stdout.split(b"\x00")
            if item and (root / item.decode("utf-8")).is_file()
        ]
    return sorted(path for path in root.rglob("*") if path.is_file() and ".git" not in path.parts)
