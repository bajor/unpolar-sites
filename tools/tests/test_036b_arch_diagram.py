"""Unit tests for arch_diagram manifest parser edge cases and evidence output (036b)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.sites.arch_diagram import (
    check_architecture_diagram,
    parse_workspace_manifests,
    write_architecture_diagram,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
HELPER_SCRIPT = (
    REPO_ROOT
    / ".agents"
    / "skills"
    / "architecture-diagram"
    / "scripts"
    / "verify_architecture_diagram.py"
)
SCRUBBED_GIT_ENV_VARS = (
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
    for key in SCRUBBED_GIT_ENV_VARS:
        env.pop(key, None)
    return env


def _seed_minimal_repo(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for rel in ("package.json", "pnpm-workspace.yaml", "Makefile"):
        shutil.copy2(REPO_ROOT / rel, root / rel)
    shutil.copytree(REPO_ROOT / "tools" / "sites", root / "tools" / "sites")
    shutil.copytree(
        REPO_ROOT / ".agents" / "skills" / "architecture-diagram",
        root / ".agents" / "skills" / "architecture-diagram",
    )
    (root / ".claude").mkdir()
    (root / ".claude" / "skills").symlink_to("../.agents/skills")
    (root / "packages" / "contract").mkdir(parents=True)
    shutil.copy2(
        REPO_ROOT / "packages" / "contract" / "package.json",
        root / "packages" / "contract" / "package.json",
    )
    write_architecture_diagram(root)


class ArchDiagramParserAndHelperTests(unittest.TestCase):
    def test_workspace_yaml_excludes_negated_patterns_and_includes_future_globs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="arch-diag-unit-") as tmp:
            root = Path(tmp)
            (root / "package.json").write_text('{"name":"@unpolar/test-ws"}\n', encoding="utf-8")
            (root / "pnpm-workspace.yaml").write_text(
                'packages:\n  - "packages/*"\n  - "plugins/*"\n  - "!plugins/ignored"\n  - "documents/*" # R2+ glob\n',
                encoding="utf-8",
            )
            for rel, name in (
                ("packages/contract", "@unpolar/sites-contract"),
                ("plugins/ignored", "@unpolar/sites-ignored"),
                ("documents/engine", "@unpolar/sites-doc-engine"),
            ):
                pkg_dir = root / rel
                pkg_dir.mkdir(parents=True)
                (pkg_dir / "package.json").write_text(
                    json.dumps({"name": name, "version": "1.0.0"}) + "\n",
                    encoding="utf-8",
                )

            graph = parse_workspace_manifests(root)
            names = [pkg.name for pkg in graph.packages]
            self.assertEqual(names, ["@unpolar/sites-contract", "@unpolar/sites-doc-engine"])
            self.assertNotIn("@unpolar/sites-ignored", names)

    def test_diagram_check_and_write_reject_symlink_output(self) -> None:
        with tempfile.TemporaryDirectory(prefix="arch-diag-symlink-") as tmp:
            root = Path(tmp)
            shutil.copy2(REPO_ROOT / "package.json", root / "package.json")
            shutil.copy2(REPO_ROOT / "pnpm-workspace.yaml", root / "pnpm-workspace.yaml")
            (root / "packages" / "contract").mkdir(parents=True)
            shutil.copy2(
                REPO_ROOT / "packages" / "contract" / "package.json",
                root / "packages" / "contract" / "package.json",
            )
            target = root / "elsewhere.svg"
            target.write_text("<svg/>", encoding="utf-8")
            (root / "docs" / "diagrams").mkdir(parents=True)
            (root / "docs" / "diagrams" / "architecture.svg").symlink_to(target)

            errors = check_architecture_diagram(root)
            self.assertTrue(any("symlink" in err for err in errors))
            with self.assertRaises(ValueError):
                write_architecture_diagram(root)

    def test_helper_writes_structured_evidence_report(self) -> None:
        with tempfile.TemporaryDirectory(prefix="arch-diag-proof-") as tmp:
            root = Path(tmp) / "repo"
            _seed_minimal_repo(root)
            evidence_dir = Path(tmp) / "proof"
            proc = subprocess.run(
                [
                    "python3",
                    str(HELPER_SCRIPT),
                    "all",
                    "--repo-root",
                    str(root),
                    "--evidence-dir",
                    str(evidence_dir),
                ],
                cwd=root,
                env=_clean_env(),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            report = json.loads((evidence_dir / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["overall"], "PASS")
            self.assertEqual(report["gate"], "DIAG-01")
            det = report["checks"]["verify-determinism"]["details"]
            self.assertEqual(det["render_1_sha256"], det["render_2_sha256"])
            self.assertEqual(det["render_1_sha256"], det["committed_sha256"])
            self.assertIn("@unpolar/sites-contract", det["pure_group_packages"])


if __name__ == "__main__":
    unittest.main()
