#!/usr/bin/env python3
"""Verification helper for the architecture-diagram skill (DIAG-01, task 036b)."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

DEFAULT_EVIDENCE_DIR = Path("/tmp/architecture-diagram-sites-proof")


def _load_arch_module(repo_root: Path) -> Any:
    """Load repo-local tools/sites/arch_diagram.py as the single source of truth."""
    candidate_root = repo_root
    if not (candidate_root / "tools" / "sites" / "arch_diagram.py").is_file():
        candidate_root = Path(__file__).resolve().parents[4]
    if not (candidate_root / "tools" / "sites" / "arch_diagram.py").is_file():
        raise RuntimeError("Could not locate tools/sites/arch_diagram.py")
    if str(candidate_root) not in sys.path:
        sys.path.insert(0, str(candidate_root))
    return importlib.import_module("tools.sites.arch_diagram")


def _run_doctor(repo_root: Path) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    required_files = (
        "package.json",
        "pnpm-workspace.yaml",
        "Makefile",
        "tools/sites/__main__.py",
        "tools/sites/arch_diagram.py",
        ".agents/skills/architecture-diagram/SKILL.md",
        "docs/diagrams/architecture.svg",
    )
    for rel in required_files:
        path = repo_root / rel
        if path.is_symlink():
            errors.append(f"doctor: {rel} must be a regular file, not a symlink")
        elif not path.is_file():
            errors.append(f"doctor: required file '{rel}' is missing")

    claude_skill = repo_root / ".claude" / "skills" / "architecture-diagram" / "SKILL.md"
    if not claude_skill.is_file():
        errors.append(
            "doctor: .claude/skills/architecture-diagram/SKILL.md is not discoverable "
            "(check .claude/skills symlink)"
        )
    return errors, {"checked_files": list(required_files)}


def _run_check(repo_root: Path) -> tuple[list[str], dict[str, Any]]:
    arch = _load_arch_module(repo_root)
    errors = arch.check_architecture_diagram(repo_root)
    return errors, {"diagram": arch.DEFAULT_DIAGRAM_REL_PATH}


def _inspect_rendered_svg(svg_bytes: bytes) -> tuple[list[str], list[str], list[str]]:
    """Return (all_packages, pure_packages, errors) parsed from rendered SVG bytes."""
    try:
        root_el = ET.fromstring(svg_bytes)
    except ET.ParseError as exc:
        return [], [], [f"verify-determinism: SVG XML parse error: {exc}"]

    all_packages = sorted(
        el.attrib["data-package"] for el in root_el.iter() if "data-package" in el.attrib
    )
    pure_groups = [el for el in root_el.iter() if el.attrib.get("data-gate") == "PURE-01"]
    errors: list[str] = []
    if not pure_groups:
        errors.append("verify-determinism: expected at least 1 PURE-01 group in rendered SVG")
        return all_packages, [], errors

    pure_packages = sorted(
        child.attrib["data-package"]
        for grp in pure_groups
        for child in grp.iter()
        if "data-package" in child.attrib
    )
    if "@unpolar/sites-contract" not in pure_packages:
        errors.append(
            "verify-determinism: '@unpolar/sites-contract' missing from PURE-01 group"
        )
    return all_packages, pure_packages, errors


def _compare_committed_diagram(
    repo_root: Path, diagram_rel: str, render_a: bytes, sha_a: str
) -> tuple[str | None, list[str]]:
    diagram_path = repo_root / diagram_rel
    if not diagram_path.is_file() or diagram_path.is_symlink():
        return None, [f"verify-determinism: committed {diagram_rel} is missing"]
    committed_bytes = diagram_path.read_bytes()
    committed_sha = hashlib.sha256(committed_bytes).hexdigest()
    if committed_bytes != render_a:
        return committed_sha, [
            (
                f"verify-determinism: committed {diagram_rel} "
                f"({committed_sha}) differs from fresh render ({sha_a})"
            )
        ]
    return committed_sha, []


def _run_verify_determinism(repo_root: Path) -> tuple[list[str], dict[str, Any]]:
    arch = _load_arch_module(repo_root)
    try:
        render_a = arch.render_repo_architecture_svg(repo_root).encode("utf-8")
        render_b = arch.render_repo_architecture_svg(repo_root).encode("utf-8")
    except (TypeError, ValueError) as exc:
        return [str(exc)], {}

    sha_a = hashlib.sha256(render_a).hexdigest()
    sha_b = hashlib.sha256(render_b).hexdigest()
    errors: list[str] = []
    if render_a != render_b:
        errors.append(f"verify-determinism: consecutive renders differ ({sha_a} != {sha_b})")
    committed_sha, commit_errors = _compare_committed_diagram(
        repo_root, arch.DEFAULT_DIAGRAM_REL_PATH, render_a, sha_a
    )
    all_packages, pure_packages, svg_errors = _inspect_rendered_svg(render_a)
    errors.extend(commit_errors)
    errors.extend(svg_errors)
    return errors, {
        "render_1_sha256": sha_a,
        "render_2_sha256": sha_b,
        "committed_sha256": committed_sha,
        "workspace_packages": all_packages,
        "pure_group_packages": pure_packages,
    }


def _write_evidence(
    evidence_dir: Path, results: dict[str, dict[str, Any]], total_errors: int
) -> None:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "skill": "architecture-diagram",
        "gate": "DIAG-01",
        "overall": "PASS" if total_errors == 0 else "FAIL",
        "total_errors": total_errors,
        "checks": results,
    }
    (evidence_dir / "report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    lines = [
        "# architecture-diagram verification summary (`DIAG-01`)",
        "",
        f"- **Overall:** `{report['overall']}` (`total_errors={total_errors}`)",
    ]
    for name, info in results.items():
        status = "OK" if not info["errors"] else "FAIL"
        lines.append(f"- `{name}`: **{status}** (`errors={len(info['errors'])}`)")
        for err in info["errors"]:
            lines.append(f"  - ERROR: {err}")
    (evidence_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="verify_architecture_diagram.py")
    parser.add_argument(
        "command",
        choices=("doctor", "check", "verify-determinism", "all"),
        help="Verification step to execute",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path.cwd(),
        help="Target unpolar-sites repository root",
    )
    parser.add_argument(
        "--evidence-dir",
        type=Path,
        default=None,
        help=f"Optional directory to write report.json and summary.md (e.g. {DEFAULT_EVIDENCE_DIR})",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    repo_root = args.repo_root.resolve()
    runners = {
        "doctor": _run_doctor,
        "check": _run_check,
        "verify-determinism": _run_verify_determinism,
    }
    selected = (
        ("doctor", "check", "verify-determinism") if args.command == "all" else (args.command,)
    )

    results: dict[str, dict[str, Any]] = {}
    total_errors = 0
    for name in selected:
        errors, details = runners[name](repo_root)
        total_errors += len(errors)
        results[name] = {"errors": errors, "details": details}
        status = "OK" if not errors else "FAIL"
        print(f"[{name}] {status} (errors={len(errors)})")
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)

    overall = "PASS" if total_errors == 0 else "FAIL"
    print(f"Overall: {overall} (total_errors={total_errors})")
    if args.evidence_dir is not None:
        _write_evidence(args.evidence_dir, results, total_errors)
    return 0 if total_errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
