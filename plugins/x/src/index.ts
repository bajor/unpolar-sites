import { CONTRACT_VERSION, type SitePlugin } from "@unpolar/sites-contract";
import { discoverXItems, extractXText, matchesXPage, xPresentationAnchors } from "./extraction.js";
import { XIdentityTracker } from "./identity.js";
import { X_MANIFEST } from "./manifest.js";

export { X_MANIFEST } from "./manifest.js";

export function createXPlugin(): SitePlugin {
  const tracker = new XIdentityTracker();
  const plugin: SitePlugin = {
    contractVersion: CONTRACT_VERSION,
    manifest: X_MANIFEST,
    matchesPage: (url, document) => matchesXPage(url, document),
    discoverItems: (root, document) => discoverXItems(root, document),
    extractText: (item, bounds) => extractXText(item, bounds),
    identifyItem: (item, document) => tracker.identify(item, document),
    snapshotItem: (item, document, bounds) => tracker.snapshot(item, document, bounds),
    presentationAnchors: (item) => xPresentationAnchors(item),
  };
  return Object.freeze(plugin);
}

export const xPlugin: SitePlugin = createXPlugin();
