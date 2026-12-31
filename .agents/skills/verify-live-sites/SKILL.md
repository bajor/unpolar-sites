---
name: verify-live-sites
description: Use when adding or modifying any site plugin under plugins/ or declarative site document under documents/, or before pushing filter changes in github.com/bajor/unpolar-sites, to prove live extraction on physical Desktop macOS Safari and physical Mobile iPadOS/iOS Safari without leaking user data.
---

# Verify live sites (`github.com/bajor/unpolar-sites`)

Mandatory local physical-device verification skill and `pre-push` gate for
`github.com/bajor/unpolar-sites` (`LIVE-01`, `SITE-01`, `BUDGET-04`, `HYG-01`,
`ADR-0038`, `ADR-0062`, `ADR-0064`, `ADR-0092`).

Synthetic DOM fixtures alone cannot detect upstream website markup migrations.
Every added or modified filter (`plugins/<site>/src/**`,
`plugins/<site>/plugin.json`, `plugins/<site>/package.json`,
`documents/<slug>.json` with non-synthetic hosts, `packages/contract/src/**`,
or `packages/site-document-engine/src/**`) must be proven on **both**:

1. **Physical Desktop (Web):** local macOS Desktop Safari (`physical-mac`).
2. **Physical Mobile:** one paired physical mobile device running Mobile Safari
   — preferring `iPhone Air` (`iPhone18,4`) first and falling back to
   `iPad Air M3` (`iPad15,3`) when `iPhone Air` is unavailable (`ADR-0099`,
   `physical-iphone` / `physical-ipad` verified via `xcrun devicectl list devices`;
   simulators are never accepted).

## Launch

Build the workspace once so `dist/` bundles match the committed filter code,
then verify hardware readiness and execute the required desktop + mobile probes
for each added or modified filter:

```sh
pnpm run build

# 1. Check physical Mac Safari + physical iPad/iPhone readiness
python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py doctor

# 2. Desktop macOS Safari (runs directly in the matching open Safari tab)
python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py run-desktop \
  --filter plugin:x --surface feed
python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py run-desktop \
  --filter plugin:x --surface thread

# 3. Physical Mobile iPadOS/iOS Safari (nonce-bound probe via Safari Web Inspector)
python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py prepare-mobile \
  --filter plugin:x --surface feed --copy-probe
# Paste into Safari Develop -> <iPad/iPhone> -> Web Inspector Console on the live page;
# the one-liner calls copy(...) on the sanitized JSON result.
python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py record-mobile \
  --filter plugin:x --surface feed --from-clipboard

# 4. Run the mandatory pre-push gate (enforced automatically by .githooks/pre-push)
python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py pre-push \
  --evidence-dir /tmp/verify-live-sites-proof
```

Run the disposable self-test (no repository mutation, no hardware required):

```sh
python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py --self-test
```

Required surfaces per filter:

| Filter | Required surfaces (both Desktop + Mobile) |
|---|---|
| `plugin:x` | `feed`, `thread` |
| `plugin:instagram` | `feed`, `permalink`, `comments` |
| Any new `plugin:<name>` | `page` |
| Any `document:<slug>` with live hosts | `page` |
| RFC 2606 synthetic-only `document:<slug>` (e.g. `example-forum`) | Covered by `make check-documents` (no real host exists) |

## Doctor

Run read-only preflight before driving physical Safari instances:

```sh
python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py doctor
```

Expected: `[doctor] OK (errors=0)` showing:

- `desktop_host=physical-mac` with `IncludeDevelopMenu=1` and
  `AllowJavaScriptFromAppleEvents=1` in `com.apple.Safari`.
- At least one paired physical mobile device (`reality=physical`, `iPad*` or
  `iPhone*`) returned by `xcrun devicectl list devices`.
- Required tools (`git`, `node`, `osascript`, `xcrun`) and
  `live_probe_builder.mjs` present.

## Drive

Follow the feature map under [features/README.md](features/README.md):

1. **Desktop macOS Safari live execution:**
   [features/desktop-safari.md](features/desktop-safari.md) ->
   `verify_live_sites.py run-desktop`
2. **Physical Mobile iPadOS/iOS Safari live execution:**
   [features/mobile-safari.md](features/mobile-safari.md) ->
   `verify_live_sites.py prepare-mobile` + `record-mobile`
3. **Plugin & declarative document probe bundle invariants:**
   [features/plugin-and-document-probes.md](features/plugin-and-document-probes.md) ->
   `verify_live_sites.py build-probe`
4. **Mandatory `pre-push` receipt gate:**
   [features/pre-push-gate.md](features/pre-push-gate.md) ->
   `verify_live_sites.py pre-push`

## Evidence

Receipts are stored outside the repository under
`~/.cache/unpolar-sites/live-device-proofs/<filter_key>/<filter_tree_sha256>.json`
(overridable via `UNPOLAR_LIVE_PROOF_DIR`). Pre-push summary artifacts are
written to `--evidence-dir` (default in `.githooks/pre-push`:
`$PROOF_BASE/verify-live-sites-proof/report.json` and `summary.md`).

Proof standards (all enforced fail-closed):

- Exact tree & build binding: `run-desktop` and `prepare-mobile` refuse dirty
  uncommitted filter edits on `HEAD` and run a fresh `pnpm run build` before
  bundling so `filter_tree_sha256` and `expected_probe_sha256` prove the exact
  compiled commit tree.
- Exact run & surface binding: `probe_sha256` must match across every surface
  and against the compiled bundle at push time, every surface run uses a unique
  32-hex challenge `nonce` (mobile challenges expire after 60 minutes and bind
  `verified_at_utc` to challenge creation), and observed `match.view` (plus
  `comment_item_count >= 1` for Instagram `comments`) must match the requested
  surface.
- Physical hardware only: `is_simulator == false` on both targets, zero booted
  iOS/iPadOS simulators (`xcrun simctl list devices booted` fail-closed) during
  `prepare-mobile`/`record-mobile`, physical `iPad*`/`iPhone*` verified via
  `xcrun devicectl` matching the challenge device, and mobile WebKit/touch
  runtime signal confirmed. Because iPadOS Mobile Safari exposes no public
  headless automation API for logged-in user tabs, `prepare-mobile` /
  `record-mobile` pairs local Web Inspector execution on the selected physical
  device with fail-closed simulator blocking, single-use 60-minute nonces, and
  strict schema/value validation.
- Outgoing ref coverage: `.githooks/pre-push` requires the v2 wrapper installed
  by `make install-hooks` (`UNPOLAR_PRE_PUSH_WRAPPER_V=2`) and fails closed if
  `--stdin-ref-updates` receives empty input, ensuring every outgoing
  non-deletion ref tip is validated, not only `HEAD`.
- Behavioral pass criteria per surface:
  - `match.kind == "Supported"` on a declared host from `matches` with the
    expected `match.view` for that surface
  - `discovery.kind == "Items"` with `item_count >= 1`
  - `degraded_count == 0`
  - `author_chrome_leak_count == 0` (`SITE-01`, checked on X, Instagram, and
    generic author/byline metadata for new plugins and declarative documents)
  - `anchors_degraded_count == 0`
  - `revision_unstable_count == 0`
  - `bounds_exceeded_count == 0` (`BUDGET-04`: independently measured `1200`
    Unicode code points / `2400` UTF-8 bytes)
  - `extracted_count >= 1` (or `empty_text_count >= 1` for valid captionless
    Instagram posts per `ADR-0064`)
- Strict `HYG-01` hygiene: imported probe JSON is validated against a strict
  allowlisted schema (unknown fields rejected) and projected before persistence;
  receipts contain zero post text, zero handles, zero cookies/tokens, zero
  device UUIDs/Apple UDIDs, zero screenshots, and zero local paths. Never commit
  receipts or real captured DOM into git.

## Cleanup

Temporary probe files live under `$UNPOLAR_LIVE_PROOF_DIR/_probes` (or
`~/.cache/unpolar-sites/live-device-proofs/_probes`) and `/tmp/verify-live-sites-*`.
Cleaning scratch probes preserves verified receipts and evidence reports:

```sh
rm -rf ~/.cache/unpolar-sites/live-device-proofs/_probes \
       ~/.cache/unpolar-sites/live-device-proofs/_challenges \
       /tmp/verify-live-sites-probes
```

Never kill Safari by process name and never delete verified receipts before
pushing.

## Helpers

- [`scripts/verify_live_sites.py`](scripts/verify_live_sites.py):
  executable stdlib Python verifier supporting `doctor`, `build-probe`,
  `run-desktop`, `prepare-mobile`, `record-mobile`, `verify-proof`, `pre-push`,
  and `--self-test`.
- [`scripts/live_rules.py`](scripts/live_rules.py):
  filter discovery, deterministic `filter_tree_sha256` hashing, `devicectl`
  physical device detection, `HYG-01` leak scanning, and receipt validation.
- [`scripts/live_probe_builder.mjs`](scripts/live_probe_builder.mjs):
  self-contained Node.js ESM-to-IIFE probe bundler built on the workspace's
  existing TypeScript compiler API with zero added dependencies.
- [`features/README.md`](features/README.md): index of all live verification
  surfaces and gates.
