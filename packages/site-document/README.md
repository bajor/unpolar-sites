# @unpolar/site-document

Versioned declarative `format: 1` site-document specification, pure ES2022
TypeScript validator, pinned Mozilla Public Suffix List snapshot, and
conformance fixtures (`SITE-02`, `REQ-IMPORTED-SITES`).

## Contents

- `VERSION` — monotonic site-document format major version (`1`).
- `schema/site-document.format.json` — single machine-readable definition of
  all field limits, selector grammar productions, and rule identifiers.
- `schema/site-document.schema.json` — strict JSON Schema (draft 2020-12).
- `conformance/valid.example.json` — normative valid example document.
- `conformance/refusals.json` — refusal fixtures covering every limit and
  selector grammar rule, each naming its expected field and rule ID.
- `data/public_suffix_list.dat` — unmodified Mozilla Public Suffix List
  snapshot (`a41d76414645d0089818616ea680f45238f35c83`, MPL-2.0).
- `src/` — pure zero-dependency TypeScript validator (`PURE-01`: no DOM,
  network, storage, clock, or Node.js APIs).
