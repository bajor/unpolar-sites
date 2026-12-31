# AGENTS.md: github.com/bajor/unpolar-sites

This repository holds unpolar's site plugins (`architecture section 6`,
`ADR-0038`, `ADR-0062`, `ADR-0068`, `ADR-0098`): the versioned `SitePlugin`
and declarative `format: 1` site-document contract package
(`packages/contract/`, `@unpolar/sites-contract`, `packages/contract/VERSION`,
including schema, pure validator, pinned Mozilla PSL, and
`packages/contract/conformance/**`), validated published documents
(`documents/`), and the bundled R1 site plugins (`plugins/x` and
`plugins/instagram`) with their `plugin.json` manifests and synthetic DOM
fixtures. `github.com/bajor/unpolar` pins each release tarball over HTTPS from
`github.com/bajor/unpolar-sites` in `package.json` and `pnpm-lock.yaml`; this
repository depends on no other unpolar repository.

`plugins/youtube` and minus/collection controls are **deferred/excluded from
R1 (`ADR-0055`, `ADR-0062`, `ADR-0068`, `ADR-0081`)** and must never be added
in R1.

## Hard R1 Guardrails (NEVER VIOLATE)

- **Zero R2+ scope in R1:** never add `plugins/youtube` or collection/minus
  controls (`CollectionChoice`, `FeedbackEvent`, `CapturedContent`,
  `MinusControl`) in R1 (`ADR-0055`, `ADR-0068`, `ADR-0098`).
- **DOM knowledge only & zero consumer coupling:** a plugin exposes page
  matching, item discovery, bounded text-source extraction, identity/revision,
  a virtualized snapshot hook, and presentation anchors (`SitePlugin` plus
  `EmptyText` / `Degraded`); never add messaging (`browser.*`, `chrome.*`),
  storage, network (`fetch`), presentation, inference, settings, timing, or
  references to `unpolar` or `unpolar-inference` (`ADR-0038`).
- **Protect `plugin.json` & literal `https` patterns:** declare `SiteId`,
  name, literal `https` match patterns, `canonicalDomainAliases` (e.g.,
  `{"twitter.com": "x.com"}` on `x`), and `reads` once in `plugin.json`. Zero
  `<all_urls>`, zero wildcard hosts, and zero `optional_host_permissions`
  (`SITE-01`).
- **Scope & `EmptyText` vs `Degraded` (`ADR-0064`):** `plugins/x` matches
  `x.com`, `mobile.x.com`, `www.x.com`, and `twitter.com` (canonical alias
  `x.com`). `plugins/instagram` scopes R1 to Home feed, single-post/reel
  permalinks, and expanded post comments (excluding Explore/Reels tab/Stories/
  Direct/Profile grids) and emits `EmptyText` for valid captionless posts rather
  than `Degraded`.
- **Always bump `packages/contract/VERSION`:** any breaking or schema change to
  `packages/contract/**` or `SitePlugin` must increment
  `packages/contract/VERSION` so the next `main` release bumps `MAJOR`
  (`REL-02`).
- **No-author extraction & bounds (`BUDGET-04`):** bound extracted text to
  `1,200` Unicode chars / `2,400` UTF-8 bytes (`item_text_byte_cap`) before
  building large strings. Never extract author names, handles, avatars, profile
  links, timestamps, or engagement counts; plugin fixtures assert this
  (`SITE-01`, `REQ-NO-COLLECTION`).
- **Synthetic fixtures only (`HYG-01`):** commit only synthetic EN+PL DOM
  fixtures. Never commit real captured posts, screenshots of real accounts, or
  user data.
- **No dynamic code & zero suppressions (`LINT-01`):** never use `eval`, `new
  Function`, `Blob` or `data:` script URLs, dynamic imports, or inline lint/type
  suppressions (`eslint-disable`, `@ts-ignore`, `@ts-expect-error`,
  `--no-verify`). Keep comments brief for non-obvious invariants or `ponytail`
  markers.
- **Keep `core.hooksPath` unset:** install `.githooks/*` through untracked
  `.git/hooks/*` wrappers chaining `entire hooks git` cleanly (`ADR-0067`).

## Engineering, CI/CD, and Releases

- **Tooling:** pnpm TypeScript workspace (`strict`, `noUncheckedIndexedAccess`,
  `exactOptionalPropertyTypes`), ESLint strict-type-checked (`noInlineConfig`),
  Vitest (`BDD-01` tests tagged with `@task-<ID>` and `REQ-*` IDs), and
  `fast-check` (`PROP-01`).
- **Protected paths (`POL-01` / `PKG-01` / `SKL-02`):** `packages/contract/**`,
  `packages/site-document-engine/**`, `documents/**`,
  `plugins/**/plugin.json`, `package.json`, `pnpm-lock.yaml`,
  `pnpm-workspace.yaml`, `tsconfig*.json`, `eslint.config.*`, `Makefile`,
  `licenses.yaml`, `.github/workflows/**`, `.githooks/**`, `skills.lock.json`,
  `.agents/skills/**`, `AGENTS.md`, `CLAUDE.md`, `.claude/settings.json`,
  `LICENSE`, `LICENSES/**`, and `NOTICE`.
- **CI/CD (`ubuntu-latest`, `github.com/bajor/github-workflows@v1.0.0`):** GitHub
  Actions runs `check-fast`, `secrets` + `repo-hygiene` (`HYG-01`),
  `policy-gate` + `policy-approval` (`POL-01`, Environment `protected-paths`),
  `check-full` (`make check`), `contract-version-check`, advisory `arch-diagram`
  (`DIAG-01`), and `ci-gate`.
- **Releases (`REL-02` on `github.com/bajor/unpolar-sites`):** every
  green merge to `main` changing shipped paths (`packages/contract/**`,
  `packages/site-document-engine/**`, `documents/**`, `plugins/**`, `package.json`, `pnpm-lock.yaml`,
  `pnpm-workspace.yaml`, `tsconfig*.json`) tags `vMAJOR.MINOR.0` (`MAJOR` iff
  `packages/contract/VERSION` rose, `MINOR` otherwise; docs-only merges tag
  nothing), packs deterministic `unpolar-sites-v<MAJOR>.<MINOR>.0.tgz` (`pnpm
  pack`, excluding `devDependencies` and plugin/document HTML test fixtures), emits
  `SHA256SUMS` and `release.json` (including `req_tags` for offline `TRACE-01`
  in `unpolar`), and publishes the immutable native GitHub Release directly on
  `github.com/bajor/unpolar-sites` via `GITHUB_TOKEN`. Never move, delete, or
  reuse a tag, and never name consumers here.

## Entire and Verification Skills

- Run `entire status --json` and `entire agent-help <command>` before trail
  operations; capture is enabled and checkpoint push is manual.
  `github.com/bajor/unpolar-architecture` stays permanently live (`ADR-0067`) for
  specs and cross-repo coordination.
- Before every push, run every local verification skill in `.agents/skills/`
  once added by its card:
  - `.agents/skills/verify-sites-contract/SKILL.md` (`verify_sites_contract.py
    all`, task `036e`): **mandatory before every push** — checks contract
    `VERSION` parity, `SITE-01` `plugin.json` schema, `PURE-01` purity, R1 scope
    (no R2 leaks / `LINT-01` suppressions), and zero consumer coupling.
  - `.agents/skills/verify-live-sites/SKILL.md` (`verify_live_sites.py
    pre-push`, `LIVE-01`): **mandatory before every push** (enforced by
    `.githooks/pre-push`) — requires fresh physical Desktop macOS Safari and
    physical Mobile iPadOS/iOS Safari verification receipts (keyed by
    `filter_tree_sha256` of `HEAD`, zero simulator substitution, zero
    `Degraded` outcomes, zero `SITE-01` author/chrome leaks) for every added or
    modified plugin or live declarative site document.
  - `.agents/skills/verify-performance-sync/SKILL.md`
    (`verify_performance_sync.py all --branch-safe` on feature branches; strict
    `verify_performance_sync.py all` on `main`, task `036d`): **mandatory before
    every push** when `packages/contract/**`, `plugins/**/plugin.json`,
    extraction window constants (`1200`/`2400`), or `PERF-04` caps change —
    never pin unmerged feature-branch SHAs into `github.com/bajor/unpolar-performance`;
    update `unpolar-performance` via `refresh-limits` (`source_commits["unpolar-sites"]`)
    immediately after merging to `main` and verify with strict
    `verify_performance_sync.py all` before pushing `main`.
  - Vendored generic skills (`skills.lock.json`, `SKL-01`, `036a` + `036f`):
    `simplicity-and-reuse` before trails, `test-unit-review` on test edits.
  - Advisory/nightly: `architecture-diagram` (`make check-arch-diagram`, task
    `036b`, `DIAG-01`); never hand-edit generated SVG diagrams.
- Obtain an independent pre-push review of the final local commit via a fresh
  read-only session using
  `../unpolar-architecture/.agents/skills/implement-next-r1-ticket/scripts/run_claude_review.py`
  (automatic fallback chain: `codex review -c 'sandbox_mode="read-only"' -c 'model_reasoning_effort="medium"'` ->
  `claude --model opus --effort medium --strict-mcp-config -p` ->
  `agy --model claude-opus-5-5-medium --mode plan -p`; no prior implementation
  context, no `--resume`/`--continue`; never after a push).
- This repository writes no `PERF-12` device performance reports or `HIST-01`
  history (`P01a`); Safari journeys run in `github.com/bajor/unpolar` when a
  maintainer moves the `@unpolar/sites` pin. Report what you did not verify.

## Commands

| Command | Use |
|---|---|
| `make bootstrap` | Install pnpm workspace dependencies and untracked `.git/hooks/*` wrappers |
| `make check-fast` | Pre-commit checks: format, strict lint (`LINT-01`), `PURE-01`, `SITE-01`, `SKL-01`, `LIC-01`, `OSS-01` |
| `make check` | Pre-push checks: `TYPE-01`, Vitest EN+PL fixtures (`BDD-01`), `fast-check` (`PROP-01`), `BUDGET-04`, `pnpm pack` dry-run |
| `make check-live-sites` | Mandatory `LIVE-01` physical desktop + mobile receipt gate for added/changed filters |
| `make check-all` | Full suite plus `verify-sites-contract`, `verify-performance-sync --branch-safe`, and `check-live-sites` |
| `make check-arch-diagram` | Advisory `DIAG-01` architecture diagram render and freshness check (`036b`) |
| `make skills-sync REF=<commit>` | Sync vendored generic skills from `github.com/bajor/skills` (`skills.lock.json`) |
| `make offload-fast` | Offload `make check-fast` from macOS to `linux-opt-host` over Rex (`$UNPOLAR_LINUX_HOST`, `ADR-0100`) |
| `make offload-check` | Offload full `make check` from macOS to `linux-opt-host` over Rex (`$UNPOLAR_LINUX_HOST`, `ADR-0100`) |
| `make offload-cmd CMD='...'` | Offload an arbitrary Linux-testable command to `linux-opt-host` over Rex (`ADR-0100`) |

## Mac-free Rust and Rex Linux offload (`ADR-0100`)

This repository's workspace checks (`pnpm`, TypeScript, ESLint, Vitest,
`fast-check`, Python contract/document checks) are 100% Linux-testable and
auto-offload from macOS (`floor-mac`) to `linux-opt-host` over Rex whenever
`UNPOLAR_LINUX_HOST` is set (`make check-fast`, `make check`,
`make offload-fast`, `make offload-check`, `tools/rex-offload`; set
`UNPOLAR_LOCAL_ONLY=1` only as an offline override). Physical Safari live-site
verification (`make check-live-sites`, `LIVE-01`) stays on `floor-mac` and runs
`tools/rex-offload --mac-preflight` first (enforcing zero local Rust on macOS
and auto-pruning `> 12h` stale caches/artifacts when free disk space is
`< 15 GiB`, failing closed `< 5 GiB`).

<!-- entire-agent:begin -->
Read .entire/agent-guide.md for this repository's workflow, source inspection, and verification guidance.
@.entire/agent-guide.md
<!-- entire-agent:end -->
