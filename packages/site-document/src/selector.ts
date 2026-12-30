/** Pure section 6 CSS selector grammar validator (PURE-01, SITE-02). */

import {
  SITE_DOCUMENT_LIMITS,
  type SiteDocumentLimitId,
  type SiteDocumentSelector,
} from "./types.js";
import { codePointCount } from "./utf8.js";

export type SelectorLimitId = Extract<SiteDocumentLimitId, `selector.${string}`>;

export type SelectorValidationResult =
  | { readonly ok: true; readonly selector: SiteDocumentSelector }
  | { readonly ok: false; readonly limit: SelectorLimitId; readonly message: string };

const TYPE_RE = /^[a-z][a-z0-9]{0,15}$/;
const NAME_RE = /^[A-Za-z0-9_-]{1,64}$/;
const ATTRNAME_RE = /^[a-z-]{1,32}$/;

function isControlCode(code: number): boolean {
  return code <= 0x1f || (code >= 0x7f && code <= 0x9f);
}

function isCombinatorBoundary(ch: string): boolean {
  return (
    ch === " " ||
    ch === ">" ||
    ch === "," ||
    ch === "+" ||
    ch === "~" ||
    ch === "\t" ||
    ch === "\n" ||
    ch === "\r"
  );
}

function isSimpleDelimiter(ch: string): boolean {
  return (
    isCombinatorBoundary(ch) || ch === "." || ch === "#" || ch === "[" || ch === ":" || ch === "*"
  );
}

function isNameDelimiter(ch: string): boolean {
  return isSimpleDelimiter(ch) || ch === "]" || ch === '"' || ch === "'" || ch === "=";
}

type StepFailure = {
  readonly ok: false;
  readonly limit: SelectorLimitId;
  readonly message: string;
};
type StepSuccess = { readonly ok: true; readonly nextPos: number };
type StepResult = StepSuccess | StepFailure;

function fail(limit: SelectorLimitId, message: string): StepFailure {
  return { ok: false, limit, message };
}

function parseNameQualifier(raw: string, start: number): StepResult {
  const prefix = raw[start] ?? "";
  let pos = start + 1;
  while (pos < raw.length) {
    const ch = raw[pos];
    if (ch === undefined || isNameDelimiter(ch)) break;
    pos += 1;
  }
  const token = raw.slice(start + 1, pos);
  if (!NAME_RE.test(token)) {
    return fail(
      "selector.name_syntax",
      `Invalid ${prefix === "." ? "class" : "id"} name '${token}' (expected 1..64 of A-Za-z0-9_-)`,
    );
  }
  return { ok: true, nextPos: pos };
}

function parseAttributeQuotedValue(raw: string, quoteStart: number): StepResult {
  let pos = quoteStart + 1;
  while (pos < raw.length) {
    const ch = raw[pos];
    const code = raw.charCodeAt(pos);
    if (ch === '"') {
      const value = raw.slice(quoteStart + 1, pos);
      const afterQuote = raw[pos + 1];
      if (afterQuote !== "]") {
        const closeBracket = raw.indexOf("]", pos + 1);
        const anotherQuote = raw.indexOf('"', pos + 1);
        if (anotherQuote !== -1 && (closeBracket === -1 || anotherQuote < closeBracket)) {
          return fail("selector.quoted_syntax", "Quoted attribute value must not contain '\"'");
        }
        return fail(
          "selector.attribute_syntax",
          "Attribute selector must end immediately with ']'",
        );
      }
      const len = codePointCount(value);
      if (len < 1 || len > SITE_DOCUMENT_LIMITS.selectorQuotedMaxChars) {
        return fail(
          "selector.quoted_syntax",
          `Quoted attribute value length ${String(len)} must be 1..${String(SITE_DOCUMENT_LIMITS.selectorQuotedMaxChars)}`,
        );
      }
      return { ok: true, nextPos: pos + 2 };
    }
    if (ch === "\\" || isControlCode(code)) {
      return fail(
        "selector.quoted_syntax",
        "Quoted attribute value must not contain backslash or control characters",
      );
    }
    pos += 1;
  }
  return fail("selector.attribute_syntax", "Unterminated quoted value in attribute selector");
}

function parseAttributeQualifier(raw: string, start: number): StepResult {
  let pos = start + 1;
  while (pos < raw.length) {
    const ch = raw[pos];
    if (
      ch === undefined ||
      ch === "=" ||
      ch === "]" ||
      ch === "~" ||
      ch === "|" ||
      ch === "^" ||
      ch === "$" ||
      ch === "*" ||
      ch === " " ||
      ch === "\t"
    ) {
      break;
    }
    pos += 1;
  }
  const attrName = raw.slice(start + 1, pos);
  if (raw[pos] !== "=") {
    return fail(
      "selector.attribute_syntax",
      'Attribute selector must use exact equality [attrname="quoted"]',
    );
  }
  if (!ATTRNAME_RE.test(attrName)) {
    return fail(
      "selector.attrname_syntax",
      `Invalid attribute name '${attrName}' (expected 1..32 of a-z and '-')`,
    );
  }
  const quotePos = pos + 1;
  if (raw[quotePos] !== '"') {
    return fail("selector.attribute_syntax", "Attribute selector value must be double-quoted");
  }
  return parseAttributeQuotedValue(raw, quotePos);
}

function parseSimpleSelector(raw: string, start: number): StepResult {
  let pos = start;
  const first = raw[pos];
  if (first === undefined) {
    return fail("selector.combinator_syntax", "Expected simple selector after combinator");
  }
  if (first === "*") {
    return fail("selector.no_universal", "Universal selector '*' is forbidden");
  }
  if (first === ":") {
    return fail("selector.no_pseudo", "Pseudo-classes and pseudo-elements are forbidden");
  }
  if (isCombinatorBoundary(first)) {
    return fail("selector.combinator_syntax", "Unexpected combinator or whitespace in selector");
  }

  let hasType = false;
  if (first !== "." && first !== "#" && first !== "[") {
    const typeStart = pos;
    while (pos < raw.length) {
      const ch = raw[pos];
      if (ch === undefined || isSimpleDelimiter(ch)) break;
      pos += 1;
    }
    const typeToken = raw.slice(typeStart, pos);
    if (!TYPE_RE.test(typeToken)) {
      return fail(
        "selector.type_syntax",
        `Invalid type selector '${typeToken}' (expected 1..16 lowercase a-z/0-9 starting with a-z)`,
      );
    }
    hasType = true;
  }

  let qualifiers = 0;
  while (pos < raw.length) {
    const ch = raw[pos];
    if (ch === undefined || isCombinatorBoundary(ch)) break;
    if (ch === ":") {
      return fail("selector.no_pseudo", "Pseudo-classes and pseudo-elements are forbidden");
    }
    if (ch === "*") {
      return fail("selector.no_universal", "Universal selector '*' is forbidden");
    }
    if (ch === "." || ch === "#") {
      qualifiers += 1;
      if (qualifiers > SITE_DOCUMENT_LIMITS.selectorMaxQualifiers) {
        return fail(
          "selector.max_qualifiers",
          `Simple selector exceeds ${String(SITE_DOCUMENT_LIMITS.selectorMaxQualifiers)} qualifiers`,
        );
      }
      const res = parseNameQualifier(raw, pos);
      if (!res.ok) return res;
      pos = res.nextPos;
      continue;
    }
    if (ch === "[") {
      qualifiers += 1;
      if (qualifiers > SITE_DOCUMENT_LIMITS.selectorMaxQualifiers) {
        return fail(
          "selector.max_qualifiers",
          `Simple selector exceeds ${String(SITE_DOCUMENT_LIMITS.selectorMaxQualifiers)} qualifiers`,
        );
      }
      const res = parseAttributeQualifier(raw, pos);
      if (!res.ok) return res;
      pos = res.nextPos;
      continue;
    }
    return fail("selector.type_syntax", `Unexpected token '${ch}' inside simple selector`);
  }

  if (!hasType && qualifiers === 0) {
    return fail("selector.combinator_syntax", "Empty simple selector");
  }
  return { ok: true, nextPos: pos };
}

function parseCombinator(raw: string, pos: number): StepResult {
  if (raw.startsWith(" > ", pos)) {
    if (pos + 3 >= raw.length) {
      return fail("selector.combinator_syntax", "Trailing ' > ' combinator in selector");
    }
    return { ok: true, nextPos: pos + 3 };
  }
  if (raw[pos] === " ") {
    const next = raw[pos + 1];
    if (next === undefined || isCombinatorBoundary(next)) {
      return fail(
        "selector.combinator_syntax",
        "Selector allows only single-space (' ') or child (' > ') combinators",
      );
    }
    return { ok: true, nextPos: pos + 1 };
  }
  return fail(
    "selector.combinator_syntax",
    `Unsupported combinator '${raw[pos] ?? ""}' in selector`,
  );
}

export function validateSelector(raw: string): SelectorValidationResult {
  const length = codePointCount(raw);
  if (length < SITE_DOCUMENT_LIMITS.selectorMinChars) {
    return fail("selector.min_length", "Selector must not be empty");
  }
  if (length > SITE_DOCUMENT_LIMITS.selectorMaxChars) {
    return fail(
      "selector.max_length",
      `Selector length ${String(length)} exceeds ${String(SITE_DOCUMENT_LIMITS.selectorMaxChars)} characters`,
    );
  }

  let pos = 0;
  let combinators = 0;
  while (pos < raw.length) {
    const simpleRes = parseSimpleSelector(raw, pos);
    if (!simpleRes.ok) return simpleRes;
    pos = simpleRes.nextPos;
    if (pos >= raw.length) break;

    combinators += 1;
    if (combinators > SITE_DOCUMENT_LIMITS.selectorMaxCombinators) {
      return fail(
        "selector.max_combinators",
        `Selector exceeds ${String(SITE_DOCUMENT_LIMITS.selectorMaxCombinators)} combinators`,
      );
    }
    const combRes = parseCombinator(raw, pos);
    if (!combRes.ok) return combRes;
    pos = combRes.nextPos;
  }

  return { ok: true, selector: raw as SiteDocumentSelector };
}
