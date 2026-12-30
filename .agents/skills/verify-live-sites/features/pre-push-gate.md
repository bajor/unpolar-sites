# Mandatory Pre-Push Physical Device Gate

## Sub-features

- Diff-scoped detection of every added or modified filter in `HEAD` relative to
  `origin/main` (covering `plugins/<site>/src/**`, `plugins/<site>/plugin.json`,
  `plugins/<site>/package.json`, `documents/<slug>.json`,
  `packages/contract/src/**`, and `packages/site-document-engine/src/**`).
- Fast pass (`0 live filters changed`) for non-filter commits (docs, tooling,
  skills, CI, or RFC 2606 synthetic-only example documents).
- Fail-closed blocking in `.githooks/pre-push` whenever a changed filter lacks
  a fresh, non-stale receipt covering every required surface on both physical
  Desktop macOS Safari and physical Mobile iPadOS/iOS Safari.

## How to get to it (user POV)

Run `git push` on any branch with filter changes (or run the gate directly
before pushing). If any desktop or mobile surface is missing or stale after a
code edit, `pre-push` exits `1` and names the exact missing filter and surfaces.

## Driving it with `verify_live_sites.py`

```sh
python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py pre-push \
  --evidence-dir /tmp/verify-live-sites-proof
```

Check a single filter explicitly:

```sh
python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py verify-proof \
  --filter plugin:x
```

## Gotchas

- Never bypass `.githooks/pre-push` with `--no-verify` (`LINT-01`).
- Receipts are keyed by `filter_tree_sha256` of `HEAD`. If you edit a filter
  after running `run-desktop` or `record-mobile`, commit the edit, run
  `pnpm run build`, and re-verify both physical desktop and physical mobile.
- Receipts expire after 7 days by default (`--max-age-days 7`) so stale proofs
  from earlier upstream DOM versions cannot pass later pushes.
