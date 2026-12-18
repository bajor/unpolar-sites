#!/usr/bin/env python3
"""Verify that ../unpolar-performance is in sync with github.com/bajor/unpolar-sites."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple

REPO_KEY = "unpolar-sites"
PERF_WATCHED_PREFIXES: tuple[str, ...] = (
    "packages/contract/",
    "perf/",
)
PERF_WATCHED_PATHS: tuple[str, ...] = (
    *PERF_WATCHED_PREFIXES,
    "plugins/**/plugin.json",
)
EXCLUDED_PREFIXES: tuple[str, ...] = (
    ".agents/",
    ".claude/",
    "tools/tests/",
    "packages/contract/dist/",
    "packages/contract/tests/",
)
BUDGET_CONFIG_SUFFIXES: frozenset[str] = frozenset(
    {".ts", ".js", ".mjs", ".cjs", ".json", ".yaml", ".yml", ".py"}
)
BUDGET_NAME_TOKENS: tuple[str, ...] = (
    "bounds",
    "budget",
    "perf-04",
    "perf_04",
    "script-size",
    "script_size",
    "size-cap",
    "size_cap",
    "size-limit",
    "size_limit",
)
STALE_BOUNDS_PHRASES: tuple[tuple[str, str], ...] = (
    ("storage_char_limit: null", "still reports `storage_char_limit: null`"),
    ("item_text_byte_cap: null", "still reports `item_text_byte_cap: null`"),
)

SITES_FILE_LINK_RE = re.compile(
    r"https://github\.com/bajor/unpolar-sites/(?:blob|tree)/main/([^\"'#?\s<>]+)"
)
LEGACY_FORGE_PREFIX = "https://entire.com/" + "et/" + "unpolar/"
LEGACY_LINK_RE = re.compile(re.escape(LEGACY_FORGE_PREFIX), re.IGNORECASE)
EXTRACTION_MAX_CHARS_RE = re.compile(r"\bmaxChars\s*:\s*([0-9][0-9_]*)\b")
EXTRACTION_MAX_BYTES_RE = re.compile(r"\bmaxUtf8Bytes\s*:\s*([0-9][0-9_]*)\b")
INNE_SECTION_7_RE = re.compile(
    r'<h2\s+id="skrypty"[^>]*>.*?(?=<h2\b|\Z)', re.DOTALL | re.IGNORECASE
)

SCRUBBED_GIT_ENV_VARS: tuple[str, ...] = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
)


class SyncState(NamedTuple):
    """Cached change-detection result relative to `source_commits["unpolar-sites"]`."""

    src_commit: str | None
    watched_hits: list[str]
    errors: list[str]
    initialized: bool


class ExtractionBounds(NamedTuple):
    """Parsed `BUDGET-04` extraction window bounds from `packages/contract/src/bounds.ts`."""

    max_chars: int
    max_utf8_bytes: int


def sanitized_subprocess_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base_env is None else base_env)
    for var in SCRUBBED_GIT_ENV_VARS:
        env.pop(var, None)
    return env


def run_cmd(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=sanitized_subprocess_env(),
        capture_output=True,
        text=True,
        check=False,
    )


def _normalize_rel_path(value: str) -> str:
    norm = value
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def format_num_variants(val: int) -> tuple[str, ...]:
    s = str(val)
    if val >= 1000 and len(s) == 4:
        return (s, f"{s[0]}&#8239;{s[1:]}", f"{s[0]} {s[1:]}", f"{s[0]},{s[1:]}")
    if val >= 10000:
        grouped = f"{val:,}"
        return (s, grouped, grouped.replace(",", "&#8239;"), grouped.replace(",", " "))
    return (s,)


def _contains_num(text: str, val: int) -> bool:
    return any(
        re.search(rf"(?<!\d){re.escape(variant)}(?!\d)", text) is not None
        for variant in format_num_variants(val=val)
    )


def load_json_object(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError("expected a JSON object")
    return data


def _validate_source_commits(source_commits: Any, meta_path: Path) -> list[str]:
    if source_commits is None:
        return []
    if not isinstance(source_commits, dict):
        return [f"{meta_path}: `source_commits` must be a JSON object"]
    raw_sha = source_commits.get(REPO_KEY)
    if raw_sha is None:
        return []
    if not isinstance(raw_sha, str) or not raw_sha.strip():
        return [f'{meta_path}: `source_commits["{REPO_KEY}"]` must be a non-empty string']
    return []


def _validate_meta_schema(meta: dict[str, Any], meta_path: Path) -> list[str]:
    errors: list[str] = []
    if not isinstance(meta.get("source_commit"), str) or not meta["source_commit"].strip():
        errors.append(f"{meta_path}: missing non-empty `source_commit`")
    if not isinstance(meta.get("as_of"), str) or not meta["as_of"].strip():
        errors.append(f"{meta_path}: missing non-empty `as_of`")
    errors.extend(_validate_source_commits(meta.get("source_commits"), meta_path))
    return errors


def _check_no_sites_report_chain(perf_root: Path) -> list[str]:
    forbidden = perf_root / "reports" / REPO_KEY
    if not forbidden.exists():
        return []
    return [
        (
            f"{perf_root.name}/reports/{REPO_KEY}: forbidden PERF-12 report directory "
            "(github.com/bajor/unpolar-sites writes no performance report chain per P01a)"
        )
    ]


def _check_perf_checkout(perf_root: Path) -> list[str]:
    if not perf_root.exists():
        return [
            (
                f"unpolar-performance checkout not found at `{perf_root}` "
                "(set --perf-root or UNPOLAR_PERFORMANCE_REPO)"
            )
        ]
    required = (
        "data/meta.json",
        "src/inne.html",
        "src/kontekst.html",
        "scripts/build.py",
        "scripts/check_site.py",
        "Makefile",
    )
    errors = [
        f"{perf_root / rel}: missing required unpolar-performance file"
        for rel in required
        if not (perf_root / rel).exists()
    ]
    meta_path = perf_root / "data" / "meta.json"
    if meta_path.exists():
        try:
            errors.extend(_validate_meta_schema(load_json_object(meta_path), meta_path))
        except (json.JSONDecodeError, TypeError, ValueError, OSError) as exc:
            errors.append(f"{meta_path}: invalid JSON: {exc}")
    errors.extend(_check_no_sites_report_chain(perf_root=perf_root))
    return errors


def check_doctor(repo_root: Path, perf_root: Path) -> list[str]:
    errors = [
        f"missing required executable `{tool}` on PATH"
        for tool in ("python3", "git", "make")
        if shutil.which(tool) is None
    ]
    if not (repo_root / ".git").exists():
        errors.append(f"repo root `{repo_root}` is not a git repository")
    errors.extend(_check_perf_checkout(perf_root=perf_root))
    return errors


def current_branch_name(repo_root: Path) -> str:
    proc = run_cmd(cmd=["git", "symbolic-ref", "--short", "HEAD"], cwd=repo_root)
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else "HEAD"


def _is_plugin_manifest(norm: str) -> bool:
    posix = PurePosixPath(norm)
    return len(posix.parts) >= 3 and posix.parts[0] == "plugins" and posix.name == "plugin.json"


def _is_budget_or_bounds_file(norm: str) -> bool:
    posix = PurePosixPath(norm)
    if norm.startswith("docs/") or "tests" in posix.parts:
        return False
    if posix.suffix.lower() not in BUDGET_CONFIG_SUFFIXES:
        return False
    name_lower = posix.name.lower()
    return any(token in name_lower for token in BUDGET_NAME_TOKENS)


def is_watched_path(rel_path: str) -> bool:
    """Return True when a repo-relative path belongs to `PERF_WATCHED_PATHS` or bounds/budgets."""
    norm = _normalize_rel_path(rel_path)
    if norm.startswith(EXCLUDED_PREFIXES):
        return False
    if norm.startswith(PERF_WATCHED_PREFIXES):
        return True
    if _is_plugin_manifest(norm):
        return True
    return _is_budget_or_bounds_file(norm)


def _verify_commit_ancestry(repo_root: Path, src_commit: str, meta_path: Path) -> list[str]:
    verify_rev = run_cmd(
        cmd=["git", "rev-parse", "--verify", f"{src_commit}^{{commit}}"], cwd=repo_root
    )
    if verify_rev.returncode != 0:
        return [
            (
                f'`source_commits["{REPO_KEY}"]` (`{src_commit}`) from `{meta_path}` does not resolve '
                f"in `{repo_root}`: {verify_rev.stderr.strip()}"
            )
        ]
    anc = run_cmd(cmd=["git", "merge-base", "--is-ancestor", src_commit, "HEAD"], cwd=repo_root)
    if anc.returncode != 0:
        return [
            (
                f'`source_commits["{REPO_KEY}"]` (`{src_commit}`) from `{meta_path}` is not an ancestor '
                f"of `HEAD` in `{repo_root}`; sync or rebase before verifying performance parity"
            )
        ]
    return []


def _resolve_sync_base(repo_root: Path, perf_root: Path) -> tuple[str | None, list[str]]:
    meta_path = perf_root / "data" / "meta.json"
    if not meta_path.exists():
        return None, [f"missing `{meta_path}` (run doctor first)"]
    try:
        meta = load_json_object(meta_path)
    except (json.JSONDecodeError, TypeError, ValueError, OSError) as exc:
        return None, [f"{meta_path}: invalid JSON: {exc}"]
    schema_errors = _validate_source_commits(meta.get("source_commits"), meta_path)
    if schema_errors:
        return None, schema_errors
    source_commits = meta.get("source_commits")
    raw_sha = source_commits.get(REPO_KEY) if isinstance(source_commits, dict) else None
    if not isinstance(raw_sha, str) or not raw_sha.strip():
        return None, []
    src_commit = raw_sha.strip()
    return src_commit, _verify_commit_ancestry(repo_root, src_commit, meta_path)


def _resolve_unseeded_diff_base(repo_root: Path) -> str | None:
    """Use `origin/main` as an optional unpushed-diff base only when reachable and an ancestor."""
    verify = run_cmd(cmd=["git", "rev-parse", "--verify", "origin/main^{commit}"], cwd=repo_root)
    if verify.returncode != 0:
        return None
    anc = run_cmd(cmd=["git", "merge-base", "--is-ancestor", "origin/main", "HEAD"], cwd=repo_root)
    return "origin/main" if anc.returncode == 0 else None


def _parse_porcelain_z(stdout: str) -> set[str]:
    changed: set[str] = set()
    tokens = stdout.split("\0")
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        idx += 1
        if len(tok) < 4:
            continue
        changed.add(tok[3:])
        is_rename_or_copy = tok[0] in ("R", "C") or tok[1] in ("R", "C")
        if is_rename_or_copy and idx < len(tokens):
            if tokens[idx]:
                changed.add(tokens[idx])
            idx += 1
    return changed


def _collect_changed_paths(repo_root: Path, diff_base: str | None) -> tuple[set[str], list[str]]:
    changed: set[str] = set()
    if diff_base is not None:
        diff_proc = run_cmd(
            cmd=["git", "diff", "--name-only", "--no-renames", "-z", f"{diff_base}..HEAD"],
            cwd=repo_root,
        )
        if diff_proc.returncode != 0:
            return changed, [f"git diff {diff_base}..HEAD failed: {diff_proc.stderr.strip()}"]
        changed.update(p for p in diff_proc.stdout.split("\0") if p)
    status_proc = run_cmd(cmd=["git", "status", "--porcelain", "-uall", "-z"], cwd=repo_root)
    if status_proc.returncode != 0:
        return changed, [f"git status --porcelain failed: {status_proc.stderr.strip()}"]
    changed.update(_parse_porcelain_z(stdout=status_proc.stdout))
    return changed, []


def _list_plugin_manifests(repo_root: Path) -> list[Path]:
    plugins_dir = repo_root / "plugins"
    if not plugins_dir.is_dir():
        return []
    return sorted(p for p in plugins_dir.rglob("plugin.json") if p.is_file() and not p.is_symlink())


def detect_watched_changes(repo_root: Path, perf_root: Path) -> SyncState:
    """Detect watched sites performance edits relative to `source_commits["unpolar-sites"]`."""
    initialized = bool(_list_plugin_manifests(repo_root=repo_root))
    src_commit, base_errors = _resolve_sync_base(repo_root=repo_root, perf_root=perf_root)
    if base_errors:
        return SyncState(
            src_commit=src_commit, watched_hits=[], errors=base_errors, initialized=initialized
        )
    diff_base = (
        src_commit if src_commit is not None else _resolve_unseeded_diff_base(repo_root=repo_root)
    )
    changed, diff_errors = _collect_changed_paths(repo_root=repo_root, diff_base=diff_base)
    if diff_errors:
        return SyncState(
            src_commit=src_commit, watched_hits=[], errors=diff_errors, initialized=initialized
        )
    watched_hits = [
        norm
        for norm in sorted({_normalize_rel_path(p) for p in changed})
        if is_watched_path(rel_path=norm)
    ]
    return SyncState(
        src_commit=src_commit, watched_hits=watched_hits, errors=[], initialized=initialized
    )


def _format_unsynced_error(perf_root: Path, baseline_label: str, hits: list[str]) -> str:
    joined = ", ".join(hits[:10])
    suffix = f" (+{len(hits) - 10} more)" if len(hits) > 10 else ""
    return (
        f"{len(hits)} performance-related file(s) changed relative to "
        f"{baseline_label} (`{perf_root}/data/meta.json`): {joined}{suffix}. "
        "Update `unpolar-performance` using `.agents/skills/refresh-limits/SKILL.md` "
        "(updating `src/inne.html`, `src/kontekst.html` when extraction bounds change, and "
        '`data/meta.json` `source_commits["unpolar-sites"]` after merging to `main`), '
        "run `make build && make check`, commit/push there, then re-run "
        "`verify_performance_sync.py all`."
    )


def check_detect(
    perf_root: Path,
    sync_state: SyncState,
    feature_branch: bool = False,
    branch_name: str = "main",
) -> list[str]:
    if sync_state.errors:
        return sync_state.errors
    baseline_label = sync_state.src_commit or f'unseeded `source_commits["{REPO_KEY}"]`'
    if sync_state.watched_hits:
        if feature_branch:
            print(
                f"[detect] INFO: feature branch '{branch_name}' has {len(sync_state.watched_hits)} "
                f"watched change(s) relative to {baseline_label} — deferring detect gate until "
                "post-merge on main; run refresh-limits after merge"
            )
            return []
        return [_format_unsynced_error(perf_root, baseline_label, sync_state.watched_hits)]
    if sync_state.src_commit is None:
        note = (
            "not-yet-initialized (no plugins/*/plugin.json yet; "
            f'source_commits["{REPO_KEY}"] not seeded)'
            if not sync_state.initialized
            else f'source_commits["{REPO_KEY}"] not yet seeded in data/meta.json; '
            "falling back to BUDGET-04 and PERF-04 parity check"
        )
        print(f"[detect] INFO: {note}")
    return []


def check_links(
    repo_root: Path,
    perf_root: Path,
    feature_branch: bool = False,
    branch_name: str = "main",
) -> list[str]:
    if feature_branch:
        print(
            f"[links] INFO: feature branch '{branch_name}' — "
            "deferring link check until post-merge on main"
        )
        return []
    src_dir = perf_root / "src"
    if not src_dir.exists():
        return [f"missing `{src_dir}`"]
    errors: list[str] = []
    for html_path in sorted(src_dir.glob("*.html")):
        text = html_path.read_text(encoding="utf-8")
        if LEGACY_LINK_RE.search(text):
            errors.append(
                f"{perf_root.name}/src/{html_path.name}: forbidden legacy "
                f"`{LEGACY_FORGE_PREFIX}` link (ADR-0070)"
            )
        for match in SITES_FILE_LINK_RE.finditer(text):
            rel_target = match.group(1)
            if not (repo_root / rel_target).exists():
                errors.append(
                    f"{perf_root.name}/src/{html_path.name}: "
                    f"broken unpolar-sites file link `{rel_target}`"
                )
    return errors


def _parse_extraction_bounds(repo_root: Path) -> tuple[ExtractionBounds | None, list[str]]:
    bounds_path = repo_root / "packages" / "contract" / "src" / "bounds.ts"
    if not bounds_path.is_file():
        return None, [f"missing `{bounds_path}` (required for BUDGET-04 extraction bounds parity)"]
    text = bounds_path.read_text(encoding="utf-8")
    chars_match = EXTRACTION_MAX_CHARS_RE.search(text)
    bytes_match = EXTRACTION_MAX_BYTES_RE.search(text)
    if chars_match is None or bytes_match is None:
        return None, [
            "packages/contract/src/bounds.ts: unable to parse numeric `maxChars` and `maxUtf8Bytes`"
        ]
    max_chars = int(chars_match.group(1).replace("_", ""))
    max_bytes = int(bytes_match.group(1).replace("_", ""))
    if max_chars < 1 or max_bytes < 1:
        return None, [
            "packages/contract/src/bounds.ts: `maxChars` and `maxUtf8Bytes` must be positive integers"
        ]
    return ExtractionBounds(max_chars=max_chars, max_utf8_bytes=max_bytes), []


def _check_budget_04_parity(
    bounds: ExtractionBounds,
    perf_name: str,
    inne_html: str,
    kontekst_html: str,
) -> list[str]:
    errors: list[str] = []
    pages = (("src/inne.html", inne_html), ("src/kontekst.html", kontekst_html))
    for fname, html in pages:
        for phrase, reason in STALE_BOUNDS_PHRASES:
            if phrase in html:
                errors.append(f"{perf_name}/{fname}: {reason} (run refresh-limits)")
        if not _contains_num(text=html, val=bounds.max_chars):
            errors.append(
                f"{perf_name}/{fname}: missing BUDGET-04 maxChars `{bounds.max_chars}` "
                "from packages/contract/src/bounds.ts (run refresh-limits)"
            )
        if not _contains_num(text=html, val=bounds.max_utf8_bytes):
            errors.append(
                f"{perf_name}/{fname}: missing BUDGET-04 maxUtf8Bytes `{bounds.max_utf8_bytes}` "
                "from packages/contract/src/bounds.ts (run refresh-limits)"
            )
    return errors


def _collect_perf_04_numeric_caps(repo_root: Path) -> tuple[list[tuple[str, int]], list[str]]:
    perf_dir = repo_root / "perf"
    if not perf_dir.is_dir():
        return [], []
    caps: list[tuple[str, int]] = []
    errors: list[str] = []
    for json_path in sorted(perf_dir.glob("*.json")):
        try:
            data = load_json_object(json_path)
        except (json.JSONDecodeError, TypeError, ValueError, OSError) as exc:
            errors.append(f"{json_path.relative_to(repo_root).as_posix()}: invalid JSON: {exc}")
            continue
        for key, value in sorted(data.items()):
            if (
                key.endswith("_bytes")
                and isinstance(value, int)
                and not isinstance(value, bool)
                and value > 0
            ):
                caps.append((f"{json_path.name}:{key}", value))
    return caps, errors


def _check_plugin_site_ids_in_section(
    repo_root: Path,
    perf_name: str,
    section_7: str,
) -> list[str]:
    manifests = _list_plugin_manifests(repo_root=repo_root)
    if not manifests:
        print(
            "[parity] INFO: pre-045 state (no plugins/*/plugin.json yet); "
            "verified BUDGET-04 extraction bounds and PERF-04 section 7 parity"
        )
        return []
    errors: list[str] = []
    for manifest_path in manifests:
        try:
            manifest = load_json_object(manifest_path)
        except (json.JSONDecodeError, TypeError, ValueError, OSError) as exc:
            rel = manifest_path.relative_to(repo_root).as_posix()
            errors.append(f"{rel}: invalid JSON: {exc}")
            continue
        site_id = manifest.get("siteId")
        if isinstance(site_id, str) and site_id.strip():
            sid = site_id.strip()
            sid_token_re = re.compile(rf"(?<![A-Za-z0-9_-]){re.escape(sid)}(?![A-Za-z0-9_-])")
            if f"<code>{sid}</code>" not in section_7 and sid_token_re.search(section_7) is None:
                errors.append(
                    f"{perf_name}/src/inne.html#skrypty: missing bundled plugin `{sid}` "
                    "from plugins/*/plugin.json (run refresh-limits)"
                )
    return errors


def _check_perf_04_section_parity(repo_root: Path, perf_name: str, inne_html: str) -> list[str]:
    match = INNE_SECTION_7_RE.search(inne_html)
    if match is None:
        return [
            (
                f"{perf_name}/src/inne.html: missing section 7 (`#skrypty`) for PERF-04 parity "
                "(run refresh-limits)"
            )
        ]
    section_7 = match.group(0)
    errors: list[str] = []
    if "PERF-04" not in section_7:
        errors.append(
            f"{perf_name}/src/inne.html#skrypty: missing `PERF-04` reference (run refresh-limits)"
        )
    if "github.com/bajor/unpolar-sites" not in section_7:
        errors.append(
            f"{perf_name}/src/inne.html#skrypty: missing `github.com/bajor/unpolar-sites` "
            "reference (run refresh-limits)"
        )
    errors.extend(
        _check_plugin_site_ids_in_section(
            repo_root=repo_root, perf_name=perf_name, section_7=section_7
        )
    )
    caps, cap_errors = _collect_perf_04_numeric_caps(repo_root=repo_root)
    errors.extend(cap_errors)
    if caps and "Liczb jeszcze nie ma" in section_7:
        errors.append(
            f"{perf_name}/src/inne.html#skrypty: still states `Liczb jeszcze nie ma` despite "
            "numeric PERF-04 byte cap(s) in `perf/` (run refresh-limits)"
        )
    for label, cap_val in caps:
        if not _contains_num(text=section_7, val=cap_val):
            errors.append(
                f"{perf_name}/src/inne.html#skrypty: missing PERF-04 cap `{cap_val}` "
                f"from `{label}` (run refresh-limits)"
            )
    return errors


def check_parity(
    repo_root: Path,
    perf_root: Path,
    feature_branch: bool = False,
    branch_name: str = "main",
) -> list[str]:
    if feature_branch:
        print(
            f"[parity] INFO: feature branch '{branch_name}' — "
            "deferring unmerged-branch parity check until post-merge on main"
        )
        return []
    errors = _check_no_sites_report_chain(perf_root=perf_root)
    inne_path = perf_root / "src" / "inne.html"
    kontekst_path = perf_root / "src" / "kontekst.html"
    missing = [p for p in (inne_path, kontekst_path) if not p.is_file()]
    if missing:
        return [
            *errors,
            *(
                f"missing `{p}` (run doctor first or verify UNPOLAR_PERFORMANCE_REPO)"
                for p in missing
            ),
        ]
    bounds, bounds_errors = _parse_extraction_bounds(repo_root=repo_root)
    errors.extend(bounds_errors)
    inne_html = inne_path.read_text(encoding="utf-8")
    kontekst_html = kontekst_path.read_text(encoding="utf-8")
    if bounds is not None:
        errors.extend(
            _check_budget_04_parity(
                bounds=bounds,
                perf_name=perf_root.name,
                inne_html=inne_html,
                kontekst_html=kontekst_html,
            )
        )
    errors.extend(
        _check_perf_04_section_parity(
            repo_root=repo_root, perf_name=perf_root.name, inne_html=inne_html
        )
    )
    return errors


def _check_perf_ahead(perf_root: Path, feature_branch: bool) -> list[str]:
    ahead = run_cmd(cmd=["git", "rev-list", "--count", "origin/main..HEAD"], cwd=perf_root)
    if ahead.returncode != 0:
        ahead = run_cmd(cmd=["git", "rev-list", "--count", "@{u}..HEAD"], cwd=perf_root)
    if ahead.returncode != 0:
        print(
            f"[site] WARN: `{perf_root}` has no `origin/main` or upstream tracking ref; "
            "skipping unpushed commit check"
        )
        return []
    try:
        count = int(ahead.stdout.strip())
    except ValueError:
        return []
    if count <= 0:
        return []
    msg = f"`{perf_root}` has {count} unpushed commit(s) ahead of upstream"
    if feature_branch:
        print(f"[site] INFO: {msg}")
        return []
    return [msg]


def _check_perf_dirty(perf_root: Path, feature_branch: bool) -> list[str]:
    st = run_cmd(cmd=["git", "status", "--porcelain"], cwd=perf_root)
    if st.returncode != 0:
        return [f"`git status` in `{perf_root}` failed: {st.stderr.strip()}"]
    if not st.stdout.strip():
        return []
    dirty = ", ".join(line.strip() for line in st.stdout.splitlines()[:8])
    msg = f"`{perf_root}` working tree is dirty: {dirty}"
    if feature_branch:
        print(f"[site] WARN: {msg}")
        return []
    return [msg]


def check_site(perf_root: Path, feature_branch: bool = False) -> list[str]:
    if not perf_root.exists():
        return [f"missing `{perf_root}` (run doctor first)"]
    errors: list[str] = []
    mk = run_cmd(cmd=["make", "check"], cwd=perf_root)
    if mk.returncode != 0:
        msg = (mk.stdout + "\n" + mk.stderr).strip()
        errors.append(f"`make check` in `{perf_root}` failed (exit {mk.returncode}): {msg}")
    errors.extend(_check_perf_dirty(perf_root=perf_root, feature_branch=feature_branch))
    errors.extend(_check_perf_ahead(perf_root=perf_root, feature_branch=feature_branch))
    return errors


def _format_evidence_markdown(payload: dict[str, Any], results: dict[str, list[str]]) -> str:
    lines = [
        "# verify-performance-sync evidence (unpolar-sites)",
        "",
        f"- Sites HEAD: `{payload['repo_head']}`",
        f"- Performance HEAD: `{payload['perf_head']}`",
        f"- Generated UTC: `{payload['generated_at_utc']}`",
        f"- Total errors: `{payload['total_errors']}`",
        "",
    ]
    for name, errs in results.items():
        lines.append(f"- `{name}`: **{'OK' if not errs else 'FAIL'}** ({len(errs)} errors)")
        lines.extend(f"  - {err}" for err in errs)
    return "\n".join(lines) + "\n"


def write_evidence(
    evidence_dir: Path,
    repo_root: Path,
    perf_root: Path,
    results: dict[str, list[str]],
) -> None:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    head = run_cmd(cmd=["git", "rev-parse", "--short", "HEAD"], cwd=repo_root).stdout.strip()
    perf_head = (
        run_cmd(cmd=["git", "rev-parse", "--short", "HEAD"], cwd=perf_root).stdout.strip()
        if perf_root.exists()
        else "missing"
    )
    utc_tz = getattr(dt, "UTC", dt.timezone(dt.timedelta(0)))
    payload: dict[str, Any] = {
        "generated_at_utc": dt.datetime.now(utc_tz).isoformat(),
        "repo_root": str(repo_root),
        "repo_head": head,
        "perf_root": str(perf_root),
        "perf_head": perf_head,
        "total_errors": sum(len(v) for v in results.values()),
        "checks": {
            k: {"status": "OK" if not v else "FAIL", "error_count": len(v), "errors": v}
            for k, v in results.items()
        },
    }
    (evidence_dir / "report.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    (evidence_dir / "summary.md").write_text(
        _format_evidence_markdown(payload=payload, results=results), encoding="utf-8"
    )


def resolve_default_perf_root(repo_root: Path) -> Path:
    sibling = (repo_root.parent / "unpolar-performance").resolve()
    if sibling.exists():
        return sibling
    common_proc = run_cmd(cmd=["git", "rev-parse", "--git-common-dir"], cwd=repo_root)
    if common_proc.returncode == 0 and common_proc.stdout.strip():
        common_dir = Path(common_proc.stdout.strip())
        resolved_common = (
            common_dir.resolve() if common_dir.is_absolute() else (repo_root / common_dir).resolve()
        )
        worktree_sibling = (resolved_common.parent.parent / "unpolar-performance").resolve()
        if worktree_sibling.exists():
            return worktree_sibling
    return sibling


def _resolve_perf_root(repo_root: Path, perf_root_arg: Path | None) -> Path:
    if perf_root_arg is not None:
        return perf_root_arg.resolve()
    env_override = os.environ.get("UNPOLAR_PERFORMANCE_REPO")
    if env_override:
        return Path(env_override).expanduser().resolve()
    return resolve_default_perf_root(repo_root=repo_root)


def _run_suite(
    suite: str,
    repo_root: Path,
    perf_root: Path,
    feature_branch: bool,
    branch_name: str,
) -> list[str]:
    if suite == "doctor":
        return check_doctor(repo_root=repo_root, perf_root=perf_root)
    if suite == "detect":
        sync_state = detect_watched_changes(repo_root=repo_root, perf_root=perf_root)
        return check_detect(
            perf_root, sync_state, feature_branch=feature_branch, branch_name=branch_name
        )
    if suite == "links":
        return check_links(
            repo_root, perf_root, feature_branch=feature_branch, branch_name=branch_name
        )
    if suite == "parity":
        return check_parity(
            repo_root, perf_root, feature_branch=feature_branch, branch_name=branch_name
        )
    return check_site(perf_root=perf_root, feature_branch=feature_branch)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=("doctor", "detect", "links", "parity", "site", "all"),
        help="Verification check to run",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[4],
        help="Path to github.com/bajor/unpolar-sites checkout",
    )
    parser.add_argument(
        "--perf-root",
        type=Path,
        default=None,
        help="Path to unpolar-performance checkout (default: ../unpolar-performance or UNPOLAR_PERFORMANCE_REPO)",
    )
    parser.add_argument(
        "--evidence-dir",
        type=Path,
        default=None,
        help="Directory to write report.json and summary.md evidence",
    )
    parser.add_argument(
        "--branch-safe",
        action="store_true",
        help="Defer watched-path detect, links, and parity on non-main branches while running strictly on main",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    repo_root = args.repo_root.resolve()
    perf_root = _resolve_perf_root(repo_root=repo_root, perf_root_arg=args.perf_root)
    branch_name = current_branch_name(repo_root=repo_root)
    feature_branch = args.branch_safe and branch_name != "main"
    suites = (
        ("doctor", "detect", "links", "parity", "site")
        if args.command == "all"
        else (args.command,)
    )
    results: dict[str, list[str]] = {}
    for suite in suites:
        errs = _run_suite(
            suite, repo_root, perf_root, feature_branch=feature_branch, branch_name=branch_name
        )
        results[suite] = errs
        print(f"[{suite}] {'OK' if not errs else 'FAIL'} (errors={len(errs)})")
        for err in errs:
            print(f"  ERROR: {err}")
    if args.evidence_dir is not None:
        write_evidence(args.evidence_dir.resolve(), repo_root, perf_root, results)
    total = sum(len(v) for v in results.values())
    print(f"Overall: {'PASS' if total == 0 else 'FAIL'} (total_errors={total})")
    return 0 if total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
