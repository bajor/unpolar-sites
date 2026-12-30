import type { LiteralHttpsMatchPattern, PluginManifest, SiteId } from "@unpolar/sites-contract";

const SITE_ID_RE = /^[a-z][a-z0-9-]{0,31}$/;
const HTTPS_PATTERN_RE =
  /^https:\/\/[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+\/[^\s*]*\*?$/;

function isSiteId(value: string): value is SiteId {
  return SITE_ID_RE.test(value);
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

function parseMatchPattern(value: string): LiteralHttpsMatchPattern {
  if (!isLiteralHttpsMatchPattern(value)) {
    throw new RangeError(`Invalid literal https match pattern: ${value}`);
  }
  return value;
}

export const INSTAGRAM_MANIFEST: PluginManifest = Object.freeze({
  schema: 1,
  siteId: parseSiteId("instagram"),
  name: "Instagram",
  matches: Object.freeze([
    parseMatchPattern("https://www.instagram.com/*"),
    parseMatchPattern("https://instagram.com/*"),
  ]),
  reads: Object.freeze(["post captions", "post comments"]),
});

export const INSTAGRAM_SUPPORTED_HOSTS: ReadonlySet<string> = new Set(
  INSTAGRAM_MANIFEST.matches.map((pattern) => new URL(pattern).hostname),
);
