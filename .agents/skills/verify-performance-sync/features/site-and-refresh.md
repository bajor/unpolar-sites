# Site validation and refresh-limits workflow

## Sub-features

- **Site build and integrity check:** runs `make check` inside
  `unpolar-performance` (`unittest`, `scripts/check_reports.py --reports-dir`,
  `scripts/build.py --check`, `scripts/check_site.py ./site`) with repository
  `GIT_*` hook variables scrubbed so nested git invocations stay isolated.
- **Clean and pushed sibling check:** inspects `git status --porcelain` and
  commits ahead of `origin/main` (or `@{u}`) in `unpolar-performance`. Fails
  strictly on `main`; with `--branch-safe` on feature branches, logs `WARN`
  for a dirty sibling tree and `INFO` for unpushed perf commits.
- **Zero `PERF-12` report chain (`P01a`):** `github.com/bajor/unpolar-sites`
  never creates `reports/unpolar-sites/` or runs `perf-report`; plugin bundle
  size and runtime impact are measured in `github.com/bajor/unpolar`.

## How to get to it (user POV)

Before pushing `main` in `github.com/bajor/unpolar-sites`, an agent confirms
that `unpolar-performance` builds cleanly, passes all site tests, and has no
unpublished local edits waiting on disk.

## Driving it with `verify_performance_sync.py`

```sh
python3 .agents/skills/verify-performance-sync/scripts/verify_performance_sync.py site
```

Pass `--branch-safe` on feature branches (`HEAD != main`).

## Gotchas

- **`make build` must precede `make check`:** editing `src/*.html` or `data/*`
  in `unpolar-performance` without running `make build` causes
  `scripts/build.py --check` to fail.
- **Never copy `unpolar-performance` report helpers here:** report helpers live
  solely in `github.com/bajor/unpolar-performance/scripts/`, and `unpolar-sites`
  has no `PERF-12` chain.
- **Do not commit to `unpolar-performance` from a feature branch:** wait until
  the `unpolar-sites` PR merges to `main`, then run `refresh-limits` and record
  the merged `main` SHA in `source_commits["unpolar-sites"]`.
