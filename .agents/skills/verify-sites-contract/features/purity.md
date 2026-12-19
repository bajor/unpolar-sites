# Plugin and contract purity (`PURE-01`, `DEP-01`)

## Sub-features

- **Strict import boundary (`DEP-01`):** enforces zero external imports in
  `packages/contract/src/**`, restricts plugin imports under `plugins/**` to
  relative intra-plugin modules and `@unpolar/sites-contract` only, and blocks
  cross-plugin imports, Node built-ins, webextension polyfills, and UI
  frameworks (`react`, `vue`, `svelte`, `preact`, `solid-js`).
- **Zero browser/storage/network/dynamic capabilities (`PURE-01`):** scans
  comment-stripped TypeScript/JavaScript source for `browser.*`, `chrome.*`,
  `localStorage`, `sessionStorage`, `indexedDB`, `document.cookie`, `fetch`,
  `XMLHttpRequest`, `WebSocket`, `EventSource`, `navigator.sendBeacon`, `eval`,
  `new Function`, `new Blob`, `URL.createObjectURL`, `data:` script URLs, and
  dynamic `import()`.
- **Pre-`045` compatibility:** validates `packages/contract/src/**` immediately
  and notes `not-yet-initialized` with exit `0` when no `plugins/*/src` files
  exist yet.

## How to get to it (user POV)

Before pushing changes to `@unpolar/sites-contract` or any site plugin, an
agent or maintainer runs `verify_sites_contract.py purity` to confirm plugins
contain DOM knowledge only and never reach messaging, storage, network, or
dynamic script evaluation.

## Driving it with `verify_sites_contract.py`

```sh
python3 .agents/skills/verify-sites-contract/scripts/verify_sites_contract.py purity
```

Optional flags: `--repo-root <path>`.

Expected: `[purity] OK (errors=0)`. Any forbidden import or runtime API exits
non-zero with a `PURE-01:` or `DEP-01:` error naming the exact file and
offending capability or import.

## Gotchas

- **Comments are stripped, string literals are inspected for `data:` scripts:**
  mentioning `fetch` in a docstring is allowed, while `"data:text/javascript,..."`
  or `new Blob(...)` in executable code fails `PURE-01`.
- **Both `HEAD` and working tree are checked:** reverting a violation locally
  without amending the commit still fails on the committed `HEAD` copy until
  committed cleanly.
- **No files outside `src/` escape scanning:** TypeScript/JavaScript source
  files placed directly under `plugins/<site>/` (outside `tests/`, `fixtures/`,
  and `dist/`) are checked by `purity` just like `plugins/<site>/src/`.
