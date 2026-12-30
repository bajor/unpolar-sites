#!/usr/bin/env node
/**
 * Build a deterministic, self-contained live Safari probe bundle for a bundled
 * site plugin (plugin:<site>) or declarative site document (document:<slug>).
 *
 * Uses only Node.js built-ins, the workspace's TypeScript compiler API, and the
 * compiled @unpolar/sites-contract site-document validator (zero new deps,
 * zero dynamic imports).
 */

import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, extname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import {
  parsePublicSuffixList,
  validateSiteDocument,
} from "../../../../packages/contract/dist/site-document/index.js";

const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url));
const DEFAULT_REPO_ROOT = resolve(SCRIPT_DIR, "../../../..");

function parseArgs(argv) {
  const opts = {
    repoRoot: DEFAULT_REPO_ROOT,
    filterId: "",
    surface: "page",
    nonce: "",
    outPath: "",
    onelineOutPath: "",
    metaOutPath: "",
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    const next = argv[i + 1];
    if (arg === "--repo-root" && next) {
      opts.repoRoot = resolve(next);
      i += 1;
    } else if (arg === "--filter" && next) {
      opts.filterId = next;
      i += 1;
    } else if (arg === "--surface" && next) {
      opts.surface = next;
      i += 1;
    } else if (arg === "--nonce" && next) {
      opts.nonce = next;
      i += 1;
    } else if (arg === "--out" && next) {
      opts.outPath = resolve(next);
      i += 1;
    } else if (arg === "--oneline-out" && next) {
      opts.onelineOutPath = resolve(next);
      i += 1;
    } else if (arg === "--meta-out" && next) {
      opts.metaOutPath = resolve(next);
      i += 1;
    } else {
      throw new Error(`Unknown or incomplete argument: ${arg}`);
    }
  }
  if (!opts.filterId) {
    throw new Error("Missing required --filter <plugin:name|document:slug>");
  }
  return opts;
}

function sha256Hex(text) {
  return createHash("sha256").update(text, "utf8").digest("hex");
}

function resolveImportPath(repoRoot, fromFile, specifier) {
  if (specifier === "@unpolar/sites-contract") {
    return join(repoRoot, "packages/contract/dist/index.js");
  }
  if (specifier === "@unpolar/sites-contract/site-document") {
    return join(repoRoot, "packages/contract/dist/site-document/index.js");
  }
  if (specifier === "@unpolar/site-document-engine") {
    return join(repoRoot, "packages/site-document-engine/dist/index.js");
  }
  if (specifier.startsWith(".")) {
    const candidate = resolve(dirname(fromFile), specifier);
    if (existsSync(candidate)) return candidate;
    if (extname(candidate) === "" && existsSync(`${candidate}.js`)) {
      return `${candidate}.js`;
    }
  }
  throw new Error(
    `Cannot resolve import '${specifier}' from ${relative(repoRoot, fromFile)}`,
  );
}

function extractImportSpecifiers(filePath, code) {
  const sourceFile = ts.createSourceFile(
    filePath,
    code,
    ts.ScriptTarget.ES2022,
    false,
    ts.ScriptKind.JS,
  );
  const specifiers = [];
  function visit(node) {
    if (
      (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) &&
      node.moduleSpecifier &&
      ts.isStringLiteral(node.moduleSpecifier)
    ) {
      specifiers.push(node.moduleSpecifier.text);
    }
    ts.forEachChild(node, visit);
  }
  visit(sourceFile);
  return specifiers;
}

function transpileToCjs(filePath, code) {
  const result = ts.transpileModule(code, {
    fileName: filePath,
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      esModuleInterop: false,
      removeComments: true,
    },
  });
  return result.outputText;
}

function collectModuleGraph(repoRoot, entryPaths) {
  const modules = new Map();
  const queue = [...entryPaths];
  while (queue.length > 0) {
    const absPath = resolve(queue.shift());
    if (!existsSync(absPath)) {
      throw new Error(
        `Missing compiled module ${relative(repoRoot, absPath)}; run 'pnpm run build' first`,
      );
    }
    const moduleId = relative(repoRoot, absPath).split("\\").join("/");
    if (modules.has(moduleId)) continue;
    const rawCode = readFileSync(absPath, "utf8");
    const specifiers = extractImportSpecifiers(absPath, rawCode);
    const depMap = {};
    for (const spec of specifiers) {
      const targetAbs = resolveImportPath(repoRoot, absPath, spec);
      const targetId = relative(repoRoot, targetAbs).split("\\").join("/");
      depMap[spec] = targetId;
      if (!modules.has(targetId)) queue.push(targetAbs);
    }
    modules.set(moduleId, {
      code: transpileToCjs(absPath, rawCode),
      deps: depMap,
    });
  }
  return modules;
}

function buildMinimalPslSubset(fullPslText, matchPatterns) {
  const tlds = new Set();
  for (const pattern of matchPatterns) {
    const host = pattern.slice("https://".length).split("/", 1)[0].toLowerCase();
    const parts = host.split(".");
    const tld = parts[parts.length - 1];
    if (tld) tlds.add(tld);
  }
  const kept = [];
  for (const rawLine of fullPslText.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("//")) continue;
    const normalized = line.replace(/^!/, "").replace(/^\*\./, "");
    const parts = normalized.split(".");
    const tld = parts[parts.length - 1];
    if (tld && tlds.has(tld.toLowerCase())) {
      kept.push(line);
    }
  }
  return `${kept.join("\n")}\n`;
}

function loadFilterSpec(repoRoot, filterId) {
  if (filterId.startsWith("plugin:")) {
    const siteName = filterId.slice("plugin:".length);
    const manifestPath = join(repoRoot, "plugins", siteName, "plugin.json");
    const entryPath = join(repoRoot, "plugins", siteName, "dist", "index.js");
    if (!existsSync(manifestPath)) {
      throw new Error(`Plugin manifest not found: plugins/${siteName}/plugin.json`);
    }
    const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
    return {
      kind: "plugin",
      filterId,
      siteName,
      entryModuleId: `plugins/${siteName}/dist/index.js`,
      contractModuleId: "packages/contract/dist/index.js",
      matches: manifest.matches,
      entries: [entryPath, join(repoRoot, "packages/contract/dist/index.js")],
      documentPayload: null,
    };
  }
  if (filterId.startsWith("document:")) {
    const slug = filterId.slice("document:".length);
    const docPath = join(repoRoot, "documents", `${slug}.json`);
    if (!existsSync(docPath)) {
      throw new Error(`Site document not found: documents/${slug}.json`);
    }
    const rawDoc = readFileSync(docPath, "utf8");
    const pslPath = join(repoRoot, "packages/contract/data/public_suffix_list.dat");
    const fullPslText = readFileSync(pslPath, "utf8");
    const fullPsl = parsePublicSuffixList(fullPslText);
    const validation = validateSiteDocument(
      new TextEncoder().encode(rawDoc),
      fullPsl,
    );
    if (!validation.ok) {
      throw new Error(
        `documents/${slug}.json failed validation (${validation.error.field}: ${validation.error.message})`,
      );
    }
    const minimalPsl = buildMinimalPslSubset(fullPslText, validation.document.matches);
    return {
      kind: "document",
      filterId,
      siteName: slug,
      entryModuleId: "packages/site-document-engine/dist/index.js",
      contractModuleId: "packages/contract/dist/index.js",
      siteDocModuleId: "packages/contract/dist/site-document/index.js",
      matches: validation.document.matches,
      entries: [
        join(repoRoot, "packages/site-document-engine/dist/index.js"),
        join(repoRoot, "packages/contract/dist/index.js"),
        join(repoRoot, "packages/contract/dist/site-document/index.js"),
      ],
      documentPayload: { rawDoc, minimalPsl, siteId: `imported:${slug}` },
    };
  }
  throw new Error(`Unsupported filter id '${filterId}' (expected plugin:<name> or document:<slug>)`);
}

function renderRegistryCode(modules) {
  const entries = [];
  for (const [modId, mod] of [...modules.entries()].sort((a, b) => a[0].localeCompare(b[0]))) {
    entries.push(
      `${JSON.stringify(modId)}: [function(require, module, exports) {\n${mod.code}\n}, ${JSON.stringify(mod.deps)}]`,
    );
  }
  return `const __modules = {\n${entries.join(",\n")}\n};
const __cache = Object.create(null);
function __require(id) {
  if (__cache[id]) return __cache[id].exports;
  const entry = __modules[id];
  if (!entry) throw new Error("Missing bundled module: " + id);
  const mod = { exports: {} };
  __cache[id] = mod;
  const [fn, deps] = entry;
  fn(function(spec) {
    const resolved = deps[spec];
    if (!resolved) throw new Error("Unresolved import " + spec + " from " + id);
    return __require(resolved);
  }, mod, mod.exports);
  return mod.exports;
}`;
}

function renderProbeRunnerCode(spec) {
  const instantiateBlock =
    spec.kind === "plugin"
      ? `const mod = __require(${JSON.stringify(spec.entryModuleId)});
  const factoryKey = Object.keys(mod).find((k) => /^create.*Plugin$/.test(k) && typeof mod[k] === "function");
  let plugin = null;
  if (factoryKey) {
    plugin = mod[factoryKey]();
  } else {
    const singletonKey = Object.keys(mod).find((k) => mod[k] && typeof mod[k].matchesPage === "function" && typeof mod[k].discoverItems === "function");
    if (singletonKey) plugin = mod[singletonKey];
  }
  if (!plugin) throw new Error("Could not locate SitePlugin export for " + FILTER_ID);`
      : `const engineMod = __require(${JSON.stringify(spec.entryModuleId)});
  const siteDocMod = __require(${JSON.stringify(spec.siteDocModuleId)});
  const psl = siteDocMod.parsePublicSuffixList(${JSON.stringify(spec.documentPayload.minimalPsl)});
  const built = engineMod.createSiteDocumentEngine(${JSON.stringify(spec.documentPayload.rawDoc)}, ${JSON.stringify(spec.documentPayload.siteId)}, psl);
  if (!built.ok) throw new Error("SiteDocument engine rejected document: " + built.error.message);
  const plugin = built.plugin;`;

  return `const HARD_MAX_CHARS = 1200;
const HARD_MAX_UTF8_BYTES = 2400;
const DOCUMENT_ITEM_RULES = ${JSON.stringify(spec.documentPayload ? JSON.parse(spec.documentPayload.rawDoc).items : null)};

function __escapeRegex(s) {
  return s.replace(/[.*+?^$()|[\\]\\\\{}]/g, "\\\\$&");
}

function __containsWholeToken(text, label) {
  const re = new RegExp("(^|[^\\\\p{L}\\\\p{N}_])" + __escapeRegex(label) + "($|[^\\\\p{L}\\\\p{N}_])", "u");
  return re.test(text);
}

function __detectChromeLeaks(item, text, filterId) {
  const signals = [];
  if (filterId === "plugin:x") {
    const userName = item.querySelector('[data-testid="User-Name"]');
    if (userName) {
      const rawName = (userName.textContent || "").trim();
      const handle = rawName.match(/@[A-Za-z0-9_]{2,}/);
      if (handle && text.includes(handle[0])) signals.push("author_handle");
      const displaySpan = Array.from(userName.querySelectorAll("span")).find((el) => {
        const t = (el.textContent || "").trim();
        return t.length >= 4 && !t.startsWith("@") && !/^\\d+[smhdw]$/.test(t) && el.children.length === 0;
      });
      if (displaySpan) {
        const displayName = (displaySpan.textContent || "").trim();
        if (text === displayName || text.startsWith(displayName + " ") || text.startsWith(displayName + "\\n")) {
          signals.push("author_display_name");
        }
      }
    }
    const avatar = item.querySelector("[data-post-avatar]");
    if (avatar && avatar.parentElement) {
      for (const link of Array.from(avatar.parentElement.querySelectorAll("a[href]"))) {
        const lbl = (link.textContent || "").trim();
        if (lbl.startsWith("@") && lbl.length >= 3 && text.includes(lbl)) {
          signals.push("xds_author_handle");
          break;
        }
      }
    }
    const socialCtx = item.querySelector('[data-testid="socialContext"]');
    const socialText = (socialCtx && socialCtx.textContent ? socialCtx.textContent : "").trim();
    if (socialText.length >= 4 && text.includes(socialText)) signals.push("social_context");
    if (/\\bshow more\\b|poka\\u017c wi\\u0119cej/i.test(text)) signals.push("show_more_chrome");
  } else if (filterId === "plugin:instagram") {
    const header = item.querySelector("header");
    if (header) {
      for (const link of Array.from(header.querySelectorAll("a[href]"))) {
        const label = (link.textContent || "").trim();
        if (label.length >= 3 && /^@?[A-Za-z0-9._]+$/.test(label) && (text === label || text.startsWith(label + " "))) {
          signals.push("header_author_prefix");
          break;
        }
      }
    }
    if (/^\\d[\\d,. ]*\\s*(likes?|polubie\\u0144|wy\\u015bwietle\\u0144|views)\\b/i.test(text)) {
      signals.push("engagement_chrome");
    }
  } else {
    const authorNodes = Array.from(
      item.querySelectorAll('a[rel="author"], [itemprop="author"], [data-author], .author, .username, .byline, header a[href]')
    );
    if (Array.isArray(DOCUMENT_ITEM_RULES)) {
      const selectedNodes = [];
      for (const rule of DOCUMENT_ITEM_RULES) {
        if (!item.matches(rule.container)) continue;
        for (const textSel of rule.text) {
          for (const node of Array.from(item.querySelectorAll(textSel))) {
            selectedNodes.push(node);
          }
        }
      }
      const normExtracted = text.replace(/\\s+/g, " ").trim();
      for (const authorNode of authorNodes) {
        let leaked = false;
        for (const selNode of selectedNodes) {
          let contribNode = null;
          if (selNode === authorNode || selNode.contains(authorNode)) {
            contribNode = authorNode;
          } else if (authorNode.contains(selNode)) {
            contribNode = selNode;
          }
          if (!contribNode) continue;
          const contribText = (contribNode.textContent || "").replace(/\\s+/g, " ").trim();
          if (contribText.length >= 3 && normExtracted.includes(contribText)) {
            signals.push("author_metadata_leak");
            leaked = true;
            break;
          }
        }
        if (leaked) break;
      }
    } else {
      for (const node of authorNodes) {
        const label = (node.textContent || "").trim();
        if (label.length >= 3 && __containsWholeToken(text, label)) {
          signals.push("author_metadata_leak");
          break;
        }
      }
    }
  }
  return signals;
}

function __validateSurfaceAlignment(filterId, surface, matchView, commentItemCount) {
  if (filterId === "plugin:x") {
    if (surface === "feed" && matchView !== "home") {
      return "surface 'feed' requires match.view='home' (observed '" + String(matchView) + "')";
    }
    if (surface === "thread" && matchView !== "status") {
      return "surface 'thread' requires match.view='status' (observed '" + String(matchView) + "')";
    }
  } else if (filterId === "plugin:instagram") {
    if (surface === "feed" && matchView !== "home") {
      return "surface 'feed' requires match.view='home' (observed '" + String(matchView) + "')";
    }
    if (surface === "permalink" && matchView !== "permalink") {
      return "surface 'permalink' requires match.view='permalink' (observed '" + String(matchView) + "')";
    }
    if (surface === "comments") {
      if (matchView !== "permalink" && matchView !== "home") {
        return "surface 'comments' requires match.view='permalink' or 'home' (observed '" + String(matchView) + "')";
      }
      if (commentItemCount < 1) {
        return "surface 'comments' requires comment_item_count >= 1 (observed 0)";
      }
    }
  } else if (filterId.startsWith("document:") && matchView !== "imported") {
    return "document filter requires match.view='imported' (observed '" + String(matchView) + "')";
  }
  return null;
}

function __detectRuntime() {
  const ua = typeof navigator !== "undefined" ? String(navigator.userAgent || "") : "";
  const touchPoints = typeof navigator !== "undefined" && typeof navigator.maxTouchPoints === "number" ? navigator.maxTouchPoints : 0;
  const isWebKit = /AppleWebKit/i.test(ua);
  const isSafari = /Safari/i.test(ua) && !/Chrome|CriOS|FxiOS|Edg/i.test(ua);
  const isMobileUa = /iPad|iPhone|iPod|Mobile/i.test(ua) || (/Macintosh/i.test(ua) && touchPoints > 1);
  const hasTouch = typeof window !== "undefined" && ("ontouchstart" in window || touchPoints > 0);
  return {
    user_agent_family: isSafari ? "safari-webkit" : (isWebKit ? "webkit-other" : "non-webkit"),
    is_mobile_ua: isMobileUa,
    has_touch_events: hasTouch,
    max_touch_points: touchPoints,
    viewport_width: typeof window !== "undefined" ? Math.round(window.innerWidth || 0) : 0,
    viewport_height: typeof window !== "undefined" ? Math.round(window.innerHeight || 0) : 0,
    device_pixel_ratio: typeof window !== "undefined" ? Number(window.devicePixelRatio || 1) : 1
  };
}

function __runProbe(surface, nonce, probeSha256) {
  const FILTER_ID = ${JSON.stringify(spec.filterId)};
  const contract = __require(${JSON.stringify(spec.contractModuleId)});
  const BOUNDS = contract.EXTRACTION_BOUNDS;
  const encoder = new TextEncoder();
  ${instantiateBlock}

  const pageUrl = new URL(window.location.href);
  const match = plugin.matchesPage(pageUrl, document);
  const discovered = plugin.discoverItems(document, document);
  const summary = {
    extracted_count: 0,
    empty_text_count: 0,
    comment_item_count: 0,
    degraded_count: 0,
    degraded_reasons: Object.create(null),
    author_chrome_leak_count: 0,
    author_chrome_leak_signals: Object.create(null),
    anchors_degraded_count: 0,
    revision_unstable_count: 0,
    bounds_exceeded_count: 0,
    canonical_identity_count: 0,
    ephemeral_identity_count: 0
  };
  const failures = [];

  if (match.kind !== "Supported") {
    failures.push("matchesPage returned " + match.kind + " for host " + pageUrl.hostname.toLowerCase());
  }
  if (discovered.kind !== "Items") {
    failures.push("discoverItems returned " + discovered.kind + (discovered.reason ? ":" + discovered.reason : ""));
  } else if (discovered.items.length === 0) {
    failures.push("discoverItems returned 0 items");
  } else {
    for (const item of discovered.items) {
      const snap = plugin.snapshotItem(item, document, BOUNDS);
      const id2 = plugin.identifyItem(item, document);
      const anchors = plugin.presentationAnchors(item);
      if (snap.kind === "Degraded") {
        summary.degraded_count += 1;
        summary.degraded_reasons[snap.reason] = (summary.degraded_reasons[snap.reason] || 0) + 1;
      } else {
        const s = snap.snapshot;
        if (s.ephemeral) summary.ephemeral_identity_count += 1;
        else summary.canonical_identity_count += 1;
        if (FILTER_ID === "plugin:instagram" && /:c:/.test(s.itemId)) {
          summary.comment_item_count += 1;
        }
        const revStable = id2.kind === "Identity" && id2.identity.itemId === s.itemId && id2.identity.contentRevision === s.contentRevision;
        if (!revStable) summary.revision_unstable_count += 1;
        if (s.extraction.kind === "EmptyText") {
          summary.empty_text_count += 1;
        } else if (s.extraction.kind === "Extracted") {
          summary.extracted_count += 1;
          const actualChars = Array.from(s.extraction.text).length;
          const actualBytes = encoder.encode(s.extraction.text).length;
          if (
            actualChars > HARD_MAX_CHARS ||
            actualBytes > HARD_MAX_UTF8_BYTES ||
            actualChars !== s.extraction.charCount ||
            actualBytes !== s.extraction.utf8ByteCount
          ) {
            summary.bounds_exceeded_count += 1;
          }
          const leaks = __detectChromeLeaks(item, s.extraction.text, FILTER_ID);
          if (leaks.length > 0) {
            summary.author_chrome_leak_count += 1;
            for (const sig of leaks) {
              summary.author_chrome_leak_signals[sig] = (summary.author_chrome_leak_signals[sig] || 0) + 1;
            }
          }
        }
      }
      if (anchors.kind !== "Anchors" || !anchors.anchors.dimTarget || !anchors.anchors.dimTarget.isConnected || !anchors.anchors.controlAnchor || !anchors.anchors.controlAnchor.isConnected) {
        summary.anchors_degraded_count += 1;
      }
    }
  }

  const matchView = match.kind === "Supported" ? match.view : null;
  const surfaceErr = __validateSurfaceAlignment(FILTER_ID, surface, matchView, summary.comment_item_count);
  if (surfaceErr) failures.push(surfaceErr);

  if (summary.degraded_count > 0) failures.push("degraded_count=" + summary.degraded_count);
  if (summary.author_chrome_leak_count > 0) failures.push("author_chrome_leak_count=" + summary.author_chrome_leak_count);
  if (summary.anchors_degraded_count > 0) failures.push("anchors_degraded_count=" + summary.anchors_degraded_count);
  if (summary.revision_unstable_count > 0) failures.push("revision_unstable_count=" + summary.revision_unstable_count);
  if (summary.bounds_exceeded_count > 0) failures.push("bounds_exceeded_count=" + summary.bounds_exceeded_count);
  if (summary.extracted_count === 0 && (FILTER_ID !== "plugin:instagram" || summary.empty_text_count === 0)) {
    failures.push("extracted_count=0");
  }

  return JSON.stringify({
    schema_version: 1,
    filter_id: FILTER_ID,
    surface: surface,
    nonce: nonce,
    probe_sha256: probeSha256,
    url_host: pageUrl.hostname.toLowerCase(),
    runtime: __detectRuntime(),
    match: { kind: match.kind, view: matchView },
    discovery: { kind: discovered.kind, item_count: discovered.kind === "Items" ? discovered.items.length : 0 },
    summary: summary,
    pass: failures.length === 0,
    failures: failures
  });
}`;
}

function makeOneline(script) {
  return script
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0)
    .join(" ");
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  const spec = loadFilterSpec(opts.repoRoot, opts.filterId);
  const modules = collectModuleGraph(opts.repoRoot, spec.entries);
  const coreBody = `${renderRegistryCode(modules)}\n${renderProbeRunnerCode(spec)}`;
  const probeSha256 = sha256Hex(coreBody);

  const script = `(() => {\n${coreBody}\nreturn __runProbe(${JSON.stringify(opts.surface)}, ${JSON.stringify(opts.nonce)}, ${JSON.stringify(probeSha256)});\n})();\n`;
  const oneline = `(() => { ${makeOneline(coreBody)} const __res = __runProbe(${JSON.stringify(opts.surface)}, ${JSON.stringify(opts.nonce)}, ${JSON.stringify(probeSha256)}); if (typeof copy === "function") { try { copy(__res); } catch {} } return __res; })();`;

  if (opts.outPath) {
    mkdirSync(dirname(opts.outPath), { recursive: true });
    writeFileSync(opts.outPath, script, "utf8");
  }
  if (opts.onelineOutPath) {
    mkdirSync(dirname(opts.onelineOutPath), { recursive: true });
    writeFileSync(opts.onelineOutPath, `${oneline}\n`, "utf8");
  }
  const meta = {
    filter_id: spec.filterId,
    surface: opts.surface,
    nonce: opts.nonce,
    probe_sha256: probeSha256,
    matches: spec.matches,
    module_count: modules.size,
    out_path: opts.outPath || null,
    oneline_out_path: opts.onelineOutPath || null,
  };
  if (opts.metaOutPath) {
    mkdirSync(dirname(opts.metaOutPath), { recursive: true });
    writeFileSync(opts.metaOutPath, `${JSON.stringify(meta, null, 2)}\n`, "utf8");
  }
  process.stdout.write(`${JSON.stringify(meta)}\n`);
}

try {
  main();
} catch (err) {
  process.stderr.write(`live_probe_builder: ${err instanceof Error ? err.message : String(err)}\n`);
  process.exit(1);
}
