/** Pure ES2022 RFC 3629 UTF-8 byte-length calculation and strict byte decoding (PURE-01). */

export type Utf8DecodeResult =
  { readonly ok: true; readonly text: string } | { readonly ok: false };

export function codePointCount(text: string): number {
  let count = 0;
  for (let i = 0; i < text.length; i += 1) {
    const unit = text.charCodeAt(i);
    if (unit >= 0xd800 && unit <= 0xdbff && i + 1 < text.length) {
      const next = text.charCodeAt(i + 1);
      if (next >= 0xdc00 && next <= 0xdfff) {
        i += 1;
      }
    }
    count += 1;
  }
  return count;
}

export function utf8ByteLength(text: string): number {
  let bytes = 0;
  for (let i = 0; i < text.length; i += 1) {
    const unit = text.charCodeAt(i);
    if (unit <= 0x7f) {
      bytes += 1;
    } else if (unit <= 0x7ff) {
      bytes += 2;
    } else if (unit >= 0xd800 && unit <= 0xdbff) {
      const next = i + 1 < text.length ? text.charCodeAt(i + 1) : 0;
      if (next >= 0xdc00 && next <= 0xdfff) {
        bytes += 4;
        i += 1;
      } else {
        bytes += 3;
      }
    } else {
      bytes += 3;
    }
  }
  return bytes;
}

function isContinuation(byte: number | undefined): byte is number {
  return byte !== undefined && (byte & 0xc0) === 0x80;
}

function decodeMultiByte(
  bytes: Uint8Array,
  offset: number,
  lead: number,
): { readonly codePoint: number; readonly width: number } | null {
  if (lead >= 0xc2 && lead <= 0xdf) {
    const b1 = bytes[offset + 1];
    if (!isContinuation(b1)) return null;
    return { codePoint: ((lead & 0x1f) << 6) | (b1 & 0x3f), width: 2 };
  }
  if (lead >= 0xe0 && lead <= 0xef) {
    const b1 = bytes[offset + 1];
    const b2 = bytes[offset + 2];
    if (!isContinuation(b1) || !isContinuation(b2)) return null;
    if (lead === 0xe0 && b1 < 0xa0) return null;
    if (lead === 0xed && b1 >= 0xa0) return null;
    return {
      codePoint: ((lead & 0x0f) << 12) | ((b1 & 0x3f) << 6) | (b2 & 0x3f),
      width: 3,
    };
  }
  if (lead >= 0xf0 && lead <= 0xf4) {
    const b1 = bytes[offset + 1];
    const b2 = bytes[offset + 2];
    const b3 = bytes[offset + 3];
    if (!isContinuation(b1) || !isContinuation(b2) || !isContinuation(b3)) return null;
    if (lead === 0xf0 && b1 < 0x90) return null;
    if (lead === 0xf4 && b1 > 0x8f) return null;
    return {
      codePoint: ((lead & 0x07) << 18) | ((b1 & 0x3f) << 12) | ((b2 & 0x3f) << 6) | (b3 & 0x3f),
      width: 4,
    };
  }
  return null;
}

export function decodeUtf8Strict(bytes: Uint8Array): Utf8DecodeResult {
  const chunks: string[] = [];
  let offset = 0;
  while (offset < bytes.length) {
    const lead = bytes[offset];
    if (lead === undefined) return { ok: false };
    if (lead <= 0x7f) {
      chunks.push(String.fromCharCode(lead));
      offset += 1;
      continue;
    }
    const decoded = decodeMultiByte(bytes, offset, lead);
    if (decoded === null) return { ok: false };
    chunks.push(String.fromCodePoint(decoded.codePoint));
    offset += decoded.width;
  }
  return { ok: true, text: chunks.join("") };
}
