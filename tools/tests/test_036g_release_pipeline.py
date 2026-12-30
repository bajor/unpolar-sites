"""Unit tests and seeded deviation checks for tools/sites/release.py (036g, REL-02)."""

from __future__ import annotations

import gzip
import io
import json
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.sites.policy_and_ci import check_contract_version
from tools.sites.release import (
    AlreadyTaggedPlan,
    ReleaseError,
    ReleaseTag,
    _canonicalize_tarball,
    check_release_tags,
    extract_req_tags,
    plan_release,
    run_release_publish,
)


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_repo(root: Path) -> str:
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.name", "Release Test")
    _git(root, "config", "user.email", "release-test@unpolar.invalid")
    contract = root / "packages" / "contract"
    (contract / "src").mkdir(parents=True)
    (contract / "dist").mkdir(parents=True)
    (contract / "schema").mkdir(parents=True)
    (contract / "VERSION").write_text("1\n", encoding="utf-8")
    (contract / "README.md").write_text("# Contract\n", encoding="utf-8")
    (contract / "src" / "version.ts").write_text(
        "export const CONTRACT_VERSION = 1 as const;\n", encoding="utf-8"
    )
    (contract / "dist" / "index.js").write_text("export const CONTRACT_VERSION = 1;\n", encoding="utf-8")
    (contract / "dist" / "index.d.ts").write_text("export declare const CONTRACT_VERSION: 1;\n", encoding="utf-8")
    (contract / "schema" / "plugin.schema.json").write_text("{}\n", encoding="utf-8")
    (contract / "package.json").write_text(
        json.dumps({"name": "@unpolar/sites-contract", "version": "1.0.0"}) + "\n",
        encoding="utf-8",
    )
    (contract / "tsconfig.json").write_text('{"compilerOptions":{"strict":true}}\n', encoding="utf-8")
    (root / "LICENSE").write_text("Apache License\nVersion 2.0, January 2004\n", encoding="utf-8")
    (root / "NOTICE").write_text("unpolar-sites\n", encoding="utf-8")
    (root / "README.md").write_text("# Sites\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return _git(root, "rev-parse", "HEAD")


def _write_tgz(path: Path, members: dict[str, bytes]) -> None:
    with (
        path.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz,
        tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as tf,
    ):
        for name, data in members.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


class SitesReleasePipelineUnitTests(unittest.TestCase):
    def test_release_tag_parse_enforces_zero_patch(self) -> None:
        self.assertEqual(ReleaseTag.parse("v1.0.0"), ReleaseTag(1, 0))
        self.assertEqual(ReleaseTag.parse("v2.14.0"), ReleaseTag(2, 14))
        self.assertIsNone(ReleaseTag.parse("v0.1.0"))
        self.assertIsNone(ReleaseTag.parse("v1.0.1"))
        self.assertIsNone(ReleaseTag.parse("1.0.0"))

    def test_extract_req_tags_supports_parameterized_and_ignores_skipped_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tests_dir = root / "packages" / "contract" / "tests"
            tests_dir.mkdir(parents=True)
            (tests_dir / "sample.test.ts").write_text(
                'it("@task-036a @REQ-SITE-CHOICE active test", () => {});\n'
                'test.each([1, 2])("@task-045 @REQ-NO-COLLECTION parameterized", () => {});\n'
                'it.for(["a"])("@task-045 @REQ-REVEAL-PRECEDENCE for test", () => {});\n'
                'it.skip("@task-036a @REQ-SKIPPED-ONLY skipped test", () => {});\n',
                encoding="utf-8",
            )
            self.assertEqual(
                extract_req_tags(root),
                ["REQ-NO-COLLECTION", "REQ-REVEAL-PRECEDENCE", "REQ-SITE-CHOICE"],
            )

    def test_seeded_deviation_canonicalize_rejects_fixtures_devdeps_and_unresolved_contract_imports(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture_tgz = root / "with-fixture.tgz"
            _write_tgz(
                fixture_tgz,
                {
                    "package/package.json": b'{"name":"@unpolar/sites","version":"1.0.0"}\n',
                    "package/plugins/x/fixtures/post.html": b"<article>bad</article>\n",
                },
            )
            with self.assertRaisesRegex(ReleaseError, "forbidden path"):
                _canonicalize_tarball(fixture_tgz, root / "out1.tgz", timestamp=1700000000)

            devdep_tgz = root / "with-devdep.tgz"
            _write_tgz(
                devdep_tgz,
                {
                    "package/package.json": (
                        b'{"name":"@unpolar/sites","version":"1.0.0","devDependencies":{"vitest":"5.1.2"}}\n'
                    ),
                },
            )
            with self.assertRaisesRegex(ReleaseError, "devDependencies"):
                _canonicalize_tarball(devdep_tgz, root / "out2.tgz", timestamp=1700000000)

            subpath_tgz = root / "with-subpath.tgz"
            _write_tgz(
                subpath_tgz,
                {
                    "package/package.json": b'{"name":"@unpolar/sites","version":"1.0.0"}\n',
                    "package/plugins/x/dist/index.js": (
                        b'import schema from "@unpolar/sites-contract/schema/plugin.schema.json";\n'
                    ),
                },
            )
            with self.assertRaisesRegex(ReleaseError, "unresolved @unpolar/sites-contract"):
                _canonicalize_tarball(subpath_tgz, root / "out3.tgz", timestamp=1700000000)

    def test_deleted_tag_gap_and_remote_deletion_fail_rel02(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            origin = Path(tmp) / "origin.git"
            root.mkdir()
            origin.mkdir()
            _git(origin, "init", "--bare", "-q", "-b", "main")

            sha1 = _init_repo(root)
            _git(root, "remote", "add", "origin", str(origin))
            _git(root, "push", "-q", "-u", "origin", "main")
            _git(root, "tag", "-a", "v1.0.0", "-m", "v1.0.0", sha1)
            _git(root, "push", "-q", "origin", "refs/tags/v1.0.0")

            (root / "package.json").write_text('{"name":"@unpolar/sites-workspace"}\n', encoding="utf-8")
            _git(root, "add", "package.json")
            _git(root, "commit", "-q", "-m", "second")
            sha2 = _git(root, "rev-parse", "HEAD")
            _git(root, "push", "-q", "origin", "main")
            _git(root, "tag", "-a", "v1.2.0", "-m", "gap tag", sha2)

            gap_errors = check_release_tags(root, main_ref="origin/main")
            self.assertTrue(any("deleted tag gap" in err for err in gap_errors), gap_errors)

            _git(root, "tag", "-d", "v1.2.0")
            _git(root, "tag", "-d", "v1.0.0")
            deleted_remote_errors = check_release_tags(
                root, main_ref="origin/main", verify_remote=True
            )
            self.assertTrue(
                any("missing locally" in err for err in deleted_remote_errors),
                deleted_remote_errors,
            )

    def test_pr_and_release_share_single_contract_bump_rule(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sha1 = _init_repo(root)
            _git(root, "tag", "-a", "v1.0.0", "-m", "v1.0.0", sha1)

            already = plan_release(root, main_ref="main")
            self.assertIsInstance(already, AlreadyTaggedPlan)
            assert isinstance(already, AlreadyTaggedPlan)
            self.assertEqual(already.tag, ReleaseTag(1, 0))

            (root / "packages" / "contract" / "tsconfig.json").write_text(
                '{"compilerOptions":{"strict":true,"declaration":true}}\n', encoding="utf-8"
            )
            _git(root, "add", "-A")
            _git(root, "commit", "-q", "-m", "unbumped contract tsconfig edit")

            pr_errors = check_contract_version(root, base=sha1, main_ref="main")
            self.assertTrue(any("without bumping" in err for err in pr_errors), pr_errors)
            with self.assertRaisesRegex(ReleaseError, "without bumping"):
                plan_release(root, main_ref="main")

    def test_publish_recovers_missing_github_release_and_blocks_deleted_tag_reuse(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            origin = Path(tmp) / "origin.git"
            root.mkdir()
            origin.mkdir()
            _git(origin, "init", "--bare", "-q", "-b", "main")

            sha1 = _init_repo(root)
            _git(root, "remote", "add", "origin", str(origin))
            _git(root, "push", "-q", "-u", "origin", "main")
            _git(root, "tag", "-a", "v1.0.0", "-m", "v1.0.0", sha1)
            _git(root, "push", "-q", "origin", "refs/tags/v1.0.0")

            # H1: git tag exists at HEAD, but GitHub Release is missing -> must recover & create release.
            out_dir = Path(tmp) / "out-recover"
            with (
                mock.patch("tools.sites.release._list_published_github_releases", return_value=set()),
                mock.patch("tools.sites.release._inspect_github_release_assets", return_value=None),
                mock.patch("tools.sites.release._create_github_release") as create_mock,
            ):
                code, output = run_release_publish(
                    root, out_dir=out_dir, publish=True, main_ref="origin/main", skip_build=True
                )
            self.assertEqual(code, 0, output)
            self.assertIn("recovered missing release", output)
            create_mock.assert_called_once()

            # H1 (incomplete release): missing required asset must fail closed.
            with (
                mock.patch(
                    "tools.sites.release._list_published_github_releases",
                    return_value={ReleaseTag(1, 0)},
                ),
                mock.patch(
                    "tools.sites.release._inspect_github_release_assets",
                    return_value={"release.json"},
                ),
            ):
                code_inc, out_inc = run_release_publish(
                    root, out_dir=Path(tmp) / "out-inc", publish=True, main_ref="origin/main", skip_build=True
                )
            self.assertEqual(code_inc, 1)
            self.assertIn("missing required assets", out_inc)

            # M1: GitHub Release v1.1.0 exists, but its git tag was deleted -> must fail closed refusing reuse.
            with mock.patch(
                "tools.sites.release._list_published_github_releases",
                return_value={ReleaseTag(1, 0), ReleaseTag(1, 1)},
            ):
                code_del, out_del = run_release_publish(
                    root, out_dir=Path(tmp) / "out-del", publish=True, main_ref="origin/main", skip_build=True
                )
            self.assertEqual(code_del, 1)
            self.assertIn("deleted from git", out_del)

            # Orphaned prior tag on a newer commit must fail closed (both docs-only and new release).
            (root / "README.md").write_text("# Docs commit after orphaned tag\n", encoding="utf-8")
            _git(root, "add", "README.md")
            _git(root, "commit", "-q", "-m", "docs after orphaned tag")
            _git(root, "push", "-q", "origin", "main")
            with (
                mock.patch("tools.sites.release._list_published_github_releases", return_value=set()),
                mock.patch("tools.sites.release._inspect_github_release_assets", return_value=None),
            ):
                code_orphan, out_orphan = run_release_publish(
                    root, out_dir=Path(tmp) / "out-orphan", publish=True, main_ref="origin/main", skip_build=True
                )
            self.assertEqual(code_orphan, 1)
            self.assertIn("orphaned tag", out_orphan)

    def test_v2_release_stages_conformance_and_documents_and_triggers_on_documents_change(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            sha1 = _init_repo(root)
            _git(root, "tag", "-a", "v1.0.0", "-m", "v1.0.0", sha1)

            contract = root / "packages" / "contract"
            (contract / "VERSION").write_text("2\n", encoding="utf-8")
            (contract / "src" / "version.ts").write_text(
                "export const CONTRACT_VERSION = 2 as const;\n", encoding="utf-8"
            )
            (contract / "package.json").write_text(
                json.dumps({"name": "@unpolar/sites-contract", "version": "2.0.0"}) + "\n",
                encoding="utf-8",
            )
            (contract / "dist" / "site-document").mkdir(parents=True)
            (contract / "dist" / "site-document" / "index.js").write_text(
                "export const ok = true;\n", encoding="utf-8"
            )
            (contract / "dist" / "site-document" / "index.d.ts").write_text(
                "export declare const ok: true;\n", encoding="utf-8"
            )
            (contract / "schema" / "site-document.format.json").write_text("{}\n", encoding="utf-8")
            (contract / "schema" / "site-document.schema.json").write_text("{}\n", encoding="utf-8")
            (contract / "conformance").mkdir(parents=True)
            (contract / "conformance" / "valid.example.json").write_text("{}\n", encoding="utf-8")
            (contract / "conformance" / "refusals.json").write_text("{}\n", encoding="utf-8")
            (contract / "data").mkdir(parents=True)
            (contract / "data" / "public_suffix_list.dat").write_text("com\n", encoding="utf-8")
            (root / "LICENSES").mkdir(parents=True)
            (root / "LICENSES" / "MPL-2.0.txt").write_text("MPL 2.0\n", encoding="utf-8")
            (root / "documents" / "fixtures").mkdir(parents=True)
            (root / "documents" / "FORMAT.md").write_text("# Format\n", encoding="utf-8")
            (root / "documents" / "example-forum.json").write_text("{}\n", encoding="utf-8")
            (root / "documents" / "fixtures" / "example-forum.html").write_text(
                "<article>fixture</article>\n", encoding="utf-8"
            )
            _git(root, "add", "-A")
            _git(root, "commit", "-q", "-m", "v2 site-document and documents")
            sha2 = _git(root, "rev-parse", "HEAD")

            out_v2 = Path(tmp) / "out-v2"
            code, out = run_release_publish(
                root, out_dir=out_v2, publish=False, main_ref="main", skip_build=True
            )
            self.assertEqual(code, 0, out)
            self.assertIn("PACKED v2.0.0", out)
            with tarfile.open(out_v2 / "unpolar-sites-v2.0.0.tgz", mode="r:gz") as tf:
                names = set(tf.getnames())
            self.assertIn("package/packages/contract/conformance/valid.example.json", names)
            self.assertIn("package/packages/contract/conformance/refusals.json", names)
            self.assertIn("package/packages/contract/data/public_suffix_list.dat", names)
            self.assertIn("package/LICENSES/MPL-2.0.txt", names)
            self.assertIn("package/documents/FORMAT.md", names)
            self.assertIn("package/documents/example-forum.json", names)
            self.assertFalse(any("fixtures" in n for n in names))

            # Tag v2.0.0 and verify a documents/-only edit triggers a v2.1.0 release.
            _git(root, "tag", "-a", "v2.0.0", "-m", "v2.0.0", sha2)
            (root / "documents" / "FORMAT.md").write_text("# Format updated\n", encoding="utf-8")
            _git(root, "add", "documents/FORMAT.md")
            _git(root, "commit", "-q", "-m", "update documents/FORMAT.md")
            plan = plan_release(root, main_ref="main")
            self.assertEqual(getattr(plan, "tag", None), ReleaseTag(2, 1))


if __name__ == "__main__":
    unittest.main()
