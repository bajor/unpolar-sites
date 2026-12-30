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


def _build_probe(
    repo_root: Path,
    *,
    filter_id: str,
    surface: str,
    nonce: str,
    out_path: Path,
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
        "--out",
        str(out_path),
    ]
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


def _load_or_init_receipt(receipt_file: Path, desc: Any, tree_sha: str) -> dict[str, Any]:
    if receipt_file.is_file():
        try:
            loaded = json.loads(receipt_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and loaded.get("filter_tree_sha256") == tree_sha:
                return loaded
        except json.JSONDecodeError:
            pass
    return {
        "schema_version": R.RECEIPT_SCHEMA_VERSION,
        "filter_id": desc.filter_id,
        "filter_name": desc.name,
        "filter_tree_sha256": tree_sha,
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

    for tool in ("git", "node", "osascript", "xcrun"):
        if shutil.which(tool) is None:
            errors.append(f"doctor: required tool '{tool}' not found on PATH")

    if not PROBE_BUILDER.is_file():
        errors.append(f"doctor: missing probe builder script {PROBE_BUILDER}")

    if platform.system() == "Darwin" and shutil.which("xcrun") is not None:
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
    tree_sha = R.compute_filter_tree_sha256(repo_root, desc, ref=None)
    nonce = args.nonce or secrets.token_hex(16)
    out_dir = Path(args.out_dir).resolve()
    safe = R.filter_storage_key(desc.filter_id)
    out_js = out_dir / f"{safe}-{args.surface}.probe.js"
    oneline_js = out_dir / f"{safe}-{args.surface}.oneline.js"
    meta, build_err = _build_probe(
        repo_root,
        filter_id=desc.filter_id,
        surface=args.surface,
        nonce=nonce,
        out_path=out_js,
        oneline_out_path=oneline_js,
    )
    if build_err is not None or meta is None:
        print(f"LIVE-01: {build_err}", file=sys.stderr)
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


def _ensure_head_clean_for_filter(repo_root: Path, desc: Any, ref: str | None, tree_sha: str) -> str | None:
    if ref != "HEAD":
        return None
    wt_sha = R.compute_filter_tree_sha256(repo_root, desc, ref=None)
    if wt_sha != tree_sha:
        return (
            f"LIVE-01 ({desc.filter_id}): uncommitted filter edits differ from HEAD; "
            "commit changes and run 'pnpm run build' first (or pass --working-tree for iteration)"
        )
    return None


def cmd_run_desktop(repo_root: Path, args: argparse.Namespace) -> int:
    """Execute the live probe in Desktop macOS Safari and record the verified desktop proof."""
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
    nonce = secrets.token_hex(16)
    with tempfile.TemporaryDirectory(prefix="unpolar-live-desktop-") as tmp:
        probe_file = Path(tmp) / "probe.js"
        meta, build_err = _build_probe(
            repo_root,
            filter_id=desc.filter_id,
            surface=args.surface,
            nonce=nonce,
            out_path=probe_file,
        )
        if build_err is not None or meta is None:
            print(f"LIVE-01: {build_err}", file=sys.stderr)
            return 1
        allowed_hosts = sorted({pat[len("https://") :].split("/", 1)[0].lower() for pat in desc.matches if pat.startswith("https://")})
        raw_out, run_err = _run_safari_javascript(repo_root, allowed_hosts, probe_file)
        if run_err is not None or raw_out is None:
            print(f"LIVE-01 (desktop): {run_err}", file=sys.stderr)
            return 1

    try:
        probe_json = json.loads(raw_out)
    except json.JSONDecodeError as exc:
        print(f"LIVE-01 (desktop): Safari returned non-JSON output ({exc})", file=sys.stderr)
        return 1

    val_errors = R.validate_probe_result(
        probe_json,
        desc=desc,
        expected_surface=args.surface,
        expected_probe_sha256=meta["probe_sha256"],
        expected_nonce=nonce,
        require_mobile_runtime=False,
    )
    if val_errors:
        for item in val_errors:
            print(f"  [FAIL] {item}", file=sys.stderr)
        return 1

    proof_root = R.default_proof_root()
    receipt_file = R.receipt_path_for(proof_root, desc.filter_id, tree_sha)
    receipt = _load_or_init_receipt(receipt_file, desc, tree_sha)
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
        "probe": probe_json,
    }
    _save_receipt(receipt_file, receipt)
    print(
        f"[run-desktop] PASS filter={desc.filter_id} surface={args.surface} "
        f"items={probe_json['discovery']['item_count']} extracted={probe_json['summary']['extracted_count']} "
        f"degraded=0 receipt={receipt_file}"
    )
    return 0


def _select_mobile_device(devices: list[Any], preferred_class: str | None) -> Any | None:
    if not devices:
        return None
    if preferred_class == "ipad":
        return next((d for d in devices if d.device_class == "physical-ipad"), None)
    if preferred_class == "iphone":
        return next((d for d in devices if d.device_class == "physical-iphone"), None)
    return devices[0]


def cmd_prepare_mobile(repo_root: Path, args: argparse.Namespace) -> int:
    """Verify physical mobile device presence and generate a nonce-bound Mobile Safari probe."""
    ref = None if args.working_tree else "HEAD"
    desc, err = _resolve_filter(repo_root, args.filter, ref=ref)
    if err is not None or desc is None:
        print(err, file=sys.stderr)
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
    nonce = secrets.token_hex(16)
    proof_root = R.default_proof_root()
    out_dir = proof_root / "_probes"
    safe = R.filter_storage_key(desc.filter_id)
    out_js = out_dir / f"{safe}-{args.surface}-mobile.probe.js"
    oneline_js = out_dir / f"{safe}-{args.surface}-mobile.oneline.js"

    meta, build_err = _build_probe(
        repo_root,
        filter_id=desc.filter_id,
        surface=args.surface,
        nonce=nonce,
        out_path=out_js,
        oneline_out_path=oneline_js,
    )
    if build_err is not None or meta is None:
        print(f"LIVE-01 (mobile): {build_err}", file=sys.stderr)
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
        f"  3. Run: python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py "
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


def cmd_record_mobile(repo_root: Path, args: argparse.Namespace) -> int:
    """Validate nonce-bound Mobile Safari probe JSON against a live physical device and save receipt."""
    ref = None if args.working_tree else "HEAD"
    desc, err = _resolve_filter(repo_root, args.filter, ref=ref)
    if err is not None or desc is None:
        print(err, file=sys.stderr)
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

    raw_payload, read_err = _read_mobile_payload(args)
    if read_err is not None or raw_payload is None:
        print(f"LIVE-01 (mobile): {read_err}", file=sys.stderr)
        return 1
    try:
        probe_json = json.loads(raw_payload)
    except json.JSONDecodeError as exc:
        print(f"LIVE-01 (mobile): invalid JSON ({exc})", file=sys.stderr)
        return 1

    val_errors = R.validate_probe_result(
        probe_json,
        desc=desc,
        expected_surface=args.surface,
        expected_probe_sha256=str(challenge.get("probe_sha256", "")),
        expected_nonce=str(challenge.get("nonce", "")),
        require_mobile_runtime=True,
    )
    if val_errors:
        for item in val_errors:
            print(f"  [FAIL] {item}", file=sys.stderr)
        return 1

    receipt_file = R.receipt_path_for(proof_root, desc.filter_id, tree_sha)
    receipt = _load_or_init_receipt(receipt_file, desc, tree_sha)
    mobile_block = receipt["targets"].setdefault(
        "mobile",
        {
            "device_class": device.device_class,
            "product_type": device.product_type,
            "os_version": device.os_version,
            "browser": "Mobile Safari",
            "is_simulator": False,
            "physical_device_verified": True,
            "surfaces": {},
        },
    )
    mobile_block["device_class"] = device.device_class
    mobile_block["product_type"] = device.product_type
    mobile_block["os_version"] = device.os_version
    mobile_block["physical_device_verified"] = True
    mobile_block["surfaces"][args.surface] = {
        "verified_at_utc": _utc_now_iso(),
        "probe": probe_json,
    }
    _save_receipt(receipt_file, receipt)
    challenge_file.unlink(missing_ok=True)
    print(
        f"[record-mobile] PASS filter={desc.filter_id} surface={args.surface} "
        f"device={device.product_type} items={probe_json['discovery']['item_count']} "
        f"extracted={probe_json['summary']['extracted_count']} degraded=0 receipt={receipt_file}"
    )
    return 0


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
        val_errs = R.validate_receipt(
            receipt,
            desc=desc,
            expected_tree_sha=tree_sha,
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


def cmd_pre_push(repo_root: Path, args: argparse.Namespace) -> int:
    """Mandatory pre-push gate: require fresh desktop+mobile physical proof for every added/changed filter."""
    resolved_base, base_err = R.resolve_base_ref(repo_root, args.base)
    if base_err is not None or resolved_base is None:
        print(f"[pre-push] FAIL: {base_err}", file=sys.stderr)
        return 1

    changed_filters, notes, diff_err = R.detect_changed_filters(
        repo_root,
        base_ref=resolved_base,
        head_ref=args.head,
    )
    if diff_err is not None:
        print(f"[pre-push] FAIL: {diff_err}", file=sys.stderr)
        return 1

    for note in notes:
        print(f"  [note] {note}")

    evidence_dir = Path(args.evidence_dir).resolve() if args.evidence_dir else None
    if not changed_filters:
        summary = {
            "base": resolved_base,
            "head": args.head,
            "changed_filters": [],
            "notes": notes,
            "total_errors": 0,
            "status": "PASS",
        }
        lines = [
            "# Verify Live Sites Pre-Push Summary",
            "",
            f"- Base: `{resolved_base}`",
            f"- Changed live filters: `0`",
            "- Overall: `PASS`",
        ]
        _write_evidence(evidence_dir, summary, lines)
        print("[pre-push] PASS (0 live filters changed)")
        return 0

    proof_root = R.default_proof_root()
    errors, details = _verify_filters(
        repo_root,
        changed_filters,
        ref=args.head,
        max_age_days=args.max_age_days,
        proof_root=proof_root,
    )
    for err in errors:
        print(f"  [FAIL] {err}", file=sys.stderr)
    summary = {
        "base": resolved_base,
        "head": args.head,
        "changed_filters": [d.filter_id for d in changed_filters],
        "notes": notes,
        "results": details,
        "total_errors": len(errors),
        "status": "PASS" if not errors else "FAIL",
    }
    lines = [
        "# Verify Live Sites Pre-Push Summary",
        "",
        f"- Base: `{resolved_base}`",
        f"- Changed live filters: `{', '.join(d.filter_id for d in changed_filters)}`",
        f"- Total errors: `{len(errors)}`",
        f"- Overall: `{summary['status']}`",
    ]
    _write_evidence(evidence_dir, summary, lines)
    if errors:
        print(
            "[pre-push] FAIL: added or modified filters require fresh physical Desktop macOS Safari "
            "and physical Mobile iPadOS/iOS Safari verification. See .agents/skills/verify-live-sites/SKILL.md.",
            file=sys.stderr,
        )
        return 1
    print(f"[pre-push] PASS ({len(changed_filters)} live filter(s) verified on physical desktop + mobile)")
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


def _sample_probe(filter_id: str, surface: str, url_host: str, *, mobile: bool, degraded: int = 0, leak: int = 0) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "filter_id": filter_id,
        "surface": surface,
        "nonce": "a" * 32,
        "probe_sha256": "b" * 64,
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
        "discovery": {"kind": "Items", "item_count": 4},
        "summary": {
            "extracted_count": 4,
            "empty_text_count": 0,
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


def _fixture_git(repo: Path, *args: str) -> None:
    proc = R.run_cmd(["git", "-c", "commit.gpgsign=false", "-c", "init.templateDir=", *args], repo)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")


def _make_valid_receipt(desc: Any, tree_sha: str, url_host: str) -> dict[str, Any]:
    now = _utc_now_iso()
    return {
        "schema_version": R.RECEIPT_SCHEMA_VERSION,
        "filter_id": desc.filter_id,
        "filter_tree_sha256": tree_sha,
        "targets": {
            "desktop": {
                "device_class": "physical-mac",
                "is_simulator": False,
                "os_version": "26.5.2",
                "browser": "Safari 26.5.2",
                "surfaces": {
                    s: {"verified_at_utc": now, "probe": _sample_probe(desc.filter_id, s, url_host, mobile=False)}
                    for s in desc.required_surfaces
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
                    s: {"verified_at_utc": now, "probe": _sample_probe(desc.filter_id, s, url_host, mobile=True)}
                    for s in desc.required_surfaces
                },
            },
        },
    }


def run_self_test() -> int:
    """Run disposable positive and negative gate checks without touching repository state."""
    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="verify-live-sites-selftest-") as tmp:
        repo = Path(tmp) / "repo"
        proof_root = Path(tmp) / "proofs"
        repo.mkdir(parents=True)
        _fixture_git(repo, "init", "-b", "main")
        _fixture_git(repo, "config", "user.name", "SelfTest")
        _fixture_git(repo, "config", "user.email", "selftest@unpolar.invalid")
        (repo / "packages/contract/src").mkdir(parents=True)
        (repo / "packages/contract/src/version.ts").write_text("export const CONTRACT_VERSION = 2;\n", encoding="utf-8")
        (repo / "plugins/x/src").mkdir(parents=True)
        (repo / "plugins/x/plugin.json").write_text(
            json.dumps({"schema": 1, "siteId": "x", "name": "X", "matches": ["https://x.com/*"], "reads": ["post text"]}) + "\n",
            encoding="utf-8",
        )
        (repo / "plugins/x/src/index.ts").write_text("export const v = 1;\n", encoding="utf-8")
        _fixture_git(repo, "add", "-A")
        _fixture_git(repo, "commit", "-m", "init")
        _fixture_git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

        # 1. Docs-only change requires 0 live filters.
        (repo / "README.md").write_text("# docs\n", encoding="utf-8")
        _fixture_git(repo, "add", "README.md")
        _fixture_git(repo, "commit", "-m", "docs")
        changed, _, err = R.detect_changed_filters(repo, base_ref="origin/main")
        if err or changed:
            errors.append(f"docs-only change should require 0 filters, got {changed} ({err})")

        # 2. Plugin edit without receipt must fail closed.
        (repo / "plugins/x/src/index.ts").write_text("export const v = 2;\n", encoding="utf-8")
        _fixture_git(repo, "add", "plugins/x/src/index.ts")
        _fixture_git(repo, "commit", "-m", "edit x")
        changed, _, _ = R.detect_changed_filters(repo, base_ref="origin/main")
        miss_errs, _ = _verify_filters(repo, changed, ref="HEAD", max_age_days=7, proof_root=proof_root)
        if not miss_errs:
            errors.append("missing receipt must fail")

        # 3. Valid desktop+mobile receipt passes.
        desc = changed[0]
        sha = R.compute_filter_tree_sha256(repo, desc, ref="HEAD")
        rec_file = R.receipt_path_for(proof_root, desc.filter_id, sha)
        valid = _make_valid_receipt(desc, sha, "x.com")
        _save_receipt(rec_file, valid)
        pass_errs, _ = _verify_filters(repo, changed, ref="HEAD", max_age_days=7, proof_root=proof_root)
        if pass_errs:
            errors.append(f"valid receipt failed: {pass_errs}")

        # 4. Simulator substitution must fail.
        sim = json.loads(json.dumps(valid))
        sim["targets"]["mobile"]["is_simulator"] = True
        if not R.validate_receipt(sim, desc=desc, expected_tree_sha=sha):
            errors.append("simulator substitution must fail")

        # 5. Missing thread surface must fail.
        no_thread = json.loads(json.dumps(valid))
        del no_thread["targets"]["mobile"]["surfaces"]["thread"]
        if not R.validate_receipt(no_thread, desc=desc, expected_tree_sha=sha):
            errors.append("missing mobile thread surface must fail")

        # 6. Degraded > 0 or author leak > 0 must fail.
        degraded = json.loads(json.dumps(valid))
        degraded["targets"]["desktop"]["surfaces"]["feed"]["probe"] = _sample_probe("plugin:x", "feed", "x.com", mobile=False, degraded=1)
        if not R.validate_receipt(degraded, desc=desc, expected_tree_sha=sha):
            errors.append("degraded_count=1 must fail")

        # 7. Editing 1 byte invalidates receipt via filter_tree_sha256.
        (repo / "plugins/x/src/index.ts").write_text("export const v = 3;\n", encoding="utf-8")
        _fixture_git(repo, "add", "plugins/x/src/index.ts")
        _fixture_git(repo, "commit", "-m", "edit x again")
        stale_errs, _ = _verify_filters(repo, changed, ref="HEAD", max_age_days=7, proof_root=proof_root)
        if not stale_errs:
            errors.append("1-byte edit must invalidate prior receipt")

    for item in errors:
        print(f"  [FAIL] {item}", file=sys.stderr)
    status = "PASS" if not errors else "FAIL"
    print(f"[self-test] {status} (cases=7, errors={len(errors)})")
    print(f"Overall: {status} (total_errors={len(errors)})")
    return 0 if not errors else 1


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

    pp = sub.add_parser("pre-push")
    pp.add_argument("--base", default=None)
    pp.add_argument("--head", default="HEAD")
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
    print("Usage: verify_live_sites.py [--self-test | doctor | build-probe | run-desktop | prepare-mobile | record-mobile | verify-proof | pre-push]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
