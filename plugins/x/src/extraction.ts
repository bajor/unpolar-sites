import type {
  DegradedExtraction,
  DiscoveredItemsResult,
  ExtractionBounds,
  PageMatchResult,
  PresentationAnchorsResult,
  TextExtractionResult,
} from "@unpolar/sites-contract";
import { BoundedTextAccumulator, collectElementText } from "./bounds-walker.js";
import { X_SUPPORTED_HOSTS } from "./manifest.js";

const QUOTE_SEPARATOR = "\n---\n";
const SECTION_SEPARATOR = "\n";

const IDLE_EXACT_PATHS = new Set([
  "/login",
  "/logout",
  "/signup",
  "/messages",
  "/settings",
  "/explore",
  "/notifications",
  "/tos",
  "/privacy",
  "/rules",
  "/help",
]);

const IDLE_PREFIXES: readonly string[] = [
  "/i/flow/",
  "/messages/",
  "/settings/",
  "/explore/",
  "/notifications/",
  "/compose/",
  "/account/",
  "/oauth/",
];

const STATUS_PATH_RE = /^\/(?:i\/web|[^/]+)\/status\/\d+(?:\/.*)?$/;
const SIDEBAR_EXCLUDED_SELECTOR = '[data-testid="sidebarColumn"], aside, [role="complementary"]';
const EMBEDDED_QUOTE_SELECTOR = '[data-slot="embedded-tweet-frame"], [data-testid="quoteTweet"]';
const XDS_POST_MARKER_SELECTOR = "[data-post-avatar], [data-engagement-action]";
const XDS_EXCLUDED_TEXT_ANCESTOR_SELECTOR =
  'button, [role="button"], a, [role="group"], nav, header, footer, [data-post-avatar]';

const MEDIA_SELECTORS = [
  '[data-testid="tweetPhoto"]',
  '[data-testid="videoPlayer"]',
  '[data-testid="videoComponent"]',
  '[data-testid="card.wrapper"]',
  "video",
].join(", ");

const CARD_DETAIL_SELECTORS = [
  '[data-testid="card.layoutLarge.detail"]',
  '[data-testid="card.layoutSmall.detail"]',
].join(", ");

const POLL_OPTION_SELECTORS = [
  '[data-testid="cardPoll"] [role="radio"]',
  '[data-testid="cardPoll"] [data-testid="pollOption"]',
].join(", ");

const EXCLUDED_TEXT_DESCENDANT_SELECTOR = [
  '[data-testid="tweet-text-show-more-link"]',
  '[data-testid="socialContext"]',
  '[data-testid="User-Name"]',
  '[data-testid="Tweet-User-Avatar"]',
  '[data-testid="pollMeta"]',
  '[role="button"]',
  '[role="group"]',
  '[role="status"]',
  "button",
  "time",
  "script",
  "style",
  "svg",
  '[aria-hidden="true"]',
].join(", ");

const LOGGED_OUT_WALL_SELECTOR = [
  '[data-testid="LoginForm_Login_Button"]',
  'form[action*="/i/flow/login"]',
  '[data-testid="loginButton"]',
  '[data-testid="signupButton"]',
  'input[autocomplete="username"]',
  'a[href*="/i/flow/login"]',
  'a[href*="/i/flow/signup"]',
].join(", ");

function normalizePathname(pathname: string): string {
  const lower = pathname.toLowerCase();
  return lower.length > 1 && lower.endsWith("/") ? lower.slice(0, -1) : lower;
}

function isLegacyXTweetContainer(element: Element): boolean {
  return element.matches('article[data-testid="tweet"]');
}

function isXdsPostArticle(element: Element): boolean {
  return (
    element.matches("article") &&
    element.closest(EMBEDDED_QUOTE_SELECTOR) === null &&
    element.querySelector(XDS_POST_MARKER_SELECTOR) !== null
  );
}

function keepOutermost(elements: readonly Element[]): readonly Element[] {
  return elements.filter((el) => !elements.some((other) => other !== el && other.contains(el)));
}

function isLoggedOutWall(document: Document): boolean {
  if (Array.from(document.querySelectorAll("article")).some((el) => isValidXTweetContainer(el))) {
    return false;
  }
  return document.querySelector(LOGGED_OUT_WALL_SELECTOR) !== null;
}

export function matchesXPage(url: URL, document: Document): PageMatchResult {
  if (url.protocol !== "https:" || !X_SUPPORTED_HOSTS.has(url.hostname.toLowerCase())) {
    return { kind: "Unsupported" };
  }
  const pathname = normalizePathname(url.pathname);
  if (
    IDLE_EXACT_PATHS.has(pathname) ||
    IDLE_PREFIXES.some((p) => pathname.startsWith(p)) ||
    isLoggedOutWall(document)
  ) {
    return { kind: "Idle" };
  }
  if (pathname === "/" || pathname === "/home") return { kind: "Supported", view: "home" };
  if (STATUS_PATH_RE.test(pathname)) return { kind: "Supported", view: "status" };
  if (pathname === "/search") return { kind: "Supported", view: "search" };
  return { kind: "Supported", view: "timeline" };
}

export function isNestedInside(element: Element, ancestor: Element | null): boolean {
  return ancestor !== null && (element === ancestor || ancestor.contains(element));
}

function hasOuterTweetAncestor(element: Element, stopAt: Element | null): boolean {
  let parent = element.parentElement;
  while (parent !== null && parent !== stopAt) {
    if (isValidXTweetContainer(parent)) return true;
    parent = parent.parentElement;
  }
  return false;
}

export function discoverXItems(root: ParentNode, document: Document): DiscoveredItemsResult {
  let searchRoot: ParentNode = root;
  if (root === document) {
    const primary =
      document.querySelector('[data-testid="primaryColumn"]') ?? document.querySelector("main");
    if (primary === null) return { kind: "Degraded", reason: "missingFeedRoot" };
    searchRoot = primary;
  }

  const items = Array.from(searchRoot.querySelectorAll("article")).filter(
    (el) =>
      isValidXTweetContainer(el) &&
      el.closest(SIDEBAR_EXCLUDED_SELECTOR) === null &&
      !hasOuterTweetAncestor(el, null),
  );
  return items.length === 0
    ? { kind: "Degraded", reason: "missingItemContainers" }
    : { kind: "Items", items };
}

export function isValidXTweetContainer(item: Element): boolean {
  return isLegacyXTweetContainer(item) || isXdsPostArticle(item);
}

function findXQuoteContainers(item: Element): readonly Element[] {
  if (!isLegacyXTweetContainer(item)) {
    return keepOutermost(Array.from(item.querySelectorAll('[data-slot="embedded-tweet-frame"]')));
  }
  const explicit = Array.from(item.querySelectorAll('[data-testid="quoteTweet"]'));
  const roleLinks = Array.from(item.querySelectorAll('div[role="link"]')).filter(
    (el) =>
      !explicit.some((q) => isNestedInside(el, q)) &&
      el.querySelector('[data-testid="tweetText"], [data-testid="tweetPhoto"], video') !== null,
  );
  return keepOutermost([...explicit, ...roleLinks]);
}

function queryOuterNodes(
  item: Element,
  selector: string,
  quoteContainer: Element | null,
): readonly Element[] {
  return Array.from(item.querySelectorAll(selector)).filter(
    (el) => !isNestedInside(el, quoteContainer) && !hasOuterTweetAncestor(el, item),
  );
}

function isInsideXdsExcludedAncestor(element: Element, stopAt: Element): boolean {
  let current: Element | null = element;
  while (current !== null && current !== stopAt) {
    if (current.matches(XDS_EXCLUDED_TEXT_ANCESTOR_SELECTOR)) return true;
    current = current.parentElement;
  }
  return false;
}

function queryXdsTextNodes(scope: Element, excludeAncestor: Element | null): readonly Element[] {
  const matched = Array.from(scope.querySelectorAll('[dir="auto"][lang]')).filter(
    (el) =>
      !isNestedInside(el, excludeAncestor) &&
      !hasOuterTweetAncestor(el, scope) &&
      !isInsideXdsExcludedAncestor(el, scope),
  );
  return keepOutermost(matched);
}

function queryXdsQuoteTextNodes(quoteContainer: Element): readonly Element[] {
  const innerArticle = quoteContainer.querySelector("article");
  const scope = innerArticle ?? quoteContainer;
  if (isLegacyXTweetContainer(scope)) {
    return Array.from(scope.querySelectorAll('[data-testid="tweetText"]'));
  }
  return queryXdsTextNodes(scope, null);
}

function hasXdsMedia(item: Element, quoteContainer: Element | null): boolean {
  if (queryOuterNodes(item, 'video, [data-engagement-action="media"]', quoteContainer).length > 0) {
    return true;
  }
  return queryOuterNodes(item, "img", quoteContainer).some(
    (img) => img.closest('[data-post-avatar], [role="group"]') === null,
  );
}

interface ResolvedXStructure {
  readonly kind: "Resolved";
  readonly outerText: Element | null;
  readonly quoteContainer: Element | null;
  readonly quoteText: Element | null;
  readonly cardDetails: readonly Element[];
  readonly pollOptions: readonly Element[];
}

function resolveQuoteContainer(
  item: Element,
): { readonly kind: "Ok"; readonly container: Element | null } | DegradedExtraction {
  const quoteContainers = findXQuoteContainers(item);
  if (quoteContainers.length > 1) return { kind: "Degraded", reason: "ambiguousStructure" };
  const container = quoteContainers[0] ?? null;
  const nestedSelector = isLegacyXTweetContainer(item) ? 'article[data-testid="tweet"]' : "article";
  const hasUnexpectedNested = Array.from(item.querySelectorAll(nestedSelector)).some(
    (nested) => !isNestedInside(nested, container),
  );
  return hasUnexpectedNested
    ? { kind: "Degraded", reason: "ambiguousStructure" }
    : { kind: "Ok", container };
}

function inspectXdsStructure(
  item: Element,
  quoteContainer: Element | null,
): ResolvedXStructure | DegradedExtraction {
  const outerTexts = queryXdsTextNodes(item, quoteContainer);
  const quoteTexts = quoteContainer === null ? [] : queryXdsQuoteTextNodes(quoteContainer);
  if (outerTexts.length > 1 || quoteTexts.length > 1) {
    return { kind: "Degraded", reason: "ambiguousStructure" };
  }
  const pollOptions = queryOuterNodes(item, '[role="radio"]', quoteContainer);
  const outerText = outerTexts[0] ?? null;
  const quoteText = quoteTexts[0] ?? null;
  if (
    outerText === null &&
    quoteContainer === null &&
    pollOptions.length === 0 &&
    !hasXdsMedia(item, quoteContainer)
  ) {
    return { kind: "Degraded", reason: "unsupportedMarkup" };
  }
  return {
    kind: "Resolved",
    outerText,
    quoteContainer,
    quoteText,
    cardDetails: [],
    pollOptions,
  };
}

export function inspectXStructure(item: Element): ResolvedXStructure | DegradedExtraction {
  if (!isValidXTweetContainer(item)) return { kind: "Degraded", reason: "unsupportedMarkup" };
  const quote = resolveQuoteContainer(item);
  if (quote.kind === "Degraded") return quote;
  if (!isLegacyXTweetContainer(item)) {
    return inspectXdsStructure(item, quote.container);
  }

  const outerTexts = queryOuterNodes(item, '[data-testid="tweetText"]', quote.container);
  const quoteTexts =
    quote.container === null
      ? []
      : Array.from(quote.container.querySelectorAll('[data-testid="tweetText"]'));
  if (outerTexts.length > 1 || quoteTexts.length > 1) {
    return { kind: "Degraded", reason: "ambiguousStructure" };
  }

  const cardDetails = queryOuterNodes(item, CARD_DETAIL_SELECTORS, quote.container);
  const pollOptions = queryOuterNodes(item, POLL_OPTION_SELECTORS, quote.container);
  const outerText = outerTexts[0] ?? null;
  const quoteText = quoteTexts[0] ?? null;
  if (
    outerText === null &&
    quote.container === null &&
    cardDetails.length === 0 &&
    pollOptions.length === 0 &&
    item.querySelector(MEDIA_SELECTORS) === null
  ) {
    return { kind: "Degraded", reason: "unsupportedMarkup" };
  }
  return {
    kind: "Resolved",
    outerText,
    quoteContainer: quote.container,
    quoteText,
    cardDetails,
    pollOptions,
  };
}

function appendSection(
  element: Element,
  accumulator: BoundedTextAccumulator,
  separator: string,
): void {
  accumulator.beginSegment(separator);
  collectElementText(element, accumulator, (el) => el.matches(EXCLUDED_TEXT_DESCENDANT_SELECTOR));
}

export function extractXText(item: Element, bounds: ExtractionBounds): TextExtractionResult {
  const structure = inspectXStructure(item);
  if (structure.kind === "Degraded") return structure;

  const accumulator = new BoundedTextAccumulator(bounds);
  if (structure.outerText !== null)
    appendSection(structure.outerText, accumulator, SECTION_SEPARATOR);
  for (const detail of structure.cardDetails) appendSection(detail, accumulator, SECTION_SEPARATOR);
  for (const option of structure.pollOptions) appendSection(option, accumulator, SECTION_SEPARATOR);
  if (structure.quoteText !== null)
    appendSection(structure.quoteText, accumulator, QUOTE_SEPARATOR);

  const bounded = accumulator.finish();
  return bounded.charCount === 0 ? { kind: "EmptyText" } : { kind: "Extracted", ...bounded };
}

export function xPresentationAnchors(item: Element): PresentationAnchorsResult {
  if (!isValidXTweetContainer(item)) return { kind: "Degraded", reason: "unsupportedMarkup" };
  return { kind: "Anchors", anchors: { dimTarget: item, controlAnchor: item } };
}
