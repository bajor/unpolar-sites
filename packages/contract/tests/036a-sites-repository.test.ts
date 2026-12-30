import { spawnSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import * as fc from "fast-check";
import { describe, expect, it } from "vitest";
import * as contract from "../src/index.js";
import type {
  DegradedExtraction,
  EmptyText,
  ExtractionBounds,
  PluginManifest,
  SitePlugin,
  TextExtractionResult,
} from "../src/index.js";

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");

function runSitesCli(args: readonly string[], cwd: string = REPO_ROOT) {
  return spawnSync("python3", ["tools/sites", ...args], {
    cwd,
    encoding: "utf-8",
  });
}

function withTempDir(run: (dir: string) => void): void {
  const dir = mkdtempSync(join(tmpdir(), "unpolar-sites-036a-"));
  try {
    run(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

describe("036a SitePlugin contract, plugin.json schema, and stage-S gates", () => {
  it("@task-036a @REQ-SITE-CHOICE B1 rejects <all_urls>, wildcard host, and optional_host_permissions naming file and field", () => {
    withTempDir((dir) => {
      const allUrlsPath = join(dir, "all-urls.plugin.json");
      writeFileSync(
        allUrlsPath,
        JSON.stringify({
          schema: 1,
          siteId: "bad-all",
          name: "Bad All",
          matches: ["<all_urls>"],
          reads: ["post text"],
        }),
      );
      const allUrlsRes = runSitesCli(["check-plugins", "--manifest", allUrlsPath]);
      expect(allUrlsRes.status).not.toBe(0);
      expect(allUrlsRes.stderr).toContain("SITE-01");
      expect(allUrlsRes.stderr).toContain("all-urls.plugin.json");
      expect(allUrlsRes.stderr).toContain("matches[0]");

      const wildcardPath = join(dir, "wildcard.plugin.json");
      writeFileSync(
        wildcardPath,
        JSON.stringify({
          schema: 1,
          siteId: "bad-wild",
          name: "Bad Wildcard",
          matches: ["https://*.example.com/*"],
          reads: ["post text"],
        }),
      );
      const wildcardRes = runSitesCli(["check-plugins", "--manifest", wildcardPath]);
      expect(wildcardRes.status).not.toBe(0);
      expect(wildcardRes.stderr).toContain("SITE-01");
      expect(wildcardRes.stderr).toContain("wildcard.plugin.json");
      expect(wildcardRes.stderr).toContain("matches[0]");

      const optPermPath = join(dir, "opt-perm.plugin.json");
      writeFileSync(
        optPermPath,
        JSON.stringify({
          schema: 1,
          siteId: "bad-opt",
          name: "Bad Opt",
          matches: ["https://x.com/*"],
          optional_host_permissions: ["https://*/*"],
          reads: ["post text"],
        }),
      );
      const optPermRes = runSitesCli(["check-plugins", "--manifest", optPermPath]);
      expect(optPermRes.status).not.toBe(0);
      expect(optPermRes.stderr).toContain("SITE-01");
      expect(optPermRes.stderr).toContain("opt-perm.plugin.json");
      expect(optPermRes.stderr).toContain("optional_host_permissions");
    });
  });

  it("@task-036a @REQ-SITE-CHOICE B2 accepts valid literal https plugin.json with canonicalDomainAliases and rejects redundant subdomains", () => {
    withTempDir((dir) => {
      const validPath = join(dir, "x.plugin.json");
      writeFileSync(
        validPath,
        JSON.stringify({
          schema: 1,
          siteId: "x",
          name: "X",
          matches: [
            "https://x.com/*",
            "https://www.x.com/*",
            "https://mobile.x.com/*",
            "https://twitter.com/*",
          ],
          canonicalDomainAliases: {
            "twitter.com": "x.com",
          },
          reads: ["post text"],
        }),
      );
      const validRes = runSitesCli(["check-plugins", "--manifest", validPath]);
      expect(validRes.status).toBe(0);
      expect(validRes.stdout).toContain("PASS");

      const redundantAliasPath = join(dir, "redundant-alias.plugin.json");
      writeFileSync(
        redundantAliasPath,
        JSON.stringify({
          schema: 1,
          siteId: "x",
          name: "X",
          matches: ["https://x.com/*", "https://www.x.com/*"],
          canonicalDomainAliases: {
            "www.x.com": "x.com",
          },
          reads: ["post text"],
        }),
      );
      const redundantRes = runSitesCli(["check-plugins", "--manifest", redundantAliasPath]);
      expect(redundantRes.status).not.toBe(0);
      expect(redundantRes.stderr).toContain("canonicalDomainAliases");
    });
  });

  it("@task-036a B3 rejects messaging, storage, network, and presentation imports naming the import", () => {
    withTempDir((dir) => {
      const cases: readonly (readonly [string, string, string])[] = [
        [
          "messaging.ts",
          'import runtime from "browser/runtime";\nexport const x = runtime;\n',
          "browser/runtime",
        ],
        [
          "browser-global.ts",
          "export function send(): void { void browser.runtime.sendMessage({}); }\n",
          "browser.*",
        ],
        [
          "storage.ts",
          "export function read(): string | null { return localStorage.getItem('k'); }\n",
          "localStorage",
        ],
        [
          "network.ts",
          'export function load(): Promise<Response> { const u = "https://x.com"; return fetch(u); }\n',
          "fetch",
        ],
        ["presentation.ts", 'import React from "react";\nexport const ui = React;\n', "react"],
        [
          "cross-plugin.ts",
          'import { other } from "../../instagram/src/index.js";\nexport const x = other;\n',
          "../../instagram/src/index.js",
        ],
      ];

      for (const [fileName, source, expectedMention] of cases) {
        const filePath = join(dir, fileName);
        writeFileSync(filePath, source);
        const res = runSitesCli(["check-purity", "--file", filePath]);
        expect(res.status).not.toBe(0);
        expect(res.stderr).toContain(fileName);
        expect(res.stderr).toContain(expectedMention);
      }

      const safeExportPath = join(dir, "safe-export.ts");
      writeFileSync(
        safeExportPath,
        "export const x = 1;\nexport const msg = \"loaded from 'article'\";\n",
      );
      const safeRes = runSitesCli(["check-purity", "--file", safeExportPath]);
      expect(safeRes.status).toBe(0);
    });
  });

  it("@task-036a B4 exposes only the SitePlugin contract surface with EmptyText vs Degraded and VERSION parity", () => {
    const versionFile = readFileSync(join(REPO_ROOT, "packages/contract/VERSION"), "utf-8").trim();
    expect(String(contract.CONTRACT_VERSION)).toBe(versionFile);

    type ExpectedSitePluginKeys =
      | "contractVersion"
      | "manifest"
      | "matchesPage"
      | "discoverItems"
      | "extractText"
      | "identifyItem"
      | "snapshotItem"
      | "presentationAnchors";
    type ExactKeysMatch = [Exclude<keyof SitePlugin, ExpectedSitePluginKeys>] extends [never]
      ? [Exclude<ExpectedSitePluginKeys, keyof SitePlugin>] extends [never]
        ? true
        : never
      : never;
    const exactSitePluginSurface: ExactKeysMatch = true;
    expect(exactSitePluginSurface).toBe(true);

    expect(Object.keys(contract).sort()).toEqual([
      "CONTRACT_VERSION",
      "EXTRACTION_BOUNDS",
      "boundExtractedText",
    ]);

    const manifest: PluginManifest = {
      schema: 1,
      siteId: "synthetic" as PluginManifest["siteId"],
      name: "Synthetic",
      matches: ["https://example.com/*" as PluginManifest["matches"][number]],
      reads: ["post text"],
    };

    const emptyOutcome: EmptyText = { kind: "EmptyText" };
    const degradedOutcome: DegradedExtraction = {
      kind: "Degraded",
      reason: "missingItemContainers",
    };

    const samplePlugin: SitePlugin = {
      contractVersion: contract.CONTRACT_VERSION,
      manifest,
      matchesPage: () => ({ kind: "Supported", view: "feed" }),
      discoverItems: () => ({ kind: "Items", items: [] }),
      extractText: (_item: Element, bounds: ExtractionBounds): TextExtractionResult => {
        const bounded = contract.boundExtractedText("Synthetic post", bounds);
        return bounded.charCount === 0 ? emptyOutcome : { kind: "Extracted", ...bounded };
      },
      identifyItem: () => ({
        kind: "Identity",
        identity: { itemId: "item-1", contentRevision: "rev-1", ephemeral: false },
      }),
      snapshotItem: (_item, _doc, bounds) => ({
        kind: "Snapshot",
        snapshot: {
          itemId: "item-1",
          contentRevision: "rev-1",
          ephemeral: false,
          extraction: { kind: "Extracted", ...contract.boundExtractedText("snap", bounds) },
        },
      }),
      presentationAnchors: (item) => ({
        kind: "Anchors",
        anchors: { dimTarget: item, controlAnchor: item },
      }),
    };

    expect(samplePlugin.contractVersion).toBe(contract.CONTRACT_VERSION);
    expect(emptyOutcome.kind).toBe("EmptyText");
    expect(degradedOutcome.kind).toBe("Degraded");
  });

  it("@task-036a B5 rejects inline lint suppression and 1001-line files while accepting docstrings", () => {
    withTempDir((dir) => {
      const suppressionPath = join(dir, "suppressed.ts");
      const directive =
        "// " + "eslint-" + "disable-next-line no-unused-vars\nexport const v = 1;\n";
      writeFileSync(suppressionPath, directive);
      const lintRes = runSitesCli(["check-lint-size", "--file", suppressionPath]);
      expect(lintRes.status).not.toBe(0);
      expect(lintRes.stderr).toContain("LINT-01");
      expect(lintRes.stderr).toContain("suppressed.ts");

      const tsExpectPath = join(dir, "ts-expect.ts");
      const tsDirective = "// " + "@ts-" + "expect-error: bypass\nexport const bad = 1;\n";
      writeFileSync(tsExpectPath, tsDirective);
      const tsRes = runSitesCli(["check-lint-size", "--file", tsExpectPath]);
      expect(tsRes.status).not.toBe(0);
      expect(tsRes.stderr).toContain("LINT-01");
      expect(tsRes.stderr).toContain("ts-expect.ts");

      const hugePath = join(dir, "too-long.ts");
      const lines = Array.from(
        { length: 1001 },
        (_, idx) => `export const n${String(idx)} = ${String(idx)};`,
      ).join("\n");
      writeFileSync(hugePath, `${lines}\n`);
      const sizeRes = runSitesCli(["check-lint-size", "--file", hugePath]);
      expect(sizeRes.status).not.toBe(0);
      expect(sizeRes.stderr).toContain("SIZE-01");
      expect(sizeRes.stderr).toContain("too-long.ts");

      const docPath = join(dir, "documented.ts");
      writeFileSync(
        docPath,
        "/** Docstring describing contract invariant. */\n// ponytail: bounded check.\nexport const ok = true;\n",
      );
      const okRes = runSitesCli(["check-lint-size", "--file", docPath]);
      expect(okRes.status).toBe(0);
    });
  });

  it("@task-036a A1 verifies POL-01 and SKL-02 protected paths and fails if plugins/**/plugin.json is omitted", () => {
    const liveRes = runSitesCli(["check-policy-config"]);
    expect(liveRes.status).toBe(0);

    const protectedYaml = readFileSync(
      join(REPO_ROOT, "tools/sites/protected-paths.yaml"),
      "utf-8",
    );
    for (const requiredPattern of [
      "packages/contract/**",
      "plugins/**/plugin.json",
      "package.json",
      "pnpm-lock.yaml",
      "skills.lock.json",
      ".agents/skills/**",
    ]) {
      expect(protectedYaml).toContain(requiredPattern);
    }

    withTempDir((dir) => {
      cpSync(join(REPO_ROOT, ".github"), join(dir, ".github"), { recursive: true });
      cpSync(join(REPO_ROOT, "tools"), join(dir, "tools"), { recursive: true });
      const mutated = protectedYaml
        .split("\n")
        .filter((line) => !line.includes("plugins/**/plugin.json"))
        .join("\n");
      writeFileSync(join(dir, "tools/sites/protected-paths.yaml"), mutated);

      const failRes = runSitesCli(["--root", dir, "check-policy-config"]);
      expect(failRes.status).not.toBe(0);
      expect(failRes.stderr).toContain("plugins/**/plugin.json");
    });
  });

  it("@task-036a A2 confirms GitHub Actions ci.yml wires stage-S gates on ubuntu-latest and HYG-01 fails on seeded artifact", () => {
    const ciYaml = readFileSync(join(REPO_ROOT, ".github/workflows/ci.yml"), "utf-8");
    expect(ciYaml).toContain("runs-on: ubuntu-latest");
    expect(ciYaml).toContain(
      "bajor/github-workflows/.github/workflows/hygiene.yml@c8900ca9b264b6e2b0e16f14fa84e06e940b85b1",
    );
    expect(ciYaml).toContain("environment: protected-paths");
    expect(ciYaml).toContain("check-fast:");
    expect(ciYaml).toContain("policy-gate:");
    expect(ciYaml).toContain("actionlint:");
    expect(ciYaml).toContain("check-full:");
    expect(ciYaml).toContain("ci-gate:");

    withTempDir((dir) => {
      spawnSync("git", ["init", "-q", "-b", "main"], { cwd: dir });
      spawnSync("git", ["config", "user.name", "Test"], { cwd: dir });
      spawnSync("git", ["config", "user.email", "test@example.invalid"], { cwd: dir });
      writeFileSync(join(dir, "fake-weights.gguf"), "tiny");
      spawnSync("git", ["add", "fake-weights.gguf"], { cwd: dir });
      spawnSync("git", ["commit", "-q", "-m", "seed artifact"], { cwd: dir });

      const hygRes = runSitesCli(["--root", dir, "check-hygiene", "--skip-secrets"]);
      expect(hygRes.status).not.toBe(0);
      expect(hygRes.stderr).toContain("HYG-01");
      expect(hygRes.stderr).toContain("fake-weights.gguf");
    });
  });

  it("@task-036a A3 verifies Apache-2.0 LICENSE, LIC-01 register, and zero consumer/private dependencies", () => {
    const licRes = runSitesCli(["check-licenses"]);
    expect(licRes.status).toBe(0);

    const ossRes = runSitesCli(["check-open-source"]);
    expect(ossRes.status).toBe(0);

    const licenseText = readFileSync(join(REPO_ROOT, "LICENSE"), "utf-8");
    expect(licenseText).toContain("Apache License");
    expect(licenseText).toContain("Version 2.0, January 2004");
  });

  it("@task-036a PROP-01 BUDGET-04 boundExtractedText enforces 1200-char and 2400-byte UTF-8 limits on arbitrary Unicode", async () => {
    expect(contract.EXTRACTION_BOUNDS).toEqual({ maxChars: 1200, maxUtf8Bytes: 2400 });

    await fc.assert(
      fc.property(
        fc.string({ unit: "binary", maxLength: 3000 }),
        fc.integer({ min: 1, max: 1200 }),
        fc.integer({ min: 4, max: 2400 }),
        (raw, maxChars, maxUtf8Bytes) => {
          const result = contract.boundExtractedText(raw, { maxChars, maxUtf8Bytes });
          expect(result.charCount).toBeLessThanOrEqual(maxChars);
          expect(result.utf8ByteCount).toBeLessThanOrEqual(maxUtf8Bytes);
          expect(Buffer.byteLength(result.text, "utf8")).toBe(result.utf8ByteCount);
          expect(Array.from(result.text).length).toBe(result.charCount);
          expect(result.truncated).toBe(result.text !== raw);
        },
      ),
      { numRuns: 100 },
    );

    const polishSample = "Zażółć gęślą jaźń 🚀 ".repeat(200);
    const bounded = contract.boundExtractedText(polishSample);
    expect(bounded.charCount).toBeLessThanOrEqual(1200);
    expect(bounded.utf8ByteCount).toBeLessThanOrEqual(2400);
    expect(Buffer.byteLength(bounded.text, "utf8")).toBe(bounded.utf8ByteCount);
    expect(bounded.truncated).toBe(true);
  });
});
