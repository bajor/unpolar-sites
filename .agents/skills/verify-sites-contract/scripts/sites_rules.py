"""Shared rule patterns, git helpers, and canonical tools/sites loaders for verify-sites-contract."""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import tokenize
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCRUBBED_GIT_ENV_VARS: tuple[str, ...] = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
)

SKIP_DIRS = frozenset(
    {"node_modules", "dist", "build", "coverage", ".git", ".entire", ".ruff_cache", "LICENSES"}
)
TS_EXTENSIONS = frozenset({".ts", ".tsx", ".js", ".mjs", ".cjs"})
MAJOR_VERSION_RE = re.compile(r"^[1-9][0-9]*$")
CONTRACT_VERSION_TS_RE = re.compile(r"export\s+const\s+CONTRACT_VERSION\s*=\s*([1-9][0-9]*)\b")
MAX_CHARS_RE = re.compile(r"\bmaxChars\s*:\s*([0-9]+)\b")
MAX_BYTES_RE = re.compile(r"\bmaxUtf8Bytes\s*:\s*([0-9]+)\b")

FORBIDDEN_R2_PATHS: tuple[str, ...] = ("plugins/youtube",)
FORBIDDEN_R2_NAME_RE = re.compile(r"youtube", re.IGNORECASE)
FORBIDDEN_R2_SYMBOLS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("CollectionChoice", re.compile(r"\bCollectionChoice\b")),
    ("FeedbackEvent", re.compile(r"\bFeedbackEvent\b")),
    ("CapturedContent", re.compile(r"\bCapturedContent\b")),
    ("MinusControl", re.compile(r"\b(?:MinusControl|recordMinus|markMinus|submitFeedback)\b")),
    ("optional_host_permissions", re.compile(r"\boptional_host_permissions\b")),
)

EXTRA_DYNAMIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("new Blob", re.compile(r"\bnew\s+Blob\s*\(")),
    (
        "data: ecmascript URL",
        re.compile(r"""["'`]data:(?:text|application)/ecmascript""", re.IGNORECASE),
    ),
)

FORBIDDEN_READ_TOKEN_RE = re.compile(
    r"\b(author|handle|username|avatar|profile|timestamp|engagement|likes|retweets|followers)\b",
    re.IGNORECASE,
)
EMPTY_TEXT_KIND_RE = re.compile(r"""\bkind\s*:\s*["']EmptyText["']""")
DEGRADED_KIND_RE = re.compile(r"""\bkind\s*:\s*["']Degraded["']""")

FORBIDDEN_FIXTURE_BINARY_EXTS = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".avif", ".mp4", ".mov"}
)
FIXTURE_LEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("machine-local path", re.compile(r"(?:/Users/[A-Za-z0-9._-]+/|/home/[A-Za-z0-9._-]+/|C:\\Users\\)")),
    ("auth bearer token", re.compile(r"\bBearer\s+[A-Za-z0-9._-]{16,}")),
    ("session cookie", re.compile(r"\b(?:auth_token|ct0|sessionid|csrftoken)=[A-Za-z0-9._-]{8,}")),
)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
SYNTHETIC_EMAIL_DOMAINS = frozenset({"example.com", "example.org", "example.net"})
SYNTHETIC_EMAIL_SUFFIXES = (".invalid", ".example")

CONSUMER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "github.com/bajor/unpolar",
        re.compile(r"github\.com[/:]bajor/unpolar(?![-a-z0-9])", re.IGNORECASE),
    ),
    ("github.com/bajor/unpolar-inference", re.compile(r"unpolar-inference", re.IGNORECASE)),
    ("github.com/bajor/unpolar-training", re.compile(r"unpolar-training", re.IGNORECASE)),
    ("unpolar-premium", re.compile(r"unpolar-premium", re.IGNORECASE)),
    ("et/unpolar/", re.compile(r"et/unpolar/", re.IGNORECASE)),
    ("sibling consumer path", re.compile(r"\.\./unpolar(?:-(?:inference|training|premium))?(?:/|[\"']|$)")),
    ("DecisionKit", re.compile(r"\bDecisionKit\b")),
)

PY_COMMENT_SUPPRESSION_RE = re.compile(
    r"(?:\bnoqa\b|type:\s*ignore\b|pylint:\s*disable\b|pyright:\s*ignore\b)"
)
SH_NO_VERIFY_RE = re.compile(r"(?:--no-verify\b|\bgit\s+commit\s+[^\n]*\s-n\b)")

ISOLATION_ROOT_FILES: tuple[str, ...] = (
    "package.json",
    "pnpm-lock.yaml",
    "pnpm-workspace.yaml",
    "skills.lock.json",
    "licenses.yaml",
    "Makefile",
    "tsconfig.json",
    "tsconfig.base.json",
    "eslint.config.mjs",
    "eslint.config.js",
    "vitest.config.ts",
    "vitest.config.mjs",
)
ISOLATION_GLOBS: tuple[str, ...] = (
    "packages/*/package.json",
    "packages/*/tsconfig*.json",
    "packages/*/schema/**/*",
    "packages/*/src/**/*",
    "documents/**/*",
    "plugins/*/package.json",
    "plugins/*/tsconfig*.json",
    "plugins/*/plugin.json",
    "plugins/*/src/**/*",
    "plugins/*/*.ts",
    "plugins/*/*.tsx",
    "plugins/*/*.js",
    "plugins/*/*.mjs",
    "plugins/*/*.cjs",
    ".github/workflows/*.yml",
    ".github/workflows/*.yaml",
)

X_REQUIRED_HOSTS = frozenset({"x.com", "mobile.x.com", "www.x.com", "twitter.com"})


@dataclass
class CheckResult:
    """Outcome of one verification suite."""

    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def sanitized_env() -> dict[str, str]:
    """Return environment stripped of inherited git hook overrides."""
    env = dict(os.environ)
    for var in SCRUBBED_GIT_ENV_VARS:
        env.pop(var, None)
    return env


def run_cmd(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run a subprocess command cleanly with sanitized git env."""
    return subprocess.run(
        args,
        cwd=str(cwd),
        env=sanitized_env(),
        capture_output=True,
        text=True,
        check=False,
    )


def run_cmd_bytes(args: list[str], cwd: Path) -> subprocess.CompletedProcess[bytes]:
    """Run a subprocess command returning raw stdout/stderr bytes."""
    return subprocess.run(
        args,
        cwd=str(cwd),
        env=sanitized_env(),
        capture_output=True,
        check=False,
    )


def is_git_worktree(repo_root: Path) -> bool:
    """Return True if repo_root is inside a git working tree."""
    proc = run_cmd(["git", "rev-parse", "--is-inside-work-tree"], repo_root)
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def read_git_blob_text(repo_root: Path, ref: str, rel_path: str) -> str | None:
    """Read a UTF-8 blob from git at ref:rel_path, or return None if absent."""
    proc = run_cmd_bytes(["git", "show", f"{ref}:{rel_path}"], repo_root)
    if proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8", errors="replace")


def head_blob_exists(repo_root: Path, rel_path: str) -> bool:
    """Return True if HEAD contains a blob at rel_path."""
    return run_cmd(["git", "cat-file", "-e", f"HEAD:{rel_path}"], repo_root).returncode == 0


def dirty_head_paths(repo_root: Path) -> set[str]:
    """Return paths differing between HEAD and index/working tree without rename folding."""
    dirty: set[str] = set()
    for args in (
        ["git", "diff", "--name-only", "--no-renames", "-z", "HEAD"],
        ["git", "diff", "--cached", "--name-only", "--no-renames", "-z", "HEAD"],
    ):
        proc = run_cmd_bytes(args, repo_root)
        if proc.returncode == 0:
            dirty.update(item.decode("utf-8", "replace") for item in proc.stdout.split(b"\x00") if item)
    return dirty


def resolve_base_ref(repo_root: Path, explicit_base: str | None) -> tuple[str | None, str | None]:
    """Resolve comparison base ref (explicit, origin/main, main, or HEAD)."""
    if explicit_base:
        if run_cmd(["git", "rev-parse", "--verify", f"{explicit_base}^{{commit}}"], repo_root).returncode != 0:
            return None, f"REL-02: base ref '{explicit_base}' could not be resolved"
        return explicit_base, None
    if run_cmd(["git", "rev-parse", "--verify", "origin/main^{commit}"], repo_root).returncode == 0:
        return "origin/main", None
    if run_cmd(["git", "remote", "get-url", "origin"], repo_root).returncode == 0:
        return None, "REL-02: 'origin/main' not found locally; run 'git fetch origin'"
    branch = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], repo_root).stdout.strip()
    if branch != "main" and run_cmd(["git", "rev-parse", "--verify", "main^{commit}"], repo_root).returncode == 0:
        return "main", None
    if run_cmd(["git", "rev-parse", "--verify", "HEAD^{commit}"], repo_root).returncode == 0:
        return "HEAD", None
    return None, "REL-02: repository has no commits to compare against"


def list_repo_files(repo_root: Path) -> list[Path]:
    """List tracked and untracked non-ignored files in repo_root."""
    proc = run_cmd_bytes(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], repo_root)
    if proc.returncode == 0:
        paths = [
            repo_root / item.decode("utf-8", "replace")
            for item in proc.stdout.split(b"\x00")
            if item
        ]
        return sorted(p for p in paths if p.is_file() and not p.is_symlink())
    return sorted(
        p
        for p in repo_root.rglob("*")
        if p.is_file() and not p.is_symlink() and not any(part in SKIP_DIRS for part in p.relative_to(repo_root).parts)
    )


def load_tools_sites_modules() -> tuple[Any, Any, Any]:
    """Load canonical plugin_schema, source_checks, and policy_and_ci from tools/sites."""
    canonical_root = str(Path(__file__).resolve().parents[4])
    if canonical_root not in sys.path:
        sys.path.insert(0, canonical_root)
    from tools.sites import plugin_schema, policy_and_ci, source_checks

    return plugin_schema, source_checks, policy_and_ci


def is_contract_trigger_path(rel_path: str) -> bool:
    """Return True if a path under packages/contract/ requires a VERSION bump on diff."""
    if not rel_path.startswith("packages/contract/"):
        return False
    if rel_path == "packages/contract/VERSION" or rel_path.endswith(".md"):
        return False
    if rel_path.startswith(("packages/contract/tests/", "packages/contract/dist/")):
        return False
    return not rel_path.endswith((".test.ts", ".spec.ts", ".test.js", ".spec.js"))


def is_purity_source_path(rel: Path) -> bool:
    """Return True if rel is a TS/JS source file under packages/{contract,site-document-engine}/src or plugins/."""
    parts = rel.parts
    if rel.suffix not in TS_EXTENSIONS or any(part in SKIP_DIRS for part in parts):
        return False
    if (
        len(parts) >= 3
        and parts[0] == "packages"
        and parts[1] in {"contract", "site-document-engine"}
        and parts[2] == "src"
    ):
        return True
    if len(parts) >= 2 and parts[0] == "plugins":
        return not any(part in {"tests", "fixtures"} for part in parts[2:])
    return False


def is_fixture_path(rel: Path) -> bool:
    """Return True if rel lies under a fixtures/ or conformance/ directory."""
    parts = rel.parts
    if any(part in SKIP_DIRS for part in parts):
        return False
    return (
        ("fixtures" in parts and parts[0] in {"plugins", "packages", "documents", "fixtures"})
        or ("conformance" in parts and parts[0] == "packages")
    )


def is_isolation_path(rel_str: str) -> bool:
    """Return True if a POSIX relative path belongs to the ADR-0038 isolation scan scope."""
    rel = Path(rel_str)
    parts = rel.parts
    if not parts or any(part in SKIP_DIRS for part in parts):
        return False
    if len(parts) == 1 and parts[0] in ISOLATION_ROOT_FILES:
        return True
    if parts[0] == "documents":
        return True
    if len(parts) == 3 and parts[0] == ".github" and parts[1] == "workflows" and rel.suffix in {".yml", ".yaml"}:
        return True
    if len(parts) >= 3 and parts[0] == "packages":
        if len(parts) == 3 and (parts[2] == "package.json" or (parts[2].startswith("tsconfig") and rel.suffix == ".json")):
            return True
        return parts[2] in {"src", "schema"}
    if len(parts) >= 3 and parts[0] == "plugins":
        if len(parts) == 3:
            return (
                parts[2] in {"package.json", "plugin.json"}
                or (parts[2].startswith("tsconfig") and rel.suffix == ".json")
                or rel.suffix in TS_EXTENSIONS
            )
        return parts[2] == "src"
    return False


def collect_isolation_paths(repo_root: Path) -> list[Path]:
    """Collect source, manifest, schema, workflow, and build config files for ADR-0038 checks."""
    found: set[Path] = set()
    for rel in ISOLATION_ROOT_FILES:
        candidate = repo_root / rel
        if candidate.is_file() and not candidate.is_symlink():
            found.add(candidate)
    for pattern in ISOLATION_GLOBS:
        for candidate in repo_root.glob(pattern):
            if candidate.is_file() and not candidate.is_symlink():
                rel = candidate.relative_to(repo_root)
                if not any(part in SKIP_DIRS for part in rel.parts):
                    found.add(candidate)
    return sorted(found)


def iter_py_comments(text: str) -> tuple[list[tuple[int, str]], str | None]:
    """Extract real Python comment tokens using stdlib tokenize (ignores string literals)."""
    comments: list[tuple[int, str]] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT:
                comments.append((tok.start[0], tok.string))
    except (tokenize.TokenError, IndentationError) as exc:
        return comments, f"failed to tokenize Python source ({exc})"
    return comments, None


def is_synthetic_email_domain(domain: str) -> bool:
    """Return True if an email domain is reserved for synthetic fixtures (RFC 2606)."""
    lowered = domain.lower().rstrip(".")
    return lowered in SYNTHETIC_EMAIL_DOMAINS or lowered.endswith(SYNTHETIC_EMAIL_SUFFIXES)


def parse_agents_hard_guardrails(agents_md: Path) -> list[str]:
    """Parse bold bullet titles from `## Hard R1 Guardrails (NEVER VIOLATE)` in AGENTS.md."""
    if not agents_md.is_file():
        return []
    titles: list[str] = []
    in_section = False
    for raw in agents_md.read_text(encoding="utf-8", errors="replace").splitlines():
        if raw.startswith("## "):
            if in_section:
                break
            in_section = raw.strip() == "## Hard R1 Guardrails (NEVER VIOLATE)"
            continue
        if in_section:
            match = re.match(r"^- \*\*(.+?):\*\*", raw.strip())
            if match:
                titles.append(match.group(1))
    return titles
