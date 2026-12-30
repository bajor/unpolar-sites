/** Pure ES2022 Mozilla Public Suffix List (ICANN + PRIVATE) parser and domain resolver (PURE-01). */

import type { PublicSuffixResolver } from "./types.js";

const PUNYCODE_BASE = 36;
const PUNYCODE_TMIN = 1;
const PUNYCODE_TMAX = 26;
const PUNYCODE_SKEW = 38;
const PUNYCODE_DAMP = 700;
const PUNYCODE_INITIAL_BIAS = 72;
const PUNYCODE_INITIAL_N = 128;

function encodeBasicDigit(digit: number): string {
  return String.fromCharCode(digit < 26 ? digit + 97 : digit - 26 + 48);
}

function adaptBias(delta: number, numPoints: number, firstTime: boolean): number {
  let d = firstTime ? Math.floor(delta / PUNYCODE_DAMP) : delta >> 1;
  d += Math.floor(d / numPoints);
  let k = 0;
  while (d > ((PUNYCODE_BASE - PUNYCODE_TMIN) * PUNYCODE_TMAX) >> 1) {
    d = Math.floor(d / (PUNYCODE_BASE - PUNYCODE_TMIN));
    k += PUNYCODE_BASE;
  }
  return k + Math.floor(((PUNYCODE_BASE - PUNYCODE_TMIN + 1) * d) / (d + PUNYCODE_SKEW));
}

function punycodeEncodeLabel(label: string): string {
  const codePoints: number[] = [];
  const output: string[] = [];
  for (const ch of label) {
    const cp = ch.codePointAt(0);
    if (cp === undefined) continue;
    codePoints.push(cp);
    if (cp < 0x80) output.push(ch);
  }
  const basicLength = output.length;
  let handled = basicLength;
  if (basicLength > 0) output.push("-");

  let n = PUNYCODE_INITIAL_N;
  let delta = 0;
  let bias = PUNYCODE_INITIAL_BIAS;

  while (handled < codePoints.length) {
    let minCodePoint = Number.MAX_SAFE_INTEGER;
    for (const cp of codePoints) {
      if (cp >= n && cp < minCodePoint) minCodePoint = cp;
    }
    delta += (minCodePoint - n) * (handled + 1);
    n = minCodePoint;

    for (const cp of codePoints) {
      if (cp < n) {
        delta += 1;
      } else if (cp === n) {
        let q = delta;
        for (let k = PUNYCODE_BASE; ; k += PUNYCODE_BASE) {
          const t =
            k <= bias ? PUNYCODE_TMIN : k >= bias + PUNYCODE_TMAX ? PUNYCODE_TMAX : k - bias;
          if (q < t) break;
          output.push(encodeBasicDigit(t + ((q - t) % (PUNYCODE_BASE - t))));
          q = Math.floor((q - t) / (PUNYCODE_BASE - t));
        }
        output.push(encodeBasicDigit(q));
        bias = adaptBias(delta, handled + 1, handled === basicLength);
        delta = 0;
        handled += 1;
      }
    }
    delta += 1;
    n += 1;
  }
  return `xn--${output.join("")}`;
}

function encodeAsciiLabel(rawLabel: string): string | null {
  const lowered = rawLabel.toLowerCase();
  if (lowered.length === 0) return null;
  let isAscii = true;
  for (let i = 0; i < lowered.length; i += 1) {
    if (lowered.charCodeAt(i) > 0x7f) {
      isAscii = false;
      break;
    }
  }
  return isAscii ? lowered : punycodeEncodeLabel(lowered);
}

function normalizeLabels(raw: string): readonly string[] | null {
  if (raw.length === 0 || raw.startsWith(".")) return null;
  const parts = raw.toLowerCase().split(".");
  const encoded: string[] = [];
  for (const part of parts) {
    const ascii = encodeAsciiLabel(part);
    if (ascii === null) return null;
    encoded.push(ascii);
  }
  return encoded;
}

class CompiledPublicSuffixList implements PublicSuffixResolver {
  private readonly exactRules: ReadonlySet<string>;
  private readonly wildcardRules: ReadonlySet<string>;
  private readonly exceptionRules: ReadonlySet<string>;

  constructor(
    exactRules: ReadonlySet<string>,
    wildcardRules: ReadonlySet<string>,
    exceptionRules: ReadonlySet<string>,
  ) {
    this.exactRules = exactRules;
    this.wildcardRules = wildcardRules;
    this.exceptionRules = exceptionRules;
  }

  private publicSuffixLength(labels: readonly string[]): number {
    let bestLen = 1;
    for (let start = 0; start < labels.length; start += 1) {
      const suffix = labels.slice(start);
      const key = suffix.join(".");
      if (this.exceptionRules.has(key)) {
        return suffix.length - 1;
      }
      if (this.exactRules.has(key) && suffix.length > bestLen) {
        bestLen = suffix.length;
      }
      if (suffix.length >= 2) {
        const tailKey = suffix.slice(1).join(".");
        if (this.wildcardRules.has(tailKey) && suffix.length > bestLen) {
          bestLen = suffix.length;
        }
      }
    }
    return bestLen;
  }

  registrableDomain(host: string): string | null {
    const trimmed = host.endsWith(".") ? host.slice(0, -1) : host;
    const asciiLabels = normalizeLabels(trimmed);
    if (asciiLabels === null) return null;
    const suffixLen = this.publicSuffixLength(asciiLabels);
    if (asciiLabels.length <= suffixLen) return null;
    const rawLabels = trimmed.toLowerCase().split(".");
    return rawLabels.slice(-(suffixLen + 1)).join(".");
  }
}

export function parsePublicSuffixList(pslText: string): PublicSuffixResolver {
  const exact = new Set<string>();
  const wildcard = new Set<string>();
  const exception = new Set<string>();

  for (const rawLine of pslText.split(/\r?\n/)) {
    const stripped = rawLine.trim();
    if (stripped.length === 0 || stripped.startsWith("//")) continue;
    const token = stripped.split(/\s+/)[0];
    if (token === undefined || token.length === 0) continue;
    if (token.startsWith("!")) {
      const labels = normalizeLabels(token.slice(1));
      if (labels !== null) exception.add(labels.join("."));
    } else if (token.startsWith("*.")) {
      const labels = normalizeLabels(token.slice(2));
      if (labels !== null) wildcard.add(labels.join("."));
    } else {
      const labels = normalizeLabels(token);
      if (labels !== null) exact.add(labels.join("."));
    }
  }
  return new CompiledPublicSuffixList(exact, wildcard, exception);
}
