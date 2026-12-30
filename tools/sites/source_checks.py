"""Source quality gates: LINT-01 suppression bans, SIZE-01 line cap, PURE-01/DEP-01 purity, R1 scope."""

from __future__ import annotations

import re
from pathlib import Path

from .git_utils import list_target_files

MAX_SOURCE_LINES = 1000
SOURCE_EXTENSIONS = frozenset({".ts", ".tsx", ".js", ".mjs", ".cjs", ".py", ".sh"})
SKIP_DIRS = frozenset({"node_modules", "dist", "build", "coverage", ".git", ".agents", "LICENSES"})
SKIP_FILES = frozenset({"pnpm-lock.yaml", "skills.lock.json", "LICENSE", "NOTICE"})

TS_TOKEN_RE = re.compile(
    r"""
    (?P<line_comment>//[^\n]*)
    | (?P<block_comment>/\*[\s\S]*?\*/)
    | (?P<double_str>"(?:\\[\s\S]|[^"\\\n])*")
    | (?P<single_str>'(?:\\[\s\S]|[^'\\\n])*')
    | (?P<template_str>`(?:\\[\s\S]|[^`\\])*`)
    """,
    re.VERBOSE,
)
TS_FORBIDDEN_DIRECTIVE_RE = re.compile(
    r"(?:\beslint-disable(?:-next-line|-line)?\b|@ts-(?:ignore|expect-error|nocheck)\b)"
)
PY_SUPPRESSION_RE = re.compile(
    r"#[^\n]*(?:\bnoqa\b|type:\s*ignore\b|pylint:\s*disable\b|pyright:\s*ignore\b)"
)

IMPORT_FROM_RE = re.compile(
    r"""(?:^|[;\n])\s*(?:import|export)\s+(?:type\s+)?(?:(?:\*\s+as\s+[A-Za-z_$][\w$]*|\*|\{[^;{}]*\}|[A-Za-z_$][\w$]*(?:\s*,\s*(?:\{[^;{}]*\}|\*\s+as\s+[A-Za-z_$][\w$]*))?)\s+from\s+)?["']([^"']+)["']"""
)
REQUIRE_CALL_RE = re.compile(r"""\brequire\s*\(\s*["']([^"']+)["']\s*\)""")
DYNAMIC_IMPORT_RE = re.compile(r"\bimport\s*\(")

FORBIDDEN_RUNTIME_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("browser.*", re.compile(r"\bbrowser\.[A-Za-z_]\w*")),
    ("chrome.*", re.compile(r"\bchrome\.[A-Za-z_]\w*")),
    ("localStorage", re.compile(r"\blocalStorage\b")),
    ("sessionStorage", re.compile(r"\bsessionStorage\b")),
    ("indexedDB", re.compile(r"\bindexedDB\b")),
    ("document.cookie", re.compile(r"\bdocument\.cookie\b")),
    ("fetch", re.compile(r"\bfetch\s*\(")),
    ("XMLHttpRequest", re.compile(r"\bXMLHttpRequest\b")),
    ("WebSocket", re.compile(r"\bWebSocket\b")),
    ("EventSource", re.compile(r"\bEventSource\b")),
    ("navigator.sendBeacon", re.compile(r"\bnavigator\.sendBeacon\b")),
    ("eval", re.compile(r"\beval\s*\(")),
    ("new Function", re.compile(r"\bnew\s+Function\b")),
    (
        "data: script URL",
        re.compile(r"""["'`]data:(?:text|application)/javascript""", re.IGNORECASE),
    ),
    ("Blob script URL", re.compile(r"\bURL\.createObjectURL\s*\(")),
)

FORBIDDEN_IMPORT_MODULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "webextension messaging/storage API",
        re.compile(r"^(?:browser|chrome)(?:/|\.)|^webextension-polyfill$"),
    ),
    (
        "Node.js built-in module",
        re.compile(
            r"^node:|^(?:fs|path|http|https|net|tls|dgram|child_process|os|worker_threads)$"
        ),
    ),
    (
        "UI presentation framework",
        re.compile(r"^(?:react|react-dom|vue|svelte|preact|solid-js)(?:/|$)"),
    ),
)

FORBIDDEN_R2_PATHS = ("plugins/youtube",)

FORBIDDEN_VALIDATOR_RUNTIME_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("document.*", re.compile(r"\bdocument\.[A-Za-z_]\w*")),
    ("window.*", re.compile(r"\bwindow\.[A-Za-z_]\w*")),
    ("DOMParser", re.compile(r"\bDOMParser\b")),
    ("Date", re.compile(r"\bDate\b")),
    ("performance", re.compile(r"\bperformance\b")),
    ("setTimeout", re.compile(r"\bsetTimeout\s*\(")),
    ("setInterval", re.compile(r"\bsetInterval\s*\(")),
    ("Math.random", re.compile(r"\bMath\.random\s*\(")),
)


def _iter_ts_comments(text: str) -> list[tuple[int, str]]:
    """Return (start_offset, comment_text) for real TS/JS comments while skipping string literals."""
    comments: list[tuple[int, str]] = []
    for match in TS_TOKEN_RE.finditer(text):
        if match.group("line_comment") is not None or match.group("block_comment") is not None:
            comments.append((match.start(), match.group(0)))
    return comments


def _strip_ts_comments(text: str) -> str:
    """Remove real TS/JS comments while preserving string literals (including https:// URLs)."""
    def _replace(match: re.Match[str]) -> str:
        if match.group("line_comment") is not None or match.group("block_comment") is not None:
            return "\n" * match.group(0).count("\n")
        return match.group(0)

    return TS_TOKEN_RE.sub(_replace, text)


def _scan_template_literal(text: str, start: int, out: list[str]) -> int:
    """Emit newlines for template literal text while preserving ${...} code expressions."""
    i = start + 1
    n = len(text)
    out.append(" ")
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "`":
            return i + 1
        if ch == "$" and i + 1 < n and text[i + 1] == "{":
            out.append(" ")
            i = _scan_ts_code(text, i + 2, out, stop_on_close_brace=True)
            out.append(" ")
            continue
        if ch == "\n":
            out.append("\n")
        i += 1
    return n


def _scan_ts_code(
    text: str,
    start: int,
    out: list[str],
    *,
    stop_on_close_brace: bool = False,
) -> int:
    i = start
    n = len(text)
    brace_depth = 0
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            end = text.find("\n", i + 2)
            if end == -1:
                return n
            out.append("\n")
            i = end + 1
            continue
        if ch == "/" and nxt == "*":
            end = text.find("*/", i + 2)
            if end == -1:
                return n
            out.append("\n" * text[i : end + 2].count("\n"))
            i = end + 2
            continue
        if ch in ('"', "'"):
            quote = ch
            out.append(" ")
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == quote:
                    i += 1
                    break
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            continue
        if ch == "`":
            i = _scan_template_literal(text, i, out)
            continue
        if stop_on_close_brace:
            if ch == "{":
                brace_depth += 1
            elif ch == "}":
                if brace_depth == 0:
                    return i + 1
                brace_depth -= 1
        out.append(ch)
        i += 1
    return n


def _strip_ts_comments_and_strings(text: str) -> str:
    """Remove comments and static string/template text while preserving ${...} code expressions."""
    out: list[str] = []
    _scan_ts_code(text, 0, out)
    return "".join(out)


def _should_skip(rel_parts: tuple[str, ...], name: str) -> bool:
    if name in SKIP_FILES:
        return True
    return any(part in SKIP_DIRS for part in rel_parts)


def check_r1_scope(root: Path) -> list[str]:
    """Reject deferred R2+ surfaces inside unpolar-sites during R1 (ADR-0055, ADR-0068)."""
    errors: list[str] = []
    for forbidden_rel in FORBIDDEN_R2_PATHS:
        target = root / forbidden_rel
        if target.exists():
            errors.append(
                f"R1-SCOPE: '{forbidden_rel}' is deferred to R2+ and forbidden in R1 (ADR-0055, ADR-0068)"
            )
    return errors


def check_lint_and_size(
    root: Path,
    *,
    staged: bool = False,
    base: str | None = None,
    files: list[Path] | None = None,
) -> list[str]:
    """Enforce LINT-01 suppression bans and SIZE-01 <= 1000-line source limit."""
    candidates = files if files is not None else list_target_files(root, staged=staged, base=base)
    errors: list[str] = []

    for path in candidates:
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(root) if path.is_relative_to(root) else path
        if files is None and _should_skip(rel.parts, path.name):
            continue
        if path.suffix not in SOURCE_EXTENSIONS:
            continue

        label = rel.as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        line_count = len(text.splitlines())
        if line_count > MAX_SOURCE_LINES:
            errors.append(
                f"SIZE-01: {label}: {line_count} lines exceeds the {MAX_SOURCE_LINES}-line limit"
            )

        if path.suffix in {".ts", ".tsx", ".js", ".mjs", ".cjs"}:
            for offset, comment in _iter_ts_comments(text):
                directive = TS_FORBIDDEN_DIRECTIVE_RE.search(comment)
                if directive is not None:
                    line_no = text.count("\n", 0, offset) + 1
                    errors.append(
                        f"LINT-01: {label}:{line_no}: inline suppression '{directive.group(0)}' is forbidden"
                    )
        elif path.suffix == ".py":
            for line_no, line in enumerate(text.splitlines(), start=1):
                if PY_SUPPRESSION_RE.search(line):
                    errors.append(
                        f"LINT-01: {label}:{line_no}: inline Python lint/type suppression is forbidden"
                    )

    if files is None:
        errors.extend(check_r1_scope(root))
    return errors


def _is_purity_target(rel: Path) -> bool:
    parts = rel.parts
    if len(parts) >= 3 and parts[0] == "packages" and parts[1] == "contract" and parts[2] == "src":
        return True
    return len(parts) >= 3 and parts[0] == "plugins" and parts[2] == "src"


def _is_site_document_rel(rel: Path) -> bool:
    parts = rel.parts
    return (
        len(parts) >= 4
        and parts[0] == "packages"
        and parts[1] == "contract"
        and parts[2] == "src"
        and parts[3] == "site-document"
    )


def _extract_import_specifiers(code_only: str) -> list[str]:
    specifiers = [match.group(1) for match in IMPORT_FROM_RE.finditer(code_only)]
    specifiers.extend(match.group(1) for match in REQUIRE_CALL_RE.finditer(code_only))
    return specifiers


def _check_relative_import(
    path: Path,
    specifier: str,
    *,
    label: str,
    is_contract: bool,
    plugin_root: Path | None,
) -> str | None:
    resolved_target = (path.parent / specifier).resolve()
    if is_contract:
        contract_src = (
            path.parent
            if path.parent.name == "src"
            else next((p for p in path.parents if p.name == "src"), path.parent)
        ).resolve()
        if not resolved_target.is_relative_to(contract_src):
            return f"DEP-01: {label}: relative import '{specifier}' escapes packages/contract/src"
        return None
    if plugin_root is not None and not resolved_target.is_relative_to(plugin_root.resolve()):
        return f"DEP-01: {label}: cross-plugin or out-of-package relative import '{specifier}' is forbidden"
    if "/plugins/" in specifier or specifier.startswith("../../"):
        return f"DEP-01: {label}: cross-plugin relative import '{specifier}' is forbidden"
    return None


def check_file_purity(
    path: Path,
    *,
    label: str,
    is_contract: bool = False,
    is_site_document: bool = False,
    plugin_root: Path | None = None,
) -> list[str]:
    """Inspect a single TypeScript/JavaScript source file for PURE-01 and DEP-01 violations."""
    text = path.read_text(encoding="utf-8", errors="replace")
    code_only = _strip_ts_comments(text)
    errors: list[str] = []

    if DYNAMIC_IMPORT_RE.search(code_only):
        errors.append(f"PURE-01: {label}: dynamic import() is forbidden")

    for specifier in _extract_import_specifiers(code_only):
        if specifier.startswith("."):
            rel_err = _check_relative_import(
                path,
                specifier,
                label=label,
                is_contract=is_contract or is_site_document,
                plugin_root=plugin_root,
            )
            if rel_err is not None:
                errors.append(rel_err)
            continue
        for reason, pattern in FORBIDDEN_IMPORT_MODULES:
            if pattern.search(specifier):
                errors.append(
                    f"PURE-01/DEP-01: {label}: forbidden import '{specifier}' ({reason})"
                )
                break
        else:
            if is_contract or is_site_document:
                pkg_label = "@unpolar/site-document" if is_site_document else "@unpolar/sites-contract"
                errors.append(
                    f"DEP-01: {label}: {pkg_label} must have zero external imports (found '{specifier}')"
                )
            elif specifier != "@unpolar/sites-contract":
                errors.append(
                    f"DEP-01: {label}: site plugin may import only '@unpolar/sites-contract' (found '{specifier}')"
                )

    for api_name, pattern in FORBIDDEN_RUNTIME_PATTERNS:
        if pattern.search(code_only):
            errors.append(
                f"PURE-01: {label}: forbidden runtime capability '{api_name}' in site contract/plugin"
            )

    if is_site_document:
        identifiers_only = _strip_ts_comments_and_strings(text)
        for api_name, pattern in FORBIDDEN_VALIDATOR_RUNTIME_PATTERNS:
            if pattern.search(identifiers_only):
                errors.append(
                    f"PURE-01: {label}: forbidden DOM/clock/random API '{api_name}' in site-document validator"
                )

    return errors


def _resolve_plugin_root(root: Path, rel: Path) -> Path | None:
    if len(rel.parts) >= 2 and rel.parts[0] == "plugins":
        return root / "plugins" / rel.parts[1]
    return None


def check_purity(
    root: Path,
    *,
    staged: bool = False,
    base: str | None = None,
    files: list[Path] | None = None,
) -> list[str]:
    """Enforce PURE-01 and DEP-01 across packages/contract/src and plugins/*/src."""
    if files is not None:
        resolved_root = root.resolve()
        errors: list[str] = []
        for path in files:
            if not path.is_file():
                errors.append(f"PURE-01: {path.as_posix()}: file does not exist")
                continue
            resolved_path = path.resolve()
            rel = (
                resolved_path.relative_to(resolved_root)
                if resolved_path.is_relative_to(resolved_root)
                else path
            )
            is_contract = (
                len(rel.parts) >= 2 and rel.parts[0] == "packages" and rel.parts[1] == "contract"
            )
            is_site_document = _is_site_document_rel(rel)
            plugin_root = (
                _resolve_plugin_root(resolved_root, rel)
                if resolved_path.is_relative_to(resolved_root)
                else None
            )
            errors.extend(
                check_file_purity(
                    resolved_path,
                    label=rel.as_posix(),
                    is_contract=is_contract,
                    is_site_document=is_site_document,
                    plugin_root=plugin_root,
                )
            )
        return errors

    candidates = list_target_files(root, staged=staged, base=base)
    errors: list[str] = []
    for path in candidates:
        if not path.is_file() or path.suffix not in {".ts", ".tsx", ".js", ".mjs", ".cjs"}:
            continue
        rel = path.relative_to(root)
        if not _is_purity_target(rel):
            continue
        is_contract = rel.parts[0] == "packages" and rel.parts[1] == "contract"
        is_site_document = _is_site_document_rel(rel)
        plugin_root = _resolve_plugin_root(root, rel)
        errors.extend(
            check_file_purity(
                path,
                label=rel.as_posix(),
                is_contract=is_contract,
                is_site_document=is_site_document,
                plugin_root=plugin_root,
            )
        )
    return errors
