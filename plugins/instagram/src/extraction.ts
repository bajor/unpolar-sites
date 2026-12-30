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

const PERMALINK_PATH_RE = /^\/(?:([a-z0-9._-]+)\/)?(p|reel)\/([a-z0-9_-]+)(?:\/comments)?$/;
const COMMENT_ROUTE_RE = /^\/(?:([a-z0-9._-]+)\/)?(?:p|reel)\/[a-z0-9_-]+\/c\/(\d+)(?:\/|$)/i;
const POST_SHORTCODE_RE = /^\/(?:([a-z0-9._-]+)\/)?(?:p|reel)\/([a-z0-9_-]+)(?:\/|$)/i;
const ELLIPSIS_ONLY_RE = /^[\s.\u2026\u00A0]*$/;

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

const COMMENT_EXCLUDED_ANCESTOR_SELECTOR = [
  "header",
  "footer",
  "form",
  "nav",
  "button",
  "a",
  "h2",
  "h3",
  "time",
  '[role="button"]',
  '[role="toolbar"]',
  '[role="status"]',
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

function isPermalinkPathname(pathname: string): boolean {
  const match = PERMALINK_PATH_RE.exec(normalizePathname(pathname));
  const leading = match?.[1];
  return match !== null && (leading === undefined || !RESERVED_IDLE_PREFIXES.has(leading));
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
  if (isPermalinkPathname(pathname)) {
    return { kind: "Supported", view: "permalink" };
  }
  return { kind: "Idle" };
}

export function parseInstagramUrl(href: string): URL | null {
  const trimmed = href.trim();
  if (trimmed.length === 0) return null;
  let parsed: URL;
  try {
    parsed = new URL(trimmed, "https://www.instagram.com");
  } catch {
    return null;
  }
  if (
    parsed.protocol !== "https:" ||
    !INSTAGRAM_SUPPORTED_HOSTS.has(parsed.hostname.toLowerCase())
  ) {
    return null;
  }
  return parsed;
}

export function extractCommentIdFromHref(href: string): string | null {
  const parsed = parseInstagramUrl(href);
  if (parsed === null) return null;
  const match = COMMENT_ROUTE_RE.exec(parsed.pathname);
  const leading = match?.[1]?.toLowerCase();
  if (match?.[2] === undefined || (leading !== undefined && RESERVED_IDLE_PREFIXES.has(leading))) {
    return null;
  }
  return match[2];
}

function extractPostShortcodeFromHref(href: string): string | null {
  const parsed = parseInstagramUrl(href);
  if (parsed === null || extractCommentIdFromHref(href) !== null) return null;
  const match = POST_SHORTCODE_RE.exec(parsed.pathname);
  const leading = match?.[1]?.toLowerCase();
  if (match?.[2] === undefined || (leading !== undefined && RESERVED_IDLE_PREFIXES.has(leading))) {
    return null;
  }
  return match[2];
}

function findNonCommentTimes(root: Element): readonly Element[] {
  const results: Element[] = [];
  for (const timeEl of root.querySelectorAll("time")) {
    const link = timeEl.closest("a[href]");
    if (link === null || extractCommentIdFromHref(link.getAttribute("href") ?? "") === null) {
      results.push(timeEl);
    }
  }
  return results;
}

export function isLivePermalinkContainer(item: Element): boolean {
  if (item.matches("article") || item.querySelector("article") !== null) return false;
  return (
    findEngagementSection(item) !== null &&
    hasPostMedia(item) &&
    (findNonCommentTimes(item).length > 0 || item.querySelector("h1") !== null)
  );
}

export function readDocumentPathname(document: Document): string {
  if (document.URL.length === 0) return "";
  try {
    return new URL(document.URL).pathname;
  } catch {
    return "";
  }
}

function containerHasShortcode(container: Element, targetShortcode: string): boolean {
  for (const link of container.querySelectorAll("a[href]")) {
    const code = extractPostShortcodeFromHref(link.getAttribute("href") ?? "");
    if (code === targetShortcode) return true;
  }
  return false;
}

function containerHasForeignShortcode(container: Element, targetShortcode: string): boolean {
  for (const link of container.querySelectorAll("a[href]")) {
    const code = extractPostShortcodeFromHref(link.getAttribute("href") ?? "");
    if (code !== null && code !== targetShortcode) return true;
  }
  return false;
}

function selectFocalCandidate(candidates: readonly Element[], document: Document): Element | null {
  const pathname = readDocumentPathname(document);
  const focalShortcode = isPermalinkPathname(pathname)
    ? (POST_SHORTCODE_RE.exec(pathname)?.[2] ?? null)
    : null;
  if (focalShortcode !== null) {
    const exact = candidates.find((child) => containerHasShortcode(child, focalShortcode));
    if (exact !== undefined) return exact;
    const nonForeign = candidates.find(
      (child) => !containerHasForeignShortcode(child, focalShortcode),
    );
    return nonForeign ?? null;
  }
  return candidates[0] ?? null;
}

export function findLivePermalinkContainer(main: ParentNode, document: Document): Element | null {
  if (!isPermalinkPathname(readDocumentPathname(document)) || !("children" in main)) return null;
  const candidates = Array.from(main.children).filter(
    (child) => !isHiddenElement(child) && isLivePermalinkContainer(child),
  );
  return selectFocalCandidate(candidates, document);
}

function findLivePostInDialog(dialog: Element, document: Document): Element | null {
  const candidates = keepOutermost(
    Array.from(dialog.querySelectorAll("div")).filter(
      (el) => !isHiddenElement(el) && isLivePermalinkContainer(el),
    ),
  );
  return candidates.length === 0 ? null : selectFocalCandidate(candidates, document);
}

export function isFocalLivePermalinkContainer(item: Element, document: Document): boolean {
  const activeDialog = findActivePostDialog(document);
  if (activeDialog !== null && findLivePostInDialog(activeDialog, document) === item) {
    return true;
  }
  const main = document.querySelector('main, [role="main"]');
  return main !== null && findLivePermalinkContainer(main, document) === item;
}

export function extractInstagramCommentId(item: Element): string | null {
  let found: string | null = null;
  for (const link of item.querySelectorAll('a[href*="/c/"]')) {
    const id = extractCommentIdFromHref(link.getAttribute("href") ?? "");
    if (id === null) continue;
    if (found !== null && found !== id) return null;
    found = id;
  }
  return found;
}

export function isInstagramCommentContainer(item: Element): boolean {
  if (item.matches("article") || item.querySelector("article") !== null) return false;
  if (findEngagementSection(item) !== null) return false;
  return extractInstagramCommentId(item) !== null;
}

function resolveCommentContainerFromLink(link: Element, boundary: ParentNode): Element | null {
  const li = link.closest("li");
  if (
    li !== null &&
    boundary.contains(li) &&
    li.closest("header") === null &&
    isInstagramCommentContainer(li)
  ) {
    return li;
  }
  let bestWithBody: Element | null = null;
  let highestValid: Element | null = null;
  let current = link.parentElement;
  for (let depth = 0; depth < 7 && current !== null && current !== boundary; depth += 1) {
    if (current.matches("article, main, section") || !isInstagramCommentContainer(current)) break;
    highestValid = current;
    if (resolveCommentBodyCandidates(current, collectCommentAuthorHrefs(current)).length > 0) {
      bestWithBody = current;
    }
    current = current.parentElement;
  }
  return bestWithBody ?? highestValid;
}

function discoverInstagramComments(scope: ParentNode): readonly Element[] {
  const seenIds = new Set<string>();
  const containers: Element[] = [];
  for (const link of scope.querySelectorAll('a[href*="/c/"]')) {
    if (isHiddenElement(link)) continue;
    const id = extractCommentIdFromHref(link.getAttribute("href") ?? "");
    if (id === null || seenIds.has(id)) continue;
    const container = resolveCommentContainerFromLink(link, scope);
    if (container !== null && !isHiddenElement(container)) {
      seenIds.add(id);
      if (!containers.includes(container)) containers.push(container);
    }
  }
  return keepOutermost(containers);
}

function hasHiddenStyle(element: Element): boolean {
  const style = (element.getAttribute("style") ?? "").toLowerCase();
  return /display\s*:\s*none|visibility\s*:\s*hidden/.test(style);
}

function isHiddenElement(element: Element): boolean {
  let current: Element | null = element;
  while (current !== null) {
    if (
      current.hasAttribute("hidden") ||
      current.getAttribute("aria-hidden") === "true" ||
      hasHiddenStyle(current)
    ) {
      return true;
    }
    current = current.parentElement;
  }
  return false;
}

function findActivePostDialog(document: Document): Element | null {
  const dialogs = Array.from(document.querySelectorAll('[role="dialog"]'));
  for (let i = dialogs.length - 1; i >= 0; i -= 1) {
    const dialog = dialogs[i];
    if (dialog === undefined || isHiddenElement(dialog)) continue;
    if (
      dialog.querySelector('article, a[href*="/c/"]') !== null ||
      findLivePostInDialog(dialog, document) !== null
    ) {
      return dialog;
    }
  }
  return null;
}

export function discoverInstagramItems(
  root: ParentNode,
  document: Document,
): DiscoveredItemsResult {
  if (root === document) {
    const activeDialog = findActivePostDialog(document);
    if (activeDialog !== null) {
      const dialogArticles = Array.from(activeDialog.querySelectorAll("article")).filter(
        (el) => !isHiddenElement(el) && el.parentElement?.closest("article") == null,
      );
      const liveDialogPost =
        dialogArticles.length === 0 ? findLivePostInDialog(activeDialog, document) : null;
      const dialogPosts = liveDialogPost !== null ? [liveDialogPost] : dialogArticles;
      const dialogComments = discoverInstagramComments(activeDialog);
      const items = [...dialogPosts, ...dialogComments];
      if (items.length > 0) return { kind: "Items", items };
    }
  }

  let searchRoot: ParentNode = root;
  if (root === document) {
    const main = document.querySelector('main, [role="main"]');
    if (main === null) return { kind: "Degraded", reason: "missingFeedRoot" };
    searchRoot = main;
  }

  const articles = Array.from(searchRoot.querySelectorAll("article")).filter(
    (el) =>
      !isHiddenElement(el) &&
      el.closest("aside, nav") === null &&
      el.parentElement?.closest("article") == null,
  );
  const posts: Element[] = [];
  if (root === document) {
    const permalinkContainer = findLivePermalinkContainer(searchRoot, document);
    if (permalinkContainer !== null) posts.push(permalinkContainer);
  }
  posts.push(...articles);
  const comments = discoverInstagramComments(searchRoot);
  const items = [...posts, ...comments];
  return items.length === 0
    ? { kind: "Degraded", reason: "missingItemContainers" }
    : { kind: "Items", items };
}

export function isValidInstagramArticle(item: Element): boolean {
  return (
    item.matches("article") || isLivePermalinkContainer(item) || isInstagramCommentContainer(item)
  );
}

function normalizeHrefPath(href: string): string {
  const trimmed = href.trim();
  try {
    return normalizePathname(new URL(trimmed, "https://www.instagram.com").pathname);
  } catch {
    return normalizePathname(trimmed);
  }
}

function findEngagementSection(item: Element): Element | null {
  for (const section of item.querySelectorAll("section")) {
    if (isEngagementSection(section)) return section;
  }
  return null;
}

export function findInstagramHeaderBlock(item: Element): Element | null {
  const explicitHeader = item.querySelector("header");
  if (explicitHeader !== null) return explicitHeader;
  const footerBlock = findInstagramFooterBlock(item);
  const cardBody = footerBlock?.parentElement;
  if (cardBody === null || cardBody === undefined || cardBody === item) return null;
  const firstChild = cardBody.firstElementChild;
  return firstChild !== null && firstChild !== footerBlock ? firstChild : null;
}

function findInstagramFooterBlock(item: Element): Element | null {
  if (!item.matches("article") || item.querySelector("header") !== null) return null;
  const section = findEngagementSection(item);
  const parent = section?.parentElement ?? null;
  return parent !== null && parent !== item ? parent : null;
}

function isProfileHrefPath(path: string): boolean {
  if (path.length <= 1 || path.startsWith("/#")) return false;
  const firstSeg = path.slice(1).split("/")[0] ?? "";
  return (
    firstSeg.length > 0 &&
    !RESERVED_IDLE_PREFIXES.has(firstSeg) &&
    firstSeg !== "p" &&
    firstSeg !== "reel"
  );
}

function isInsideEngagementSection(element: Element, stopAt: Element): boolean {
  let current = element.parentElement;
  while (current !== null && current !== stopAt) {
    if (current.tagName.toUpperCase() === "SECTION" && isEngagementSection(current)) return true;
    current = current.parentElement;
  }
  return false;
}

function collectHeaderAuthorHrefs(item: Element): ReadonlySet<string> {
  const hrefs = new Set<string>();
  const header = findInstagramHeaderBlock(item);
  if (header !== null) {
    for (const link of header.querySelectorAll("a[href]")) {
      const path = normalizeHrefPath(link.getAttribute("href") ?? "");
      if (isProfileHrefPath(path)) hrefs.add(path);
    }
    return hrefs;
  }
  if (isLivePermalinkContainer(item)) {
    for (const link of item.querySelectorAll("a[href]")) {
      if (isInsideEngagementSection(link, item)) continue;
      const path = normalizeHrefPath(link.getAttribute("href") ?? "");
      if (isProfileHrefPath(path)) {
        hrefs.add(path);
        break;
      }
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

function isInsideExcludedContainer(element: Element, stopAt: Element): boolean {
  let current: Element | null = element;
  while (current !== null && current !== stopAt) {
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
  const headerBlock = findInstagramHeaderBlock(item);
  return Array.from(item.querySelectorAll("video, img")).some(
    (node) =>
      node.closest("header, footer, form") === null &&
      (headerBlock === null || !headerBlock.contains(node)),
  );
}

interface ResolvedInstagramStructure {
  readonly kind: "Resolved";
  readonly captionNode: Element | null;
  readonly headerAuthorHrefs: ReadonlySet<string>;
}

function resolveCaptionFromTime(timeEl: Element, item: Element): Element | null {
  const anchor = timeEl.closest("a") ?? timeEl;
  let current = anchor.parentElement;
  for (let depth = 0; depth < 6 && current !== null && current !== item; depth += 1) {
    if (isInsideExcludedContainer(current, item)) break;
    if (current.querySelector('a[href*="/c/"], section') !== null) break;
    const scopeEl = current;
    const candidates = keepOutermost(
      Array.from(scopeEl.querySelectorAll('[dir="auto"]')).filter(
        (el) => !isInsideExcludedContainer(el, item),
      ),
    );
    if (candidates.length === 1) return candidates[0] ?? null;
    current = scopeEl.parentElement;
  }
  return null;
}

function resolveLivePermalinkCaption(item: Element): Element | null {
  for (const timeEl of findNonCommentTimes(item)) {
    const resolved = resolveCaptionFromTime(timeEl, item);
    if (resolved !== null) return resolved;
  }
  return null;
}

function resolveCaptionCandidate(
  item: Element,
): { readonly kind: "Ok"; readonly node: Element | null } | DegradedExtraction {
  const headings = Array.from(item.querySelectorAll("h1")).filter(
    (el) => el.closest("header") === null,
  );
  if (headings.length > 1) return { kind: "Degraded", reason: "ambiguousStructure" };
  if (headings.length === 1) return { kind: "Ok", node: headings[0] ?? null };

  if (isLivePermalinkContainer(item)) {
    return { kind: "Ok", node: resolveLivePermalinkCaption(item) };
  }

  const footerBlock = findInstagramFooterBlock(item);
  const scope = footerBlock ?? item;
  const commentRows = discoverInstagramComments(scope);
  const structural = keepOutermost(
    Array.from(scope.querySelectorAll('[dir="auto"]')).filter(
      (el) => !isInsideExcludedContainer(el, scope) && !commentRows.some((row) => row.contains(el)),
    ),
  );
  if (structural.length > 1) return { kind: "Degraded", reason: "ambiguousStructure" };
  return { kind: "Ok", node: structural[0] ?? null };
}

function collectCommentAuthorHrefs(item: Element): ReadonlySet<string> {
  const hrefs = new Set<string>();
  const headingLinks = item.querySelectorAll("h3 a[href], h2 a[href]");
  const candidates = headingLinks.length > 0 ? headingLinks : item.querySelectorAll("a[href]");
  for (const link of candidates) {
    const path = normalizeHrefPath(link.getAttribute("href") ?? "");
    if (isProfileHrefPath(path)) {
      hrefs.add(path);
      if (headingLinks.length === 0) break;
    }
  }
  return hrefs;
}

function isInsideCommentExcluded(element: Element, stopAt: Element): boolean {
  let current: Element | null = element;
  while (current !== null && current !== stopAt) {
    if (current.matches(COMMENT_EXCLUDED_ANCESTOR_SELECTOR)) return true;
    current = current.parentElement;
  }
  return false;
}

function isCommentMetadataOnlySpan(element: Element, authorHrefs: ReadonlySet<string>): boolean {
  if (element.querySelector("time") !== null) return true;
  const probe = new BoundedTextAccumulator({ maxChars: 16, maxUtf8Bytes: 64 });
  collectElementText(
    element,
    probe,
    (el) => el.matches(EXCLUDED_TEXT_DESCENDANT_SELECTOR) || isAuthorProfileLink(el, authorHrefs),
  );
  return probe.finish().charCount === 0;
}

function resolveCommentBodyCandidates(
  item: Element,
  authorHrefs: ReadonlySet<string>,
): readonly Element[] {
  const matched = Array.from(item.querySelectorAll('[dir="auto"]')).filter(
    (el) => !isInsideCommentExcluded(el, item) && !isCommentMetadataOnlySpan(el, authorHrefs),
  );
  return keepOutermost(matched);
}

export function inspectInstagramStructure(
  item: Element,
): ResolvedInstagramStructure | DegradedExtraction {
  if (!isValidInstagramArticle(item)) return { kind: "Degraded", reason: "unsupportedMarkup" };
  if (item.matches("article") && item.querySelector("article") !== null) {
    return { kind: "Degraded", reason: "ambiguousStructure" };
  }

  if (isInstagramCommentContainer(item)) {
    const authorHrefs = collectCommentAuthorHrefs(item);
    const candidates = resolveCommentBodyCandidates(item, authorHrefs);
    if (candidates.length > 1) return { kind: "Degraded", reason: "ambiguousStructure" };
    return {
      kind: "Resolved",
      captionNode: candidates[0] ?? null,
      headerAuthorHrefs: authorHrefs,
    };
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

function isElementNode(node: Node): node is Element {
  return node.nodeType === 1 && "matches" in node;
}

function isEllipsisMoreWrapper(element: Element): boolean {
  if (element.tagName.toUpperCase() !== "SPAN") return false;
  if (element.querySelector('button, [role="button"]') === null) return false;
  for (const child of Array.from(element.childNodes)) {
    if (child.nodeType === 3 && !ELLIPSIS_ONLY_RE.test(child.nodeValue ?? "")) return false;
    if (isElementNode(child)) {
      if (
        !child.matches('button, [role="button"]') &&
        child.querySelector('button, [role="button"]') === null
      ) {
        return false;
      }
    }
  }
  return true;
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
      isAuthorProfileLink(el, structure.headerAuthorHrefs) ||
      isEllipsisMoreWrapper(el),
  );

  const bounded = accumulator.finish();
  return bounded.charCount === 0 ? { kind: "EmptyText" } : { kind: "Extracted", ...bounded };
}

export function instagramPresentationAnchors(item: Element): PresentationAnchorsResult {
  if (!isValidInstagramArticle(item)) return { kind: "Degraded", reason: "unsupportedMarkup" };
  return { kind: "Anchors", anchors: { dimTarget: item, controlAnchor: item } };
}
