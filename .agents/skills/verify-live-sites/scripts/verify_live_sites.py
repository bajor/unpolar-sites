#!/usr/bin/env python3
"""Physical Desktop macOS Safari and Mobile iPadOS/iOS Safari live filter verifier."""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import platform
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


def _load_live_rules() -> Any:
    rules_path = Path(__file__).resolve().parent / "live_rules.py"
    spec = importlib.util.spec_from_file_location("live_rules", rules_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load live_rules.py from {rules_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_rules"] = mod
    spec.loader.exec_module(mod)
    return mod


R = _load_live_rules()
SCRIPT_DIR = Path(__file__).resolve().parent
PROBE_BUILDER = SCRIPT_DIR / "live_probe_builder.mjs"


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _mac_os_version(repo_root: Path) -> str:
    proc = R.run_cmd(["sw_vers", "-productVersion"], repo_root)
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else platform.mac_ver()[0]


def _safari_version(repo_root: Path) -> str:
    proc = R.run_cmd(["osascript", "-e", 'tell application "Safari" to get version'], repo_root)
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else "unknown"


def _ensure_fresh_build(repo_root: Path, *, skip_build: bool = False) -> str | None:
    """Compile workspace dist/ outputs so probe bundles always reflect the verified source tree."""
    if skip_build:
        return None
    if shutil.which("pnpm") is None:
        return "LIVE-01: required tool 'pnpm' not found on PATH to build fresh dist/ bundles"
    proc = R.run_cmd(["pnpm", "run", "build"], repo_root, timeout=120)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        return f"LIVE-01: 'pnpm run build' failed: {detail}"
    return None


def _build_probe(
    repo_root: Path,
    *,
    filter_id: str,
    surface: str,
    nonce: str,
    out_path: Path | None = None,
    oneline_out_path: Path | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    args = [
        "node",
        str(PROBE_BUILDER),
        "--repo-root",
        str(repo_root),
        "--filter",
        filter_id,
        "--surface",
        surface,
        "--nonce",
        nonce,
    ]
    if out_path is not None:
        args.extend(["--out", str(out_path)])
    if oneline_out_path is not None:
        args.extend(["--oneline-out", str(oneline_out_path)])
    proc = R.run_cmd(args, repo_root, timeout=60)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        return None, detail or "live_probe_builder.mjs failed"
    try:
        return json.loads(proc.stdout), None
    except json.JSONDecodeError as exc:
        return None, f"live_probe_builder.mjs returned invalid JSON: {exc}"


def _load_or_init_receipt(receipt_file: Path, desc: Any, tree_sha: str, probe_sha: str) -> dict[str, Any]:
    if receipt_file.is_file():
        try:
            loaded = json.loads(receipt_file.read_text(encoding="utf-8"))
            if (
                isinstance(loaded, dict)
                and loaded.get("filter_tree_sha256") == tree_sha
                and loaded.get("expected_probe_sha256") == probe_sha
            ):
                return loaded
        except json.JSONDecodeError:
            pass
    return {
        "schema_version": R.RECEIPT_SCHEMA_VERSION,
        "filter_id": desc.filter_id,
        "filter_name": desc.name,
        "filter_tree_sha256": tree_sha,
        "expected_probe_sha256": probe_sha,
        "required_surfaces": list(desc.required_surfaces),
        "updated_at_utc": _utc_now_iso(),
        "targets": {},
    }


def _save_receipt(receipt_file: Path, receipt: dict[str, Any]) -> None:
    receipt["updated_at_utc"] = _utc_now_iso()
    receipt_file.parent.mkdir(parents=True, exist_ok=True)
    receipt_file.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _write_evidence(evidence_dir: Path | None, summary: dict[str, Any], lines: list[str]) -> None:
    if evidence_dir is None:
        return
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / "report.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (evidence_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _resolve_filter(repo_root: Path, filter_id: str, ref: str | None) -> tuple[Any | None, str | None]:
    filters = R.discover_filters(repo_root, ref=ref)
    if filter_id not in filters:
        avail = ", ".join(sorted(filters.keys())) or "(none)"
        return None, f"LIVE-01: unknown filter '{filter_id}'; available: {avail}"
    return filters[filter_id], None


def _ensure_head_clean_for_filter(repo_root: Path, desc: Any, ref: str | None, tree_sha: str) -> str | None:
    if ref != "HEAD":
        return None
    wt_sha = R.compute_filter_tree_sha256(repo_root, desc, ref=None)
    if wt_sha != tree_sha:
        return (
            f"LIVE-01 ({desc.filter_id}): uncommitted filter edits differ from HEAD; "
            "commit changes first (or pass --working-tree for scratch iteration)"
        )
    return None


def _check_no_booted_simulators(repo_root: Path) -> str | None:
    booted, sim_err = R.detect_booted_simulators(repo_root)
    if sim_err is not None:
        return f"LIVE-01 (mobile): {sim_err}"
    if booted:
        return (
            f"LIVE-01 (mobile): booted iOS/iPadOS Simulator detected ({', '.join(booted)}); "
            "run 'xcrun simctl shutdown all' before physical mobile verification"
        )
    return None


def cmd_doctor(repo_root: Path) -> int:
    """Read-only readiness check for physical Mac Safari and physical iPad/iPhone via devicectl."""
    errors: list[str] = []
    notes: list[str] = []

    if platform.system() != "Darwin":
        errors.append(f"doctor: physical desktop/mobile Safari verification requires macOS (got {platform.system()})")
    else:
        notes.append(f"desktop_host=physical-mac macOS={_mac_os_version(repo_root)} Safari={_safari_version(repo_root)}")
        for pref_key in ("IncludeDevelopMenu", "AllowJavaScriptFromAppleEvents"):
            pref = R.run_cmd(["defaults", "read", "com.apple.Safari", pref_key], repo_root)
            if pref.returncode != 0 or pref.stdout.strip() != "1":
                errors.append(
                    f"doctor: Safari preference '{pref_key}' must be 1 (enable Develop menu -> Allow JavaScript from Apple Events)"
                )

    for tool in ("git", "node", "pnpm", "osascript", "xcrun"):
        if shutil.which(tool) is None:
            errors.append(f"doctor: required tool '{tool}' not found on PATH")

    if not PROBE_BUILDER.is_file():
        errors.append(f"doctor: missing probe builder script {PROBE_BUILDER}")

    if platform.system() == "Darwin" and shutil.which("xcrun") is not None:
        sim_err = _check_no_booted_simulators(repo_root)
        if sim_err is not None:
            notes.append(f"warning: {sim_err}")
        devices, dev_err = R.detect_physical_mobile_devices(repo_root)
        if dev_err is not None:
            errors.append(f"doctor: {dev_err}")
        elif not devices:
            errors.append(
                "doctor: no paired physical iPad/iPhone detected by 'xcrun devicectl list devices' (simulators are never accepted)"
            )
        else:
            for dev in devices:
                notes.append(
                    f"mobile_device={dev.device_class} product={dev.product_type} os={dev.os_version} "
                    f"pairing={dev.pairing_state} dev_mode={dev.developer_mode} tunnel={dev.tunnel_state}"
                )

    filters = R.discover_filters(repo_root, ref=None)
    notes.append(f"discovered_filters={','.join(sorted(filters.keys()))}")
    for note in notes:
        print(f"  [info] {note}")
    for err in errors:
        print(f"  [FAIL] {err}")
    status = "OK" if not errors else "FAIL"
    print(f"[doctor] {status} (errors={len(errors)})")
    return 0 if not errors else 1


def cmd_build_probe(repo_root: Path, args: argparse.Namespace) -> int:
    """Build a standalone live probe bundle for manual or scripted execution."""
    desc, err = _resolve_filter(repo_root, args.filter, ref=None)
    if err is not None or desc is None:
        print(err, file=sys.stderr)
        return 1
    build_err = _ensure_fresh_build(repo_root, skip_build=args.skip_build)
    if build_err is not None:
        print(build_err, file=sys.stderr)
        return 1
    tree_sha = R.compute_filter_tree_sha256(repo_root, desc, ref=None)
    nonce = args.nonce or secrets.token_hex(16)
    out_dir = Path(args.out_dir).resolve()
    safe = R.filter_storage_key(desc.filter_id)
    out_js = out_dir / f"{safe}-{args.surface}.probe.js"
    oneline_js = out_dir / f"{safe}-{args.surface}.oneline.js"
    meta, probe_err = _build_probe(
        repo_root,
        filter_id=desc.filter_id,
        surface=args.surface,
        nonce=nonce,
        out_path=out_js,
        oneline_out_path=oneline_js,
    )
    if probe_err is not None or meta is None:
        print(f"LIVE-01: {probe_err}", file=sys.stderr)
        return 1
    meta["filter_tree_sha256"] = tree_sha
    print(json.dumps(meta, indent=2))
    return 0


def _run_safari_javascript(repo_root: Path, allowed_hosts: list[str], script_file: Path) -> tuple[str | None, str | None]:
    """Execute script_file in the first matching open Desktop Safari tab via AppleScript."""
    applescript = """
on run argv
  set scriptPath to item 1 of argv
  set hostCsv to item 2 of argv
  set AppleScript's text item delimiters to ","
  set allowedHosts to text items of hostCsv
  set AppleScript's text item delimiters to ""
  set jsCode to read (POSIX file scriptPath) as «class utf8»
  tell application "Safari"
    if not running then error "Safari is not running; open the target site in Desktop Safari first."
    repeat with w in windows
      repeat with t in tabs of w
        set tabUrl to ""
        try
          set tabUrl to URL of t
        end try
        repeat with h in allowedHosts
          if tabUrl starts with ("https://" & h & "/") or tabUrl is ("https://" & h) then
            return do JavaScript jsCode in t
          end if
        end repeat
      end repeat
    end repeat
  end tell
  error "No open Desktop Safari tab matched allowed hosts: " & hostCsv
end run
"""
    proc = R.run_cmd(
        ["osascript", "-e", applescript, str(script_file), ",".join(sorted(allowed_hosts))],
        repo_root,
        timeout=30,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        return None, detail or "Safari AppleScript execution failed"
    return proc.stdout.strip(), None


def cmd_run_desktop(repo_root: Path, args: argparse.Namespace) -> int:
    """Build fresh dist/, execute the live probe in Desktop macOS Safari, and record proof."""
    if platform.system() != "Darwin":
        print("LIVE-01: run-desktop requires physical macOS Desktop Safari", file=sys.stderr)
        return 1
    ref = None if args.working_tree else "HEAD"
    desc, err = _resolve_filter(repo_root, args.filter, ref=ref)
    if err is not None or desc is None:
        print(err, file=sys.stderr)
        return 1
    if args.surface not in desc.required_surfaces and not args.allow_extra_surface:
        print(
            f"LIVE-01: surface '{args.surface}' not in required surfaces {list(desc.required_surfaces)} for {desc.filter_id}",
            file=sys.stderr,
        )
        return 1

    tree_sha = R.compute_filter_tree_sha256(repo_root, desc, ref=ref)
    dirty_err = _ensure_head_clean_for_filter(repo_root, desc, ref, tree_sha)
    if dirty_err is not None:
        print(dirty_err, file=sys.stderr)
        return 1
    build_err = _ensure_fresh_build(repo_root, skip_build=False)
    if build_err is not None:
        print(build_err, file=sys.stderr)
        return 1

    nonce = secrets.token_hex(16)
    with tempfile.TemporaryDirectory(prefix="unpolar-live-desktop-") as tmp:
        probe_file = Path(tmp) / "probe.js"
        meta, probe_err = _build_probe(
            repo_root,
            filter_id=desc.filter_id,
            surface=args.surface,
            nonce=nonce,
            out_path=probe_file,
        )
        if probe_err is not None or meta is None:
            print(f"LIVE-01: {probe_err}", file=sys.stderr)
            return 1
        allowed_hosts = sorted(
            {pat[len("https://") :].split("/", 1)[0].lower() for pat in desc.matches if pat.startswith("https://")}
        )
        raw_out, run_err = _run_safari_javascript(repo_root, allowed_hosts, probe_file)
        if run_err is not None or raw_out is None:
            print(f"LIVE-01 (desktop): {run_err}", file=sys.stderr)
            return 1

    try:
        probe_json = json.loads(raw_out)
    except json.JSONDecodeError as exc:
        print(f"LIVE-01 (desktop): Safari returned non-JSON output ({exc})", file=sys.stderr)
        return 1

    sanitized, san_errs = R.sanitize_probe_result(probe_json)
    val_errors = san_errs or R.validate_probe_result(
        probe_json,
        desc=desc,
        expected_surface=args.surface,
        expected_probe_sha256=meta["probe_sha256"],
        expected_nonce=nonce,
        require_mobile_runtime=False,
    )
    if val_errors or sanitized is None:
        for item in val_errors:
            print(f"  [FAIL] {item}", file=sys.stderr)
        return 1

    proof_root = R.default_proof_root()
    receipt_file = R.receipt_path_for(proof_root, desc.filter_id, tree_sha)
    receipt = _load_or_init_receipt(receipt_file, desc, tree_sha, meta["probe_sha256"])
    desktop_block = receipt["targets"].setdefault(
        "desktop",
        {
            "device_class": "physical-mac",
            "is_simulator": False,
            "os_version": _mac_os_version(repo_root),
            "browser": f"Safari {_safari_version(repo_root)}",
            "surfaces": {},
        },
    )
    desktop_block["os_version"] = _mac_os_version(repo_root)
    desktop_block["browser"] = f"Safari {_safari_version(repo_root)}"
    desktop_block["surfaces"][args.surface] = {
        "verified_at_utc": _utc_now_iso(),
        "probe": sanitized,
    }
    _save_receipt(receipt_file, receipt)
    print(
        f"[run-desktop] PASS filter={desc.filter_id} surface={args.surface} "
        f"items={sanitized['discovery']['item_count']} extracted={sanitized['summary']['extracted_count']} "
        f"degraded=0 receipt={receipt_file}"
    )
    return 0


def _mobile_device_priority(device: Any) -> tuple[int, str]:
    """Order paired physical mobile devices per ADR-0099: iPhone Air first, iPad Air M3 fallback."""
    product = str(getattr(device, "product_type", "") or "")
    device_class = str(getattr(device, "device_class", "") or "")
    if product == "iPhone18,4":
        return (0, product)
    if device_class == "physical-iphone":
        return (1, product)
    if product == "iPad15,3":
        return (2, product)
    return (3, product)


def _select_mobile_device(devices: list[Any], preferred_class: str | None) -> Any | None:
    if not devices:
        return None
    ordered = sorted(devices, key=_mobile_device_priority)
    if preferred_class == "ipad":
        return next((d for d in ordered if d.device_class == "physical-ipad"), None)
    if preferred_class == "iphone":
        return next((d for d in ordered if d.device_class == "physical-iphone"), None)
    return ordered[0]


def cmd_prepare_mobile(repo_root: Path, args: argparse.Namespace) -> int:
    """Verify physical mobile device presence, shut-down simulator state, and build nonce-bound probe."""
    ref = None if args.working_tree else "HEAD"
    desc, err = _resolve_filter(repo_root, args.filter, ref=ref)
    if err is not None or desc is None:
        print(err, file=sys.stderr)
        return 1
    sim_err = _check_no_booted_simulators(repo_root)
    if sim_err is not None:
        print(sim_err, file=sys.stderr)
        return 1
    devices, dev_err = R.detect_physical_mobile_devices(repo_root)
    if dev_err is not None:
        print(f"LIVE-01 (mobile): {dev_err}", file=sys.stderr)
        return 1
    device = _select_mobile_device(devices, args.device_class)
    if device is None:
        print("LIVE-01 (mobile): no matching paired physical iPad/iPhone detected via xcrun devicectl", file=sys.stderr)
        return 1

    tree_sha = R.compute_filter_tree_sha256(repo_root, desc, ref=ref)
    dirty_err = _ensure_head_clean_for_filter(repo_root, desc, ref, tree_sha)
    if dirty_err is not None:
        print(dirty_err, file=sys.stderr)
        return 1
    build_err = _ensure_fresh_build(repo_root, skip_build=False)
    if build_err is not None:
        print(build_err, file=sys.stderr)
        return 1

    nonce = secrets.token_hex(16)
    proof_root = R.default_proof_root()
    out_dir = proof_root / "_probes"
    safe = R.filter_storage_key(desc.filter_id)
    out_js = out_dir / f"{safe}-{args.surface}-mobile.probe.js"
    oneline_js = out_dir / f"{safe}-{args.surface}-mobile.oneline.js"

    meta, probe_err = _build_probe(
        repo_root,
        filter_id=desc.filter_id,
        surface=args.surface,
        nonce=nonce,
        out_path=out_js,
        oneline_out_path=oneline_js,
    )
    if probe_err is not None or meta is None:
        print(f"LIVE-01 (mobile): {probe_err}", file=sys.stderr)
        return 1

    challenge_file = R.challenge_path_for(proof_root, desc.filter_id, args.surface)
    challenge_file.parent.mkdir(parents=True, exist_ok=True)
    challenge = {
        "filter_id": desc.filter_id,
        "surface": args.surface,
        "filter_tree_sha256": tree_sha,
        "probe_sha256": meta["probe_sha256"],
        "nonce": nonce,
        "created_at_utc": _utc_now_iso(),
        "device_class": device.device_class,
        "product_type": device.product_type,
        "os_version": device.os_version,
        "simulators_booted_count": 0,
        "oneline_probe_path": str(oneline_js),
    }
    challenge_file.write_text(json.dumps(challenge, indent=2) + "\n", encoding="utf-8")

    if args.copy_probe and shutil.which("pbcopy") is not None:
        subprocess.run(["pbcopy"], input=oneline_js.read_text(encoding="utf-8"), text=True, timeout=10, check=False)

    print(
        f"[prepare-mobile] READY filter={desc.filter_id} surface={args.surface} "
        f"device={device.device_class} ({device.product_type} iOS/iPadOS {device.os_version})"
    )
    print(f"  1. Open {desc.matches[0]} on the physical {device.product_type} in Mobile Safari ({args.surface} view).")
    print(f"  2. Open Safari Develop -> {device.product_type} -> Web Inspector Console and paste: {oneline_js}")
    print(
        f"  3. Within {R.MAX_CHALLENGE_AGE_MINUTES} min run: python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py "
        f"record-mobile --filter {desc.filter_id} --surface {args.surface} --from-clipboard"
    )
    return 0


def _read_mobile_payload(args: argparse.Namespace) -> tuple[str | None, str | None]:
    if args.result_file:
        p = Path(args.result_file)
        if not p.is_file():
            return None, f"result file not found: {p}"
        return p.read_text(encoding="utf-8").strip(), None
    if args.from_clipboard:
        proc = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=10, check=False)
        if proc.returncode != 0 or not proc.stdout.strip():
            return None, "clipboard is empty or pbpaste failed"
        return proc.stdout.strip(), None
    raw = sys.stdin.read().strip()
    if not raw:
        return None, "no JSON provided on stdin (use --from-clipboard or --result-file)"
    return raw, None


def _validate_challenge_freshness(challenge: dict[str, Any], max_age_minutes: int) -> tuple[str | None, str | None]:
    raw_created = challenge.get("created_at_utc")
    created_dt = R.parse_iso_utc(raw_created)
    if created_dt is None:
        return None, "LIVE-01 (mobile): challenge missing valid created_at_utc; re-run prepare-mobile"
    age_secs = (dt.datetime.now(dt.timezone.utc) - created_dt).total_seconds()
    if age_secs < -R.MAX_FUTURE_SKEW_SECONDS:
        return None, "LIVE-01 (mobile): challenge created_at_utc is in the future"
    if age_secs > max_age_minutes * 60:
        return None, f"LIVE-01 (mobile): challenge expired ({int(age_secs // 60)}m > {max_age_minutes}m); re-run prepare-mobile"
    return str(raw_created), None


def cmd_record_mobile(repo_root: Path, args: argparse.Namespace) -> int:
    """Validate nonce-bound Mobile Safari probe JSON against a physical device and save sanitized receipt."""
    ref = None if args.working_tree else "HEAD"
    desc, err = _resolve_filter(repo_root, args.filter, ref=ref)
    if err is not None or desc is None:
        print(err, file=sys.stderr)
        return 1
    sim_err = _check_no_booted_simulators(repo_root)
    if sim_err is not None:
        print(sim_err, file=sys.stderr)
        return 1
    devices, dev_err = R.detect_physical_mobile_devices(repo_root)
    if dev_err is not None:
        print(f"LIVE-01 (mobile): {dev_err}", file=sys.stderr)
        return 1
    device = _select_mobile_device(devices, args.device_class)
    if device is None:
        print("LIVE-01 (mobile): no paired physical iPad/iPhone detected via xcrun devicectl", file=sys.stderr)
        return 1

    tree_sha = R.compute_filter_tree_sha256(repo_root, desc, ref=ref)
    proof_root = R.default_proof_root()
    challenge_file = R.challenge_path_for(proof_root, desc.filter_id, args.surface)
    if not challenge_file.is_file():
        print(
            f"LIVE-01 (mobile): no pending challenge for {desc.filter_id}/{args.surface}; run prepare-mobile first",
            file=sys.stderr,
        )
        return 1
    challenge = json.loads(challenge_file.read_text(encoding="utf-8"))
    if challenge.get("filter_tree_sha256") != tree_sha:
        print("LIVE-01 (mobile): filter changed since prepare-mobile; re-run prepare-mobile", file=sys.stderr)
        return 1
    if challenge.get("product_type") != device.product_type:
        print(
            f"LIVE-01 (mobile): selected device '{device.product_type}' does not match challenge device '{challenge.get('product_type')}'",
            file=sys.stderr,
        )
        return 1
    created_iso, age_err = _validate_challenge_freshness(challenge, args.max_challenge_age_minutes)
    if age_err is not None or created_iso is None:
        print(age_err, file=sys.stderr)
        return 1

    raw_payload, read_err = _read_mobile_payload(args)
    if read_err is not None or raw_payload is None:
        print(f"LIVE-01 (mobile): {read_err}", file=sys.stderr)
        return 1
    try:
        probe_json = json.loads(raw_payload)
    except json.JSONDecodeError as exc:
        print(f"LIVE-01 (mobile): invalid JSON ({exc})", file=sys.stderr)
        return 1

    expected_probe_sha = str(challenge.get("probe_sha256", ""))
    sanitized, san_errs = R.sanitize_probe_result(probe_json)
    val_errors = san_errs or R.validate_probe_result(
        probe_json,
        desc=desc,
        expected_surface=args.surface,
        expected_probe_sha256=expected_probe_sha,
        expected_nonce=str(challenge.get("nonce", "")),
        require_mobile_runtime=True,
    )
    if val_errors or sanitized is None:
        for item in val_errors:
            print(f"  [FAIL] {item}", file=sys.stderr)
        return 1

    receipt_file = R.receipt_path_for(proof_root, desc.filter_id, tree_sha)
    receipt = _load_or_init_receipt(receipt_file, desc, tree_sha, expected_probe_sha)
    mobile_block = receipt["targets"].setdefault(
        "mobile",
        {
            "device_class": device.device_class,
            "product_type": device.product_type,
            "os_version": device.os_version,
            "browser": "Mobile Safari",
            "is_simulator": False,
            "physical_device_verified": True,
            "simulators_booted_count": 0,
            "surfaces": {},
        },
    )
    mobile_block["device_class"] = device.device_class
    mobile_block["product_type"] = device.product_type
    mobile_block["os_version"] = device.os_version
    mobile_block["physical_device_verified"] = True
    mobile_block["simulators_booted_count"] = 0
    mobile_block["surfaces"][args.surface] = {
        "verified_at_utc": created_iso,
        "probe": sanitized,
    }
    _save_receipt(receipt_file, receipt)
    challenge_file.unlink(missing_ok=True)
    print(
        f"[record-mobile] PASS filter={desc.filter_id} surface={args.surface} "
        f"device={device.product_type} items={sanitized['discovery']['item_count']} "
        f"extracted={sanitized['summary']['extracted_count']} degraded=0 receipt={receipt_file}"
    )
    return 0


def _compute_probe_sha_in_dir(target_root: Path, desc: Any) -> tuple[str | None, str | None]:
    contract_dist = target_root / "packages/contract/dist/site-document/index.js"
    if not contract_dist.is_file():
        return None, (
            f"LIVE-01 ({desc.filter_id}): missing compiled packages/contract/dist/; "
            "run 'pnpm run build' before verifying live proof"
        )
    if desc.kind == "plugin":
        site_name = desc.filter_id.split(":", 1)[1]
        if not (target_root / "plugins" / site_name / "dist" / "index.js").is_file():
            return None, (
                f"LIVE-01 ({desc.filter_id}): missing compiled plugins/{site_name}/dist/index.js; "
                "run 'pnpm run build' before verifying live proof"
            )
    elif not (target_root / "packages/site-document-engine/dist/index.js").is_file():
        return None, (
            f"LIVE-01 ({desc.filter_id}): missing compiled packages/site-document-engine/dist/index.js; "
            "run 'pnpm run build' before verifying live proof"
        )
    meta, err = _build_probe(
        target_root,
        filter_id=desc.filter_id,
        surface=desc.required_surfaces[0],
        nonce="0" * 32,
    )
    if err is not None or meta is None:
        return None, f"LIVE-01 ({desc.filter_id}): could not verify compiled probe_sha256: {err}"
    return str(meta.get("probe_sha256", "")) or None, None


def _expected_probe_sha_for_commit(
    repo_root: Path,
    desc: Any,
    ref: str | None,
    tree_sha: str,
) -> tuple[str | None, str | None]:
    """Compute live probe_sha256 for any outgoing commit; builds isolated worktree if ref != working tree."""
    wt_sha = R.compute_filter_tree_sha256(repo_root, desc, ref=None)
    if wt_sha == tree_sha:
        return _compute_probe_sha_in_dir(repo_root, desc)
    if ref is None:
        return None, f"LIVE-01 ({desc.filter_id}): working tree hash changed during verification"

    with tempfile.TemporaryDirectory(prefix="unpolar-live-ref-wt-") as tmp:
        wt_dir = Path(tmp) / "wt"
        add = R.run_cmd(["git", "worktree", "add", "--detach", str(wt_dir), ref], repo_root, timeout=60)
        if add.returncode != 0:
            return None, f"LIVE-01 ({desc.filter_id}): failed to materialize outgoing ref '{ref}': {add.stderr.strip()}"
        try:
            if (wt_dir / "package.json").is_file():
                inst = R.run_cmd(
                    ["pnpm", "install", "--frozen-lockfile", "--offline"],
                    wt_dir,
                    timeout=120,
                )
                if inst.returncode != 0:
                    detail = (inst.stderr or inst.stdout).strip()
                    return None, f"LIVE-01 ({desc.filter_id}): 'pnpm install --frozen-lockfile --offline' failed in worktree: {detail}"
                build_err = _ensure_fresh_build(wt_dir, skip_build=False)
                if build_err is not None:
                    return None, build_err
            return _compute_probe_sha_in_dir(wt_dir, desc)
        finally:
            R.run_cmd(["git", "worktree", "remove", "--force", str(wt_dir)], repo_root, timeout=30)


def _verify_filters(
    repo_root: Path,
    filters: list[Any],
    *,
    ref: str | None,
    max_age_days: int,
    proof_root: Path,
) -> tuple[list[str], list[dict[str, Any]]]:
    errors: list[str] = []
    details: list[dict[str, Any]] = []
    for desc in filters:
        tree_sha = R.compute_filter_tree_sha256(repo_root, desc, ref=ref)
        receipt_file = R.receipt_path_for(proof_root, desc.filter_id, tree_sha)
        if not receipt_file.is_file():
            err_msg = (
                f"LIVE-01 ({desc.filter_id}): missing mandatory physical desktop+mobile proof for "
                f"filter_tree_sha256={tree_sha[:12]} (expected {receipt_file}). "
                f"Required surfaces: {', '.join(desc.required_surfaces)}."
            )
            errors.append(err_msg)
            details.append({"filter_id": desc.filter_id, "tree_sha": tree_sha, "status": "missing", "errors": [err_msg]})
            continue
        try:
            receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            err_msg = f"LIVE-01 ({desc.filter_id}): corrupt receipt JSON ({exc})"
            errors.append(err_msg)
            details.append({"filter_id": desc.filter_id, "tree_sha": tree_sha, "status": "corrupt", "errors": [err_msg]})
            continue
        live_probe_sha, probe_err = _expected_probe_sha_for_commit(repo_root, desc, ref, tree_sha)
        if probe_err is not None:
            errors.append(probe_err)
            details.append({"filter_id": desc.filter_id, "tree_sha": tree_sha, "status": "fail", "errors": [probe_err]})
            continue
        val_errs = R.validate_receipt(
            receipt,
            desc=desc,
            expected_tree_sha=tree_sha,
            expected_probe_sha256=live_probe_sha,
            max_age_days=max_age_days,
        )
        errors.extend(val_errs)
        details.append(
            {
                "filter_id": desc.filter_id,
                "tree_sha": tree_sha,
                "status": "pass" if not val_errs else "fail",
                "errors": val_errs,
            }
        )
    return errors, details


def _resolve_target_refs(args: argparse.Namespace) -> tuple[list[tuple[str, str]], bool, str | None]:
    if not getattr(args, "stdin_ref_updates", False):
        return [(args.head, args.head)], False, None
    raw = sys.stdin.read()
    if not raw.strip():
        if getattr(args, "allow_empty_ref_updates", False):
            return [], True, None
        return [], False, (
            "LIVE-01: --stdin-ref-updates received no git ref updates; "
            "run 'make install-hooks' to upgrade your .git/hooks/pre-push wrapper (or omit --stdin-ref-updates for manual HEAD checks)"
        )
    outgoing = R.parse_pre_push_ref_updates(raw)
    if not outgoing:
        return [], True, None
    return outgoing, False, None


def cmd_pre_push(repo_root: Path, args: argparse.Namespace) -> int:
    """Mandatory pre-push gate: require fresh desktop+mobile proof for every outgoing ref tip."""
    resolved_base, base_err = R.resolve_base_ref(repo_root, args.base)
    if base_err is not None or resolved_base is None:
        print(f"[pre-push] FAIL: {base_err}", file=sys.stderr)
        return 1

    target_refs, only_deletions, ref_err = _resolve_target_refs(args)
    if ref_err is not None:
        print(f"[pre-push] FAIL: {ref_err}", file=sys.stderr)
        return 1
    evidence_dir = Path(args.evidence_dir).resolve() if args.evidence_dir else None
    if only_deletions:
        summary = {"base": resolved_base, "refs": [], "changed_filters": [], "total_errors": 0, "status": "PASS"}
        _write_evidence(
            evidence_dir,
            summary,
            ["# Verify Live Sites Pre-Push Summary", "", "- No outgoing filter commits: `PASS`"],
        )
        print("[pre-push] PASS (no outgoing ref updates)")
        return 0

    proof_root = R.default_proof_root()
    all_errors: list[str] = []
    all_notes: list[str] = []
    all_details: list[dict[str, Any]] = []
    verified_filter_ids: list[str] = []

    for ref_label, ref_sha in target_refs:
        changed_filters, notes, diff_err = R.detect_changed_filters(
            repo_root,
            base_ref=resolved_base,
            head_ref=ref_sha,
        )
        if diff_err is not None:
            print(f"[pre-push] FAIL ({ref_label}): {diff_err}", file=sys.stderr)
            return 1
        all_notes.extend(notes)
        if not changed_filters:
            continue
        ref_errors, ref_details = _verify_filters(
            repo_root,
            changed_filters,
            ref=ref_sha,
            max_age_days=args.max_age_days,
            proof_root=proof_root,
        )
        for item in ref_errors:
            all_errors.append(f"[{ref_label}] {item}")
        all_details.extend({"ref": ref_label, **d} for d in ref_details)
        verified_filter_ids.extend(f"{ref_label}:{d.filter_id}" for d in changed_filters)

    for note in all_notes:
        print(f"  [note] {note}")
    for err in all_errors:
        print(f"  [FAIL] {err}", file=sys.stderr)

    summary = {
        "base": resolved_base,
        "refs": [r for r, _ in target_refs],
        "changed_filters": verified_filter_ids,
        "notes": all_notes,
        "results": all_details,
        "total_errors": len(all_errors),
        "status": "PASS" if not all_errors else "FAIL",
    }
    lines = [
        "# Verify Live Sites Pre-Push Summary",
        "",
        f"- Base: `{resolved_base}`",
        f"- Refs checked: `{', '.join(r for r, _ in target_refs)}`",
        f"- Changed live filters: `{', '.join(verified_filter_ids) or '0'}`",
        f"- Total errors: `{len(all_errors)}`",
        f"- Overall: `{summary['status']}`",
    ]
    _write_evidence(evidence_dir, summary, lines)

    if all_errors:
        print(
            "[pre-push] FAIL: added or modified filters require fresh physical Desktop macOS Safari "
            "and physical Mobile iPadOS/iOS Safari verification. See .agents/skills/verify-live-sites/SKILL.md.",
            file=sys.stderr,
        )
        return 1
    if not verified_filter_ids:
        print("[pre-push] PASS (0 live filters changed)")
    else:
        print(f"[pre-push] PASS ({len(verified_filter_ids)} live filter(s) verified on physical desktop + mobile)")
    return 0


def cmd_verify_proof(repo_root: Path, args: argparse.Namespace) -> int:
    """Verify stored physical desktop+mobile proof for one filter or all changed filters."""
    if args.filter:
        ref = None if args.working_tree else "HEAD"
        desc, err = _resolve_filter(repo_root, args.filter, ref=ref)
        if err is not None or desc is None:
            print(err, file=sys.stderr)
            return 1
        errors, _ = _verify_filters(
            repo_root,
            [desc],
            ref=ref,
            max_age_days=args.max_age_days,
            proof_root=R.default_proof_root(),
        )
        for item in errors:
            print(f"  [FAIL] {item}", file=sys.stderr)
        if errors:
            print(f"[verify-proof] FAIL ({len(errors)} error(s))", file=sys.stderr)
            return 1
        print(f"[verify-proof] PASS ({desc.filter_id})")
        return 0
    return cmd_pre_push(repo_root, args)


def run_self_test() -> int:
    """Run disposable positive and negative gate checks without touching repository state."""
    st_path = SCRIPT_DIR / "live_selftest.py"
    spec = importlib.util.spec_from_file_location("live_selftest", st_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load live_selftest.py from {st_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_selftest"] = mod
    spec.loader.exec_module(mod)
    return int(mod.run_self_test(R, _verify_filters, _save_receipt, _build_probe, _utc_now_iso()))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="verify_live_sites.py")
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--self-test", action="store_true")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("doctor")

    bp = sub.add_parser("build-probe")
    bp.add_argument("--filter", required=True)
    bp.add_argument("--surface", default="page")
    bp.add_argument("--nonce", default="")
    bp.add_argument("--out-dir", default="/tmp/verify-live-sites-probes")
    bp.add_argument("--skip-build", action="store_true")

    rd = sub.add_parser("run-desktop")
    rd.add_argument("--filter", required=True)
    rd.add_argument("--surface", required=True)
    rd.add_argument("--working-tree", action="store_true")
    rd.add_argument("--allow-extra-surface", action="store_true")

    pm = sub.add_parser("prepare-mobile")
    pm.add_argument("--filter", required=True)
    pm.add_argument("--surface", required=True)
    pm.add_argument("--device-class", choices=["ipad", "iphone"], default=None)
    pm.add_argument("--working-tree", action="store_true")
    pm.add_argument("--copy-probe", action="store_true")

    rm = sub.add_parser("record-mobile")
    rm.add_argument("--filter", required=True)
    rm.add_argument("--surface", required=True)
    rm.add_argument("--device-class", choices=["ipad", "iphone"], default=None)
    rm.add_argument("--working-tree", action="store_true")
    rm.add_argument("--from-clipboard", action="store_true")
    rm.add_argument("--result-file", default=None)
    rm.add_argument("--max-challenge-age-minutes", type=int, default=R.MAX_CHALLENGE_AGE_MINUTES)

    pp = sub.add_parser("pre-push")
    pp.add_argument("--base", default=None)
    pp.add_argument("--head", default="HEAD")
    pp.add_argument("--stdin-ref-updates", action="store_true")
    pp.add_argument("--allow-empty-ref-updates", action="store_true")
    pp.add_argument("--max-age-days", type=int, default=R.DEFAULT_MAX_PROOF_AGE_DAYS)
    pp.add_argument("--evidence-dir", default=None)

    vp = sub.add_parser("verify-proof")
    vp.add_argument("--filter", default=None)
    vp.add_argument("--base", default=None)
    vp.add_argument("--head", default="HEAD")
    vp.add_argument("--working-tree", action="store_true")
    vp.add_argument("--max-age-days", type=int, default=R.DEFAULT_MAX_PROOF_AGE_DAYS)
    vp.add_argument("--evidence-dir", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.self_test:
        return run_self_test()
    repo_root = args.repo_root.resolve()
    if args.command == "doctor":
        return cmd_doctor(repo_root)
    if args.command == "build-probe":
        return cmd_build_probe(repo_root, args)
    if args.command == "run-desktop":
        return cmd_run_desktop(repo_root, args)
    if args.command == "prepare-mobile":
        return cmd_prepare_mobile(repo_root, args)
    if args.command == "record-mobile":
        return cmd_record_mobile(repo_root, args)
    if args.command == "pre-push":
        return cmd_pre_push(repo_root, args)
    if args.command == "verify-proof":
        return cmd_verify_proof(repo_root, args)
    print(
        "Usage: verify_live_sites.py [--self-test | doctor | build-probe | run-desktop | prepare-mobile | record-mobile | verify-proof | pre-push]",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
