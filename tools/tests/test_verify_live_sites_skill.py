"""Unit and behavioral tests for verify-live-sites skill and mandatory pre-push gate (LIVE-01)."""

from __future__ import annotations

import datetime as dt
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
SKILL_REL_DIR = ".agents/skills/verify-live-sites"
SKILL_MD = REPO_ROOT / SKILL_REL_DIR / "SKILL.md"
FEATURES_DIR = REPO_ROOT / SKILL_REL_DIR / "features"
SCRIPT_PATH = REPO_ROOT / SKILL_REL_DIR / "scripts/verify_live_sites.py"
BUILDER_PATH = REPO_ROOT / SKILL_REL_DIR / "scripts/live_probe_builder.mjs"

SCRUBBED_GIT_ENV_VARS: tuple[str, ...] = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
)


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for var in SCRUBBED_GIT_ENV_VARS:
        env.pop(var, None)
    if extra:
        env.update(extra)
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


def _run_verifier(
    *args: str,
    cwd: Path = REPO_ROOT,
    proof_dir: Path | None = None,
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    extra = {"UNPOLAR_LIVE_PROOF_DIR": str(proof_dir)} if proof_dir is not None else None
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *args],
        cwd=cwd,
        env=_clean_env(extra),
        input=stdin_text,
        capture_output=True,
        text=True,
        check=False,
    )


def _init_fixture_repo(root: Path, *, with_dist: bool = True) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for cmd in (
        ("init", "-b", "main"),
        ("config", "user.name", "Fixture"),
        ("config", "user.email", "fixture@unpolar.invalid"),
    ):
        assert _git(root, *cmd).returncode == 0

    files = {
        "packages/contract/src/version.ts": "export const CONTRACT_VERSION = 2 as const;\n",
        "packages/contract/src/bounds.ts": "export const EXTRACTION_BOUNDS = { maxChars: 1200, maxUtf8Bytes: 2400 };\n",
        "packages/contract/src/site-document/index.ts": "export const fmt = 1;\n",
        "packages/contract/data/public_suffix_list.dat": "com\norg\n",
        "packages/site-document-engine/src/index.ts": "export const engine = 1;\n",
        "plugins/x/plugin.json": json.dumps(
            {
                "schema": 1,
                "siteId": "x",
                "name": "X",
                "matches": ["https://x.com/*", "https://mobile.x.com/*"],
                "reads": ["post text"],
            }
        )
        + "\n",
        "plugins/x/src/index.ts": "export const x = 1;\n",
        "plugins/instagram/plugin.json": json.dumps(
            {
                "schema": 1,
                "siteId": "instagram",
                "name": "Instagram",
                "matches": ["https://www.instagram.com/*"],
                "reads": ["post captions", "post comments"],
            }
        )
        + "\n",
        "plugins/instagram/src/index.ts": "export const ig = 1;\n",
        "documents/example-forum.json": json.dumps(
            {
                "format": 1,
                "name": "Example Forum",
                "matches": ["https://forum.example.com/*"],
                "items": [{"container": "article.post", "text": ["p.body"]}],
            }
        )
        + "\n",
    }
    if with_dist:
        files.update(
            {
                "packages/contract/dist/index.js": (
                    "export const EXTRACTION_BOUNDS = { maxChars: 1200, maxUtf8Bytes: 2400 };\n"
                ),
                "packages/contract/dist/site-document/index.js": (
                    "export function parsePublicSuffixList() { return {}; }\n"
                ),
                "packages/site-document-engine/dist/index.js": (
                    "export function createSiteDocumentEngine() { return { ok: true, plugin: {} }; }\n"
                ),
                "plugins/x/dist/index.js": "export function createXPlugin() { return {}; }\n",
                "plugins/instagram/dist/index.js": "export function createInstagramPlugin() { return {}; }\n",
            }
        )
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    assert _git(root, "add", "-A").returncode == 0
    assert _git(root, "commit", "-m", "init").returncode == 0
    assert _git(root, "update-ref", "refs/remotes/origin/main", "HEAD").returncode == 0
    return root


def _expected_view(filter_id: str, surface: str) -> str:
    if filter_id == "plugin:x":
        return "home" if surface == "feed" else "status"
    if filter_id == "plugin:instagram":
        return "home" if surface == "feed" else "permalink"
    return "imported"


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
) -> dict[str, object]:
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
        "match": {"kind": "Supported", "view": _expected_view(filter_id, surface)},
        "discovery": {"kind": "Items", "item_count": 3},
        "summary": {
            "extracted_count": 3,
            "empty_text_count": 0,
            "comment_item_count": 2 if surface == "comments" else 0,
            "degraded_count": degraded,
            "degraded_reasons": {},
            "author_chrome_leak_count": leak,
            "author_chrome_leak_signals": {},
            "anchors_degraded_count": 0,
            "revision_unstable_count": 0,
            "bounds_exceeded_count": 0,
            "canonical_identity_count": 3,
            "ephemeral_identity_count": 0,
        },
        "pass": degraded == 0 and leak == 0,
        "failures": [],
    }


def _write_receipt(
    proof_dir: Path,
    *,
    filter_id: str,
    tree_sha: str,
    probe_sha: str,
    url_host: str,
    surfaces: tuple[str, ...],
    verified_at: str | None = None,
    mutator: object = None,
) -> Path:
    now = verified_at or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    receipt: dict[str, object] = {
        "schema_version": 1,
        "filter_id": filter_id,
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
                            filter_id, s, url_host, mobile=False, nonce=f"a{i:031x}", probe_sha=probe_sha
                        ),
                    }
                    for i, s in enumerate(surfaces, start=1)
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
                            filter_id, s, url_host, mobile=True, nonce=f"c{i:031x}", probe_sha=probe_sha
                        ),
                    }
                    for i, s in enumerate(surfaces, start=1)
                },
            },
        },
    }
    if callable(mutator):
        mutator(receipt)
    safe_key = filter_id.replace(":", "_")
    dest = proof_dir / safe_key / f"{tree_sha}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return dest


def _compute_probe_sha(repo: Path, filter_id: str) -> str:
    _ensure_dist_built()
    proc = subprocess.run(
        [
            "node",
            str(BUILDER_PATH),
            "--repo-root",
            str(repo),
            "--filter",
            filter_id,
            "--surface",
            "page",
            "--nonce",
            "0" * 32,
        ],
        cwd=REPO_ROOT,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"probe hash build failed: {proc.stdout}\n{proc.stderr}"
    return str(json.loads(proc.stdout)["probe_sha256"])


def _compute_tree_sha(repo: Path, filter_id: str, ref: str = "HEAD") -> str:
    sys.path.insert(0, str(SCRIPT_PATH.parent))
    try:
        import live_rules

        filters = live_rules.discover_filters(repo, ref=ref)
        return live_rules.compute_filter_tree_sha256(repo, filters[filter_id], ref=ref)
    finally:
        sys.path.pop(0)


def _ensure_dist_built() -> None:
    required = (
        REPO_ROOT / "packages/contract/dist/index.js",
        REPO_ROOT / "packages/contract/dist/site-document/index.js",
        REPO_ROOT / "packages/site-document-engine/dist/index.js",
        REPO_ROOT / "plugins/x/dist/index.js",
        REPO_ROOT / "plugins/instagram/dist/index.js",
    )
    if all(p.is_file() for p in required):
        return
    proc = subprocess.run(
        ["pnpm", "run", "build"],
        cwd=REPO_ROOT,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"pnpm run build failed: {proc.stdout}\n{proc.stderr}"


class VerifyLiveSitesSkillTests(unittest.TestCase):
    """Verify live-sites skill layout, mandatory pre-push gate, and probe execution."""

    def test_skill_layout_protection_and_hook_wiring(self) -> None:
        self.assertTrue(SKILL_MD.is_file(), "SKILL.md must exist")
        for script in (SCRIPT_PATH, BUILDER_PATH):
            self.assertTrue(script.is_file(), f"{script.name} must exist")
            self.assertTrue(bool(script.stat().st_mode & stat.S_IXUSR), f"{script.name} must be executable")

        skill_text = SKILL_MD.read_text(encoding="utf-8")
        self.assertIn("name: verify-live-sites", skill_text)
        for heading in ("## Launch", "## Doctor", "## Drive", "## Evidence", "## Cleanup", "## Helpers"):
            self.assertIn(heading, skill_text)

        self.assertTrue((FEATURES_DIR / "README.md").is_file())
        feature_files = sorted(p for p in FEATURES_DIR.glob("*.md") if p.name != "README.md")
        self.assertEqual(len(feature_files), 4)
        for feat in feature_files:
            text = feat.read_text(encoding="utf-8")
            for h2 in (
                "## Sub-features",
                "## How to get to it (user POV)",
                "## Driving it with `verify_live_sites.py`",
                "## Gotchas",
            ):
                self.assertIn(h2, text, f"{feat.name} missing '{h2}'")

        patterns, errs = load_protected_paths(REPO_ROOT)
        self.assertEqual(errs, [])
        self.assertTrue(
            any(match_glob(f"{SKILL_REL_DIR}/scripts/verify_live_sites.py", pat) for pat in patterns)
        )
        self.assertIn("verify-live-sites", (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn("verify_live_sites.py", (REPO_ROOT / "Makefile").read_text(encoding="utf-8"))
        pre_push_text = (REPO_ROOT / ".githooks/pre-push").read_text(encoding="utf-8")
        self.assertIn("verify_live_sites.py", pre_push_text)
        self.assertIn("--stdin-ref-updates", pre_push_text)

    def test_pre_push_passes_for_docs_only_and_synthetic_example_document(self) -> None:
        with tempfile.TemporaryDirectory(prefix="t-live-docs-") as tmp:
            repo = _init_fixture_repo(Path(tmp) / "repo")
            proof_dir = Path(tmp) / "proofs"
            (repo / "README.md").write_text("# docs\n", encoding="utf-8")
            (repo / "documents/example-forum.json").write_text(
                json.dumps(
                    {
                        "format": 1,
                        "name": "Example Forum Updated",
                        "matches": ["https://forum.example.com/*"],
                        "items": [{"container": "article.post", "text": ["p.body"]}],
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            assert _git(repo, "add", "-A").returncode == 0
            assert _git(repo, "commit", "-m", "docs and synthetic example").returncode == 0

            evidence_dir = Path(tmp) / "evidence"
            before = _git(repo, "status", "--porcelain").stdout
            proc = _run_verifier(
                "--repo-root",
                str(repo),
                "pre-push",
                "--evidence-dir",
                str(evidence_dir),
                proof_dir=proof_dir,
            )
            after = _git(repo, "status", "--porcelain").stdout
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("0 live filters changed", proc.stdout)
            self.assertTrue((evidence_dir / "report.json").is_file())
            self.assertEqual(before, after)

    def test_pre_push_blocks_changed_plugin_document_psl_and_non_head_ref_updates(self) -> None:
        with tempfile.TemporaryDirectory(prefix="t-live-gate-") as tmp:
            repo = _init_fixture_repo(Path(tmp) / "repo")
            proof_dir = Path(tmp) / "proofs"
            (repo / "plugins/x/src/index.ts").write_text("export const x = 2;\n", encoding="utf-8")
            (repo / "documents/news-site.json").write_text(
                json.dumps(
                    {
                        "format": 1,
                        "name": "News Site",
                        "matches": ["https://news.ycombinator.com/*"],
                        "items": [{"container": "tr.athing", "text": ["span.titleline"]}],
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            assert _git(repo, "add", "-A").returncode == 0
            assert _git(repo, "commit", "-m", "change x and add news-site document").returncode == 0
            feature_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

            blocked = _run_verifier("--repo-root", str(repo), "pre-push", proof_dir=proof_dir)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn("plugin:x", blocked.stderr)
            self.assertIn("document:news-site", blocked.stderr)

            # Empty stdin without v2 wrapper fails closed; with --allow-empty-ref-updates (v2 up-to-date push) passes.
            empty_stdin_fail = _run_verifier(
                "--repo-root",
                str(repo),
                "pre-push",
                "--stdin-ref-updates",
                proof_dir=proof_dir,
                stdin_text="",
            )
            self.assertNotEqual(empty_stdin_fail.returncode, 0)
            self.assertIn("make install-hooks", empty_stdin_fail.stderr)
            empty_stdin_v2_ok = _run_verifier(
                "--repo-root",
                str(repo),
                "pre-push",
                "--stdin-ref-updates",
                "--allow-empty-ref-updates",
                proof_dir=proof_dir,
                stdin_text="",
            )
            self.assertEqual(empty_stdin_v2_ok.returncode, 0, empty_stdin_v2_ok.stderr)

            # Checking out a clean branch while pushing feature_sha via stdin must still block.
            assert _git(repo, "checkout", "-b", "clean-branch", "origin/main").returncode == 0
            stdin_line = f"refs/heads/main {feature_sha} refs/heads/main {'0' * 40}\n"
            non_head_blocked = _run_verifier(
                "--repo-root",
                str(repo),
                "pre-push",
                "--stdin-ref-updates",
                proof_dir=proof_dir,
                stdin_text=stdin_line,
            )
            self.assertNotEqual(non_head_blocked.returncode, 0)
            self.assertIn("plugin:x", non_head_blocked.stderr)

            assert _git(repo, "checkout", "main").returncode == 0
            x_sha = _compute_tree_sha(repo, "plugin:x")
            news_sha = _compute_tree_sha(repo, "document:news-site")
            x_probe_sha = _compute_probe_sha(repo, "plugin:x")
            news_probe_sha = _compute_probe_sha(repo, "document:news-site")
            _write_receipt(
                proof_dir,
                filter_id="plugin:x",
                tree_sha=x_sha,
                probe_sha=x_probe_sha,
                url_host="x.com",
                surfaces=("feed", "thread"),
            )
            _write_receipt(
                proof_dir,
                filter_id="document:news-site",
                tree_sha=news_sha,
                probe_sha=news_probe_sha,
                url_host="news.ycombinator.com",
                surfaces=("page",),
            )

            passed = _run_verifier(
                "--repo-root",
                str(repo),
                "pre-push",
                "--stdin-ref-updates",
                proof_dir=proof_dir,
                stdin_text=stdin_line,
            )
            self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
            self.assertIn("2 live filter(s) verified", passed.stdout)

            # Pushing two distinct branch tips with different plugin:x trees must verify each tip against its own build.
            assert _git(repo, "checkout", "-b", "branch-b", "origin/main").returncode == 0
            (repo / "plugins/x/src/index.ts").write_text("export const x = 99;\n", encoding="utf-8")
            (repo / "plugins/x/dist/index.js").write_text("export function createXPlugin() { return { v: 99 }; }\n", encoding="utf-8")
            assert _git(repo, "add", "plugins/x/src/index.ts", "plugins/x/dist/index.js").returncode == 0
            assert _git(repo, "commit", "-m", "branch-b edit x").returncode == 0
            branch_b_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
            branch_b_tree_sha = _compute_tree_sha(repo, "plugin:x", ref=branch_b_sha)
            branch_b_probe_sha = _compute_probe_sha(repo, "plugin:x")
            _write_receipt(
                proof_dir,
                filter_id="plugin:x",
                tree_sha=branch_b_tree_sha,
                probe_sha=branch_b_probe_sha,
                url_host="x.com",
                surfaces=("feed", "thread"),
            )
            multi_stdin = (
                f"refs/heads/main {feature_sha} refs/heads/main {'0' * 40}\n"
                f"refs/heads/branch-b {branch_b_sha} refs/heads/branch-b {'0' * 40}\n"
            )
            multi_ok = _run_verifier(
                "--repo-root",
                str(repo),
                "pre-push",
                "--stdin-ref-updates",
                proof_dir=proof_dir,
                stdin_text=multi_stdin,
            )
            self.assertEqual(multi_ok.returncode, 0, multi_ok.stdout + multi_ok.stderr)
            assert _git(repo, "checkout", "main").returncode == 0

            # Removing compiled dist/ must fail closed rather than trusting the receipt's own hash.
            (repo / "plugins/x/dist/index.js").unlink()
            unbuilt_fail = _run_verifier("--repo-root", str(repo), "pre-push", proof_dir=proof_dir)
            self.assertNotEqual(unbuilt_fail.returncode, 0)
            self.assertIn("missing compiled plugins/x/dist/index.js", unbuilt_fail.stderr)
            (repo / "plugins/x/dist/index.js").write_text("export function createXPlugin() { return {}; }\n", encoding="utf-8")

            # Editing shared PSL invalidates live document receipts.
            (repo / "packages/contract/data/public_suffix_list.dat").write_text("com\norg\nnet\n", encoding="utf-8")
            assert _git(repo, "add", "packages/contract/data/public_suffix_list.dat").returncode == 0
            assert _git(repo, "commit", "-m", "update psl").returncode == 0
            stale_psl = _run_verifier("--repo-root", str(repo), "pre-push", proof_dir=proof_dir)
            self.assertNotEqual(stale_psl.returncode, 0)
            self.assertIn("document:news-site", stale_psl.stderr)

    def test_receipt_rejects_spoofing_surface_mismatch_probe_tampering_and_hygiene(self) -> None:
        cases = (
            (
                "simulator_mobile",
                lambda r: r["targets"]["mobile"].__setitem__("is_simulator", True),
                "simulator substitution is forbidden",
            ),
            (
                "booted_simulators",
                lambda r: r["targets"]["mobile"].__setitem__("simulators_booted_count", 1),
                "simulators_booted_count must be 0",
            ),
            (
                "desktop_spoofing_mobile",
                lambda r: r["targets"]["mobile"]["surfaces"]["feed"]["probe"]["runtime"].update(
                    {"is_mobile_ua": False, "max_touch_points": 0}
                ),
                "neither mobile UA nor touch capability",
            ),
            (
                "missing_instagram_comments",
                lambda r: r["targets"]["mobile"]["surfaces"].pop("comments"),
                "missing required surface 'comments'",
            ),
            (
                "home_view_for_comments_without_comment_items",
                lambda r: r["targets"]["desktop"]["surfaces"]["comments"]["probe"]["summary"].__setitem__(
                    "comment_item_count", 0
                ),
                "requires comment_item_count >= 1",
            ),
            (
                "reused_nonce_across_targets",
                lambda r: r["targets"]["mobile"]["surfaces"]["feed"]["probe"].__setitem__(
                    "nonce", r["targets"]["desktop"]["surfaces"]["feed"]["probe"]["nonce"]
                ),
                "duplicate challenge nonce",
            ),
            (
                "mismatched_probe_sha",
                lambda r: r["targets"]["desktop"]["surfaces"]["feed"]["probe"].__setitem__(
                    "probe_sha256", "9" * 64
                ),
                "probe_sha256 mismatch",
            ),
            (
                "unexpected_extra_probe_field",
                lambda r: r["targets"]["desktop"]["surfaces"]["feed"]["probe"].__setitem__(
                    "raw_post_text", "private content"
                ),
                "unexpected top-level probe field(s)",
            ),
            (
                "string_smuggled_in_viewport_width",
                lambda r: r["targets"]["mobile"]["surfaces"]["feed"]["probe"]["runtime"].__setitem__(
                    "viewport_width", "leaked post text"
                ),
                "runtime.viewport_width must be an integer",
            ),
            (
                "degraded_item",
                lambda r: r["targets"]["desktop"]["surfaces"]["feed"]["probe"]["summary"].__setitem__(
                    "degraded_count", 1
                ),
                "degraded_count must be 0",
            ),
            (
                "author_leak",
                lambda r: r["targets"]["desktop"]["surfaces"]["feed"]["probe"]["summary"].__setitem__(
                    "author_chrome_leak_count", 1
                ),
                "author_chrome_leak_count must be 0",
            ),
            (
                "disallowed_diagnostic_key",
                lambda r: r["targets"]["desktop"]["surfaces"]["feed"]["probe"]["summary"][
                    "degraded_reasons"
                ].__setitem__("AliceAuthor", 1),
                "disallowed diagnostic key",
            ),
            (
                "nonempty_diagnostic_map_when_zero",
                lambda r: r["targets"]["desktop"]["surfaces"]["feed"]["probe"]["summary"][
                    "degraded_reasons"
                ].__setitem__("unsupportedMarkup", 0),
                "must be empty when degraded_count is 0",
            ),
            (
                "apple_udid_leak",
                lambda r: r.__setitem__("leaked_udid", "00008140-001234567890ABCD"),
                "HYG-01:",
            ),
        )
        with tempfile.TemporaryDirectory(prefix="t-live-neg-") as tmp:
            repo = _init_fixture_repo(Path(tmp) / "repo")
            (repo / "plugins/instagram/src/index.ts").write_text("export const ig = 2;\n", encoding="utf-8")
            assert _git(repo, "add", "plugins/instagram/src/index.ts").returncode == 0
            assert _git(repo, "commit", "-m", "edit ig").returncode == 0
            ig_sha = _compute_tree_sha(repo, "plugin:instagram")
            ig_probe_sha = _compute_probe_sha(repo, "plugin:instagram")

            for name, mutator, expected_err in cases:
                with self.subTest(case=name):
                    proof_dir = Path(tmp) / f"proof-{name}"
                    _write_receipt(
                        proof_dir,
                        filter_id="plugin:instagram",
                        tree_sha=ig_sha,
                        probe_sha=ig_probe_sha,
                        url_host="www.instagram.com",
                        surfaces=("feed", "permalink", "comments"),
                        mutator=mutator,
                    )
                    proc = _run_verifier("--repo-root", str(repo), "pre-push", proof_dir=proof_dir)
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertIn(expected_err, proc.stderr)

            stale_dir = Path(tmp) / "proof-stale-age"
            old_ts = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
            _write_receipt(
                stale_dir,
                filter_id="plugin:instagram",
                tree_sha=ig_sha,
                probe_sha=ig_probe_sha,
                url_host="www.instagram.com",
                surfaces=("feed", "permalink", "comments"),
                verified_at=old_ts,
            )
            stale_proc = _run_verifier("--repo-root", str(repo), "pre-push", proof_dir=stale_dir)
            self.assertNotEqual(stale_proc.returncode, 0)
            self.assertIn("proof is stale", stale_proc.stderr)

            # Malformed or unrecognized simctl device records must fail closed.
            sys.path.insert(0, str(SCRIPT_PATH.parent))
            try:
                import live_rules

                _, sim_err = live_rules.parse_simctl_booted_payload({"devices": {"ios": [{"name": "iPad"}]}})
                self.assertIsNotNone(sim_err)
                self.assertIn("missing state", sim_err or "")
                _, unk_err = live_rules.parse_simctl_booted_payload(
                    {"devices": {"ios": [{"name": "iPad", "state": "Unknown"}]}}
                )
                self.assertIsNotNone(unk_err)
                self.assertIn("unrecognized simulator state", unk_err or "")
            finally:
                sys.path.pop(0)

    def test_probe_builder_executes_and_enforces_surface_alignment_on_fixtures(self) -> None:
        _ensure_dist_built()
        cases = (
            ("plugin:x", "feed", "https://x.com/home", "plugins/x/fixtures/xds-en-feed.html", True),
            ("plugin:x", "thread", "https://x.com/home", "plugins/x/fixtures/xds-en-feed.html", False),
            (
                "plugin:instagram",
                "feed",
                "https://www.instagram.com/",
                "plugins/instagram/fixtures/live-home-en.html",
                True,
            ),
            (
                "plugin:instagram",
                "comments",
                "https://www.instagram.com/",
                "plugins/instagram/fixtures/live-home-en.html",
                False,
            ),
            (
                "plugin:instagram",
                "comments",
                "https://www.instagram.com/p/AbC123/",
                "plugins/instagram/fixtures/live-comments-modal.html",
                True,
            ),
            (
                "document:example-forum",
                "page",
                "https://forum.example.com/t/1",
                "documents/fixtures/example-forum.html",
                True,
            ),
        )
        with tempfile.TemporaryDirectory(prefix="t-live-bundle-") as tmp:
            out_dir = Path(tmp) / "probes"
            for filter_id, surface, url, fixture_rel, expected_pass in cases:
                with self.subTest(filter_id=filter_id, surface=surface, expected_pass=expected_pass):
                    nonce = "deadbeef" * 4
                    build = _run_verifier(
                        "build-probe",
                        "--filter",
                        filter_id,
                        "--surface",
                        surface,
                        "--nonce",
                        nonce,
                        "--out-dir",
                        str(out_dir),
                        "--skip-build",
                    )
                    self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
                    meta = json.loads(build.stdout)
                    probe_path = meta["out_path"]
                    harness = (
                        "import { readFileSync } from 'node:fs';\n"
                        "import vm from 'node:vm';\n"
                        "import { Window } from 'happy-dom';\n"
                        f"const win = new Window({{ url: {json.dumps(url)} }});\n"
                        "Object.defineProperty(win.navigator, 'userAgent', { value: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.5 Safari/605.1.15', configurable: true });\n"
                        f"win.document.write(readFileSync({json.dumps(str(REPO_ROOT / fixture_rel))}, 'utf8'));\n"
                        f"const code = readFileSync({json.dumps(probe_path)}, 'utf8');\n"
                        "const ctx = vm.createContext({ window: win, document: win.document, navigator: win.navigator, URL, TextEncoder, Node: win.Node, Element: win.Element, HTMLElement: win.HTMLElement });\n"
                        "const out = vm.runInContext(code, ctx);\n"
                        "process.stdout.write(String(out));\n"
                        "win.close();\n"
                    )
                    run = subprocess.run(
                        ["node", "--input-type=module", "-e", harness],
                        cwd=REPO_ROOT,
                        env=_clean_env(),
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(run.returncode, 0, run.stderr)
                    result = json.loads(run.stdout)
                    self.assertEqual(result["pass"], expected_pass, f"unexpected pass={result['pass']}: {result}")
                    self.assertEqual(result["nonce"], nonce)
                    self.assertEqual(result["probe_sha256"], meta["probe_sha256"])

            # Verify trailing .byline text inside an extracted document container triggers author_metadata_leak.
            byline_build = _run_verifier(
                "build-probe",
                "--filter",
                "document:example-forum",
                "--surface",
                "page",
                "--nonce",
                "cafebabe" * 4,
                "--out-dir",
                str(out_dir),
                "--skip-build",
            )
            self.assertEqual(byline_build.returncode, 0, byline_build.stdout + byline_build.stderr)
            byline_probe = json.loads(byline_build.stdout)["out_path"]
            byline_html = (
                "<main>"
                '<article class="thread"><h2 class="thread-title">Topic</h2>'
                '<div class="thread-excerpt">Discussion body <span class="byline">Author Name</span></div></article>'
                '<li class="comment"><div class="comment-body">Clean comment</div></li>'
                "</main>"
            )
            byline_harness = (
                "import { readFileSync } from 'node:fs';\n"
                "import vm from 'node:vm';\n"
                "import { Window } from 'happy-dom';\n"
                "const win = new Window({ url: 'https://forum.example.com/t/2' });\n"
                "Object.defineProperty(win.navigator, 'userAgent', { value: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.5 Safari/605.1.15', configurable: true });\n"
                f"win.document.write({json.dumps(byline_html)});\n"
                f"const code = readFileSync({json.dumps(byline_probe)}, 'utf8');\n"
                "const ctx = vm.createContext({ window: win, document: win.document, navigator: win.navigator, URL, TextEncoder, Node: win.Node, Element: win.Element, HTMLElement: win.HTMLElement });\n"
                "process.stdout.write(String(vm.runInContext(code, ctx)));\n"
                "win.close();\n"
            )
            byline_run = subprocess.run(
                ["node", "--input-type=module", "-e", byline_harness],
                cwd=REPO_ROOT,
                env=_clean_env(),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(byline_run.returncode, 0, byline_run.stderr)
            byline_res = json.loads(byline_run.stdout)
            self.assertFalse(byline_res["pass"], f"trailing byline leak must fail: {byline_res}")
            self.assertGreaterEqual(byline_res["summary"]["author_chrome_leak_count"], 1)

            # Separate .byline ("Ann") outside selected text ("Announcement") must not false-positive.
            clean_byline_html = (
                "<main>"
                '<article class="thread"><h2 class="thread-title">Announcement</h2>'
                '<span class="byline">Ann</span>'
                '<div class="thread-excerpt">Quarterly release notes</div></article>'
                '<li class="comment"><div class="comment-body">Looks great</div></li>'
                "</main>"
            )
            clean_harness = byline_harness.replace(json.dumps(byline_html), json.dumps(clean_byline_html))
            clean_run = subprocess.run(
                ["node", "--input-type=module", "-e", clean_harness],
                cwd=REPO_ROOT,
                env=_clean_env(),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(clean_run.returncode, 0, clean_run.stderr)
            clean_res = json.loads(clean_run.stdout)
            self.assertTrue(clean_res["pass"], f"separate byline must not false-positive: {clean_res}")
            self.assertEqual(clean_res["summary"]["author_chrome_leak_count"], 0)

            # Normalized whitespace in overlapping byline ("Author  Name" -> "Author Name") must still be caught.
            ws_byline_html = (
                "<main>"
                '<article class="thread"><h2 class="thread-title">Topic</h2>'
                '<div class="thread-excerpt">Discussion <span class="byline">Author   Name</span></div></article>'
                '<li class="comment"><div class="comment-body">Clean comment</div></li>'
                "</main>"
            )
            ws_harness = byline_harness.replace(json.dumps(byline_html), json.dumps(ws_byline_html))
            ws_run = subprocess.run(
                ["node", "--input-type=module", "-e", ws_harness],
                cwd=REPO_ROOT,
                env=_clean_env(),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(ws_run.returncode, 0, ws_run.stderr)
            ws_res = json.loads(ws_run.stdout)
            self.assertFalse(ws_res["pass"], f"normalized whitespace byline leak must fail: {ws_res}")
            self.assertGreaterEqual(ws_res["summary"]["author_chrome_leak_count"], 1)

    def test_select_mobile_device_prefers_iphone_air_before_ipad_air_m3(self) -> None:
        """@ADR-0099: Default physical mobile selection picks iPhone Air (iPhone18,4) before iPad Air M3 (iPad15,3)."""
        import importlib.util

        scripts_dir = str(SCRIPT_PATH.parent)
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        spec = importlib.util.spec_from_file_location("verify_live_sites_mod", SCRIPT_PATH)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        live_rules = mod.R

        ipad = live_rules.PhysicalMobileDevice("iPad15,3", "physical-ipad", "27.2.1", "paired", "enabled", "connected")
        iphone = live_rules.PhysicalMobileDevice(
            "iPhone18,4", "physical-iphone", "27.2.1", "paired", "enabled", "connected"
        )
        other_iphone = live_rules.PhysicalMobileDevice(
            "iPhone17,1", "physical-iphone", "27.2.1", "paired", "enabled", "connected"
        )

        # Even when iPad appears first in devicectl output, ready iPhone Air wins by default.
        self.assertEqual(mod._select_mobile_device([ipad, other_iphone, iphone], None), iphone)
        # Strict ADR-0099 order: iPad Air M3 beats a non-floor iPhone when iPhone Air is absent.
        self.assertEqual(mod._select_mobile_device([other_iphone, ipad], None), ipad)
        # Idle wireless tunnelState='disconnected' is normal for CoreDevice and must NOT demote floor priority.
        disconnected_iphone = live_rules.PhysicalMobileDevice(
            "iPhone18,4", "physical-iphone", "27.2.1", "paired", "enabled", "disconnected"
        )
        disconnected_ipad = live_rules.PhysicalMobileDevice(
            "iPad15,3", "physical-ipad", "27.2.1", "paired", "enabled", "disconnected"
        )
        self.assertEqual(mod._select_mobile_device([disconnected_iphone, ipad], None), disconnected_iphone)
        self.assertEqual(mod._select_mobile_device([disconnected_iphone, other_iphone], None), disconnected_iphone)
        self.assertEqual(mod._select_mobile_device([disconnected_ipad, other_iphone], None), disconnected_ipad)
        # Unavailable or non-Developer-Mode iPhone Air falls back to ready iPad Air M3.
        unavailable_iphone = live_rules.PhysicalMobileDevice(
            "iPhone18,4", "physical-iphone", "27.2.1", "paired", "enabled", "unavailable"
        )
        no_dev_iphone = live_rules.PhysicalMobileDevice(
            "iPhone18,4", "physical-iphone", "27.2.1", "paired", "disabled", "connected"
        )
        self.assertEqual(mod._select_mobile_device([unavailable_iphone, ipad], None), ipad)
        self.assertEqual(mod._select_mobile_device([no_dev_iphone, ipad], None), ipad)
        self.assertIsNone(mod._select_mobile_device([unavailable_iphone], None))
        # Explicit class override and challenge device matching still work.
        self.assertEqual(mod._select_mobile_device([iphone, ipad], "ipad"), ipad)
        self.assertEqual(mod._select_mobile_device([iphone, ipad], "iphone"), iphone)
        self.assertEqual(mod._select_mobile_device([iphone, ipad], None, preferred_product_type="iPad15,3"), ipad)


if __name__ == "__main__":
    unittest.main()
