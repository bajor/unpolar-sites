import {
  EXTRACTION_BOUNDS,
  type ExtractionBounds,
  type ItemIdentityResult,
  type ItemSnapshotResult,
  type TextExtractionResult,
} from "@unpolar/sites-contract";
import { extractXText, inspectXStructure } from "./extraction.js";

const STATUS_HREF_RE = /\/status\/(\d+)/;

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
  readonly elements: WeakMap<Element, TrackedElementState>;
  readonly occurrences: Map<string, number>;
  ephemeralSeq: number;
}

function isNestedInside(element: Element, ancestor: Element | null): boolean {
  return ancestor !== null && (element === ancestor || ancestor.contains(element));
}

function extractOuterStatusId(item: Element, quoteContainer: Element | null): string | null {
  const links = Array.from(item.querySelectorAll('a[href*="/status/"]')).filter(
    (link) => !isNestedInside(link, quoteContainer),
  );
  const timeLink = links.find((link) => link.querySelector("time") !== null);
  const candidates = timeLink !== undefined ? [timeLink, ...links] : links;
  for (const link of candidates) {
    const href = link.getAttribute("href") ?? "";
    const match = STATUS_HREF_RE.exec(href);
    if (match?.[1] !== undefined) {
      return match[1];
    }
  }
  return null;
}

function computeStructuralSignature(item: Element, quoteContainer: Element | null): string {
  const parts: string[] = [];
  const adId = item.getAttribute("data-ad-id") ?? item.getAttribute("id") ?? "";
  if (adId.length > 0) {
    parts.push(`id:${adId}`);
  }
  const userLink = item.querySelector('[data-testid="User-Name"] a[href]');
  if (userLink !== null && !isNestedInside(userLink, quoteContainer)) {
    parts.push(`u:${userLink.getAttribute("href") ?? ""}`);
  }
  const mediaNodes = item.querySelectorAll("img[src], video[src], video[poster]");
  for (const media of mediaNodes) {
    if (isNestedInside(media, quoteContainer)) {
      continue;
    }
    if (media.closest('[data-testid="Tweet-User-Avatar"]') !== null) {
      continue;
    }
    const src = media.getAttribute("src") ?? media.getAttribute("poster") ?? "";
    if (src.length > 0) {
      parts.push(`m:${src}`);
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

export class XIdentityTracker {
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
      : extractXText(item, bounds);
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
      elements: new WeakMap(),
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
    const structure = inspectXStructure(item);
    if (structure.kind === "Degraded") {
      return structure;
    }
    const canonicalExtraction = extractXText(item, EXTRACTION_BOUNDS);
    if (canonicalExtraction.kind === "Degraded") {
      return canonicalExtraction;
    }

    const session = this.getSession(document);
    const statusId = extractOuterStatusId(item, structure.quoteContainer);
    const ephemeral = statusId === null;
    const bindingKey =
      statusId !== null
        ? `status:${statusId}`
        : `ephemeral:${computeStructuralSignature(item, structure.quoteContainer)}`;
    const textPayload = extractionTextPayload(canonicalExtraction);

    const existing = session.elements.get(item);
    if (existing !== undefined && existing.bindingKey === bindingKey) {
      if (existing.lastKind !== canonicalExtraction.kind || existing.lastText !== textPayload) {
        existing.revision += 1;
        existing.lastKind = canonicalExtraction.kind;
        existing.lastText = textPayload;
      }
      return { kind: "Tracked", state: existing, canonicalExtraction };
    }

    const itemId = this.allocateItemId(session, statusId);
    const created: TrackedElementState = {
      itemId,
      ephemeral,
      bindingKey,
      revision: 1,
      lastKind: canonicalExtraction.kind,
      lastText: textPayload,
    };
    session.elements.set(item, created);
    return { kind: "Tracked", state: created, canonicalExtraction };
  }

  private allocateItemId(session: SessionState, statusId: string | null): string {
    if (statusId !== null) {
      const nextOccurrence = (session.occurrences.get(statusId) ?? 0) + 1;
      session.occurrences.set(statusId, nextOccurrence);
      return `x:s${String(session.sessionId)}:status:${statusId}:${String(nextOccurrence)}`;
    }
    session.ephemeralSeq += 1;
    return `x:s${String(session.sessionId)}:ephemeral:${String(session.ephemeralSeq)}`;
  }
}
