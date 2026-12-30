"""CLI entrypoint for `python3 tools/sites <command>`."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from tools.sites.arch_diagram import (
    DEFAULT_DIAGRAM_REL_PATH,
    check_architecture_diagram,
    render_repo_architecture_svg,
    write_architecture_diagram,
)
from tools.sites.governance_checks import (
    check_hygiene,
    check_licenses,
    check_open_source,
)
from tools.sites.plugin_schema import check_plugins
from tools.sites.policy_and_ci import (
    check_contract_version,
    check_policy_config,
    run_affected,
    run_policy_gate,
)
from tools.sites.release import run_release_publish, verify_published_release
from tools.sites.skills_lock import check_skills, sync_skills
from tools.sites.source_checks import check_lint_and_size, check_purity


def _print_result(name: str, errors: list[str]) -> int:
    if errors:
        for err in errors:
            print(err, file=sys.stderr)
        return 1
    print(f"{name}: PASS")
    return 0


def _run_gen_arch_diagram(root: Path, *, output_rel: str, stdout: bool) -> int:
    try:
        if stdout:
            sys.stdout.write(render_repo_architecture_svg(root))
            return 0
        written = write_architecture_diagram(root, output_rel=output_rel)
        print(f"gen-arch-diagram: wrote {written.relative_to(root).as_posix()}")
        return 0
    except (TypeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 tools/sites")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Repository root directory")
    sub = parser.add_subparsers(dest="command", required=True)

    plugins_cmd = sub.add_parser("check-plugins")
    plugins_cmd.add_argument("--manifest", type=Path, action="append", default=None)

    lint_cmd = sub.add_parser("check-lint-size")
    lint_cmd.add_argument("--staged", action="store_true")
    lint_cmd.add_argument("--base", default=None)
    lint_cmd.add_argument("--file", type=Path, action="append", default=None)

    purity_cmd = sub.add_parser("check-purity")
    purity_cmd.add_argument("--staged", action="store_true")
    purity_cmd.add_argument("--base", default=None)
    purity_cmd.add_argument("--file", type=Path, action="append", default=None)

    check_skills_cmd = sub.add_parser("check-skills")
    check_skills_cmd.add_argument("--verify-source", action="store_true")
    check_skills_cmd.add_argument("--source", default=None)

    sync_cmd = sub.add_parser("skills-sync")
    sync_cmd.add_argument("--ref", required=True)
    sync_cmd.add_argument("--source", default=None)

    sub.add_parser("check-licenses")
    sub.add_parser("check-open-source")
    sub.add_parser("check-policy-config")

    hyg_cmd = sub.add_parser("check-hygiene")
    hyg_cmd.add_argument("--staged", action="store_true")
    hyg_cmd.add_argument("--base", default=None)
    hyg_cmd.add_argument("--skip-secrets", action="store_true")

    fast_cmd = sub.add_parser("check-fast-portable")
    fast_cmd.add_argument("--staged", action="store_true")
    fast_cmd.add_argument("--base", default=None)

    affected_cmd = sub.add_parser("affected")
    affected_cmd.add_argument("--event", default="")
    affected_cmd.add_argument("--base", default="")
    affected_cmd.add_argument("--head", default="HEAD")
    affected_cmd.add_argument("--github-output", default=None)

    pol_cmd = sub.add_parser("policy-gate")
    pol_cmd.add_argument("--base", default="origin/main")
    pol_cmd.add_argument("--head", default="HEAD")
    pol_cmd.add_argument("--github-output", default=None)

    ver_cmd = sub.add_parser("check-contract-version")
    ver_cmd.add_argument("--base", default=None)
    ver_cmd.add_argument("--head", default="HEAD")
    ver_cmd.add_argument("--main-ref", default=None)
    ver_cmd.add_argument("--verify-remote", action="store_true")
    ver_cmd.add_argument("--candidate-tag", default=None)

    rel_cmd = sub.add_parser("release-publish")
    rel_cmd.add_argument("--out-dir", type=Path, default=Path("build/release"))
    rel_cmd.add_argument("--publish", action="store_true")
    rel_cmd.add_argument("--main-ref", default=None)
    rel_cmd.add_argument("--skip-build", action="store_true")

    verify_rel_cmd = sub.add_parser("verify-published-release")
    verify_rel_cmd.add_argument("--manifest", type=Path, default=Path("build/release/release.json"))
    verify_rel_cmd.add_argument(
        "--base-url",
        default="https://github.com/bajor/unpolar-sites/releases/download",
    )

    gen_diag_cmd = sub.add_parser("gen-arch-diagram")
    gen_diag_cmd.add_argument("--output", default=DEFAULT_DIAGRAM_REL_PATH)
    gen_diag_cmd.add_argument("--stdout", action="store_true")

    chk_diag_cmd = sub.add_parser("check-arch-diagram")
    chk_diag_cmd.add_argument("--diagram", default=DEFAULT_DIAGRAM_REL_PATH)

    chk_docs_cmd = sub.add_parser("check-documents")
    chk_docs_cmd.add_argument("--documents-dir", type=Path, default=None)
    chk_docs_cmd.add_argument("--psl", type=Path, default=None)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    root = args.root.resolve()

    if args.command == "check-plugins":
        return _print_result("check-plugins", check_plugins(root, manifest_paths=args.manifest))
    if args.command == "check-lint-size":
        return _print_result(
            "check-lint-size",
            check_lint_and_size(root, staged=args.staged, base=args.base, files=args.file),
        )
    if args.command == "check-purity":
        return _print_result(
            "check-purity",
            check_purity(root, staged=args.staged, base=args.base, files=args.file),
        )
    if args.command == "check-skills":
        return _print_result(
            "check-skills",
            check_skills(root, verify_source=args.verify_source, source_override=args.source),
        )
    if args.command == "skills-sync":
        return _print_result(
            "skills-sync", sync_skills(root, ref=args.ref, source_override=args.source)
        )
    if args.command == "check-licenses":
        return _print_result("check-licenses", check_licenses(root))
    if args.command == "check-open-source":
        return _print_result("check-open-source", check_open_source(root))
    if args.command == "check-policy-config":
        return _print_result("check-policy-config", check_policy_config(root))
    if args.command == "check-hygiene":
        return _print_result(
            "check-hygiene",
            check_hygiene(root, staged=args.staged, base=args.base, skip_secrets=args.skip_secrets),
        )
    if args.command == "check-fast-portable":
        all_errors = [
            *check_plugins(root),
            *check_lint_and_size(root, staged=args.staged, base=args.base),
            *check_purity(root, staged=args.staged, base=args.base),
            *check_skills(root),
            *check_licenses(root),
            *check_open_source(root),
            *check_policy_config(root),
            *check_contract_version(root, base=args.base),
        ]
        return _print_result("check-fast-portable", all_errors)
    if args.command == "affected":
        code, output = run_affected(
            root,
            event_name=args.event,
            base_sha=args.base,
            head=args.head,
            github_output=args.github_output,
        )
        print(output, file=sys.stderr if code != 0 else sys.stdout)
        return code
    if args.command == "policy-gate":
        code, output = run_policy_gate(
            root,
            base=args.base,
            head=args.head,
            github_output=args.github_output,
        )
        print(output, file=sys.stderr if code == 1 else sys.stdout)
        return code
    if args.command == "check-contract-version":
        return _print_result(
            "check-contract-version",
            check_contract_version(
                root,
                base=args.base,
                head=args.head,
                main_ref=args.main_ref,
                verify_remote=args.verify_remote,
                candidate_tag=args.candidate_tag,
            ),
        )
    if args.command == "release-publish":
        code, output = run_release_publish(
            root,
            out_dir=root / args.out_dir,
            publish=args.publish,
            main_ref=args.main_ref,
            skip_build=args.skip_build,
        )
        print(output, file=sys.stderr if code != 0 else sys.stdout)
        return code
    if args.command == "verify-published-release":
        code, output = verify_published_release(root / args.manifest, base_url=args.base_url)
        print(output, file=sys.stderr if code != 0 else sys.stdout)
        return code
    if args.command == "gen-arch-diagram":
        return _run_gen_arch_diagram(root, output_rel=args.output, stdout=args.stdout)
    if args.command == "check-arch-diagram":
        return _print_result(
            "check-arch-diagram",
            check_architecture_diagram(root, diagram_rel=args.diagram),
        )
    if args.command == "check-documents":
        script = root / "tools" / "sites" / "check-documents.mjs"
        cmd = ["node", str(script)]
        if args.documents_dir is not None:
            cmd.extend(["--documents-dir", str(args.documents_dir)])
        if args.psl is not None:
            cmd.extend(["--psl", str(args.psl)])
        proc = subprocess.run(cmd, cwd=root, check=False)
        return proc.returncode
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
