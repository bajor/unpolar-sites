"""Deterministic @unpolar/sites tarball packing and immutable GitHub Release publishing (REL-02)."""

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .git_utils import run_git
from .plugin_schema import check_plugins
from .release_tags import (
    AlreadyTaggedPlan,
    DocsOnlySkipPlan,
    PublishPlan,
    ReleaseError,
    ReleasePlan,
    ReleaseTag,
    check_release_tags,
    list_remote_release_tags,
    plan_release,
)

VITEST_ACTIVE_CALL_RE = re.compile(
    r"""(?:^|[;\n])\s*(?:it|test|describe)(?:\.(?:concurrent|sequential))?(?:\.(?:each|for)\s*\([^)]*\))?\s*\(\s*(?P<q>["'`])(?P<title>(?:\\.|(?!(?P=q)).)*)(?P=q)"""
)
REQ_TAG_RE = re.compile(r"@(REQ-[A-Z0-9]+(?:-[A-Z0-9]+)*)")
CONTRACT_PKG_IMPORT_RE = re.compile(r"""(["'])@unpolar/sites-contract\1""")
CONTRACT_SUBPATH_IMPORT_RE = re.compile(r"""(["'])@unpolar/sites-contract/site-document\1""")
FORBIDDEN_PACK_SEGMENTS = frozenset({"tests", "fixtures", "node_modules", "__tests__"})


@dataclass(frozen=True)
class ReleaseArtifacts:
    """Built deterministic release artifacts ready for upload."""

    tag: ReleaseTag
    tarball_path: Path
    checksums_path: Path
    manifest_path: Path
    manifest: dict[str, Any]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def extract_req_tags(root: Path) -> list[str]:
    """Extract sorted unique REQ-* requirement tags from active Vitest tests."""
    found: set[str] = set()
    for pattern in ("packages/*/tests/**/*.test.ts", "plugins/*/tests/**/*.test.ts"):
        for test_file in sorted(root.glob(pattern)):
            if not test_file.is_file() or test_file.is_symlink():
                continue
            text = test_file.read_text(encoding="utf-8", errors="replace")
            for call_match in VITEST_ACTIVE_CALL_RE.finditer(text):
                for req_match in REQ_TAG_RE.finditer(call_match.group("title")):
                    found.add(req_match.group(1))
    return sorted(found)


def _commit_timestamp(root: Path, commit_sha: str) -> int:
    proc = run_git(root, ["show", "-s", "--format=%ct", commit_sha], check=False)
    if proc.returncode != 0:
        raise ReleaseError(f"REL-02: failed to read timestamp for commit {commit_sha}")
    return int(proc.stdout.decode("utf-8").strip())


def _copy_dist_tree(src_dist: Path, dst_dist: Path, *, rewrite_contract_import: bool) -> None:
    if not src_dist.is_dir():
        raise ReleaseError(f"REL-02: missing built dist directory '{src_dist}'")
    copied = 0
    for src_file in sorted(src_dist.rglob("*")):
        if not src_file.is_file() or src_file.is_symlink():
            continue
        rel = src_file.relative_to(src_dist)
        if any(part in FORBIDDEN_PACK_SEGMENTS for part in rel.parts):
            continue
        if rel.name.endswith((".test.js", ".test.d.ts", ".spec.js", ".spec.d.ts")):
            continue
        target = dst_dist / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if rewrite_contract_import and src_file.suffix in {".js", ".mjs", ".ts"}:
            depth = len(rel.parts)
            prefix = "../" * (depth + 2)
            rewritten = CONTRACT_SUBPATH_IMPORT_RE.sub(
                rf"\1{prefix}packages/contract/dist/site-document/index.js\1",
                src_file.read_text(encoding="utf-8"),
            )
            rewritten = CONTRACT_PKG_IMPORT_RE.sub(
                rf"\1{prefix}packages/contract/dist/index.js\1",
                rewritten,
            )
            target.write_text(rewritten, encoding="utf-8")
        else:
            shutil.copy2(src_file, target)
        copied += 1
    if copied == 0:
        raise ReleaseError(f"REL-02: built dist directory '{src_dist}' contains zero shipped files")


def _stage_plugins(root: Path, stage_dir: Path) -> tuple[list[dict[str, str]], dict[str, Any]]:
    plugin_errors = check_plugins(root)
    if plugin_errors:
        raise ReleaseError("\n".join(plugin_errors))
    plugins_dir = root / "plugins"
    if not plugins_dir.is_dir():
        return [], {}

    records: list[dict[str, str]] = []
    exports: dict[str, Any] = {}
    for plugin_dir in sorted(p for p in plugins_dir.iterdir() if p.is_dir()):
        manifest_bytes = (plugin_dir / "plugin.json").read_bytes()
        manifest_data = json.loads(manifest_bytes.decode("utf-8"))
        site_id = str(manifest_data["siteId"])
        plugin_slug = plugin_dir.name
        dst_plugin = stage_dir / "plugins" / plugin_slug
        dst_plugin.mkdir(parents=True, exist_ok=True)
        (dst_plugin / "plugin.json").write_bytes(manifest_bytes)
        _copy_dist_tree(plugin_dir / "dist", dst_plugin / "dist", rewrite_contract_import=True)

        records.append(
            {
                "site_id": site_id,
                "manifest_path": f"plugins/{plugin_slug}/plugin.json",
                "manifest_sha256": _sha256_bytes(manifest_bytes),
            }
        )
        exports[f"./plugins/{plugin_slug}/plugin.json"] = f"./plugins/{plugin_slug}/plugin.json"
        if (dst_plugin / "dist" / "index.js").is_file():
            exports[f"./plugins/{plugin_slug}"] = {
                "types": f"./plugins/{plugin_slug}/dist/index.d.ts",
                "import": f"./plugins/{plugin_slug}/dist/index.js",
            }
    records.sort(key=lambda item: item["site_id"])
    return records, exports


def _copy_root_and_contract_assets(root: Path, stage_dir: Path) -> tuple[bool, list[str]]:
    for required_name in ("LICENSE", "NOTICE", "README.md"):
        src_file = root / required_name
        if not src_file.is_file():
            raise ReleaseError(f"REL-02: required release file '{required_name}' is missing")
        shutil.copy2(src_file, stage_dir / required_name)

    contract_src = root / "packages" / "contract"
    contract_dst = stage_dir / "packages" / "contract"
    contract_dst.mkdir(parents=True, exist_ok=True)
    _copy_dist_tree(contract_src / "dist", contract_dst / "dist", rewrite_contract_import=False)
    for rel_item in ("VERSION", "schema/plugin.schema.json", "README.md"):
        src_item = contract_src / rel_item
        if not src_item.is_file():
            raise ReleaseError(
                f"REL-02: required contract asset 'packages/contract/{rel_item}' is missing"
            )
        dst_item = contract_dst / rel_item
        dst_item.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_item, dst_item)

    v2_assets = (
        "schema/site-document.format.json",
        "schema/site-document.schema.json",
        "conformance/valid.example.json",
        "conformance/refusals.json",
        "data/public_suffix_list.dat",
    )
    has_site_document = (contract_src / "schema" / "site-document.format.json").is_file()
    if has_site_document:
        for rel_item in v2_assets:
            src_item = contract_src / rel_item
            if not src_item.is_file():
                raise ReleaseError(
                    f"REL-02: required contract asset 'packages/contract/{rel_item}' is missing"
                )
            dst_item = contract_dst / rel_item
            dst_item.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_item, dst_item)
        mpl_src = root / "LICENSES" / "MPL-2.0.txt"
        if not mpl_src.is_file():
            raise ReleaseError("REL-02: required license text 'LICENSES/MPL-2.0.txt' is missing")
        mpl_dst = stage_dir / "LICENSES" / "MPL-2.0.txt"
        mpl_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(mpl_src, mpl_dst)

    docs_src = root / "documents"
    staged_docs: list[str] = []
    if docs_src.is_dir():
        docs_dst = stage_dir / "documents"
        docs_dst.mkdir(parents=True, exist_ok=True)
        format_md = docs_src / "FORMAT.md"
        if not format_md.is_file():
            raise ReleaseError("REL-02: documents/ is missing required FORMAT.md")
        shutil.copy2(format_md, docs_dst / "FORMAT.md")
        staged_docs.append("FORMAT.md")
        for doc_file in sorted(docs_src.glob("*.json")):
            if doc_file.is_file() and not doc_file.is_symlink():
                shutil.copy2(doc_file, docs_dst / doc_file.name)
                staged_docs.append(doc_file.name)
        if not any(name.endswith(".json") for name in staged_docs):
            raise ReleaseError("REL-02: documents/ must contain at least one validated .json document")
    return has_site_document, staged_docs


def _stage_site_document_engine(root: Path, stage_dir: Path) -> bool:
    engine_src = root / "packages" / "site-document-engine"
    if not engine_src.is_dir():
        return False
    engine_dst = stage_dir / "packages" / "site-document-engine"
    engine_dst.mkdir(parents=True, exist_ok=True)
    _copy_dist_tree(engine_src / "dist", engine_dst / "dist", rewrite_contract_import=True)
    return True


def _write_staged_manifests(
    stage_dir: Path,
    plan: PublishPlan,
    plugin_records: list[dict[str, str]],
    plugin_exports: dict[str, Any],
    req_tags: list[str],
    has_site_document: bool,
    staged_docs: list[str],
    has_engine: bool,
) -> None:
    contract_entry = {
        "types": "./packages/contract/dist/index.d.ts",
        "import": "./packages/contract/dist/index.js",
    }
    exports: dict[str, Any] = {
        ".": contract_entry,
        "./contract": contract_entry,
        "./contract/schema/plugin.schema.json": "./packages/contract/schema/plugin.schema.json",
        "./contract/VERSION": "./packages/contract/VERSION",
        "./release.json": "./release.json",
        **plugin_exports,
    }
    files_list = ["LICENSE", "NOTICE", "README.md", "release.json", "packages/contract"]
    if has_site_document:
        exports["./site-document"] = {
            "types": "./packages/contract/dist/site-document/index.d.ts",
            "import": "./packages/contract/dist/site-document/index.js",
        }
        exports["./contract/schema/site-document.format.json"] = (
            "./packages/contract/schema/site-document.format.json"
        )
        exports["./contract/schema/site-document.schema.json"] = (
            "./packages/contract/schema/site-document.schema.json"
        )
        exports["./contract/conformance/valid.example.json"] = (
            "./packages/contract/conformance/valid.example.json"
        )
        exports["./contract/conformance/refusals.json"] = (
            "./packages/contract/conformance/refusals.json"
        )
        exports["./contract/data/public_suffix_list.dat"] = (
            "./packages/contract/data/public_suffix_list.dat"
        )
        files_list.append("LICENSES/MPL-2.0.txt")
    if staged_docs:
        files_list.append("documents")
        for doc_name in staged_docs:
            exports[f"./documents/{doc_name}"] = f"./documents/{doc_name}"
    if has_engine:
        files_list.append("packages/site-document-engine")
        exports["./site-document-engine"] = {
            "types": "./packages/site-document-engine/dist/index.d.ts",
            "import": "./packages/site-document-engine/dist/index.js",
        }
    if plugin_records:
        files_list.append("plugins")

    package_json = {
        "name": "@unpolar/sites",
        "version": plan.tag.semver,
        "description": "Versioned SitePlugin contract and bundled site plugins",
        "license": "Apache-2.0",
        "type": "module",
        "main": "./packages/contract/dist/index.js",
        "types": "./packages/contract/dist/index.d.ts",
        "exports": exports,
        "files": files_list,
    }
    (stage_dir / "package.json").write_text(
        json.dumps(package_json, indent=2) + "\n", encoding="utf-8"
    )

    embedded_manifest = {
        "schema_version": 1,
        "tag": plan.tag.name,
        "commit_sha": plan.commit_sha,
        "contract_version": plan.contract_version,
        "plugins": plugin_records,
        "req_tags": req_tags,
    }
    (stage_dir / "release.json").write_text(
        json.dumps(embedded_manifest, indent=2) + "\n", encoding="utf-8"
    )


def _validate_packed_entry(norm_name: str, payload: bytes) -> None:
    parts = Path(norm_name).parts
    if any(part in FORBIDDEN_PACK_SEGMENTS for part in parts):
        raise ReleaseError(f"REL-02: packed tarball contains forbidden path '{norm_name}'")
    if norm_name.endswith((".test.ts", ".test.js", ".spec.ts", ".spec.js")):
        raise ReleaseError(f"REL-02: packed tarball contains test file '{norm_name}'")
    if norm_name == "package/package.json":
        pkg_doc = json.loads(payload.decode("utf-8"))
        if pkg_doc.get("devDependencies"):
            raise ReleaseError("REL-02: packed package.json must exclude devDependencies")
    if (
        (
            norm_name.startswith("package/plugins/")
            or norm_name.startswith("package/packages/site-document-engine/")
        )
        and norm_name.endswith((".js", ".mjs", ".d.ts"))
        and "@unpolar/sites-contract" in payload.decode("utf-8", errors="replace")
    ):
        raise ReleaseError(
            f"REL-02: packed package file '{norm_name}' contains unresolved @unpolar/sites-contract import"
        )


def _canonicalize_tarball(raw_tgz: Path, dest_tgz: Path, *, timestamp: int) -> None:
    """Verify packed contents and rewrite tar/gzip headers deterministically."""
    entries: list[tuple[str, bytes]] = []
    with tarfile.open(raw_tgz, mode="r:gz") as src_tar:
        for member in src_tar.getmembers():
            if not member.isfile():
                continue
            norm_name = member.name.removeprefix("./")
            extracted = src_tar.extractfile(member)
            if extracted is None:
                continue
            payload = extracted.read()
            _validate_packed_entry(norm_name, payload)
            entries.append((norm_name, payload))

    entries.sort(key=lambda item: item[0])
    if not entries:
        raise ReleaseError("REL-02: packed tarball is empty")

    dest_tgz.parent.mkdir(parents=True, exist_ok=True)
    with (
        dest_tgz.open("wb") as raw_out,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw_out, compresslevel=9, mtime=0) as gz,
        tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as dst_tar,
    ):
        for name, payload in entries:
            info = tarfile.TarInfo(name=name)
            info.size = len(payload)
            info.mode = 0o644
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            info.mtime = timestamp
            dst_tar.addfile(info, io.BytesIO(payload))


def build_release_artifacts(
    root: Path,
    plan: PublishPlan,
    out_dir: Path,
    *,
    skip_build: bool = False,
) -> ReleaseArtifacts:
    """Build deterministic tarball, SHA256SUMS, and release.json for a planned release."""
    if not skip_build:
        build_proc = subprocess.run(
            ["pnpm", "run", "build"], cwd=root, capture_output=True, text=True, check=False
        )
        if build_proc.returncode != 0:
            detail = (build_proc.stdout + "\n" + build_proc.stderr).strip()
            raise ReleaseError(f"REL-02: pnpm run build failed:\n{detail}")

    req_tags = extract_req_tags(root)
    timestamp = _commit_timestamp(root, plan.commit_sha)
    out_dir.mkdir(parents=True, exist_ok=True)
    tarball_path = out_dir / plan.tag.tarball_name

    with tempfile.TemporaryDirectory(prefix="sites-release-pack-") as tmp:
        stage_dir = Path(tmp) / "stage"
        pack_dir = Path(tmp) / "pack"
        stage_dir.mkdir()
        pack_dir.mkdir()

        has_site_document, staged_docs = _copy_root_and_contract_assets(root, stage_dir)
        has_engine = _stage_site_document_engine(root, stage_dir)
        plugin_records, plugin_exports = _stage_plugins(root, stage_dir)
        _write_staged_manifests(
            stage_dir,
            plan,
            plugin_records,
            plugin_exports,
            req_tags,
            has_site_document,
            staged_docs,
            has_engine,
        )

        pack_proc = subprocess.run(
            ["pnpm", "pack", "--pack-destination", str(pack_dir)],
            cwd=stage_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        if pack_proc.returncode != 0:
            detail = (pack_proc.stdout + "\n" + pack_proc.stderr).strip()
            raise ReleaseError(f"REL-02: pnpm pack failed:\n{detail}")
        packed_files = sorted(pack_dir.glob("*.tgz"))
        if len(packed_files) != 1:
            raise ReleaseError(f"REL-02: expected 1 packed tarball, found {len(packed_files)}")
        _canonicalize_tarball(packed_files[0], tarball_path, timestamp=timestamp)

    tarball_bytes = tarball_path.read_bytes()
    sri_sha512 = f"sha512-{base64.b64encode(hashlib.sha512(tarball_bytes).digest()).decode('ascii')}"
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "tag": plan.tag.name,
        "commit_sha": plan.commit_sha,
        "contract_version": plan.contract_version,
        "plugins": plugin_records,
        "tarball": plan.tag.tarball_name,
        "tarball_sha256": _sha256_bytes(tarball_bytes),
        "tarball_sri_sha512": sri_sha512,
        "req_tags": req_tags,
    }
    manifest_bytes = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
    manifest_path = out_dir / "release.json"
    manifest_path.write_bytes(manifest_bytes)

    checksums_text = (
        f"{_sha256_bytes(manifest_bytes)}  {manifest_path.name}\n"
        f"{manifest['tarball_sha256']}  {tarball_path.name}\n"
    )
    checksums_path = out_dir / "SHA256SUMS"
    checksums_path.write_text(checksums_text, encoding="utf-8")
    return ReleaseArtifacts(
        tag=plan.tag,
        tarball_path=tarball_path,
        checksums_path=checksums_path,
        manifest_path=manifest_path,
        manifest=manifest,
    )


def _list_published_github_releases(root: Path) -> set[ReleaseTag]:
    proc = subprocess.run(
        ["gh", "release", "list", "--limit", "1000", "--json", "tagName"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stdout + "\n" + proc.stderr).strip()
        raise ReleaseError(f"REL-02: failed to list GitHub Releases: {detail}")
    raw_items = json.loads(proc.stdout or "[]")
    published: set[ReleaseTag] = set()
    for item in raw_items:
        parsed = ReleaseTag.parse(str(item.get("tagName", "")))
        if parsed is not None:
            published.add(parsed)
    return published


def _inspect_github_release_assets(root: Path, tag_name: str) -> set[str] | None:
    proc = subprocess.run(
        ["gh", "release", "view", tag_name, "--json", "assets"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        combined = f"{proc.stdout}\n{proc.stderr}".lower()
        if "release not found" in combined:
            return None
        raise ReleaseError(f"REL-02: failed to inspect GitHub Release '{tag_name}': {combined.strip()}")
    payload = json.loads(proc.stdout or "{}")
    return {str(asset.get("name", "")) for asset in payload.get("assets", [])}


def _expected_release_assets(tag: ReleaseTag) -> set[str]:
    return {tag.tarball_name, "SHA256SUMS", "release.json"}


def _verify_published_releases_immutability(
    root: Path,
    *,
    candidate: ReleaseTag | None,
    recovering_tag: ReleaseTag | None = None,
) -> set[ReleaseTag]:
    published = _list_published_github_releases(root)
    remote_tags, remote_errors = list_remote_release_tags(root)
    if remote_errors:
        raise ReleaseError("\n".join(remote_errors))
    for rel_tag in sorted(published):
        if rel_tag not in remote_tags:
            raise ReleaseError(
                f"REL-02: release tag '{rel_tag.name}' has a GitHub Release but was deleted from git; refusing reuse"
            )
    for git_tag in sorted(remote_tags):
        if git_tag == recovering_tag:
            continue
        assets = _inspect_github_release_assets(root, git_tag.name)
        if assets is None:
            raise ReleaseError(
                f"REL-02: remote git tag '{git_tag.name}' has no GitHub Release; resolve orphaned tag before continuing"
            )
        missing = sorted(_expected_release_assets(git_tag) - assets)
        if missing:
            raise ReleaseError(
                f"REL-02: GitHub Release '{git_tag.name}' is missing required assets: {', '.join(missing)}"
            )
    if candidate is not None and candidate in published:
        raise ReleaseError(
            f"REL-02: GitHub Release '{candidate.name}' already exists; refusing overwrite or reuse"
        )
    return published


def _push_release_tag(root: Path, tag_name: str, commit_sha: str) -> None:
    tag_proc = run_git(
        root,
        [
            "-c",
            "user.name=github-actions[bot]",
            "-c",
            "user.email=github-actions[bot]@users.noreply.github.com",
            "tag",
            "-a",
            tag_name,
            "-m",
            f"Release @unpolar/sites {tag_name}",
            commit_sha,
        ],
        check=False,
    )
    if tag_proc.returncode != 0:
        detail = tag_proc.stderr.decode("utf-8", "replace").strip()
        raise ReleaseError(f"REL-02: failed to create tag '{tag_name}': {detail}")

    push_proc = run_git(root, ["push", "origin", f"refs/tags/{tag_name}"], check=False)
    if push_proc.returncode != 0:
        detail = push_proc.stderr.decode("utf-8", "replace").strip()
        raise ReleaseError(f"REL-02: failed to push tag '{tag_name}' to 'origin': {detail}")


def _create_github_release(root: Path, artifacts: ReleaseArtifacts) -> None:
    tag_name = artifacts.tag.name
    commit_sha = str(artifacts.manifest["commit_sha"])
    notes = (
        f"Immutable `@unpolar/sites` release `{tag_name}`.\n\n"
        f"- Commit: `{commit_sha}`\n"
        f"- Contract version: `{artifacts.manifest['contract_version']}`\n"
        f"- Tarball SHA-256: `{artifacts.manifest['tarball_sha256']}`\n"
        f"- Tarball SRI: `{artifacts.manifest['tarball_sri_sha512']}`\n"
    )
    gh_proc = subprocess.run(
        [
            "gh",
            "release",
            "create",
            tag_name,
            str(artifacts.tarball_path),
            str(artifacts.checksums_path),
            str(artifacts.manifest_path),
            "--verify-tag",
            "--title",
            f"@unpolar/sites {tag_name}",
            "--notes",
            notes,
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if gh_proc.returncode != 0:
        detail = (gh_proc.stdout + "\n" + gh_proc.stderr).strip()
        raise ReleaseError(f"REL-02: gh release create '{tag_name}' failed:\n{detail}")


def _complete_already_tagged_release(
    root: Path,
    plan: AlreadyTaggedPlan,
    out_dir: Path,
    *,
    skip_build: bool,
) -> tuple[int, str]:
    tag = plan.tag
    existing_assets = _inspect_github_release_assets(root, tag.name)
    if existing_assets is not None:
        missing = sorted(_expected_release_assets(tag) - existing_assets)
        if missing:
            raise ReleaseError(
                f"REL-02: existing GitHub Release '{tag.name}' is missing required assets: {', '.join(missing)}"
            )
        return 0, f"release-publish: SKIP (skip_already_tagged: {plan.reason})"

    recovery_plan = PublishPlan(
        commit_sha=plan.commit_sha,
        contract_version=plan.contract_version,
        tag=tag,
        reason=f"complete GitHub Release for existing tag {tag.name}",
    )
    artifacts = build_release_artifacts(root, recovery_plan, out_dir, skip_build=skip_build)
    _create_github_release(root, artifacts)
    return (
        0,
        f"release-publish: PUBLISHED {artifacts.tag.name} (recovered missing release; sha256={artifacts.manifest['tarball_sha256']})",
    )


def _fetch_bytes_with_retry(url: str, *, attempts: int = 5, delay_s: float = 3.0) -> bytes:
    last_err: Exception | None = None
    for idx in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                return resp.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_err = exc
            if idx + 1 < attempts:
                time.sleep(delay_s)
    raise ReleaseError(f"REL-02: failed to download '{url}' without credentials: {last_err}")


def verify_published_release(
    manifest_path: Path,
    *,
    base_url: str = "https://github.com/bajor/unpolar-sites/releases/download",
) -> tuple[int, str]:
    """Qualify a published release tarball via clean unauthenticated pnpm --frozen-lockfile install."""
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        tag = str(manifest["tag"])
        tarball = str(manifest["tarball"])
        expected_sha256 = str(manifest["tarball_sha256"])
        expected_sri = str(manifest["tarball_sri_sha512"])
        expected_contract = int(manifest["contract_version"])
        expected_reqs = list(manifest["req_tags"])

        release_base = f"{base_url.rstrip('/')}/{tag}"
        tarball_url = f"{release_base}/{tarball}"
        checksums_bytes = _fetch_bytes_with_retry(f"{release_base}/SHA256SUMS")
        tarball_bytes = _fetch_bytes_with_retry(tarball_url)

        actual_sha256 = _sha256_bytes(tarball_bytes)
        if actual_sha256 != expected_sha256:
            raise ReleaseError(
                f"REL-02: downloaded tarball SHA-256 mismatch ({actual_sha256} != {expected_sha256})"
            )
        expected_sum_line = f"{expected_sha256}  {tarball}"
        if expected_sum_line not in checksums_bytes.decode("utf-8", errors="replace"):
            raise ReleaseError(f"REL-02: SHA256SUMS missing expected entry '{expected_sum_line}'")

        with tempfile.TemporaryDirectory(prefix="sites-release-qualify-") as tmp:
            tmp_path = Path(tmp)
            consumer_dir = tmp_path / "consumer"
            clean_home = tmp_path / "home"
            clean_cache = tmp_path / "cache"
            consumer_dir.mkdir()
            clean_home.mkdir()
            clean_cache.mkdir()

            pkg_json = {
                "name": "release-qualification",
                "version": "1.0.0",
                "private": True,
                "type": "module",
                "dependencies": {"@unpolar/sites": tarball_url},
            }
            (consumer_dir / "package.json").write_text(
                json.dumps(pkg_json, indent=2) + "\n", encoding="utf-8"
            )
            clean_env = {
                "PATH": os.environ.get("PATH", ""),
                "HOME": str(clean_home),
                "XDG_CACHE_HOME": str(clean_cache),
            }
            lock_proc = subprocess.run(
                ["pnpm", "install", "--ignore-scripts"],
                cwd=consumer_dir,
                env=clean_env,
                capture_output=True,
                text=True,
                check=False,
            )
            if lock_proc.returncode != 0:
                raise ReleaseError(
                    f"REL-02: pnpm install failed:\n{lock_proc.stdout}\n{lock_proc.stderr}"
                )

            lock_text = (consumer_dir / "pnpm-lock.yaml").read_text(encoding="utf-8")
            if "entire://" in lock_text:
                raise ReleaseError("OSS-01: pnpm-lock.yaml must not contain entire:// URLs")
            if expected_sri not in lock_text:
                raise ReleaseError(f"REL-02: pnpm-lock.yaml missing expected SRI '{expected_sri}'")

            shutil.rmtree(consumer_dir / "node_modules")
            frozen_proc = subprocess.run(
                ["pnpm", "install", "--frozen-lockfile", "--ignore-scripts"],
                cwd=consumer_dir,
                env=clean_env,
                capture_output=True,
                text=True,
                check=False,
            )
            if frozen_proc.returncode != 0:
                raise ReleaseError(
                    f"REL-02: pnpm install --frozen-lockfile failed:\n{frozen_proc.stdout}\n{frozen_proc.stderr}"
                )

            probe = (
                'import { CONTRACT_VERSION, boundExtractedText } from "@unpolar/sites"; '
                'console.log(JSON.stringify({ v: CONTRACT_VERSION, ok: typeof boundExtractedText === "function" }));'
            )
            node_proc = subprocess.run(
                ["node", "--input-type=module", "-e", probe],
                cwd=consumer_dir,
                env=clean_env,
                capture_output=True,
                text=True,
                check=False,
            )
            if node_proc.returncode != 0:
                raise ReleaseError(
                    f"REL-02: @unpolar/sites import check failed:\n{node_proc.stdout}\n{node_proc.stderr}"
                )
            loaded = json.loads(node_proc.stdout.strip())
            if loaded.get("v") != expected_contract or loaded.get("ok") is not True:
                raise ReleaseError(f"REL-02: unexpected @unpolar/sites export probe: {loaded}")

            installed_manifest = json.loads(
                (consumer_dir / "node_modules" / "@unpolar" / "sites" / "release.json").read_text(
                    encoding="utf-8"
                )
            )
            if installed_manifest.get("req_tags") != expected_reqs:
                raise ReleaseError("REL-02: installed release.json req_tags mismatch")

        return 0, f"verify-published-release: PASS ({tag}, sha256={actual_sha256}, sri={expected_sri})"
    except (ReleaseError, OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
        return 1, str(exc)


def run_release_publish(
    root: Path,
    *,
    out_dir: Path,
    publish: bool = False,
    main_ref: str | None = None,
    skip_build: bool = False,
) -> tuple[int, str]:
    """Execute the REL-02 release pipeline (dry-run by default; tags + publishes when publish=True)."""
    try:
        plan = plan_release(root, main_ref=main_ref, verify_remote=publish)
        if isinstance(plan, DocsOnlySkipPlan):
            if publish:
                _verify_published_releases_immutability(root, candidate=None)
            return 0, f"release-publish: SKIP (skip_docs_only: {plan.reason})"

        if isinstance(plan, AlreadyTaggedPlan):
            if publish:
                _verify_published_releases_immutability(
                    root, candidate=None, recovering_tag=plan.tag
                )
                return _complete_already_tagged_release(root, plan, out_dir, skip_build=skip_build)
            return 0, f"release-publish: SKIP (skip_already_tagged: {plan.reason})"

        if publish:
            _verify_published_releases_immutability(root, candidate=plan.tag)
        artifacts = build_release_artifacts(root, plan, out_dir, skip_build=skip_build)
        if publish:
            _push_release_tag(root, artifacts.tag.name, plan.commit_sha)
            _create_github_release(root, artifacts)
            return (
                0,
                f"release-publish: PUBLISHED {artifacts.tag.name} (sha256={artifacts.manifest['tarball_sha256']})",
            )
        return (
            0,
            f"release-publish: PACKED {artifacts.tag.name} (sha256={artifacts.manifest['tarball_sha256']}, out={out_dir.as_posix()})",
        )
    except ReleaseError as exc:
        return 1, str(exc)


__all__ = [
    "AlreadyTaggedPlan",
    "DocsOnlySkipPlan",
    "PublishPlan",
    "ReleaseArtifacts",
    "ReleaseError",
    "ReleasePlan",
    "ReleaseTag",
    "build_release_artifacts",
    "check_release_tags",
    "extract_req_tags",
    "plan_release",
    "run_release_publish",
    "verify_published_release",
]
