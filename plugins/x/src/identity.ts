import {
  EXTRACTION_BOUNDS,
  type DegradedExtraction,
  type ExtractionBounds,
  type ItemIdentityResult,
  type ItemSnapshotResult,
  type TextExtractionResult,
} from "@unpolar/sites-contract";
import { extractXText, inspectXStructure, isNestedInside } from "./extraction.js";

const STATUS_HREF_RE = /\/status\/(\d+)/;
const EXACT_STATUS_HREF_RE = /\/status\/\d+\/?$/;

interface CanonicalSlot {
  readonly itemId: string;
  readonly canonicalKey: string;
  elementRef: WeakRef<Element> | null;
  revision: number;
  lastText: string;
}

interface EphemeralBinding {
  readonly itemId: string;
  readonly cardId: string;
  mediaUrl: string;
  revision: number;
  lastText: string;
}

type TrackedBinding =
  | { readonly kind: "Canonical"; readonly slot: CanonicalSlot }
  | { readonly kind: "Ephemeral"; readonly state: EphemeralBinding };

interface SessionState {
  readonly sessionId: number;
  readonly bindings: WeakMap<Element, TrackedBinding>;
  readonly canonicalSlots: Map<string, CanonicalSlot[]>;
  ephemeralSeq: number;
}

function extractOuterStatusId(item: Element, quoteContainer: Element | null): string | null {
  const links = Array.from(item.querySelectorAll('a[href*="/status/"]')).filter(
    (link) => !isNestedInside(link, quoteContainer),
  );
  const preferred =
    links.find((link) => link.querySelector("time") !== null) ??
    links.find((link) => EXACT_STATUS_HREF_RE.test(link.getAttribute("href") ?? ""));
  const candidates = preferred !== undefined ? [preferred, ...links] : links;
  for (const link of candidates) {
    const match = STATUS_HREF_RE.exec(link.getAttribute("href") ?? "");
    if (match?.[1] !== undefined) return match[1];
  }
  return null;
}

function isRealMediaUrl(url: string): boolean {
  return url.startsWith("https://") || url.startsWith("http://");
}

function collectMediaToken(media: Element): string {
  const src = media.getAttribute("src") ?? "";
  const poster = media.getAttribute("poster") ?? "";
  if (isRealMediaUrl(src)) return src;
  if (isRealMediaUrl(poster)) return poster;
  return src.startsWith("blob:") ? src : "";
}

function inspectEphemeralCardKey(
  item: Element,
  quoteContainer: Element | null,
): { readonly cardId: string; readonly mediaUrl: string } {
  const idParts: string[] = [];
  const adId = item.getAttribute("data-ad-id") ?? item.getAttribute("id") ?? "";
  if (adId.length > 0) idParts.push(`id:${adId}`);

  const mediaUrls: string[] = [];
  const mediaNodes = item.querySelectorAll("img, video");
  for (const media of mediaNodes) {
    if (isNestedInside(media, quoteContainer)) continue;
    if (
      media.closest(
        '[data-testid="tweetText"], [data-testid="Tweet-User-Avatar"], [data-post-avatar]',
      ) !== null
    ) {
      continue;
    }
    const mediaId = media.getAttribute("data-media-id") ?? "";
    if (mediaId.length > 0) idParts.push(`mid:${mediaId}`);
    const token = collectMediaToken(media);
    if (token.length > 0) mediaUrls.push(token);
  }
  return { cardId: idParts.join("|"), mediaUrl: mediaUrls.join("|") };
}

function isDefaultBounds(bounds: ExtractionBounds): boolean {
  return (
    bounds.maxChars === EXTRACTION_BOUNDS.maxChars &&
    bounds.maxUtf8Bytes === EXTRACTION_BOUNDS.maxUtf8Bytes
  );
}

function updateRevision(target: { revision: number; lastText: string }, textPayload: string): void {
  if (target.lastText !== textPayload) {
    target.revision += 1;
    target.lastText = textPayload;
  }
}

function detachPreviousCanonical(session: SessionState, item: Element): void {
  const prior = session.bindings.get(item);
  if (prior?.kind === "Canonical" && prior.slot.elementRef?.deref() === item) {
    prior.slot.elementRef = null;
  }
}

function isSlotAvailable(slot: CanonicalSlot, session: SessionState): boolean {
  const holder = slot.elementRef?.deref();
  if (holder === undefined || !holder.isConnected) return true;
  const binding = session.bindings.get(holder);
  return binding?.kind !== "Canonical" || binding.slot !== slot;
}

export class XIdentityTracker {
  private readonly sessions = new WeakMap<Document, SessionState>();
  private nextSessionId = 1;

  public identify(item: Element, document: Document): ItemIdentityResult {
    const resolved = this.resolveTracked(item, document);
    if (resolved.kind === "Degraded") return resolved;
    return {
      kind: "Identity",
      identity: {
        itemId: resolved.itemId,
        contentRevision: `r${String(resolved.revision)}`,
        ephemeral: resolved.ephemeral,
      },
    };
  }

  public snapshot(item: Element, document: Document, bounds: ExtractionBounds): ItemSnapshotResult {
    const resolved = this.resolveTracked(item, document);
    if (resolved.kind === "Degraded") return resolved;
    const extraction = isDefaultBounds(bounds)
      ? resolved.canonicalExtraction
      : extractXText(item, bounds);
    return {
      kind: "Snapshot",
      snapshot: {
        itemId: resolved.itemId,
        contentRevision: `r${String(resolved.revision)}`,
        ephemeral: resolved.ephemeral,
        extraction,
      },
    };
  }

  private getSession(document: Document): SessionState {
    const existing = this.sessions.get(document);
    if (existing !== undefined) return existing;
    const created: SessionState = {
      sessionId: this.nextSessionId,
      bindings: new WeakMap(),
      canonicalSlots: new Map(),
      ephemeralSeq: 0,
    };
    this.nextSessionId += 1;
    this.sessions.set(document, created);
    return created;
  }

  private bindCanonical(
    session: SessionState,
    item: Element,
    statusId: string,
    textPayload: string,
  ): CanonicalSlot {
    const existing = session.bindings.get(item);
    if (existing?.kind === "Canonical" && existing.slot.canonicalKey === statusId) {
      updateRevision(existing.slot, textPayload);
      return existing.slot;
    }
    detachPreviousCanonical(session, item);

    const slots = session.canonicalSlots.get(statusId) ?? [];
    const reusable = slots.find((slot) => isSlotAvailable(slot, session));
    if (reusable !== undefined) {
      reusable.elementRef = new WeakRef(item);
      updateRevision(reusable, textPayload);
      session.bindings.set(item, { kind: "Canonical", slot: reusable });
      return reusable;
    }

    const created: CanonicalSlot = {
      itemId: `x:s${String(session.sessionId)}:status:${statusId}:${String(slots.length + 1)}`,
      canonicalKey: statusId,
      elementRef: new WeakRef(item),
      revision: 1,
      lastText: textPayload,
    };
    slots.push(created);
    session.canonicalSlots.set(statusId, slots);
    session.bindings.set(item, { kind: "Canonical", slot: created });
    return created;
  }

  private bindEphemeral(
    session: SessionState,
    item: Element,
    quoteContainer: Element | null,
    textPayload: string,
  ): EphemeralBinding {
    const key = inspectEphemeralCardKey(item, quoteContainer);
    const existing = session.bindings.get(item);
    if (existing?.kind === "Ephemeral") {
      const sameCardId = existing.state.cardId === key.cardId;
      const mediaSwapped =
        key.cardId.length === 0 &&
        existing.state.mediaUrl.length > 0 &&
        key.mediaUrl.length > 0 &&
        existing.state.mediaUrl !== key.mediaUrl;
      if (sameCardId && !mediaSwapped) {
        if (existing.state.mediaUrl.length === 0 && key.mediaUrl.length > 0) {
          existing.state.mediaUrl = key.mediaUrl;
        }
        updateRevision(existing.state, textPayload);
        return existing.state;
      }
    }
    detachPreviousCanonical(session, item);

    session.ephemeralSeq += 1;
    const created: EphemeralBinding = {
      itemId: `x:s${String(session.sessionId)}:ephemeral:${String(session.ephemeralSeq)}`,
      cardId: key.cardId,
      mediaUrl: key.mediaUrl,
      revision: 1,
      lastText: textPayload,
    };
    session.bindings.set(item, { kind: "Ephemeral", state: created });
    return created;
  }

  private resolveTracked(
    item: Element,
    document: Document,
  ):
    | {
        readonly kind: "Tracked";
        readonly itemId: string;
        readonly revision: number;
        readonly ephemeral: boolean;
        readonly canonicalExtraction: TextExtractionResult;
      }
    | DegradedExtraction {
    const structure = inspectXStructure(item);
    if (structure.kind === "Degraded") return structure;
    const canonicalExtraction = extractXText(item, EXTRACTION_BOUNDS);
    if (canonicalExtraction.kind === "Degraded") return canonicalExtraction;

    const session = this.getSession(document);
    const textPayload = canonicalExtraction.kind === "Extracted" ? canonicalExtraction.text : "";
    const statusId = extractOuterStatusId(item, structure.quoteContainer);
    if (statusId !== null) {
      const slot = this.bindCanonical(session, item, statusId, textPayload);
      return {
        kind: "Tracked",
        itemId: slot.itemId,
        revision: slot.revision,
        ephemeral: false,
        canonicalExtraction,
      };
    }
    const state = this.bindEphemeral(session, item, structure.quoteContainer, textPayload);
    return {
      kind: "Tracked",
      itemId: state.itemId,
      revision: state.revision,
      ephemeral: true,
      canonicalExtraction,
    };
  }
}
