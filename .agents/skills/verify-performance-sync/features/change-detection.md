# Sites performance change detection

## Sub-features

- **Per-repo `source_commits["unpolar-sites"]` ancestry check:** reads
  `data/meta.json` in `unpolar-performance` and, when
  `source_commits["unpolar-sites"]` is seeded, verifies that it resolves as a
  commit and is an ancestor of current `HEAD` in `github.com/bajor/unpolar-sites`.
  Never attempts `git diff` against `unpolar-architecture`'s `source_commit`.
- **Pre-`045` and unseeded fallback:** when `source_commits["unpolar-sites"]`
  is not yet seeded, inspects uncommitted working-tree changes (`git status`)
  and optional unpushed commits (`origin/main..HEAD` only when `origin/main` is
  a valid ancestor of `HEAD`). Reports `not-yet-initialized` with exit `0` when
  no watched diffs exist and no `plugins/*/plugin.json` exists yet; falls back
  to `BUDGET-04` / `PERF-04` parity without deadlocking on a freshly merged
  `main`.
- **Watched-path scan with non-performance exclusions:** matches changed paths
  against `PERF_WATCHED_PATHS` (`packages/contract/**`,
  `plugins/**/plugin.json`, `perf/**`, and extraction-bound or `PERF-04`
  script-size budget files outside `docs/` and `tests/`). Excludes
  `.agents/**`, `.claude/**`, `tools/tests/**`, `packages/contract/dist/**`,
  and `packages/contract/tests/**` so skill or unit-test edits do not cause
  false sync failures.

## How to get to it (user POV)

Before pushing a branch or merged `main` in `github.com/bajor/unpolar-sites`,
an agent or maintainer runs `verify_performance_sync.py detect` to learn whether
the `SitePlugin` contract, extraction bounds (`1200` chars / `2400` UTF-8
bytes), any `plugin.json` manifest, or any `PERF-04` script-size budget changed
without updating `github.com/bajor/unpolar-performance`.

## Driving it with `verify_performance_sync.py`

```sh
python3 .agents/skills/verify-performance-sync/scripts/verify_performance_sync.py detect
```

Optional flags: `--repo-root <path>`, `--perf-root <path>`, `--branch-safe`.

- On feature branches (`HEAD != main`), `--branch-safe` still validates
  `source_commits["unpolar-sites"]` ancestry when seeded and defers watched-path
  sync until post-merge on `main` so unmerged feature-branch SHAs never enter
  `unpolar-performance`.
- On `main` (or whenever `--branch-safe` is omitted), `detect` exits non-zero
  naming every unsynced watched path and the required `refresh-limits` update
  steps.

## Gotchas

- **Do not diff against `source_commit`:** `data/meta.json`'s top-level
  `source_commit` belongs to `unpolar-architecture` and does not exist in
  `github.com/bajor/unpolar-sites`'s object database; always use
  `source_commits["unpolar-sites"]`.
- **Never pin unmerged branch SHAs:** only write a merged `main` commit SHA into
  `source_commits["unpolar-sites"]` after landing the PR on `main`.
- **Routine non-manifest plugin edits:** edits to ordinary plugin TypeScript
  source files under `plugins/<site>/src/` (when not modifying `plugin.json`,
  `packages/contract/**`, extraction bounds, or `PERF-04` budgets) are not
  flagged as `unpolar-performance` drift.
