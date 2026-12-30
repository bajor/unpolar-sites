import {
  EXTRACTION_BOUNDS,
  type DegradedExtraction,
  type ExtractionBounds,
  type ItemIdentityResult,
  type ItemSnapshotResult,
  type TextExtractionResult,
} from "@unpolar/sites-contract";
import {
  extractCommentIdFromHref,
  extractInstagramCommentId,
  extractInstagramText,
  findInstagramHeaderBlock,
  inspectInstagramStructure,
  isFocalLivePermalinkContainer,
  isInstagramCommentContainer,
  readDocumentPathname,
} from "./extraction.js";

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
  readonly kind: "p" | "reel" | "c";
  readonly shortcode: string;
}

interface CanonicalSlot {
  readonly itemId: string;
  readonly canonicalKey: string;
  elementRef: WeakRef<Element> | null;
  revision: number;
  lastText: string;
}

interface EphemeralMeta {
  readonly cardId: string;
  mediaUrl: string;
  revision: number;
  lastText: string;
}

type TrackedBinding =
  | { readonly kind: "Canonical"; readonly slot: CanonicalSlot }
  | { readonly kind: "Ephemeral"; readonly meta: EphemeralMeta };

interface SessionState {
  readonly sessionId: number;
  readonly ephemeralIds: WeakMap<Element, EphemeralItemId>;
  readonly bindings: WeakMap<Element, TrackedBinding>;
  readonly canonicalSlots: Map<string, CanonicalSlot[]>;
  ephemeralSeq: number;
}

function parsePermalinkHref(href: string): PermalinkRef | null {
  let pathname: string;
  try {
    pathname = new URL(href.trim(), "https://www.instagram.com").pathname;
  } catch {
    return null;
  }
  const match = PERMALINK_HREF_RE.exec(pathname);
  const kind = match?.[1];
  const shortcode = match?.[2];
  return (kind === "p" || kind === "reel") && shortcode !== undefined ? { kind, shortcode } : null;
}

function extractPermalink(item: Element, document: Document): PermalinkRef | null {
  if (isInstagramCommentContainer(item)) {
    const commentId = extractInstagramCommentId(item);
    return commentId !== null ? { kind: "c", shortcode: commentId } : null;
  }
  const links = Array.from(item.querySelectorAll("a[href]")).filter(
    (link) =>
      link.closest("header") === null &&
      extractCommentIdFromHref(link.getAttribute("href") ?? "") === null,
  );
  const timeLink = links.find((link) => link.querySelector("time") !== null);
  const candidates = timeLink !== undefined ? [timeLink, ...links] : links;
  for (const link of candidates) {
    const parsed = parsePermalinkHref(link.getAttribute("href") ?? "");
    if (parsed !== null) return parsed;
  }
  if (!isFocalLivePermalinkContainer(item, document)) return null;
  const docPath = readDocumentPathname(document);
  return docPath.length > 0 ? parsePermalinkHref(docPath) : null;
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

function inspectEphemeralCardKey(item: Element): {
  readonly cardId: string;
  readonly mediaUrl: string;
} {
  const idParts: string[] = [];
  const adId = item.getAttribute("data-ad-id") ?? item.getAttribute("id") ?? "";
  if (adId.length > 0) idParts.push(`id:${adId}`);

  const headerBlock = findInstagramHeaderBlock(item);
  const mediaUrls: string[] = [];
  for (const media of item.querySelectorAll("img, video")) {
    if (media.closest("header, footer, form") !== null) continue;
    if (headerBlock !== null && headerBlock.contains(media)) continue;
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

export class InstagramIdentityTracker {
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
      : extractInstagramText(item, bounds);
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
      ephemeralIds: new WeakMap(),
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
    permalink: PermalinkRef,
    textPayload: string,
  ): CanonicalSlot {
    const key = `${permalink.kind}:${permalink.shortcode}`;
    const existing = session.bindings.get(item);
    if (existing?.kind === "Canonical" && existing.slot.canonicalKey === key) {
      updateRevision(existing.slot, textPayload);
      return existing.slot;
    }
    detachPreviousCanonical(session, item);
    session.ephemeralIds.delete(item);

    const slots = session.canonicalSlots.get(key) ?? [];
    const reusable = slots.find((slot) => isSlotAvailable(slot, session));
    if (reusable !== undefined) {
      reusable.elementRef = new WeakRef(item);
      updateRevision(reusable, textPayload);
      session.bindings.set(item, { kind: "Canonical", slot: reusable });
      return reusable;
    }

    const created: CanonicalSlot = {
      itemId: `ig:s${String(session.sessionId)}:${key}:${String(slots.length + 1)}`,
      canonicalKey: key,
      elementRef: new WeakRef(item),
      revision: 1,
      lastText: textPayload,
    };
    slots.push(created);
    session.canonicalSlots.set(key, slots);
    session.bindings.set(item, { kind: "Canonical", slot: created });
    return created;
  }

  private bindEphemeral(
    session: SessionState,
    item: Element,
    textPayload: string,
  ): { readonly itemId: EphemeralItemId; readonly revision: number } {
    const key = inspectEphemeralCardKey(item);
    const existing = session.bindings.get(item);
    const existingId = session.ephemeralIds.get(item);
    if (existing?.kind === "Ephemeral" && existingId !== undefined) {
      const sameCardId = existing.meta.cardId === key.cardId;
      const mediaSwapped =
        key.cardId.length === 0 &&
        existing.meta.mediaUrl.length > 0 &&
        key.mediaUrl.length > 0 &&
        existing.meta.mediaUrl !== key.mediaUrl;
      if (sameCardId && !mediaSwapped) {
        if (existing.meta.mediaUrl.length === 0 && key.mediaUrl.length > 0) {
          existing.meta.mediaUrl = key.mediaUrl;
        }
        updateRevision(existing.meta, textPayload);
        return { itemId: existingId, revision: existing.meta.revision };
      }
    }
    detachPreviousCanonical(session, item);

    session.ephemeralSeq += 1;
    const itemId = createEphemeralItemId(session.sessionId, session.ephemeralSeq);
    session.ephemeralIds.set(item, itemId);
    session.bindings.set(item, {
      kind: "Ephemeral",
      meta: { cardId: key.cardId, mediaUrl: key.mediaUrl, revision: 1, lastText: textPayload },
    });
    return { itemId, revision: 1 };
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
    const structure = inspectInstagramStructure(item);
    if (structure.kind === "Degraded") return structure;
    const canonicalExtraction = extractInstagramText(item, EXTRACTION_BOUNDS);
    if (canonicalExtraction.kind === "Degraded") return canonicalExtraction;

    const session = this.getSession(document);
    const textPayload = canonicalExtraction.kind === "Extracted" ? canonicalExtraction.text : "";
    const permalink = extractPermalink(item, document);
    if (permalink !== null) {
      const slot = this.bindCanonical(session, item, permalink, textPayload);
      return {
        kind: "Tracked",
        itemId: slot.itemId,
        revision: slot.revision,
        ephemeral: false,
        canonicalExtraction,
      };
    }
    const state = this.bindEphemeral(session, item, textPayload);
    return {
      kind: "Tracked",
      itemId: state.itemId,
      revision: state.revision,
      ephemeral: true,
      canonicalExtraction,
    };
  }
}
