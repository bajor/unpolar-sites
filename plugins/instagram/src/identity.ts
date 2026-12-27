import {
  EXTRACTION_BOUNDS,
  type ExtractionBounds,
  type ItemIdentityResult,
  type ItemSnapshotResult,
  type TextExtractionResult,
} from "@unpolar/sites-contract";
import { extractInstagramText, inspectInstagramStructure } from "./extraction.js";

export type EphemeralItemId = string & { readonly __brand: "EphemeralItemId" };

const EPHEMERAL_ID_RE = /^ig:s\d+:ephemeral:\d+$/;
const PERMALINK_HREF_RE = /^\/(?:[^/]+\/)?(p|reel)\/([A-Za-z0-9_-]+)(?:\/|$)/;

function isEphemeralItemId(value: string): value is EphemeralItemId {
  return EPHEMERAL_ID_RE.test(value);
}

function createEphemeralItemId(sessionId: number, sequence: number): EphemeralItemId {
  const candidate = `ig:s${String(sessionId)}:ephemeral:${String(sequence)}`;
  if (!isEphemeralItemId(candidate)) {
    throw new RangeError(`Invalid EphemeralItemId: ${candidate}`);
  }
  return candidate;
}

interface PermalinkRef {
  readonly kind: "p" | "reel";
  readonly shortcode: string;
}

interface TrackedElementState {
  readonly itemId: string;
  readonly ephemeral: boolean;
  readonly bindingKey: string;
  revision: number;
  lastKind: TextExtractionResult["kind"];
  lastText: string;
}

interface SessionState {
  readonly sessionId: number;
  readonly ephemeralIds: WeakMap<Element, EphemeralItemId>;
  readonly tracked: WeakMap<Element, TrackedElementState>;
  readonly occurrences: Map<string, number>;
  ephemeralSeq: number;
}

function parsePermalinkHref(href: string): PermalinkRef | null {
  let pathname = href.trim();
  if (pathname.length === 0) {
    return null;
  }
  try {
    pathname = new URL(pathname, "https://www.instagram.com").pathname;
  } catch {
    return null;
  }
  const match = PERMALINK_HREF_RE.exec(pathname);
  const kind = match?.[1];
  const shortcode = match?.[2];
  if ((kind === "p" || kind === "reel") && shortcode !== undefined) {
    return { kind, shortcode };
  }
  return null;
}

function extractPermalink(item: Element): PermalinkRef | null {
  const links = Array.from(item.querySelectorAll("a[href]")).filter(
    (link) => link.closest("header") === null,
  );
  const timeLink = links.find((link) => link.querySelector("time") !== null);
  const candidates = timeLink !== undefined ? [timeLink, ...links] : links;
  for (const link of candidates) {
    const parsed = parsePermalinkHref(link.getAttribute("href") ?? "");
    if (parsed !== null) {
      return parsed;
    }
  }
  return null;
}

function computeEphemeralCardSignature(item: Element): string {
  const parts: string[] = [];
  const cardId = item.getAttribute("data-ad-id") ?? item.getAttribute("id") ?? "";
  if (cardId.length > 0) {
    parts.push(`id:${cardId}`);
  }
  const headerLinks = item.querySelectorAll("header a[href]");
  for (const link of headerLinks) {
    const href = link.getAttribute("href") ?? "";
    if (href.length > 0) {
      parts.push(`h:${href}`);
    }
  }
  const mediaNodes = item.querySelectorAll("img, video");
  for (const media of mediaNodes) {
    if (media.closest("header, footer, form") !== null) {
      continue;
    }
    const mediaId = media.getAttribute("data-media-id") ?? "";
    const src = media.getAttribute("src") ?? media.getAttribute("poster") ?? "";
    const srcset = media.getAttribute("srcset") ?? "";
    if (mediaId.length > 0 || src.length > 0 || srcset.length > 0) {
      parts.push(`m:${mediaId}:${src}:${srcset}`);
    }
  }
  return parts.join("|");
}

function extractionTextPayload(result: TextExtractionResult): string {
  return result.kind === "Extracted" ? result.text : "";
}

function isDefaultBounds(bounds: ExtractionBounds): boolean {
  return (
    bounds.maxChars === EXTRACTION_BOUNDS.maxChars &&
    bounds.maxUtf8Bytes === EXTRACTION_BOUNDS.maxUtf8Bytes
  );
}

export class InstagramIdentityTracker {
  private readonly sessions = new WeakMap<Document, SessionState>();
  private nextSessionId = 1;

  public identify(item: Element, document: Document): ItemIdentityResult {
    const resolved = this.resolveTracked(item, document);
    if (resolved.kind === "Degraded") {
      return resolved;
    }
    return {
      kind: "Identity",
      identity: {
        itemId: resolved.state.itemId,
        contentRevision: `r${String(resolved.state.revision)}`,
        ephemeral: resolved.state.ephemeral,
      },
    };
  }

  public snapshot(item: Element, document: Document, bounds: ExtractionBounds): ItemSnapshotResult {
    const resolved = this.resolveTracked(item, document);
    if (resolved.kind === "Degraded") {
      return resolved;
    }
    const extraction = isDefaultBounds(bounds)
      ? resolved.canonicalExtraction
      : extractInstagramText(item, bounds);
    return {
      kind: "Snapshot",
      snapshot: {
        itemId: resolved.state.itemId,
        contentRevision: `r${String(resolved.state.revision)}`,
        ephemeral: resolved.state.ephemeral,
        extraction,
      },
    };
  }

  private getSession(document: Document): SessionState {
    const existing = this.sessions.get(document);
    if (existing !== undefined) {
      return existing;
    }
    const created: SessionState = {
      sessionId: this.nextSessionId,
      ephemeralIds: new WeakMap(),
      tracked: new WeakMap(),
      occurrences: new Map(),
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
        readonly state: TrackedElementState;
        readonly canonicalExtraction: TextExtractionResult;
      }
    | {
        readonly kind: "Degraded";
        readonly reason:
          "missingFeedRoot" | "missingItemContainers" | "ambiguousStructure" | "unsupportedMarkup";
      } {
    const structure = inspectInstagramStructure(item);
    if (structure.kind === "Degraded") {
      return structure;
    }
    const canonicalExtraction = extractInstagramText(item, EXTRACTION_BOUNDS);
    if (canonicalExtraction.kind === "Degraded") {
      return canonicalExtraction;
    }

    const session = this.getSession(document);
    const permalink = extractPermalink(item);
    const ephemeral = permalink === null;
    const bindingKey =
      permalink !== null
        ? `permalink:${permalink.kind}:${permalink.shortcode}`
        : `ephemeral:${computeEphemeralCardSignature(item)}`;
    const textPayload = extractionTextPayload(canonicalExtraction);

    const existing = session.tracked.get(item);
    if (existing !== undefined && existing.bindingKey === bindingKey) {
      if (existing.lastKind !== canonicalExtraction.kind || existing.lastText !== textPayload) {
        existing.revision += 1;
        existing.lastKind = canonicalExtraction.kind;
        existing.lastText = textPayload;
      }
      return { kind: "Tracked", state: existing, canonicalExtraction };
    }

    const itemId = this.allocateItemId(session, item, permalink);
    const created: TrackedElementState = {
      itemId,
      ephemeral,
      bindingKey,
      revision: 1,
      lastKind: canonicalExtraction.kind,
      lastText: textPayload,
    };
    session.tracked.set(item, created);
    return { kind: "Tracked", state: created, canonicalExtraction };
  }

  private allocateItemId(
    session: SessionState,
    item: Element,
    permalink: PermalinkRef | null,
  ): string {
    if (permalink !== null) {
      session.ephemeralIds.delete(item);
      const key = `${permalink.kind}:${permalink.shortcode}`;
      const nextOccurrence = (session.occurrences.get(key) ?? 0) + 1;
      session.occurrences.set(key, nextOccurrence);
      return `ig:s${String(session.sessionId)}:${key}:${String(nextOccurrence)}`;
    }
    session.ephemeralSeq += 1;
    const ephemeralId = createEphemeralItemId(session.sessionId, session.ephemeralSeq);
    session.ephemeralIds.set(item, ephemeralId);
    return ephemeralId;
  }
}
