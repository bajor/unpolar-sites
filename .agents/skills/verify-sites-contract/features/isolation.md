# Consumer isolation (`ADR-0038`, `OSS-01`)

## Sub-features

- **Zero consumer or private repo coupling:** scans source files
  (`packages/*/src/**`, `plugins/*/src/**`, `plugins/*/*.{ts,tsx,js,mjs,cjs}`),
  schemas (`packages/*/schema/**`), manifests (`plugins/*/plugin.json`,
  `package.json`, `packages/*/package.json`, `plugins/*/package.json`),
  lock/workspace files (`pnpm-lock.yaml`, `pnpm-workspace.yaml`,
  `skills.lock.json`, `licenses.yaml`), build/lint config (`tsconfig*.json`,
  `eslint.config.*`, `vitest.config.*`, `Makefile`), and GitHub Actions
  workflows (`.github/workflows/*.yml`, `*.yaml`) — across both the working
  tree and dirty `HEAD` blobs — for any reference to
  `github.com/bajor/unpolar`, `github.com/bajor/unpolar-inference`,
  `github.com/bajor/unpolar-training`, `unpolar-premium`, `et/unpolar/`,
  `DecisionKit`, or sibling consumer paths (`../unpolar/`,
  `../unpolar-inference`, `../unpolar-training`).

## How to get to it (user POV)

Before pushing changes to `github.com/bajor/unpolar-sites`, an agent or
maintainer runs `verify_sites_contract.py isolation` to prove the sites
repository remains completely standalone and names no downstream consumer in
code, manifests, or build configuration.

## Driving it with `verify_sites_contract.py`

```sh
python3 .agents/skills/verify-sites-contract/scripts/verify_sites_contract.py isolation
```

Optional flags: `--repo-root <path>`.

Expected: `[isolation] OK (errors=0)`. Any consumer reference exits non-zero
with an `ADR-0038:` error naming the file and matched consumer identifier.

## Gotchas

- **Sibling `unpolar-sites` and `unpolar-performance` references are allowed
  where appropriate:** `github.com/bajor/unpolar-sites` (this repo's own `$id`)
  and `unpolar-performance` (performance sync script under `.agents/skills/`)
  do not trigger consumer coupling; `github.com/bajor/unpolar` (the product
  monorepo) always fails in source, manifests, and build config.
- **Docs and agent prompts are excluded:** `AGENTS.md`, `CLAUDE.md`, `README.md`,
  and `.agents/skills/**` explain architecture boundaries and are intentionally
  outside the consumer-coupling scan scope.
- **Apache-2.0 `LICENSE` and `NOTICE` enforcement:** root license files are
  enforced separately by `python3 tools/sites check-open-source` (`OSS-01` in
  `make check-fast`) rather than duplicated here.
