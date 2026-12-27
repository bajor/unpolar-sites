import type {
  LiteralHttpsMatchPattern,
  PluginManifest,
  RegistrableDomain,
  SiteId,
} from "@unpolar/sites-contract";

const SITE_ID_RE = /^[a-z][a-z0-9-]{0,31}$/;
const DOMAIN_RE =
  /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/;
const HTTPS_PATTERN_RE =
  /^https:\/\/[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+\/[^\s*]*\*?$/;

function isSiteId(value: string): value is SiteId {
  return SITE_ID_RE.test(value);
}

function isRegistrableDomain(value: string): value is RegistrableDomain {
  return DOMAIN_RE.test(value);
}

function isLiteralHttpsMatchPattern(value: string): value is LiteralHttpsMatchPattern {
  return HTTPS_PATTERN_RE.test(value);
}

function parseSiteId(value: string): SiteId {
  if (!isSiteId(value)) {
    throw new RangeError(`Invalid siteId: ${value}`);
  }
  return value;
}

function parseDomain(value: string): RegistrableDomain {
  if (!isRegistrableDomain(value)) {
    throw new RangeError(`Invalid registrable domain: ${value}`);
  }
  return value;
}

function parseMatchPattern(value: string): LiteralHttpsMatchPattern {
  if (!isLiteralHttpsMatchPattern(value)) {
    throw new RangeError(`Invalid literal https match pattern: ${value}`);
  }
  return value;
}

const ALIAS_MAP: Readonly<Record<RegistrableDomain, RegistrableDomain>> = Object.freeze({
  [parseDomain("twitter.com")]: parseDomain("x.com"),
});

export const X_MANIFEST: PluginManifest = Object.freeze({
  schema: 1,
  siteId: parseSiteId("x"),
  name: "X",
  matches: Object.freeze([
    parseMatchPattern("https://x.com/*"),
    parseMatchPattern("https://www.x.com/*"),
    parseMatchPattern("https://mobile.x.com/*"),
    parseMatchPattern("https://twitter.com/*"),
  ]),
  canonicalDomainAliases: ALIAS_MAP,
  reads: Object.freeze(["post text"]),
});

export const X_SUPPORTED_HOSTS: ReadonlySet<string> = new Set(
  X_MANIFEST.matches.map((pattern) => new URL(pattern).hostname),
);
