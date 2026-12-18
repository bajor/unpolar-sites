"""Unit tests for tools/sites CI planning, policy-gate, contract version, and skills lock."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.sites.policy_and_ci import (
    check_contract_version,
    run_affected,
    run_policy_gate,
)
from tools.sites.skills_lock import check_skills

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_temp_repo(root: Path) -> None:
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.invalid")


class SitesToolingTests(unittest.TestCase):
    def test_affected_skips_ts_on_docs_only_pr(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_temp_repo(root)
            (root / "README.md").write_text("# initial\n", encoding="utf-8")
            _git(root, "add", "README.md")
            _git(root, "commit", "-q", "-m", "init")
            base_sha = _git(root, "rev-parse", "HEAD")

            (root / "README.md").write_text("# updated\n", encoding="utf-8")
            _git(root, "add", "README.md")
            _git(root, "commit", "-q", "-m", "docs")

            code, out = run_affected(root, event_name="pull_request", base_sha=base_sha)
            self.assertEqual(code, 0)
            self.assertIn("diff_scoped=true", out)
            self.assertIn("run_ts=false", out)
            self.assertIn("run_actionlint=false", out)

    def test_affected_runs_full_ts_when_tools_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_temp_repo(root)
            tools_dir = root / "tools" / "sites"
            tools_dir.mkdir(parents=True)
            (tools_dir / "plugin_schema.py").write_text("x = 1\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-q", "-m", "init")
            base_sha = _git(root, "rev-parse", "HEAD")

            (tools_dir / "plugin_schema.py").write_text("x = 2\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-q", "-m", "edit validator")

            code, out = run_affected(root, event_name="pull_request", base_sha=base_sha)
            self.assertEqual(code, 0)
            self.assertIn("diff_scoped=false", out)
            self.assertIn("run_ts=true", out)

    def test_affected_scopes_single_plugin_pr(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_temp_repo(root)
            plugin_src = root / "plugins" / "x" / "src"
            plugin_src.mkdir(parents=True)
            (plugin_src / "index.ts").write_text("export const a = 1;\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-q", "-m", "init")
            base_sha = _git(root, "rev-parse", "HEAD")

            (plugin_src / "index.ts").write_text("export const a = 2;\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-q", "-m", "update plugin x")

            code, out = run_affected(root, event_name="pull_request", base_sha=base_sha)
            self.assertEqual(code, 0)
            self.assertIn("diff_scoped=true", out)
            self.assertIn("run_ts=true", out)
            self.assertIn("affected_filter=--filter ./plugins/x", out)

    def test_contract_version_fails_on_unbumped_contract_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_temp_repo(root)
            contract = root / "packages" / "contract"
            (contract / "src").mkdir(parents=True)
            (contract / "VERSION").write_text("1\n", encoding="utf-8")
            (contract / "src" / "version.ts").write_text(
                "export const CONTRACT_VERSION = 1 as const;\n", encoding="utf-8"
            )
            (contract / "package.json").write_text(
                json.dumps({"name": "@unpolar/sites-contract", "version": "1.0.0"}),
                encoding="utf-8",
            )
            _git(root, "add", ".")
            _git(root, "commit", "-q", "-m", "init")
            base_sha = _git(root, "rev-parse", "HEAD")

            (contract / "src" / "extra.ts").write_text("export const x = 1;\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-q", "-m", "contract change without bump")

            errors = check_contract_version(root, base=base_sha)
            self.assertTrue(any("without bumping" in err for err in errors))

    def test_policy_gate_triggers_approval_for_protected_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_temp_repo(root)
            shutil.copytree(REPO_ROOT / ".github", root / ".github")
            shutil.copytree(REPO_ROOT / "tools" / "sites", root / "tools" / "sites")
            (root / "package.json").write_text('{"name":"test"}\n', encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-q", "-m", "init")
            base_sha = _git(root, "rev-parse", "HEAD")

            (root / "package.json").write_text('{"name":"test","version":"1.0.1"}\n', encoding="utf-8")
            _git(root, "add", "package.json")
            _git(root, "commit", "-q", "-m", "edit package.json")

            out_file = root / "gh_out.txt"
            with mock.patch.dict(
                os.environ,
                {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_REF": "refs/pull/1/merge"},
            ):
                code, _ = run_policy_gate(root, base=base_sha, github_output=str(out_file))
            self.assertEqual(code, 0)
            self.assertIn("needs_maintainer_approval=true", out_file.read_text(encoding="utf-8"))

    def test_skills_lock_detects_single_byte_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy2(REPO_ROOT / "skills.lock.json", root / "skills.lock.json")
            shutil.copytree(REPO_ROOT / ".agents", root / ".agents")
            (root / ".claude").mkdir()
            (root / ".claude" / "skills").symlink_to("../.agents/skills")

            self.assertEqual(check_skills(root), [])
            skill_md = root / ".agents" / "skills" / "tdd" / "SKILL.md"
            skill_md.write_text(skill_md.read_text(encoding="utf-8") + " ", encoding="utf-8")
            errors = check_skills(root)
            self.assertTrue(any("tdd" in err and "drifted" in err for err in errors))


if __name__ == "__main__":
    unittest.main()
