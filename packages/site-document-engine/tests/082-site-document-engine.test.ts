import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Window } from "happy-dom";
import { describe, expect, it, vi } from "vitest";
import { EXTRACTION_BOUNDS, type SiteId, type SitePlugin } from "@unpolar/sites-contract";
import { parsePublicSuffixList, validateSiteDocument } from "@unpolar/sites-contract/site-document";
import { createSiteDocumentEngine } from "../src/index.js";

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");
const PSL = parsePublicSuffixList(
  readFileSync(join(REPO_ROOT, "packages/contract/data/public_suffix_list.dat"), "utf-8"),
);
const EXAMPLE_DOC_RAW = readFileSync(join(REPO_ROOT, "documents/example-forum.json"), "utf-8");
const EXAMPLE_HTML = readFileSync(
  join(REPO_ROOT, "documents/fixtures/example-forum.html"),
  "utf-8",
);
const CONFORMANCE_REFUSALS = JSON.parse(
  readFileSync(join(REPO_ROOT, "packages/contract/conformance/refusals.json"), "utf-8"),
) as {
  readonly refusals: readonly {
    readonly id: string;
    readonly expectedField: string;
    readonly expectedLimit: string;
    readonly raw?: string;
    readonly rawBytes?: readonly number[];
    readonly document?: unknown;
  }[];
};

const TEST_SITE_ID = "imported-deadbeef" as SiteId;

function makeDocument(html: string): Document {
  const win = new Window();
  win.document.write(html);
  return win.document as unknown as Document;
}

function materializeRefusalInput(entry: {
  readonly id: string;
  readonly raw?: string;
  readonly rawBytes?: readonly number[];
  readonly document?: unknown;
}): string | Uint8Array {
  if (entry.rawBytes !== undefined) {
    return new Uint8Array(entry.rawBytes);
  }
  if (entry.raw !== undefined) {
    return entry.raw;
  }
  if (entry.document !== undefined) {
    return JSON.stringify(entry.document);
  }
  throw new Error(`Refusal fixture '${entry.id}' has no raw/rawBytes/document payload`);
}

describe("082 site-document-engine SitePlugin implementation", () => {
  it("@task-082 @REQ-IMPORTED-SITES B1 extracts ordered text selectors joined with one newline and assigns unique identities", () => {
    const engine = createSiteDocumentEngine(EXAMPLE_DOC_RAW, TEST_SITE_ID, PSL);
    expect(engine.ok).toBe(true);
    if (!engine.ok) return;

    const plugin: SitePlugin = engine.plugin;
    const doc = makeDocument(EXAMPLE_HTML);
    expect(plugin.matchesPage(new URL("https://forum.example.com/latest"), doc)).toEqual({
      kind: "Supported",
      view: "imported",
    });
    expect(plugin.matchesPage(new URL("https://other.example.org/"), doc)).toEqual({
      kind: "Unsupported",
    });

    const discovered = plugin.discoverItems(doc, doc);
    expect(discovered.kind).toBe("Items");
    if (discovered.kind !== "Items") return;
    expect(discovered.items.length).toBeGreaterThanOrEqual(2);

    const ids = new Set<string>();
    for (const item of discovered.items) {
      const extracted = plugin.extractText(item, EXTRACTION_BOUNDS);
      expect(extracted.kind).toBe("Extracted");
      if (extracted.kind === "Extracted") {
        expect(extracted.text.length).toBeGreaterThan(0);
      }
      const idRes = plugin.identifyItem(item, doc);
      expect(idRes.kind).toBe("Identity");
      if (idRes.kind === "Identity") {
        ids.add(idRes.identity.itemId);
      }
      const snap = plugin.snapshotItem(item, doc, EXTRACTION_BOUNDS);
      expect(snap.kind).toBe("Snapshot");
      const anchors = plugin.presentationAnchors(item);
      expect(anchors).toEqual({
        kind: "Anchors",
        anchors: { dimTarget: item, controlAnchor: item },
      });
    }
    expect(ids.size).toBe(discovered.items.length);

    const twoSelectorDoc = makeDocument(
      '<article class="thread" id="t1"><h2 class="thread-title">Title One</h2><div class="thread-excerpt">Body One</div></article>' +
        '<li class="comment" id="c1"><div class="comment-body">Comment One</div></li>',
    );
    const twoDisc = plugin.discoverItems(twoSelectorDoc, twoSelectorDoc);
    expect(twoDisc.kind).toBe("Items");
    if (twoDisc.kind !== "Items") return;
    const first = twoDisc.items[0];
    expect(first).toBeDefined();
    if (first !== undefined) {
      expect(plugin.extractText(first, EXTRACTION_BOUNDS)).toMatchObject({
        kind: "Extracted",
        text: "Title One\nBody One",
      });
    }
  });

  it("@task-082 @REQ-IMPORTED-SITES B2 bounds extracted text to item_text_byte_cap (2400 UTF-8 bytes / 1200 chars)", () => {
    const engine = createSiteDocumentEngine(EXAMPLE_DOC_RAW, TEST_SITE_ID, PSL);
    expect(engine.ok).toBe(true);
    if (!engine.ok) return;

    const longPolish = "Zażółć gęślą jaźń ".repeat(300);
    const doc = makeDocument(
      `<article class="thread"><h2 class="thread-title">${longPolish}</h2><div class="thread-excerpt">Tail</div></article>` +
        `<li class="comment"><div class="comment-body">Short</div></li>`,
    );
    const discovered = engine.plugin.discoverItems(doc, doc);
    expect(discovered.kind).toBe("Items");
    if (discovered.kind !== "Items") return;

    const first = discovered.items[0];
    expect(first).toBeDefined();
    if (first === undefined) return;
    const textRes = engine.plugin.extractText(first, EXTRACTION_BOUNDS);
    expect(textRes.kind).toBe("Extracted");
    if (textRes.kind === "Extracted") {
      expect(textRes.charCount).toBeLessThanOrEqual(EXTRACTION_BOUNDS.maxChars);
      expect(textRes.utf8ByteCount).toBeLessThanOrEqual(EXTRACTION_BOUNDS.maxUtf8Bytes);
      expect(Buffer.byteLength(textRes.text, "utf8")).toBe(textRes.utf8ByteCount);
      expect(textRes.truncated).toBe(true);
    }
  });

  it("@task-082 @REQ-IMPORTED-SITES B3 PERF-06 worst allowed document (8 rules x 4 text selectors) over 200-item feed makes exactly 40 queries per pass", () => {
    const rules = Array.from({ length: 8 }, (_, idx) => ({
      container: `article.rule-${String(idx)}`,
      text: [
        `span.t0-${String(idx)}`,
        `span.t1-${String(idx)}`,
        `span.t2-${String(idx)}`,
        `span.t3-${String(idx)}`,
      ],
    }));
    const worstDocRaw = JSON.stringify({
      format: 1,
      name: "Worst Case Feed",
      matches: ["https://feed.example.com/*"],
      items: rules,
    });
    const engine = createSiteDocumentEngine(worstDocRaw, TEST_SITE_ID, PSL);
    expect(engine.ok).toBe(true);
    if (!engine.ok) return;

    const htmlChunks: string[] = [];
    for (let i = 0; i < 200; i += 1) {
      const r = i % 8;
      htmlChunks.push(
        `<article class="rule-${String(r)}" id="item-${String(i)}">` +
          `<span class="t0-${String(r)}">A${String(i)}</span>` +
          `<span class="t1-${String(r)}">B${String(i)}</span>` +
          `<span class="t2-${String(r)}">C${String(i)}</span>` +
          `<span class="t3-${String(r)}">D${String(i)}</span>` +
          `</article>`,
      );
    }
    const doc = makeDocument(`<main>${htmlChunks.join("")}</main>`);

    const querySpy = vi.spyOn(doc, "querySelectorAll");
    const discovered = engine.plugin.discoverItems(doc, doc);
    expect(discovered.kind).toBe("Items");
    expect(querySpy).toHaveBeenCalledTimes(40);
    if (discovered.kind !== "Items") return;
    expect(discovered.items).toHaveLength(200);

    for (const item of discovered.items) {
      const res = engine.plugin.extractText(item, EXTRACTION_BOUNDS);
      expect(res.kind).toBe("Extracted");
      if (res.kind === "Extracted") {
        expect(res.utf8ByteCount).toBeLessThanOrEqual(EXTRACTION_BOUNDS.maxUtf8Bytes);
      }
    }
    expect(querySpy).toHaveBeenCalledTimes(40);
  });

  it("@task-082 @REQ-IMPORTED-SITES B4 reports Degraded when a rule matches no element or an element has empty text", () => {
    const engine = createSiteDocumentEngine(EXAMPLE_DOC_RAW, TEST_SITE_ID, PSL);
    expect(engine.ok).toBe(true);
    if (!engine.ok) return;

    const missingSecondRuleDoc = makeDocument(
      '<article class="thread"><h2 class="thread-title">Only thread</h2></article>',
    );
    expect(engine.plugin.discoverItems(missingSecondRuleDoc, missingSecondRuleDoc)).toEqual({
      kind: "Degraded",
      reason: "missingItemContainers",
    });

    const emptyTextDoc = makeDocument(
      '<article class="thread"><h2 class="thread-title">   </h2><div class="thread-excerpt"></div></article>' +
        '<li class="comment"><div class="comment-body">Ok</div></li>',
    );
    expect(engine.plugin.discoverItems(emptyTextDoc, emptyTextDoc)).toEqual({
      kind: "Degraded",
      reason: "missingItemContainers",
    });
  });

  it("@task-082 @REQ-IMPORTED-SITES B5 & A3 re-validates via task 080 validator and refuses every conformance refusal with identical field and limit before any DOM query", () => {
    expect(CONFORMANCE_REFUSALS.refusals.length).toBeGreaterThan(0);
    for (const refusal of CONFORMANCE_REFUSALS.refusals) {
      const payload = materializeRefusalInput(refusal);
      const validatorRes = validateSiteDocument(payload, PSL);
      const engineRes = createSiteDocumentEngine(payload, TEST_SITE_ID, PSL);
      expect(validatorRes.ok, `Expected refusal for ${refusal.id}`).toBe(false);
      expect(engineRes.ok, `Expected engine refusal for ${refusal.id}`).toBe(false);
      if (!validatorRes.ok && !engineRes.ok) {
        expect(engineRes.error.field).toBe(validatorRes.error.field);
        expect(engineRes.error.limit).toBe(validatorRes.error.limit);
        expect(engineRes.error.field).toBe(refusal.expectedField);
        expect(engineRes.error.limit).toBe(refusal.expectedLimit);
      }
    }
  });

  it("@task-082 @REQ-IMPORTED-SITES A1, A2, & A4 passes SITE-02/PURE-01 purity check and performs zero network or storage calls", () => {
    const purityRes = spawnSync(
      "python3",
      ["tools/sites", "check-purity", "--file", "packages/site-document-engine/src/index.ts"],
      { cwd: REPO_ROOT, encoding: "utf-8" },
    );
    expect(purityRes.status, purityRes.stderr).toBe(0);

    let boundaryCalls = 0;
    const origFetch = globalThis.fetch;
    globalThis.fetch = () => {
      boundaryCalls += 1;
      throw new Error("Unexpected network call");
    };

    try {
      const engine = createSiteDocumentEngine(EXAMPLE_DOC_RAW, TEST_SITE_ID, PSL);
      expect(engine.ok).toBe(true);
      if (!engine.ok) return;
      const doc = makeDocument(EXAMPLE_HTML);
      const discovered = engine.plugin.discoverItems(doc, doc);
      expect(discovered.kind).toBe("Items");
      if (discovered.kind === "Items") {
        for (const item of discovered.items) {
          engine.plugin.extractText(item, EXTRACTION_BOUNDS);
          engine.plugin.snapshotItem(item, doc, EXTRACTION_BOUNDS);
        }
      }
      expect(boundaryCalls).toBe(0);
    } finally {
      globalThis.fetch = origFetch;
    }
  });

  it("@task-082 @REQ-IMPORTED-SITES P1/P2 regressions: live DOM mutation and appendChild bump revision, nested containers preserve text without duplication, and CSS-invalid leading-digit selector degrades safely", () => {
    const simpleDoc = JSON.stringify({
      format: 1,
      name: "Nested Feed",
      matches: ["https://nested.example.com/*"],
      items: [{ container: "article", text: ["div.body"] }],
    });
    const engine = createSiteDocumentEngine(simpleDoc, TEST_SITE_ID, PSL);
    expect(engine.ok).toBe(true);
    if (!engine.ok) return;

    const mutDoc = makeDocument('<article id="a1"><div class="body">first</div></article>');
    const mutDisc = engine.plugin.discoverItems(mutDoc, mutDoc);
    expect(mutDisc.kind).toBe("Items");
    if (mutDisc.kind !== "Items") return;
    const item = mutDisc.items[0];
    expect(item).toBeDefined();
    if (item === undefined) return;
    expect(engine.plugin.identifyItem(item, mutDoc)).toMatchObject({
      kind: "Identity",
      identity: { contentRevision: "r1" },
    });

    const bodyNode = item.querySelector("div.body");
    if (bodyNode !== null) {
      bodyNode.textContent = "second";
    }
    expect(engine.plugin.identifyItem(item, mutDoc)).toMatchObject({
      kind: "Identity",
      identity: { contentRevision: "r2" },
    });
    expect(engine.plugin.snapshotItem(item, mutDoc, EXTRACTION_BOUNDS)).toMatchObject({
      kind: "Snapshot",
      snapshot: { contentRevision: "r2", extraction: { kind: "Extracted", text: "second" } },
    });

    const extraBody = mutDoc.createElement("div");
    extraBody.setAttribute("class", "body");
    extraBody.textContent = "more";
    item.appendChild(extraBody);
    expect(engine.plugin.identifyItem(item, mutDoc)).toMatchObject({
      kind: "Identity",
      identity: { contentRevision: "r3" },
    });
    expect(engine.plugin.snapshotItem(item, mutDoc, EXTRACTION_BOUNDS)).toMatchObject({
      kind: "Snapshot",
      snapshot: { contentRevision: "r3", extraction: { kind: "Extracted", text: "second more" } },
    });

    const nestedDoc = makeDocument(
      '<article id="outer"><div class="body">A<div class="body">B</div></div><article id="inner"><div class="body">inner</div></article></article>',
    );
    const nestedDisc = engine.plugin.discoverItems(nestedDoc, nestedDoc);
    expect(nestedDisc.kind).toBe("Items");
    if (nestedDisc.kind !== "Items") return;
    expect(nestedDisc.items).toHaveLength(2);
    const outerItem = nestedDisc.items[0];
    const innerItem = nestedDisc.items[1];
    expect(outerItem).toBeDefined();
    expect(innerItem).toBeDefined();
    if (outerItem === undefined || innerItem === undefined) return;
    expect(engine.plugin.extractText(outerItem, EXTRACTION_BOUNDS)).toMatchObject({
      kind: "Extracted",
      text: "AB inner",
    });
    expect(engine.plugin.extractText(innerItem, EXTRACTION_BOUNDS)).toMatchObject({
      kind: "Extracted",
      text: "inner",
    });

    const digitSelDoc = JSON.stringify({
      format: 1,
      name: "Digit Selector",
      matches: ["https://digit.example.com/*"],
      items: [{ container: ".1abc", text: ["p"] }],
    });
    const digitEngine = createSiteDocumentEngine(digitSelDoc, TEST_SITE_ID, PSL);
    expect(digitEngine.ok).toBe(true);
    if (!digitEngine.ok) return;
    const anyDoc = makeDocument("<article><p>text</p></article>");
    expect(digitEngine.plugin.discoverItems(anyDoc, anyDoc)).toEqual({
      kind: "Degraded",
      reason: "unsupportedMarkup",
    });
  });
});
