"""Immutable vMAJOR.MINOR.0 release tag validation and version resolution (REL-02)."""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass
from pathlib import Path

from .git_utils import match_glob, run_git

SHIPPED_PATH_PATTERNS: tuple[str, ...] = (
    "packages/contract/**",
    "packages/site-document-engine/**",
    "documents/**",
    "LICENSES/**",
    "plugins/**",
    "package.json",
    "pnpm-lock.yaml",
    "pnpm-workspace.yaml",
    "tsconfig*.json",
)

CONTRACT_BUMP_PATTERNS: tuple[str, ...] = (
    "packages/contract/src/**",
    "packages/contract/schema/**",
    "packages/contract/conformance/**",
    "packages/contract/data/**",
    "packages/contract/package.json",
    "packages/contract/tsconfig.json",
)

RELEASE_TAG_RE = re.compile(r"^v([1-9][0-9]*)\.([0-9]+)\.0$")
ANY_SEMVER_TAG_RE = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+$")
MAJOR_VERSION_RE = re.compile(r"^[1-9][0-9]*$")


class ReleaseError(RuntimeError):
    """Raised when REL-02 invariants or release packaging fail."""


@dataclass(frozen=True, order=True)
class ReleaseTag:
    """Immutable vMAJOR.MINOR.0 release tag."""

    major: int
    minor: int

    @property
    def name(self) -> str:
        return f"v{self.major}.{self.minor}.0"

    @property
    def semver(self) -> str:
        return f"{self.major}.{self.minor}.0"

    @property
    def tarball_name(self) -> str:
        return f"unpolar-sites-{self.name}.tgz"

    @classmethod
    def parse(cls, raw: str) -> ReleaseTag | None:
        match = RELEASE_TAG_RE.match(raw.strip())
        if match is None:
            return None
        return cls(major=int(match.group(1)), minor=int(match.group(2)))


@dataclass(frozen=True)
class TaggedRelease:
    """Resolved existing release tag with its commit SHA and contract VERSION."""

    tag: ReleaseTag
    commit_sha: str
    contract_version: int


@dataclass(frozen=True)
class PublishPlan:
    """Plan to build and publish a new immutable release tag."""

    commit_sha: str
    contract_version: int
    tag: ReleaseTag
    reason: str


@dataclass(frozen=True)
class DocsOnlySkipPlan:
    """Plan to skip release because no shipped paths changed since the prior release."""

    commit_sha: str
    contract_version: int
    reason: str


@dataclass(frozen=True)
class AlreadyTaggedPlan:
    """Plan when HEAD is already tagged by the latest release tag."""

    commit_sha: str
    contract_version: int
    tag: ReleaseTag
    reason: str


ReleasePlan = PublishPlan | DocsOnlySkipPlan | AlreadyTaggedPlan


def _matches_any(path: str, patterns: tuple[str, ...]) -> bool:
    return any(match_glob(path, pattern) for pattern in patterns)


def _read_git_blob(root: Path, ref: str, rel_path: str) -> str | None:
    proc = run_git(root, ["show", f"{ref}:{rel_path}"], check=False)
    if proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8", errors="replace").strip()


def _resolve_commit(root: Path, ref: str) -> str | None:
    proc = run_git(root, ["rev-parse", "--verify", f"{ref}^{{commit}}"], check=False)
    if proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8", errors="replace").strip()


def _is_ancestor(root: Path, ancestor: str, descendant: str) -> bool:
    return (
        run_git(root, ["merge-base", "--is-ancestor", ancestor, descendant], check=False).returncode
        == 0
    )


def _diff_paths(root: Path, left: str, right: str) -> tuple[list[str], str | None]:
    proc = run_git(root, ["diff", "--name-only", "-z", f"{left}..{right}"], check=False)
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", errors="replace").strip()
        return [], f"REL-02: failed to diff '{left}..{right}': {detail or 'git diff error'}"
    paths = sorted(item.decode("utf-8") for item in proc.stdout.split(b"\x00") if item)
    return paths, None


def resolve_main_ref(root: Path, explicit_main_ref: str | None = None) -> tuple[str | None, str | None]:
    """Resolve the authoritative main branch reference for REL-02 ancestry checks."""
    if explicit_main_ref:
        if _resolve_commit(root, explicit_main_ref) is None:
            return None, f"REL-02: main ref '{explicit_main_ref}' does not resolve to a commit"
        return explicit_main_ref, None
    for candidate in ("origin/main", "main", "HEAD"):
        if _resolve_commit(root, candidate) is not None:
            return candidate, None
    return None, "REL-02: repository has no commits to resolve main ref"


def _remote_main_sha(root: Path) -> tuple[str | None, str | None]:
    proc = run_git(root, ["ls-remote", "--heads", "origin", "refs/heads/main"], check=False)
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", errors="replace").strip()
        return None, f"REL-02: failed to query origin main ref: {detail}"
    for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
        if "\trefs/heads/main" in line:
            return line.split("\t", 1)[0].strip(), None
    return None, "REL-02: remote 'origin' has no refs/heads/main"


def list_local_release_tags(root: Path) -> tuple[dict[ReleaseTag, str], list[str]]:
    """Return all local vMAJOR.MINOR.0 tags mapped to commit SHAs plus malformed semver tag errors."""
    proc = run_git(
        root,
        ["for-each-ref", "--format=%(refname:short)\t%(*objectname)\t%(objectname)", "refs/tags"],
        check=False,
    )
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        return {}, [f"REL-02: failed to list local tags: {detail}"]
    tags: dict[ReleaseTag, str] = {}
    errors: list[str] = []
    for raw_line in proc.stdout.decode("utf-8", errors="replace").splitlines():
        tag_name, peeled, obj = raw_line.split("\t")
        parsed = ReleaseTag.parse(tag_name)
        if parsed is not None:
            tags[parsed] = peeled or obj
        elif ANY_SEMVER_TAG_RE.match(tag_name):
            errors.append(
                f"REL-02: tag '{tag_name}' must use immutable vMAJOR.MINOR.0 format (patch must be 0)"
            )
    return tags, errors


def list_remote_release_tags(root: Path) -> tuple[dict[ReleaseTag, str], list[str]]:
    """Query origin vMAJOR.MINOR.0 tags mapped to peeled commit SHAs."""
    proc = run_git(root, ["ls-remote", "--tags", "origin"], check=False)
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", errors="replace").strip()
        return {}, [f"REL-02: failed to query remote tags on 'origin': {detail}"]
    raw_refs: dict[str, str] = {}
    peeled_refs: dict[str, str] = {}
    for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
        if "\trefs/tags/" not in line:
            continue
        sha, ref = line.split("\t", 1)
        tag_part = ref.removeprefix("refs/tags/")
        if tag_part.endswith("^{}"):
            peeled_refs[tag_part[:-3]] = sha.strip()
        else:
            raw_refs[tag_part] = sha.strip()
    tags: dict[ReleaseTag, str] = {}
    errors: list[str] = []
    for tag_name, sha in sorted(raw_refs.items()):
        parsed = ReleaseTag.parse(tag_name)
        if parsed is not None:
            tags[parsed] = peeled_refs.get(tag_name, sha)
        elif ANY_SEMVER_TAG_RE.match(tag_name):
            errors.append(
                f"REL-02: remote tag '{tag_name}' on 'origin' must use vMAJOR.MINOR.0 format"
            )
    return tags, errors


def _validate_tag_ancestry(root: Path, prev: TaggedRelease, cur: TaggedRelease) -> list[str]:
    if prev.commit_sha == cur.commit_sha:
        return [
            f"REL-02: release tags '{prev.tag.name}' and '{cur.tag.name}' point to the same commit ({cur.commit_sha[:12]})"
        ]
    if not _is_ancestor(root, prev.commit_sha, cur.commit_sha):
        return [f"REL-02: release tag '{prev.tag.name}' is not an ancestor of '{cur.tag.name}'"]
    return []


def _validate_major_step(prev: TaggedRelease, cur: TaggedRelease) -> list[str]:
    expected = ReleaseTag(prev.tag.major + 1, 0)
    if cur.tag.major == prev.tag.major:
        return [
            (
                f"REL-02: MINOR release tag '{cur.tag.name}' is forbidden after packages/contract/VERSION "
                f"changed ({prev.contract_version} -> {cur.contract_version}); expected '{expected.name}'"
            )
        ]
    if cur.tag != expected:
        return [
            (
                f"REL-02: release tag '{cur.tag.name}' breaks immutable sequence after '{prev.tag.name}'; "
                f"expected '{expected.name}'"
            )
        ]
    return []


def _validate_minor_step(root: Path, prev: TaggedRelease, cur: TaggedRelease) -> list[str]:
    errors: list[str] = []
    changed, diff_err = _diff_paths(root, prev.commit_sha, cur.commit_sha)
    if diff_err is not None:
        errors.append(diff_err)
    elif any(_matches_any(path, CONTRACT_BUMP_PATTERNS) for path in changed):
        errors.append(
            f"REL-02: release tag '{cur.tag.name}' changed contract files since '{prev.tag.name}' "
            f"without bumping packages/contract/VERSION ({cur.contract_version})"
        )
    expected = ReleaseTag(prev.tag.major, prev.tag.minor + 1)
    if cur.tag.major != prev.tag.major:
        errors.append(
            f"REL-02: release tag '{cur.tag.name}' bumped MAJOR without raising packages/contract/VERSION "
            f"({cur.contract_version})"
        )
    elif cur.tag != expected:
        errors.append(
            f"REL-02: release tag '{cur.tag.name}' breaks immutable sequence after '{prev.tag.name}' "
            f"(deleted tag gap; expected '{expected.name}')"
        )
    return errors


def _validate_tag_transition(root: Path, prev: TaggedRelease, cur: TaggedRelease) -> list[str]:
    errors = _validate_tag_ancestry(root, prev, cur)
    if cur.contract_version < prev.contract_version:
        errors.append(
            f"REL-02: packages/contract/VERSION decreased between '{prev.tag.name}' ({prev.contract_version}) "
            f"and '{cur.tag.name}' ({cur.contract_version})"
        )
        return errors
    if cur.contract_version > prev.contract_version:
        return [*errors, *_validate_major_step(prev, cur)]
    return [*errors, *_validate_minor_step(root, prev, cur)]


def _validate_tag_history(
    root: Path,
    local_tags: dict[ReleaseTag, str],
    main_ref: str,
) -> tuple[list[TaggedRelease], list[str]]:
    errors: list[str] = []
    ordered: list[TaggedRelease] = []
    for tag in sorted(local_tags):
        sha = local_tags[tag]
        if not _is_ancestor(root, sha, main_ref):
            errors.append(f"REL-02: release tag '{tag.name}' ({sha[:12]}) is outside '{main_ref}'")
        raw_ver = _read_git_blob(root, sha, "packages/contract/VERSION")
        if raw_ver is None or not MAJOR_VERSION_RE.match(raw_ver):
            errors.append(
                f"REL-02: release tag '{tag.name}' has missing or invalid packages/contract/VERSION"
            )
            continue
        ordered.append(TaggedRelease(tag=tag, commit_sha=sha, contract_version=int(raw_ver)))

    if ordered and ordered[0].tag.minor != 0:
        errors.append(
            f"REL-02: release tag sequence starts at '{ordered[0].tag.name}' instead of minor 0 (deleted tag)"
        )

    for prev, cur in itertools.pairwise(ordered):
        errors.extend(_validate_tag_transition(root, prev, cur))
    return ordered, errors


def _validate_remote_immutability(
    local_tags: dict[ReleaseTag, str],
    remote_tags: dict[ReleaseTag, str],
) -> list[str]:
    errors: list[str] = []
    for tag, remote_sha in sorted(remote_tags.items()):
        local_sha = local_tags.get(tag)
        if local_sha is None:
            errors.append(
                f"REL-02: remote release tag '{tag.name}' on 'origin' is missing locally (deleted or unfetched tag)"
            )
        elif local_sha != remote_sha:
            errors.append(
                f"REL-02: release tag '{tag.name}' moved (local {local_sha[:12]} != origin {remote_sha[:12]})"
            )
    return errors


def _validate_candidate_tag(
    root: Path,
    candidate_raw: str,
    *,
    head: str,
    main_ref: str,
    local_tags: dict[ReleaseTag, str],
    remote_tags: dict[ReleaseTag, str],
    ordered: list[TaggedRelease],
) -> list[str]:
    candidate = ReleaseTag.parse(candidate_raw)
    if candidate is None:
        return [f"REL-02: candidate tag '{candidate_raw}' must use vMAJOR.MINOR.0 format"]
    if candidate in local_tags or candidate in remote_tags:
        return [f"REL-02: release tag '{candidate.name}' already exists; refusing overwrite or reuse"]
    head_sha = _resolve_commit(root, head)
    if head_sha is None:
        return [f"REL-02: head ref '{head}' does not resolve to a commit"]
    if not _is_ancestor(root, head_sha, main_ref):
        return [
            f"REL-02: candidate tag '{candidate.name}' target '{head}' ({head_sha[:12]}) is outside '{main_ref}'"
        ]
    raw_ver = _read_git_blob(root, head_sha, "packages/contract/VERSION")
    if raw_ver is None or not MAJOR_VERSION_RE.match(raw_ver):
        return [f"REL-02: invalid packages/contract/VERSION at '{head}'"]
    cur_ver = int(raw_ver)

    if not ordered:
        expected = ReleaseTag(cur_ver, 0)
        if candidate != expected:
            return [
                (
                    f"REL-02: initial release tag must be '{expected.name}' for contract VERSION {cur_ver}, "
                    f"got '{candidate.name}'"
                )
            ]
        return []
    return _validate_tag_transition(
        root, ordered[-1], TaggedRelease(tag=candidate, commit_sha=head_sha, contract_version=cur_ver)
    )


def _check_release_tags_with_history(
    root: Path,
    *,
    head: str = "HEAD",
    main_ref: str | None = None,
    verify_remote: bool = False,
    candidate_tag: str | None = None,
) -> tuple[str | None, list[TaggedRelease], list[str]]:
    resolved_main, main_err = resolve_main_ref(root, main_ref)
    if main_err is not None or resolved_main is None:
        return None, [], [main_err or "REL-02: unable to resolve main ref"]

    local_tags, errors = list_local_release_tags(root)
    ordered, hist_errors = _validate_tag_history(root, local_tags, resolved_main)
    errors.extend(hist_errors)

    remote_tags: dict[ReleaseTag, str] = {}
    if verify_remote:
        remote_tags, remote_errors = list_remote_release_tags(root)
        errors.extend(remote_errors)
        errors.extend(_validate_remote_immutability(local_tags, remote_tags))

    if candidate_tag is not None:
        errors.extend(
            _validate_candidate_tag(
                root,
                candidate_tag,
                head=head,
                main_ref=resolved_main,
                local_tags=local_tags,
                remote_tags=remote_tags,
                ordered=ordered,
            )
        )
    return resolved_main, ordered, errors


def check_release_tags(
    root: Path,
    *,
    head: str = "HEAD",
    main_ref: str | None = None,
    verify_remote: bool = False,
    candidate_tag: str | None = None,
) -> list[str]:
    """Validate REL-02 tag immutability, main ancestry, and MAJOR/MINOR contract parity."""
    _, _, errors = _check_release_tags_with_history(
        root,
        head=head,
        main_ref=main_ref,
        verify_remote=verify_remote,
        candidate_tag=candidate_tag,
    )
    return errors


def _verify_head_on_main(
    root: Path,
    head_sha: str,
    resolved_main: str,
    *,
    verify_remote: bool,
) -> None:
    if not _is_ancestor(root, head_sha, resolved_main):
        raise ReleaseError(
            f"REL-02: refusing to release commit '{head_sha[:12]}' outside '{resolved_main}'"
        )
    if verify_remote:
        remote_main, remote_err = _remote_main_sha(root)
        if remote_err is not None or remote_main is None:
            raise ReleaseError(remote_err or "REL-02: unable to verify origin/main")
        if _resolve_commit(root, remote_main) is None or not _is_ancestor(root, head_sha, remote_main):
            raise ReleaseError(
                f"REL-02: commit '{head_sha[:12]}' is not on origin refs/heads/main ({remote_main[:12]})"
            )


def _select_next_release(
    root: Path,
    prev: TaggedRelease,
    head_sha: str,
    cur_ver: int,
) -> ReleasePlan:
    if prev.commit_sha == head_sha:
        return AlreadyTaggedPlan(
            commit_sha=head_sha,
            contract_version=cur_ver,
            tag=prev.tag,
            reason=f"commit already released as {prev.tag.name}",
        )
    changed, diff_err = _diff_paths(root, prev.commit_sha, head_sha)
    if diff_err is not None:
        raise ReleaseError(diff_err)
    if not any(_matches_any(p, SHIPPED_PATH_PATTERNS) for p in changed):
        return DocsOnlySkipPlan(
            commit_sha=head_sha,
            contract_version=cur_ver,
            reason=f"no shipped paths changed since {prev.tag.name}",
        )
    next_tag = (
        ReleaseTag(prev.tag.major + 1, 0)
        if cur_ver > prev.contract_version
        else ReleaseTag(prev.tag.major, prev.tag.minor + 1)
    )
    transition_errors = _validate_tag_transition(
        root,
        prev,
        TaggedRelease(tag=next_tag, commit_sha=head_sha, contract_version=cur_ver),
    )
    if transition_errors:
        raise ReleaseError("\n".join(transition_errors))
    return PublishPlan(
        commit_sha=head_sha,
        contract_version=cur_ver,
        tag=next_tag,
        reason=f"shipped paths changed since {prev.tag.name}",
    )


def plan_release(
    root: Path,
    *,
    head: str = "HEAD",
    main_ref: str | None = None,
    verify_remote: bool = False,
) -> ReleasePlan:
    """Resolve whether HEAD should publish an immutable vMAJOR.MINOR.0 release or skip cleanly."""
    resolved_main, ordered, tag_errors = _check_release_tags_with_history(
        root, head=head, main_ref=main_ref, verify_remote=verify_remote
    )
    if tag_errors or resolved_main is None:
        raise ReleaseError("\n".join(tag_errors or ["REL-02: unable to resolve main ref"]))

    head_sha = _resolve_commit(root, head)
    if head_sha is None:
        raise ReleaseError(f"REL-02: head ref '{head}' does not resolve to a commit")
    _verify_head_on_main(root, head_sha, resolved_main, verify_remote=verify_remote)

    raw_ver = _read_git_blob(root, head_sha, "packages/contract/VERSION")
    if raw_ver is None or not MAJOR_VERSION_RE.match(raw_ver):
        raise ReleaseError("REL-02: missing or invalid packages/contract/VERSION at HEAD")
    cur_ver = int(raw_ver)

    if not ordered:
        next_tag = ReleaseTag(cur_ver, 0)
        return PublishPlan(
            commit_sha=head_sha,
            contract_version=cur_ver,
            tag=next_tag,
            reason=f"initial release {next_tag.name}",
        )
    return _select_next_release(root, ordered[-1], head_sha, cur_ver)
