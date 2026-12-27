import {
  boundExtractedText,
  type BoundedText,
  type ExtractionBounds,
} from "@unpolar/sites-contract";

const TEXT_NODE = 3;
const ELEMENT_NODE = 1;
const INVISIBLE_FORMAT_RE = /[\p{Cf}\u180E]/u;
const WHITESPACE_RE = /\s/;

function utf8ByteLength(codePoint: number): number {
  if (codePoint <= 0x7f) return 1;
  if (codePoint <= 0x7ff) return 2;
  if (codePoint <= 0xffff) return 3;
  return 4;
}

function isElementNode(node: Node): node is Element {
  return node.nodeType === ELEMENT_NODE && "tagName" in node;
}

function isInvisibleFormat(symbol: string): boolean {
  return INVISIBLE_FORMAT_RE.test(symbol);
}

export class BoundedTextAccumulator {
  private readonly bounds: ExtractionBounds;
  private readonly chunks: string[] = [];
  private charCount = 0;
  private utf8ByteCount = 0;
  private truncated = false;
  private pendingChunks: string[] = [];
  private pendingChars = 0;
  private pendingBytes = 0;
  private pendingIsSpace = false;
  private pendingHasNewline = false;
  private pendingIsSegmentBreak = false;
  private segmentHasContent = false;

  public constructor(bounds: ExtractionBounds) {
    boundExtractedText("", bounds);
    this.bounds = bounds;
  }

  public get isFull(): boolean {
    return this.truncated;
  }

  public beginSegment(separator: string): void {
    this.segmentHasContent = false;
    this.clearPending();
    if (this.charCount > 0 && separator.length > 0) {
      this.setPendingLiteral(separator, true);
    }
  }

  public appendText(raw: string): void {
    let sawContentInNode = false;
    let pendingNodeWhitespace = false;
    let pendingNodeNewline = false;

    for (const symbol of raw) {
      if (this.truncated) return;
      const codePoint = symbol.codePointAt(0);
      if (codePoint === undefined) continue;

      if (WHITESPACE_RE.test(symbol)) {
        if (!sawContentInNode) {
          this.recordWhitespace(false);
        } else {
          pendingNodeWhitespace = true;
          if (symbol === "\n" || symbol === "\r") pendingNodeNewline = true;
        }
        continue;
      }
      if (isInvisibleFormat(symbol)) {
        if (!pendingNodeWhitespace && this.segmentHasContent && !this.pendingIsSegmentBreak) {
          this.appendPendingFormat(symbol, utf8ByteLength(codePoint));
        }
        continue;
      }
      if (pendingNodeWhitespace) {
        this.recordWhitespace(pendingNodeNewline);
        pendingNodeWhitespace = false;
        pendingNodeNewline = false;
      }
      this.appendVisibleSymbol(symbol, utf8ByteLength(codePoint));
      sawContentInNode = true;
    }

    if (pendingNodeWhitespace && !this.truncated) {
      this.recordWhitespace(false);
    }
  }

  public appendLineBreak(): void {
    if (!this.truncated) {
      this.recordWhitespace(true);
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
    this.pendingChunks = [];
    this.pendingChars = 0;
    this.pendingBytes = 0;
    this.pendingIsSpace = false;
    this.pendingHasNewline = false;
    this.pendingIsSegmentBreak = false;
  }

  private setPendingLiteral(value: string, isSegmentBreak: boolean): void {
    this.pendingChunks = [value];
    let chars = 0;
    let bytes = 0;
    for (const symbol of value) {
      const cp = symbol.codePointAt(0);
      if (cp === undefined) continue;
      chars += 1;
      bytes += utf8ByteLength(cp);
    }
    this.pendingChars = chars;
    this.pendingBytes = bytes;
    this.pendingIsSpace = !isSegmentBreak;
    this.pendingHasNewline = value === "\n";
    this.pendingIsSegmentBreak = isSegmentBreak;
  }

  private appendPendingFormat(symbol: string, bytes: number): void {
    if (this.pendingIsSpace) return;
    this.pendingChunks.push(symbol);
    this.pendingChars += 1;
    this.pendingBytes += bytes;
  }

  private recordWhitespace(isNewline: boolean): void {
    if (!this.segmentHasContent || this.pendingIsSegmentBreak) return;
    if (isNewline) {
      this.setPendingLiteral("\n", false);
    } else if (!this.pendingHasNewline) {
      this.setPendingLiteral(" ", false);
    }
  }

  private appendVisibleSymbol(symbol: string, symbolBytes: number): void {
    const nextChars = this.charCount + this.pendingChars + 1;
    const nextBytes = this.utf8ByteCount + this.pendingBytes + symbolBytes;
    if (nextChars > this.bounds.maxChars || nextBytes > this.bounds.maxUtf8Bytes) {
      this.truncated = true;
      return;
    }
    if (this.pendingChunks.length > 0) {
      this.chunks.push(...this.pendingChunks);
    }
    this.chunks.push(symbol);
    this.charCount = nextChars;
    this.utf8ByteCount = nextBytes;
    this.clearPending();
    this.segmentHasContent = true;
  }
}

export function collectElementText(
  root: Element,
  accumulator: BoundedTextAccumulator,
  shouldSkipElement: (element: Element) => boolean,
): void {
  const stack: Node[] = Array.from(root.childNodes).reverse();
  while (stack.length > 0 && !accumulator.isFull) {
    const node = stack.pop();
    if (node === undefined) continue;
    if (node.nodeType === TEXT_NODE) {
      accumulator.appendText(node.nodeValue ?? "");
      continue;
    }
    if (!isElementNode(node)) continue;
    const tag = node.tagName.toUpperCase();
    if (tag === "BR") {
      accumulator.appendLineBreak();
      continue;
    }
    if (tag === "IMG") {
      const alt = node.getAttribute("alt");
      if (alt !== null && alt.length > 0) accumulator.appendText(alt);
      continue;
    }
    if (!shouldSkipElement(node)) {
      stack.push(...Array.from(node.childNodes).reverse());
    }
  }
}
