/** Pure declarative format: 1 site-document validator (PURE-01, SITE-02, REQ-IMPORTED-SITES). */

import { parseStrictJson, type StrictJsonValue } from "./json-strict.js";
import { validateSelector } from "./selector.js";
import {
  SITE_DOCUMENT_FORMAT_VERSION,
  SITE_DOCUMENT_LIMITS,
  type PublicSuffixResolver,
  type SiteDocumentItemRule,
  type SiteDocumentLimitId,
  type SiteDocumentMatchPattern,
  type SiteDocumentRegistrableDomain,
  type SiteDocumentSelector,
  type SiteDocumentValidationError,
  type SiteDocumentValidationResult,
} from "./types.js";
import { codePointCount, decodeUtf8Strict, utf8ByteLength } from "./utf8.js";

const ROOT_ALLOWED_KEYS = new Set<string>(["format", "name", "matches", "items"]);
const ROOT_REQUIRED_KEYS: readonly string[] = ["format", "name", "matches", "items"];
const ITEM_ALLOWED_KEYS = new Set<string>(["container", "text"]);
const ITEM_REQUIRED_KEYS: readonly string[] = ["container", "text"];

const NAME_FORBIDDEN_RE = /[\p{Cc}\p{Cf}\p{Zl}\p{Zp}\p{Cs}\p{Co}\p{Cn}]/u;
const NAME_ALLOWED_CHAR_RE = /^[\p{L}\p{Nd} .,:;!?()&'+/-]$/u;
const HOST_UPPERCASE_RE = /[A-Z]/;
const HOST_LABEL_RE = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
const IPV4_LITERAL_RE = /^\d+(?:\.\d+){3}$/;
const ALL_NUMERIC_LABEL_RE = /^\d+$/;
const PATH_FORBIDDEN_RE = /[\s\p{Cc}\p{Cf}#]/u;

type FieldResult<T> =
  | { readonly ok: true; readonly value: T }
  | { readonly ok: false; readonly error: SiteDocumentValidationError };

function reject(
  field: string,
  limit: SiteDocumentLimitId,
  message: string,
): { readonly ok: false; readonly error: SiteDocumentValidationError } {
  return { ok: false, error: { field, limit, message } };
}

function decodeInputText(input: string | Uint8Array): FieldResult<string> {
  if (typeof input === "string") {
    const byteLen = utf8ByteLength(input);
    if (byteLen > SITE_DOCUMENT_LIMITS.maxDocumentUtf8Bytes) {
      return reject(
        "$",
        "document.max_utf8_bytes",
        `Document size ${String(byteLen)} UTF-8 bytes exceeds ${String(SITE_DOCUMENT_LIMITS.maxDocumentUtf8Bytes)} bytes`,
      );
    }
    return { ok: true, value: input };
  }
  if (input.byteLength > SITE_DOCUMENT_LIMITS.maxDocumentUtf8Bytes) {
    return reject(
      "$",
      "document.max_utf8_bytes",
      `Document size ${String(input.byteLength)} UTF-8 bytes exceeds ${String(SITE_DOCUMENT_LIMITS.maxDocumentUtf8Bytes)} bytes`,
    );
  }
  const decoded = decodeUtf8Strict(input);
  if (!decoded.ok) {
    return reject("$", "document.valid_utf8", "Document bytes are not valid UTF-8");
  }
  return { ok: true, value: decoded.text };
}

function validateFormat(value: StrictJsonValue): FieldResult<typeof SITE_DOCUMENT_FORMAT_VERSION> {
  if (value.kind !== "number" || !value.isIntegerToken || !Number.isSafeInteger(value.value)) {
    return reject("format", "format.type_integer", "Field 'format' must be a JSON integer");
  }
  if (value.value !== SITE_DOCUMENT_FORMAT_VERSION) {
    return reject(
      "format",
      "format.exact_value",
      `Unsupported format version ${String(value.value)} (expected ${String(SITE_DOCUMENT_FORMAT_VERSION)})`,
    );
  }
  return { ok: true, value: SITE_DOCUMENT_FORMAT_VERSION };
}

function validateName(value: StrictJsonValue): FieldResult<string> {
  if (value.kind !== "string") {
    return reject("name", "name.type_string", "Field 'name' must be a JSON string");
  }
  if (NAME_FORBIDDEN_RE.test(value.value)) {
    return reject(
      "name",
      "name.forbidden_chars",
      "Field 'name' must not contain control, formatting, or bidirectional characters",
    );
  }
  const normalized = value.value.normalize("NFC");
  if (NAME_FORBIDDEN_RE.test(normalized)) {
    return reject(
      "name",
      "name.forbidden_chars",
      "Field 'name' must not contain control, formatting, or bidirectional characters",
    );
  }
  const charCount = codePointCount(normalized);
  if (charCount < SITE_DOCUMENT_LIMITS.nameMinCharsNfc) {
    return reject("name", "name.min_length", "Field 'name' must have at least 1 character");
  }
  if (charCount > SITE_DOCUMENT_LIMITS.nameMaxCharsNfc) {
    return reject(
      "name",
      "name.max_length",
      `Field 'name' length ${String(charCount)} exceeds ${String(SITE_DOCUMENT_LIMITS.nameMaxCharsNfc)} characters after NFC normalization`,
    );
  }
  if (normalized.startsWith(" ") || normalized.endsWith(" ") || normalized.includes("  ")) {
    return reject(
      "name",
      "name.spacing",
      "Field 'name' must not have leading, trailing, or repeated spaces",
    );
  }
  for (const ch of normalized) {
    if (!NAME_ALLOWED_CHAR_RE.test(ch)) {
      return reject(
        "name",
        "name.allowed_chars",
        "Field 'name' contains a character outside letters, digits, spaces, and .,:;!?()&'+/-",
      );
    }
  }
  return { ok: true, value: normalized };
}

function isIpv4Host(authority: string): boolean {
  if (IPV4_LITERAL_RE.test(authority)) return true;
  if (!authority.includes(".")) return false;
  const labels = authority.split(".");
  return labels.length > 0 && labels.every((label) => ALL_NUMERIC_LABEL_RE.test(label));
}

function validateHostAuthority(
  authority: string,
  field: string,
  psl: PublicSuffixResolver,
): FieldResult<SiteDocumentRegistrableDomain> {
  if (authority.includes("@")) {
    return reject(
      field,
      "matches.no_credentials",
      "Match pattern host must not include credentials",
    );
  }
  if (authority.includes("*")) {
    return reject(field, "matches.no_wildcard_host", "Match pattern host must not contain '*'");
  }
  if (authority.includes("[") || authority.includes("]")) {
    return reject(field, "matches.no_ip_literal", "Match pattern host must not be an IP literal");
  }
  if (authority.includes(":")) {
    return reject(field, "matches.no_port", "Match pattern host must not include a port");
  }
  if (HOST_UPPERCASE_RE.test(authority)) {
    return reject(field, "matches.host_lowercase", "Match pattern host must be lowercase");
  }
  if (isIpv4Host(authority)) {
    return reject(field, "matches.no_ip_literal", "Match pattern host must not be an IP literal");
  }
  if (authority.length < SITE_DOCUMENT_LIMITS.hostMinChars) {
    return reject(
      field,
      "matches.host_min_length",
      `Match pattern host length ${String(authority.length)} is below ${String(SITE_DOCUMENT_LIMITS.hostMinChars)} characters`,
    );
  }
  if (authority.length > SITE_DOCUMENT_LIMITS.hostMaxChars) {
    return reject(
      field,
      "matches.host_max_length",
      `Match pattern host length ${String(authority.length)} exceeds ${String(SITE_DOCUMENT_LIMITS.hostMaxChars)} characters`,
    );
  }
  if (!authority.includes(".")) {
    return reject(field, "matches.host_dot_required", "Match pattern host must contain a dot");
  }
  const labels = authority.split(".");
  if (!labels.every((label) => HOST_LABEL_RE.test(label))) {
    return reject(field, "matches.host_syntax", "Match pattern host has invalid DNS label syntax");
  }
  const registrable = psl.registrableDomain(authority);
  if (registrable === null) {
    return reject(
      field,
      "matches.registrable_domain",
      `Match pattern host '${authority}' has no registrable domain under the pinned Public Suffix List`,
    );
  }
  return { ok: true, value: registrable as SiteDocumentRegistrableDomain };
}

function validateMatchPattern(
  entry: StrictJsonValue,
  idx: number,
  psl: PublicSuffixResolver,
): FieldResult<{
  readonly pattern: SiteDocumentMatchPattern;
  readonly domain: SiteDocumentRegistrableDomain;
}> {
  const field = `matches[${String(idx)}]`;
  if (entry.kind !== "string") {
    return reject(field, "matches.item_type_string", `Field '${field}' must be a JSON string`);
  }
  const raw = entry.value;
  if (!raw.startsWith("https://")) {
    return reject(field, "matches.scheme_https", `Field '${field}' must start with 'https://'`);
  }
  const rest = raw.slice("https://".length);
  const slashIdx = rest.indexOf("/");
  if (slashIdx === -1) {
    return reject(
      field,
      "matches.path_required",
      `Field '${field}' must include a path starting with '/'`,
    );
  }
  const authority = rest.slice(0, slashIdx);
  const pathTail = rest.slice(slashIdx + 1);
  const hostRes = validateHostAuthority(authority, field, psl);
  if (!hostRes.ok) return hostRes;

  if (PATH_FORBIDDEN_RE.test(pathTail)) {
    return reject(
      field,
      "matches.path_syntax",
      `Field '${field}' path must not contain whitespace, control characters, or '#'`,
    );
  }
  const starIdx = pathTail.indexOf("*");
  if (starIdx !== -1 && starIdx !== pathTail.length - 1) {
    return reject(
      field,
      "matches.path_wildcard_final_only",
      `Field '${field}' path allows '*' only as the final character`,
    );
  }
  return {
    ok: true,
    value: { pattern: raw as SiteDocumentMatchPattern, domain: hostRes.value },
  };
}

function validateMatches(
  value: StrictJsonValue,
  psl: PublicSuffixResolver,
): FieldResult<{
  readonly patterns: readonly SiteDocumentMatchPattern[];
  readonly domains: readonly SiteDocumentRegistrableDomain[];
}> {
  if (value.kind !== "array") {
    return reject("matches", "matches.type_array", "Field 'matches' must be a JSON array");
  }
  if (value.items.length < SITE_DOCUMENT_LIMITS.matchesMinItems) {
    return reject(
      "matches",
      "matches.min_items",
      `Field 'matches' must contain at least ${String(SITE_DOCUMENT_LIMITS.matchesMinItems)} pattern`,
    );
  }
  if (value.items.length > SITE_DOCUMENT_LIMITS.matchesMaxItems) {
    return reject(
      "matches",
      "matches.max_items",
      `Field 'matches' exceeds ${String(SITE_DOCUMENT_LIMITS.matchesMaxItems)} patterns`,
    );
  }

  const patterns: SiteDocumentMatchPattern[] = [];
  const domains: SiteDocumentRegistrableDomain[] = [];
  const seenDomains = new Set<string>();
  for (let i = 0; i < value.items.length; i += 1) {
    const item = value.items[i];
    if (item === undefined) continue;
    const res = validateMatchPattern(item, i, psl);
    if (!res.ok) return res;
    patterns.push(res.value.pattern);
    if (!seenDomains.has(res.value.domain)) {
      seenDomains.add(res.value.domain);
      domains.push(res.value.domain);
    }
  }
  return { ok: true, value: { patterns, domains } };
}

function validateItemRule(entry: StrictJsonValue, idx: number): FieldResult<SiteDocumentItemRule> {
  const field = `items[${String(idx)}]`;
  if (entry.kind !== "object") {
    return reject(field, "items.item_type_object", `Field '${field}' must be a JSON object`);
  }
  for (const key of entry.keys) {
    if (!ITEM_ALLOWED_KEYS.has(key)) {
      return reject(`${field}.${key}`, "document.unknown_key", `Unknown field '${field}.${key}'`);
    }
  }
  for (const reqKey of ITEM_REQUIRED_KEYS) {
    if (!entry.entries.has(reqKey)) {
      return reject(
        `${field}.${reqKey}`,
        "document.required_field",
        `Missing required field '${field}.${reqKey}'`,
      );
    }
  }

  const containerVal = entry.entries.get("container");
  if (containerVal === undefined || containerVal.kind !== "string") {
    return reject(
      `${field}.container`,
      "items.container_type_string",
      `Field '${field}.container' must be a JSON string`,
    );
  }
  const containerSel = validateSelector(containerVal.value);
  if (!containerSel.ok) {
    return reject(`${field}.container`, containerSel.limit, containerSel.message);
  }

  const textVal = entry.entries.get("text");
  if (textVal === undefined || textVal.kind !== "array") {
    return reject(
      `${field}.text`,
      "items.text_type_array",
      `Field '${field}.text' must be a JSON array`,
    );
  }
  if (textVal.items.length < SITE_DOCUMENT_LIMITS.itemTextMinSelectors) {
    return reject(
      `${field}.text`,
      "items.text_min_items",
      `Field '${field}.text' must contain at least ${String(SITE_DOCUMENT_LIMITS.itemTextMinSelectors)} selector`,
    );
  }
  if (textVal.items.length > SITE_DOCUMENT_LIMITS.itemTextMaxSelectors) {
    return reject(
      `${field}.text`,
      "items.text_max_items",
      `Field '${field}.text' exceeds ${String(SITE_DOCUMENT_LIMITS.itemTextMaxSelectors)} selectors`,
    );
  }

  const textSelectors: SiteDocumentSelector[] = [];
  for (let j = 0; j < textVal.items.length; j += 1) {
    const selField = `${field}.text[${String(j)}]`;
    const selVal = textVal.items[j];
    if (selVal === undefined || selVal.kind !== "string") {
      return reject(
        selField,
        "items.text_item_type_string",
        `Field '${selField}' must be a JSON string`,
      );
    }
    const selRes = validateSelector(selVal.value);
    if (!selRes.ok) {
      return reject(selField, selRes.limit, selRes.message);
    }
    textSelectors.push(selRes.selector);
  }
  return { ok: true, value: { container: containerSel.selector, text: textSelectors } };
}

function validateItems(value: StrictJsonValue): FieldResult<readonly SiteDocumentItemRule[]> {
  if (value.kind !== "array") {
    return reject("items", "items.type_array", "Field 'items' must be a JSON array");
  }
  if (value.items.length < SITE_DOCUMENT_LIMITS.itemsMinRules) {
    return reject(
      "items",
      "items.min_items",
      `Field 'items' must contain at least ${String(SITE_DOCUMENT_LIMITS.itemsMinRules)} rule`,
    );
  }
  if (value.items.length > SITE_DOCUMENT_LIMITS.itemsMaxRules) {
    return reject(
      "items",
      "items.max_items",
      `Field 'items' exceeds ${String(SITE_DOCUMENT_LIMITS.itemsMaxRules)} rules`,
    );
  }
  const rules: SiteDocumentItemRule[] = [];
  for (let i = 0; i < value.items.length; i += 1) {
    const item = value.items[i];
    if (item === undefined) continue;
    const ruleRes = validateItemRule(item, i);
    if (!ruleRes.ok) return ruleRes;
    rules.push(ruleRes.value);
  }
  return { ok: true, value: rules };
}

export function validateSiteDocument(
  input: string | Uint8Array,
  psl: PublicSuffixResolver,
): SiteDocumentValidationResult {
  const textRes = decodeInputText(input);
  if (!textRes.ok) return textRes;

  const parsed = parseStrictJson(textRes.value);
  if (!parsed.ok) {
    if (parsed.error.kind === "duplicate_key") {
      return reject(parsed.error.field, "document.duplicate_key", parsed.error.message);
    }
    return reject("$", "document.valid_json", parsed.error.message);
  }

  const root = parsed.value;
  if (root.kind !== "object") {
    return reject("$", "document.root_object", "Site document root must be a JSON object");
  }
  for (const key of root.keys) {
    if (!ROOT_ALLOWED_KEYS.has(key)) {
      return reject(key, "document.unknown_key", `Unknown field '${key}'`);
    }
  }
  for (const reqKey of ROOT_REQUIRED_KEYS) {
    if (!root.entries.has(reqKey)) {
      return reject(reqKey, "document.required_field", `Missing required field '${reqKey}'`);
    }
  }

  const formatVal = root.entries.get("format");
  const nameVal = root.entries.get("name");
  const matchesVal = root.entries.get("matches");
  const itemsVal = root.entries.get("items");
  if (
    formatVal === undefined ||
    nameVal === undefined ||
    matchesVal === undefined ||
    itemsVal === undefined
  ) {
    return reject("$", "document.required_field", "Missing required root field");
  }

  const formatRes = validateFormat(formatVal);
  if (!formatRes.ok) return formatRes;

  const nameRes = validateName(nameVal);
  if (!nameRes.ok) return nameRes;

  const matchesRes = validateMatches(matchesVal, psl);
  if (!matchesRes.ok) return matchesRes;

  const itemsRes = validateItems(itemsVal);
  if (!itemsRes.ok) return itemsRes;

  return {
    ok: true,
    document: {
      format: formatRes.value,
      name: nameRes.value,
      matches: matchesRes.value.patterns,
      registrableDomains: matchesRes.value.domains,
      items: itemsRes.value,
    },
  };
}
