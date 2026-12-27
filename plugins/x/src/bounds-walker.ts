import {
  boundExtractedText,
  type BoundedText,
  type ExtractionBounds,
} from "@unpolar/sites-contract";

const TEXT_NODE = 3;
const ELEMENT_NODE = 1;
const ZERO_WIDTH_CODE_POINTS = new Set([
  0x00ad, // soft hyphen
  0x200b, // zero-width space
  0x200c, // zero-width non-joiner
  0x200d, // zero-width joiner
  0x2060, // word joiner
  0xfeff, // zero-width no-break space / BOM
]);

function utf8ByteLength(codePoint: number): number {
  if (codePoint <= 0x7f) return 1;
  if (codePoint <= 0x7ff) return 2;
  if (codePoint <= 0xffff) return 3;
  return 4;
}

function isUnicodeWhitespace(symbol: string): boolean {
  return /\s/.test(symbol);
}

function measureString(value: string): { readonly chars: number; readonly bytes: number } {
  let chars = 0;
  let bytes = 0;
  for (const symbol of value) {
    const cp = symbol.codePointAt(0);
    if (cp === undefined) continue;
    chars += 1;
    bytes += utf8ByteLength(cp);
  }
  return { chars, bytes };
}

export class BoundedTextAccumulator {
  private readonly bounds: ExtractionBounds;
  private readonly chunks: string[] = [];
  private charCount = 0;
  private utf8ByteCount = 0;
  private truncated = false;
  private pendingSeparator = "";
  private segmentHasContent = false;

  public constructor(bounds: ExtractionBounds) {
    // Reuse contract validation for positive integer bounds.
    boundExtractedText("", bounds);
    this.bounds = bounds;
  }

  public get isFull(): boolean {
    return this.truncated;
  }

  public get hasContent(): boolean {
    return this.charCount > 0;
  }

  public beginSegment(separator: string): void {
    this.segmentHasContent = false;
    if (this.charCount > 0) {
      this.pendingSeparator = separator;
    }
  }

  public appendText(raw: string): void {
    let sawContentInNode = false;
    let sawNewlineAfterContent = false;
    let sawWhitespaceAfterContent = false;

    for (const symbol of raw) {
      if (this.truncated) {
        return;
      }
      const codePoint = symbol.codePointAt(0);
      if (codePoint === undefined || ZERO_WIDTH_CODE_POINTS.has(codePoint)) {
        continue;
      }
      if (isUnicodeWhitespace(symbol)) {
        if (!sawContentInNode) {
          this.recordWhitespace(false);
        } else {
          sawWhitespaceAfterContent = true;
          if (symbol === "\n" || symbol === "\r") {
            sawNewlineAfterContent = true;
          }
        }
        continue;
      }
      if (sawWhitespaceAfterContent) {
        this.recordWhitespace(sawNewlineAfterContent);
        sawWhitespaceAfterContent = false;
        sawNewlineAfterContent = false;
      }
      this.appendVisibleSymbol(symbol, utf8ByteLength(codePoint));
      sawContentInNode = true;
    }

    if (sawWhitespaceAfterContent && !this.truncated) {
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

  private recordWhitespace(isNewline: boolean): void {
    if (!this.segmentHasContent) {
      return;
    }
    if (isNewline) {
      this.pendingSeparator = "\n";
    } else if (this.pendingSeparator === "") {
      this.pendingSeparator = " ";
    }
  }

  private appendVisibleSymbol(symbol: string, symbolBytes: number): void {
    const sep = this.pendingSeparator;
    const sepCost = sep.length > 0 ? measureString(sep) : { chars: 0, bytes: 0 };
    const nextChars = this.charCount + sepCost.chars + 1;
    const nextBytes = this.utf8ByteCount + sepCost.bytes + symbolBytes;
    if (nextChars > this.bounds.maxChars || nextBytes > this.bounds.maxUtf8Bytes) {
      this.truncated = true;
      return;
    }
    if (sep.length > 0) {
      this.chunks.push(sep);
    }
    this.chunks.push(symbol);
    this.charCount = nextChars;
    this.utf8ByteCount = nextBytes;
    this.pendingSeparator = "";
    this.segmentHasContent = true;
  }
}

function isElementNode(node: Node): node is Element {
  return node.nodeType === ELEMENT_NODE && "tagName" in node;
}

export function collectElementText(
  root: Element,
  accumulator: BoundedTextAccumulator,
  shouldSkipElement: (element: Element) => boolean,
): void {
  const stack: Node[] = [];
  for (let i = root.childNodes.length - 1; i >= 0; i -= 1) {
    const child = root.childNodes[i];
    if (child !== undefined) {
      stack.push(child);
    }
  }

  while (stack.length > 0 && !accumulator.isFull) {
    const node = stack.pop();
    if (node === undefined) {
      continue;
    }
    if (node.nodeType === TEXT_NODE) {
      accumulator.appendText(node.nodeValue ?? "");
      continue;
    }
    if (!isElementNode(node)) {
      continue;
    }
    const tag = node.tagName.toUpperCase();
    if (tag === "BR") {
      accumulator.appendLineBreak();
      continue;
    }
    if (tag === "IMG") {
      const alt = node.getAttribute("alt");
      if (alt !== null && alt.length > 0) {
        accumulator.appendText(alt);
      }
      continue;
    }
    if (shouldSkipElement(node)) {
      continue;
    }
    for (let i = node.childNodes.length - 1; i >= 0; i -= 1) {
      const child = node.childNodes[i];
      if (child !== undefined) {
        stack.push(child);
      }
    }
  }
}
