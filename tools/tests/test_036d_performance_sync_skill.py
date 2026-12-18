"""Native behavioral and architecture tests for 036d (B1-B2, A1, @task-036d)."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from tools.sites.git_utils import match_glob
from tools.sites.policy_and_ci import load_protected_paths

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL_REL_DIR = ".agents/skills/verify-performance-sync"
SKILL_MD_REL = f"{SKILL_REL_DIR}/SKILL.md"
SCRIPT_PATH = REPO_ROOT / SKILL_REL_DIR / "scripts/verify_performance_sync.py"

SCRUBBED_GIT_ENV_VARS: tuple[str, ...] = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
)

BOUNDS_TS_TEMPLATE = """\
export interface ExtractionBounds {{
  readonly maxChars: number;
  readonly maxUtf8Bytes: number;
}}

export const EXTRACTION_BOUNDS: ExtractionBounds = Object.freeze({{
  maxChars: {max_chars},
  maxUtf8Bytes: {max_utf8_bytes},
}});
"""


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    for var in (*SCRUBBED_GIT_ENV_VARS, "UNPOLAR_PERFORMANCE_REPO"):
        env.pop(var, None)
    return env


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=False,
    )


def _init_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    for args in (
        ("init", "-b", "main"),
        ("config", "user.name", "Fixture User"),
        ("config", "user.email", "fixture@unpolar.invalid"),
    ):
        proc = _git(path, *args)
        assert proc.returncode == 0, proc.stderr


def _commit_all(repo: Path, message: str) -> str:
    add = _git(repo, "add", "-A")
    assert add.returncode == 0, add.stderr
    commit = _git(repo, "commit", "-m", message)
    assert commit.returncode == 0, commit.stderr
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _create_sites_fixture(
    tmp_dir: Path,
    *,
    with_plugins: bool = False,
    max_chars: int = 1200,
    max_utf8_bytes: int = 2400,
) -> Path:
    """Create a minimal disposable github.com/bajor/unpolar-sites fixture repo."""
    repo = tmp_dir / "unpolar-sites-fixture"
    _init_git_repo(repo)
    (repo / "packages/contract/src").mkdir(parents=True, exist_ok=True)
    (repo / "packages/contract/VERSION").write_text("1\n", encoding="utf-8")
    (repo / "packages/contract/src/bounds.ts").write_text(
        BOUNDS_TS_TEMPLATE.format(max_chars=max_chars, max_utf8_bytes=max_utf8_bytes),
        encoding="utf-8",
    )
    (repo / "plugins").mkdir(parents=True, exist_ok=True)
    (repo / "plugins/README.md").write_text("# Plugins\n", encoding="utf-8")
    if with_plugins:
        for site_id, domain in (("x", "x.com"), ("instagram", "www.instagram.com")):
            plugin_dir = repo / "plugins" / site_id
            (plugin_dir / "src").mkdir(parents=True, exist_ok=True)
            (plugin_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema": 1,
                        "siteId": site_id,
                        "name": site_id.upper(),
                        "matches": [f"https://{domain}/*"],
                        "reads": ["post text"],
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            (plugin_dir / "src/index.ts").write_text("export const ok = true;\n", encoding="utf-8")
    _commit_all(repo, "chore: init sites fixture")
    return repo


def _create_perf_fixture(
    tmp_dir: Path,
    *,
    sites_commit: str | None = None,
    max_chars_text: str = "1200",
    max_bytes_text: str = "2400",
    section_7_body: str | None = None,
    extra_html: str = "",
    make_check_exit: int = 0,
    with_sites_report_dir: bool = False,
) -> Path:
    """Create a self-contained disposable github.com/bajor/unpolar-performance fixture."""
    perf = tmp_dir / "unpolar-performance"
    _init_git_repo(perf)
    for sub in ("data", "scripts", "src"):
        (perf / sub).mkdir()
    meta: dict[str, Any] = {
        "as_of": "2026-12-18",
        "source_commit": "deadbeef1234",
        "source_commits": ({"unpolar-sites": sites_commit} if sites_commit is not None else {}),
    }
    (perf / "data/meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    (perf / "scripts/build.py").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    (perf / "scripts/check_site.py").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    (perf / "Makefile").write_text(
        f"check:\n\t@exit {make_check_exit}\n",
        encoding="utf-8",
    )
    default_s7 = (
        '<h2 id="skrypty">7. Skrypty stron</h2>\n'
        "<p>PERF-04 ogranicza rozmiar skryptów dla wtyczek "
        "(<code>x</code> i <code>instagram</code>) w "
        "<code>github.com/bajor/unpolar-sites</code>. Liczb jeszcze nie ma.</p>\n"
    )
    inne_html = (
        '<h2 id="tekst">3. Bajty i znaki tekstu posta</h2>\n'
        f"<p><code>storage_char_limit: {max_chars_text}</code> i "
        f"<code>item_text_byte_cap: {max_bytes_text}</code> (BUDGET-04).</p>\n"
        f"{section_7_body if section_7_body is not None else default_s7}"
        '<h2 id="urzadzenia">8. Na jakich urządzeniach to działa</h2>\n'
        f"{extra_html}"
    )
    kontekst_html = (
        f"<p>Okno zablokowane na <code>storage_char_limit: {max_chars_text}</code> i "
        f"<code>item_text_byte_cap: {max_bytes_text}</code>.</p>\n"
    )
    (perf / "src/inne.html").write_text(inne_html, encoding="utf-8")
    (perf / "src/kontekst.html").write_text(kontekst_html, encoding="utf-8")
    if with_sites_report_dir:
        (perf / "reports/unpolar-sites").mkdir(parents=True, exist_ok=True)
        (perf / "reports/unpolar-sites/README.md").write_text("forbidden\n", encoding="utf-8")
    _commit_all(perf, "chore: init perf fixture")
    return perf


def _run_verifier(
    repo_root: Path,
    perf_root: Path,
    *args: str,
    env_overrides: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = _clean_env()
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT_PATH),
            *args,
            "--repo-root",
            str(repo_root),
            "--perf-root",
            str(perf_root),
        ],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


class Task036dPerformanceSyncSkillTests(unittest.TestCase):
    """@task-036d behavioral, architecture, and governance checks."""

    def test_skill_layout_protection_and_wiring(self) -> None:
        """Verify create-verification-skill structure, SKL-02/POL-01 protection, and hook/Makefile wiring."""
        skill_md = REPO_ROOT / SKILL_MD_REL
        self.assertTrue(skill_md.is_file())
        skill_text = skill_md.read_text(encoding="utf-8")
        self.assertTrue(skill_text.startswith("---\nname: verify-performance-sync\n"))
        for heading in ("## Launch", "## Doctor", "## Drive", "## Evidence", "## Cleanup", "## Helpers"):
            self.assertIn(heading, skill_text)

        self.assertTrue(SCRIPT_PATH.is_file())
        self.assertTrue(bool(SCRIPT_PATH.stat().st_mode & stat.S_IXUSR))

        features_dir = REPO_ROOT / SKILL_REL_DIR / "features"
        self.assertTrue((features_dir / "README.md").is_file())
        feature_files = sorted(p for p in features_dir.glob("*.md") if p.name != "README.md")
        self.assertEqual(len(feature_files), 3)
        for feat in feature_files:
            body = feat.read_text(encoding="utf-8")
            for h2 in ("## Sub-features", "## How to get to it (user POV)", "## Gotchas"):
                self.assertIn(h2, body, msg=f"{feat.name} missing {h2}")
            self.assertIn("## Driving it with `verify_performance_sync.py`", body)

        patterns, errors = load_protected_paths(REPO_ROOT)
        self.assertEqual(errors, [])
        self.assertTrue(any(match_glob(SKILL_MD_REL, pat) for pat in patterns))
        self.assertTrue(
            any(
                match_glob(f"{SKILL_REL_DIR}/scripts/verify_performance_sync.py", pat)
                for pat in patterns
            )
        )

        agents_md = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("verify_performance_sync.py all --branch-safe", agents_md)
        self.assertIn("verify_performance_sync.py all", agents_md)

        pre_push = (REPO_ROOT / ".githooks/pre-push").read_text(encoding="utf-8")
        self.assertIn("verify_performance_sync.py", pre_push)
        self.assertIn("--branch-safe", pre_push)

        makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("verify_performance_sync.py all", makefile)

    def test_b1_clean_synced_and_pre_045_not_yet_initialized_pass(self) -> None:
        """@task-036d B1: Clean synced state and pre-045 not-yet-initialized state both exit 0."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            sites_pre = _create_sites_fixture(tmp_dir / "pre", with_plugins=False)
            perf_pre = _create_perf_fixture(tmp_dir / "pre", sites_commit=None)
            evidence_dir = tmp_dir / "evidence"

            res_pre = _run_verifier(
                sites_pre, perf_pre, "all", "--evidence-dir", str(evidence_dir)
            )
            self.assertEqual(res_pre.returncode, 0, msg=res_pre.stdout + res_pre.stderr)
            self.assertIn("not-yet-initialized", res_pre.stdout)
            self.assertIn("Overall: PASS (total_errors=0)", res_pre.stdout)
            report = json.loads((evidence_dir / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["total_errors"], 0)
            self.assertTrue((evidence_dir / "summary.md").is_file())

            sites_synced = _create_sites_fixture(tmp_dir / "synced", with_plugins=True)
            head_sha = _git(sites_synced, "rev-parse", "HEAD").stdout.strip()
            perf_synced = _create_perf_fixture(tmp_dir / "synced", sites_commit=head_sha)
            res_synced = _run_verifier(sites_synced, perf_synced, "all")
            self.assertEqual(res_synced.returncode, 0, msg=res_synced.stdout + res_synced.stderr)
            self.assertIn("Overall: PASS (total_errors=0)", res_synced.stdout)

    def test_b2_unsynced_contract_and_bounds_edit_fails_strict_mode(self) -> None:
        """@task-036d B2: Editing packages/contract/ or extraction bounds fails strict mode naming drift and refresh-limits."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            sites = _create_sites_fixture(tmp_dir, with_plugins=True)
            synced_sha = _git(sites, "rev-parse", "HEAD").stdout.strip()
            perf = _create_perf_fixture(tmp_dir, sites_commit=synced_sha)

            # Seed uncommitted drift to a general packages/contract/ file (non-bounds filename)
            version_file = sites / "packages/contract/VERSION"
            version_file.write_text("2\n", encoding="utf-8")
            res_contract = _run_verifier(sites, perf, "detect")
            self.assertNotEqual(res_contract.returncode, 0)
            self.assertIn("[detect] FAIL", res_contract.stdout)
            self.assertIn("packages/contract/VERSION", res_contract.stdout)
            self.assertIn("refresh-limits", res_contract.stdout)
            _git(sites, "checkout", "--", "packages/contract/VERSION")

            # Seed uncommitted drift to packages/contract/src/bounds.ts (BUDGET-04 change)
            bounds_file = sites / "packages/contract/src/bounds.ts"
            bounds_file.write_text(
                BOUNDS_TS_TEMPLATE.format(max_chars=1500, max_utf8_bytes=3000),
                encoding="utf-8",
            )
            res = _run_verifier(sites, perf, "all")
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("[detect] FAIL", res.stdout)
            self.assertIn("packages/contract/src/bounds.ts", res.stdout)
            self.assertIn("refresh-limits", res.stdout)
            self.assertIn("[parity] FAIL", res.stdout)
            self.assertIn("1500", res.stdout)
            self.assertIn("Overall: FAIL", res.stdout)

            # Revert bounds.ts, seed plugin.json drift, verify detect catches plugin manifest
            _git(sites, "checkout", "--", "packages/contract/src/bounds.ts")
            manifest = sites / "plugins/x/plugin.json"
            data = json.loads(manifest.read_text(encoding="utf-8"))
            data["reads"].append("quoted post text")
            manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            res_manifest = _run_verifier(sites, perf, "detect")
            self.assertNotEqual(res_manifest.returncode, 0)
            self.assertIn("plugins/x/plugin.json", res_manifest.stdout)
            self.assertIn("refresh-limits", res_manifest.stdout)

            # Routine non-manifest plugin source edit does NOT trigger detect
            _git(sites, "checkout", "--", "plugins/x/plugin.json")
            (sites / "plugins/x/src/index.ts").write_text(
                "export const ok = true;\nexport const v = 2;\n", encoding="utf-8"
            )
            res_routine = _run_verifier(sites, perf, "detect")
            self.assertEqual(res_routine.returncode, 0, msg=res_routine.stdout + res_routine.stderr)

    def test_a1_stale_source_commits_fails_strict_and_passes_branch_safe(self) -> None:
        """@task-036d A1: Stale source_commits['unpolar-sites'] behind watched changes fails strict all until synced, passes --branch-safe on feature branch."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            sites = _create_sites_fixture(tmp_dir, with_plugins=True)
            base_sha = _git(sites, "rev-parse", "HEAD").stdout.strip()
            perf = _create_perf_fixture(tmp_dir, sites_commit=base_sha)

            # Create feature branch with a committed watched change under packages/contract/
            self.assertEqual(_git(sites, "checkout", "-b", "r1/test-contract-edit").returncode, 0)
            (sites / "packages/contract/README.md").write_text("# Updated contract\n", encoding="utf-8")
            new_sha = _commit_all(sites, "docs(contract): update contract readme")

            # Feature branch with --branch-safe passes
            res_branch_safe = _run_verifier(sites, perf, "all", "--branch-safe")
            self.assertEqual(
                res_branch_safe.returncode,
                0,
                msg=res_branch_safe.stdout + res_branch_safe.stderr,
            )
            self.assertIn("deferring detect gate", res_branch_safe.stdout)
            self.assertIn("Overall: PASS (total_errors=0)", res_branch_safe.stdout)

            # Merge to main (ff) — strict mode (including --branch-safe on main) MUST fail until synced
            self.assertEqual(_git(sites, "checkout", "main").returncode, 0)
            self.assertEqual(_git(sites, "merge", "--ff-only", "r1/test-contract-edit").returncode, 0)
            for extra_args in ((), ("--branch-safe",)):
                res_strict_stale = _run_verifier(sites, perf, "all", *extra_args)
                self.assertNotEqual(res_strict_stale.returncode, 0)
                self.assertIn("[detect] FAIL", res_strict_stale.stdout)
                self.assertIn("packages/contract/README.md", res_strict_stale.stdout)
                self.assertIn("Overall: FAIL", res_strict_stale.stdout)

            # Sync source_commits["unpolar-sites"] and commit in perf fixture -> strict mode passes
            meta_path = perf / "data/meta.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["source_commits"]["unpolar-sites"] = new_sha
            meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
            _commit_all(perf, "docs(limits): sync unpolar-sites")

            res_strict_synced = _run_verifier(sites, perf, "all")
            self.assertEqual(
                res_strict_synced.returncode,
                0,
                msg=res_strict_synced.stdout + res_strict_synced.stderr,
            )
            self.assertIn("Overall: PASS (total_errors=0)", res_strict_synced.stdout)

    def test_perf_04_parity_links_and_p01a_guardrail(self) -> None:
        """Verify PERF-04 section 7 parity, numeric cap checks, broken/legacy links, and P01a no-report-chain rule."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            sites = _create_sites_fixture(tmp_dir, with_plugins=True)
            head_sha = _git(sites, "rev-parse", "HEAD").stdout.strip()

            # Forbidden reports/unpolar-sites directory fails doctor and parity (P01a)
            perf_forbidden = _create_perf_fixture(
                tmp_dir / "forb", sites_commit=head_sha, with_sites_report_dir=True
            )
            res_forb = _run_verifier(sites, perf_forbidden, "doctor")
            self.assertNotEqual(res_forb.returncode, 0)
            self.assertIn("reports/unpolar-sites", res_forb.stdout)

            # Missing single-char siteId 'x' in section 7 must fail even when words containing 'x' appear
            perf_missing_x = _create_perf_fixture(
                tmp_dir / "missing_x",
                sites_commit=head_sha,
                section_7_body=(
                    '<h2 id="skrypty">7. Skrypty stron</h2>\n'
                    "<p>PERF-04 ogranicza max_bytes example dla wtyczki "
                    "<code>instagram</code> w <code>github.com/bajor/unpolar-sites</code>.</p>\n"
                ),
            )
            res_missing_x = _run_verifier(sites, perf_missing_x, "parity")
            self.assertNotEqual(res_missing_x.returncode, 0)
            self.assertIn("missing bundled plugin `x`", res_missing_x.stdout)

            # Broken unpolar-sites file link (including single-quoted href) and legacy forge link fail links
            legacy_url = "https://entire.com/" + "et/" + "unpolar/unpolar-sites"
            perf_links = _create_perf_fixture(
                tmp_dir / "links",
                sites_commit=head_sha,
                extra_html=(
                    "<a href='https://github.com/bajor/unpolar-sites/blob/main/packages/contract/VERSION'>ok</a>"
                    '<a href="https://github.com/bajor/unpolar-sites/blob/main/missing/file.ts">bad</a>'
                    f'<a href="{legacy_url}">legacy</a>'
                ),
            )
            res_links = _run_verifier(sites, perf_links, "links")
            self.assertNotEqual(res_links.returncode, 0)
            self.assertIn("missing/file.ts", res_links.stdout)
            self.assertNotIn("packages/contract/VERSION", res_links.stdout)
            self.assertIn("ADR-0070", res_links.stdout)

            # Numeric PERF-04 cap in perf/*.json fails when section 7 still says "Liczb jeszcze nie ma"
            (sites / "perf").mkdir(exist_ok=True)
            (sites / "perf/script-size-budgets.json").write_text(
                json.dumps({"plugin_max_bytes": 16384}) + "\n", encoding="utf-8"
            )
            new_sha = _commit_all(sites, "feat(perf): seed numeric PERF-04 cap")
            perf_stale_cap = _create_perf_fixture(tmp_dir / "cap", sites_commit=new_sha)
            res_cap = _run_verifier(sites, perf_stale_cap, "parity")
            self.assertNotEqual(res_cap.returncode, 0)
            self.assertIn("Liczb jeszcze nie ma", res_cap.stdout)
            self.assertIn("16384", res_cap.stdout)

    def test_worktree_discovery_and_git_env_scrubbing(self) -> None:
        """Verify sibling discovery from a git worktree and isolation from inherited GIT_* hook env vars."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            sites = _create_sites_fixture(tmp_dir, with_plugins=False)
            perf = _create_perf_fixture(tmp_dir, sites_commit=None)
            worktree_dir = tmp_dir / "isolated" / "wt-036d"
            worktree_dir.parent.mkdir(parents=True, exist_ok=True)
            wt = _git(sites, "worktree", "add", "-b", "wt/test", str(worktree_dir), "main")
            self.assertEqual(wt.returncode, 0, msg=wt.stderr)
            try:
                env = _clean_env()
                # Simulate running inside a git hook with poisoned GIT_DIR / GIT_WORK_TREE
                env["GIT_DIR"] = str(sites / ".git")
                env["GIT_WORK_TREE"] = str(sites)
                proc = subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPT_PATH),
                        "all",
                        "--branch-safe",
                        "--repo-root",
                        str(worktree_dir),
                    ],
                    cwd=worktree_dir,
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
                self.assertIn("Overall: PASS (total_errors=0)", proc.stdout)
                self.assertTrue(perf.exists())
            finally:
                _git(sites, "worktree", "remove", "--force", str(worktree_dir))
                shutil.rmtree(worktree_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
