"""Governance gates: LIC-01 (licenses.yaml), OSS-01 (Apache-2.0 & isolation), HYG-01."""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

GITHUB_WORKFLOWS_URL = "https://github.com/bajor/github-workflows.git"
GITHUB_WORKFLOWS_TAG = "v1.0.0"
GITHUB_WORKFLOWS_SHA = "c8900ca9b264b6e2b0e16f14fa84e06e940b85b1"

VALID_LICENSE_STATUSES = frozenset({"approved", "conditional", "excluded"})
REQUIRED_APPROVED_INPUTS = frozenset(
    {
        "typescript",
        "eslint",
        "typescript-eslint",
        "prettier",
        "vitest",
        "fast-check",
        "pstack-skills",
        "bajor-generic-skills",
    }
)

FORBIDDEN_DEPENDENCY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("unpolar-premium", re.compile(r"unpolar-premium", re.IGNORECASE)),
    (
        "github.com/bajor/unpolar",
        re.compile(r"github\.com[/:]bajor/unpolar(?![-a-z0-9])", re.IGNORECASE),
    ),
    ("unpolar-inference", re.compile(r"unpolar-inference", re.IGNORECASE)),
    ("unpolar-post-training", re.compile(r"unpolar-post-training", re.IGNORECASE)),
    ("unpolar-training", re.compile(r"unpolar-training", re.IGNORECASE)),
    ("et/unpolar/", re.compile(r"et/unpolar/", re.IGNORECASE)),
)


def _parse_licenses_yaml(text: str) -> tuple[list[dict[str, str]], list[str]]:
    """Parse the constrained inputs-list schema of licenses.yaml using stdlib only."""
    entries: list[dict[str, str]] = []
    errors: list[str] = []
    in_inputs = False
    current: dict[str, str] | None = None

    for line_no, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped == "inputs:":
            in_inputs = True
            continue
        if not in_inputs:
            errors.append(
                f"LIC-01: licenses.yaml:{line_no}: unexpected top-level line '{stripped}'"
            )
            continue
        if stripped.startswith("- "):
            if current is not None:
                entries.append(current)
            current = {}
            rest = stripped[2:].strip()
            if ":" not in rest:
                errors.append(
                    f"LIC-01: licenses.yaml:{line_no}: malformed list item '{stripped}'"
                )
                continue
            key, val = rest.split(":", 1)
            current[key.strip()] = val.strip().strip("\"'")
        elif current is not None and ":" in stripped:
            key, val = stripped.split(":", 1)
            current[key.strip()] = val.strip().strip("\"'")
        else:
            errors.append(f"LIC-01: licenses.yaml:{line_no}: malformed entry line '{stripped}'")

    if current is not None:
        entries.append(current)
    return entries, errors


def check_licenses(root: Path) -> list[str]:
    """Validate this repository's own licenses.yaml register (LIC-01)."""
    lic_path = root / "licenses.yaml"
    if not lic_path.is_file():
        return ["LIC-01: licenses.yaml is missing at repository root"]

    entries, errors = _parse_licenses_yaml(lic_path.read_text(encoding="utf-8", errors="replace"))
    if not entries:
        errors.append("LIC-01: licenses.yaml must contain at least one entry under 'inputs:'")
        return errors

    seen: dict[str, str] = {}
    approved_packages: dict[str, str] = {}
    for entry in entries:
        entry_id = entry.get("id", "")
        if not entry_id:
            errors.append("LIC-01: licenses.yaml contains an entry without an 'id'")
            continue
        if entry_id in seen:
            errors.append(f"LIC-01: licenses.yaml has duplicate id '{entry_id}'")
            continue
        for field in ("kind", "license", "status"):
            if not entry.get(field):
                errors.append(
                    f"LIC-01: licenses.yaml entry '{entry_id}' missing required '{field}'"
                )
        status = entry.get("status", "")
        if status and status not in VALID_LICENSE_STATUSES:
            errors.append(
                f"LIC-01: licenses.yaml entry '{entry_id}' has invalid status '{status}'"
            )
        seen[entry_id] = status
        pkg_name = entry.get("package", "")
        if pkg_name:
            approved_packages[pkg_name] = status

    for required_id in sorted(REQUIRED_APPROVED_INPUTS):
        status = seen.get(required_id)
        if status != "approved":
            errors.append(
                f"LIC-01: licenses.yaml required input '{required_id}' must be 'approved' "
                f"(found: {status or 'missing'})"
            )

    pkg_files = [root / "package.json", *sorted(root.glob("packages/*/package.json")), *sorted(root.glob("plugins/*/package.json"))]
    for pkg_file in pkg_files:
        if not pkg_file.is_file():
            continue
        pkg_data = json.loads(pkg_file.read_text(encoding="utf-8"))
        rel_pkg = pkg_file.relative_to(root).as_posix()
        for section in ("dependencies", "devDependencies"):
            deps = pkg_data.get(section, {})
            if not isinstance(deps, dict):
                continue
            for dep_name in sorted(deps.keys()):
                if dep_name == "@unpolar/sites-contract":
                    continue
                dep_status = approved_packages.get(dep_name)
                if dep_status != "approved":
                    errors.append(
                        f"LIC-01: {rel_pkg}: dependency '{dep_name}' must be registered as 'approved' "
                        f"in licenses.yaml (found: {dep_status or 'missing'})"
                    )
    return errors


def _collect_oss_scan_paths(root: Path) -> list[Path]:
    scan_paths: list[Path] = []
    for rel in ("package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml", "skills.lock.json"):
        candidate = root / rel
        if candidate.is_file():
            scan_paths.append(candidate)
    for pattern in (
        "packages/*/package.json",
        "packages/*/src/**/*.ts",
        "plugins/*/package.json",
        "plugins/*/plugin.json",
        "plugins/*/src/**/*.ts",
        ".github/workflows/*.yml",
        ".github/workflows/*.yaml",
    ):
        scan_paths.extend(sorted(p for p in root.glob(pattern) if p.is_file()))
    return scan_paths


def check_open_source(root: Path) -> list[str]:
    """Verify Apache-2.0 LICENSE, NOTICE, and zero consumer/private coupling (OSS-01)."""
    errors: list[str] = []
    license_path = root / "LICENSE"
    if not license_path.is_file():
        errors.append("OSS-01: LICENSE is missing at repository root")
    else:
        license_text = license_path.read_text(encoding="utf-8", errors="replace")
        if "Apache License" not in license_text or "Version 2.0, January 2004" not in license_text:
            errors.append("OSS-01: LICENSE must be Apache License, Version 2.0")

    if not (root / "NOTICE").is_file():
        errors.append("OSS-01: NOTICE is missing at repository root")

    for path in _collect_oss_scan_paths(root):
        rel_path = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        for label, pattern in FORBIDDEN_DEPENDENCY_PATTERNS:
            if pattern.search(text):
                errors.append(
                    f"OSS-01: {rel_path}: forbidden reference to '{label}' "
                    f"(sites repo must not depend on consumer or private repos)"
                )
    return errors


_SCRUBBED_GIT_ENV_VARS: tuple[str, ...] = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
)


def _sanitized_git_env() -> dict[str, str]:
    env = dict(os.environ)
    for var in _SCRUBBED_GIT_ENV_VARS:
        env.pop(var, None)
    return env


def _git_head_sha(repo_dir: Path) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
        env=_sanitized_git_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def _resolve_github_workflows_dir() -> Path:
    """Resolve pinned bajor/github-workflows@v1.0.0 checkout for HYG-01."""
    override = os.environ.get("UNPOLAR_GITHUB_WORKFLOWS_DIR")
    if override:
        override_path = Path(override)
        if not (override_path / "checks" / "repo-hygiene.sh").is_file():
            raise RuntimeError(
                f"HYG-01: UNPOLAR_GITHUB_WORKFLOWS_DIR '{override_path}' missing checks/repo-hygiene.sh"
            )
        return override_path

    xdg_env = os.environ.get("XDG_CACHE_HOME", "")
    xdg_cache = (
        Path(xdg_env) if xdg_env and Path(xdg_env).is_absolute() else (Path.home() / ".cache")
    )
    cache_root = xdg_cache / "unpolar-github-workflows"
    cache_root.mkdir(parents=True, exist_ok=True)
    cache_dir = cache_root / f"workflows-{GITHUB_WORKFLOWS_TAG}"
    lock_path = cache_root / f"workflows-{GITHUB_WORKFLOWS_TAG}.lock"

    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        if cache_dir.is_dir() and _git_head_sha(cache_dir) == GITHUB_WORKFLOWS_SHA:
            return cache_dir

        with tempfile.TemporaryDirectory(prefix="gh-workflows-", dir=cache_root) as tmp:
            clone_dest = Path(tmp) / "repo"
            subprocess.run(
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "--branch",
                    GITHUB_WORKFLOWS_TAG,
                    GITHUB_WORKFLOWS_URL,
                    str(clone_dest),
                ],
                env=_sanitized_git_env(),
                check=True,
                capture_output=True,
            )
            sha = _git_head_sha(clone_dest)
            if sha != GITHUB_WORKFLOWS_SHA:
                raise RuntimeError(
                    f"HYG-01: bajor/github-workflows@{GITHUB_WORKFLOWS_TAG} SHA mismatch "
                    f"(expected {GITHUB_WORKFLOWS_SHA}, got {sha})"
                )
            if cache_dir.exists():
                shutil.rmtree(cache_dir)
            shutil.move(str(clone_dest), str(cache_dir))
    return cache_dir


def check_hygiene(
    root: Path,
    staged: bool = False,
    base: str | None = None,
    skip_secrets: bool = False,
) -> list[str]:
    """Run pinned bajor/github-workflows@v1.0.0 repo-hygiene and secrets checks (HYG-01)."""
    try:
        workflows_dir = _resolve_github_workflows_dir()
    except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        return [f"HYG-01: failed to resolve github-workflows@{GITHUB_WORKFLOWS_TAG}: {exc}"]

    if staged:
        args = ["--staged"]
    elif base:
        args = ["--base", base]
    else:
        args = []

    checks = ["repo-hygiene.sh"] if skip_secrets else ["repo-hygiene.sh", "secrets.sh"]
    errors: list[str] = []
    for script_name in checks:
        script_path = workflows_dir / "checks" / script_name
        proc = subprocess.run(
            ["bash", str(script_path), *args],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stdout + "\n" + proc.stderr).strip()
            errors.append(f"HYG-01 ({script_name}): {detail}")
    return errors
