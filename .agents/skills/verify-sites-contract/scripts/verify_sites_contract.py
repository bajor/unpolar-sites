#!/usr/bin/env python3
"""Verify sites contract VERSION parity, plugin.json schema, purity, R1 scope, and isolation."""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import shutil
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any


def _load_rules_module() -> Any:
    rules_path = Path(__file__).resolve().parent / "sites_rules.py"
    spec = importlib.util.spec_from_file_location("sites_rules", rules_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load sites_rules.py from {rules_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sites_rules"] = mod
    spec.loader.exec_module(mod)
    return mod


R = _load_rules_module()
PLUGIN_SCHEMA, SOURCE_CHECKS, POLICY_AND_CI = R.load_tools_sites_modules()


def _check_hooks_path_policy(repo_root: Path) -> Any:
    """ADR-0067: verify core.hooksPath is unset and .githooks scripts guard against it."""
    errors: list[str] = []
    hooks_cfg = R.run_cmd(["git", "config", "--local", "--get", "core.hooksPath"], repo_root)
    if hooks_cfg.returncode == 0 and hooks_cfg.stdout.strip():
        errors.append(
            f"ADR-0067: git core.hooksPath is set to '{hooks_cfg.stdout.strip()}'; unset it and use untracked .git/hooks/* wrappers"
        )
    for hook_name in ("pre-commit", "pre-push"):
        hook_path = repo_root / ".githooks" / hook_name
        if hook_path.is_file():
            text = hook_path.read_text(encoding="utf-8", errors="replace")
            if "core.hooksPath" not in text:
                errors.append(
                    f"ADR-0067: .githooks/{hook_name} must guard against core.hooksPath=.githooks"
                )
    return R.CheckResult(errors, [])


def check_doctor(repo_root: Path) -> Any:
    """Verify repository layout, git availability, AGENTS.md guardrails, and protected paths."""
    errors: list[str] = []
    notes: list[str] = []
    if not repo_root.is_dir():
        return R.CheckResult([f"doctor: repository root does not exist: {repo_root}"], [])
    if shutil.which("git") is None:
        errors.append("doctor: required tool 'git' not found on PATH")
    elif not R.is_git_worktree(repo_root):
        errors.append(f"doctor: {repo_root} is not a git working tree")

    agents_md = repo_root / "AGENTS.md"
    if not agents_md.is_file():
        errors.append("doctor: AGENTS.md is missing at repository root")
    elif "## Hard R1 Guardrails (NEVER VIOLATE)" not in agents_md.read_text(encoding="utf-8", errors="replace"):
        errors.append("doctor: AGENTS.md missing '## Hard R1 Guardrails (NEVER VIOLATE)' section")

    for req_path in (
        "packages/contract/VERSION",
        "packages/contract/src/plugin.ts",
        "packages/contract/schema/plugin.schema.json",
    ):
        if not (repo_root / req_path).is_file():
            errors.append(f"doctor: required contract file missing: {req_path}")

    patterns, pol_errs = POLICY_AND_CI.load_protected_paths(repo_root)
    errors.extend(pol_errs)
    if not pol_errs and ".agents/skills/**" not in patterns:
        errors.append("SKL-02: tools/sites/protected-paths.yaml must protect '.agents/skills/**'")

    errors.extend(_check_hooks_path_policy(repo_root).errors)
    if not _list_plugin_dirs(repo_root):
        notes.append("not-yet-initialized: plugins/x and plugins/instagram absent (pre-045)")
    return R.CheckResult(errors, notes)


def _list_plugin_dirs(repo_root: Path) -> list[Path]:
    plugins_dir = repo_root / "plugins"
    if not plugins_dir.is_dir():
        return []
    return sorted(p for p in plugins_dir.iterdir() if p.is_dir())


def _check_version_consistency(
    version_val: int,
    ts_text: str | None,
    pkg_text: str | None,
    scope: str,
) -> list[str]:
    errors: list[str] = []
    if ts_text is None:
        errors.append(f"REL-02: packages/contract/src/version.ts is missing in {scope}")
    else:
        ts_match = R.CONTRACT_VERSION_TS_RE.search(SOURCE_CHECKS._strip_ts_comments(ts_text))
        if ts_match is None or int(ts_match.group(1)) != version_val:
            errors.append(
                f"REL-02: packages/contract/src/version.ts CONTRACT_VERSION does not match VERSION ({version_val}) in {scope}"
            )
    if pkg_text is None:
        errors.append(f"REL-02: packages/contract/package.json is missing in {scope}")
    else:
        try:
            pkg_data = json.loads(pkg_text)
        except json.JSONDecodeError as exc:
            errors.append(f"REL-02: packages/contract/package.json invalid JSON in {scope} ({exc})")
            return errors
        if not isinstance(pkg_data, dict):
            errors.append(f"REL-02: packages/contract/package.json root must be a JSON object in {scope}")
            return errors
        pkg_ver = str(pkg_data.get("version", ""))
        if pkg_ver.split(".", 1)[0] != str(version_val):
            errors.append(
                f"REL-02: packages/contract/package.json version '{pkg_ver}' major does not match VERSION ({version_val}) in {scope}"
            )
    return errors


def _check_contract_target(
    mb_ver: int | None,
    floor_ver: int,
    cur_raw: str | None,
    ts_text: str | None,
    pkg_text: str | None,
    changed: set[str],
    scope: str,
) -> list[str]:
    triggers = sorted(rel for rel in changed if R.is_contract_trigger_path(rel))
    if cur_raw is None:
        return [f"REL-02: packages/contract/VERSION is missing in {scope}"]
    stripped = cur_raw.strip()
    if not R.MAJOR_VERSION_RE.match(stripped):
        return [f"REL-02: packages/contract/VERSION '{stripped}' is invalid in {scope} (expected positive integer)"]
    cur_ver = int(stripped)
    errors = _check_version_consistency(cur_ver, ts_text, pkg_text, scope)
    if mb_ver is not None and cur_ver < mb_ver:
        errors.append(f"REL-02: packages/contract/VERSION decreased in {scope} ({mb_ver} -> {cur_ver})")
    if triggers and cur_ver <= floor_ver:
        errors.append(
            f"REL-02: packages/contract/VERSION in {scope} must be bumped above {floor_ver} "
            f"(currently {cur_ver}) for changed contract files: {', '.join(triggers)}"
        )
    return errors


def _changed_files_since(repo_root: Path, merge_base: str) -> tuple[set[str], set[str]]:
    head_proc = R.run_cmd_bytes(["git", "diff", "--name-only", "--no-renames", "-z", f"{merge_base}..HEAD"], repo_root)
    head_changed = {x.decode("utf-8", "replace") for x in head_proc.stdout.split(b"\x00") if x}
    wt_changed: set[str] = set()
    for args in (
        ["git", "diff", "--name-only", "--no-renames", "-z", merge_base],
        ["git", "ls-files", "--others", "--exclude-standard", "-z"],
    ):
        proc = R.run_cmd_bytes(args, repo_root)
        if proc.returncode == 0:
            wt_changed.update(x.decode("utf-8", "replace") for x in proc.stdout.split(b"\x00") if x)
    return head_changed, wt_changed


def check_contract_version(repo_root: Path, base: str | None = None) -> Any:
    """REL-02: require packages/contract/VERSION bump on non-doc/non-test contract diffs."""
    resolved_base, base_err = R.resolve_base_ref(repo_root, base)
    if base_err is not None or resolved_base is None:
        return R.CheckResult([base_err or "REL-02: unresolved base ref"], [])
    mb_proc = R.run_cmd(["git", "merge-base", resolved_base, "HEAD"], repo_root)
    if mb_proc.returncode != 0 or not mb_proc.stdout.strip():
        return R.CheckResult([f"REL-02: no merge-base between {resolved_base} and HEAD"], [])
    merge_base = mb_proc.stdout.strip()

    mb_raw = R.read_git_blob_text(repo_root, merge_base, "packages/contract/VERSION")
    tip_raw = R.read_git_blob_text(repo_root, resolved_base, "packages/contract/VERSION")
    mb_ver = int(mb_raw.strip()) if mb_raw and R.MAJOR_VERSION_RE.match(mb_raw.strip()) else None
    tip_ver = int(tip_raw.strip()) if tip_raw and R.MAJOR_VERSION_RE.match(tip_raw.strip()) else 0
    if mb_raw is not None and mb_ver is None:
        return R.CheckResult([f"REL-02: invalid merge-base packages/contract/VERSION '{mb_raw.strip()}'"], [])
    if tip_raw is not None and tip_ver == 0:
        return R.CheckResult([f"REL-02: invalid base packages/contract/VERSION '{tip_raw.strip()}' at {resolved_base}"], [])

    floor_ver = max(mb_ver or 0, tip_ver)
    head_changed, wt_changed = _changed_files_since(repo_root, merge_base)

    def _read_wt(rel: str) -> str | None:
        p = repo_root / rel
        return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None

    errors = _check_contract_target(
        mb_ver,
        floor_ver,
        R.read_git_blob_text(repo_root, "HEAD", "packages/contract/VERSION"),
        R.read_git_blob_text(repo_root, "HEAD", "packages/contract/src/version.ts"),
        R.read_git_blob_text(repo_root, "HEAD", "packages/contract/package.json"),
        head_changed,
        "HEAD",
    )
    for err in _check_contract_target(
        mb_ver,
        floor_ver,
        _read_wt("packages/contract/VERSION"),
        _read_wt("packages/contract/src/version.ts"),
        _read_wt("packages/contract/package.json"),
        wt_changed,
        "working tree",
    ):
        if err not in errors:
            errors.append(err)
    return R.CheckResult(errors, [])


def _validate_schema_text(text: str | None, scope_suffix: str = "") -> list[str]:
    if text is None:
        return [f"SITE-01: packages/contract/schema/plugin.schema.json is missing{scope_suffix}"]
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return [f"SITE-01: packages/contract/schema/plugin.schema.json{scope_suffix} invalid JSON ({exc})"]
    if not isinstance(data, dict):
        return [f"SITE-01: packages/contract/schema/plugin.schema.json{scope_suffix} root must be a JSON object"]
    errors: list[str] = []
    if data.get("additionalProperties") is not False:
        errors.append(
            f"SITE-01: packages/contract/schema/plugin.schema.json{scope_suffix} must set additionalProperties: false"
        )
    props = data.get("properties", {})
    if isinstance(props, dict) and "optional_host_permissions" in props:
        errors.append(
            f"SITE-01: packages/contract/schema/plugin.schema.json{scope_suffix} must never permit optional_host_permissions"
        )
    raw_required = data.get("required")
    required = {item for item in raw_required if isinstance(item, str)} if isinstance(raw_required, list) else set()
    missing = sorted({"schema", "siteId", "name", "matches", "reads"} - required)
    if missing:
        errors.append(
            f"SITE-01: packages/contract/schema/plugin.schema.json{scope_suffix} missing required fields: {', '.join(missing)}"
        )
    return errors


def _check_contract_schema_file(repo_root: Path) -> list[str]:
    rel = "packages/contract/schema/plugin.schema.json"
    schema_path = repo_root / rel
    wt_text = schema_path.read_text(encoding="utf-8", errors="replace") if schema_path.is_file() else None
    errors = _validate_schema_text(wt_text)
    if rel in R.dirty_head_paths(repo_root):
        errors.extend(_validate_schema_text(R.read_git_blob_text(repo_root, "HEAD", rel), scope_suffix=" (HEAD)"))
    return errors


def _check_head_plugin_dirs_have_manifests(repo_root: Path) -> list[str]:
    proc = R.run_cmd_bytes(["git", "ls-tree", "-r", "--name-only", "-z", "HEAD", "plugins"], repo_root)
    if proc.returncode != 0:
        return []
    head_paths = {x.decode("utf-8", "replace") for x in proc.stdout.split(b"\x00") if x}
    head_plugin_dirs = sorted({Path(p).parts[1] for p in head_paths if len(Path(p).parts) >= 3 and Path(p).parts[0] == "plugins"})
    return [
        f"SITE-01: plugins/{name}: missing required plugin.json manifest (HEAD)"
        for name in head_plugin_dirs
        if f"plugins/{name}/plugin.json" not in head_paths
    ]


def _validate_dirty_head_manifests(repo_root: Path) -> list[str]:
    errors = _check_head_plugin_dirs_have_manifests(repo_root)
    dirty_manifests = [
        p for p in sorted(R.dirty_head_paths(repo_root)) if p.startswith("plugins/") and p.endswith("/plugin.json")
    ]
    if not dirty_manifests:
        return errors
    with tempfile.TemporaryDirectory(prefix="sites-head-manifest-") as tmp:
        tmp_root = Path(tmp)
        for rel in dirty_manifests:
            blob = R.read_git_blob_text(repo_root, "HEAD", rel)
            if blob is None:
                continue
            target = tmp_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(blob, encoding="utf-8")
            for err in PLUGIN_SCHEMA.validate_plugin_manifest(target, root=tmp_root, enforce_dir_match=True):
                errors.append(f"{err} (HEAD)")
    return errors


def check_plugin_schema(repo_root: Path) -> Any:
    """SITE-01 / POL-01: validate plugin.json manifests, plugin.schema.json, and protected-paths."""
    errors = _check_contract_schema_file(repo_root)
    patterns, pol_errs = POLICY_AND_CI.load_protected_paths(repo_root)
    errors.extend(pol_errs)
    if not pol_errs and "plugins/**/plugin.json" not in patterns:
        errors.append("POL-01: tools/sites/protected-paths.yaml must protect 'plugins/**/plugin.json'")
    if "tools/sites/protected-paths.yaml" in R.dirty_head_paths(repo_root):
        head_pol = R.read_git_blob_text(repo_root, "HEAD", "tools/sites/protected-paths.yaml")
        if head_pol is None:
            errors.append("POL-01: tools/sites/protected-paths.yaml is missing (HEAD)")
        else:
            with tempfile.TemporaryDirectory(prefix="sites-head-pol-") as tmp:
                tmp_root = Path(tmp)
                pol_file = tmp_root / "tools" / "sites" / "protected-paths.yaml"
                pol_file.parent.mkdir(parents=True, exist_ok=True)
                pol_file.write_text(head_pol, encoding="utf-8")
                _, head_pol_errs = POLICY_AND_CI.load_protected_paths(tmp_root)
                errors.extend(f"{e} (HEAD)" for e in head_pol_errs)

    plugin_dirs = _list_plugin_dirs(repo_root)
    notes: list[str] = []
    if not plugin_dirs:
        notes.append("not-yet-initialized: no plugins/*/plugin.json yet (pre-045)")
    else:
        errors.extend(PLUGIN_SCHEMA.check_plugins(repo_root))
    errors.extend(_validate_dirty_head_manifests(repo_root))
    return R.CheckResult(errors, notes)


def _check_extra_dynamic_patterns(path: Path, label: str) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    code_only = SOURCE_CHECKS._strip_ts_comments(text)
    errors: list[str] = []
    for api_name, pattern in R.EXTRA_DYNAMIC_PATTERNS:
        if pattern.search(code_only):
            errors.append(f"PURE-01: {label}: forbidden dynamic/script capability '{api_name}'")
    return errors


def _check_single_purity_file(repo_root: Path, path: Path, rel: Path, suffix: str = "") -> list[str]:
    is_contract = len(rel.parts) >= 2 and rel.parts[0] == "packages" and rel.parts[1] == "contract"
    is_site_document = (
        len(rel.parts) >= 4
        and rel.parts[0] == "packages"
        and rel.parts[1] == "contract"
        and rel.parts[2] == "src"
        and rel.parts[3] == "site-document"
    )
    if rel.parts[0] == "plugins":
        plugin_root: Path | None = repo_root / "plugins" / rel.parts[1]
    elif len(rel.parts) >= 2 and rel.parts[0] == "packages" and rel.parts[1] == "site-document-engine":
        plugin_root = repo_root / "packages" / "site-document-engine"
    else:
        plugin_root = None
    label = f"{rel.as_posix()}{suffix}"
    errs = SOURCE_CHECKS.check_file_purity(
        path,
        label=label,
        is_contract=is_contract,
        is_site_document=is_site_document,
        plugin_root=plugin_root,
    )
    for extra in _check_extra_dynamic_patterns(path, label):
        if extra not in errs:
            errs.append(extra)
    return errs


def check_purity(repo_root: Path) -> Any:
    """PURE-01 / DEP-01: verify zero browser/storage/network/dynamic APIs and strict imports."""
    errors: list[str] = []
    notes: list[str] = []
    targets = [p for p in R.list_repo_files(repo_root) if R.is_purity_source_path(p.relative_to(repo_root))]
    plugin_targets = [p for p in targets if p.relative_to(repo_root).parts[0] == "plugins"]
    if not plugin_targets:
        notes.append("not-yet-initialized: no plugins/*/src files yet (pre-045)")

    for path in targets:
        errors.extend(_check_single_purity_file(repo_root, path, path.relative_to(repo_root)))

    dirty = R.dirty_head_paths(repo_root)
    dirty_purity = [rel for rel in sorted(dirty) if R.is_purity_source_path(Path(rel))]
    if dirty_purity:
        with tempfile.TemporaryDirectory(prefix="sites-head-purity-") as tmp:
            tmp_root = Path(tmp)
            for rel_str in dirty_purity:
                blob = R.read_git_blob_text(repo_root, "HEAD", rel_str)
                if blob is None:
                    continue
                target = tmp_root / rel_str
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(blob, encoding="utf-8")
                errors.extend(_check_single_purity_file(tmp_root, target, Path(rel_str), suffix=" (HEAD)"))
    return R.CheckResult(errors, notes)


def _scan_r2_entry(rel: Path, text: str | None, suffix_note: str = "") -> list[str]:
    errors: list[str] = []
    rel_posix = rel.as_posix()
    for forbidden_prefix in R.FORBIDDEN_R2_PATHS:
        if rel_posix == forbidden_prefix or rel_posix.startswith(f"{forbidden_prefix}/"):
            errors.append(
                f"R1-SCOPE: '{rel_posix}'{suffix_note} is deferred to R2+ and forbidden in R1 (ADR-0055, ADR-0068)"
            )
            return errors
    if not rel.parts or rel.parts[0] not in {"packages", "plugins"}:
        return errors
    if any(part in R.SKIP_DIRS for part in rel.parts):
        return errors
    if R.FORBIDDEN_R2_NAME_RE.search(rel_posix):
        errors.append(f"R1-SCOPE: {rel_posix}{suffix_note}: R2-deferred path/file is forbidden in R1")
    if text is None or any(part in {"tests", "fixtures"} for part in rel.parts):
        return errors
    if rel.suffix not in (*R.TS_EXTENSIONS, ".json"):
        return errors
    scan = SOURCE_CHECKS._strip_ts_comments(text) if rel.suffix in R.TS_EXTENSIONS else text
    for sym_name, pattern in R.FORBIDDEN_R2_SYMBOLS:
        if pattern.search(scan):
            errors.append(f"R1-SCOPE: {rel_posix}{suffix_note}: forbidden R2-deferred symbol '{sym_name}' in R1")
    return errors


def _check_r2_surfaces(repo_root: Path) -> Any:
    """ADR-0055 / ADR-0068 / ADR-0098: reject plugins/youtube and minus/collection controls."""
    errors = list(SOURCE_CHECKS.check_r1_scope(repo_root))
    for path in R.list_repo_files(repo_root):
        rel = path.relative_to(repo_root)
        if rel.as_posix().startswith("plugins/youtube/"):
            continue
        text = path.read_text(encoding="utf-8", errors="replace") if rel.suffix in (*R.TS_EXTENSIONS, ".json") else None
        errors.extend(_scan_r2_entry(rel, text))

    for rel_str in sorted(R.dirty_head_paths(repo_root)):
        blob = R.read_git_blob_text(repo_root, "HEAD", rel_str)
        if blob is not None:
            errors.extend(_scan_r2_entry(Path(rel_str), blob, suffix_note=" (HEAD)"))
    return R.CheckResult(errors, [])


def _validate_plugin_ts_text(text: str | None, scope_suffix: str = "") -> list[str]:
    if text is None:
        return [f"ADR-0064: packages/contract/src/plugin.ts is missing{scope_suffix}"]
    code = SOURCE_CHECKS._strip_ts_comments(text)
    if not (R.EMPTY_TEXT_KIND_RE.search(code) and R.DEGRADED_KIND_RE.search(code)):
        return [
            f"ADR-0064: packages/contract/src/plugin.ts{scope_suffix} must define both EmptyText and Degraded outcomes"
        ]
    return []


def _validate_x_manifest_text(text: str, scope_suffix: str = "") -> list[str]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return [f"ADR-0064: plugins/x/plugin.json{scope_suffix} invalid JSON ({exc})"]
    if not isinstance(data, dict):
        return [f"ADR-0064: plugins/x/plugin.json{scope_suffix} root must be a JSON object"]
    errors: list[str] = []
    raw_matches = data.get("matches")
    matches = raw_matches if isinstance(raw_matches, list) else []
    hosts = {m.split("://", 1)[1].split("/", 1)[0] for m in matches if isinstance(m, str) and "://" in m}
    missing = sorted(R.X_REQUIRED_HOSTS - hosts)
    if missing:
        errors.append(f"ADR-0064: plugins/x/plugin.json{scope_suffix} missing required hosts: {', '.join(missing)}")
    aliases = data.get("canonicalDomainAliases", {})
    if not isinstance(aliases, dict) or aliases.get("twitter.com") != "x.com":
        errors.append(
            f"ADR-0064: plugins/x/plugin.json{scope_suffix} must map canonicalDomainAliases['twitter.com'] -> 'x.com'"
        )
    return errors


def _check_r1_scope_and_empty_text(repo_root: Path) -> Any:
    """ADR-0064: verify EmptyText/Degraded in contract and R1 x/instagram host scope when present."""
    plugin_ts_rel = "packages/contract/src/plugin.ts"
    plugin_ts = repo_root / plugin_ts_rel
    wt_plugin_ts = plugin_ts.read_text(encoding="utf-8", errors="replace") if plugin_ts.is_file() else None
    errors = _validate_plugin_ts_text(wt_plugin_ts)

    dirty = R.dirty_head_paths(repo_root)
    if plugin_ts_rel in dirty:
        errors.extend(_validate_plugin_ts_text(R.read_git_blob_text(repo_root, "HEAD", plugin_ts_rel), " (HEAD)"))

    notes: list[str] = []
    x_rel = "plugins/x/plugin.json"
    x_manifest = repo_root / x_rel
    ig_manifest = repo_root / "plugins" / "instagram" / "plugin.json"
    if not x_manifest.is_file() and not ig_manifest.is_file():
        notes.append("not-yet-initialized: plugins/x and plugins/instagram absent (pre-045)")
    elif x_manifest.is_file():
        errors.extend(_validate_x_manifest_text(x_manifest.read_text(encoding="utf-8", errors="replace")))

    if x_rel in dirty:
        head_x = R.read_git_blob_text(repo_root, "HEAD", x_rel)
        if head_x is not None:
            errors.extend(_validate_x_manifest_text(head_x, " (HEAD)"))
    return R.CheckResult(errors, notes)


def _validate_bounds_ts_text(text: str | None, scope_suffix: str = "") -> list[str]:
    if text is None:
        return [f"BUDGET-04: packages/contract/src/bounds.ts is missing{scope_suffix}"]
    code = SOURCE_CHECKS._strip_ts_comments(text)
    errors: list[str] = []
    m_chars = R.MAX_CHARS_RE.search(code)
    m_bytes = R.MAX_BYTES_RE.search(code)
    if m_chars is None or int(m_chars.group(1)) != 1200:
        errors.append(f"BUDGET-04: packages/contract/src/bounds.ts{scope_suffix} must lock maxChars: 1200")
    if m_bytes is None or int(m_bytes.group(1)) != 2400:
        errors.append(f"BUDGET-04: packages/contract/src/bounds.ts{scope_suffix} must lock maxUtf8Bytes: 2400")
    return errors


def _validate_manifest_reads_text(label: str, text: str) -> list[str]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict):
        return []
    reads = data.get("reads")
    if not isinstance(reads, list):
        return []
    errors: list[str] = []
    for entry in reads:
        if not isinstance(entry, str):
            continue
        match = R.FORBIDDEN_READ_TOKEN_RE.search(entry)
        if match is not None:
            errors.append(
                f"BUDGET-04: {label}: reads entry '{entry}' "
                f"violates no-author/no-metadata extraction ('{match.group(1).lower()}')"
            )
    return errors


def _check_bounds_and_no_author(repo_root: Path) -> Any:
    """BUDGET-04 / SITE-01: verify 1200-char / 2400-byte bounds and no-author reads declarations."""
    bounds_rel = "packages/contract/src/bounds.ts"
    bounds_ts = repo_root / bounds_rel
    wt_bounds = bounds_ts.read_text(encoding="utf-8", errors="replace") if bounds_ts.is_file() else None
    errors = _validate_bounds_ts_text(wt_bounds)

    dirty = R.dirty_head_paths(repo_root)
    if bounds_rel in dirty:
        errors.extend(_validate_bounds_ts_text(R.read_git_blob_text(repo_root, "HEAD", bounds_rel), " (HEAD)"))

    for plugin_dir in _list_plugin_dirs(repo_root):
        manifest = plugin_dir / "plugin.json"
        if manifest.is_file():
            errors.extend(
                _validate_manifest_reads_text(
                    f"plugins/{plugin_dir.name}/plugin.json",
                    manifest.read_text(encoding="utf-8", errors="replace"),
                )
            )
    for rel_str in sorted(dirty):
        if rel_str.startswith("plugins/") and rel_str.endswith("/plugin.json"):
            blob = R.read_git_blob_text(repo_root, "HEAD", rel_str)
            if blob is not None:
                errors.extend(_validate_manifest_reads_text(f"{rel_str} (HEAD)", blob))
    return R.CheckResult(errors, [])


def _validate_fixture_content(label: str, suffix: str, text: str | None) -> list[str]:
    if suffix.lower() in R.FORBIDDEN_FIXTURE_BINARY_EXTS:
        return [f"HYG-01: {label}: binary media/screenshot fixture is forbidden (commit synthetic DOM text only)"]
    if text is None:
        return []
    errors: list[str] = []
    for leak_label, pattern in R.FIXTURE_LEAK_PATTERNS:
        if pattern.search(text):
            errors.append(f"HYG-01: {label}: forbidden {leak_label} detected in fixture")
    for match in R.EMAIL_RE.finditer(text):
        if not R.is_synthetic_email_domain(match.group(1)):
            errors.append(
                f"HYG-01: {label}: non-synthetic email domain '@{match.group(1)}' in fixture (use .invalid or example.com)"
            )
    return errors


def _check_synthetic_fixtures(repo_root: Path) -> Any:
    """HYG-01: reject screenshots/media, local machine paths, auth tokens, and real emails in fixtures."""
    fixture_files = [p for p in R.list_repo_files(repo_root) if R.is_fixture_path(p.relative_to(repo_root))]
    errors: list[str] = []
    notes: list[str] = []
    if not fixture_files:
        notes.append("not-yet-initialized: no fixture files yet (pre-045)")
    for path in fixture_files:
        rel = path.relative_to(repo_root).as_posix()
        text = None if path.suffix.lower() in R.FORBIDDEN_FIXTURE_BINARY_EXTS else path.read_text(encoding="utf-8", errors="replace")
        errors.extend(_validate_fixture_content(rel, path.suffix, text))

    for rel_str in sorted(R.dirty_head_paths(repo_root)):
        rel_path = Path(rel_str)
        if not R.is_fixture_path(rel_path) or not R.head_blob_exists(repo_root, rel_str):
            continue
        text = None if rel_path.suffix.lower() in R.FORBIDDEN_FIXTURE_BINARY_EXTS else R.read_git_blob_text(repo_root, "HEAD", rel_str)
        errors.extend(_validate_fixture_content(f"{rel_str} (HEAD)", rel_path.suffix, text))
    return R.CheckResult(errors, notes)


def _is_suppression_target(rel: Path) -> bool:
    if any(part in R.SKIP_DIRS for part in rel.parts):
        return False
    return rel.suffix in (*R.TS_EXTENSIONS, ".py", ".sh") or (len(rel.parts) == 2 and rel.parts[0] == ".githooks")


def _scan_suppression_text(label: str, suffix: str, rel_parts: tuple[str, ...], text: str) -> list[str]:
    errors: list[str] = []
    if suffix in R.TS_EXTENSIONS:
        for offset, comment in SOURCE_CHECKS._iter_ts_comments(text):
            directive = SOURCE_CHECKS.TS_FORBIDDEN_DIRECTIVE_RE.search(comment)
            if directive is not None:
                line_no = text.count("\n", 0, offset) + 1
                errors.append(f"LINT-01: {label}:{line_no}: inline suppression '{directive.group(0)}' is forbidden")
    elif suffix == ".py":
        comments, tok_err = R.iter_py_comments(text)
        if tok_err is not None:
            return [f"LINT-01: {label}: {tok_err}"]
        for line_no, comment in comments:
            if R.PY_COMMENT_SUPPRESSION_RE.search(comment):
                errors.append(f"LINT-01: {label}:{line_no}: inline Python suppression is forbidden")
    elif suffix == ".sh" or (len(rel_parts) == 2 and rel_parts[0] == ".githooks"):
        for line_no, line in enumerate(text.splitlines(), start=1):
            if R.SH_NO_VERIFY_RE.search(line.split("#", 1)[0]):
                errors.append(f"LINT-01: {label}:{line_no}: git hook bypass '--no-verify'/'-n' is forbidden")
    return errors


def _check_no_suppressions(repo_root: Path) -> Any:
    """LINT-01: reject inline TS/JS/Python suppressions and shell --no-verify flags."""
    errors: list[str] = []
    for path in R.list_repo_files(repo_root):
        rel = path.relative_to(repo_root)
        if not _is_suppression_target(rel):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        errors.extend(_scan_suppression_text(rel.as_posix(), rel.suffix, rel.parts, text))

    for rel_str in sorted(R.dirty_head_paths(repo_root)):
        rel = Path(rel_str)
        if not _is_suppression_target(rel):
            continue
        blob = R.read_git_blob_text(repo_root, "HEAD", rel_str)
        if blob is not None:
            errors.extend(_scan_suppression_text(f"{rel_str} (HEAD)", rel.suffix, rel.parts, blob))
    return R.CheckResult(errors, [])


def check_r1_scope(repo_root: Path) -> Any:
    """Aggregate all R1 scope, EmptyText/Degraded, BUDGET-04, synthetic fixtures, LINT-01, and hooks checks."""
    errors: list[str] = []
    notes: list[str] = []
    for fn in (
        _check_r2_surfaces,
        _check_r1_scope_and_empty_text,
        _check_bounds_and_no_author,
        _check_synthetic_fixtures,
        _check_no_suppressions,
        _check_hooks_path_policy,
    ):
        res = fn(repo_root)
        errors.extend(res.errors)
        notes.extend(res.notes)
    return R.CheckResult(errors, notes)


def _scan_isolation_text(label: str, text: str) -> list[str]:
    errors: list[str] = []
    for pat_label, pattern in R.CONSUMER_PATTERNS:
        if pattern.search(text):
            errors.append(
                f"ADR-0038: {label}: forbidden consumer/private reference '{pat_label}' in unpolar-sites"
            )
    return errors


def check_isolation(repo_root: Path) -> Any:
    """ADR-0038 / OSS-01: reject consumer/private repository references in source, manifests, and build config."""
    errors: list[str] = []
    for path in R.collect_isolation_paths(repo_root):
        rel = path.relative_to(repo_root).as_posix()
        errors.extend(_scan_isolation_text(rel, path.read_text(encoding="utf-8", errors="replace")))

    for rel_str in sorted(R.dirty_head_paths(repo_root)):
        if R.is_isolation_path(rel_str):
            blob = R.read_git_blob_text(repo_root, "HEAD", rel_str)
            if blob is not None:
                errors.extend(_scan_isolation_text(f"{rel_str} (HEAD)", blob))
    return R.CheckResult(errors, [])


def _check_dom_and_isolation_guardrail(repo_root: Path) -> Any:
    purity_res = check_purity(repo_root)
    iso_res = check_isolation(repo_root)
    return R.CheckResult(purity_res.errors + iso_res.errors, purity_res.notes + iso_res.notes)


def _check_dynamic_and_suppressions_guardrail(repo_root: Path) -> Any:
    purity_res = check_purity(repo_root)
    sup_res = _check_no_suppressions(repo_root)
    return R.CheckResult(purity_res.errors + sup_res.errors, purity_res.notes + sup_res.notes)


HARD_GUARDRAIL_CHECKS: dict[str, Callable[[Path], Any]] = {
    "Zero R2+ scope in R1": _check_r2_surfaces,
    "DOM knowledge only & zero consumer coupling": _check_dom_and_isolation_guardrail,
    "Protect `plugin.json` & literal `https` patterns": check_plugin_schema,
    "Scope & `EmptyText` vs `Degraded` (`ADR-0064`)": _check_r1_scope_and_empty_text,
    "Always bump `packages/contract/VERSION`": check_contract_version,
    "No-author extraction & bounds (`BUDGET-04`)": _check_bounds_and_no_author,
    "Synthetic fixtures only (`HYG-01`)": _check_synthetic_fixtures,
    "No dynamic code & zero suppressions (`LINT-01`)": _check_dynamic_and_suppressions_guardrail,
    "Keep `core.hooksPath` unset": _check_hooks_path_policy,
}


def _fixture_git(path: Path, args: list[str]) -> None:
    proc = R.run_cmd(["git", "-c", "commit.gpgsign=false", "-c", "init.templateDir=", *args], path)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")


def _init_selftest_fixture(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _fixture_git(path, ["init", "-b", "main"])
    _fixture_git(path, ["config", "user.name", "SelfTest"])
    _fixture_git(path, ["config", "user.email", "selftest@unpolar.invalid"])
    files = {
        "AGENTS.md": "# AGENTS.md\n\n## Hard R1 Guardrails (NEVER VIOLATE)\n\n"
        + "\n".join(f"- **{t}:** rule." for t in HARD_GUARDRAIL_CHECKS)
        + "\n",
        "package.json": json.dumps({"name": "@unpolar/sites-workspace", "version": "1.0.0"}, indent=2) + "\n",
        "packages/contract/VERSION": "1\n",
        "packages/contract/package.json": json.dumps({"name": "@unpolar/sites-contract", "version": "1.0.0"}) + "\n",
        "packages/contract/src/version.ts": "export const CONTRACT_VERSION = 1 as const;\n",
        "packages/contract/src/bounds.ts": "export const EXTRACTION_BOUNDS = { maxChars: 1200, maxUtf8Bytes: 2400 };\n",
        "packages/contract/src/plugin.ts": 'export type R = { kind: "EmptyText" } | { kind: "Degraded" };\n',
        "packages/contract/schema/plugin.schema.json": json.dumps(
            {"additionalProperties": False, "required": ["schema", "siteId", "name", "matches", "reads"], "properties": {}}
        )
        + "\n",
        "plugins/x/plugin.json": json.dumps(
            {
                "schema": 1,
                "siteId": "x",
                "name": "X",
                "matches": ["https://x.com/*", "https://mobile.x.com/*", "https://www.x.com/*", "https://twitter.com/*"],
                "canonicalDomainAliases": {"twitter.com": "x.com"},
                "reads": ["post text"],
            }
        )
        + "\n",
        "plugins/x/src/index.ts": 'import type { R } from "@unpolar/sites-contract";\nexport const ok: R = { kind: "EmptyText" };\n',
        "plugins/x/fixtures/synthetic.html": "<article>Synthetic test post for user@unpolar.invalid</article>\n",
        "tools/sites/protected-paths.yaml": "protected_paths:\n"
        + "".join(f"  - {pat}\n" for pat in sorted(POLICY_AND_CI.REQUIRED_PROTECTED_PATTERNS)),
        ".githooks/pre-commit": '#!/bin/sh\nif [ "$(git config --get core.hooksPath || true)" = ".githooks" ]; then exit 1; fi\n',
        ".githooks/pre-push": '#!/bin/sh\nif [ "$(git config --get core.hooksPath || true)" = ".githooks" ]; then exit 1; fi\n',
    }
    for rel, content in files.items():
        target = path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    _fixture_git(path, ["add", "-A"])
    _fixture_git(path, ["commit", "-m", "init fixture"])
    _fixture_git(path, ["update-ref", "refs/remotes/origin/main", "HEAD"])


def _selftest_mutators() -> dict[str, list[tuple[str, str | None, str]]]:
    return {
        "Zero R2+ scope in R1": [
            ("plugins/youtube/plugin.json", "{}\n", "R1-SCOPE:"),
            ("packages/contract/src/r2.ts", "export interface CollectionChoice { id: string }\n", "R1-SCOPE:"),
            ("plugins/x/src/minus.ts", "export function recordMinus(): void {}\n", "R1-SCOPE:"),
        ],
        "DOM knowledge only & zero consumer coupling": [
            ("plugins/x/src/index.ts", "export const x = browser.runtime.sendMessage({});\n", "PURE-01:"),
            ("plugins/x/src/index.ts", 'import { a } from "../../instagram/src/index.js";\nexport const x = a;\n', "DEP-01:"),
            ("package.json", '{"name":"x","homepage":"https://github.com/bajor/unpolar"}\n', "ADR-0038:"),
            ("packages/contract/src/version.ts", "// https://github.com/bajor/unpolar-inference\nexport const CONTRACT_VERSION = 1;\n", "ADR-0038:"),
        ],
        "Protect `plugin.json` & literal `https` patterns": [
            ("plugins/x/plugin.json", json.dumps({"schema": 1, "siteId": "x", "name": "X", "matches": ["<all_urls>"], "reads": ["post text"]}), "SITE-01:"),
            ("plugins/x/plugin.json", json.dumps({"schema": 1, "siteId": "x", "name": "X", "matches": ["https://*.x.com/*"], "reads": ["post text"]}), "SITE-01:"),
            ("plugins/x/plugin.json", json.dumps({"schema": 1, "siteId": "x", "name": "X", "matches": ["https://x.com/*"], "optional_host_permissions": ["https://x.com/*"], "reads": ["post text"]}), "SITE-01:"),
        ],
        "Scope & `EmptyText` vs `Degraded` (`ADR-0064`)": [
            ("packages/contract/src/plugin.ts", 'export type R = { kind: "Degraded" };\n', "ADR-0064:"),
            ("plugins/x/plugin.json", json.dumps({"schema": 1, "siteId": "x", "name": "X", "matches": ["https://x.com/*"], "reads": ["post text"]}), "ADR-0064:"),
        ],
        "Always bump `packages/contract/VERSION`": [
            ("packages/contract/src/extra.ts", "export const added = true;\n", "REL-02:"),
        ],
        "No-author extraction & bounds (`BUDGET-04`)": [
            ("packages/contract/src/bounds.ts", "export const EXTRACTION_BOUNDS = { maxChars: 1400, maxUtf8Bytes: 2400 };\n", "BUDGET-04:"),
            ("plugins/x/plugin.json", json.dumps({"schema": 1, "siteId": "x", "name": "X", "matches": ["https://x.com/*"], "reads": ["author handle"]}), "BUDGET-04:"),
        ],
        "Synthetic fixtures only (`HYG-01`)": [
            ("plugins/x/fixtures/capture.png", "PNG", "HYG-01:"),
            ("plugins/x/fixtures/real.html", "<p>Contact alice@realcorp.com</p>\n", "HYG-01:"),
        ],
        "No dynamic code & zero suppressions (`LINT-01`)": [
            ("plugins/x/src/index.ts", "export const x = eval('1');\n", "PURE-01:"),
            ("plugins/x/src/index.ts", "export const x = new Blob(['1']);\n", "PURE-01:"),
            ("plugins/x/src/index.ts", "// " + "eslint-disable-next-line\nexport const x = 1;\n", "LINT-01:"),
            ("plugins/x/src/index.ts", "// " + "@ts-expect-error\nexport const x = 1;\n", "LINT-01:"),
        ],
        "Keep `core.hooksPath` unset": [
            ("__git_hooks_path__", ".githooks", "ADR-0067:"),
        ],
    }


def run_self_test(repo_root: Path) -> int:
    """A1: verify 1:1 AGENTS.md guardrail mapping against positive and negative disposable fixtures."""
    errors: list[str] = []
    agents_titles = R.parse_agents_hard_guardrails(repo_root / "AGENTS.md")
    expected_titles = list(HARD_GUARDRAIL_CHECKS.keys())
    if agents_titles != expected_titles:
        errors.append(f"A1: AGENTS.md Hard R1 Guardrails mismatch: agents={agents_titles!r} vs registered={expected_titles!r}")

    mutators = _selftest_mutators()
    with tempfile.TemporaryDirectory(prefix="verify-sites-selftest-") as tmp:
        clean_fx = Path(tmp) / "clean"
        _init_selftest_fixture(clean_fx)
        for title, fn in HARD_GUARDRAIL_CHECKS.items():
            pos = fn(clean_fx)
            if pos.errors:
                errors.append(f"self-test positive FAILED for '{title}': {pos.errors}")

        for idx, (title, fn) in enumerate(HARD_GUARDRAIL_CHECKS.items()):
            for sub_idx, (rel, content, expected_prefix) in enumerate(mutators[title]):
                neg_fx = Path(tmp) / f"neg-{idx}-{sub_idx}"
                _init_selftest_fixture(neg_fx)
                if rel == "__git_hooks_path__" and content is not None:
                    _fixture_git(neg_fx, ["config", "--local", "core.hooksPath", content])
                elif content is not None:
                    target = neg_fx / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8")
                neg_errs = fn(neg_fx).errors
                if not any(err.startswith(expected_prefix) for err in neg_errs):
                    errors.append(
                        f"self-test negative FAILED for '{title}' ({rel}): expected '{expected_prefix}', got {neg_errs}"
                    )

    status = "PASS" if not errors else "FAIL"
    print(f"[self-test] {status} (guardrails={len(HARD_GUARDRAIL_CHECKS)}, errors={len(errors)})")
    for err in errors:
        print(f"  ERROR: {err}")
    print(f"Overall: {status} (total_errors={len(errors)})")
    return 0 if not errors else 1


def write_evidence(evidence_dir: Path, repo_root: Path, results: dict[str, Any]) -> None:
    """Write machine-readable report.json and human-readable summary.md."""
    evidence_dir.mkdir(parents=True, exist_ok=True)
    head = R.run_cmd(["git", "rev-parse", "HEAD"], repo_root).stdout.strip() or "unknown"
    utc_tz = getattr(dt, "UTC", dt.timezone(dt.timedelta(0)))
    total_errors = sum(len(res.errors) for res in results.values())
    payload: dict[str, Any] = {
        "generated_at_utc": dt.datetime.now(utc_tz).isoformat(),
        "repo_root": str(repo_root),
        "repo_head": head,
        "total_errors": total_errors,
        "checks": {
            k: {"status": "OK" if not v.errors else "FAIL", "error_count": len(v.errors), "errors": v.errors, "notes": v.notes}
            for k, v in results.items()
        },
    }
    (evidence_dir / "report.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    md = [
        "# verify-sites-contract report",
        "",
        f"- Generated UTC: `{payload['generated_at_utc']}`",
        f"- Repo HEAD: `{head}`",
        f"- Overall: `{'PASS' if total_errors == 0 else 'FAIL'}` (`total_errors={total_errors}`)",
        "",
    ]
    for name, res in results.items():
        md.append(f"## {name}: {'OK' if not res.errors else 'FAIL'} ({len(res.errors)} errors)")
        md.extend(f"- Note: {n}" for n in res.notes)
        md.extend(f"- ERROR: {e}" for e in res.errors)
        md.append("")
    (evidence_dir / "summary.md").write_text("\n".join(md), encoding="utf-8")


def _run_suite(suite: str, repo_root: Path, base: str | None) -> Any:
    if suite == "doctor":
        return check_doctor(repo_root)
    if suite == "contract-version":
        return check_contract_version(repo_root, base=base)
    if suite == "plugin-schema":
        return check_plugin_schema(repo_root)
    if suite == "purity":
        return check_purity(repo_root)
    if suite == "r1-scope":
        return check_r1_scope(repo_root)
    return check_isolation(repo_root)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        nargs="?",
        choices=("doctor", "contract-version", "plugin-schema", "purity", "r1-scope", "isolation", "all"),
        help="Verification check to run (omit only with --self-test)",
    )
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[4], help="Repository root")
    parser.add_argument("--base", default=None, help="Base git ref for contract-version diff (default: origin/main)")
    parser.add_argument("--evidence-dir", type=Path, default=None, help="Directory for report.json and summary.md")
    parser.add_argument("--self-test", action="store_true", help="Verify 1:1 AGENTS.md guardrail mapping")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    repo_root = args.repo_root.resolve()
    if args.self_test:
        return run_self_test(repo_root)
    if args.command is None:
        parser.error("a command is required unless --self-test is passed")
    suites = (
        ("doctor", "contract-version", "plugin-schema", "purity", "r1-scope", "isolation")
        if args.command == "all"
        else (args.command,)
    )
    results: dict[str, Any] = {}
    for suite in suites:
        res = _run_suite(suite, repo_root, base=args.base)
        results[suite] = res
        print(f"[{suite}] {'OK' if not res.errors else 'FAIL'} (errors={len(res.errors)})")
        for note in res.notes:
            print(f"  NOTE: {note}")
        for err in res.errors:
            print(f"  ERROR: {err}")
    if args.evidence_dir is not None:
        write_evidence(args.evidence_dir.resolve(), repo_root, results)
    total = sum(len(res.errors) for res in results.values())
    print(f"Overall: {'PASS' if total == 0 else 'FAIL'} (total_errors={total})")
    return 0 if total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
