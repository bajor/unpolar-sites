import {
  CONTRACT_VERSION,
  EXTRACTION_BOUNDS,
  type DegradedExtraction,
  type DiscoveredItemsResult,
  type ExtractionBounds,
  type ItemIdentityResult,
  type ItemSnapshotResult,
  type LiteralHttpsMatchPattern,
  type PageMatchResult,
  type PluginManifest,
  type PresentationAnchorsResult,
  type SiteId,
  type SitePlugin,
  type TextExtractionResult,
} from "@unpolar/sites-contract";
import {
  validateSiteDocument,
  type PublicSuffixResolver,
  type SiteDocument,
  type SiteDocumentItemRule,
  type SiteDocumentMatchPattern,
  type SiteDocumentValidationError,
} from "@unpolar/sites-contract/site-document";
import {
  BoundedSelectorTextAccumulator,
  captureSubtreeSnapshot,
  filterTopLevelElements,
  isSubtreeSnapshotCurrent,
  walkElementTextBounded,
  type SubtreeSnapshot,
} from "./bounded-walker.js";

export type SiteDocumentEngineResult =
  | { readonly ok: true; readonly document: SiteDocument; readonly plugin: SitePlugin }
  | { readonly ok: false; readonly error: SiteDocumentValidationError };

interface DiscoveredEntry {
  readonly groups: readonly (readonly Element[])[];
  readonly subtree: SubtreeSnapshot | null;
}

interface TrackedItemState {
  readonly itemId: string;
  readonly stableKey: string | null;
  revision: number;
  lastText: string;
  readonly ephemeral: boolean;
}

interface EngineSession {
  readonly sessionId: number;
  readonly items: WeakMap<Element, TrackedItemState>;
  ephemeralSeq: number;
}

export function matchSiteDocumentUrl(
  url: URL,
  matches: readonly SiteDocumentMatchPattern[],
): boolean {
  if (url.protocol !== "https:") return false;
  if (url.port !== "" || url.username !== "" || url.password !== "") return false;
  const host = url.hostname.toLowerCase();
  const pathname = url.pathname;
  for (const pattern of matches) {
    const rest = pattern.slice("https://".length);
    const slashIdx = rest.indexOf("/");
    if (slashIdx === -1) continue;
    const patHost = rest.slice(0, slashIdx);
    const patPath = rest.slice(slashIdx);
    if (host !== patHost) continue;
    if (patPath.endsWith("*")) {
      const prefix = patPath.slice(0, -1);
      if (pathname.startsWith(prefix)) return true;
    } else if (pathname === patPath) {
      return true;
    }
  }
  return false;
}

function safeQuerySelectorAll(root: ParentNode, selector: string): readonly Element[] | null {
  try {
    return Array.from(root.querySelectorAll(selector));
  } catch {
    return null;
  }
}

function collectOwningContainers(
  node: Element,
  containerSet: ReadonlySet<Element>,
): readonly Element[] {
  const owners: Element[] = [];
  let cursor: Element | null = node.parentElement;
  while (cursor !== null) {
    if (containerSet.has(cursor)) {
      owners.push(cursor);
    }
    cursor = cursor.parentElement;
  }
  return owners;
}

function extractFromSelectorGroups(
  groups: readonly (readonly Element[])[],
  bounds: ExtractionBounds,
): TextExtractionResult {
  const accumulator = new BoundedSelectorTextAccumulator(bounds);
  for (const nodes of groups) {
    if (accumulator.hasReachedCap()) break;
    const topLevel = filterTopLevelElements(nodes);
    if (topLevel.length === 0) continue;
    accumulator.beginSegment();
    for (const node of topLevel) {
      accumulator.beginNodeInSegment();
      walkElementTextBounded(node, accumulator);
      if (accumulator.hasReachedCap()) break;
    }
  }
  const bounded = accumulator.finish();
  if (bounded.charCount === 0) {
    return { kind: "Degraded", reason: "missingItemContainers" };
  }
  return { kind: "Extracted", ...bounded };
}

function extractDirectFromElement(
  item: Element,
  rule: SiteDocumentItemRule,
  bounds: ExtractionBounds,
): TextExtractionResult {
  const groups: (readonly Element[])[] = [];
  for (const sel of rule.text) {
    const matched = safeQuerySelectorAll(item, sel);
    if (matched === null) {
      return { kind: "Degraded", reason: "unsupportedMarkup" };
    }
    groups.push(matched);
  }
  return extractFromSelectorGroups(groups, bounds);
}

function readStableKey(item: Element): string | null {
  const idAttr = item.getAttribute("id")?.trim();
  if (idAttr !== undefined && idAttr.length > 0) return `id:${idAttr}`;
  const dataId = item.getAttribute("data-item-id")?.trim() ?? item.getAttribute("data-id")?.trim();
  if (dataId !== undefined && dataId.length > 0) return `data:${dataId}`;
  return null;
}

class SiteDocumentPluginImpl implements SitePlugin {
  public readonly contractVersion = CONTRACT_VERSION;
  public readonly manifest: PluginManifest;
  private readonly doc: SiteDocument;
  private readonly siteId: SiteId;
  private readonly discoveredGroups = new WeakMap<Element, DiscoveredEntry>();
  private readonly itemRules = new WeakMap<Element, SiteDocumentItemRule>();
  private readonly sessions = new WeakMap<Document, EngineSession>();
  private nextSessionId = 1;

  public constructor(doc: SiteDocument, siteId: SiteId) {
    this.doc = doc;
    this.siteId = siteId;
    const manifestMatches = doc.matches.map((p) => p as unknown as LiteralHttpsMatchPattern);
    this.manifest = Object.freeze({
      schema: 1 as const,
      siteId,
      name: doc.name,
      matches: Object.freeze(manifestMatches),
      reads: Object.freeze(["declared item text"]),
    });
  }

  public matchesPage(url: URL): PageMatchResult {
    if (matchSiteDocumentUrl(url, this.doc.matches)) {
      return { kind: "Supported", view: "imported" };
    }
    return { kind: "Unsupported" };
  }

  public discoverItems(root: ParentNode): DiscoveredItemsResult {
    const discovered: Element[] = [];
    const seenOverall = new Set<Element>();

    for (const rule of this.doc.items) {
      const containers = safeQuerySelectorAll(root, rule.container);
      if (containers === null) {
        return { kind: "Degraded", reason: "unsupportedMarkup" };
      }
      if (containers.length === 0) {
        return { kind: "Degraded", reason: "missingItemContainers" };
      }

      const containerSet = new Set<Element>(containers);
      const buckets = new Map<Element, Element[][]>();
      for (const container of containers) {
        buckets.set(
          container,
          Array.from({ length: rule.text.length }, () => []),
        );
      }

      for (let selIdx = 0; selIdx < rule.text.length; selIdx += 1) {
        const textSel = rule.text[selIdx];
        if (textSel === undefined) continue;
        const matchedNodes = safeQuerySelectorAll(root, `${rule.container} ${textSel}`);
        if (matchedNodes === null) {
          return { kind: "Degraded", reason: "unsupportedMarkup" };
        }
        for (const node of matchedNodes) {
          for (const owner of collectOwningContainers(node, containerSet)) {
            const slot = buckets.get(owner)?.[selIdx];
            if (slot !== undefined) {
              slot.push(node);
            }
          }
        }
      }

      for (const container of containers) {
        const ownerGroups = buckets.get(container) ?? [];
        const check = extractFromSelectorGroups(ownerGroups, EXTRACTION_BOUNDS);
        if (check.kind === "Degraded") {
          return check;
        }
        this.discoveredGroups.set(container, {
          groups: ownerGroups,
          subtree: captureSubtreeSnapshot(container),
        });
        this.itemRules.set(container, rule);
        if (!seenOverall.has(container)) {
          seenOverall.add(container);
          discovered.push(container);
        }
      }
    }

    return { kind: "Items", items: discovered };
  }

  public extractText(item: Element, bounds: ExtractionBounds): TextExtractionResult {
    const cached = this.discoveredGroups.get(item);
    if (
      cached !== undefined &&
      cached.subtree !== null &&
      isSubtreeSnapshotCurrent(item, cached.subtree)
    ) {
      return extractFromSelectorGroups(cached.groups, bounds);
    }
    const rule = this.itemRules.get(item) ?? this.doc.items[0];
    if (rule === undefined) {
      return { kind: "Degraded", reason: "missingItemContainers" };
    }
    return extractDirectFromElement(item, rule, bounds);
  }

  public identifyItem(item: Element, document: Document): ItemIdentityResult {
    const tracked = this.resolveTracked(item, document);
    if (tracked.kind === "Degraded") return tracked;
    return {
      kind: "Identity",
      identity: {
        itemId: tracked.state.itemId,
        contentRevision: `r${String(tracked.state.revision)}`,
        ephemeral: tracked.state.ephemeral,
      },
    };
  }

  public snapshotItem(
    item: Element,
    document: Document,
    bounds: ExtractionBounds,
  ): ItemSnapshotResult {
    const tracked = this.resolveTracked(item, document);
    if (tracked.kind === "Degraded") return tracked;
    const extraction =
      bounds.maxChars === EXTRACTION_BOUNDS.maxChars &&
      bounds.maxUtf8Bytes === EXTRACTION_BOUNDS.maxUtf8Bytes
        ? tracked.extraction
        : this.extractText(item, bounds);
    if (extraction.kind === "Degraded") return extraction;
    return {
      kind: "Snapshot",
      snapshot: {
        itemId: tracked.state.itemId,
        contentRevision: `r${String(tracked.state.revision)}`,
        ephemeral: tracked.state.ephemeral,
        extraction,
      },
    };
  }

  public presentationAnchors(item: Element): PresentationAnchorsResult {
    return {
      kind: "Anchors",
      anchors: {
        dimTarget: item,
        controlAnchor: item,
      },
    };
  }

  private getSession(document: Document): EngineSession {
    const existing = this.sessions.get(document);
    if (existing !== undefined) return existing;
    const created: EngineSession = {
      sessionId: this.nextSessionId,
      items: new WeakMap(),
      ephemeralSeq: 0,
    };
    this.nextSessionId += 1;
    this.sessions.set(document, created);
    return created;
  }

  private resolveTracked(
    item: Element,
    document: Document,
  ):
    | {
        readonly kind: "Tracked";
        readonly state: TrackedItemState;
        readonly extraction: TextExtractionResult;
      }
    | DegradedExtraction {
    const extraction = this.extractText(item, EXTRACTION_BOUNDS);
    if (extraction.kind === "Degraded") return extraction;
    const textPayload = extraction.kind === "Extracted" ? extraction.text : "";
    const session = this.getSession(document);
    const stableKey = readStableKey(item);
    const existing = session.items.get(item);
    if (existing !== undefined && existing.stableKey === stableKey) {
      if (existing.lastText !== textPayload) {
        existing.revision += 1;
        existing.lastText = textPayload;
      }
      return { kind: "Tracked", state: existing, extraction };
    }
    session.ephemeralSeq += 1;
    const itemId =
      stableKey !== null
        ? `${this.siteId}:s${String(session.sessionId)}:${stableKey}`
        : `${this.siteId}:s${String(session.sessionId)}:ephemeral:${String(session.ephemeralSeq)}`;
    const state: TrackedItemState = {
      itemId,
      stableKey,
      revision: 1,
      lastText: textPayload,
      ephemeral: stableKey === null,
    };
    session.items.set(item, state);
    return { kind: "Tracked", state, extraction };
  }
}

export function createSiteDocumentEngine(
  input: string | Uint8Array,
  siteId: SiteId,
  psl: PublicSuffixResolver,
): SiteDocumentEngineResult {
  const validated = validateSiteDocument(input, psl);
  if (!validated.ok) return validated;
  const impl = new SiteDocumentPluginImpl(validated.document, siteId);
  const plugin: SitePlugin = {
    contractVersion: impl.contractVersion,
    manifest: impl.manifest,
    matchesPage: (url) => impl.matchesPage(url),
    discoverItems: (root) => impl.discoverItems(root),
    extractText: (item, bounds) => impl.extractText(item, bounds),
    identifyItem: (item, document) => impl.identifyItem(item, document),
    snapshotItem: (item, document, bounds) => impl.snapshotItem(item, document, bounds),
    presentationAnchors: (item) => impl.presentationAnchors(item),
  };
  return {
    ok: true,
    document: validated.document,
    plugin: Object.freeze(plugin),
  };
}
