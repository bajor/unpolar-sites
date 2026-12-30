// @vitest-environment happy-dom
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { EXTRACTION_BOUNDS, type PluginManifest } from "@unpolar/sites-contract";
import * as fc from "fast-check";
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

  it("@task-045 @REQ-SITE-CHOICE B3 bounds extracted captions to 1200 chars and 2400 UTF-8 bytes including multi-byte Unicode", async () => {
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

    // Preserve interior ZWJ emoji sequences while trimming leading/trailing bidi and format marks.
    captionSpan.textContent = "\u200E\u200B Caption 👨‍👩‍👧 text \u200F\u200B";
    const zwjResult = plugin.extractText(
      requireElement(doc, "#ig-standard-post"),
      EXTRACTION_BOUNDS,
    );
    expect(zwjResult.kind).toBe("Extracted");
    if (zwjResult.kind === "Extracted") {
      expect(zwjResult.text).toBe("Caption 👨‍👩‍👧 text");
      expect(zwjResult.utf8ByteCount).toBe(Buffer.byteLength(zwjResult.text, "utf8"));
      expect(zwjResult.charCount).toBe(Array.from(zwjResult.text).length);
    }

    // PROP-01: arbitrary Unicode captions stay strictly within bounds with exact counts.
    const postEl = requireElement(doc, "#ig-standard-post");
    await fc.assert(
      fc.property(
        fc.string({ unit: "binary", maxLength: 2600 }),
        fc.integer({ min: 1, max: 1200 }),
        fc.integer({ min: 4, max: 2400 }),
        (rawCaption, maxChars, maxUtf8Bytes) => {
          captionSpan.textContent = rawCaption;
          const res = plugin.extractText(postEl, { maxChars, maxUtf8Bytes });
          if (res.kind === "Extracted") {
            expect(res.charCount).toBeLessThanOrEqual(maxChars);
            expect(res.utf8ByteCount).toBeLessThanOrEqual(maxUtf8Bytes);
            expect(Array.from(res.text).length).toBe(res.charCount);
            expect(Buffer.byteLength(res.text, "utf8")).toBe(res.utf8ByteCount);
          }
        },
      ),
      { numRuns: 75 },
    );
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

    const bidiCaption = requireElement(feedDoc, '#ig-whitespace-only span[dir="auto"]');
    bidiCaption.textContent = "\u200E\u200F \u061C\u180E";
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

    // Recycle a permalink-less <video> card with no data-ad-id/data-media-id when only blob/poster media swaps.
    const videoDoc = new DOMParser().parseFromString(
      '<html><body><main><article><div role="presentation"><video src="blob:https://www.instagram.com/vid-1" poster="https://media.example.invalid/poster-1.jpg"></video></div><div><span dir="auto">Video caption one</span></div></article></main></body></html>',
      "text/html",
    );
    const videoCard = requireElement(videoDoc, "article");
    const videoEl = requireElement(videoDoc, "video");
    const videoBefore = plugin.snapshotItem(videoCard, videoDoc, EXTRACTION_BOUNDS);
    expect(videoBefore.kind).toBe("Snapshot");
    if (videoBefore.kind !== "Snapshot") return;
    expect(videoBefore.snapshot.ephemeral).toBe(true);

    videoEl.setAttribute("src", "blob:https://www.instagram.com/vid-2");
    videoEl.setAttribute("poster", "https://media.example.invalid/poster-2.jpg");
    const videoAfterPosterSwap = plugin.snapshotItem(videoCard, videoDoc, EXTRACTION_BOUNDS);
    expect(videoAfterPosterSwap.kind).toBe("Snapshot");
    if (videoAfterPosterSwap.kind !== "Snapshot") return;
    expect(videoAfterPosterSwap.snapshot.itemId).not.toBe(videoBefore.snapshot.itemId);
    expect(videoAfterPosterSwap.snapshot.contentRevision).toBe("r1");

    videoEl.removeAttribute("poster");
    videoEl.setAttribute("src", "blob:https://www.instagram.com/vid-3");
    const videoBlobBefore = plugin.snapshotItem(videoCard, videoDoc, EXTRACTION_BOUNDS);
    videoEl.setAttribute("src", "blob:https://www.instagram.com/vid-4");
    const videoBlobAfter = plugin.snapshotItem(videoCard, videoDoc, EXTRACTION_BOUNDS);
    expect(videoBlobBefore.kind).toBe("Snapshot");
    expect(videoBlobAfter.kind).toBe("Snapshot");
    if (videoBlobBefore.kind !== "Snapshot" || videoBlobAfter.kind !== "Snapshot") return;
    expect(videoBlobAfter.snapshot.itemId).not.toBe(videoBlobBefore.snapshot.itemId);
    expect(videoBlobAfter.snapshot.contentRevision).toBe("r1");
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

    // Lazy-loaded image src/srcset hydration on a permalink-less sponsored card keeps the same EphemeralItemId.
    const lazyDoc = loadFixtureDocument("en-feed.html");
    const lazyCard = requireElement(lazyDoc, "#ig-sponsored-ephemeral");
    lazyCard.removeAttribute("data-ad-id");
    lazyCard.removeAttribute("id");
    const lazyImg = requireElement(lazyDoc, "article:nth-of-type(4) img");
    lazyImg.removeAttribute("data-media-id");
    lazyImg.setAttribute("src", "");
    const beforeLazy = plugin.snapshotItem(lazyCard, lazyDoc, EXTRACTION_BOUNDS);
    expect(beforeLazy.kind).toBe("Snapshot");
    if (beforeLazy.kind !== "Snapshot") return;
    lazyImg.setAttribute("src", "https://media.example.invalid/lazy-loaded.jpg");
    lazyImg.setAttribute("srcset", "https://media.example.invalid/lazy-loaded-2x.jpg 2x");
    const afterLazy = plugin.snapshotItem(lazyCard, lazyDoc, EXTRACTION_BOUNDS);
    expect(afterLazy.kind).toBe("Snapshot");
    if (afterLazy.kind !== "Snapshot") return;
    expect(afterLazy.snapshot.itemId).toBe(beforeLazy.snapshot.itemId);

    // Virtualized unmount and remount of a permalink post preserves itemId so manual reveal persists.
    const remountDoc = loadFixtureDocument("en-feed.html");
    const mainEl = requireElement(remountDoc, "main");
    const origPost = requireElement(remountDoc, "#ig-standard-post");
    const origSnap = plugin.snapshotItem(origPost, remountDoc, EXTRACTION_BOUNDS);
    expect(origSnap.kind).toBe("Snapshot");
    if (origSnap.kind !== "Snapshot") return;
    revealedItemIds.add(origSnap.snapshot.itemId);

    const remountedPost = origPost.cloneNode(true) as Element;
    origPost.remove();
    mainEl.appendChild(remountedPost);
    const remountSnap = plugin.snapshotItem(remountedPost, remountDoc, EXTRACTION_BOUNDS);
    expect(remountSnap.kind).toBe("Snapshot");
    if (remountSnap.kind !== "Snapshot") return;
    expect(remountSnap.snapshot.itemId).toBe(origSnap.snapshot.itemId);
    expect(revealedItemIds.has(remountSnap.snapshot.itemId)).toBe(true);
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
      "https://www.instagram.com/p/SYNTH001/comments/",
      "https://www.instagram.com/reel/REEL001/",
      "https://www.instagram.com/reel/REEL001/comments/",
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

  it("@task-045 @REQ-SITE-CHOICE B1 discovers live headerless Instagram Home feed articles", () => {
    const plugin = createInstagramPlugin();
    const enDoc = loadFixtureDocument("live-home-en.html");
    const discovered = plugin.discoverItems(enDoc, enDoc);
    expect(discovered.kind).toBe("Items");
    if (discovered.kind !== "Items") return;

    expect(discovered.items.map((el) => el.id)).toEqual([
      "ig-live-home-standard",
      "ig-live-home-truncated",
      "ig-live-home-captionless",
      "ig-live-home-ad",
    ]);
  });

  it.each([
    [
      "live-home-en.html",
      "#ig-live-home-standard",
      { kind: "Extracted", text: "Headerless live feed caption with #coffee" },
    ],
    [
      "live-home-en.html",
      "#ig-live-home-truncated",
      { kind: "Extracted", text: "Truncated live caption preview" },
    ],
    ["live-home-en.html", "#ig-live-home-captionless", { kind: "EmptyText" }],
    [
      "live-home-pl.html",
      "#ig-live-pl-post",
      { kind: "Extracted", text: "Zażółć gęślą jaźń — żywy układ mobilny i desktop" },
    ],
  ] as const)(
    "@task-045 @REQ-SITE-CHOICE B2 B4 extracts live headerless Instagram caption from %s %s",
    (fixture, selector, expected) => {
      const plugin = createInstagramPlugin();
      const doc = loadFixtureDocument(fixture);
      expect(plugin.extractText(requireElement(doc, selector), EXTRACTION_BOUNDS)).toMatchObject(
        expected,
      );
    },
  );

  it("@task-045 @REQ-SITE-CHOICE B2 isolates headerless Home caption from inline footer comment rows", () => {
    const plugin = createInstagramPlugin();
    const enDoc = loadFixtureDocument("live-home-en.html");
    const post = requireElement(enDoc, "#ig-live-home-standard");
    const footer = requireElement(enDoc, "#ig-live-home-standard section").parentElement;
    const inlineComment = enDoc.createElement("div");
    inlineComment.innerHTML =
      '<a href="/inline_commenter/">inline_commenter</a><a href="/p/LIVE001/c/18000000000000099/"><time>5m</time></a><span dir="auto">Inline footer comment body</span>';
    footer?.appendChild(inlineComment);

    expect(plugin.extractText(post, EXTRACTION_BOUNDS)).toMatchObject({
      kind: "Extracted",
      text: "Headerless live feed caption with #coffee",
    });
  });

  it("@task-045 @REQ-SITE-CHOICE B5 assigns canonical permalink ID to Polish headerless Home post", () => {
    const plugin = createInstagramPlugin();
    const plDoc = loadFixtureDocument("live-home-pl.html");
    const plId = plugin.identifyItem(requireElement(plDoc, "#ig-live-pl-post"), plDoc);
    expect(plId.kind).toBe("Identity");
    if (plId.kind === "Identity") {
      expect(plId.identity.ephemeral).toBe(false);
      expect(plId.identity.itemId).toContain(":p:LIVEPL1:");
    }
  });

  it("@task-045 @REQ-SITE-CHOICE B5 keeps headerless ad identity ephemeral even on permalink pages and ignores header avatar changes", () => {
    const plugin = createInstagramPlugin();
    const html = readFileSync(join(FIXTURES_DIR, "live-home-en.html"), "utf-8");
    const prevHref = window.location.href;
    document.body.innerHTML = "";
    try {
      window.history.replaceState(null, "", "/p/FOCAL01/");
      document.documentElement.innerHTML = html;
      const ad = requireElement(document, "#ig-live-home-ad");
      ad.removeAttribute("id");

      const adBefore = plugin.snapshotItem(ad, document, EXTRACTION_BOUNDS);
      expect(adBefore.kind).toBe("Snapshot");
      if (adBefore.kind !== "Snapshot") return;
      expect(adBefore.snapshot.ephemeral).toBe(true);
      expect(adBefore.snapshot.itemId).not.toContain("FOCAL01");

      ad.querySelector("img.header-avatar")?.setAttribute(
        "src",
        "https://media.example.invalid/ig-ad-av2.jpg",
      );
      expect(plugin.identifyItem(ad, document)).toEqual({
        kind: "Identity",
        identity: {
          itemId: adBefore.snapshot.itemId,
          contentRevision: adBefore.snapshot.contentRevision,
          ephemeral: true,
        },
      });

      ad.querySelector("img.ad-creative")?.setAttribute(
        "src",
        "https://media.example.invalid/ig-ad-creative2.jpg",
      );
      const adAfterSwap = plugin.snapshotItem(ad, document, EXTRACTION_BOUNDS);
      expect(adAfterSwap.kind).toBe("Snapshot");
      if (adAfterSwap.kind !== "Snapshot") return;
      expect(adAfterSwap.snapshot.itemId).not.toBe(adBefore.snapshot.itemId);
      expect(adAfterSwap.snapshot.contentRevision).toBe("r1");
    } finally {
      document.body.innerHTML = "";
      window.history.replaceState(null, "", prevHref);
    }
  });

  it("@task-045 @REQ-SITE-CHOICE B1 B5 selects verified focal live permalink card over prepended related cards and articles", () => {
    const plugin = createInstagramPlugin();
    const html = readFileSync(join(FIXTURES_DIR, "live-permalink.html"), "utf-8");
    const prevHref = window.location.href;
    document.body.innerHTML = "";
    try {
      window.history.replaceState(null, "", "/p/LIVEPERM1/");
      document.documentElement.innerHTML = html;

      const main = requireElement(document, "main");
      const prependedRelated = document.createElement("div");
      prependedRelated.id = "ig-related-div";
      prependedRelated.innerHTML =
        '<div><img src="https://media.example.invalid/rel-div.jpg" alt="" /></div><h1>Related card title</h1><section><button type="button">Like</button></section>';
      main.insertBefore(prependedRelated, main.firstElementChild);

      const relatedArticle = document.createElement("article");
      relatedArticle.id = "ig-related-article";
      relatedArticle.innerHTML =
        '<div><div><img src="https://media.example.invalid/rel.jpg" alt="" /></div></div>';
      main.appendChild(relatedArticle);

      const discovered = plugin.discoverItems(document, document);
      expect(discovered.kind).toBe("Items");
      if (discovered.kind !== "Items") return;
      expect(discovered.items.map((el) => el.id)).toEqual([
        "ig-live-permalink-card",
        "ig-related-article",
        "",
      ]);

      // Prepended non-focal card must not borrow the focal document URL shortcode.
      const relatedId = plugin.identifyItem(prependedRelated, document);
      expect(relatedId.kind).toBe("Identity");
      if (relatedId.kind === "Identity") {
        expect(relatedId.identity.ephemeral).toBe(true);
        expect(relatedId.identity.itemId).not.toContain("LIVEPERM1");
      }
    } finally {
      document.body.innerHTML = "";
      window.history.replaceState(null, "", prevHref);
    }
  });

  it("@task-045 @REQ-SITE-CHOICE B2 extracts live permalink caption even after an earlier linked non-caption timestamp", () => {
    const plugin = createInstagramPlugin();
    const html = readFileSync(join(FIXTURES_DIR, "live-permalink.html"), "utf-8");
    const prevHref = window.location.href;
    document.body.innerHTML = "";
    try {
      window.history.replaceState(null, "", "/p/LIVEPERM1/");
      document.documentElement.innerHTML = html;

      const card = requireElement(document, "#ig-live-permalink-card");
      const earlierTime = document.createElement("div");
      earlierTime.innerHTML =
        '<a href="/p/LIVEPERM1/"><time datetime="2026-12-30T08:00:00Z">2h</time></a>';
      card.insertBefore(earlierTime, card.firstElementChild);

      const captionTime = requireElement(document, '#ig-live-permalink-card span[dir="auto"] time');
      const timeWrap = document.createElement("a");
      timeWrap.setAttribute("href", "/p/LIVEPERM1/");
      captionTime.parentElement?.insertBefore(timeWrap, captionTime);
      timeWrap.appendChild(captionTime);

      const snap = plugin.snapshotItem(card, document, EXTRACTION_BOUNDS);
      expect(snap.kind).toBe("Snapshot");
      if (snap.kind !== "Snapshot") return;
      expect(snap.snapshot.itemId).toContain(":p:LIVEPERM1:");
      expect(snap.snapshot.extraction).toMatchObject({
        kind: "Extracted",
        text: "Live permalink caption without article or h1",
      });
    } finally {
      document.body.innerHTML = "";
      window.history.replaceState(null, "", prevHref);
    }
  });

  it("@task-045 @REQ-SITE-CHOICE B1 B2 B6 discovers modal comments with query params, rejects off-host links, and deduplicates only valid rows", () => {
    const plugin = createInstagramPlugin();
    const doc = loadFixtureDocument("live-comments-modal.html");
    const modal = requireElement(doc, "#ig-comments-modal");
    const c1Link = requireElement(doc, '#ig-modal-comment-1 a[href*="/c/"]');
    c1Link.setAttribute("href", "/p/MOD001/c/18000000000000001?ref=web#top");

    // Prepend a bare header link to comment 1 (no valid row) and an off-host /c/ link.
    const orphanLink = doc.createElement("a");
    orphanLink.setAttribute("href", "/p/MOD001/c/18000000000000001/");
    modal.insertBefore(orphanLink, modal.firstElementChild);
    const offHostComment = doc.createElement("li");
    offHostComment.innerHTML =
      '<a href="https://example.invalid/path/c/345"><time>1m</time></a><span dir="auto">Off-host noise</span>';
    requireElement(doc, "#ig-modal-post ul").appendChild(offHostComment);

    const discovered = plugin.discoverItems(doc, doc);
    expect(discovered.kind).toBe("Items");
    if (discovered.kind !== "Items") return;

    expect(discovered.items.map((el) => el.id)).toEqual([
      "ig-modal-post",
      "ig-modal-comment-1",
      "ig-modal-comment-2",
    ]);

    const c1 = requireElement(doc, "#ig-modal-comment-1");
    const c1Snap = plugin.snapshotItem(c1, doc, EXTRACTION_BOUNDS);
    expect(c1Snap.kind).toBe("Snapshot");
    if (c1Snap.kind === "Snapshot") {
      expect(c1Snap.snapshot.ephemeral).toBe(false);
      expect(c1Snap.snapshot.itemId).toContain(":c:18000000000000001:");
      expect(c1Snap.snapshot.extraction).toMatchObject({
        kind: "Extracted",
        text: "First modal comment body",
      });
    }
    expect(plugin.presentationAnchors(c1)).toEqual({
      kind: "Anchors",
      anchors: { dimTarget: c1, controlAnchor: c1 },
    });
  });

  it("@task-045 @REQ-SITE-CHOICE B1 ignores hidden dialogs whether outside or mounted inside main", () => {
    const plugin = createInstagramPlugin();
    const doc = loadFixtureDocument("live-comments-modal.html");
    const modal = requireElement(doc, "#ig-comments-modal");
    modal.setAttribute("hidden", "");

    const outsideHidden = plugin.discoverItems(doc, doc);
    expect(outsideHidden.kind).toBe("Items");
    if (outsideHidden.kind === "Items") {
      expect(outsideHidden.items.map((el) => el.id)).toEqual(["ig-background-home-post"]);
    }

    // Moving the hidden dialog under <main> must still exclude its hidden post and comments.
    requireElement(doc, "main").appendChild(modal);
    const insideMainHidden = plugin.discoverItems(doc, doc);
    expect(insideMainHidden.kind).toBe("Items");
    if (insideMainHidden.kind === "Items") {
      expect(insideMainHidden.items.map((el) => el.id)).toEqual(["ig-background-home-post"]);
    }
  });

  it.each([
    [
      "header location (EN)",
      '<header><div><a href="/p/PERM1/"><time datetime="2026-12-30T08:00:00Z">2h</time></a><span dir="auto">Warsaw, Poland</span></div></header><img src="https://media.example.invalid/p.jpg" alt="" /><section><button type="button">Like</button></section>',
    ],
    [
      "header location (PL)",
      '<header><div><a href="/p/PERM1/"><time datetime="2026-12-30T08:00:00Z">2 godz.</time></a><span dir="auto">Kraków, Polska</span></div></header><img src="https://media.example.invalid/p.jpg" alt="" /><section><button type="button">Lubię to</button></section>',
    ],
    [
      "engagement section likes (EN)",
      '<img src="https://media.example.invalid/p.jpg" alt="" /><section><button type="button">Like</button><div><time datetime="2026-12-30T08:00:00Z">2h</time><span dir="auto">Liked by <a href="/synth_liker/">synth_liker</a> and others</span></div></section>',
    ],
    [
      "engagement section likes (PL)",
      '<img src="https://media.example.invalid/p.jpg" alt="" /><section><button type="button">Lubię to</button><div><time datetime="2026-12-30T08:00:00Z">2 godz.</time><span dir="auto">Lubią to <a href="/synth_liker/">synth_liker</a> i inni</span></div></section>',
    ],
  ] as const)(
    "@task-045 @REQ-NO-COLLECTION A1 does not leak %s into captionless live permalink extraction",
    (_label, innerHtml) => {
      const plugin = createInstagramPlugin();
      const doc = document.implementation.createHTMLDocument("perm");
      const card = doc.createElement("div");
      card.innerHTML = innerHtml;
      doc.body.appendChild(card);

      expect(plugin.extractText(card, EXTRACTION_BOUNDS)).toEqual({ kind: "EmptyText" });
    },
  );

  it("@task-045 @REQ-SITE-CHOICE B5 rejects off-host and non-HTTPS post permalink hrefs for canonical identity", () => {
    const plugin = createInstagramPlugin();
    const doc = loadFixtureDocument("live-home-en.html");
    const ad = requireElement(doc, "#ig-live-home-ad");
    const evilLink = doc.createElement("a");
    evilLink.setAttribute("href", "https://evil.example/p/EVIL123/");
    evilLink.innerHTML = '<time datetime="2026-12-30T08:00:00Z">1h</time>';
    ad.appendChild(evilLink);

    const idResult = plugin.identifyItem(ad, doc);
    expect(idResult.kind).toBe("Identity");
    if (idResult.kind === "Identity") {
      expect(idResult.identity.ephemeral).toBe(true);
      expect(idResult.identity.itemId).not.toContain("EVIL123");
    }
  });

  it("@task-045 @REQ-SITE-CHOICE B1 discovers a live articleless post modal without comments instead of background feed", () => {
    const plugin = createInstagramPlugin();
    const doc = document.implementation.createHTMLDocument("dialog");
    doc.body.innerHTML = `
      <main><article id="bg-home"><img src="https://media.example.invalid/bg.jpg" alt="" /></article></main>
      <div role="dialog" aria-modal="true">
        <div id="dialog-live-post">
          <div><img src="https://media.example.invalid/modal.jpg" alt="" /></div>
          <div>
            <div><span dir="auto"><a href="/synth_author/">synth_author</a><span><time>1h</time></span><span>Dialog caption without article</span></span></div>
            <section><button type="button">Like</button></section>
          </div>
        </div>
      </div>`;

    const discovered = plugin.discoverItems(doc, doc);
    expect(discovered.kind).toBe("Items");
    if (discovered.kind === "Items") {
      expect(discovered.items.map((el) => el.id)).toEqual(["dialog-live-post"]);
    }
  });
});
