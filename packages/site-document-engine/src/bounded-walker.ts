import {
  boundExtractedText,
  type BoundedText,
  type ExtractionBounds,
} from "@unpolar/sites-contract";

const TEXT_NODE = 3;
const ELEMENT_NODE = 1;
const WHITESPACE_RE = /\s/;
const MAX_TRACKED_SUBTREE_ELEMENTS = 64;

function utf8ByteLength(codePoint: number): number {
  if (codePoint <= 0x7f) return 1;
  if (codePoint <= 0x7ff) return 2;
  if (codePoint <= 0xffff) return 3;
  return 4;
}

function isElementNode(node: Node): node is Element {
  return node.nodeType === ELEMENT_NODE && "tagName" in node;
}

export class BoundedSelectorTextAccumulator {
  private readonly bounds: ExtractionBounds;
  private readonly chunks: string[] = [];
  private charCount = 0;
  private utf8ByteCount = 0;
  private truncated = false;
  private pendingSep = "";
  private pendingSepChars = 0;
  private pendingSepBytes = 0;
  private segmentHasContent = false;

  public constructor(bounds: ExtractionBounds) {
    boundExtractedText("", bounds);
    this.bounds = bounds;
  }

  public hasReachedCap(): boolean {
    return this.truncated;
  }

  public beginSegment(): void {
    this.segmentHasContent = false;
    if (this.charCount > 0) {
      this.pendingSep = "\n";
      this.pendingSepChars = 1;
      this.pendingSepBytes = 1;
    } else {
      this.clearPending();
    }
  }

  public beginNodeInSegment(): void {
    if (this.segmentHasContent && this.pendingSep.length === 0) {
      this.pendingSep = " ";
      this.pendingSepChars = 1;
      this.pendingSepBytes = 1;
    }
  }

  public appendText(raw: string): void {
    for (const symbol of raw) {
      if (this.truncated) return;
      const codePoint = symbol.codePointAt(0);
      if (codePoint === undefined) continue;
      if (WHITESPACE_RE.test(symbol)) {
        if (this.segmentHasContent && this.pendingSep.length === 0) {
          this.pendingSep = " ";
          this.pendingSepChars = 1;
          this.pendingSepBytes = 1;
        }
        continue;
      }
      const symbolBytes = utf8ByteLength(codePoint);
      const nextChars = this.charCount + this.pendingSepChars + 1;
      const nextBytes = this.utf8ByteCount + this.pendingSepBytes + symbolBytes;
      if (nextChars > this.bounds.maxChars || nextBytes > this.bounds.maxUtf8Bytes) {
        this.truncated = true;
        return;
      }
      if (this.pendingSep.length > 0) {
        this.chunks.push(this.pendingSep);
      }
      this.chunks.push(symbol);
      this.charCount = nextChars;
      this.utf8ByteCount = nextBytes;
      this.clearPending();
      this.segmentHasContent = true;
    }
  }

  public finish(): BoundedText {
    return {
      text: this.chunks.join(""),
      charCount: this.charCount,
      utf8ByteCount: this.utf8ByteCount,
      truncated: this.truncated,
    };
  }

  private clearPending(): void {
    this.pendingSep = "";
    this.pendingSepChars = 0;
    this.pendingSepBytes = 0;
  }
}

export function walkElementTextBounded(
  root: Element,
  accumulator: BoundedSelectorTextAccumulator,
): void {
  const stack: Node[] = Array.from(root.childNodes).reverse();
  while (stack.length > 0 && !accumulator.hasReachedCap()) {
    const node = stack.pop();
    if (node === undefined) continue;
    if (node.nodeType === TEXT_NODE) {
      accumulator.appendText(node.nodeValue ?? "");
      continue;
    }
    if (!isElementNode(node)) continue;
    stack.push(...Array.from(node.childNodes).reverse());
  }
}

function serializeAttributes(el: Element): string {
  const attrs = el.attributes;
  if (attrs.length === 0) return "";
  const parts: string[] = [];
  for (let i = 0; i < attrs.length; i += 1) {
    const attr = attrs[i];
    if (attr !== undefined) {
      parts.push(`${attr.name}=${attr.value}`);
    }
  }
  return parts.join("\0");
}

export interface SubtreeSnapshot {
  readonly elements: readonly Element[];
  readonly signatures: readonly string[];
}

export function captureSubtreeSnapshot(root: Element): SubtreeSnapshot | null {
  const elements: Element[] = [];
  const signatures: string[] = [];
  const stack: Element[] = Array.from(root.children).reverse();
  while (stack.length > 0) {
    const el = stack.pop();
    if (el === undefined) continue;
    if (elements.length >= MAX_TRACKED_SUBTREE_ELEMENTS) return null;
    elements.push(el);
    signatures.push(serializeAttributes(el));
    const kids = el.children;
    for (let i = kids.length - 1; i >= 0; i -= 1) {
      const kid = kids[i];
      if (kid !== undefined) stack.push(kid);
    }
  }
  return { elements, signatures };
}

export function isSubtreeSnapshotCurrent(root: Element, snapshot: SubtreeSnapshot): boolean {
  let index = 0;
  const stack: Element[] = Array.from(root.children).reverse();
  while (stack.length > 0) {
    const el = stack.pop();
    if (el === undefined) continue;
    if (index >= snapshot.elements.length || snapshot.elements[index] !== el) {
      return false;
    }
    if (serializeAttributes(el) !== snapshot.signatures[index]) {
      return false;
    }
    index += 1;
    const kids = el.children;
    for (let i = kids.length - 1; i >= 0; i -= 1) {
      const kid = kids[i];
      if (kid !== undefined) stack.push(kid);
    }
  }
  return index === snapshot.elements.length;
}

export function filterTopLevelElements(nodes: readonly Element[]): Element[] {
  if (nodes.length <= 1) return [...nodes];
  const nodeSet = new Set<Element>(nodes);
  const out: Element[] = [];
  for (const node of nodes) {
    let cursor = node.parentElement;
    let nested = false;
    while (cursor !== null) {
      if (nodeSet.has(cursor)) {
        nested = true;
        break;
      }
      cursor = cursor.parentElement;
    }
    if (!nested) {
      out.push(node);
    }
  }
  return out;
}
