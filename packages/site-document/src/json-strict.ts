/** Pure RFC 8259 strict JSON parser that rejects duplicate object keys with exact field paths. */

export type StrictJsonValue =
  | { readonly kind: "null" }
  | { readonly kind: "boolean"; readonly value: boolean }
  | { readonly kind: "number"; readonly value: number; readonly isIntegerToken: boolean }
  | { readonly kind: "string"; readonly value: string }
  | { readonly kind: "array"; readonly items: readonly StrictJsonValue[] }
  | {
      readonly kind: "object";
      readonly entries: ReadonlyMap<string, StrictJsonValue>;
      readonly keys: readonly string[];
    };

export type StrictJsonError =
  | { readonly kind: "syntax"; readonly message: string }
  | { readonly kind: "duplicate_key"; readonly field: string; readonly message: string };

export type StrictJsonResult =
  | { readonly ok: true; readonly value: StrictJsonValue }
  | { readonly ok: false; readonly error: StrictJsonError };

const MAX_NESTING_DEPTH = 16;

function joinFieldPath(parentPath: string, key: string): string {
  return parentPath === "" ? key : `${parentPath}.${key}`;
}

function isDigit(code: number): boolean {
  return code >= 0x30 && code <= 0x39;
}

function isHexDigit(code: number): boolean {
  return (
    (code >= 0x30 && code <= 0x39) ||
    (code >= 0x41 && code <= 0x46) ||
    (code >= 0x61 && code <= 0x66)
  );
}

class StrictJsonParser {
  private readonly input: string;
  private pos = 0;

  constructor(input: string) {
    this.input = input;
  }

  parse(): StrictJsonResult {
    this.skipWhitespace();
    const res = this.parseValue("", 0);
    if (!res.ok) return res;
    this.skipWhitespace();
    if (this.pos !== this.input.length) {
      return {
        ok: false,
        error: { kind: "syntax", message: "Unexpected trailing characters after JSON value" },
      };
    }
    return res;
  }

  private skipWhitespace(): void {
    while (this.pos < this.input.length) {
      const ch = this.input.charCodeAt(this.pos);
      if (ch === 0x20 || ch === 0x09 || ch === 0x0a || ch === 0x0d) {
        this.pos += 1;
      } else {
        break;
      }
    }
  }

  private parseValue(path: string, depth: number): StrictJsonResult {
    if (depth > MAX_NESTING_DEPTH) {
      return {
        ok: false,
        error: { kind: "syntax", message: "JSON nesting depth exceeds maximum allowed" },
      };
    }
    this.skipWhitespace();
    if (this.pos >= this.input.length) {
      return { ok: false, error: { kind: "syntax", message: "Unexpected end of JSON input" } };
    }
    const ch = this.input[this.pos];
    if (ch === "{") return this.parseObject(path, depth + 1);
    if (ch === "[") return this.parseArray(path, depth + 1);
    if (ch === '"') return this.parseStringValue();
    if (ch === "t" || ch === "f" || ch === "n") return this.parseLiteral();
    if (ch === "-" || (ch !== undefined && isDigit(ch.charCodeAt(0)))) {
      return this.parseNumber();
    }
    return { ok: false, error: { kind: "syntax", message: "Unexpected token in JSON input" } };
  }

  private parseObject(path: string, depth: number): StrictJsonResult {
    this.pos += 1;
    this.skipWhitespace();
    const entries = new Map<string, StrictJsonValue>();
    const keys: string[] = [];
    if (this.input[this.pos] === "}") {
      this.pos += 1;
      return { ok: true, value: { kind: "object", entries, keys } };
    }
    while (this.pos < this.input.length) {
      this.skipWhitespace();
      if (this.input[this.pos] !== '"') {
        return { ok: false, error: { kind: "syntax", message: "Expected string key in object" } };
      }
      const keyRes = this.parseStringRaw();
      if (!keyRes.ok) return keyRes;
      const key = keyRes.value;
      const fieldPath = joinFieldPath(path, key);
      if (entries.has(key)) {
        return {
          ok: false,
          error: {
            kind: "duplicate_key",
            field: fieldPath,
            message: `Duplicate JSON key '${fieldPath}'`,
          },
        };
      }
      this.skipWhitespace();
      if (this.input[this.pos] !== ":") {
        return { ok: false, error: { kind: "syntax", message: "Expected ':' after object key" } };
      }
      this.pos += 1;
      const valRes = this.parseValue(fieldPath, depth);
      if (!valRes.ok) return valRes;
      entries.set(key, valRes.value);
      keys.push(key);
      this.skipWhitespace();
      const next = this.input[this.pos];
      if (next === "}") {
        this.pos += 1;
        return { ok: true, value: { kind: "object", entries, keys } };
      }
      if (next !== ",") {
        return { ok: false, error: { kind: "syntax", message: "Expected ',' or '}' in object" } };
      }
      this.pos += 1;
    }
    return { ok: false, error: { kind: "syntax", message: "Unterminated JSON object" } };
  }

  private parseArray(path: string, depth: number): StrictJsonResult {
    this.pos += 1;
    this.skipWhitespace();
    const items: StrictJsonValue[] = [];
    if (this.input[this.pos] === "]") {
      this.pos += 1;
      return { ok: true, value: { kind: "array", items } };
    }
    while (this.pos < this.input.length) {
      const elemPath = `${path}[${String(items.length)}]`;
      const elemRes = this.parseValue(elemPath, depth);
      if (!elemRes.ok) return elemRes;
      items.push(elemRes.value);
      this.skipWhitespace();
      const next = this.input[this.pos];
      if (next === "]") {
        this.pos += 1;
        return { ok: true, value: { kind: "array", items } };
      }
      if (next !== ",") {
        return { ok: false, error: { kind: "syntax", message: "Expected ',' or ']' in array" } };
      }
      this.pos += 1;
    }
    return { ok: false, error: { kind: "syntax", message: "Unterminated JSON array" } };
  }

  private parseStringValue(): StrictJsonResult {
    const raw = this.parseStringRaw();
    if (!raw.ok) return raw;
    return { ok: true, value: { kind: "string", value: raw.value } };
  }

  private parseStringRaw():
    | { readonly ok: true; readonly value: string }
    | { readonly ok: false; readonly error: StrictJsonError } {
    this.pos += 1;
    const chunks: string[] = [];
    while (this.pos < this.input.length) {
      const code = this.input.charCodeAt(this.pos);
      if (code === 0x22) {
        this.pos += 1;
        return { ok: true, value: chunks.join("") };
      }
      if (code < 0x20) {
        return {
          ok: false,
          error: { kind: "syntax", message: "Unescaped control character in JSON string" },
        };
      }
      if (code === 0x5c) {
        const esc = this.parseEscape();
        if (!esc.ok) return esc;
        chunks.push(esc.value);
        continue;
      }
      chunks.push(this.input.charAt(this.pos));
      this.pos += 1;
    }
    return { ok: false, error: { kind: "syntax", message: "Unterminated JSON string" } };
  }

  private parseEscape():
    | { readonly ok: true; readonly value: string }
    | { readonly ok: false; readonly error: StrictJsonError } {
    this.pos += 1;
    if (this.pos >= this.input.length) {
      return { ok: false, error: { kind: "syntax", message: "Unterminated JSON escape" } };
    }
    const ch = this.input[this.pos];
    this.pos += 1;
    switch (ch) {
      case '"':
        return { ok: true, value: '"' };
      case "\\":
        return { ok: true, value: "\\" };
      case "/":
        return { ok: true, value: "/" };
      case "b":
        return { ok: true, value: "\b" };
      case "f":
        return { ok: true, value: "\f" };
      case "n":
        return { ok: true, value: "\n" };
      case "r":
        return { ok: true, value: "\r" };
      case "t":
        return { ok: true, value: "\t" };
      case "u": {
        if (this.pos + 4 > this.input.length) {
          return { ok: false, error: { kind: "syntax", message: "Truncated \\u escape" } };
        }
        for (let i = 0; i < 4; i += 1) {
          if (!isHexDigit(this.input.charCodeAt(this.pos + i))) {
            return { ok: false, error: { kind: "syntax", message: "Invalid hex digit in \\u" } };
          }
        }
        const hex = this.input.slice(this.pos, this.pos + 4);
        this.pos += 4;
        return { ok: true, value: String.fromCharCode(Number.parseInt(hex, 16)) };
      }
      default:
        return { ok: false, error: { kind: "syntax", message: "Invalid JSON escape character" } };
    }
  }

  private parseLiteral(): StrictJsonResult {
    if (this.input.startsWith("true", this.pos)) {
      this.pos += 4;
      return { ok: true, value: { kind: "boolean", value: true } };
    }
    if (this.input.startsWith("false", this.pos)) {
      this.pos += 5;
      return { ok: true, value: { kind: "boolean", value: false } };
    }
    if (this.input.startsWith("null", this.pos)) {
      this.pos += 4;
      return { ok: true, value: { kind: "null" } };
    }
    return { ok: false, error: { kind: "syntax", message: "Invalid JSON literal" } };
  }

  private parseNumber(): StrictJsonResult {
    const start = this.pos;
    if (this.input[this.pos] === "-") this.pos += 1;
    if (this.pos >= this.input.length) {
      return { ok: false, error: { kind: "syntax", message: "Invalid JSON number" } };
    }
    if (this.input[this.pos] === "0") {
      this.pos += 1;
    } else if (isDigit(this.input.charCodeAt(this.pos))) {
      while (this.pos < this.input.length && isDigit(this.input.charCodeAt(this.pos))) {
        this.pos += 1;
      }
    } else {
      return { ok: false, error: { kind: "syntax", message: "Invalid JSON number" } };
    }

    let isIntegerToken = true;
    if (this.input[this.pos] === ".") {
      isIntegerToken = false;
      this.pos += 1;
      if (this.pos >= this.input.length || !isDigit(this.input.charCodeAt(this.pos))) {
        return { ok: false, error: { kind: "syntax", message: "Invalid JSON fraction" } };
      }
      while (this.pos < this.input.length && isDigit(this.input.charCodeAt(this.pos))) {
        this.pos += 1;
      }
    }

    const exp = this.input[this.pos];
    if (exp === "e" || exp === "E") {
      isIntegerToken = false;
      this.pos += 1;
      const sign = this.input[this.pos];
      if (sign === "+" || sign === "-") this.pos += 1;
      if (this.pos >= this.input.length || !isDigit(this.input.charCodeAt(this.pos))) {
        return { ok: false, error: { kind: "syntax", message: "Invalid JSON exponent" } };
      }
      while (this.pos < this.input.length && isDigit(this.input.charCodeAt(this.pos))) {
        this.pos += 1;
      }
    }

    const raw = this.input.slice(start, this.pos);
    const num = Number(raw);
    if (!Number.isFinite(num)) {
      return { ok: false, error: { kind: "syntax", message: "Non-finite JSON number" } };
    }
    return { ok: true, value: { kind: "number", value: num, isIntegerToken } };
  }
}

export function parseStrictJson(input: string): StrictJsonResult {
  return new StrictJsonParser(input).parse();
}
