# unpolar-sites

Versioned `SitePlugin` contract (`@unpolar/sites-contract`) and bundled R1 site
plugins (`plugins/x` and `plugins/instagram`) for
DOM item discovery, bounded text extraction, identity/revision, virtualized
snapshots, and presentation anchors.

This repository is standalone, Apache-2.0 licensed, and depends on no consumer
repository.

## Layout

- `packages/contract/` — `@unpolar/sites-contract` TypeScript contract package,
  monotonic `packages/contract/VERSION`, and `plugin.schema.json`.
- `packages/site-document/` — `@unpolar/site-document` declarative `format: 1`
  site-document schema, limits, selector grammar, pure ES2022 validator,
  pinned Mozilla Public Suffix List, and conformance fixtures (`SITE-02`).
- `documents/` — `FORMAT.md` guide, validated example site documents, and
  synthetic fixture pages checked by `make check-documents`.
- `plugins/` — bundled R1 site plugin packages:
  - `plugins/x/` (`@unpolar/site-x`) — X post text extraction (`x.com`,
    `www.x.com`, `mobile.x.com`, and `twitter.com` aliased to `x.com`).
  - `plugins/instagram/` (`@unpolar/site-instagram`) — Instagram Home feed and
    single-post/reel permalink caption extraction only (caption-only limits:
    no image, audio, or video analysis; Explore, Reels tab, Stories, Direct,
    and profile grids stay `Idle`; captionless media emits `EmptyText`).
- `tools/sites/` — portable governance, policy, contract, purity, manifest
  (`SITE-01`), skills-lock (`SKL-01`), license (`LIC-01`), open-source
  (`OSS-01`), hygiene (`HYG-01`), and CI scope checks.
- `.github/workflows/ci.yml` — fail-fast, diff-scoped GitHub Actions workflow on
  `ubuntu-latest` with required `ci-gate` and maintainer-gated `protected-paths`.

## Commands

- `make bootstrap` — install pnpm workspace dependencies and untracked
  `.git/hooks/*` wrappers (`core.hooksPath` remains unset).
- `make check-fast` — format (`FMT-01`), strict lint (`LINT-01`), purity
  (`PURE-01`), file size (`SIZE-01`), manifest schema (`SITE-01`), skills lock
  (`SKL-01`), licenses (`LIC-01`), open-source isolation (`OSS-01`), and shared
  repo hygiene (`HYG-01`).
- `make check` — full workspace checks: `check-fast`, `REL-02` contract & tag
  immutability (`check-contract-version`), strict TypeScript build (`TYPE-01`),
  Vitest behavioral & property suites (`TEST-01`, `BDD-01`, `PROP-01`,
  `BUDGET-04`), and `pnpm pack` dry-run verification.
- `make release-publish` — build deterministic `unpolar-sites-vMAJOR.MINOR.0.tgz`,
  `SHA256SUMS`, and `release.json` on green `main` and publish the immutable
  GitHub Release (`REL-02`; skips docs-only merges cleanly). Remote-only repo
  hardening: keep GitHub's native **Immutable releases** setting and a
  `refs/tags/v*` tag-protection ruleset enabled on `github.com/bajor/unpolar-sites`.
- `make check-skills` — verify `skills.lock.json` integrity and upstream `main`
  provenance.
- `make skills-sync REF=<commit-sha>` — sync vendored generic skills from
  `github.com/bajor/skills`.
