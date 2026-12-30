# Declarative Site Document Format (`format: 1`)

This folder holds validated declarative site documents for `format: 1`
(`SITE-02`, `REQ-IMPORTED-SITES`) alongside their synthetic fixture pages.

A site document is pure JSON data that declares **which elements on a website
are read**. It holds no scripts, no network addresses to call, no questions,
no answers, no thresholds, and no prose beyond its `name`.

## Machine-Readable Sources

- Format specification (limits and selector grammar):
  [`packages/site-document/schema/site-document.format.json`](../packages/site-document/schema/site-document.format.json)
- Strict JSON Schema (draft 2020-12):
  [`packages/site-document/schema/site-document.schema.json`](../packages/site-document/schema/site-document.schema.json)
- Valid conformance example:
  [`packages/site-document/conformance/valid.example.json`](../packages/site-document/conformance/valid.example.json)
- Refusal conformance fixtures:
  [`packages/site-document/conformance/refusals.json`](../packages/site-document/conformance/refusals.json)
- Published example document: [`example-forum.json`](example-forum.json)
  (synthetic fixture page: [`fixtures/example-forum.html`](fixtures/example-forum.html))

## Decoding Rules and Field Limits

A document is decoded strictly: an unknown key, a duplicate key at any nesting
level, a wrong type, a missing required field, invalid UTF-8, or any limit
violation below refuses the entire document and names the failing field and
limit. Nothing is silently repaired or defaulted.

- **Document size:** at most `8,192` UTF-8 bytes.
- **Root object keys:** only `format`, `name`, `matches`, and `items` (all
  required).

| Field | Type | Limits |
|---|---|---|
| `format` | integer | Exactly `1`. Newer or unknown versions are refused, never guessed. |
| `name` | string | `1` to `60` Unicode characters after NFC normalization; letters, decimal digits, ASCII spaces, and `.,:;!?()&'+/-` only; no control, formatting, or bidirectional characters; no leading, trailing, or repeated spaces. |
| `matches` | array of strings | `1` to `4` patterns, each `https://<host>/<path>`: literal lowercase DNS host of `4` to `253` characters with at least one dot, resolving to a registrable domain under the pinned Mozilla Public Suffix List (bare public suffixes such as `co.uk` or `github.io` are refused), with no wildcard, port, credentials, or IP literal; path with no whitespace, control characters, or `#`, and `*` allowed only as the final character. |
| `items` | array of objects | `1` to `8` rules, each `{"container": <selector>, "text": [<selector>, ...]}` with `1` to `4` text selectors and no extra keys. |

## Selector Grammar

Every `container` and `text` selector is `1` to `120` characters matching this
exact grammar and nothing else:

```text
Legend: | is a choice; [ ] is optional; { }0,3 repeats zero to three times.

selector   = simple { (" " | " > ") simple }0,3
simple     = [type] { class | id | attribute }0,3   (never empty)
type       = 1 to 16 lowercase letters or digits, starting with a letter
class      = "." name
id         = "#" name
attribute  = "[" attrname "=" quoted "]"
attrname   = 1 to 32 characters of a-z and "-"
quoted     = a double-quoted value of 1 to 64 characters, with no quote,
             backslash or control character
name       = 1 to 64 characters of letters, digits, "_" and "-"
```

Forbidden in selectors: `*` (universal), `:` / `::` (pseudo-classes and
pseudo-elements), `+` / `~` (sibling combinators), `,` (comma lists), bare `>`
without surrounding spaces, non-equality attribute operators (`~=`, `|=`, `^=`,
`$=` , `*=`), presence-only attributes (`[data-x]`), single-quoted values, and
leading, trailing, or repeated spaces.

## Example Document

```json
{
  "format": 1,
  "name": "Example Forum",
  "matches": [
    "https://forum.example.com/*",
    "https://m.forum.example.com/*"
  ],
  "items": [
    {
      "container": "article.thread",
      "text": ["h2.thread-title", "div.thread-excerpt"]
    },
    {
      "container": "li.comment",
      "text": ["div.comment-body"]
    }
  ]
}
```

## Validating Published Documents

Every `<slug>.json` file under `documents/` must:

1. Pass the single pure validator (`@unpolar/site-document`) against the pinned
   Public Suffix List snapshot.
2. Provide a matching synthetic HTML fixture page at
   `documents/fixtures/<slug>.html` containing zero real accounts, private
   emails, or local paths (`HYG-01`).
3. Extract at least one item with non-empty text for each declared rule from
   its fixture page.

Run the check locally with:

```sh
make check-documents
```
