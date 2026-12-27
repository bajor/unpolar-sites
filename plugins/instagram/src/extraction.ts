import type {
  DegradedExtraction,
  DiscoveredItemsResult,
  ExtractionBounds,
  PageMatchResult,
  PresentationAnchorsResult,
  TextExtractionResult,
} from "@unpolar/sites-contract";
import { BoundedTextAccumulator, collectElementText } from "./bounds-walker.js";
import { INSTAGRAM_SUPPORTED_HOSTS } from "./manifest.js";

const RESERVED_IDLE_PREFIXES = new Set([
  "accounts",
  "direct",
  "explore",
  "reels",
  "stories",
  "challenge",
  "consent",
  "legal",
  "about",
  "developer",
  "api",
  "session",
]);

const PERMALINK_PATH_RE = /^\/(?:([a-z0-9._-]+)\/)?(p|reel)\/([a-z0-9_-]+)$/;

const EXCLUDED_CAPTION_ANCESTOR_SELECTOR = [
  "header",
  "footer",
  "form",
  "nav",
  "button",
  "a",
  "h2",
  "h3",
  "time",
  "ul",
  "ol",
  '[role="presentation"]',
  '[role="toolbar"]',
  '[role="button"]',
  '[role="status"]',
  '[role="tablist"]',
  '[role="progressbar"]',
  '[role="list"]',
  '[role="listitem"]',
  "[aria-live]",
].join(", ");

const EXCLUDED_TEXT_DESCENDANT_SELECTOR = [
  "button",
  "h2",
  "h3",
  "time",
  "svg",
  "script",
  "style",
  "nav",
  '[role="button"]',
  '[role="status"]',
  '[role="tablist"]',
  '[role="progressbar"]',
  "[aria-live]",
  '[aria-hidden="true"]',
].join(", ");

function normalizePathname(pathname: string): string {
  const lower = pathname.toLowerCase();
  return lower.length > 1 && lower.endsWith("/") ? lower.slice(0, -1) : lower;
}

function isLoginWall(document: Document): boolean {
  if (document.querySelector('main article, [role="main"] article') !== null) {
    return false;
  }
  return (
    document.querySelector('form#loginForm, input[name="username"], input[name="password"]') !==
    null
  );
}

export function matchesInstagramPage(url: URL, document: Document): PageMatchResult {
  if (url.protocol !== "https:" || !INSTAGRAM_SUPPORTED_HOSTS.has(url.hostname.toLowerCase())) {
    return { kind: "Unsupported" };
  }
  const pathname = normalizePathname(url.pathname);
  if (pathname === "/") {
    return isLoginWall(document) ? { kind: "Idle" } : { kind: "Supported", view: "home" };
  }
  const match = PERMALINK_PATH_RE.exec(pathname);
  const leading = match?.[1];
  if (match !== null && (leading === undefined || !RESERVED_IDLE_PREFIXES.has(leading))) {
    return { kind: "Supported", view: "permalink" };
  }
  return { kind: "Idle" };
}

export function discoverInstagramItems(
  root: ParentNode,
  document: Document,
): DiscoveredItemsResult {
  let searchRoot: ParentNode = root;
  if (root === document) {
    const main = document.querySelector('main, [role="main"]');
    if (main === null) return { kind: "Degraded", reason: "missingFeedRoot" };
    searchRoot = main;
  }

  const items = Array.from(searchRoot.querySelectorAll("article")).filter(
    (el) => el.closest("aside, nav") === null && el.parentElement?.closest("article") == null,
  );
  return items.length === 0
    ? { kind: "Degraded", reason: "missingItemContainers" }
    : { kind: "Items", items };
}

export function isValidInstagramArticle(item: Element): boolean {
  return item.matches("article");
}

function normalizeHrefPath(href: string): string {
  const trimmed = href.trim();
  try {
    return normalizePathname(new URL(trimmed, "https://www.instagram.com").pathname);
  } catch {
    return normalizePathname(trimmed);
  }
}

function collectHeaderAuthorHrefs(item: Element): ReadonlySet<string> {
  const hrefs = new Set<string>();
  const header = item.querySelector("header");
  if (header === null) return hrefs;
  for (const link of header.querySelectorAll("a[href]")) {
    const path = normalizeHrefPath(link.getAttribute("href") ?? "");
    if (path.length > 1) hrefs.add(path);
  }
  return hrefs;
}

function isEngagementSection(section: Element): boolean {
  return (
    section.querySelector(
      'button, [role="button"], a[href*="/liked_by/"], a[href*="/comments/"]',
    ) !== null
  );
}

function isInsideExcludedContainer(element: Element, item: Element): boolean {
  let current: Element | null = element;
  while (current !== null && current !== item) {
    if (current.matches(EXCLUDED_CAPTION_ANCESTOR_SELECTOR)) return true;
    if (current.tagName.toUpperCase() === "SECTION" && isEngagementSection(current)) return true;
    current = current.parentElement;
  }
  return false;
}

function keepOutermost(elements: readonly Element[]): readonly Element[] {
  return elements.filter((el) => !elements.some((other) => other !== el && other.contains(el)));
}

function hasPostMedia(item: Element): boolean {
  return Array.from(item.querySelectorAll("video, img")).some(
    (node) => node.closest("header, footer, form") === null,
  );
}

interface ResolvedInstagramStructure {
  readonly kind: "Resolved";
  readonly captionNode: Element | null;
  readonly headerAuthorHrefs: ReadonlySet<string>;
}

function resolveCaptionCandidate(
  item: Element,
): { readonly kind: "Ok"; readonly node: Element | null } | DegradedExtraction {
  const headings = Array.from(item.querySelectorAll("h1")).filter(
    (el) => el.closest("header") === null,
  );
  if (headings.length > 1) return { kind: "Degraded", reason: "ambiguousStructure" };
  if (headings.length === 1) return { kind: "Ok", node: headings[0] ?? null };

  const structural = keepOutermost(
    Array.from(item.querySelectorAll('[dir="auto"]')).filter(
      (el) => !isInsideExcludedContainer(el, item),
    ),
  );
  if (structural.length > 1) return { kind: "Degraded", reason: "ambiguousStructure" };
  return { kind: "Ok", node: structural[0] ?? null };
}

export function inspectInstagramStructure(
  item: Element,
): ResolvedInstagramStructure | DegradedExtraction {
  if (!isValidInstagramArticle(item)) return { kind: "Degraded", reason: "unsupportedMarkup" };
  if (item.querySelector("article") !== null) {
    return { kind: "Degraded", reason: "ambiguousStructure" };
  }

  const caption = resolveCaptionCandidate(item);
  if (caption.kind === "Degraded") return caption;
  if (caption.node === null && !hasPostMedia(item)) {
    return { kind: "Degraded", reason: "unsupportedMarkup" };
  }
  return {
    kind: "Resolved",
    captionNode: caption.node,
    headerAuthorHrefs: collectHeaderAuthorHrefs(item),
  };
}

function isAuthorProfileLink(element: Element, headerAuthorHrefs: ReadonlySet<string>): boolean {
  return (
    element.tagName.toUpperCase() === "A" &&
    headerAuthorHrefs.has(normalizeHrefPath(element.getAttribute("href") ?? ""))
  );
}

export function extractInstagramText(
  item: Element,
  bounds: ExtractionBounds,
): TextExtractionResult {
  const structure = inspectInstagramStructure(item);
  if (structure.kind === "Degraded") return structure;
  if (structure.captionNode === null) return { kind: "EmptyText" };

  const accumulator = new BoundedTextAccumulator(bounds);
  collectElementText(
    structure.captionNode,
    accumulator,
    (el) =>
      el.matches(EXCLUDED_TEXT_DESCENDANT_SELECTOR) ||
      isAuthorProfileLink(el, structure.headerAuthorHrefs),
  );

  const bounded = accumulator.finish();
  return bounded.charCount === 0 ? { kind: "EmptyText" } : { kind: "Extracted", ...bounded };
}

export function instagramPresentationAnchors(item: Element): PresentationAnchorsResult {
  if (!isValidInstagramArticle(item)) return { kind: "Degraded", reason: "unsupportedMarkup" };
  return { kind: "Anchors", anchors: { dimTarget: item, controlAnchor: item } };
}
