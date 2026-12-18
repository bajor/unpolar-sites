"""Authoritative plugin.json schema and SITE-01 manifest validator."""

from __future__ import annotations

import ipaddress
import json
import re
from pathlib import Path
from typing import Any

SITE_ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
HOST_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
ALLOWED_KEYS = frozenset({"schema", "siteId", "name", "matches", "canonicalDomainAliases", "reads"})
REQUIRED_KEYS = frozenset({"schema", "siteId", "name", "matches", "reads"})
MAX_NAME_LENGTH = 60
MAX_READ_LENGTH = 64


def _is_valid_literal_host(host: str) -> bool:
    if not host or len(host) > 253 or "." not in host:
        return False
    if "*" in host or ":" in host or "@" in host or "/" in host:
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    labels = host.split(".")
    if len(labels) < 2:
        return False
    return all(bool(HOST_LABEL_RE.match(label)) for label in labels)


def _validate_match_pattern(pattern: Any, idx: int, label: str) -> tuple[str | None, list[str]]:
    if not isinstance(pattern, str) or not pattern:
        return None, [f"SITE-01: {label}: field 'matches[{idx}]' must be a non-empty string"]
    if pattern == "<all_urls>" or "<all_urls>" in pattern:
        return None, [f"SITE-01: {label}: field 'matches[{idx}]' forbids '<all_urls>'"]
    if not pattern.startswith("https://"):
        return None, [
            f"SITE-01: {label}: field 'matches[{idx}]' ('{pattern}') must use literal 'https://' scheme"
        ]
    rest = pattern[len("https://") :]
    if "/" not in rest:
        return None, [
            f"SITE-01: {label}: field 'matches[{idx}]' ('{pattern}') must include a path starting with '/'"
        ]
    host, path_tail = rest.split("/", 1)
    if "*" in host:
        return None, [
            f"SITE-01: {label}: field 'matches[{idx}]' ('{pattern}') forbids wildcard host '{host}'"
        ]
    if not _is_valid_literal_host(host):
        return None, [
            f"SITE-01: {label}: field 'matches[{idx}]' ('{pattern}') has invalid literal lowercase host '{host}'"
        ]
    if any(ch.isspace() for ch in path_tail):
        return None, [
            f"SITE-01: {label}: field 'matches[{idx}]' ('{pattern}') path must not contain whitespace"
        ]
    star_pos = path_tail.find("*")
    if star_pos != -1 and star_pos != len(path_tail) - 1:
        return None, [
            f"SITE-01: {label}: field 'matches[{idx}]' ('{pattern}') allows '*' only as the final path character"
        ]
    return host, []


def _host_matches_domain(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def _validate_aliases(aliases: Any, matched_hosts: set[str], label: str) -> list[str]:
    if not isinstance(aliases, dict):
        return [f"SITE-01: {label}: field 'canonicalDomainAliases' must be a JSON object"]
    errors: list[str] = []
    keys = set(aliases.keys())
    for alias, canonical in sorted(aliases.items()):
        if not isinstance(alias, str) or not _is_valid_literal_host(alias):
            errors.append(
                f"SITE-01: {label}: field 'canonicalDomainAliases' has invalid alias domain '{alias}'"
            )
            continue
        if not isinstance(canonical, str) or not _is_valid_literal_host(canonical):
            errors.append(
                f"SITE-01: {label}: field 'canonicalDomainAliases.{alias}' has invalid canonical domain '{canonical}'"
            )
            continue
        if alias == canonical:
            errors.append(
                f"SITE-01: {label}: field 'canonicalDomainAliases.{alias}' must map between distinct domains"
            )
        elif alias.endswith(f".{canonical}") or canonical.endswith(f".{alias}"):
            errors.append(
                f"SITE-01: {label}: field 'canonicalDomainAliases.{alias}' must not alias redundant subdomain of '{canonical}'"
            )
        if canonical in keys:
            errors.append(
                f"SITE-01: {label}: field 'canonicalDomainAliases.{alias}' must not chain through another alias '{canonical}'"
            )
        if matched_hosts and not any(_host_matches_domain(h, alias) for h in matched_hosts):
            errors.append(
                f"SITE-01: {label}: field 'canonicalDomainAliases.{alias}' is not covered by 'matches'"
            )
        if matched_hosts and not any(_host_matches_domain(h, canonical) for h in matched_hosts):
            errors.append(
                f"SITE-01: {label}: field 'canonicalDomainAliases.{alias}' target '{canonical}' is not covered by 'matches'"
            )
    return errors


def _validate_reads(reads: Any, label: str) -> list[str]:
    if not isinstance(reads, list) or not reads:
        return [f"SITE-01: {label}: field 'reads' must be a non-empty array of strings"]
    errors: list[str] = []
    seen: set[str] = set()
    for idx, entry in enumerate(reads):
        if (
            not isinstance(entry, str)
            or not entry
            or entry != entry.strip()
            or len(entry) > MAX_READ_LENGTH
        ):
            errors.append(
                f"SITE-01: {label}: field 'reads[{idx}]' must be a trimmed non-empty string (<= {MAX_READ_LENGTH} chars)"
            )
            continue
        if entry in seen:
            errors.append(f"SITE-01: {label}: field 'reads[{idx}]' duplicates '{entry}'")
        seen.add(entry)
    return errors


def validate_plugin_manifest(
    manifest_path: Path,
    *,
    root: Path | None = None,
    enforce_dir_match: bool = True,
) -> list[str]:
    """Validate a single plugin.json manifest against SITE-01."""
    label = (
        manifest_path.relative_to(root).as_posix()
        if root is not None and manifest_path.is_relative_to(root)
        else manifest_path.as_posix()
    )
    if not manifest_path.is_file():
        return [f"SITE-01: {label}: file does not exist"]
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"SITE-01: {label}: invalid JSON ({exc})"]
    if not isinstance(data, dict):
        return [f"SITE-01: {label}: root must be a JSON object"]

    errors: list[str] = []
    if "optional_host_permissions" in data:
        errors.append(
            f"SITE-01: {label}: field 'optional_host_permissions' is forbidden in R1"
        )
    for key in sorted(set(data.keys()) - ALLOWED_KEYS - {"optional_host_permissions"}):
        errors.append(f"SITE-01: {label}: unknown field '{key}'")
    for key in sorted(REQUIRED_KEYS - set(data.keys())):
        errors.append(f"SITE-01: {label}: missing required field '{key}'")

    schema = data.get("schema")
    if not isinstance(schema, int) or isinstance(schema, bool) or schema != 1:
        errors.append(f"SITE-01: {label}: field 'schema' must be integer 1")

    site_id = data.get("siteId")
    if not isinstance(site_id, str) or not SITE_ID_RE.match(site_id):
        errors.append(
            f"SITE-01: {label}: field 'siteId' must match ^[a-z][a-z0-9-]{{0,31}}$"
        )
    elif (
        enforce_dir_match
        and manifest_path.parent.parent.name == "plugins"
        and manifest_path.parent.name != site_id
    ):
        errors.append(
            f"SITE-01: {label}: field 'siteId' ('{site_id}') must match directory '{manifest_path.parent.name}'"
        )

    name = data.get("name")
    if (
        not isinstance(name, str)
        or not name
        or name != name.strip()
        or len(name) > MAX_NAME_LENGTH
    ):
        errors.append(
            f"SITE-01: {label}: field 'name' must be a trimmed non-empty string (<= {MAX_NAME_LENGTH} chars)"
        )

    matches = data.get("matches")
    matched_hosts: set[str] = set()
    if not isinstance(matches, list) or not matches:
        errors.append(f"SITE-01: {label}: field 'matches' must be a non-empty array")
    else:
        seen_matches: set[str] = set()
        for idx, pattern in enumerate(matches):
            host, match_errs = _validate_match_pattern(pattern, idx, label)
            errors.extend(match_errs)
            if isinstance(pattern, str):
                if pattern in seen_matches:
                    errors.append(f"SITE-01: {label}: field 'matches[{idx}]' duplicates '{pattern}'")
                seen_matches.add(pattern)
            if host is not None:
                matched_hosts.add(host)

    if "canonicalDomainAliases" in data:
        errors.extend(_validate_aliases(data["canonicalDomainAliases"], matched_hosts, label))

    if "reads" in data:
        errors.extend(_validate_reads(data["reads"], label))

    return errors


def check_plugins(root: Path, manifest_paths: list[Path] | None = None) -> list[str]:
    """Validate all plugin.json manifests under plugins/ (or explicitly passed paths)."""
    if manifest_paths is not None:
        errors: list[str] = []
        for path in manifest_paths:
            errors.extend(validate_plugin_manifest(path, root=root, enforce_dir_match=False))
        return errors

    plugins_dir = root / "plugins"
    if not plugins_dir.is_dir():
        return []

    errors: list[str] = []
    seen_site_ids: dict[str, str] = {}
    for plugin_dir in sorted(p for p in plugins_dir.iterdir() if p.is_dir()):
        manifest_path = plugin_dir / "plugin.json"
        if not manifest_path.is_file():
            errors.append(
                f"SITE-01: plugins/{plugin_dir.name}: missing required plugin.json manifest"
            )
            continue
        manifest_errs = validate_plugin_manifest(manifest_path, root=root, enforce_dir_match=True)
        errors.extend(manifest_errs)
        if not manifest_errs:
            site_id = str(json.loads(manifest_path.read_text(encoding="utf-8"))["siteId"])
            if site_id in seen_site_ids:
                errors.append(
                    f"SITE-01: plugins/{plugin_dir.name}/plugin.json: duplicate siteId '{site_id}' "
                    f"(already declared in {seen_site_ids[site_id]})"
                )
            seen_site_ids[site_id] = f"plugins/{plugin_dir.name}/plugin.json"
    return errors
