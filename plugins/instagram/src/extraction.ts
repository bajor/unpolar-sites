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
  '[data-testid="media-container"]',
  '[data-testid="carousel-indicator"]',
  '[data-testid="comment-item"]',
  '[data-testid="post-actions"]',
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
  '[data-testid="carousel-indicator"]',
  '[data-testid="author-handle"]',
].join(", ");

function normalizePathname(pathname: string): string {
  const lower = pathname.toLowerCase();
  if (lower.length > 1 && lower.endsWith("/")) {
    return lower.slice(0, -1);
  }
  return lower;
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
  if (url.protocol !== "https:") {
    return { kind: "Unsupported" };
  }
  if (!INSTAGRAM_SUPPORTED_HOSTS.has(url.hostname.toLowerCase())) {
    return { kind: "Unsupported" };
  }
  const pathname = normalizePathname(url.pathname);
  if (pathname === "/") {
    return isLoginWall(document) ? { kind: "Idle" } : { kind: "Supported", view: "home" };
  }
  const permalinkMatch = PERMALINK_PATH_RE.exec(pathname);
  if (permalinkMatch !== null) {
    const leadingSegment = permalinkMatch[1];
    if (leadingSegment === undefined || !RESERVED_IDLE_PREFIXES.has(leadingSegment)) {
      return { kind: "Supported", view: "permalink" };
    }
  }
  return { kind: "Idle" };
}

function hasArticleAncestor(element: Element): boolean {
  return element.parentElement !== null && element.parentElement.closest("article") !== null;
}

export function discoverInstagramItems(
  root: ParentNode,
  document: Document,
): DiscoveredItemsResult {
  let searchRoot: ParentNode = root;
  if (root === document) {
    const main = document.querySelector('main, [role="main"]');
    if (main === null) {
      return { kind: "Degraded", reason: "missingFeedRoot" };
    }
    searchRoot = main;
  }

  const items = Array.from(searchRoot.querySelectorAll("article")).filter(
    (el) => el.closest("aside, nav") === null && !hasArticleAncestor(el),
  );
  if (items.length === 0) {
    return { kind: "Degraded", reason: "missingItemContainers" };
  }
  return { kind: "Items", items };
}

export function isValidInstagramArticle(item: Element): boolean {
  return item.matches("article");
}

function normalizeHrefPath(href: string): string {
  const trimmed = href.trim();
  if (trimmed.length === 0) {
    return "";
  }
  try {
    const parsed = new URL(trimmed, "https://www.instagram.com");
    return normalizePathname(parsed.pathname);
  } catch {
    return normalizePathname(trimmed);
  }
}

export function collectHeaderAuthorHrefs(item: Element): ReadonlySet<string> {
  const hrefs = new Set<string>();
  const header = item.querySelector("header");
  if (header === null) {
    return hrefs;
  }
  for (const link of header.querySelectorAll("a[href]")) {
    const path = normalizeHrefPath(link.getAttribute("href") ?? "");
    if (path.length > 1) {
      hrefs.add(path);
    }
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
    if (current.matches(EXCLUDED_CAPTION_ANCESTOR_SELECTOR)) {
      return true;
    }
    if (current.tagName.toUpperCase() === "SECTION" && isEngagementSection(current)) {
      return true;
    }
    current = current.parentElement;
  }
  return false;
}

function keepOutermost(elements: readonly Element[]): readonly Element[] {
  return elements.filter((el) => !elements.some((other) => other !== el && other.contains(el)));
}

function hasPostMedia(item: Element): boolean {
  const mediaNodes = item.querySelectorAll(
    'video, [data-testid="media-container"], [role="presentation"] img, img',
  );
  for (const node of mediaNodes) {
    if (node.closest("header, footer, form") !== null) {
      continue;
    }
    return true;
  }
  return false;
}

interface ResolvedInstagramStructure {
  readonly kind: "Resolved";
  readonly captionNode: Element | null;
  readonly headerAuthorHrefs: ReadonlySet<string>;
  readonly hasMedia: boolean;
}

export function inspectInstagramStructure(
  item: Element,
): ResolvedInstagramStructure | DegradedExtraction {
  if (!isValidInstagramArticle(item)) {
    return { kind: "Degraded", reason: "unsupportedMarkup" };
  }
  if (item.querySelector("article") !== null) {
    return { kind: "Degraded", reason: "ambiguousStructure" };
  }

  const headerAuthorHrefs = collectHeaderAuthorHrefs(item);
  const mediaPresent = hasPostMedia(item);

  const explicitCaptions = keepOutermost(
    Array.from(item.querySelectorAll('[data-testid="post-caption"]')).filter(
      (el) => el.closest("header") === null,
    ),
  );
  if (explicitCaptions.length > 1) {
    return { kind: "Degraded", reason: "ambiguousStructure" };
  }
  if (explicitCaptions.length === 1) {
    return {
      kind: "Resolved",
      captionNode: explicitCaptions[0] ?? null,
      headerAuthorHrefs,
      hasMedia: mediaPresent,
    };
  }

  const headingCaptions = Array.from(item.querySelectorAll("h1")).filter(
    (el) => el.closest("header") === null,
  );
  if (headingCaptions.length > 1) {
    return { kind: "Degraded", reason: "ambiguousStructure" };
  }
  if (headingCaptions.length === 1) {
    return {
      kind: "Resolved",
      captionNode: headingCaptions[0] ?? null,
      headerAuthorHrefs,
      hasMedia: mediaPresent,
    };
  }

  const structuralCaptions = keepOutermost(
    Array.from(item.querySelectorAll('[dir="auto"]')).filter(
      (el) => !isInsideExcludedContainer(el, item),
    ),
  );
  if (structuralCaptions.length > 1) {
    return { kind: "Degraded", reason: "ambiguousStructure" };
  }
  if (structuralCaptions.length === 1) {
    return {
      kind: "Resolved",
      captionNode: structuralCaptions[0] ?? null,
      headerAuthorHrefs,
      hasMedia: mediaPresent,
    };
  }

  if (!mediaPresent) {
    return { kind: "Degraded", reason: "unsupportedMarkup" };
  }
  return {
    kind: "Resolved",
    captionNode: null,
    headerAuthorHrefs,
    hasMedia: true,
  };
}

function isAuthorProfileLink(element: Element, headerAuthorHrefs: ReadonlySet<string>): boolean {
  if (element.tagName.toUpperCase() !== "A") {
    return false;
  }
  const href = element.getAttribute("href");
  if (href === null) {
    return false;
  }
  const normalized = normalizeHrefPath(href);
  return headerAuthorHrefs.has(normalized);
}

export function extractInstagramText(
  item: Element,
  bounds: ExtractionBounds,
): TextExtractionResult {
  const structure = inspectInstagramStructure(item);
  if (structure.kind === "Degraded") {
    return structure;
  }
  if (structure.captionNode === null) {
    return { kind: "EmptyText" };
  }

  const accumulator = new BoundedTextAccumulator(bounds);
  collectElementText(structure.captionNode, accumulator, (el) => {
    if (el.matches(EXCLUDED_TEXT_DESCENDANT_SELECTOR)) {
      return true;
    }
    return isAuthorProfileLink(el, structure.headerAuthorHrefs);
  });

  const bounded = accumulator.finish();
  if (bounded.charCount === 0) {
    return { kind: "EmptyText" };
  }
  return { kind: "Extracted", ...bounded };
}

export function instagramPresentationAnchors(item: Element): PresentationAnchorsResult {
  if (!isValidInstagramArticle(item)) {
    return { kind: "Degraded", reason: "unsupportedMarkup" };
  }
  return {
    kind: "Anchors",
    anchors: { dimTarget: item, controlAnchor: item },
  };
}
