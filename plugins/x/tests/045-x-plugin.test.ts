// @vitest-environment happy-dom
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { EXTRACTION_BOUNDS, type PluginManifest } from "@unpolar/sites-contract";
import * as fc from "fast-check";
import { describe, expect, it } from "vitest";
import { createXPlugin, xPlugin } from "../src/index.js";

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

describe("045 X SitePlugin text extraction, identity, and anchors", () => {
  it("@task-045 @REQ-SITE-CHOICE B1 discovers supported feed and thread posts without sidebar decoys or cross-post bleed", () => {
    const plugin = createXPlugin();
    const feedDoc = loadFixtureDocument("en-feed.html");
    const discovered = plugin.discoverItems(feedDoc, feedDoc);
    expect(discovered.kind).toBe("Items");
    if (discovered.kind !== "Items") return;

    const discoveredIds = discovered.items.map((el) => el.id);
    expect(discoveredIds).toEqual([
      "tweet-standard",
      "tweet-quote",
      "tweet-repost-duplicate",
      "tweet-media-only",
      "tweet-whitespace-only",
      "tweet-show-more",
      "tweet-card-and-poll",
    ]);
    expect(discoveredIds).not.toContain("sidebar-decoy");

    const cardAndPoll = plugin.extractText(
      requireElement(feedDoc, "#tweet-card-and-poll"),
      EXTRACTION_BOUNDS,
    );
    expect(cardAndPoll.kind).toBe("Extracted");
    if (cardAndPoll.kind !== "Extracted") return;
    expect(cardAndPoll.text).toBe(
      "Weekly design check\nLocal inference architecture notes\nOption Alpha\nOption Beta",
    );
    expect(cardAndPoll.text).not.toContain("240 votes");

    const threadDoc = loadFixtureDocument("thread-status.html");
    const focal = plugin.extractText(requireElement(threadDoc, "#thread-focal"), EXTRACTION_BOUNDS);
    const reply1 = plugin.extractText(
      requireElement(threadDoc, "#thread-reply-1"),
      EXTRACTION_BOUNDS,
    );
    expect(focal).toMatchObject({ kind: "Extracted", text: "Focal post in thread view" });
    expect(reply1).toMatchObject({ kind: "Extracted", text: "First reply isolated cleanly" });
  });

  it("@task-045 @REQ-SITE-CHOICE B2 excludes author, handle, avatar, timestamp, engagement, reply target, and EN/PL repost banners", () => {
    const plugin = createXPlugin();

    const enDoc = loadFixtureDocument("en-feed.html");
    const standard = plugin.extractText(
      requireElement(enDoc, "#tweet-standard"),
      EXTRACTION_BOUNDS,
    );
    expect(standard.kind).toBe("Extracted");
    if (standard.kind === "Extracted") {
      expect(standard.text).toBe("First synthetic post body with #local 🚀");
      for (const forbidden of [
        "Synthetic Author",
        "@synthetic_author",
        "Synthetic Author avatar",
        "2h",
        "Replying to",
        "@synthetic_target",
        "42",
        "120",
      ]) {
        expect(standard.text).not.toContain(forbidden);
      }
    }

    const enRepost = plugin.extractText(
      requireElement(enDoc, "#tweet-repost-duplicate"),
      EXTRACTION_BOUNDS,
    );
    expect(enRepost).toMatchObject({
      kind: "Extracted",
      text: "First synthetic post body with #local 🚀",
    });

    const plDoc = loadFixtureDocument("pl-feed.html");
    const plRepost = plugin.extractText(requireElement(plDoc, "#pl-repost"), EXTRACTION_BOUNDS);
    expect(plRepost.kind).toBe("Extracted");
    if (plRepost.kind === "Extracted") {
      expect(plRepost.text).toBe("Zażółć gęślą jaźń — lokalna analiza tekstu");
      for (const forbidden of [
        "Jan Przykład",
        "@jan_przyklad",
        "przekazał dalej",
        "Pokaż więcej",
        "10 min",
        "88",
      ]) {
        expect(plRepost.text).not.toContain(forbidden);
      }
    }
  });

  it("@task-045 @REQ-SITE-CHOICE B2 concatenates X Quote Tweet outer and quoted body text with --- separator across EN and PL", () => {
    const plugin = createXPlugin();

    const enDoc = loadFixtureDocument("en-feed.html");
    const enQuote = plugin.extractText(requireElement(enDoc, "#tweet-quote"), EXTRACTION_BOUNDS);
    expect(enQuote).toMatchObject({
      kind: "Extracted",
      text: "Outer commentary on a linked note\n---\nQuoted inner post text",
    });

    const plDoc = loadFixtureDocument("pl-feed.html");
    const plQuote = plugin.extractText(requireElement(plDoc, "#pl-quote"), EXTRACTION_BOUNDS);
    expect(plQuote).toMatchObject({
      kind: "Extracted",
      text: "Komentarz główny po polsku\n---\nCytowany wpis w środku",
    });
  });

  it("@task-045 @REQ-SITE-CHOICE B3 bounds extracted text to 1200 chars and 2400 UTF-8 bytes including multi-byte Unicode", async () => {
    const plugin = createXPlugin();
    const doc = loadFixtureDocument("en-feed.html");
    const tweetText = requireElement(doc, '#tweet-standard [data-testid="tweetText"]');

    tweetText.textContent = "a".repeat(3000);
    const asciiResult = plugin.extractText(
      requireElement(doc, "#tweet-standard"),
      EXTRACTION_BOUNDS,
    );
    expect(asciiResult.kind).toBe("Extracted");
    if (asciiResult.kind === "Extracted") {
      expect(asciiResult.charCount).toBe(1200);
      expect(asciiResult.utf8ByteCount).toBe(1200);
      expect(asciiResult.truncated).toBe(true);
    }

    tweetText.textContent = "🚀".repeat(900);
    const emojiResult = plugin.extractText(
      requireElement(doc, "#tweet-standard"),
      EXTRACTION_BOUNDS,
    );
    expect(emojiResult.kind).toBe("Extracted");
    if (emojiResult.kind === "Extracted") {
      expect(emojiResult.charCount).toBe(600);
      expect(emojiResult.utf8ByteCount).toBe(2400);
      expect(Buffer.byteLength(emojiResult.text, "utf8")).toBe(2400);
      expect(emojiResult.truncated).toBe(true);
    }

    // Preserve interior ZWJ sequences while trimming leading/trailing bidi and zero-width format chars.
    tweetText.textContent = "\u200E\u200B Family 👨‍👩‍👧 test \u200F\u200B";
    const zwjResult = plugin.extractText(requireElement(doc, "#tweet-standard"), EXTRACTION_BOUNDS);
    expect(zwjResult.kind).toBe("Extracted");
    if (zwjResult.kind === "Extracted") {
      expect(zwjResult.text).toBe("Family 👨‍👩‍👧 test");
      expect(zwjResult.utf8ByteCount).toBe(Buffer.byteLength(zwjResult.text, "utf8"));
      expect(zwjResult.charCount).toBe(Array.from(zwjResult.text).length);
    }

    // PROP-01: arbitrary Unicode and Quote Tweet combinations stay strictly within bounds with no dangling separator.
    const quoteDoc = loadFixtureDocument("en-feed.html");
    const quoteEl = requireElement(quoteDoc, "#tweet-quote");
    const quoteSlots = quoteEl.querySelectorAll('[data-testid="tweetText"]');
    const outerSlot = quoteSlots[0];
    const innerSlot = quoteSlots[1];
    if (outerSlot === undefined || innerSlot === undefined) {
      throw new Error("Missing quote tweet slots");
    }
    await fc.assert(
      fc.property(
        fc.string({ unit: "binary", maxLength: 1600 }),
        fc.string({ unit: "binary", maxLength: 1600 }),
        fc.integer({ min: 8, max: 1200 }),
        fc.integer({ min: 16, max: 2400 }),
        (outerRaw, innerRaw, maxChars, maxUtf8Bytes) => {
          outerSlot.textContent = outerRaw;
          innerSlot.textContent = innerRaw;
          const res = plugin.extractText(quoteEl, { maxChars, maxUtf8Bytes });
          if (res.kind === "Extracted") {
            expect(res.charCount).toBeLessThanOrEqual(maxChars);
            expect(res.utf8ByteCount).toBeLessThanOrEqual(maxUtf8Bytes);
            expect(Array.from(res.text).length).toBe(res.charCount);
            expect(Buffer.byteLength(res.text, "utf8")).toBe(res.utf8ByteCount);
            expect(res.text.endsWith("\n---\n")).toBe(false);
          }
        },
      ),
      { numRuns: 75 },
    );
  });

  it("@task-045 @REQ-SITE-CHOICE B4 separates EmptyText for media or zero-width posts from Degraded for missing or ambiguous structure", () => {
    const plugin = createXPlugin();

    const feedDoc = loadFixtureDocument("en-feed.html");
    expect(
      plugin.extractText(requireElement(feedDoc, "#tweet-media-only"), EXTRACTION_BOUNDS),
    ).toEqual({ kind: "EmptyText" });
    expect(
      plugin.extractText(requireElement(feedDoc, "#tweet-whitespace-only"), EXTRACTION_BOUNDS),
    ).toEqual({ kind: "EmptyText" });

    const bidiSlot = requireElement(feedDoc, '#tweet-whitespace-only [data-testid="tweetText"]');
    bidiSlot.textContent = "\u200E\u200F \u061C\u180E";
    expect(
      plugin.extractText(requireElement(feedDoc, "#tweet-whitespace-only"), EXTRACTION_BOUNDS),
    ).toEqual({ kind: "EmptyText" });

    const malformedDoc = loadFixtureDocument("malformed.html");
    expect(
      plugin.extractText(
        requireElement(malformedDoc, "#x-missing-representation"),
        EXTRACTION_BOUNDS,
      ),
    ).toEqual({ kind: "Degraded", reason: "unsupportedMarkup" });
    expect(
      plugin.extractText(
        requireElement(malformedDoc, "#x-ambiguous-representation"),
        EXTRACTION_BOUNDS,
      ),
    ).toEqual({ kind: "Degraded", reason: "ambiguousStructure" });
    expect(
      plugin.extractText(requireElement(malformedDoc, "#x-not-an-article"), EXTRACTION_BOUNDS),
    ).toEqual({ kind: "Degraded", reason: "unsupportedMarkup" });

    const emptyDoc = new DOMParser().parseFromString("<html><body></body></html>", "text/html");
    expect(plugin.discoverItems(emptyDoc, emptyDoc)).toEqual({
      kind: "Degraded",
      reason: "missingFeedRoot",
    });
  });

  it("@task-045 @REQ-SITE-CHOICE B5 bumps contentRevision on text edit while keeping itemId and resets itemId on recycled nodes", () => {
    const plugin = createXPlugin();
    const doc = loadFixtureDocument("en-feed.html");
    const tweet = requireElement(doc, "#tweet-standard");

    const before = plugin.snapshotItem(tweet, doc, EXTRACTION_BOUNDS);
    expect(before.kind).toBe("Snapshot");
    if (before.kind !== "Snapshot") return;

    const repeat = plugin.identifyItem(tweet, doc);
    expect(repeat).toEqual({
      kind: "Identity",
      identity: {
        itemId: before.snapshot.itemId,
        contentRevision: before.snapshot.contentRevision,
        ephemeral: false,
      },
    });

    const textSlot = requireElement(doc, '#tweet-standard [data-testid="tweetText"]');
    textSlot.textContent = "Edited synthetic post body";
    const afterEdit = plugin.snapshotItem(tweet, doc, EXTRACTION_BOUNDS);
    expect(afterEdit.kind).toBe("Snapshot");
    if (afterEdit.kind !== "Snapshot") return;
    expect(afterEdit.snapshot.itemId).toBe(before.snapshot.itemId);
    expect(afterEdit.snapshot.contentRevision).not.toBe(before.snapshot.contentRevision);

    // Simulate virtualizer recycling the same DOM element for a neighboring post.
    const statusLink = requireElement(doc, '#tweet-standard a[href*="/status/"]');
    statusLink.setAttribute("href", "/neighbor_author/status/5555");
    textSlot.textContent = "Neighboring post placed into recycled node";
    const afterRecycle = plugin.snapshotItem(tweet, doc, EXTRACTION_BOUNDS);
    expect(afterRecycle.kind).toBe("Snapshot");
    if (afterRecycle.kind !== "Snapshot") return;
    expect(afterRecycle.snapshot.itemId).not.toBe(before.snapshot.itemId);
    expect(afterRecycle.snapshot.contentRevision).toBe("r1");
  });

  it("@task-045 @REQ-SITE-CHOICE B6 returns presentation anchors without adding custom DOM elements or UI controls", () => {
    const plugin = createXPlugin();
    const doc = loadFixtureDocument("en-feed.html");
    const tweet = requireElement(doc, "#tweet-standard");
    const htmlBefore = doc.body.innerHTML;

    const result = plugin.presentationAnchors(tweet);
    expect(result.kind).toBe("Anchors");
    if (result.kind === "Anchors") {
      expect(result.anchors.dimTarget).toBe(tweet);
      expect(result.anchors.controlAnchor).toBe(tweet);
    }
    expect(doc.body.innerHTML).toBe(htmlBefore);
  });

  it("@task-045 @REQ-SITE-CHOICE B7 preserves itemId with new contentRevision on EN/PL Show more expansion for REQ-REVEAL-PRECEDENCE", () => {
    const plugin = createXPlugin();
    const revealedItemIds = new Set<string>();

    for (const [fixtureFile, selector, expandedText] of [
      ["en-feed.html", "#tweet-show-more", "Truncated preview paragraph expanded with full detail"],
      ["pl-feed.html", "#pl-repost", "Zażółć gęślą jaźń — pełna rozwinięta treść wpisu"],
    ] as const) {
      const doc = loadFixtureDocument(fixtureFile);
      const item = requireElement(doc, selector);
      const showMoreBtn = item.querySelector('[data-testid="tweet-text-show-more-link"]');
      let clicked = false;
      showMoreBtn?.addEventListener("click", () => {
        clicked = true;
      });

      const before = plugin.snapshotItem(item, doc, EXTRACTION_BOUNDS);
      expect(before.kind).toBe("Snapshot");
      expect(clicked).toBe(false);
      if (before.kind !== "Snapshot") return;

      revealedItemIds.add(before.snapshot.itemId);

      // User manually expands "Show more" / "Pokaż więcej".
      const bodySpan = item.querySelector(".body-copy");
      if (bodySpan !== null) {
        bodySpan.textContent = expandedText;
      }
      showMoreBtn?.remove();

      const after = plugin.snapshotItem(item, doc, EXTRACTION_BOUNDS);
      expect(after.kind).toBe("Snapshot");
      if (after.kind !== "Snapshot") return;
      expect(after.snapshot.itemId).toBe(before.snapshot.itemId);
      expect(after.snapshot.contentRevision).not.toBe(before.snapshot.contentRevision);
      expect(after.snapshot.extraction).toMatchObject({ kind: "Extracted", text: expandedText });
      expect(revealedItemIds.has(after.snapshot.itemId)).toBe(true);
    }

    // Virtualized unmount and remount of the same post preserves itemId so manual reveal persists.
    const remountDoc = loadFixtureDocument("en-feed.html");
    const column = requireElement(remountDoc, '[data-testid="primaryColumn"]');
    const originalNode = requireElement(remountDoc, "#tweet-show-more");
    const firstSnap = plugin.snapshotItem(originalNode, remountDoc, EXTRACTION_BOUNDS);
    expect(firstSnap.kind).toBe("Snapshot");
    if (firstSnap.kind !== "Snapshot") return;
    revealedItemIds.add(firstSnap.snapshot.itemId);

    const remountedNode = originalNode.cloneNode(true) as Element;
    originalNode.remove();
    column.appendChild(remountedNode);
    const remountSnap = plugin.snapshotItem(remountedNode, remountDoc, EXTRACTION_BOUNDS);
    expect(remountSnap.kind).toBe("Snapshot");
    if (remountSnap.kind !== "Snapshot") return;
    expect(remountSnap.snapshot.itemId).toBe(firstSnap.snapshot.itemId);
    expect(revealedItemIds.has(remountSnap.snapshot.itemId)).toBe(true);
  });

  it("@task-045 @REQ-SITE-CHOICE B7 returns Idle on non-feed routes and logged-out walls and Supported across alias hosts", () => {
    const plugin = createXPlugin();
    const feedDoc = loadFixtureDocument("en-feed.html");

    for (const idleUrl of [
      "https://x.com/i/flow/login",
      "https://x.com/messages",
      "https://x.com/messages/12345",
      "https://x.com/settings",
      "https://x.com/settings/account",
      "https://x.com/explore",
    ]) {
      expect(plugin.matchesPage(new URL(idleUrl), feedDoc)).toEqual({ kind: "Idle" });
    }

    const wallDoc = loadFixtureDocument("logged-out-wall.html");
    expect(plugin.matchesPage(new URL("https://x.com/home"), wallDoc)).toEqual({ kind: "Idle" });

    for (const supportedUrl of [
      "https://x.com/home",
      "https://www.x.com/",
      "https://mobile.x.com/home",
      "https://twitter.com/synthetic_author/status/1001",
    ]) {
      expect(plugin.matchesPage(new URL(supportedUrl), feedDoc).kind).toBe("Supported");
    }

    expect(plugin.matchesPage(new URL("https://example.invalid/home"), feedDoc)).toEqual({
      kind: "Unsupported",
    });
  });

  it("@task-045 @REQ-SITE-CHOICE A1 passes PURE-01 and DEP-01 purity checks for plugins/x/src", () => {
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

  it("@task-045 @REQ-SITE-CHOICE A2 validates plugins/x/plugin.json against SITE-01 and matches runtime manifest", () => {
    const manifestPath = join(PLUGIN_DIR, "plugin.json");
    const res = spawnSync(
      "python3",
      [join(REPO_ROOT, "tools/sites"), "check-plugins", "--manifest", manifestPath],
      { cwd: REPO_ROOT, encoding: "utf-8" },
    );
    expect(res.status, res.stderr).toBe(0);

    const diskManifest = JSON.parse(readFileSync(manifestPath, "utf-8")) as PluginManifest;
    expect(xPlugin.manifest).toEqual(diskManifest);
  });

  it("@task-045 @REQ-SITE-CHOICE A3 assigns distinct session itemIds to duplicate /status/<id> reposts with identical text", () => {
    const plugin = createXPlugin();
    const doc = loadFixtureDocument("en-feed.html");

    const original = plugin.snapshotItem(
      requireElement(doc, "#tweet-standard"),
      doc,
      EXTRACTION_BOUNDS,
    );
    const repost = plugin.snapshotItem(
      requireElement(doc, "#tweet-repost-duplicate"),
      doc,
      EXTRACTION_BOUNDS,
    );
    expect(original.kind).toBe("Snapshot");
    expect(repost.kind).toBe("Snapshot");
    if (original.kind !== "Snapshot" || repost.kind !== "Snapshot") return;

    expect(original.snapshot.extraction).toEqual(repost.snapshot.extraction);
    expect(original.snapshot.itemId).not.toBe(repost.snapshot.itemId);
  });

  it("@task-045 @REQ-SITE-CHOICE B1 discovers live XDS feed and standalone status articles without complementary decoys", () => {
    const plugin = createXPlugin();
    const enDoc = loadFixtureDocument("xds-en-feed.html");
    const discovered = plugin.discoverItems(enDoc, enDoc);
    expect(discovered.kind).toBe("Items");
    if (discovered.kind !== "Items") return;

    expect(discovered.items.map((el) => el.id)).toEqual([
      "xds-standard",
      "xds-quote",
      "xds-show-more",
      "xds-media-only",
      "xds-ad-ephemeral",
      "xds-thread-focal",
    ]);
  });

  it.each([
    [
      "xds-en-feed.html",
      "#xds-standard",
      { kind: "Extracted", text: "First XDS synthetic post with #local" },
    ],
    [
      "xds-en-feed.html",
      "#xds-quote",
      { kind: "Extracted", text: "Outer XDS commentary\n---\nQuoted XDS inner post body" },
    ],
    [
      "xds-en-feed.html",
      "#xds-show-more",
      { kind: "Extracted", text: "Truncated XDS preview body" },
    ],
    ["xds-en-feed.html", "#xds-media-only", { kind: "EmptyText" }],
    [
      "xds-en-feed.html",
      "#xds-thread-focal",
      { kind: "Extracted", text: "Standalone focal post on status view" },
    ],
    [
      "xds-pl-feed.html",
      "#xds-pl-repost",
      { kind: "Extracted", text: "Zażółć gęślą jaźń — nowy widok XDS" },
    ],
    [
      "xds-pl-feed.html",
      "#xds-pl-quote",
      {
        kind: "Extracted",
        text: "Komentarz główny XDS po polsku\n---\nCytowany wpis XDS w środku",
      },
    ],
  ] as const)(
    "@task-045 @REQ-SITE-CHOICE B2 B4 extracts live XDS %s %s cleanly",
    (fixture, selector, expected) => {
      const plugin = createXPlugin();
      const doc = loadFixtureDocument(fixture);
      expect(plugin.extractText(requireElement(doc, selector), EXTRACTION_BOUNDS)).toMatchObject(
        expected,
      );
    },
  );

  it("@task-045 @REQ-SITE-CHOICE B2 excludes XDS author link and avatar metadata carrying dir=auto lang", () => {
    const plugin = createXPlugin();
    const enDoc = loadFixtureDocument("xds-en-feed.html");
    const mediaAuthor = requireElement(enDoc, '#xds-media-only a[href="/photo_xds"]');
    mediaAuthor.setAttribute("dir", "auto");
    mediaAuthor.setAttribute("lang", "en");
    const avatarWrap = requireElement(enDoc, '#xds-media-only [data-post-avatar="true"]');
    const avatarLabel = enDoc.createElement("div");
    avatarLabel.setAttribute("dir", "auto");
    avatarLabel.setAttribute("lang", "en");
    avatarLabel.textContent = "Avatar Author Label";
    avatarWrap.appendChild(avatarLabel);

    expect(plugin.extractText(requireElement(enDoc, "#xds-media-only"), EXTRACTION_BOUNDS)).toEqual(
      { kind: "EmptyText" },
    );
  });

  it("@task-045 @REQ-SITE-CHOICE B2 extracts mixed XDS post embedding a legacy data-testid quote article", () => {
    const plugin = createXPlugin();
    const enDoc = loadFixtureDocument("xds-en-feed.html");
    const quoteInner = requireElement(
      enDoc,
      '#xds-quote [data-slot="embedded-tweet-frame"] article',
    );
    quoteInner.setAttribute("data-testid", "tweet");
    const quoteTextEl = requireElement(
      enDoc,
      '#xds-quote [data-slot="embedded-tweet-frame"] [lang]',
    );
    quoteTextEl.setAttribute("data-testid", "tweetText");

    expect(
      plugin.extractText(requireElement(enDoc, "#xds-quote"), EXTRACTION_BOUNDS),
    ).toMatchObject({
      kind: "Extracted",
      text: "Outer XDS commentary\n---\nQuoted XDS inner post body",
    });
  });

  it.each([
    ["#xds-missing-body", { kind: "Degraded", reason: "unsupportedMarkup" }],
    ["#xds-ambiguous-body", { kind: "Degraded", reason: "ambiguousStructure" }],
    ["#xds-plain-article", { kind: "Degraded", reason: "unsupportedMarkup" }],
  ] as const)(
    "@task-045 @REQ-SITE-CHOICE B4 reports Degraded for malformed XDS %s",
    (selector, expected) => {
      const plugin = createXPlugin();
      const malformedDoc = loadFixtureDocument("xds-malformed.html");
      expect(plugin.extractText(requireElement(malformedDoc, selector), EXTRACTION_BOUNDS)).toEqual(
        expected,
      );
    },
  );

  it("@task-045 @REQ-SITE-CHOICE B5 tracks XDS ephemeral ad recycling while ignoring avatar and inline emoji swaps", () => {
    const plugin = createXPlugin();
    const enDoc = loadFixtureDocument("xds-en-feed.html");
    const ad = requireElement(enDoc, "#xds-ad-ephemeral");
    const bodySpan = requireElement(enDoc, '#xds-ad-ephemeral [dir="auto"][lang] span');
    // Live XDS <article role="none"> elements carry no DOM id attribute.
    ad.removeAttribute("id");
    const emoji = enDoc.createElement("img");
    emoji.setAttribute("src", "https://media.example.invalid/emoji-1.svg");
    emoji.setAttribute("alt", "🔥");
    bodySpan.appendChild(emoji);

    const first = plugin.snapshotItem(ad, enDoc, EXTRACTION_BOUNDS);
    expect(first.kind).toBe("Snapshot");
    if (first.kind !== "Snapshot") return;
    expect(first.snapshot.ephemeral).toBe(true);

    // Changing avatar or inline body emoji must keep the same itemId; changing the creative must reset it.
    ad.querySelector('[data-post-avatar="true"] img')?.setAttribute(
      "src",
      "https://media.example.invalid/ad-avatar-refreshed.jpg",
    );
    emoji.setAttribute("src", "https://media.example.invalid/emoji-2.svg");
    emoji.setAttribute("alt", "🚀");
    const afterEmojiEdit = plugin.snapshotItem(ad, enDoc, EXTRACTION_BOUNDS);
    expect(afterEmojiEdit.kind).toBe("Snapshot");
    if (afterEmojiEdit.kind !== "Snapshot") return;
    expect(afterEmojiEdit.snapshot.itemId).toBe(first.snapshot.itemId);
    expect(afterEmojiEdit.snapshot.contentRevision).not.toBe(first.snapshot.contentRevision);

    ad.querySelector("img.ad-creative")?.setAttribute(
      "src",
      "https://media.example.invalid/ad-creative-b.jpg",
    );
    const afterCreativeSwap = plugin.snapshotItem(ad, enDoc, EXTRACTION_BOUNDS);
    expect(afterCreativeSwap.kind).toBe("Snapshot");
    if (afterCreativeSwap.kind !== "Snapshot") return;
    expect(afterCreativeSwap.snapshot.itemId).not.toBe(first.snapshot.itemId);
    expect(afterCreativeSwap.snapshot.contentRevision).toBe("r1");
  });

  it("@task-045 @REQ-SITE-CHOICE B5 ignores off-host and inline body status URLs when identifying an XDS post", () => {
    const plugin = createXPlugin();
    const enDoc = loadFixtureDocument("xds-en-feed.html");
    const post = requireElement(enDoc, "#xds-standard");
    const outerLink = requireElement(enDoc, '#xds-standard a[href*="/status/"]');
    outerLink.setAttribute("href", "/synth_one/status/7001/photo/1");

    const extLink = enDoc.createElement("a");
    extLink.setAttribute("href", "https://example.invalid/other/status/8888");
    post.appendChild(extLink);

    const bodyEl = requireElement(enDoc, '#xds-standard [dir="auto"][lang]');
    const inlineStatusLink = enDoc.createElement("a");
    inlineStatusLink.setAttribute("href", "https://x.com/other/status/9999");
    inlineStatusLink.textContent = "referenced post";
    bodyEl.appendChild(inlineStatusLink);

    const id = plugin.identifyItem(post, enDoc);
    expect(id.kind).toBe("Identity");
    if (id.kind === "Identity") {
      expect(id.identity.itemId).toContain(":status:7001:");
    }
  });

  it("@task-045 @REQ-SITE-CHOICE B7 detects XDS logged-out walls separately from supported XDS timelines", () => {
    const plugin = createXPlugin();
    const enDoc = loadFixtureDocument("xds-en-feed.html");
    const xdsWall = new DOMParser().parseFromString(
      '<html><body><main><a href="/i/flow/login">Sign in</a></main></body></html>',
      "text/html",
    );
    expect(plugin.matchesPage(new URL("https://x.com/home"), xdsWall)).toEqual({ kind: "Idle" });
    expect(plugin.matchesPage(new URL("https://x.com/home"), enDoc)).toEqual({
      kind: "Supported",
      view: "home",
    });
  });
});
