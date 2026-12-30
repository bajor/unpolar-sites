import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import * as fc from "fast-check";
import { describe, expect, it } from "vitest";
import {
  codePointCount,
  parsePublicSuffixList,
  SITE_DOCUMENT_FORMAT_VERSION,
  SITE_DOCUMENT_LIMITS,
  validateSiteDocument,
  type SiteDocumentLimitId,
} from "../src/site-document/index.js";

const PKG_DIR = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const REPO_ROOT = resolve(PKG_DIR, "../..");
const FORMAT_PATH = join(PKG_DIR, "schema/site-document.format.json");
const VALID_EXAMPLE_PATH = join(PKG_DIR, "conformance/valid.example.json");
const REFUSALS_PATH = join(PKG_DIR, "conformance/refusals.json");
const PSL_PATH = join(PKG_DIR, "data/public_suffix_list.dat");

interface FormatSpec {
  readonly formatVersion: number;
  readonly publicSuffixList: { readonly sha256: string };
  readonly limits: Record<string, unknown>;
  readonly selectorGrammar: { readonly rules: Record<string, unknown> };
}

interface RefusalFixture {
  readonly id: string;
  readonly rule: string;
  readonly expectedField: string;
  readonly expectedLimit: string;
  readonly description: string;
  readonly raw?: string;
  readonly rawBytes?: readonly number[];
}

interface RefusalSuite {
  readonly formatVersion: number;
  readonly refusals: readonly RefusalFixture[];
}

const pslText = readFileSync(PSL_PATH, "utf-8");
const psl = parsePublicSuffixList(pslText);
const formatSpec = JSON.parse(readFileSync(FORMAT_PATH, "utf-8")) as FormatSpec;
const refusalSuite = JSON.parse(readFileSync(REFUSALS_PATH, "utf-8")) as RefusalSuite;

function withTempDir(run: (dir: string) => void): void {
  const dir = mkdtempSync(join(tmpdir(), "unpolar-sites-080-"));
  try {
    run(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function runSitesCli(args: readonly string[]) {
  return spawnSync("python3", ["tools/sites", ...args], {
    cwd: REPO_ROOT,
    encoding: "utf-8",
  });
}

function runGit(args: readonly string[], cwd: string): void {
  const res = spawnSync("git", ["-c", "commit.gpgsign=false", ...args], {
    cwd,
    encoding: "utf-8",
  });
  if (res.status !== 0) {
    throw new Error(`git ${args.join(" ")} failed: ${res.stderr}`);
  }
}

function fixtureInput(fixture: RefusalFixture): string | Uint8Array {
  if (fixture.rawBytes !== undefined) {
    return Uint8Array.from(fixture.rawBytes);
  }
  if (fixture.raw !== undefined) {
    return fixture.raw;
  }
  throw new Error(`Refusal fixture '${fixture.id}' must define raw or rawBytes`);
}

describe("080 Declarative site document format, validator, fixtures, and documents/", () => {
  it("@task-080 @REQ-IMPORTED-SITES B1 accepts the valid conformance example and exact section 6 boundaries", () => {
    const rawText = readFileSync(VALID_EXAMPLE_PATH, "utf-8");
    const rawBytes = new Uint8Array(readFileSync(VALID_EXAMPLE_PATH));

    const fromString = validateSiteDocument(rawText, psl);
    const fromBytes = validateSiteDocument(rawBytes, psl);
    expect(fromString).toEqual(fromBytes);
    expect(fromString.ok).toBe(true);
    if (!fromString.ok) return;

    expect(fromString.document.format).toBe(SITE_DOCUMENT_FORMAT_VERSION);
    expect(fromString.document.name).toBe("Example Forum");
    expect(fromString.document.matches).toEqual([
      "https://forum.example.com/*",
      "https://m.forum.example.com/*",
    ]);
    expect(fromString.document.registrableDomains).toEqual(["example.com"]);
    expect(fromString.document.items).toHaveLength(2);

    // Exact upper boundaries: 60 NFC chars (via NFD e+combining acute), 4 matches, 8 items, 4 text selectors,
    // exact 120-char selector with 3 combinators and 3 qualifiers, and exact 8,192 UTF-8 bytes.
    const nfd60Name = "e\u0301".repeat(60);
    const sel120 = `div.a.b[data-x="1"] > section#s1 > article.cdefghijklm > p.${"d".repeat(61)}`;
    expect(codePointCount(sel120)).toBe(SITE_DOCUMENT_LIMITS.selectorMaxChars);
    const boundaryDoc = {
      format: 1,
      name: nfd60Name,
      matches: [
        "https://a.example.com/*",
        "https://b.bbc.co.uk/news/*",
        "https://user.github.io/blog",
        "https://www.ck/feed/*",
      ],
      items: Array.from({ length: 8 }, (_, idx) => ({
        container: idx === 0 ? sel120 : `article.r${String(idx)}`,
        text: ["h2.title", "p.body", 'span[data-role="caption"]', "div#summary"],
      })),
    };
    const compact = JSON.stringify(boundaryDoc);
    const padded =
      " ".repeat(SITE_DOCUMENT_LIMITS.maxDocumentUtf8Bytes - Buffer.byteLength(compact, "utf-8")) +
      compact;
    expect(Buffer.byteLength(padded, "utf-8")).toBe(SITE_DOCUMENT_LIMITS.maxDocumentUtf8Bytes);
    const boundaryRes = validateSiteDocument(padded, psl);
    expect(boundaryRes.ok).toBe(true);
    if (boundaryRes.ok) {
      expect(codePointCount(boundaryRes.document.name)).toBe(60);
      expect(boundaryRes.document.registrableDomains).toEqual([
        "example.com",
        "bbc.co.uk",
        "user.github.io",
        "www.ck",
      ]);
    }
  });

  it("@task-080 @REQ-IMPORTED-SITES B2 refuses every conformance refusal fixture naming its exact field and limit", () => {
    expect(refusalSuite.formatVersion).toBe(SITE_DOCUMENT_FORMAT_VERSION);
    expect(refusalSuite.refusals.length).toBeGreaterThan(0);

    for (const fixture of refusalSuite.refusals) {
      const result = validateSiteDocument(fixtureInput(fixture), psl);
      expect(result.ok, `Expected refusal for fixture '${fixture.id}'`).toBe(false);
      if (result.ok) continue;
      expect(result.error.field, `Field mismatch for '${fixture.id}'`).toBe(fixture.expectedField);
      expect(result.error.limit, `Limit mismatch for '${fixture.id}'`).toBe(fixture.expectedLimit);
    }
  });

  it("@task-080 @REQ-IMPORTED-SITES B3 verifies 1:1 coverage between machine-readable format rules and refusal fixtures", () => {
    const pslSha = createHash("sha256").update(readFileSync(PSL_PATH)).digest("hex");
    expect(pslSha).toBe(formatSpec.publicSuffixList.sha256);

    const definedRules = new Set<string>([
      ...Object.keys(formatSpec.limits),
      ...Object.keys(formatSpec.selectorGrammar.rules),
    ]);
    const coveredRules = new Set<string>();

    for (const fixture of refusalSuite.refusals) {
      expect(
        definedRules.has(fixture.rule),
        `Fixture '${fixture.id}' names undefined rule '${fixture.rule}'`,
      ).toBe(true);
      expect(fixture.expectedLimit).toBe(fixture.rule);
      coveredRules.add(fixture.rule);
    }

    const uncovered = [...definedRules].filter((rule) => !coveredRules.has(rule)).sort();
    expect(uncovered).toEqual([]);
  });

  it("@task-080 @REQ-IMPORTED-SITES B4 refuses documents carrying a question, answer, threshold, or prose beyond name", () => {
    const validObj = JSON.parse(readFileSync(VALID_EXAMPLE_PATH, "utf-8")) as Record<
      string,
      unknown
    >;
    const forbiddenFields: readonly [string, unknown][] = [
      ["question", "Is this promotional?"],
      ["answer", "Yes"],
      ["threshold", 0.75],
      ["description", "Prose explaining what this filter hides"],
      ["prose", "Extra summary text"],
    ];

    for (const [fieldName, fieldValue] of forbiddenFields) {
      const payload = JSON.stringify({ ...validObj, [fieldName]: fieldValue });
      const res = validateSiteDocument(payload, psl);
      expect(res.ok, `Expected refusal for forbidden field '${fieldName}'`).toBe(false);
      if (res.ok) continue;
      expect(res.error.field).toBe(fieldName);
      expect(res.error.limit).toBe("document.unknown_key");
    }
  });

  it("@task-080 @REQ-IMPORTED-SITES B5 published-document check passes on documents/ and fails invalid or non-extracting documents", () => {
    const passRes = runSitesCli(["check-documents"]);
    expect(passRes.status, passRes.stderr).toBe(0);
    expect(passRes.stdout).toContain("check-documents: PASS");

    withTempDir((dir) => {
      const docsDir = join(dir, "documents");
      const fixturesDir = join(docsDir, "fixtures");
      mkdirSync(fixturesDir, { recursive: true });
      writeFileSync(join(docsDir, "FORMAT.md"), "# Guide\n");

      // Invalid document (name > 60 chars)
      const validObj = JSON.parse(readFileSync(VALID_EXAMPLE_PATH, "utf-8")) as Record<
        string,
        unknown
      >;
      writeFileSync(
        join(docsDir, "bad-name.json"),
        JSON.stringify({ ...validObj, name: "A".repeat(61) }),
      );
      writeFileSync(join(fixturesDir, "bad-name.html"), "<article class='thread'></article>");

      // Valid document whose selectors extract zero items from its fixture page
      writeFileSync(join(docsDir, "empty-extract.json"), JSON.stringify(validObj));
      writeFileSync(
        join(fixturesDir, "empty-extract.html"),
        "<!doctype html><html><body><p>Nothing matching selectors here</p></body></html>",
      );

      const failRes = runSitesCli(["check-documents", "--documents-dir", docsDir]);
      expect(failRes.status).not.toBe(0);
      expect(failRes.stderr).toContain("documents/bad-name.json");
      expect(failRes.stderr).toContain("name.max_length");
      expect(failRes.stderr).toContain("documents/empty-extract.json");
      expect(failRes.stderr).toContain("extracted 0 items");
    });
  });

  it("@task-080 @REQ-IMPORTED-SITES A1 enforces PURE-01 with zero DOM, network, storage, or clock APIs in validator", () => {
    const cleanPurity = runSitesCli(["check-purity"]);
    expect(cleanPurity.status, cleanPurity.stderr).toBe(0);

    const impureSamples: readonly [string, string][] = [
      ["dom", 'export const x = document.querySelector("div");\n'],
      ["network", 'export const x = fetch("https://example.invalid/");\n'],
      ["storage", 'export const x = localStorage.getItem("k");\n'],
      ["clock", "export const x = Date.now();\n"],
      ["template-clock", "export const x = `ts=${String(Date.now())}`;\n"],
      [
        "regex-quote-random",
        "const RE = /'/;\nexport const x = RE.test('a') ? Math.random() : 0;\n",
      ],
    ];

    withTempDir((dir) => {
      const fakePkgSrc = join(dir, "packages/contract/src/site-document");
      mkdirSync(fakePkgSrc, { recursive: true });
      for (const [kind, code] of impureSamples) {
        const sampleFile = join(fakePkgSrc, `impure-${kind}.ts`);
        writeFileSync(sampleFile, code);
        const res = runSitesCli(["--root", dir, "check-purity", "--file", sampleFile]);
        expect(res.status, `Expected PURE-01 failure for ${kind}`).not.toBe(0);
        expect(res.stderr).toContain("PURE-01");
      }
    });
  });

  it("@task-080 @REQ-IMPORTED-SITES A2 published-document check calls the single validator and reports identical field and limit", () => {
    const sampleIds = [
      "document-duplicate-root-key",
      "name-exceeds-60-chars",
      "matches-public-suffix-co-uk",
      "selector-exceeds-120-chars",
      "document-unknown-key-question",
    ];

    withTempDir((dir) => {
      const docsDir = join(dir, "documents");
      mkdirSync(join(docsDir, "fixtures"), { recursive: true });
      writeFileSync(join(docsDir, "FORMAT.md"), "# Guide\n");

      const expectedRefusals: { id: string; field: string; limit: string }[] = [];
      for (const id of sampleIds) {
        const fixture = refusalSuite.refusals.find((item) => item.id === id);
        expect(fixture, `Missing refusal fixture '${id}'`).toBeDefined();
        if (fixture === undefined) continue;

        const direct = validateSiteDocument(fixtureInput(fixture), psl);
        expect(direct.ok).toBe(false);
        if (direct.ok) continue;

        writeFileSync(join(docsDir, `${id}.json`), fixtureInput(fixture));
        expectedRefusals.push({ id, field: direct.error.field, limit: direct.error.limit });
      }

      const checkRes = runSitesCli(["check-documents", "--documents-dir", docsDir]);
      expect(checkRes.status).not.toBe(0);
      for (const expected of expectedRefusals) {
        expect(checkRes.stderr).toContain(`documents/${expected.id}.json`);
        expect(checkRes.stderr).toContain(`field '${expected.field}'`);
        expect(checkRes.stderr).toContain(`limit '${expected.limit}'`);
      }
    });
  });

  it("@task-080 @REQ-IMPORTED-SITES A3 reports format, conformance fixtures, and documents/ changes as protected paths", () => {
    const protectedTargets: readonly [string, string][] = [
      ["packages/contract/schema/site-document.format.json", '{"formatVersion":1}\n'],
      ["packages/contract/conformance/refusals.json", '{"formatVersion":1,"refusals":[]}\n'],
      ["documents/example-forum.json", '{"format":1}\n'],
      ["LICENSES/MPL-2.0.txt", "Modified license text\n"],
    ];

    for (const [relPath, updatedContent] of protectedTargets) {
      withTempDir((dir) => {
        runGit(["init", "-q", "-b", "main"], dir);
        runGit(["config", "user.name", "Test"], dir);
        runGit(["config", "user.email", "test@example.invalid"], dir);
        cpSync(join(REPO_ROOT, ".github"), join(dir, ".github"), { recursive: true });
        cpSync(join(REPO_ROOT, "tools/sites"), join(dir, "tools/sites"), { recursive: true });
        const targetFile = join(dir, relPath);
        mkdirSync(dirname(targetFile), { recursive: true });
        writeFileSync(targetFile, '{"initial":true}\n');
        runGit(["add", "."], dir);
        runGit(["commit", "-q", "-m", "init"], dir);
        const baseSha = spawnSync("git", ["rev-parse", "HEAD"], {
          cwd: dir,
          encoding: "utf-8",
        }).stdout.trim();

        writeFileSync(targetFile, updatedContent);
        runGit(["add", relPath], dir);
        runGit(["commit", "-q", "-m", `edit ${relPath}`], dir);

        const outFile = join(dir, "gh-out.txt");
        const gateRes = spawnSync(
          "python3",
          ["tools/sites", "policy-gate", "--base", baseSha, "--github-output", outFile],
          {
            cwd: dir,
            encoding: "utf-8",
            env: {
              ...process.env,
              GITHUB_EVENT_NAME: "pull_request",
              GITHUB_REF: "refs/pull/1/merge",
            },
          },
        );
        expect(gateRes.status, gateRes.stderr).toBe(0);
        expect(readFileSync(outFile, "utf-8")).toContain("needs_maintainer_approval=true");
        expect(gateRes.stdout).toContain(relPath);
      });
    }
  });

  it("@task-080 @REQ-IMPORTED-SITES PROP-01 deterministic decoding, strict 8192-byte cap, and valid-grammar acceptance", async () => {
    await fc.assert(
      fc.property(fc.string({ maxLength: 500 }), (raw) => {
        const first = validateSiteDocument(raw, psl);
        const second = validateSiteDocument(raw, psl);
        expect(first).toEqual(second);
      }),
      { numRuns: 200 },
    );

    await fc.assert(
      fc.property(fc.integer({ min: 8193, max: 9000 }), (size) => {
        const oversized = " ".repeat(size);
        const res = validateSiteDocument(oversized, psl);
        expect(res.ok).toBe(false);
        if (!res.ok) {
          expect(res.error.field).toBe("$");
          expect(res.error.limit).toBe<SiteDocumentLimitId>("document.max_utf8_bytes");
        }
      }),
      { numRuns: 40 },
    );

    const validTypeArb = fc.constantFrom("article", "div", "section", "li", "p", "h2", "span");
    const validClassArb = fc.stringMatching(/^[A-Za-z0-9_-]{1,12}$/).map((n) => `.${n}`);
    const validSelectorArb = fc
      .tuple(validTypeArb, validClassArb)
      .map(([tag, cls]) => `${tag}${cls}`);

    await fc.assert(
      fc.property(
        fc.stringMatching(/^[A-Za-z0-9]{1,20}$/),
        fc.array(validSelectorArb, { minLength: 1, maxLength: 4 }),
        (name, textSelectors) => {
          const payload = JSON.stringify({
            format: 1,
            name,
            matches: ["https://forum.example.com/*"],
            items: [{ container: "article.post", text: textSelectors }],
          });
          const res = validateSiteDocument(payload, psl);
          expect(res.ok).toBe(true);
        },
      ),
      { numRuns: 100 },
    );
  });
});
