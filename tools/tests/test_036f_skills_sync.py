"""Behavioral tests for task 036f: lock simplicity-and-reuse skill in unpolar-sites."""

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
from unittest import mock

from tools.sites.governance_checks import check_licenses
from tools.sites.policy_and_ci import (
    check_policy_config,
    load_protected_paths,
    run_policy_gate,
)
from tools.sites.skills_lock import (
    check_skills,
    compute_file_manifest,
    compute_tree_sha256,
    load_skills_lock,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TARGET_SKILL = "simplicity-and-reuse"

SCRUBBED_GIT_ENV_VARS: tuple[str, ...] = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
)
SCRUBBED_MAKE_ENV_VARS: tuple[str, ...] = ("CI", "MAKEFLAGS", "MFLAGS", "MAKELEVEL")


def _clean_env(*, strip_make: bool = False) -> dict[str, str]:
    env = dict(os.environ)
    for var in SCRUBBED_GIT_ENV_VARS:
        env.pop(var, None)
    if strip_make:
        for var in SCRUBBED_MAKE_ENV_VARS:
            env.pop(var, None)
    return env


def _copy_skill_sandbox(tmp_root: Path, *, include_make: bool = False) -> None:
    shutil.copy2(REPO_ROOT / "skills.lock.json", tmp_root / "skills.lock.json")
    shutil.copytree(REPO_ROOT / ".agents", tmp_root / ".agents", symlinks=True)
    (tmp_root / ".claude").mkdir()
    os.symlink("../.agents/skills", tmp_root / ".claude" / "skills")
    if include_make:
        shutil.copy2(REPO_ROOT / "Makefile", tmp_root / "Makefile")
        shutil.copytree(REPO_ROOT / "tools", tmp_root / "tools")


def _write_json(path: Path, data: dict[str, object]) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _run_check_skills_cli(target_root: Path) -> subprocess.CompletedProcess[str]:
    cmd = [
        sys.executable,
        str(REPO_ROOT / "tools" / "sites"),
        "--root",
        str(target_root),
        "check-skills",
    ]
    return subprocess.run(cmd, env=_clean_env(), capture_output=True, text=True, check=False)


def _git(repo_dir: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "init.templateDir=", *args],
        cwd=repo_dir,
        env=_clean_env(),
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_git_repo(repo_dir: Path) -> None:
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "user.name", "Skills Test")
    _git(repo_dir, "config", "user.email", "skills@example.invalid")


def _build_fake_upstream_repo(repo_dir: Path, skill_name: str = TARGET_SKILL) -> str:
    """Create a local skills repo on main containing skills/<skill_name> and return HEAD SHA."""
    repo_dir.mkdir(parents=True, exist_ok=True)
    _init_git_repo(repo_dir)
    skill_dir = repo_dir / "skills" / skill_name
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {skill_name}\ndescription: fixture\n---\n",
        encoding="utf-8",
    )
    _git(repo_dir, "add", "-A")
    _git(repo_dir, "commit", "-q", "-m", "Add fixture skill")
    return _git(repo_dir, "rev-parse", "HEAD")


def _build_single_skill_sandbox(
    sandbox: Path, upstream: Path, commit: str, skill_name: str = TARGET_SKILL
) -> Path:
    sandbox.mkdir(parents=True, exist_ok=True)
    dest_skill = sandbox / ".agents" / "skills" / skill_name
    shutil.copytree(upstream / "skills" / skill_name, dest_skill, symlinks=True)
    (sandbox / ".claude").mkdir()
    os.symlink("../.agents/skills", sandbox / ".claude" / "skills")
    _write_json(
        sandbox / "skills.lock.json",
        {
            "schema_version": 1,
            "source": {"repository": "https://github.com/bajor/skills", "commit": commit},
            "destination": ".agents/skills",
            "harness_links": {".claude/skills": "../.agents/skills"},
            "skills": {
                skill_name: {
                    "tree_sha256": compute_tree_sha256(dest_skill),
                    "files": compute_file_manifest(dest_skill),
                }
            },
        },
    )
    return dest_skill


def _build_lock_edit_repo(repo: Path) -> str:
    shutil.copytree(REPO_ROOT / ".github", repo / ".github")
    shutil.copytree(REPO_ROOT / "tools" / "sites", repo / "tools" / "sites")
    shutil.copy2(REPO_ROOT / "skills.lock.json", repo / "skills.lock.json")
    _init_git_repo(repo)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "Base")
    base_sha = _git(repo, "rev-parse", "HEAD")
    lock_data = json.loads((repo / "skills.lock.json").read_text(encoding="utf-8"))
    lock_data["source"]["commit"] = "a" * 40
    _write_json(repo / "skills.lock.json", lock_data)
    _git(repo, "add", "skills.lock.json")
    _git(repo, "commit", "-q", "-m", "Update skills lock")
    return base_sha


class Task036FSkillsSyncTests(unittest.TestCase):
    """Inline behavioral checks @task-036f (B1, B2, A1) and seeded deviations."""

    def test_b1_check_skills_locks_simplicity_and_reuse(self) -> None:
        """@task-036f B1: check-skills exits 0 and simplicity-and-reuse matches pinned tree SHA."""
        proc = _run_check_skills_cli(REPO_ROOT)
        self.assertEqual(proc.returncode, 0, msg=f"{proc.stdout}\n{proc.stderr}")

        data, errors = load_skills_lock(REPO_ROOT)
        self.assertEqual(errors, [])
        assert data is not None
        skills = data["skills"]
        self.assertIn(TARGET_SKILL, skills)

        skill_dir = REPO_ROOT / ".agents" / "skills" / TARGET_SKILL
        self.assertTrue((skill_dir / "SKILL.md").is_file())
        self.assertTrue((skill_dir / "scripts" / "inspect_diff.py").is_file())
        self.assertEqual(skills[TARGET_SKILL]["tree_sha256"], compute_tree_sha256(skill_dir))
        self.assertEqual(skills[TARGET_SKILL]["files"]["scripts/inspect_diff.py"]["mode"], "100755")

    def test_b2_skl02_guards_skills_lock_and_vendored_skills(self) -> None:
        """@task-036f B2 SKL-02: policy-gate protects skills.lock.json and .agents/skills/**."""
        self.assertEqual(check_policy_config(REPO_ROOT), [])
        patterns, errors = load_protected_paths(REPO_ROOT)
        self.assertEqual(errors, [])
        self.assertIn("skills.lock.json", patterns)
        self.assertIn(".agents/skills/**", patterns)

        with tempfile.TemporaryDirectory(prefix="test-036f-pol-") as tmp:
            repo = Path(tmp)
            base_sha = _build_lock_edit_repo(repo)
            out_file = repo / "gh_out.txt"
            gate_env = {
                **_clean_env(),
                "GITHUB_EVENT_NAME": "pull_request",
                "GITHUB_REF": "refs/pull/1/merge",
            }
            with mock.patch.dict(os.environ, gate_env, clear=True):
                code, output = run_policy_gate(
                    repo, base=base_sha, head="HEAD", github_output=str(out_file)
                )
            self.assertEqual(code, 0, msg=output)
            self.assertIn("needs_maintainer_approval=true", out_file.read_text(encoding="utf-8"))
            self.assertIn("skills.lock.json", output)

    def test_lic01_registers_simplicity_and_reuse(self) -> None:
        """@task-036f LIC-01: licenses.yaml passes and lists simplicity-and-reuse under bajor-generic-skills."""
        self.assertEqual(check_licenses(REPO_ROOT), [])
        text = (REPO_ROOT / "licenses.yaml").read_text(encoding="utf-8")
        section = text.split("- id: bajor-generic-skills", maxsplit=1)[1]
        self.assertIn(TARGET_SKILL, section)

    def test_a1_harness_links_resolve_all_locked_skills(self) -> None:
        """@task-036f A1: .claude/skills and configured harness links resolve every locked skill."""
        data, errors = load_skills_lock(REPO_ROOT)
        self.assertEqual(errors, [])
        assert data is not None
        links = data["harness_links"]
        self.assertIn(".claude/skills", links)
        locked_skills = sorted(data["skills"].keys())
        self.assertIn(TARGET_SKILL, locked_skills)

        for link_rel, expected_target in links.items():
            link_path = REPO_ROOT / link_rel
            self.assertTrue(link_path.is_symlink(), f"{link_rel} must be a symlink")
            self.assertEqual(os.readlink(link_path), expected_target)
            for skill_name in locked_skills:
                resolved = (link_path / skill_name / "SKILL.md").resolve(strict=True)
                self.assertTrue(
                    resolved.is_file(), f"unresolved harness link {link_rel} for {skill_name}"
                )

    def test_seeded_deviation_one_byte_edit_fails_naming_skill_and_file(self) -> None:
        """@task-036f seeded deviation 1: 1-byte edit fails SKL-01 naming skill and file."""
        with tempfile.TemporaryDirectory(prefix="test-036f-drift-") as tmp:
            tmp_root = Path(tmp)
            _copy_skill_sandbox(tmp_root)

            target = tmp_root / ".agents" / "skills" / TARGET_SKILL / "SKILL.md"
            target.write_bytes(target.read_bytes() + b" ")

            proc = _run_check_skills_cli(tmp_root)
            combined = f"{proc.stdout}\n{proc.stderr}"
            self.assertNotEqual(proc.returncode, 0, msg="check-skills allowed 1-byte drift")
            self.assertIn("SKL-01", combined)
            self.assertIn(TARGET_SKILL, combined)
            self.assertIn("SKILL.md", combined)

    def test_seeded_deviation_nonexistent_commit_fails_make_check_skills(self) -> None:
        """@task-036f seeded deviation 2a: nonexistent commit fails make check-skills."""
        with tempfile.TemporaryDirectory(prefix="test-036f-commit-") as tmp:
            tmp_root = Path(tmp) / "sandbox"
            tmp_root.mkdir()
            _copy_skill_sandbox(tmp_root, include_make=True)
            fake_remote = Path(tmp) / "fake-skills-remote"
            _build_fake_upstream_repo(fake_remote)

            data = json.loads((tmp_root / "skills.lock.json").read_text(encoding="utf-8"))
            data["source"]["commit"] = "deadbeef" * 5
            _write_json(tmp_root / "skills.lock.json", data)

            local_env = _clean_env(strip_make=True)
            cmd = [
                "make",
                "check-skills",
                f"PYTHON={sys.executable}",
                f"SKILLS_SOURCE={fake_remote}",
            ]
            proc = subprocess.run(
                cmd, cwd=tmp_root, env=local_env, capture_output=True, text=True, check=False
            )
            combined = f"{proc.stdout}\n{proc.stderr}"
            self.assertNotEqual(proc.returncode, 0, msg="make check-skills allowed bad commit")
            self.assertIn("SKL-01", combined)
            self.assertIn("source.commit", combined)

    def test_seeded_deviation_wrong_tree_sha_fails_check_skills(self) -> None:
        """@task-036f seeded deviation 2b: wrong tree_sha256 fails check-skills."""
        with tempfile.TemporaryDirectory(prefix="test-036f-tree-") as tmp:
            tmp_root = Path(tmp)
            _copy_skill_sandbox(tmp_root)

            data = json.loads((tmp_root / "skills.lock.json").read_text(encoding="utf-8"))
            data["skills"][TARGET_SKILL]["tree_sha256"] = "0" * 64
            _write_json(tmp_root / "skills.lock.json", data)

            proc = _run_check_skills_cli(tmp_root)
            combined = f"{proc.stdout}\n{proc.stderr}"
            self.assertNotEqual(proc.returncode, 0, msg="check-skills allowed wrong tree_sha256")
            self.assertIn("SKL-01", combined)
            self.assertIn(TARGET_SKILL, combined)

    def test_stop_condition_hand_edit_fails_verify_source(self) -> None:
        """@task-036f stop condition: re-hashed local hand edit still fails --verify-source."""
        with tempfile.TemporaryDirectory(prefix="test-036f-handedit-") as tmp:
            upstream = Path(tmp) / "upstream"
            commit = _build_fake_upstream_repo(upstream, skill_name=TARGET_SKILL)
            sandbox = Path(tmp) / "sandbox"
            dest_skill = _build_single_skill_sandbox(sandbox, upstream, commit)

            skill_md = dest_skill / "SKILL.md"
            skill_md.write_bytes(skill_md.read_bytes() + b"\nHand edit.\n")
            lock_data = json.loads((sandbox / "skills.lock.json").read_text(encoding="utf-8"))
            lock_data["skills"][TARGET_SKILL]["tree_sha256"] = compute_tree_sha256(dest_skill)
            lock_data["skills"][TARGET_SKILL]["files"] = compute_file_manifest(dest_skill)
            _write_json(sandbox / "skills.lock.json", lock_data)

            self.assertEqual(check_skills(sandbox), [])
            with mock.patch.dict(os.environ, _clean_env(), clear=True):
                errs = check_skills(sandbox, verify_source=True, source_override=str(upstream))
            self.assertTrue(
                any(TARGET_SKILL in err and "does not match upstream" in err for err in errs),
                errs,
            )

    def test_skl01_rejects_executable_mode_drift_on_inspect_diff(self) -> None:
        """@task-036f invariant: dropping +x on scripts/inspect_diff.py fails SKL-01."""
        with tempfile.TemporaryDirectory(prefix="test-036f-mode-") as tmp:
            sandbox = Path(tmp)
            _copy_skill_sandbox(sandbox)
            script = sandbox / ".agents" / "skills" / TARGET_SKILL / "scripts" / "inspect_diff.py"
            os.chmod(script, script.stat().st_mode & ~(stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))
            errs = check_skills(sandbox)
            self.assertTrue(
                any(
                    TARGET_SKILL in err and "scripts/inspect_diff.py" in err and "mode" in err
                    for err in errs
                ),
                errs,
            )


if __name__ == "__main__":
    unittest.main()
