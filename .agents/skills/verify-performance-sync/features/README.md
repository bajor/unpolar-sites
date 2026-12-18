# Verification features: verify-performance-sync

Feature map for [`verify-performance-sync`](../SKILL.md). Each file describes
one cross-repository sync invariant between `github.com/bajor/unpolar-sites`
and `github.com/bajor/unpolar-performance`.

## Feature index

| Feature | Command | Covers |
|---|---|---|
| [change-detection.md](change-detection.md) | `verify_performance_sync.py detect` | Detects watched sites performance diffs (`packages/contract/**`, `plugins/**/plugin.json`, `BUDGET-04` bounds, `PERF-04` budgets) relative to `source_commits["unpolar-sites"]` (or `not-yet-initialized` pre-`045`) |
| [links-and-parity.md](links-and-parity.md) | `verify_performance_sync.py links` / `parity` | Validates GitHub links, `BUDGET-04` (`1200`/`2400`) extraction bounds, `PERF-04` section 7 in `src/inne.html`, and absence of `reports/unpolar-sites/` (`P01a`) |
| [site-and-refresh.md](site-and-refresh.md) | `verify_performance_sync.py site` | Runs `make check` in `unpolar-performance`, checks git cleanliness, and guides `refresh-limits` without creating a `PERF-12` report chain |
