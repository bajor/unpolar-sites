"""CI scope planning, protected-path gate (POL-01, PKG-01, SKL-02), and contract VERSION parity."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .git_utils import match_glob, run_git
from .release_tags import CONTRACT_BUMP_PATTERNS, check_release_tags

REQUIRED_PROTECTED_PATTERNS = frozenset(
    {
        "packages/contract/**",
        "packages/site-document-engine/**",
        "documents/**",
        "plugins/**/plugin.json",
        "package.json",
        "pnpm-lock.yaml",
        "pnpm-workspace.yaml",
        "tsconfig*.json",
        "eslint.config.*",
        "Makefile",
        "licenses.yaml",
        ".github/workflows/**",
        ".github/CODEOWNERS",
        ".githooks/**",
        "tools/**",
        "skills.lock.json",
        ".agents/skills/**",
        "AGENTS.md",
        "CLAUDE.md",
        ".claude/settings.json",
        "LICENSE",
        "LICENSES/**",
        "NOTICE",
    }
)

TS_TRIGGER_PATTERNS = (
    "packages/**",
    "plugins/**",
    "documents/**",
    "package.json",
    "pnpm-lock.yaml",
    "pnpm-workspace.yaml",
    "tsconfig*.json",
    "eslint.config.*",
    "vitest.config.*",
    ".prettierrc*",
    "Makefile",
    ".github/workflows/**",
)

ROOT_CONFIG_PATTERNS = (
    "packages/contract/**",
    "packages/site-document-engine/**",
    "package.json",
    "pnpm-lock.yaml",
    "pnpm-workspace.yaml",
    "tsconfig*.json",
    "eslint.config.*",
    "vitest.config.*",
    ".prettierrc*",
    "Makefile",
    ".gitattributes",
    "licenses.yaml",
    "LICENSE",
    "NOTICE",
    "skills.lock.json",
    ".agents/**",
    ".githooks/**",
    ".github/workflows/**",
    "tools/**",
)

ACTIONLINT_TRIGGER_PATTERNS = (".github/workflows/**",)
MAJOR_VERSION_RE = re.compile(r"^[1-9][0-9]*$")
CONTRACT_VERSION_TS_RE = re.compile(r"export\s+const\s+CONTRACT_VERSION\s*=\s*([1-9][0-9]*)\b")


def _write_github_outputs(path_str: str | None, values: dict[str, str]) -> None:
    if not path_str:
        return
    with Path(path_str).open("a", encoding="utf-8") as fh:
        fh.writelines(f"{key}={val}\n" for key, val in values.items())


def _append_step_summary(lines: list[str]) -> None:
    summary = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not summary:
        return
    with Path(summary).open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def _matches_any(path: str, patterns: tuple[str, ...]) -> bool:
    return any(match_glob(path, pattern) for pattern in patterns)


def _read_git_file(root: Path, ref: str, rel_path: str) -> str | None:
    proc = run_git(root, ["show", f"{ref}:{rel_path}"], check=False)
    if proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8", errors="replace").strip()


def _is_shallow_repo(root: Path) -> bool:
    return (
        run_git(root, ["rev-parse", "--is-shallow-repository"], check=False)
        .stdout.decode("utf-8", "replace")
        .strip()
        == "true"
    )


def _compute_affected_filter(changed: list[str], *, touches_root: bool) -> str:
    if touches_root:
        return ""
    plugin_dirs = sorted(
        {
            f"./plugins/{Path(path).parts[1]}"
            for path in changed
            if len(Path(path).parts) >= 2
            and Path(path).parts[0] == "plugins"
            and (Path("plugins") / Path(path).parts[1]).name != "README.md"
        }
    )
    if not plugin_dirs:
        return ""
    return " ".join(f"--filter {plugin_dir}" for plugin_dir in plugin_dirs)


def run_affected(
    root: Path,
    event_name: str,
    base_sha: str,
    head: str = "HEAD",
    github_output: str | None = None,
) -> tuple[int, str]:
    """Compute fail-fast and diff-scoped CI outputs for GitHub Actions."""
    normalized_base = base_sha.strip()
    changed: list[str] = []
    if event_name != "pull_request" or not normalized_base:
        outputs = {
            "base_sha": normalized_base,
            "diff_scoped": "false",
            "run_ts": "true",
            "run_actionlint": "true",
            "affected_filter": "",
        }
    else:
        diff_proc = run_git(
            root, ["diff", "--name-only", "-z", f"{normalized_base}...{head}"], check=False
        )
        if diff_proc.returncode != 0:
            outputs = {
                "base_sha": normalized_base,
                "diff_scoped": "false",
                "run_ts": "true",
                "run_actionlint": "true",
                "affected_filter": "",
            }
        else:
            changed = sorted(
                item.decode("utf-8") for item in diff_proc.stdout.split(b"\x00") if item
            )
            touches_root = any(_matches_any(p, ROOT_CONFIG_PATTERNS) for p in changed)
            run_ts = touches_root or any(_matches_any(p, TS_TRIGGER_PATTERNS) for p in changed)
            run_actionlint = any(_matches_any(p, ACTIONLINT_TRIGGER_PATTERNS) for p in changed)
            affected_filter = _compute_affected_filter(changed, touches_root=touches_root)
            outputs = {
                "base_sha": normalized_base,
                "diff_scoped": "false" if touches_root else "true",
                "run_ts": "true" if run_ts else "false",
                "run_actionlint": "true" if run_actionlint else "false",
                "affected_filter": affected_filter,
            }

    _write_github_outputs(github_output, outputs)
    _append_step_summary(
        [
            "## CI Change Scope",
            "",
            f"- Event: `{event_name or 'local'}`",
            f"- Changed files: `{len(changed)}`",
            *(f"- `{key}`: `{val}`" for key, val in outputs.items()),
            "",
        ]
    )
    rendered = "\n".join(f"{key}={val}" for key, val in outputs.items())
    return 0, rendered


def _parse_protected_patterns(text: str) -> list[str]:
    patterns: list[str] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or stripped == "protected_paths:":
            continue
        if stripped.startswith("- "):
            patterns.append(stripped[2:].strip().strip("\"'"))
    return patterns


def load_protected_paths(root: Path) -> tuple[list[str], list[str]]:
    """Load protected path patterns from tools/sites/protected-paths.yaml."""
    config_path = root / "tools" / "sites" / "protected-paths.yaml"
    if not config_path.is_file():
        return [], ["POL-01: tools/sites/protected-paths.yaml is missing"]

    patterns = _parse_protected_patterns(config_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    for req in sorted(REQUIRED_PROTECTED_PATTERNS):
        if req not in patterns:
            errors.append(
                f"POL-01/SKL-02: tools/sites/protected-paths.yaml missing required pattern '{req}'"
            )
    return patterns, errors


def _verify_workflow_protected_environment(root: Path) -> str | None:
    wf_path = root / ".github" / "workflows" / "ci.yml"
    if not wf_path.is_file():
        return "POL-01: .github/workflows/ci.yml is missing"
    in_approval = False
    in_env_mapping = False
    has_environment = False
    for line in wf_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("  ") and not line.startswith("   ") and line.rstrip().endswith(":"):
            in_approval = line.strip() == "policy-approval:"
            in_env_mapping = False
            continue
        if not in_approval:
            continue
        stripped = line.rstrip()
        if stripped == "    environment: protected-paths":
            has_environment = True
            break
        if stripped == "    environment:":
            in_env_mapping = True
            continue
        if in_env_mapping:
            if stripped == "      name: protected-paths":
                has_environment = True
                break
            if stripped and not line.startswith("      "):
                in_env_mapping = False
    if not has_environment:
        return "POL-01: .github/workflows/ci.yml policy-approval must target environment: protected-paths"
    return None


def _ensure_remote_base(root: Path, base: str, strict_refresh: bool) -> tuple[bool, str | None]:
    has_local = run_git(root, ["rev-parse", "--verify", base], check=False).returncode == 0
    if not base.startswith("origin/"):
        return (
            (True, None)
            if has_local
            else (False, f"POL-01: base ref '{base}' does not exist locally")
        )

    has_origin = run_git(root, ["remote", "get-url", "origin"], check=False).returncode == 0
    if not has_origin:
        return (
            (True, None)
            if has_local
            else (False, f"POL-01: remote 'origin' missing for base '{base}'")
        )

    branch = base.split("/", 1)[1]
    remote_check = run_git(root, ["ls-remote", "--heads", "origin", branch], check=False)
    if remote_check.returncode != 0:
        if has_local and not strict_refresh:
            return True, None
        detail = remote_check.stderr.decode("utf-8", "replace").strip()
        return False, f"POL-01: failed to query origin for '{branch}': {detail}"
    if not remote_check.stdout.strip():
        return False, None

    fetch = run_git(
        root,
        ["fetch", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}"],
        check=False,
    )
    if fetch.returncode != 0:
        if has_local and not strict_refresh:
            return True, None
        detail = fetch.stderr.decode("utf-8", "replace").strip()
        return False, f"POL-01: failed to fetch {base}: {detail}"
    return True, None


def _changed_files_between(
    root: Path, base: str, head: str, strict_refresh: bool = False
) -> tuple[list[str], str | None]:
    base_ready, err = _ensure_remote_base(root, base, strict_refresh=strict_refresh)
    if err is not None:
        return [], err
    if not base_ready:
        proc = run_git(root, ["ls-tree", "-r", "--name-only", "-z", head])
        return [item.decode("utf-8") for item in proc.stdout.split(b"\x00") if item], None

    merge_base = run_git(root, ["merge-base", base, head], check=False)
    if merge_base.returncode != 0:
        if _is_shallow_repo(root):
            run_git(root, ["fetch", "--unshallow", "origin"], check=False)
            merge_base = run_git(root, ["merge-base", base, head], check=False)
        if merge_base.returncode != 0:
            return [], f"POL-01: no merge-base between '{base}' and '{head}'"

    proc = run_git(root, ["diff", "--name-only", "-z", f"{base}...{head}"])
    return [item.decode("utf-8") for item in proc.stdout.split(b"\x00") if item], None


def check_policy_config(root: Path) -> list[str]:
    """Verify tools/sites/protected-paths.yaml and ci.yml policy-approval wiring (POL-01, SKL-02)."""
    _, errors = load_protected_paths(root)
    wf_err = _verify_workflow_protected_environment(root)
    if wf_err:
        errors.append(wf_err)
    return errors


def run_policy_gate(
    root: Path,
    base: str,
    head: str = "HEAD",
    github_output: str | None = None,
) -> tuple[int, str]:
    """Check changed files against tools/sites/protected-paths.yaml for Environment gating."""
    patterns, errors = load_protected_paths(root)
    wf_err = _verify_workflow_protected_environment(root)
    if wf_err:
        errors.append(wf_err)
    if errors:
        return 1, "\n".join(errors)

    is_main_push = (
        os.environ.get("GITHUB_EVENT_NAME") == "push"
        and os.environ.get("GITHUB_REF") == "refs/heads/main"
    )
    if github_output and is_main_push:
        _write_github_outputs(
            github_output,
            {"needs_maintainer_approval": "false", "matched_count": "0"},
        )
        return 0, "POL-01: main branch post-merge build; protected-paths.yaml verified."

    changed, diff_err = _changed_files_between(
        root, base=base, head=head, strict_refresh=bool(github_output)
    )
    if diff_err is not None:
        return 1, diff_err

    effective_patterns = list(patterns)
    base_yaml = _read_git_file(root, base, "tools/sites/protected-paths.yaml")
    if base_yaml is not None:
        for base_pat in _parse_protected_patterns(base_yaml):
            if base_pat not in effective_patterns:
                effective_patterns.append(base_pat)

    matched = sorted(
        path for path in changed if any(match_glob(path, pattern) for pattern in effective_patterns)
    )
    if not matched:
        _write_github_outputs(
            github_output,
            {"needs_maintainer_approval": "false", "matched_count": "0"},
        )
        return 0, "POL-01: no protected paths changed."

    if github_output:
        _write_github_outputs(
            github_output,
            {"needs_maintainer_approval": "true", "matched_count": str(len(matched))},
        )
        _append_step_summary(
            [
                "## Protected-Path Gate (POL-01 / PKG-01 / SKL-02)",
                "",
                "Maintainer approval via GitHub Environment `protected-paths` is required:",
                "",
                *(f"- `{item}`" for item in matched),
                "",
            ]
        )
        return (
            0,
            "POL-01: protected paths changed (requires Environment 'protected-paths' approval):\n"
            + "\n".join(f"  - {item}" for item in matched),
        )
    return 2, "POL-01: protected paths changed:\n" + "\n".join(f"  - {item}" for item in matched)


def check_contract_version(
    root: Path,
    base: str | None = None,
    head: str = "HEAD",
    *,
    main_ref: str | None = None,
    verify_remote: bool = False,
    candidate_tag: str | None = None,
) -> list[str]:
    """Verify packages/contract/VERSION parity, monotonic bumps, and REL-02 tag immutability."""
    version_path = root / "packages" / "contract" / "VERSION"
    if not version_path.is_file():
        return ["REL-02: packages/contract/VERSION is missing"]
    raw_version = version_path.read_text(encoding="utf-8").strip()
    if not MAJOR_VERSION_RE.match(raw_version):
        return [
            f"REL-02: packages/contract/VERSION '{raw_version}' must be a positive integer"
        ]
    current_version = int(raw_version)
    errors: list[str] = []

    ts_version_path = root / "packages" / "contract" / "src" / "version.ts"
    if not ts_version_path.is_file():
        errors.append("REL-02: packages/contract/src/version.ts is missing")
    else:
        ts_match = CONTRACT_VERSION_TS_RE.search(ts_version_path.read_text(encoding="utf-8"))
        if ts_match is None or int(ts_match.group(1)) != current_version:
            errors.append(
                f"REL-02: CONTRACT_VERSION in packages/contract/src/version.ts does not match "
                f"packages/contract/VERSION ({current_version})"
            )

    pkg_path = root / "packages" / "contract" / "package.json"
    if pkg_path.is_file():
        pkg_data = json.loads(pkg_path.read_text(encoding="utf-8"))
        pkg_version = str(pkg_data.get("version", ""))
        pkg_major = pkg_version.split(".", 1)[0]
        if pkg_major != str(current_version):
            errors.append(
                f"REL-02: packages/contract/package.json major version '{pkg_version}' does not match "
                f"packages/contract/VERSION ({current_version})"
            )

    if base:
        base_raw = _read_git_file(root, base, "packages/contract/VERSION")
        if base_raw is not None and MAJOR_VERSION_RE.match(base_raw):
            base_version = int(base_raw)
            if current_version < base_version:
                errors.append(
                    f"REL-02: packages/contract/VERSION decreased ({base_version} -> {current_version})"
                )
            diff_proc = run_git(
                root, ["diff", "--name-only", "-z", f"{base}...{head}"], check=False
            )
            if diff_proc.returncode != 0:
                detail = diff_proc.stderr.decode("utf-8", "replace").strip()
                errors.append(
                    f"REL-02: failed to diff against base '{base}': {detail or 'git diff error'}"
                )
            else:
                changed = [
                    item.decode("utf-8") for item in diff_proc.stdout.split(b"\x00") if item
                ]
                contract_changed = any(_matches_any(p, CONTRACT_BUMP_PATTERNS) for p in changed)
                if contract_changed and current_version <= base_version:
                    errors.append(
                        f"REL-02: packages/contract changed vs '{base}' without bumping "
                        f"packages/contract/VERSION ({base_version})"
                    )

    if run_git(root, ["rev-parse", "--is-inside-work-tree"], check=False).returncode == 0:
        errors.extend(
            check_release_tags(
                root,
                head=head,
                main_ref=main_ref,
                verify_remote=verify_remote,
                candidate_tag=candidate_tag,
            )
        )
    return errors
