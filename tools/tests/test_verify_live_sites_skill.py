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
) -> subprocess.CompletedProcess[str]:
    extra = {"UNPOLAR_LIVE_PROOF_DIR": str(proof_dir)} if proof_dir is not None else None
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *args],
        cwd=cwd,
        env=_clean_env(extra),
        capture_output=True,
        text=True,
        check=False,
    )


def _init_fixture_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for cmd in (
        ("init", "-b", "main"),
        ("config", "user.name", "Fixture"),
        ("config", "user.email", "fixture@unpolar.invalid"),
    ):
        assert _git(root, *cmd).returncode == 0

    files = {
        "packages/contract/src/version.ts": "export const CONTRACT_VERSION = 2 as const;\n",
        "packages/contract/src/site-document/index.ts": "export const fmt = 1;\n",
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
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    assert _git(root, "add", "-A").returncode == 0
    assert _git(root, "commit", "-m", "init").returncode == 0
    assert _git(root, "update-ref", "refs/remotes/origin/main", "HEAD").returncode == 0
    return root


def _sample_probe(
    filter_id: str,
    surface: str,
    url_host: str,
    *,
    mobile: bool,
    degraded: int = 0,
    leak: int = 0,
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "filter_id": filter_id,
        "surface": surface,
        "nonce": "1" * 32,
        "probe_sha256": "2" * 64,
        "url_host": url_host,
        "runtime": {
            "user_agent_family": "safari-webkit",
            "is_mobile_ua": mobile,
            "max_touch_points": 5 if mobile else 0,
            "viewport_width": 820 if mobile else 1440,
            "viewport_height": 1180 if mobile else 900,
            "device_pixel_ratio": 2,
        },
        "match": {"kind": "Supported", "view": surface},
        "discovery": {"kind": "Items", "item_count": 3},
        "summary": {
            "extracted_count": 3,
            "empty_text_count": 0,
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
        "targets": {
            "desktop": {
                "device_class": "physical-mac",
                "is_simulator": False,
                "os_version": "26.5.2",
                "browser": "Safari 26.5.2",
                "surfaces": {
                    s: {"verified_at_utc": now, "probe": _sample_probe(filter_id, s, url_host, mobile=False)}
                    for s in surfaces
                },
            },
            "mobile": {
                "device_class": "physical-ipad",
                "product_type": "iPad15,3",
                "os_version": "27.2.1",
                "browser": "Mobile Safari",
                "is_simulator": False,
                "physical_device_verified": True,
                "surfaces": {
                    s: {"verified_at_utc": now, "probe": _sample_probe(filter_id, s, url_host, mobile=True)}
                    for s in surfaces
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


def _compute_tree_sha(repo: Path, filter_id: str) -> str:
    sys.path.insert(0, str(SCRIPT_PATH.parent))
    try:
        import live_rules

        filters = live_rules.discover_filters(repo, ref="HEAD")
        return live_rules.compute_filter_tree_sha256(repo, filters[filter_id], ref="HEAD")
    finally:
        sys.path.pop(0)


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
        self.assertIn("verify_live_sites.py", (REPO_ROOT / ".githooks/pre-push").read_text(encoding="utf-8"))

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
            proc = _run_verifier(
                "--repo-root",
                str(repo),
                "pre-push",
                "--evidence-dir",
                str(evidence_dir),
                proof_dir=proof_dir,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("0 live filters changed", proc.stdout)
            self.assertTrue((evidence_dir / "report.json").is_file())

    def test_pre_push_blocks_changed_plugin_and_new_live_document_until_proven(self) -> None:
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

            blocked = _run_verifier("--repo-root", str(repo), "pre-push", proof_dir=proof_dir)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn("plugin:x", blocked.stderr)
            self.assertIn("document:news-site", blocked.stderr)

            x_sha = _compute_tree_sha(repo, "plugin:x")
            news_sha = _compute_tree_sha(repo, "document:news-site")
            _write_receipt(
                proof_dir,
                filter_id="plugin:x",
                tree_sha=x_sha,
                url_host="x.com",
                surfaces=("feed", "thread"),
            )
            _write_receipt(
                proof_dir,
                filter_id="document:news-site",
                tree_sha=news_sha,
                url_host="news.ycombinator.com",
                surfaces=("page",),
            )

            passed = _run_verifier("--repo-root", str(repo), "pre-push", proof_dir=proof_dir)
            self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
            self.assertIn("2 live filter(s) verified", passed.stdout)

            # One-byte source edit invalidates the cached proof.
            (repo / "plugins/x/src/index.ts").write_text("export const x = 3;\n", encoding="utf-8")
            assert _git(repo, "add", "plugins/x/src/index.ts").returncode == 0
            assert _git(repo, "commit", "-m", "tweak x").returncode == 0
            stale = _run_verifier("--repo-root", str(repo), "pre-push", proof_dir=proof_dir)
            self.assertNotEqual(stale.returncode, 0)
            self.assertIn("plugin:x", stale.stderr)

    def test_receipt_rejects_simulator_desktop_spoof_missing_surface_stale_and_hygiene(self) -> None:
        cases = (
            (
                "simulator_mobile",
                lambda r: r["targets"]["mobile"].__setitem__("is_simulator", True),
                "simulator substitution is forbidden",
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
                "hygiene_path_leak",
                lambda r: r.__setitem__("leaked_note", "/Users/alice/secret"),
                "HYG-01:",
            ),
        )
        with tempfile.TemporaryDirectory(prefix="t-live-neg-") as tmp:
            repo = _init_fixture_repo(Path(tmp) / "repo")
            (repo / "plugins/instagram/src/index.ts").write_text("export const ig = 2;\n", encoding="utf-8")
            assert _git(repo, "add", "plugins/instagram/src/index.ts").returncode == 0
            assert _git(repo, "commit", "-m", "edit ig").returncode == 0
            ig_sha = _compute_tree_sha(repo, "plugin:instagram")

            for name, mutator, expected_err in cases:
                with self.subTest(case=name):
                    proof_dir = Path(tmp) / f"proof-{name}"
                    _write_receipt(
                        proof_dir,
                        filter_id="plugin:instagram",
                        tree_sha=ig_sha,
                        url_host="www.instagram.com",
                        surfaces=("feed", "permalink", "comments"),
                        mutator=mutator,
                    )
                    proc = _run_verifier("--repo-root", str(repo), "pre-push", proof_dir=proof_dir)
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertIn(expected_err, proc.stderr)

            # Stale receipt older than 7 days must fail.
            stale_dir = Path(tmp) / "proof-stale-age"
            old_ts = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
            _write_receipt(
                stale_dir,
                filter_id="plugin:instagram",
                tree_sha=ig_sha,
                url_host="www.instagram.com",
                surfaces=("feed", "permalink", "comments"),
                verified_at=old_ts,
            )
            stale_proc = _run_verifier("--repo-root", str(repo), "pre-push", proof_dir=stale_dir)
            self.assertNotEqual(stale_proc.returncode, 0)
            self.assertIn("proof is stale", stale_proc.stderr)

    def test_probe_builder_executes_against_synthetic_dom_for_plugins_and_document(self) -> None:
        cases = (
            ("plugin:x", "feed", "https://x.com/home", "plugins/x/fixtures/xds-en-feed.html"),
            (
                "plugin:instagram",
                "feed",
                "https://www.instagram.com/",
                "plugins/instagram/fixtures/live-home-en.html",
            ),
            (
                "document:example-forum",
                "page",
                "https://forum.example.com/t/1",
                "documents/fixtures/example-forum.html",
            ),
        )
        with tempfile.TemporaryDirectory(prefix="t-live-bundle-") as tmp:
            out_dir = Path(tmp) / "probes"
            for filter_id, surface, url, fixture_rel in cases:
                with self.subTest(filter_id=filter_id):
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
                    self.assertTrue(result["pass"], f"{filter_id} probe failed: {result}")
                    self.assertEqual(result["nonce"], nonce)
                    self.assertEqual(result["probe_sha256"], meta["probe_sha256"])
                    self.assertEqual(result["summary"]["degraded_count"], 0)
                    self.assertGreaterEqual(result["summary"]["extracted_count"], 1)

    def test_self_test_passes_without_mutating_repo(self) -> None:
        before = _git(REPO_ROOT, "status", "--porcelain").stdout
        proc = _run_verifier("--self-test")
        after = _git(REPO_ROOT, "status", "--porcelain").stdout
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("[self-test] PASS (cases=7, errors=0)", proc.stdout)
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
