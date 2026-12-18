---
name: verify-performance-sync
description: Verify before pushing github.com/bajor/unpolar-sites that github.com/bajor/unpolar-performance is synchronized with every performance-related sites change (packages/contract/**, plugins/**/plugin.json, BUDGET-04 1200-char/2400-byte extraction bounds, and PERF-04 script size budget definitions), and trigger refresh-limits when out of sync. Use before every push, PR, or Entire trail change in github.com/bajor/unpolar-sites.
---

# Verify performance sync (`unpolar-sites` -> `unpolar-performance`)

Mandatory pre-push verification skill for `github.com/bajor/unpolar-sites` (`036d`).
Ensures that whenever a commit or working-tree edit touches `packages/contract/**`,
`plugins/**/plugin.json`, `BUDGET-04` extraction window constants (`1200` chars /
`2400` UTF-8 bytes), or `PERF-04` script size budget definitions (excluding
`.agents/**`, `.claude/**`, `tools/tests/**`, `packages/contract/dist/**`, and
`packages/contract/tests/**` so routine test or skill edits are not falsely blocked),
the sibling repository `github.com/bajor/unpolar-performance` is synchronized via its
[`refresh-limits`](https://github.com/bajor/unpolar-performance/blob/main/.agents/skills/refresh-limits/SKILL.md)
skill and passes `make check` before pushing `main`.

Per `P01a` and `ADR-0068`, `github.com/bajor/unpolar-sites` writes **no** `PERF-12`
device performance report chain (`reports/unpolar-sites/` must never be created):
plugin bundle-size and runtime impact are measured in `github.com/bajor/unpolar`.

## Launch

Run from the root of `github.com/bajor/unpolar-sites` (using sibling
`../unpolar-performance`, or override with `--perf-root <path>` /
`UNPOLAR_PERFORMANCE_REPO`):

- On feature branches (`HEAD != main`):
  ```sh
  python3 .agents/skills/verify-performance-sync/scripts/verify_performance_sync.py all \
    --branch-safe --evidence-dir /tmp/verify-performance-sync-sites-proof
  ```
- On `main` (immediately after merge, before pushing `main`):
  ```sh
  python3 .agents/skills/verify-performance-sync/scripts/verify_performance_sync.py all \
    --evidence-dir /tmp/verify-performance-sync-sites-proof
  ```

On non-`main` branches (`HEAD != main`), passing `--branch-safe` (runs strictly
on `main` without deferrals):
- `doctor` verifies required tools, sibling checkout presence, valid
  `data/meta.json` (`as_of`, `source_commit`, optional `source_commits`), and
  absence of any forbidden `reports/unpolar-sites/` directory (`P01a`).
- `site` always runs `make check`; on `main` it fails strictly on a dirty
  working tree or unpushed `unpolar-performance` commits, while on feature
  branches it warns on a dirty sibling tree and logs `INFO` on unpushed perf
  commits (preventing parallel-session deadlocks).
- `detect` validates `source_commits["unpolar-sites"]` ancestry when seeded and
  defers watched-path sync until post-merge on `main` (never pinning unmerged
  feature-branch SHAs into `unpolar-performance`).
- `links` and `parity` defer on feature branches and run strictly on `main`.

If `github.com/bajor/unpolar-sites` is checked out as a git worktree outside the
parent directory holding `unpolar-performance`, default discovery resolves via
`git rev-parse --git-common-dir` (or override with `--perf-root` /
`UNPOLAR_PERFORMANCE_REPO`).

Individual checks: `doctor`, `detect`, `links`, `parity`, or `site`.

## Doctor

Verify `python3`, `git`, `make`, the sibling `unpolar-performance` checkout,
valid `data/meta.json`, required `src/inne.html` and `src/kontekst.html` files,
and absence of `reports/unpolar-sites/`:

```sh
python3 .agents/skills/verify-performance-sync/scripts/verify_performance_sync.py doctor
```

Expected: `[doctor] OK (errors=0)`. If `../unpolar-performance` is missing,
clone `https://github.com/bajor/unpolar-performance` beside `unpolar-sites` or
pass `--perf-root` / `UNPOLAR_PERFORMANCE_REPO` before claiming sync.

## Drive

Follow the feature map under [features/README.md](features/README.md):

1. **Detect watched sites performance changes:**
   [features/change-detection.md](features/change-detection.md) ->
   `verify_performance_sync.py detect`
2. **Verify GitHub links, `BUDGET-04` extraction bounds, and `PERF-04` section 7 parity:**
   [features/links-and-parity.md](features/links-and-parity.md) ->
   `verify_performance_sync.py links` and `verify_performance_sync.py parity`
3. **Verify `unpolar-performance` build, clean tree, and run `refresh-limits` when out of sync:**
   [features/site-and-refresh.md](features/site-and-refresh.md) ->
   `verify_performance_sync.py site`

**If `detect`, `links`, or `parity` fails on `main`:**

1. Open the sibling `unpolar-performance` checkout and run its `refresh-limits`
   skill against the merged `main` diff in `unpolar-sites`.
2. Update `src/inne.html` (section 3 `#tekst` for `BUDGET-04` bounds and section 7
   `#skrypty` for `PERF-04` script-size rules/plugins), `src/kontekst.html` when
   extraction bounds change, and `data/meta.json` (`as_of` and
   `source_commits["unpolar-sites"]` set to the merged `unpolar-sites` `main`
   SHA — never an unmerged feature-branch SHA and never overwriting
   `unpolar-architecture`'s `source_commit`).
3. Run `make build && make check`, commit, and publish/merge to `main` in
   `github.com/bajor/unpolar-performance`.
4. Re-run strict `verify_performance_sync.py all --evidence-dir /tmp/verify-performance-sync-sites-proof`
   in `github.com/bajor/unpolar-sites` before pushing `main`.

Before `045` creates `plugins/*/plugin.json`, clean runs with zero watched
performance diffs report `not-yet-initialized` and exit `0`.

## Evidence

Pass `--evidence-dir /tmp/verify-performance-sync-sites-proof` to `all` after
your final edit (`.githooks/pre-push` honors `UNPOLAR_PROOF_DIR`, or isolates
git worktrees under `/tmp/unpolar-proof-<worktree>/verify-performance-sync-sites-proof`).
Recorded output and `<dir>/report.json` must show:

- `[doctor] OK (errors=0)`
- `[detect] OK (errors=0)`
- `[links] OK (errors=0)`
- `[parity] OK (errors=0)`
- `[site] OK (errors=0)`
- `Overall: PASS (total_errors=0)`

Record this output (exact command, mode, checked commit SHA, and whether any
watched performance path changed) in the Entire trail body or PR description.

## Cleanup

This skill performs read-only checks inside `github.com/bajor/unpolar-sites`.
If you ran disposable negative proof copies (for example under
`/tmp/verify-perf-neg-*`), remove only the temporary copies while preserving
`/tmp/verify-performance-sync-sites-proof`:

```sh
rm -rf /tmp/verify-perf-neg-sites /tmp/verify-perf-neg-perf
```

## Helpers

- [`scripts/verify_performance_sync.py`](scripts/verify_performance_sync.py):
  executable stdlib Python verifier supporting `doctor`, `detect`, `links`,
  `parity`, `site`, and `all`.
- [`features/README.md`](features/README.md): index of all verified
  cross-repository sync invariants.
