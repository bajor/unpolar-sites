# Plugin manifest schema (`SITE-01`, `POL-01`)

## Sub-features

- **Strict `plugin.json` validation:** validates every `plugins/*/plugin.json`
  through the canonical `tools/sites/plugin_schema.py` rules: `schema: 1`,
  `siteId` matching the plugin directory name, trimmed `name`, non-empty literal
  `https://` `matches` patterns, optional `canonicalDomainAliases` mapping
  distinct registrable domains covered by `matches`, non-empty unique `reads`,
  and zero unknown keys.
- **Permission hardening:** rejects `<all_urls>`, non-`https://` schemes,
  wildcard hosts (such as `https://*.x.com/*`), IP-literal hosts, and
  `optional_host_permissions`.
- **Pre-`045` readiness and policy guard:** gracefully emits
  `not-yet-initialized` with exit `0` when `plugins/x` and `plugins/instagram`
  do not exist yet; verifies `packages/contract/schema/plugin.schema.json`
  remains strict (`additionalProperties: false`) and `tools/sites/protected-paths.yaml`
  protects `plugins/**/plugin.json` and `.agents/skills/**`.

## How to get to it (user POV)

Before pushing a new or edited plugin manifest in `plugins/<site>/plugin.json`,
an agent or maintainer runs `verify_sites_contract.py plugin-schema` to verify
that Safari host permissions stay narrow, literal `https://`, and free of R2
optional-permission leaks.

## Driving it with `verify_sites_contract.py`

```sh
python3 .agents/skills/verify-sites-contract/scripts/verify_sites_contract.py plugin-schema
```

Optional flags: `--repo-root <path>`.

Expected: `[plugin-schema] OK (errors=0)`. Any manifest violation exits
non-zero with a `SITE-01:` error naming the manifest file and offending field.

## Gotchas

- **No redundant subdomain aliases:** `canonicalDomainAliases` must map
  distinct registrable domains (for example `{"twitter.com": "x.com"}`), never
  `{"mobile.x.com": "x.com"}` or chained aliases.
- **Directory name must equal `siteId`:** placing `"siteId": "x"` inside
  `plugins/twitter/plugin.json` fails `SITE-01`.
- **Every plugin directory needs `plugin.json`:** creating an empty directory
  under `plugins/` without a manifest fails `SITE-01`.
