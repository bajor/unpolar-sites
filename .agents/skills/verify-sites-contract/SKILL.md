---
name: verify-sites-contract
description: Verify before pushing github.com/bajor/unpolar-sites that packages/contract/VERSION parity (REL-02), plugin.json schema (SITE-01), plugin purity (PURE-01, DEP-01), R1 scope and hygiene (ADR-0055, ADR-0064, ADR-0068, BUDGET-04, LINT-01, HYG-01), and consumer isolation (ADR-0038) hold. Use before every push, PR, or Entire trail change in github.com/bajor/unpolar-sites.
---

# Verify sites contract (`github.com/bajor/unpolar-sites`)

Mandatory pre-push verification skill for `github.com/bajor/unpolar-sites` (`036e`).
Enforces every invariant under `## Hard R1 Guardrails (NEVER VIOLATE)` in root
`AGENTS.md` before changes leave the local checkout:

- `contract-version` (`REL-02`): any diff under `packages/contract/**`
  (excluding docs, tests, and build artifacts) relative to `origin/main` bumps
  `packages/contract/VERSION`, and `packages/contract/src/version.ts` plus
  `packages/contract/package.json` major stay synchronized with `VERSION`.
- `plugin-schema` (`SITE-01`, `POL-01`): every `plugins/*/plugin.json` declares
  `schema: 1`, `siteId`, `name`, literal `https://` match patterns (zero
  `<all_urls>`, zero wildcard hosts, zero `optional_host_permissions`), valid
  `canonicalDomainAliases` between distinct registrable domains, and declared
  `reads`; pre-`045` checkouts without `plugins/x` or `plugins/instagram`
  report `not-yet-initialized` and exit `0`.
- `purity` (`PURE-01`, `DEP-01`): `packages/contract/src/**` and
  `packages/site-document/src/**` have zero external imports (with
  `packages/site-document/src/**` additionally banning DOM, clock, timer, and
  randomness APIs), plugins import only `@unpolar/sites-contract` (no
  cross-plugin imports), and none use `browser.*`, `chrome.*`, `localStorage`,
  `sessionStorage`, `indexedDB`, `document.cookie`, `fetch`, `XMLHttpRequest`,
  `WebSocket`, `EventSource`, `navigator.sendBeacon`, `eval`, `new Function`,
  `Blob` / `URL.createObjectURL`, `data:` script URLs, or dynamic `import()`.
- `r1-scope` (`ADR-0055`, `ADR-0064`, `ADR-0068`, `ADR-0098`, `BUDGET-04`,
  `LINT-01`, `HYG-01`): rejects R2-deferred surfaces (`plugins/youtube` and
  minus/collection controls), verifies `EmptyText` vs `Degraded` contract
  surface and `1200`-char / `2400`-byte `BUDGET-04` bounds with no-author
  `reads`, enforces synthetic fixtures only, rejects inline lint/type
  suppressions and `--no-verify`, and confirms `core.hooksPath` stays unset.
- `isolation` (`ADR-0038`, `OSS-01`): rejects any reference to
  `github.com/bajor/unpolar`, `github.com/bajor/unpolar-inference`,
  `github.com/bajor/unpolar-training`, `unpolar-premium`, or `et/unpolar/` in
  source, manifests, or build config.

## Launch

Run from the root of `github.com/bajor/unpolar-sites`:

```sh
python3 .agents/skills/verify-sites-contract/scripts/verify_sites_contract.py all \
  --evidence-dir /tmp/verify-sites-contract-proof
```

Run the 1:1 `AGENTS.md` hard-guardrail self-test against positive and negative
disposable fixtures (without mutating repository state):

```sh
python3 .agents/skills/verify-sites-contract/scripts/verify_sites_contract.py --self-test
```

Individual subcommands: `doctor`, `contract-version`, `plugin-schema`,
`purity`, `r1-scope`, `isolation`, or `all`. Optional flags:
`--repo-root <path>`, `--base <git-ref>` (default `origin/main`),
`--evidence-dir <path>`.

## Doctor

Verify `git`, working tree health, root `AGENTS.md` hard-guardrails section,
`packages/contract/` layout, protected-paths policy (`POL-01`/`SKL-02`), and
`core.hooksPath` state:

```sh
python3 .agents/skills/verify-sites-contract/scripts/verify_sites_contract.py doctor
```

Expected: `[doctor] OK (errors=0)`. Pre-`045` checkouts log
`not-yet-initialized` notes when `plugins/x` and `plugins/instagram` do not
exist yet while exiting `0`.

## Drive

Follow the feature map under [features/README.md](features/README.md):

1. **Contract version parity (`REL-02`):**
   [features/contract-version.md](features/contract-version.md) ->
   `verify_sites_contract.py contract-version`
2. **Plugin manifest schema (`SITE-01`):**
   [features/plugin-schema.md](features/plugin-schema.md) ->
   `verify_sites_contract.py plugin-schema`
3. **Plugin & contract purity (`PURE-01`, `DEP-01`):**
   [features/purity.md](features/purity.md) ->
   `verify_sites_contract.py purity`
4. **R1 scope, bounds, fixtures & hygiene (`ADR-0055`, `ADR-0068`, `LINT-01`, `HYG-01`):**
   [features/r1-scope.md](features/r1-scope.md) ->
   `verify_sites_contract.py r1-scope`
5. **Consumer isolation (`ADR-0038`, `OSS-01`):**
   [features/isolation.md](features/isolation.md) ->
   `verify_sites_contract.py isolation`

## Evidence

Pass `--evidence-dir /tmp/verify-sites-contract-proof` to `all` after your
final edit (`.githooks/pre-push` honors `UNPOLAR_PROOF_DIR`, or isolates git
worktrees under `/tmp/unpolar-proof-<worktree>/verify-sites-contract-proof`).
Recorded stdout and `<dir>/report.json` / `<dir>/summary.md` must show:

- `[doctor] OK (errors=0)`
- `[contract-version] OK (errors=0)`
- `[plugin-schema] OK (errors=0)`
- `[purity] OK (errors=0)`
- `[r1-scope] OK (errors=0)`
- `[isolation] OK (errors=0)`
- `Overall: PASS (total_errors=0)`

Record the command, checked commit SHA, and pass summary (plus `--self-test`
result when editing contract checks) in the Entire trail or PR body.

## Cleanup

All subcommands and `--self-test` are strictly read-only on the repository
working tree (`--self-test` runs inside an auto-cleaned `TemporaryDirectory`).
If you created manual disposable negative proof copies (for example under
`/tmp/verify-sites-neg-*`), remove only those temporary copies while preserving
`/tmp/verify-sites-contract-proof`:

```sh
rm -rf /tmp/verify-sites-neg-*
```

## Helpers

- [`scripts/verify_sites_contract.py`](scripts/verify_sites_contract.py):
  executable stdlib Python verifier supporting `doctor`, `contract-version`,
  `plugin-schema`, `purity`, `r1-scope`, `isolation`, `all`, and `--self-test`.
- [`scripts/sites_rules.py`](scripts/sites_rules.py):
  stdlib rule patterns, git snapshot helpers, and canonical `tools/sites/`
  loaders shared by `verify_sites_contract.py`.
- [`features/README.md`](features/README.md): index of all verified sites
  contract invariants.
