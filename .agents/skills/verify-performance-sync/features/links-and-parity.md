# Links, BUDGET-04 extraction bounds, and PERF-04 section 7 parity

## Sub-features

- **GitHub link validation (`links`):** scans `unpolar-performance/src/*.html`,
  rejects forbidden legacy pre-GitHub Entire forge links (`ADR-0070`), and
  verifies every `https://github.com/bajor/unpolar-sites/(blob|tree)/main/<relpath>`
  target exists in `github.com/bajor/unpolar-sites`.
- **`BUDGET-04` extraction window parity (`parity`):** parses
  `EXTRACTION_BOUNDS` (`maxChars` and `maxUtf8Bytes`) from
  `packages/contract/src/bounds.ts` and verifies that both
  `unpolar-performance/src/inne.html` and `unpolar-performance/src/kontekst.html`
  publish the exact same limits (`1200` Unicode chars / `2400` UTF-8 bytes) with
  no stale `null` placeholders.
- **`PERF-04` section 7 parity (`parity`):** extracts section 7 (`<h2 id="skrypty">`)
  from `unpolar-performance/src/inne.html` and verifies it documents `PERF-04`,
  `github.com/bajor/unpolar-sites`, every bundled plugin `siteId` present under
  `plugins/*/plugin.json`, and any numeric `PERF-04` script-size cap defined
  under `perf/*.json` (once introduced).
- **`P01a` no-report-chain guardrail:** fails if `reports/unpolar-sites/` exists
  in `unpolar-performance`, preserving the `P01a` rule that `unpolar-sites`
  writes no `PERF-12` device performance report chain.

## How to get to it (user POV)

An agent verifying a merged `main` commit runs `links` and `parity` to catch
broken `unpolar-sites` links, drifted `BUDGET-04` (`1200`/`2400`) constants,
out-of-date `PERF-04` documentation in `src/inne.html` section 7, or an
accidental `reports/unpolar-sites/` directory before pushing `main`.

## Driving it with `verify_performance_sync.py`

```sh
python3 .agents/skills/verify-performance-sync/scripts/verify_performance_sync.py links
python3 .agents/skills/verify-performance-sync/scripts/verify_performance_sync.py parity
```

Pass `--branch-safe` on feature branches (`HEAD != main`) to defer until
post-merge on `main`.

## Gotchas

- **Pre-`045` state:** before `plugins/*/plugin.json` manifests are added in
  `045`, `parity` logs an informational pre-`045` note while still enforcing
  `BUDGET-04` (`1200`/`2400`) and `PERF-04` section 7 presence.
- **Polish thin spaces (`&#8239;`):** Polish pages format numbers such as
  `1&#8239;200` and `2&#8239;400`; parity checks accept plain, space, comma,
  and `&#8239;` variants.
- **Keep `EXTRACTION_BOUNDS` parseable:** keep literal numeric `maxChars` and
  `maxUtf8Bytes` fields in `packages/contract/src/bounds.ts` so static parity
  verification does not need to execute arbitrary code.
