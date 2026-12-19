"""Native behavioral and architecture tests for 036e (B1, B2, A1, @task-036e)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.sites.git_utils import match_glob
from tools.sites.policy_and_ci import load_protected_paths

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL_REL_DIR = ".agents/skills/verify-sites-contract"
SKILL_MD = REPO_ROOT / SKILL_REL_DIR / "SKILL.md"
FEATURES_DIR = REPO_ROOT / SKILL_REL_DIR / "features"
SCRIPT_PATH = REPO_ROOT / SKILL_REL_DIR / "scripts/verify_sites_contract.py"

SCRUBBED_GIT_ENV_VARS: tuple[str, ...] = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
)


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    for var in SCRUBBED_GIT_ENV_VARS:
        env.pop(var, None)
    return env


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "init.templateDir=", *args],
        cwd=repo,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=False,
    )


def _run_verifier(*args: str, cwd: Path = REPO_ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *args],
        cwd=cwd,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=False,
    )


def _init_fixture(root: Path, *, with_plugin: bool = False) -> Path:
    """Create a clean disposable unpolar-sites repository matching origin/main."""
    root.mkdir(parents=True, exist_ok=True)
    for cmd in (
        ("init", "-b", "main"),
        ("config", "user.name", "Fixture"),
        ("config", "user.email", "fixture@unpolar.invalid"),
    ):
        proc = _git(root, *cmd)
        assert proc.returncode == 0, proc.stderr

    files: dict[str, str] = {
        "AGENTS.md": (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8"),
        "package.json": json.dumps({"name": "@unpolar/sites-workspace", "version": "1.0.0"}) + "\n",
        "packages/contract/VERSION": "1\n",
        "packages/contract/README.md": "# Contract\n",
        "packages/contract/package.json": json.dumps(
            {"name": "@unpolar/sites-contract", "version": "1.0.0"}
        )
        + "\n",
        "packages/contract/src/version.ts": "export const CONTRACT_VERSION = 1 as const;\n",
        "packages/contract/src/bounds.ts": (
            "export const EXTRACTION_BOUNDS = { maxChars: 1200, maxUtf8Bytes: 2400 };\n"
        ),
        "packages/contract/src/plugin.ts": (
            'export type Outcome = { kind: "EmptyText" } | { kind: "Degraded" };\n'
        ),
        "packages/contract/schema/plugin.schema.json": json.dumps(
            {
                "additionalProperties": False,
                "required": ["schema", "siteId", "name", "matches", "reads"],
                "properties": {},
            }
        )
        + "\n",
        "plugins/README.md": "# Plugins\n",
        "tools/sites/protected-paths.yaml": (REPO_ROOT / "tools/sites/protected-paths.yaml").read_text(encoding="utf-8"),
        ".githooks/pre-commit": (
            '#!/bin/sh\nif [ "$(git config --get core.hooksPath || true)" = ".githooks" ]; then exit 1; fi\n'
        ),
        ".githooks/pre-push": (
            '#!/bin/sh\nif [ "$(git config --get core.hooksPath || true)" = ".githooks" ]; then exit 1; fi\n'
        ),
    }
    if with_plugin:
        files["plugins/x/plugin.json"] = (
            json.dumps(
                {
                    "schema": 1,
                    "siteId": "x",
                    "name": "X",
                    "matches": [
                        "https://x.com/*",
                        "https://mobile.x.com/*",
                        "https://www.x.com/*",
                        "https://twitter.com/*",
                    ],
                    "canonicalDomainAliases": {"twitter.com": "x.com"},
                    "reads": ["post text"],
                }
            )
            + "\n"
        )
        files["plugins/x/src/index.ts"] = (
            'import type { Outcome } from "@unpolar/sites-contract";\n'
            'export const ok: Outcome = { kind: "EmptyText" };\n'
        )
        files["plugins/x/fixtures/post.html"] = "<article>Synthetic PL/EN post</article>\n"

    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    assert _git(root, "add", "-A").returncode == 0
    assert _git(root, "commit", "-m", "chore: init fixture").returncode == 0
    assert _git(root, "update-ref", "refs/remotes/origin/main", "HEAD").returncode == 0
    return root


class VerifySitesContractTests(unittest.TestCase):
    """@task-036e verification tests covering skill structure, B1, B2, and A1."""

    def test_skill_layout_protection_and_wiring(self) -> None:
        self.assertTrue(SKILL_MD.is_file(), "SKILL.md must exist")
        self.assertTrue(SCRIPT_PATH.is_file(), "verify_sites_contract.py must exist")
        self.assertTrue(bool(SCRIPT_PATH.stat().st_mode & stat.S_IXUSR), "script must be executable")

        skill_text = SKILL_MD.read_text(encoding="utf-8")
        self.assertIn("name: verify-sites-contract", skill_text)
        for heading in ("## Launch", "## Doctor", "## Drive", "## Evidence", "## Cleanup", "## Helpers"):
            self.assertIn(heading, skill_text)

        self.assertTrue((FEATURES_DIR / "README.md").is_file())
        feature_files = sorted(p for p in FEATURES_DIR.glob("*.md") if p.name != "README.md")
        self.assertEqual(len(feature_files), 5)
        for feat in feature_files:
            content = feat.read_text(encoding="utf-8")
            for h2 in (
                "## Sub-features",
                "## How to get to it (user POV)",
                "## Driving it with `verify_sites_contract.py`",
                "## Gotchas",
            ):
                self.assertIn(h2, content, f"{feat.name} missing required H2 '{h2}'")

        patterns, errs = load_protected_paths(REPO_ROOT)
        self.assertEqual(errs, [])
        self.assertTrue(
            any(match_glob(f"{SKILL_REL_DIR}/scripts/verify_sites_contract.py", pat) for pat in patterns)
        )
        agents_text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("verify-sites-contract", agents_text)
        self.assertIn("verify_sites_contract.py", (REPO_ROOT / "Makefile").read_text(encoding="utf-8"))
        self.assertIn("verify_sites_contract.py", (REPO_ROOT / ".githooks/pre-push").read_text(encoding="utf-8"))

    def test_b1_clean_pre_045_state_passes_and_writes_evidence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="t036e-b1-") as tmp:
            repo = _init_fixture(Path(tmp) / "repo", with_plugin=False)
            evidence_dir = Path(tmp) / "proof"
            proc = _run_verifier("all", "--repo-root", str(repo), "--evidence-dir", str(evidence_dir))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("Overall: PASS (total_errors=0)", proc.stdout)
            self.assertIn("not-yet-initialized", proc.stdout)
            report = json.loads((evidence_dir / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["total_errors"], 0)
            self.assertTrue((evidence_dir / "summary.md").is_file())

    def test_b2_unbumped_contract_diff_fails_while_docs_and_tests_pass(self) -> None:
        with tempfile.TemporaryDirectory(prefix="t036e-b2-ver-") as tmp:
            repo = _init_fixture(Path(tmp) / "repo")
            (repo / "packages/contract/README.md").write_text("# Docs edit\n", encoding="utf-8")
            (repo / "packages/contract/tests").mkdir(parents=True, exist_ok=True)
            (repo / "packages/contract/tests/smoke.test.ts").write_text("export {};\n", encoding="utf-8")
            docs_only = _run_verifier("all", "--repo-root", str(repo))
            self.assertEqual(docs_only.returncode, 0, docs_only.stdout + docs_only.stderr)

            (repo / "packages/contract/src/new-type.ts").write_text("export type Extra = string;\n", encoding="utf-8")
            unbumped = _run_verifier("all", "--repo-root", str(repo))
            self.assertNotEqual(unbumped.returncode, 0)
            self.assertIn("REL-02:", unbumped.stdout)
            self.assertIn("packages/contract/src/new-type.ts", unbumped.stdout)

            (repo / "packages/contract/VERSION").write_text("2\n", encoding="utf-8")
            (repo / "packages/contract/src/version.ts").write_text(
                "export const CONTRACT_VERSION = 2 as const;\n", encoding="utf-8"
            )
            (repo / "packages/contract/package.json").write_text(
                json.dumps({"name": "@unpolar/sites-contract", "version": "2.0.0"}) + "\n",
                encoding="utf-8",
            )
            bumped = _run_verifier("all", "--repo-root", str(repo))
            self.assertEqual(bumped.returncode, 0, bumped.stdout + bumped.stderr)

    def test_b2_plugin_schema_rejects_unsafe_matches_and_optional_permissions(self) -> None:
        cases = (
            ("all_urls", {"schema": 1, "siteId": "x", "name": "X", "matches": ["<all_urls>"], "reads": ["post text"]}),
            (
                "wildcard",
                {"schema": 1, "siteId": "x", "name": "X", "matches": ["https://*.x.com/*"], "reads": ["post text"]},
            ),
            (
                "optional_perm",
                {
                    "schema": 1,
                    "siteId": "x",
                    "name": "X",
                    "matches": ["https://x.com/*"],
                    "optional_host_permissions": ["https://x.com/*"],
                    "reads": ["post text"],
                },
            ),
        )
        for name, manifest in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory(prefix=f"t036e-{name}-") as tmp:
                repo = _init_fixture(Path(tmp) / "repo", with_plugin=True)
                (repo / "plugins/x/plugin.json").write_text(json.dumps(manifest) + "\n", encoding="utf-8")
                proc = _run_verifier("all", "--repo-root", str(repo))
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("SITE-01:", proc.stdout)
                self.assertIn("plugins/x/plugin.json", proc.stdout)

    def test_b2_purity_rejects_browser_eval_blob_and_cross_plugin_import(self) -> None:
        cases = (
            ("browser", "export const v = browser.runtime.sendMessage({});\n", "PURE-01:"),
            ("eval", "export const v = eval('1');\n", "PURE-01:"),
            ("blob", "export const v = new Blob(['x']);\n", "PURE-01:"),
            ("cross_plugin", 'import { a } from "../../instagram/src/index.js";\nexport const v = a;\n', "DEP-01:"),
        )
        for name, source, prefix in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory(prefix=f"t036e-{name}-") as tmp:
                repo = _init_fixture(Path(tmp) / "repo", with_plugin=True)
                (repo / "plugins/x/src/index.ts").write_text(source, encoding="utf-8")
                proc = _run_verifier("all", "--repo-root", str(repo))
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn(prefix, proc.stdout)
                self.assertIn("plugins/x/src/index.ts", proc.stdout)

    def test_b2_r1_scope_rejects_r2_dirs_suppressions_and_real_fixtures(self) -> None:
        eslint_comment = "// " + "eslint" + "-disable-next-line\nexport const v = 1;\n"
        cases = (
            ("documents_dir", "documents/sample.json", "{}\n", "R1-SCOPE:", "documents"),
            ("youtube_dir", "plugins/youtube/plugin.json", "{}\n", "R1-SCOPE:", "plugins/youtube"),
            ("sitedoc_symbol", "plugins/x/src/r2.ts", "export interface SiteDocument { id: string }\n", "R1-SCOPE:", "plugins/x/src/r2.ts"),
            ("eslint_disable", "plugins/x/src/index.ts", eslint_comment, "LINT-01:", "plugins/x/src/index.ts"),
            ("real_email_fixture", "plugins/x/fixtures/real.html", "<p>u@realcompany.com</p>\n", "HYG-01:", "plugins/x/fixtures/real.html"),
        )
        for name, rel, content, prefix, expected_path in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory(prefix=f"t036e-{name}-") as tmp:
                repo = _init_fixture(Path(tmp) / "repo", with_plugin=True)
                target = repo / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
                proc = _run_verifier("all", "--repo-root", str(repo))
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn(prefix, proc.stdout)
                self.assertIn(expected_path, proc.stdout)

    def test_b2_isolation_rejects_consumer_repo_urls(self) -> None:
        cases = (
            ("unpolar", "package.json", '{"name":"w","homepage":"https://github.com/bajor/unpolar"}\n'),
            ("inference", "plugins/x/src/index.ts", "// https://github.com/bajor/unpolar-inference\nexport const x = 1;\n"),
            ("training", "plugins/x/src/index.ts", "// https://github.com/bajor/unpolar-training\nexport const x = 1;\n"),
        )
        for name, rel, content in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory(prefix=f"t036e-{name}-") as tmp:
                repo = _init_fixture(Path(tmp) / "repo", with_plugin=True)
                (repo / rel).write_text(content, encoding="utf-8")
                proc = _run_verifier("all", "--repo-root", str(repo))
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("ADR-0038:", proc.stdout)
                self.assertIn(rel, proc.stdout)

    def test_b2_head_violations_deleted_or_moved_unstaged_still_fail(self) -> None:
        cases = (
            ("head_isolation", "plugins/x/src/leak.ts", "// https://github.com/bajor/unpolar\nexport const x = 1;\n", "ADR-0038:", "unlink"),
            ("head_r2_dir", "documents/evil.json", "{}\n", "R1-SCOPE:", "unlink"),
            ("head_git_mv", "plugins/x/src/moved.ts", "export const x = eval('1');\n", "PURE-01:", "mv"),
            ("head_fixture_bin", "plugins/x/fixtures/screen.png", "PNG", "HYG-01:", "unlink"),
        )
        for name, rel, content, prefix, action in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory(prefix=f"t036e-{name}-") as tmp:
                repo = _init_fixture(Path(tmp) / "repo", with_plugin=True)
                target = repo / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
                assert _git(repo, "add", rel).returncode == 0
                assert _git(repo, "commit", "-m", "seed violation in HEAD").returncode == 0
                if action == "mv":
                    (repo / "docs").mkdir(exist_ok=True)
                    assert _git(repo, "mv", rel, "docs/moved.md").returncode == 0
                else:
                    target.unlink()
                proc = _run_verifier("all", "--repo-root", str(repo))
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn(prefix, proc.stdout)
                self.assertIn("(HEAD)", proc.stdout)

    def test_b2_head_reverted_bounds_emptytext_and_reads_still_fail(self) -> None:
        with tempfile.TemporaryDirectory(prefix="t036e-head-rev-") as tmp:
            repo = _init_fixture(Path(tmp) / "repo", with_plugin=True)
            orig_manifest = (repo / "plugins/x/plugin.json").read_text(encoding="utf-8")
            bad = json.loads(orig_manifest)
            bad["reads"] = ["author handle"]
            (repo / "plugins/x/plugin.json").write_text(json.dumps(bad) + "\n", encoding="utf-8")
            assert _git(repo, "add", "plugins/x/plugin.json").returncode == 0
            assert _git(repo, "commit", "-m", "seed author read in HEAD").returncode == 0
            (repo / "plugins/x/plugin.json").write_text(orig_manifest, encoding="utf-8")
            proc = _run_verifier("r1-scope", "--repo-root", str(repo))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("BUDGET-04:", proc.stdout)
            self.assertIn("(HEAD)", proc.stdout)

    def test_b2_deleted_schema_or_protected_paths_fail_loudly(self) -> None:
        for name, rel, prefix in (
            ("missing_schema", "packages/contract/schema/plugin.schema.json", "SITE-01:"),
            ("missing_protected_paths", "tools/sites/protected-paths.yaml", "POL-01:"),
        ):
            with self.subTest(case=name), tempfile.TemporaryDirectory(prefix=f"t036e-{name}-") as tmp:
                repo = _init_fixture(Path(tmp) / "repo")
                (repo / rel).unlink()
                proc = _run_verifier("plugin-schema", "--repo-root", str(repo))
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn(prefix, proc.stdout)

    def test_b2_malformed_json_types_fail_cleanly_without_traceback(self) -> None:
        for name, raw_json in (("null_matches", '{"matches": null}\n'), ("array_root", "[]\n")):
            with self.subTest(case=name), tempfile.TemporaryDirectory(prefix=f"t036e-{name}-") as tmp:
                repo = _init_fixture(Path(tmp) / "repo", with_plugin=True)
                (repo / "plugins/x/plugin.json").write_text(raw_json, encoding="utf-8")
                evidence_dir = Path(tmp) / "proof"
                proc = _run_verifier("all", "--repo-root", str(repo), "--evidence-dir", str(evidence_dir))
                self.assertNotEqual(proc.returncode, 0)
                self.assertNotIn("Traceback", proc.stderr)
                self.assertIn("SITE-01:", proc.stdout)
                self.assertTrue((evidence_dir / "report.json").is_file())

    def test_b2_missing_contract_version_ts_fails_rel02(self) -> None:
        with tempfile.TemporaryDirectory(prefix="t036e-missing-ver-ts-") as tmp:
            repo = _init_fixture(Path(tmp) / "repo")
            (repo / "packages/contract/VERSION").write_text("2\n", encoding="utf-8")
            (repo / "packages/contract/package.json").write_text(
                json.dumps({"name": "@unpolar/sites-contract", "version": "2.0.0"}) + "\n",
                encoding="utf-8",
            )
            (repo / "packages/contract/src/version.ts").unlink()
            proc = _run_verifier("contract-version", "--repo-root", str(repo))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("REL-02:", proc.stdout)
            self.assertIn("packages/contract/src/version.ts", proc.stdout)

    def test_a1_self_test_passes_without_mutating_repository(self) -> None:
        before = _git(REPO_ROOT, "status", "--porcelain").stdout
        proc = _run_verifier("--self-test", "--repo-root", str(REPO_ROOT))
        after = _git(REPO_ROOT, "status", "--porcelain").stdout
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("[self-test] PASS (guardrails=9, errors=0)", proc.stdout)
        self.assertIn("Overall: PASS (total_errors=0)", proc.stdout)
        self.assertEqual(before, after, "--self-test must not mutate repository state")


if __name__ == "__main__":
    unittest.main()
