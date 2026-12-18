import type { BoundedText, ExtractionBounds } from "./bounds.js";
import type { PluginManifest } from "./manifest.js";
import type { ContractVersion } from "./version.js";

export type DegradedExtractionReason =
  "missingFeedRoot" | "missingItemContainers" | "ambiguousStructure" | "unsupportedMarkup";

export type PageMatchResult =
  | { readonly kind: "Supported"; readonly view: string }
  | { readonly kind: "Idle" }
  | { readonly kind: "Unsupported" };

export interface DegradedExtraction {
  readonly kind: "Degraded";
  readonly reason: DegradedExtractionReason;
}

export type DiscoveredItemsResult =
  { readonly kind: "Items"; readonly items: readonly Element[] } | DegradedExtraction;

export interface ExtractedText extends BoundedText {
  readonly kind: "Extracted";
}

export interface EmptyText {
  readonly kind: "EmptyText";
}

export type TextExtractionResult = ExtractedText | EmptyText | DegradedExtraction;

export interface ItemIdentity {
  readonly itemId: string;
  readonly contentRevision: string;
  readonly ephemeral: boolean;
}

export type ItemIdentityResult =
  { readonly kind: "Identity"; readonly identity: ItemIdentity } | DegradedExtraction;

export interface ItemSnapshot {
  readonly itemId: string;
  readonly contentRevision: string;
  readonly ephemeral: boolean;
  readonly extraction: TextExtractionResult;
}

export type ItemSnapshotResult =
  { readonly kind: "Snapshot"; readonly snapshot: ItemSnapshot } | DegradedExtraction;

export interface PresentationAnchors {
  readonly dimTarget: Element;
  readonly controlAnchor: Element;
}

export type PresentationAnchorsResult =
  { readonly kind: "Anchors"; readonly anchors: PresentationAnchors } | DegradedExtraction;

export interface SitePlugin {
  readonly contractVersion: ContractVersion;
  readonly manifest: PluginManifest;
  matchesPage(url: URL, document: Document): PageMatchResult;
  discoverItems(root: ParentNode, document: Document): DiscoveredItemsResult;
  extractText(item: Element, bounds: ExtractionBounds): TextExtractionResult;
  identifyItem(item: Element, document: Document): ItemIdentityResult;
  snapshotItem(item: Element, document: Document, bounds: ExtractionBounds): ItemSnapshotResult;
  presentationAnchors(item: Element): PresentationAnchorsResult;
}
