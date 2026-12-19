# Contract version parity (`REL-02`)

## Sub-features

- **Diff detection across `HEAD` and working tree:** compares both committed
  changes (`merge-base..HEAD`) and uncommitted/staged/untracked edits against
  the merge-base with `origin/main` (or `--base <ref>`).
- **Non-doc/non-test trigger filter:** any modification under
  `packages/contract/**` other than `packages/contract/VERSION`, Markdown docs
  (`*.md`), tests (`packages/contract/tests/**`, `*.test.ts`, `*.spec.ts`), or
  build output (`packages/contract/dist/**`) requires incrementing
  `packages/contract/VERSION` above `max(merge_base_version, base_tip_version)`.
- **Single-version parity:** confirms `packages/contract/VERSION` is a positive
  integer matching `CONTRACT_VERSION` in `packages/contract/src/version.ts` and
  the major version in `packages/contract/package.json`, and rejects any
  decrease or deletion.

## How to get to it (user POV)

Before pushing a branch that edits `@unpolar/sites-contract` types, bounds, or
`plugin.schema.json`, an agent or maintainer runs
`verify_sites_contract.py contract-version` so breaking or schema changes never
land on `main` without triggering a `MAJOR` release bump (`REL-02`).

## Driving it with `verify_sites_contract.py`

```sh
python3 .agents/skills/verify-sites-contract/scripts/verify_sites_contract.py contract-version
```

Optional flags: `--repo-root <path>`, `--base <git-ref>` (defaults to
`origin/main`).

Expected on clean or properly bumped trees: `[contract-version] OK (errors=0)`.
Expected when `packages/contract/src/**` or `packages/contract/schema/**`
changed without incrementing `packages/contract/VERSION`: non-zero exit with a
`REL-02:` error naming the changed files and required version bump.

## Gotchas

- **Docs-only or test-only edits do not require a bump:** editing
  `packages/contract/README.md` or `packages/contract/tests/*.test.ts` alone
  passes without incrementing `packages/contract/VERSION`.
- **Keep `src/version.ts` and `package.json` aligned:** bumping only
  `packages/contract/VERSION` without updating `CONTRACT_VERSION` in
  `packages/contract/src/version.ts` and `packages/contract/package.json`
  major fails `REL-02`.
- **Rebase before pushing if `origin/main` bumped:** the required bump floor is
  `max(merge_base_version, base_tip_version)` so stale branches cannot reuse an
  already-shipped contract major.
