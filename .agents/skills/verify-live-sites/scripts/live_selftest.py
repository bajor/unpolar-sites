"""Disposable self-test suite for verify_live_sites.py (zero repository mutation)."""

from __future__ import annotations

import json
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any


def _sample_probe(
    filter_id: str,
    surface: str,
    url_host: str,
    *,
    mobile: bool,
    nonce: str,
    probe_sha: str,
    degraded: int = 0,
    leak: int = 0,
) -> dict[str, Any]:
    view = "home" if surface == "feed" else ("status" if filter_id == "plugin:x" else "permalink")
    return {
        "schema_version": 1,
        "filter_id": filter_id,
        "surface": surface,
        "nonce": nonce,
        "probe_sha256": probe_sha,
        "url_host": url_host,
        "runtime": {
            "user_agent_family": "safari-webkit",
            "is_mobile_ua": mobile,
            "has_touch_events": mobile,
            "max_touch_points": 5 if mobile else 0,
            "viewport_width": 820 if mobile else 1440,
            "viewport_height": 1180 if mobile else 900,
            "device_pixel_ratio": 2,
        },
        "match": {"kind": "Supported", "view": view},
        "discovery": {"kind": "Items", "item_count": 4},
        "summary": {
            "extracted_count": 4,
            "empty_text_count": 0,
            "comment_item_count": 2 if surface == "comments" else 0,
            "degraded_count": degraded,
            "degraded_reasons": {"missingText": degraded} if degraded else {},
            "author_chrome_leak_count": leak,
            "author_chrome_leak_signals": {"author_handle": leak} if leak else {},
            "anchors_degraded_count": 0,
            "revision_unstable_count": 0,
            "bounds_exceeded_count": 0,
            "canonical_identity_count": 4,
            "ephemeral_identity_count": 0,
        },
        "pass": degraded == 0 and leak == 0,
        "failures": [],
    }


def _fixture_git(rules: Any, repo: Path, *args: str) -> None:
    proc = rules.run_cmd(["git", "-c", "commit.gpgsign=false", "-c", "init.templateDir=", *args], repo)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")


def _make_valid_receipt(
    rules: Any,
    desc: Any,
    tree_sha: str,
    probe_sha: str,
    url_host: str,
    now: str,
) -> dict[str, Any]:
    return {
        "schema_version": rules.RECEIPT_SCHEMA_VERSION,
        "filter_id": desc.filter_id,
        "filter_tree_sha256": tree_sha,
        "expected_probe_sha256": probe_sha,
        "targets": {
            "desktop": {
                "device_class": "physical-mac",
                "is_simulator": False,
                "os_version": "26.5.2",
                "browser": "Safari 26.5.2",
                "surfaces": {
                    s: {
                        "verified_at_utc": now,
                        "probe": _sample_probe(
                            desc.filter_id, s, url_host, mobile=False, nonce=f"a{i:031x}", probe_sha=probe_sha
                        ),
                    }
                    for i, s in enumerate(desc.required_surfaces, start=1)
                },
            },
            "mobile": {
                "device_class": "physical-ipad",
                "product_type": "iPad15,3",
                "os_version": "27.2.1",
                "browser": "Mobile Safari",
                "is_simulator": False,
                "physical_device_verified": True,
                "simulators_booted_count": 0,
                "surfaces": {
                    s: {
                        "verified_at_utc": now,
                        "probe": _sample_probe(
                            desc.filter_id, s, url_host, mobile=True, nonce=f"c{i:031x}", probe_sha=probe_sha
                        ),
                    }
                    for i, s in enumerate(desc.required_surfaces, start=1)
                },
            },
        },
    }


def run_self_test(
    rules: Any,
    verify_filters_fn: Callable[..., tuple[list[str], list[dict[str, Any]]]],
    save_receipt_fn: Callable[[Path, dict[str, Any]], None],
    build_probe_fn: Callable[..., tuple[dict[str, Any] | None, str | None]],
    now_iso: str,
) -> int:
    """Run disposable positive and negative gate checks without touching repository state."""
    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="verify-live-sites-selftest-") as tmp:
        repo = Path(tmp) / "repo"
        proof_root = Path(tmp) / "proofs"
        repo.mkdir(parents=True)
        _fixture_git(rules, repo, "init", "-b", "main")
        _fixture_git(rules, repo, "config", "user.name", "SelfTest")
        _fixture_git(rules, repo, "config", "user.email", "selftest@unpolar.invalid")
        (repo / "packages/contract/src").mkdir(parents=True)
        (repo / "packages/contract/src/version.ts").write_text("export const CONTRACT_VERSION = 2;\n", encoding="utf-8")
        (repo / "packages/contract/dist/site-document").mkdir(parents=True)
        (repo / "packages/contract/dist/index.js").write_text(
            "export const EXTRACTION_BOUNDS = { maxChars: 1200, maxUtf8Bytes: 2400 };\n", encoding="utf-8"
        )
        (repo / "packages/contract/dist/site-document/index.js").write_text("export {};\n", encoding="utf-8")
        (repo / "plugins/x/src").mkdir(parents=True)
        (repo / "plugins/x/dist").mkdir(parents=True)
        (repo / "plugins/x/plugin.json").write_text(
            json.dumps({"schema": 1, "siteId": "x", "name": "X", "matches": ["https://x.com/*"], "reads": ["post text"]}) + "\n",
            encoding="utf-8",
        )
        (repo / "plugins/x/src/index.ts").write_text("export const v = 1;\n", encoding="utf-8")
        (repo / "plugins/x/dist/index.js").write_text("export function createXPlugin() { return {}; }\n", encoding="utf-8")
        _fixture_git(rules, repo, "add", "-A")
        _fixture_git(rules, repo, "commit", "-m", "init")
        _fixture_git(rules, repo, "update-ref", "refs/remotes/origin/main", "HEAD")

        (repo / "README.md").write_text("# docs\n", encoding="utf-8")
        _fixture_git(rules, repo, "add", "README.md")
        _fixture_git(rules, repo, "commit", "-m", "docs")
        changed, _, err = rules.detect_changed_filters(repo, base_ref="origin/main")
        if err or changed:
            errors.append(f"docs-only change should require 0 filters, got {changed} ({err})")

        (repo / "plugins/x/src/index.ts").write_text("export const v = 2;\n", encoding="utf-8")
        _fixture_git(rules, repo, "add", "plugins/x/src/index.ts")
        _fixture_git(rules, repo, "commit", "-m", "edit x")
        changed, _, _ = rules.detect_changed_filters(repo, base_ref="origin/main")
        miss_errs, _ = verify_filters_fn(repo, changed, ref="HEAD", max_age_days=7, proof_root=proof_root)
        if not miss_errs:
            errors.append("missing receipt must fail")

        desc = changed[0]
        sha = rules.compute_filter_tree_sha256(repo, desc, ref="HEAD")
        meta, build_err = build_probe_fn(repo, filter_id=desc.filter_id, surface="feed", nonce="0" * 32)
        if build_err or not meta:
            errors.append(f"probe build failed in selftest: {build_err}")
            probe_sha = "b" * 64
        else:
            probe_sha = str(meta["probe_sha256"])
        rec_file = rules.receipt_path_for(proof_root, desc.filter_id, sha)
        valid = _make_valid_receipt(rules, desc, sha, probe_sha, "x.com", now_iso)
        save_receipt_fn(rec_file, valid)
        pass_errs, _ = verify_filters_fn(repo, changed, ref="HEAD", max_age_days=7, proof_root=proof_root)
        if pass_errs:
            errors.append(f"valid receipt failed: {pass_errs}")

        sim = json.loads(json.dumps(valid))
        sim["targets"]["mobile"]["is_simulator"] = True
        if not rules.validate_receipt(sim, desc=desc, expected_tree_sha=sha, expected_probe_sha256=probe_sha):
            errors.append("simulator substitution must fail")

        wrong_view = json.loads(json.dumps(valid))
        wrong_view["targets"]["desktop"]["surfaces"]["thread"]["probe"]["match"]["view"] = "home"
        if not rules.validate_receipt(wrong_view, desc=desc, expected_tree_sha=sha, expected_probe_sha256=probe_sha):
            errors.append("home view masquerading as thread must fail")

        dup_nonce = json.loads(json.dumps(valid))
        dup_nonce["targets"]["mobile"]["surfaces"]["feed"]["probe"]["nonce"] = dup_nonce["targets"]["desktop"]["surfaces"]["feed"]["probe"]["nonce"]
        if not rules.validate_receipt(dup_nonce, desc=desc, expected_tree_sha=sha, expected_probe_sha256=probe_sha):
            errors.append("reused nonce across targets must fail")

        (repo / "plugins/x/src/index.ts").write_text("export const v = 3;\n", encoding="utf-8")
        _fixture_git(rules, repo, "add", "plugins/x/src/index.ts")
        _fixture_git(rules, repo, "commit", "-m", "edit x again")
        stale_errs, _ = verify_filters_fn(repo, changed, ref="HEAD", max_age_days=7, proof_root=proof_root)
        if not stale_errs:
            errors.append("1-byte edit must invalidate prior receipt")

    for item in errors:
        print(f"  [FAIL] {item}", file=sys.stderr)
    status = "PASS" if not errors else "FAIL"
    print(f"[self-test] {status} (cases=7, errors={len(errors)})")
    print(f"Overall: {status} (total_errors={len(errors)})")
    return 0 if not errors else 1
