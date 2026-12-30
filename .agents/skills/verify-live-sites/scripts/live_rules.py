"""Filter discovery, tree hashing, physical-device detection, and receipt validation."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCRUBBED_GIT_ENV_VARS: tuple[str, ...] = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
)

RECEIPT_SCHEMA_VERSION = 1
DEFAULT_MAX_PROOF_AGE_DAYS = 7
MAX_FUTURE_SKEW_SECONDS = 300

PLUGIN_REQUIRED_SURFACES: dict[str, tuple[str, ...]] = {
    "plugin:x": ("feed", "thread"),
    "plugin:instagram": ("feed", "permalink", "comments"),
}

SYNTHETIC_DOMAINS = frozenset({"example.com", "example.org", "example.net"})
SYNTHETIC_DOMAIN_SUFFIXES = (".example", ".invalid", ".localhost", ".test")

PHYSICAL_MOBILE_PRODUCT_RE = re.compile(r"^(?:iPad|iPhone)\d+,\d+$")
HYGIENE_LEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("machine-local path", re.compile(r"(?:/Users/[A-Za-z0-9._-]+/|/home/[A-Za-z0-9._-]+/|C:\\Users\\)")),
    ("auth bearer token", re.compile(r"\bBearer\s+[A-Za-z0-9._-]{16,}")),
    ("session cookie", re.compile(r"\b(?:auth_token|ct0|sessionid|csrftoken)=[A-Za-z0-9._-]{8,}")),
    ("device identifier UUID", re.compile(r"\b[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}\b")),
)


@dataclass(frozen=True)
class FilterDescriptor:
    """One verifiable site plugin or declarative site document."""

    filter_id: str
    kind: str
    name: str
    matches: tuple[str, ...]
    required_surfaces: tuple[str, ...]
    synthetic_only: bool
    source_prefixes: tuple[str, ...]


@dataclass(frozen=True)
class PhysicalMobileDevice:
    """Sanitized summary of a physical iPad/iPhone from xcrun devicectl."""

    product_type: str
    device_class: str
    os_version: str
    pairing_state: str
    developer_mode: str
    tunnel_state: str


def sanitized_env() -> dict[str, str]:
    """Return environment with git hook override variables removed."""
    env = dict(os.environ)
    for var in SCRUBBED_GIT_ENV_VARS:
        env.pop(var, None)
    return env


def run_cmd(args: list[str], cwd: Path, *, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    """Run a subprocess returning decoded text output."""
    return subprocess.run(
        args,
        cwd=str(cwd),
        env=sanitized_env(),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def run_cmd_bytes(args: list[str], cwd: Path, *, timeout: int = 60) -> subprocess.CompletedProcess[bytes]:
    """Run a subprocess returning raw bytes."""
    return subprocess.run(
        args,
        cwd=str(cwd),
        env=sanitized_env(),
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def default_proof_root() -> Path:
    """Return local proof cache root outside the repository."""
    override = os.environ.get("UNPOLAR_LIVE_PROOF_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(xdg) if xdg and Path(xdg).is_absolute() else (Path.home() / ".cache")
    return (base / "unpolar-sites" / "live-device-proofs").resolve()


def filter_storage_key(filter_id: str) -> str:
    """Map filter_id to a filesystem-safe directory name."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", filter_id)


def receipt_path_for(proof_root: Path, filter_id: str, tree_sha: str) -> Path:
    """Compute receipt JSON path keyed by filter_id and filter_tree_sha256."""
    return proof_root / filter_storage_key(filter_id) / f"{tree_sha}.json"


def challenge_path_for(proof_root: Path, filter_id: str, surface: str) -> Path:
    """Compute pending mobile challenge path for a filter surface."""
    safe_surface = re.sub(r"[^A-Za-z0-9._-]+", "_", surface)
    return proof_root / "_challenges" / f"{filter_storage_key(filter_id)}__{safe_surface}.json"


def resolve_base_ref(repo_root: Path, explicit_base: str | None) -> tuple[str | None, str | None]:
    """Resolve base git ref for diffing changed filters."""
    if explicit_base:
        if run_cmd(["git", "rev-parse", "--verify", f"{explicit_base}^{{commit}}"], repo_root).returncode != 0:
            return None, f"LIVE-01: base ref '{explicit_base}' could not be resolved"
        return explicit_base, None
    if run_cmd(["git", "rev-parse", "--verify", "origin/main^{commit}"], repo_root).returncode == 0:
        return "origin/main", None
    if run_cmd(["git", "remote", "get-url", "origin"], repo_root).returncode == 0:
        return None, "LIVE-01: 'origin/main' not found locally; run 'git fetch origin'"
    branch = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], repo_root).stdout.strip()
    if branch != "main" and run_cmd(["git", "rev-parse", "--verify", "main^{commit}"], repo_root).returncode == 0:
        return "main", None
    if run_cmd(["git", "rev-parse", "--verify", "HEAD^{commit}"], repo_root).returncode == 0:
        return "HEAD", None
    return None, "LIVE-01: repository has no commits to compare against"


def _read_tree_blob(repo_root: Path, ref: str | None, rel_path: str) -> bytes | None:
    if ref is None:
        target = repo_root / rel_path
        return target.read_bytes() if target.is_file() else None
    proc = run_cmd_bytes(["git", "show", f"{ref}:{rel_path}"], repo_root)
    return proc.stdout if proc.returncode == 0 else None


def _list_tree_paths(repo_root: Path, ref: str | None) -> list[str]:
    if ref is None:
        proc = run_cmd_bytes(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            repo_root,
        )
        if proc.returncode != 0:
            return []
        return sorted(
            item.decode("utf-8", "replace")
            for item in proc.stdout.split(b"\x00")
            if item and (repo_root / item.decode("utf-8", "replace")).is_file()
        )
    proc = run_cmd_bytes(["git", "ls-tree", "-r", "--name-only", "-z", ref], repo_root)
    if proc.returncode != 0:
        return []
    return sorted(item.decode("utf-8", "replace") for item in proc.stdout.split(b"\x00") if item)


def _extract_host(pattern: str) -> str:
    if not pattern.startswith("https://"):
        return ""
    return pattern[len("https://") :].split("/", 1)[0].lower()


def is_synthetic_only_matches(matches: tuple[str, ...]) -> bool:
    """Return True if every match host is an RFC 2606 synthetic example domain."""
    if not matches:
        return False
    for pat in matches:
        host = _extract_host(pat)
        if not host:
            return False
        if host in SYNTHETIC_DOMAINS or any(host.endswith(f".{d}") for d in SYNTHETIC_DOMAINS):
            continue
        if host.endswith(SYNTHETIC_DOMAIN_SUFFIXES):
            continue
        return False
    return True


def _load_json_dict(raw: bytes | None) -> dict[str, Any] | None:
    if raw is None:
        return None
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def discover_filters(repo_root: Path, ref: str | None = "HEAD") -> dict[str, FilterDescriptor]:
    """Discover all bundled plugins and declarative site documents in ref (or working tree)."""
    paths = _list_tree_paths(repo_root, ref)
    filters: dict[str, FilterDescriptor] = {}

    for rel in paths:
        parts = Path(rel).parts
        if len(parts) == 3 and parts[0] == "plugins" and parts[2] == "plugin.json":
            site_name = parts[1]
            data = _load_json_dict(_read_tree_blob(repo_root, ref, rel))
            if data is None:
                continue
            raw_matches = data.get("matches")
            matches = tuple(m for m in raw_matches if isinstance(m, str)) if isinstance(raw_matches, list) else ()
            filter_id = f"plugin:{site_name}"
            surfaces = PLUGIN_REQUIRED_SURFACES.get(filter_id, ("page",))
            filters[filter_id] = FilterDescriptor(
                filter_id=filter_id,
                kind="plugin",
                name=str(data.get("name", site_name)),
                matches=matches,
                required_surfaces=surfaces,
                synthetic_only=is_synthetic_only_matches(matches),
                source_prefixes=(
                    f"plugins/{site_name}/src/",
                    f"plugins/{site_name}/plugin.json",
                    f"plugins/{site_name}/package.json",
                    "packages/contract/src/",
                ),
            )
        elif len(parts) == 2 and parts[0] == "documents" and rel.endswith(".json"):
            slug = Path(rel).stem
            data = _load_json_dict(_read_tree_blob(repo_root, ref, rel))
            if data is None:
                continue
            raw_matches = data.get("matches")
            matches = tuple(m for m in raw_matches if isinstance(m, str)) if isinstance(raw_matches, list) else ()
            filter_id = f"document:{slug}"
            filters[filter_id] = FilterDescriptor(
                filter_id=filter_id,
                kind="document",
                name=str(data.get("name", slug)),
                matches=matches,
                required_surfaces=("page",),
                synthetic_only=is_synthetic_only_matches(matches),
                source_prefixes=(
                    rel,
                    "packages/site-document-engine/src/",
                    "packages/contract/src/site-document/",
                ),
            )
    return filters


def _matches_prefix(rel_path: str, prefix: str) -> bool:
    if prefix.endswith("/"):
        return rel_path.startswith(prefix)
    return rel_path == prefix


def compute_filter_tree_sha256(repo_root: Path, desc: FilterDescriptor, ref: str | None = "HEAD") -> str:
    """Compute a deterministic SHA-256 over all source and manifest files defining a filter."""
    paths = [
        p
        for p in _list_tree_paths(repo_root, ref)
        if any(_matches_prefix(p, pref) for pref in desc.source_prefixes)
    ]
    hasher = hashlib.sha256()
    hasher.update(desc.filter_id.encode("utf-8"))
    hasher.update(b"\x00")
    for rel in sorted(paths):
        blob = _read_tree_blob(repo_root, ref, rel)
        if blob is None:
            continue
        hasher.update(rel.encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(str(len(blob)).encode("ascii"))
        hasher.update(b"\x00")
        hasher.update(blob)
        hasher.update(b"\x00")
    return hasher.hexdigest()


def _changed_paths_in_range(repo_root: Path, base_ref: str, head_ref: str) -> tuple[list[str], str | None]:
    mb_proc = run_cmd(["git", "merge-base", base_ref, head_ref], repo_root)
    if mb_proc.returncode != 0 or not mb_proc.stdout.strip():
        return [], f"LIVE-01: no merge-base between '{base_ref}' and '{head_ref}'"
    merge_base = mb_proc.stdout.strip()
    diff_proc = run_cmd_bytes(
        ["git", "diff", "--name-only", "--no-renames", "-z", f"{merge_base}..{head_ref}"],
        repo_root,
    )
    if diff_proc.returncode != 0:
        return [], f"LIVE-01: git diff failed for {merge_base}..{head_ref}"
    changed = sorted(item.decode("utf-8", "replace") for item in diff_proc.stdout.split(b"\x00") if item)
    return changed, None


def detect_changed_filters(
    repo_root: Path,
    *,
    base_ref: str,
    head_ref: str = "HEAD",
) -> tuple[list[FilterDescriptor], list[str], str | None]:
    """Identify filters added or modified between merge-base(base_ref, head_ref) and head_ref."""
    changed_paths, err = _changed_paths_in_range(repo_root, base_ref, head_ref)
    if err is not None:
        return [], [], err

    all_filters = discover_filters(repo_root, ref=head_ref)
    affected_ids: set[str] = set()
    for rel in changed_paths:
        for fid, desc in all_filters.items():
            if any(_matches_prefix(rel, pref) for pref in desc.source_prefixes):
                affected_ids.add(fid)

    required: list[FilterDescriptor] = []
    skipped_notes: list[str] = []
    for fid in sorted(affected_ids):
        desc = all_filters[fid]
        if desc.synthetic_only:
            skipped_notes.append(
                f"{fid}: RFC 2606 synthetic-only example matches ({', '.join(desc.matches)}); covered by make check-documents"
            )
        else:
            required.append(desc)
    return required, skipped_notes, None


def detect_physical_mobile_devices(repo_root: Path) -> tuple[list[PhysicalMobileDevice], str | None]:
    """Query xcrun devicectl for paired physical iPad/iPhone hardware (never simulators)."""
    with tempfile.TemporaryDirectory(prefix="unpolar-devicectl-") as tmp:
        out_file = Path(tmp) / "devices.json"
        proc = run_cmd(
            ["xcrun", "devicectl", "list", "devices", "--json-output", str(out_file)],
            repo_root,
            timeout=30,
        )
        if proc.returncode != 0 or not out_file.is_file():
            detail = (proc.stderr or proc.stdout).strip()
            return [], f"xcrun devicectl failed: {detail or 'no JSON output'}"
        try:
            payload = json.loads(out_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return [], f"invalid devicectl JSON: {exc}"

    raw_devices = payload.get("result", {}).get("devices", [])
    if not isinstance(raw_devices, list):
        return [], "devicectl JSON missing result.devices array"

    devices: list[PhysicalMobileDevice] = []
    for entry in raw_devices:
        if not isinstance(entry, dict):
            continue
        hw = entry.get("hardwareProperties", {})
        conn = entry.get("connectionProperties", {})
        dev = entry.get("deviceProperties", {})
        if not isinstance(hw, dict) or not isinstance(conn, dict) or not isinstance(dev, dict):
            continue
        if hw.get("reality") != "physical":
            continue
        product = str(hw.get("productType", ""))
        if not PHYSICAL_MOBILE_PRODUCT_RE.match(product):
            continue
        if conn.get("pairingState") != "paired":
            continue
        device_class = "physical-ipad" if product.startswith("iPad") else "physical-iphone"
        devices.append(
            PhysicalMobileDevice(
                product_type=product,
                device_class=device_class,
                os_version=str(dev.get("osVersionNumber", "unknown")),
                pairing_state=str(conn.get("pairingState", "unknown")),
                developer_mode=str(dev.get("developerModeStatus", "unknown")),
                tunnel_state=str(conn.get("tunnelState", "unknown")),
            )
        )
    devices.sort(key=lambda d: (0 if d.device_class == "physical-ipad" else 1, d.product_type))
    return devices, None


def scan_hygiene_leaks(payload: Any) -> list[str]:
    """Ensure receipt/probe JSON contains zero machine paths, tokens, cookies, or device UUIDs."""
    raw = json.dumps(payload, sort_keys=True)
    errors: list[str] = []
    for label, pattern in HYGIENE_LEAK_PATTERNS:
        if pattern.search(raw):
            errors.append(f"HYG-01: receipt payload contains forbidden {label}")
    return errors


def _allowed_hosts_for_filter(desc: FilterDescriptor) -> set[str]:
    return {_extract_host(pat) for pat in desc.matches if _extract_host(pat)}


def validate_probe_result(
    result: dict[str, Any],
    *,
    desc: FilterDescriptor,
    expected_surface: str,
    expected_probe_sha256: str | None = None,
    expected_nonce: str | None = None,
    require_mobile_runtime: bool = False,
) -> list[str]:
    """Validate one sanitized live probe result against all LIVE-01 / SITE-01 / BUDGET-04 invariants."""
    errors = scan_hygiene_leaks(result)
    if result.get("schema_version") != 1:
        errors.append("LIVE-01: probe schema_version must be 1")
    if result.get("filter_id") != desc.filter_id:
        errors.append(f"LIVE-01: probe filter_id '{result.get('filter_id')}' != expected '{desc.filter_id}'")
    if result.get("surface") != expected_surface:
        errors.append(f"LIVE-01: probe surface '{result.get('surface')}' != expected '{expected_surface}'")
    if expected_probe_sha256 and result.get("probe_sha256") != expected_probe_sha256:
        errors.append("LIVE-01: probe_sha256 mismatch (stale or forged probe output)")
    if expected_nonce is not None and result.get("nonce") != expected_nonce:
        errors.append("LIVE-01: challenge nonce mismatch (output did not originate from current probe run)")

    url_host = str(result.get("url_host", "")).lower()
    allowed_hosts = _allowed_hosts_for_filter(desc)
    if allowed_hosts and url_host not in allowed_hosts:
        errors.append(f"LIVE-01: probe url_host '{url_host}' is not in declared matches {sorted(allowed_hosts)}")

    runtime = result.get("runtime")
    if not isinstance(runtime, dict):
        errors.append("LIVE-01: probe missing runtime object")
    else:
        if runtime.get("user_agent_family") != "safari-webkit":
            errors.append(
                f"LIVE-01: expected Safari WebKit runtime, got '{runtime.get('user_agent_family')}'"
            )
        if require_mobile_runtime:
            is_mob = bool(runtime.get("is_mobile_ua"))
            touch_pts = runtime.get("max_touch_points", 0)
            if not is_mob and not (isinstance(touch_pts, int) and touch_pts > 0):
                errors.append(
                    "LIVE-01: mobile probe runtime shows neither mobile UA nor touch capability (possible desktop substitution)"
                )

    match = result.get("match")
    if not isinstance(match, dict) or match.get("kind") != "Supported":
        errors.append(f"LIVE-01: matchesPage must return Supported (got {match})")

    discovery = result.get("discovery")
    item_count = discovery.get("item_count", 0) if isinstance(discovery, dict) else 0
    if not isinstance(discovery, dict) or discovery.get("kind") != "Items" or not isinstance(item_count, int) or item_count < 1:
        errors.append(f"LIVE-01: discoverItems must return Items with item_count >= 1 (got {discovery})")

    summary = result.get("summary")
    if not isinstance(summary, dict):
        errors.append("LIVE-01: probe missing summary object")
        return errors

    for zero_field in (
        "degraded_count",
        "author_chrome_leak_count",
        "anchors_degraded_count",
        "revision_unstable_count",
        "bounds_exceeded_count",
    ):
        val = summary.get(zero_field)
        if not isinstance(val, int) or val != 0:
            errors.append(f"LIVE-01: {zero_field} must be 0 (got {val})")

    extracted = summary.get("extracted_count", 0)
    empty_text = summary.get("empty_text_count", 0)
    if not isinstance(extracted, int) or not isinstance(empty_text, int):
        errors.append("LIVE-01: extracted_count and empty_text_count must be integers")
    elif extracted < 1 and not (desc.filter_id == "plugin:instagram" and empty_text >= 1):
        errors.append(f"LIVE-01: extracted_count must be >= 1 (got {extracted})")

    if result.get("pass") is not True:
        errors.append(f"LIVE-01: probe reported pass={result.get('pass')}, failures={result.get('failures')}")
    return errors


def _parse_iso_utc(raw: Any) -> dt.datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = dt.datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(dt.timezone.utc)


def _validate_target_block(
    target_name: str,
    block: Any,
    *,
    desc: FilterDescriptor,
    now_utc: dt.datetime,
    max_age_days: int,
) -> list[str]:
    prefix = f"LIVE-01 ({desc.filter_id}/{target_name})"
    if not isinstance(block, dict):
        return [f"{prefix}: missing required physical {target_name} verification block"]
    errors: list[str] = []
    if block.get("is_simulator") is not False:
        errors.append(f"{prefix}: simulator substitution is forbidden (is_simulator must be false)")
    if target_name == "desktop" and block.get("device_class") != "physical-mac":
        errors.append(f"{prefix}: desktop device_class must be 'physical-mac'")
    if target_name == "mobile":
        if block.get("device_class") not in {"physical-ipad", "physical-iphone"}:
            errors.append(f"{prefix}: mobile device_class must be 'physical-ipad' or 'physical-iphone'")
        product = str(block.get("product_type", ""))
        if not PHYSICAL_MOBILE_PRODUCT_RE.match(product):
            errors.append(f"{prefix}: mobile product_type '{product}' is not a valid physical iPad/iPhone model")
        if block.get("physical_device_verified") is not True:
            errors.append(f"{prefix}: physical_device_verified must be true")

    surfaces = block.get("surfaces")
    if not isinstance(surfaces, dict):
        return [*errors, f"{prefix}: missing surfaces map"]

    for req_surface in desc.required_surfaces:
        entry = surfaces.get(req_surface)
        if not isinstance(entry, dict):
            errors.append(f"{prefix}: missing required surface '{req_surface}'")
            continue
        ts = _parse_iso_utc(entry.get("verified_at_utc"))
        if ts is None:
            errors.append(f"{prefix}/{req_surface}: invalid or missing verified_at_utc")
        else:
            age_secs = (now_utc - ts).total_seconds()
            if age_secs < -MAX_FUTURE_SKEW_SECONDS:
                errors.append(f"{prefix}/{req_surface}: verified_at_utc is in the future")
            elif age_secs > max_age_days * 86400:
                errors.append(
                    f"{prefix}/{req_surface}: proof is stale ({int(age_secs // 86400)}d > {max_age_days}d)"
                )
        probe_res = entry.get("probe")
        if not isinstance(probe_res, dict):
            errors.append(f"{prefix}/{req_surface}: missing probe result")
            continue
        errors.extend(
            validate_probe_result(
                probe_res,
                desc=desc,
                expected_surface=req_surface,
                require_mobile_runtime=(target_name == "mobile"),
            )
        )
    return errors


def validate_receipt(
    receipt: dict[str, Any],
    *,
    desc: FilterDescriptor,
    expected_tree_sha: str,
    now_utc: dt.datetime | None = None,
    max_age_days: int = DEFAULT_MAX_PROOF_AGE_DAYS,
) -> list[str]:
    """Validate a complete physical desktop + mobile receipt for a filter at expected_tree_sha."""
    now = now_utc or dt.datetime.now(dt.timezone.utc)
    errors = scan_hygiene_leaks(receipt)
    if receipt.get("schema_version") != RECEIPT_SCHEMA_VERSION:
        errors.append(f"LIVE-01 ({desc.filter_id}): receipt schema_version must be {RECEIPT_SCHEMA_VERSION}")
    if receipt.get("filter_id") != desc.filter_id:
        errors.append(f"LIVE-01 ({desc.filter_id}): receipt filter_id mismatch")
    if receipt.get("filter_tree_sha256") != expected_tree_sha:
        errors.append(
            f"LIVE-01 ({desc.filter_id}): receipt filter_tree_sha256 is stale "
            f"(expected {expected_tree_sha[:12]}, got {str(receipt.get('filter_tree_sha256', ''))[:12]})"
        )
    targets = receipt.get("targets")
    if not isinstance(targets, dict):
        return [*errors, f"LIVE-01 ({desc.filter_id}): receipt missing targets object"]
    errors.extend(
        _validate_target_block("desktop", targets.get("desktop"), desc=desc, now_utc=now, max_age_days=max_age_days)
    )
    errors.extend(
        _validate_target_block("mobile", targets.get("mobile"), desc=desc, now_utc=now, max_age_days=max_age_days)
    )
    return errors
