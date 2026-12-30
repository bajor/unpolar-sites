# R1 scope, bounds, fixtures, and hygiene (`ADR-0055`, `ADR-0068`, `LINT-01`, `HYG-01`)

## Sub-features

- **Zero R2+ scope in R1:** rejects `plugins/youtube` and minus/collection
  controls (`CollectionChoice`, `FeedbackEvent`, `CapturedContent`,
  `MinusControl`, `recordMinus`, `markMinus`, `submitFeedback`,
  `optional_host_permissions`). Declarative `SiteDocument` (`080`),
  `documents/`, and the site-document engine (`082`) are active in R1 per
  `ADR-0098`.
- **`EmptyText` vs `Degraded` and R1 plugin bounds (`ADR-0064`, `BUDGET-04`):**
  verifies `packages/contract/src/plugin.ts` defines `EmptyText` and
  `Degraded`, verifies `packages/contract/src/bounds.ts` keeps `maxChars: 1200`
  and `maxUtf8Bytes: 2400`, checks `plugins/x/plugin.json` host/alias coverage
  when present, and rejects author/handle/avatar/profile/timestamp/engagement
  fields in `plugin.json` `reads`.
- **Synthetic fixtures only (`HYG-01`):** scans any `fixtures/` tree under
  `plugins/`, `packages/`, or repo root to reject binary screenshots/media,
  machine-local paths (`/Users/`, `/home/`, `C:\Users\`), auth cookies/tokens,
  and non-RFC-2606 real email addresses (pre-`045` empty state logs
  `not-yet-initialized` and exits `0`).
- **Zero suppressions & hooks policy (`LINT-01`, `ADR-0067`):** rejects
  `eslint-disable`, `@ts-ignore`, `@ts-expect-error`, `@ts-nocheck`, Python
  comment suppressions (`# noqa`, `# type: ignore`, `# pylint: disable`,
  `# pyright: ignore`), shell `--no-verify`, and setting `core.hooksPath` to
  `.githooks`.

## How to get to it (user POV)

Before pushing any change in `github.com/bajor/unpolar-sites`, an agent or
maintainer runs `verify_sites_contract.py r1-scope` to confirm no R2 surface,
author-extraction leak, real user fixture, lint suppression, or git hook
misconfiguration slipped into the branch.

## Driving it with `verify_sites_contract.py`

```sh
python3 .agents/skills/verify-sites-contract/scripts/verify_sites_contract.py r1-scope
```

Optional flags: `--repo-root <path>`.

Expected: `[r1-scope] OK (errors=0)`. Any violation exits non-zero naming the
rule prefix (`R1-SCOPE:`, `BUDGET-04:`, `HYG-01:`, `LINT-01:`, `ADR-0064:`,
`ADR-0067:`), file path, and offending detail.

## Gotchas

- **Synthetic email domains only in fixtures:** test fixtures must use RFC 2606
  domains (`.invalid`, `.example`, `example.com`, `example.org`, `example.net`).
- **Python suppressions are checked via tokenizer:** only real Python comments
  trigger `LINT-01`; string literals in test code do not cause false positives
  in `verify_sites_contract.py` (though `tools/sites/source_checks.py` scans
  raw lines outside `.agents/`, so keep test fixtures concatenated).
- **`core.hooksPath` must stay unset:** use `make install-hooks` so untracked
  `.git/hooks/*` wrappers chain `.githooks/*` and `entire hooks git` cleanly.
