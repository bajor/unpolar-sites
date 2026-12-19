# Check diagram drift (`DIAG-01`)

Detects stale or hand-edited `docs/diagrams/architecture.svg` against
`pnpm-workspace.yaml` and workspace `package.json` manifests as an
advisory/nightly check without blocking `make check-fast` or
`.githooks/pre-commit` (`ADR-0064`).

## Sub-features

- `drift-added-package` fails naming `docs/diagrams/architecture.svg` when a
  new workspace package is added under `pnpm-workspace.yaml` globs without
  regenerating.
- `drift-added-edge` fails naming `docs/diagrams/architecture.svg` when a new
  dependency edge between workspace packages is added without regenerating.
- `drift-hand-edit` fails naming `docs/diagrams/architecture.svg` when the
  committed SVG is modified by hand on an unchanged tree.
- `drift-advisory-isolation` confirms `make check-fast` and
  `.githooks/pre-commit` do not invoke `check-arch-diagram`, and CI runs it
  under `arch-diagram` with `continue-on-error: true`.

## How to get to it (user POV)

- Run `make check-arch-diagram` from the repository root.
- Run `python3 .agents/skills/architecture-diagram/scripts/verify_architecture_diagram.py check`.

## Driving it with `make` and `verify_architecture_diagram.py`

Preconditions:

- Clean repository checkout with committed `docs/diagrams/architecture.svg`.
- `verify_architecture_diagram.py doctor` reports `[doctor] OK (errors=0)`.

- **Check clean tree.** Run `make check-arch-diagram`. Exit code `0` and stdout
  prints `check-arch-diagram: PASS`.
- **Check via skill helper.** Run
  `python3 .agents/skills/architecture-diagram/scripts/verify_architecture_diagram.py check`.
  Exit code `0` and stdout prints `[check] OK (errors=0)`.
- **Observe drift on disposable copy.** Copy the repo to
  `/tmp/arch-diagram-sites-neg-drift`, add a workspace package (for example
  `plugins/sample/package.json`) or dependency edge (or hand-edit
  `docs/diagrams/architecture.svg`), and run `make check-arch-diagram` inside
  that copy. Exit code `1` and stderr names `DIAG-01: docs/diagrams/architecture.svg`.
- **Confirm advisory isolation.** Inside the same disposable copy with a stale
  SVG, run `make check-fast-portable`. Exit code `0` (fast checks remain
  unblocked).
- **Clean up disposable copy.** Remove `/tmp/arch-diagram-sites-neg-drift`
  after verification.

## Gotchas

- `make check-arch-diagram` compares raw UTF-8 bytes; even whitespace or XML
  comment edits in `docs/diagrams/architecture.svg` fail `DIAG-01`.
- Do not wire `check-arch-diagram` into `check-fast`, `check`, or
  `.githooks/pre-commit`: `ADR-0064` decision 16 explicitly makes `DIAG-01`
  advisory/nightly.
