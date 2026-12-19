# Regenerate and commit on manifest edits

Regenerates `docs/diagrams/architecture.svg` from `pnpm-workspace.yaml` and
workspace `package.json` files whenever workspace packages or declared
dependencies change, then verifies the committed file matches a fresh render.

## Sub-features

- `regen-write` overwrites `docs/diagrams/architecture.svg` with a fresh
  deterministic SVG render from the workspace manifests.
- `regen-stdout` prints the exact SVG XML to stdout without mutating the
  working tree.
- `regen-verify` confirms `make check-arch-diagram` exits `0` immediately after
  regeneration.

## How to get to it (user POV)

- Run `make gen-arch-diagram` followed by `make check-arch-diagram` from the
  repository root.
- Run `python3 tools/sites gen-arch-diagram --stdout` to preview the SVG output
  without writing to disk.

## Driving it with `make` and `tools/sites`

Preconditions:

- `verify_architecture_diagram.py doctor` reports `[doctor] OK (errors=0)`.
- `pnpm-workspace.yaml` and all workspace `package.json` files are valid.

- **Regenerate diagram.** Run `make gen-arch-diagram`. Exit code `0` and stdout
  prints `gen-arch-diagram: wrote docs/diagrams/architecture.svg`.
- **Confirm freshness.** Run `make check-arch-diagram`. Exit code `0` and
  stdout prints `check-arch-diagram: PASS`.
- **Inspect diff before committing.** Run `git diff -- docs/diagrams/architecture.svg`
  to confirm only expected package/edge changes appear, then stage and commit
  `docs/diagrams/architecture.svg` alongside the manifest change.

## Gotchas

- Never hand-edit `docs/diagrams/architecture.svg`; `docs/diagrams/*.svg` is
  marked `linguist-generated=true` in `.gitattributes` and any manual edit
  breaks `DIAG-01`.
- `gen-arch-diagram` refuses to write if `docs/diagrams/architecture.svg` is a
  symlink.
