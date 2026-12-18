export interface ExtractionBounds {
  readonly maxChars: number;
  readonly maxUtf8Bytes: number;
}

export interface BoundedText {
  readonly text: string;
  readonly charCount: number;
  readonly utf8ByteCount: number;
  readonly truncated: boolean;
}

export const EXTRACTION_BOUNDS: ExtractionBounds = Object.freeze({
  maxChars: 1200,
  maxUtf8Bytes: 2400,
});

function utf8ByteLengthOfCodePoint(codePoint: number): number {
  if (codePoint <= 0x7f) return 1;
  if (codePoint <= 0x7ff) return 2;
  if (codePoint <= 0xffff) return 3;
  return 4;
}

function assertValidBounds(bounds: ExtractionBounds): void {
  if (!Number.isInteger(bounds.maxChars) || bounds.maxChars < 1) {
    throw new RangeError("ExtractionBounds.maxChars must be a positive integer");
  }
  if (!Number.isInteger(bounds.maxUtf8Bytes) || bounds.maxUtf8Bytes < 1) {
    throw new RangeError("ExtractionBounds.maxUtf8Bytes must be a positive integer");
  }
}

export function boundExtractedText(
  raw: string,
  bounds: ExtractionBounds = EXTRACTION_BOUNDS,
): BoundedText {
  assertValidBounds(bounds);
  const chunks: string[] = [];
  let charCount = 0;
  let utf8ByteCount = 0;
  let truncated = false;

  for (const symbol of raw) {
    const codePoint = symbol.codePointAt(0);
    if (codePoint === undefined) {
      continue;
    }
    const nextBytes = utf8ByteCount + utf8ByteLengthOfCodePoint(codePoint);
    if (charCount + 1 > bounds.maxChars || nextBytes > bounds.maxUtf8Bytes) {
      truncated = true;
      break;
    }
    chunks.push(symbol);
    charCount += 1;
    utf8ByteCount = nextBytes;
  }

  return {
    text: chunks.join(""),
    charCount,
    utf8ByteCount,
    truncated,
  };
}
