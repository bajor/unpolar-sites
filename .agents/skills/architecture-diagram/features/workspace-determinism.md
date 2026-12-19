# Workspace determinism and `PURE-01` groups

Verifies that two consecutive renders of the workspace manifests produce
byte-identical SVG output with zero timestamps, dynamically discover packages
from `pnpm-workspace.yaml`, and place DOM-only packages inside `PURE-01`
groups.

## Sub-features

- `determinism-repeat-render` proves two back-to-back renders produce identical
  SHA-256 digests and match committed `docs/diagrams/architecture.svg`.
- `determinism-no-timestamps` guarantees zero timestamps, host paths, or random
  identifiers enter the SVG XML.
- `determinism-pure-groups` confirms `@unpolar/sites-contract` (and bundled
  plugins under `plugins/*` once added) render inside `data-gate="PURE-01"`
  groups.

## How to get to it (user POV)

- Run
  `python3 .agents/skills/architecture-diagram/scripts/verify_architecture_diagram.py verify-determinism`
  or `verify_architecture_diagram.py all --evidence-dir /tmp/architecture-diagram-sites-proof`.

## Driving it with `verify_architecture_diagram.py`

Preconditions:

- Clean repository checkout with committed `docs/diagrams/architecture.svg`.
- `verify_architecture_diagram.py doctor` reports `[doctor] OK (errors=0)`.

- **Run determinism proof.** Run
  `python3 .agents/skills/architecture-diagram/scripts/verify_architecture_diagram.py all --evidence-dir /tmp/architecture-diagram-sites-proof`.
  Exit code `0` and stdout prints `[doctor] OK (errors=0)`,
  `[check] OK (errors=0)`, `[verify-determinism] OK (errors=0)`, and
  `Overall: PASS (total_errors=0)`.
- **Inspect proof artifact.** Read
  `/tmp/architecture-diagram-sites-proof/report.json` and confirm
  `render_1_sha256 == render_2_sha256 == committed_sha256` and
  `pure_group_packages` includes `@unpolar/sites-contract`.

## Gotchas

- Adding a new workspace glob in R2+ (for example `documents/*` in
  `pnpm-workspace.yaml`) is picked up automatically on the next
  `make gen-arch-diagram`; never hard-code package names in
  `tools/sites/arch_diagram.py`.
- Cleanup removes only disposable negative-test directories and must never
  delete `/tmp/architecture-diagram-sites-proof`.
