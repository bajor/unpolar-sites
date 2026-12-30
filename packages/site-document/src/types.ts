export const SITE_DOCUMENT_FORMAT_VERSION = 1 as const;

export type SiteDocumentFormatVersion = typeof SITE_DOCUMENT_FORMAT_VERSION;

export type SiteDocumentRegistrableDomain = string & {
  readonly __brand: "SiteDocumentRegistrableDomain";
};

export type SiteDocumentMatchPattern = string & {
  readonly __brand: "SiteDocumentMatchPattern";
};

export type SiteDocumentSelector = string & {
  readonly __brand: "SiteDocumentSelector";
};

export const SITE_DOCUMENT_LIMITS = Object.freeze({
  maxDocumentUtf8Bytes: 8192,
  format: 1,
  nameMinCharsNfc: 1,
  nameMaxCharsNfc: 60,
  matchesMinItems: 1,
  matchesMaxItems: 4,
  hostMinChars: 4,
  hostMaxChars: 253,
  itemsMinRules: 1,
  itemsMaxRules: 8,
  itemTextMinSelectors: 1,
  itemTextMaxSelectors: 4,
  selectorMinChars: 1,
  selectorMaxChars: 120,
  selectorMaxCombinators: 3,
  selectorMaxQualifiers: 3,
  selectorTypeMaxChars: 16,
  selectorNameMaxChars: 64,
  selectorAttrNameMaxChars: 32,
  selectorQuotedMaxChars: 64,
} as const);

export type SiteDocumentLimitId =
  | "document.max_utf8_bytes"
  | "document.valid_utf8"
  | "document.valid_json"
  | "document.root_object"
  | "document.duplicate_key"
  | "document.unknown_key"
  | "document.required_field"
  | "format.type_integer"
  | "format.exact_value"
  | "name.type_string"
  | "name.forbidden_chars"
  | "name.min_length"
  | "name.max_length"
  | "name.spacing"
  | "name.allowed_chars"
  | "matches.type_array"
  | "matches.min_items"
  | "matches.max_items"
  | "matches.item_type_string"
  | "matches.scheme_https"
  | "matches.path_required"
  | "matches.no_credentials"
  | "matches.no_port"
  | "matches.no_ip_literal"
  | "matches.no_wildcard_host"
  | "matches.host_lowercase"
  | "matches.host_min_length"
  | "matches.host_max_length"
  | "matches.host_dot_required"
  | "matches.host_syntax"
  | "matches.registrable_domain"
  | "matches.path_syntax"
  | "matches.path_wildcard_final_only"
  | "items.type_array"
  | "items.min_items"
  | "items.max_items"
  | "items.item_type_object"
  | "items.container_type_string"
  | "items.text_type_array"
  | "items.text_min_items"
  | "items.text_max_items"
  | "items.text_item_type_string"
  | "selector.min_length"
  | "selector.max_length"
  | "selector.no_universal"
  | "selector.no_pseudo"
  | "selector.combinator_syntax"
  | "selector.max_combinators"
  | "selector.max_qualifiers"
  | "selector.type_syntax"
  | "selector.name_syntax"
  | "selector.attribute_syntax"
  | "selector.attrname_syntax"
  | "selector.quoted_syntax";

export interface SiteDocumentItemRule {
  readonly container: SiteDocumentSelector;
  readonly text: readonly SiteDocumentSelector[];
}

export interface SiteDocument {
  readonly format: SiteDocumentFormatVersion;
  readonly name: string;
  readonly matches: readonly SiteDocumentMatchPattern[];
  readonly registrableDomains: readonly SiteDocumentRegistrableDomain[];
  readonly items: readonly SiteDocumentItemRule[];
}

export interface SiteDocumentValidationError {
  readonly field: string;
  readonly limit: SiteDocumentLimitId;
  readonly message: string;
}

export type SiteDocumentValidationResult =
  | { readonly ok: true; readonly document: SiteDocument }
  | { readonly ok: false; readonly error: SiteDocumentValidationError };

export interface PublicSuffixResolver {
  registrableDomain(host: string): string | null;
}
