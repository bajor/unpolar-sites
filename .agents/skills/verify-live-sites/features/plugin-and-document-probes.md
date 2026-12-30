# Plugin and Site-Document Probe Bundles

## Sub-features

- Self-contained IIFE probe generation for any bundled `plugins/<site>` (auto-
  discovering its `create*Plugin` factory or singleton export) and any
  validated `documents/<slug>.json` (through `@unpolar/site-document-engine`).
- Full runtime verification of `matchesPage`, `discoverItems`, `snapshotItem`,
  `identifyItem` stability across passes, `presentationAnchors` connectivity,
  `BUDGET-04` (`1200` chars / `2400` UTF-8 bytes) caps, and `SITE-01`
  author/chrome leak detection.
- Deterministic `probe_sha256` computed over the compiled core bundle prior to
  injecting the single-use `nonce`.

## How to get to it (user POV)

Build the workspace (`pnpm run build`) and generate a standalone probe bundle
for inspection or manual execution without leaving scratch artifacts in the
repository.

## Driving it with `verify_live_sites.py`

```sh
python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py build-probe \
  --filter plugin:x --surface feed --out-dir /tmp/verify-live-sites-probes
```

For a declarative site document:

```sh
python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py build-probe \
  --filter document:my-site --surface page --out-dir /tmp/verify-live-sites-probes
```

## Gotchas

- `live_probe_builder.mjs` reads compiled `dist/` outputs; always run
  `pnpm run build` after editing TypeScript sources so the bundled probe
  matches the current code.
- Declarative documents are validated against the full pinned Mozilla Public
  Suffix List before bundling, and only the matching TLD subset is embedded to
  keep Web Inspector one-liners compact.
