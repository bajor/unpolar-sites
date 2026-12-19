# Verification features: verify-sites-contract

Feature map for [`verify-sites-contract`](../SKILL.md). Each file documents one
mandatory pre-push invariant enforced on `github.com/bajor/unpolar-sites`.

## Feature index

| Feature | Command | Covers |
|---|---|---|
| [contract-version.md](contract-version.md) | `verify_sites_contract.py contract-version` | `REL-02` `packages/contract/VERSION` bump parity across `HEAD` and working tree vs `origin/main` |
| [plugin-schema.md](plugin-schema.md) | `verify_sites_contract.py plugin-schema` | `SITE-01` `plugin.json` schema, literal `https://` patterns, `canonicalDomainAliases`, `reads`, and `POL-01` protection |
| [purity.md](purity.md) | `verify_sites_contract.py purity` | `PURE-01` / `DEP-01` zero browser/storage/network/dynamic-code APIs and `@unpolar/sites-contract`-only imports |
| [r1-scope.md](r1-scope.md) | `verify_sites_contract.py r1-scope` | `ADR-0055` / `ADR-0064` / `ADR-0068` / `BUDGET-04` / `LINT-01` / `HYG-01` R1 boundaries, bounds, synthetic fixtures, zero suppressions, and `core.hooksPath` |
| [isolation.md](isolation.md) | `verify_sites_contract.py isolation` | `ADR-0038` / `OSS-01` zero references to `unpolar`, `unpolar-inference`, `unpolar-training`, `unpolar-premium`, or `et/unpolar/` |
