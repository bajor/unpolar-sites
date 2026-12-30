#!/usr/bin/env node
/** Published-document check for documents/ (080, SITE-02, B5, A2). */

import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { basename, dirname, extname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Window } from "happy-dom";
import {
  parsePublicSuffixList,
  validateSiteDocument,
} from "../../packages/contract/dist/site-document/index.js";

const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url));
const DEFAULT_REPO_ROOT = resolve(SCRIPT_DIR, "../..");
const DEFAULT_PSL_PATH = join(
  DEFAULT_REPO_ROOT,
  "packages/contract/data/public_suffix_list.dat",
);

function parseArgs(argv) {
  let documentsDir = join(DEFAULT_REPO_ROOT, "documents");
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--documents-dir" && i + 1 < argv.length) {
      documentsDir = resolve(argv[i + 1]);
      i += 1;
    } else {
      throw new Error(`Unknown or incomplete argument: ${arg}`);
    }
  }
  return { documentsDir };
}

function extractRuleItemCounts(html, siteDocument) {
  const win = new Window({ url: "https://example.invalid/" });
  try {
    win.document.write(html);
    return siteDocument.items.map((rule) => {
      let ruleExtracted = 0;
      for (const container of win.document.querySelectorAll(rule.container)) {
        const hasText = rule.text.some((textSelector) =>
          Array.from(container.querySelectorAll(textSelector)).some(
            (node) => (node.textContent ?? "").trim().length > 0,
          ),
        );
        if (hasText) ruleExtracted += 1;
      }
      return ruleExtracted;
    });
  } finally {
    win.close();
  }
}

function checkDocuments(documentsDir) {
  const errors = [];
  const psl = parsePublicSuffixList(readFileSync(DEFAULT_PSL_PATH, "utf-8"));
  const entries = readdirSync(documentsDir, { withFileTypes: true }).sort((a, b) =>
    a.name.localeCompare(b.name),
  );

  let hasGuide = false;
  const docFiles = [];
  for (const entry of entries) {
    if (entry.name === "fixtures" && entry.isDirectory()) continue;
    if (entry.name === "FORMAT.md" && entry.isFile()) {
      hasGuide = true;
      continue;
    }
    if (entry.isFile() && extname(entry.name) === ".json") {
      docFiles.push(entry.name);
      continue;
    }
    errors.push(`SITE-02: documents/${entry.name}: unexpected file or directory in documents/`);
  }

  if (!hasGuide) {
    errors.push("SITE-02: documents/FORMAT.md: missing required format guide");
  }
  if (docFiles.length === 0) {
    errors.push("SITE-02: documents/: must contain at least one validated .json document");
  }

  const fixturesDir = join(documentsDir, "fixtures");
  const expectedFixtures = new Set();

  for (const fileName of docFiles) {
    const slug = basename(fileName, ".json");
    const docLabel = `documents/${fileName}`;
    const rawBytes = new Uint8Array(readFileSync(join(documentsDir, fileName)));
    const validation = validateSiteDocument(rawBytes, psl);
    if (!validation.ok) {
      errors.push(
        `SITE-02: ${docLabel}: validation refused field '${validation.error.field}' limit '${validation.error.limit}': ${validation.error.message}`,
      );
      continue;
    }

    const fixtureName = `${slug}.html`;
    expectedFixtures.add(fixtureName);
    const fixturePath = join(fixturesDir, fixtureName);
    if (!existsSync(fixturePath) || !statSync(fixturePath).isFile()) {
      errors.push(
        `SITE-02: ${docLabel}: missing synthetic fixture page documents/fixtures/${fixtureName}`,
      );
      continue;
    }

    const html = readFileSync(fixturePath, "utf-8");
    const perRuleCounts = extractRuleItemCounts(html, validation.document);
    for (let i = 0; i < perRuleCounts.length; i += 1) {
      if (perRuleCounts[i] < 1) {
        errors.push(
          `SITE-02: ${docLabel}: items[${i}] extracted 0 items from documents/fixtures/${fixtureName}`,
        );
      }
    }
  }

  if (existsSync(fixturesDir) && statSync(fixturesDir).isDirectory()) {
    for (const fixtureEntry of readdirSync(fixturesDir, { withFileTypes: true }).sort((a, b) =>
      a.name.localeCompare(b.name),
    )) {
      if (!fixtureEntry.isFile() || !expectedFixtures.has(fixtureEntry.name)) {
        errors.push(
          `SITE-02: documents/fixtures/${fixtureEntry.name}: orphan fixture with no matching validated document`,
        );
      }
    }
  }

  return { errors, checked: docFiles.length };
}

try {
  const { documentsDir } = parseArgs(process.argv.slice(2));
  const { errors, checked } = checkDocuments(documentsDir);
  if (errors.length > 0) {
    for (const err of errors) {
      process.stderr.write(`${err}\n`);
    }
    process.exit(1);
  }
  process.stdout.write(`check-documents: PASS (${checked} document(s) validated)\n`);
} catch (err) {
  process.stderr.write(
    `SITE-02: check-documents failed: ${err instanceof Error ? err.message : String(err)}\n`,
  );
  process.exit(1);
}
