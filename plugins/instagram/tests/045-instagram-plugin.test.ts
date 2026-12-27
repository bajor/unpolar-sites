// @vitest-environment happy-dom
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { EXTRACTION_BOUNDS, type PluginManifest } from "@unpolar/sites-contract";
import { describe, expect, it } from "vitest";
import { createInstagramPlugin, instagramPlugin } from "../src/index.js";

const PLUGIN_DIR = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const REPO_ROOT = resolve(PLUGIN_DIR, "../..");
const FIXTURES_DIR = join(PLUGIN_DIR, "fixtures");

function loadFixtureDocument(fileName: string): Document {
  const html = readFileSync(join(FIXTURES_DIR, fileName), "utf-8");
  return new DOMParser().parseFromString(html, "text/html");
}

function requireElement(doc: Document, selector: string): Element {
  const element = doc.querySelector(selector);
  if (element === null) {
    throw new Error(`Missing fixture element: ${selector}`);
  }
  return element;
}

describe("045 Instagram SitePlugin caption extraction, identity, and anchors", () => {
  it("@task-045 @REQ-SITE-CHOICE B1 extracts Home feed, reel card, and h1 permalink captions without cross-post bleed", () => {
    const plugin = createInstagramPlugin();
    const feedDoc = loadFixtureDocument("en-feed.html");
    const discovered = plugin.discoverItems(feedDoc, feedDoc);
    expect(discovered.kind).toBe("Items");
    if (discovered.kind !== "Items") return;

    expect(discovered.items.map((el) => el.id)).toEqual([
      "ig-standard-post",
      "ig-carousel-post",
      "ig-reel-card",
      "ig-sponsored-ephemeral",
      "ig-photo-only",
      "ig-whitespace-only",
    ]);

    expect(
      plugin.extractText(requireElement(feedDoc, "#ig-standard-post"), EXTRACTION_BOUNDS),
    ).toMatchObject({
      kind: "Extracted",
      text: "Morning synthetic caption with #coffee",
    });

    const reelSnap = plugin.snapshotItem(
      requireElement(feedDoc, "#ig-reel-card"),
      feedDoc,
      EXTRACTION_BOUNDS,
    );
    expect(reelSnap.kind).toBe("Snapshot");
    if (reelSnap.kind === "Snapshot") {
      expect(reelSnap.snapshot.ephemeral).toBe(false);
      expect(reelSnap.snapshot.itemId).toContain(":reel:REEL001:");
      expect(reelSnap.snapshot.extraction).toMatchObject({
        kind: "Extracted",
        text: "Short reel caption text",
      });
    }

    const permDoc = loadFixtureDocument("permalink-post.html");
    expect(
      plugin.extractText(requireElement(permDoc, "#ig-permalink-post"), EXTRACTION_BOUNDS),
    ).toMatchObject({
      kind: "Extracted",
      text: "Single permalink post caption rendered in h1",
    });
  });

  it("@task-045 @REQ-SITE-CHOICE B2 excludes author, handle, timestamp, engagement, comments, and EN/PL carousel controls", () => {
    const plugin = createInstagramPlugin();

    const enDoc = loadFixtureDocument("en-feed.html");
    const standard = plugin.extractText(
      requireElement(enDoc, "#ig-standard-post"),
      EXTRACTION_BOUNDS,
    );
    expect(standard.kind).toBe("Extracted");
    if (standard.kind === "Extracted") {
      for (const forbidden of [
        "synthetic_creator",
        "128 likes",
        "Neighboring comment",
        "reply_person",
        "2h",
        "Like",
      ]) {
        expect(standard.text).not.toContain(forbidden);
      }
    }

    const enCarousel = plugin.extractText(
      requireElement(enDoc, "#ig-carousel-post"),
      EXTRACTION_BOUNDS,
    );
    expect(enCarousel).toMatchObject({
      kind: "Extracted",
      text: "Carousel travel summary without controls",
    });

    const plDoc = loadFixtureDocument("pl-feed.html");
    const plCarousel = plugin.extractText(
      requireElement(plDoc, "#ig-pl-carousel"),
      EXTRACTION_BOUNDS,
    );
    expect(plCarousel.kind).toBe("Extracted");
    if (plCarousel.kind === "Extracted") {
      expect(plCarousel.text).toBe("Zażółć gęślą jaźń — polski opis zdjęcia");
      for (const forbidden of [
        "kasia_przyklad",
        "1/5",
        "Wstecz",
        "Dalej",
        "Dźwięk",
        "więcej",
        "54 polubienia",
        "12 min",
      ]) {
        expect(plCarousel.text).not.toContain(forbidden);
      }
    }
  });

  it("@task-045 @REQ-SITE-CHOICE B3 bounds extracted captions to 1200 chars and 2400 UTF-8 bytes including multi-byte Unicode", () => {
    const plugin = createInstagramPlugin();
    const doc = loadFixtureDocument("en-feed.html");
    const captionSpan = requireElement(doc, '#ig-standard-post span[dir="auto"]');

    captionSpan.textContent = "b".repeat(2500);
    const asciiResult = plugin.extractText(
      requireElement(doc, "#ig-standard-post"),
      EXTRACTION_BOUNDS,
    );
    expect(asciiResult.kind).toBe("Extracted");
    if (asciiResult.kind === "Extracted") {
      expect(asciiResult.charCount).toBe(1200);
      expect(asciiResult.utf8ByteCount).toBe(1200);
      expect(asciiResult.truncated).toBe(true);
    }

    captionSpan.textContent = "ą".repeat(1500);
    const plResult = plugin.extractText(
      requireElement(doc, "#ig-standard-post"),
      EXTRACTION_BOUNDS,
    );
    expect(plResult.kind).toBe("Extracted");
    if (plResult.kind === "Extracted") {
      expect(plResult.charCount).toBe(1200);
      expect(plResult.utf8ByteCount).toBe(2400);
      expect(Buffer.byteLength(plResult.text, "utf8")).toBe(2400);
      expect(plResult.truncated).toBe(true);
    }
  });

  it("@task-045 @REQ-SITE-CHOICE B4 separates EmptyText for captionless media or zero-width captions from Degraded structure", () => {
    const plugin = createInstagramPlugin();

    const feedDoc = loadFixtureDocument("en-feed.html");
    expect(
      plugin.extractText(requireElement(feedDoc, "#ig-photo-only"), EXTRACTION_BOUNDS),
    ).toEqual({ kind: "EmptyText" });
    expect(
      plugin.extractText(requireElement(feedDoc, "#ig-whitespace-only"), EXTRACTION_BOUNDS),
    ).toEqual({ kind: "EmptyText" });

    const malformedDoc = loadFixtureDocument("malformed.html");
    expect(
      plugin.extractText(
        requireElement(malformedDoc, "#ig-missing-representation"),
        EXTRACTION_BOUNDS,
      ),
    ).toEqual({ kind: "Degraded", reason: "unsupportedMarkup" });
    expect(
      plugin.extractText(
        requireElement(malformedDoc, "#ig-ambiguous-representation"),
        EXTRACTION_BOUNDS,
      ),
    ).toEqual({ kind: "Degraded", reason: "ambiguousStructure" });
    expect(
      plugin.extractText(requireElement(malformedDoc, "#ig-not-an-article"), EXTRACTION_BOUNDS),
    ).toEqual({ kind: "Degraded", reason: "unsupportedMarkup" });

    const emptyDoc = new DOMParser().parseFromString("<html><body></body></html>", "text/html");
    expect(plugin.discoverItems(emptyDoc, emptyDoc)).toEqual({
      kind: "Degraded",
      reason: "missingFeedRoot",
    });
  });

  it("@task-045 @REQ-SITE-CHOICE B5 bumps contentRevision on caption edit and resets identity on recycled permalink and sponsored nodes", () => {
    const plugin = createInstagramPlugin();
    const doc = loadFixtureDocument("en-feed.html");
    const post = requireElement(doc, "#ig-standard-post");

    const before = plugin.snapshotItem(post, doc, EXTRACTION_BOUNDS);
    expect(before.kind).toBe("Snapshot");
    if (before.kind !== "Snapshot") return;

    const captionSpan = requireElement(doc, '#ig-standard-post span[dir="auto"]');
    captionSpan.textContent = "Edited Instagram caption text";
    const afterEdit = plugin.snapshotItem(post, doc, EXTRACTION_BOUNDS);
    expect(afterEdit.kind).toBe("Snapshot");
    if (afterEdit.kind !== "Snapshot") return;
    expect(afterEdit.snapshot.itemId).toBe(before.snapshot.itemId);
    expect(afterEdit.snapshot.contentRevision).not.toBe(before.snapshot.contentRevision);

    // Recycle the same DOM element for a neighboring permalink post.
    for (const link of post.querySelectorAll('a[href*="/p/SYNTH001"]')) {
      link.setAttribute("href", "/p/SYNTH999/");
    }
    captionSpan.textContent = "Neighboring Instagram post";
    const afterRecycle = plugin.snapshotItem(post, doc, EXTRACTION_BOUNDS);
    expect(afterRecycle.kind).toBe("Snapshot");
    if (afterRecycle.kind !== "Snapshot") return;
    expect(afterRecycle.snapshot.itemId).not.toBe(before.snapshot.itemId);
    expect(afterRecycle.snapshot.contentRevision).toBe("r1");

    // Recycle a permalink-less sponsored card by swapping its media/card signature.
    const adCard = requireElement(doc, "#ig-sponsored-ephemeral");
    const adBefore = plugin.snapshotItem(adCard, doc, EXTRACTION_BOUNDS);
    expect(adBefore.kind).toBe("Snapshot");
    if (adBefore.kind !== "Snapshot") return;
    expect(adBefore.snapshot.ephemeral).toBe(true);

    adCard.setAttribute("data-ad-id", "ad-slot-2");
    const adImg = requireElement(doc, "#ig-sponsored-ephemeral img");
    adImg.setAttribute("src", "https://media.example.invalid/ad-banner-2.jpg");
    adImg.setAttribute("data-media-id", "ad-m2");
    const adAfterSwap = plugin.snapshotItem(adCard, doc, EXTRACTION_BOUNDS);
    expect(adAfterSwap.kind).toBe("Snapshot");
    if (adAfterSwap.kind !== "Snapshot") return;
    expect(adAfterSwap.snapshot.ephemeral).toBe(true);
    expect(adAfterSwap.snapshot.itemId).not.toBe(adBefore.snapshot.itemId);
    expect(adAfterSwap.snapshot.contentRevision).toBe("r1");
  });

  it("@task-045 @REQ-SITE-CHOICE B6 returns presentation anchors without adding custom DOM elements or UI controls", () => {
    const plugin = createInstagramPlugin();
    const doc = loadFixtureDocument("en-feed.html");
    const post = requireElement(doc, "#ig-standard-post");
    const htmlBefore = doc.body.innerHTML;

    const result = plugin.presentationAnchors(post);
    expect(result.kind).toBe("Anchors");
    if (result.kind === "Anchors") {
      expect(result.anchors.dimTarget).toBe(post);
      expect(result.anchors.controlAnchor).toBe(post);
    }
    expect(doc.body.innerHTML).toBe(htmlBefore);
  });

  it("@task-045 @REQ-SITE-CHOICE B7 preserves ephemeral WeakMap itemId with new contentRevision across EN/PL more expansion for REQ-REVEAL-PRECEDENCE", () => {
    const plugin = createInstagramPlugin();
    const revealedItemIds = new Set<string>();

    for (const [fixtureFile, selector, expandedText] of [
      [
        "en-feed.html",
        "#ig-sponsored-ephemeral",
        "Sponsored teaser preview expanded with full caption copy",
      ],
      [
        "pl-feed.html",
        "#ig-pl-sponsored",
        "Krótki opis oferty promowanej rozwinięty o pełne szczegóły",
      ],
    ] as const) {
      const doc = loadFixtureDocument(fixtureFile);
      const card = requireElement(doc, selector);
      const before = plugin.snapshotItem(card, doc, EXTRACTION_BOUNDS);
      expect(before.kind).toBe("Snapshot");
      if (before.kind !== "Snapshot") return;
      expect(before.snapshot.ephemeral).toBe(true);

      revealedItemIds.add(before.snapshot.itemId);

      const captionSpan = card.querySelector(".caption-body");
      if (captionSpan !== null) {
        captionSpan.textContent = expandedText;
      }
      card.querySelector("div.x1pi30zi button")?.remove();

      const after = plugin.snapshotItem(card, doc, EXTRACTION_BOUNDS);
      expect(after.kind).toBe("Snapshot");
      if (after.kind !== "Snapshot") return;
      expect(after.snapshot.ephemeral).toBe(true);
      expect(after.snapshot.itemId).toBe(before.snapshot.itemId);
      expect(after.snapshot.contentRevision).not.toBe(before.snapshot.contentRevision);
      expect(after.snapshot.extraction).toMatchObject({ kind: "Extracted", text: expandedText });
      expect(revealedItemIds.has(after.snapshot.itemId)).toBe(true);
    }
  });

  it("@task-045 @REQ-SITE-CHOICE B7 returns Idle on non-feed routes, profile grids, and login walls while supporting Home and permalinks", () => {
    const plugin = createInstagramPlugin();
    const feedDoc = loadFixtureDocument("en-feed.html");

    for (const idleUrl of [
      "https://www.instagram.com/accounts/login/",
      "https://www.instagram.com/direct/inbox/",
      "https://www.instagram.com/explore/",
      "https://www.instagram.com/reels/",
      "https://www.instagram.com/reels/audio/",
      "https://www.instagram.com/stories/synthetic_creator/123/",
      "https://www.instagram.com/synthetic_creator/",
      "https://www.instagram.com/synthetic_creator/tagged/",
    ]) {
      expect(plugin.matchesPage(new URL(idleUrl), feedDoc)).toEqual({ kind: "Idle" });
    }

    const loginDoc = loadFixtureDocument("logged-out.html");
    expect(plugin.matchesPage(new URL("https://www.instagram.com/"), loginDoc)).toEqual({
      kind: "Idle",
    });

    for (const supportedUrl of [
      "https://www.instagram.com/",
      "https://instagram.com/",
      "https://www.instagram.com/p/SYNTH001/",
      "https://www.instagram.com/reel/REEL001/",
      "https://www.instagram.com/synthetic_creator/p/SYNTH001/",
      "https://www.instagram.com/synthetic_creator/reel/REEL001/",
    ]) {
      expect(plugin.matchesPage(new URL(supportedUrl), feedDoc).kind).toBe("Supported");
    }

    expect(plugin.matchesPage(new URL("https://example.invalid/"), feedDoc)).toEqual({
      kind: "Unsupported",
    });
  });

  it("@task-045 @REQ-SITE-CHOICE A1 passes PURE-01 and DEP-01 purity checks for plugins/instagram/src", () => {
    const sourceFiles = [
      "src/index.ts",
      "src/manifest.ts",
      "src/bounds-walker.ts",
      "src/extraction.ts",
      "src/identity.ts",
    ].flatMap((rel) => ["--file", join(PLUGIN_DIR, rel)]);
    const res = spawnSync(
      "python3",
      [join(REPO_ROOT, "tools/sites"), "check-purity", ...sourceFiles],
      {
        cwd: REPO_ROOT,
        encoding: "utf-8",
      },
    );
    expect(res.status, res.stderr).toBe(0);
  });

  it("@task-045 @REQ-SITE-CHOICE A2 validates plugins/instagram/plugin.json against SITE-01 and matches runtime manifest", () => {
    const manifestPath = join(PLUGIN_DIR, "plugin.json");
    const res = spawnSync(
      "python3",
      [join(REPO_ROOT, "tools/sites"), "check-plugins", "--manifest", manifestPath],
      { cwd: REPO_ROOT, encoding: "utf-8" },
    );
    expect(res.status, res.stderr).toBe(0);

    const diskManifest = JSON.parse(readFileSync(manifestPath, "utf-8")) as PluginManifest;
    expect(instagramPlugin.manifest).toEqual(diskManifest);
  });

  it("@task-045 @REQ-SITE-CHOICE A3 assigns distinct session itemIds to identical-caption cards at different feed placements", () => {
    const plugin = createInstagramPlugin();
    const doc = loadFixtureDocument("en-feed.html");
    const firstCard = requireElement(doc, "#ig-sponsored-ephemeral");
    const clonedCard = firstCard.cloneNode(true) as Element;
    clonedCard.id = "ig-sponsored-ephemeral-clone";
    doc.querySelector("main")?.appendChild(clonedCard);

    const firstSnap = plugin.snapshotItem(firstCard, doc, EXTRACTION_BOUNDS);
    const secondSnap = plugin.snapshotItem(clonedCard, doc, EXTRACTION_BOUNDS);
    expect(firstSnap.kind).toBe("Snapshot");
    expect(secondSnap.kind).toBe("Snapshot");
    if (firstSnap.kind !== "Snapshot" || secondSnap.kind !== "Snapshot") return;

    expect(firstSnap.snapshot.extraction).toEqual(secondSnap.snapshot.extraction);
    expect(firstSnap.snapshot.itemId).not.toBe(secondSnap.snapshot.itemId);
  });
});
