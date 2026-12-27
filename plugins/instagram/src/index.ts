import { CONTRACT_VERSION, type SitePlugin } from "@unpolar/sites-contract";
import {
  discoverInstagramItems,
  extractInstagramText,
  instagramPresentationAnchors,
  matchesInstagramPage,
} from "./extraction.js";
import { InstagramIdentityTracker } from "./identity.js";
import { INSTAGRAM_MANIFEST } from "./manifest.js";

export type { EphemeralItemId } from "./identity.js";
export { INSTAGRAM_MANIFEST } from "./manifest.js";

export function createInstagramPlugin(): SitePlugin {
  const tracker = new InstagramIdentityTracker();
  const plugin: SitePlugin = {
    contractVersion: CONTRACT_VERSION,
    manifest: INSTAGRAM_MANIFEST,
    matchesPage: (url, document) => matchesInstagramPage(url, document),
    discoverItems: (root, document) => discoverInstagramItems(root, document),
    extractText: (item, bounds) => extractInstagramText(item, bounds),
    identifyItem: (item, document) => tracker.identify(item, document),
    snapshotItem: (item, document, bounds) => tracker.snapshot(item, document, bounds),
    presentationAnchors: (item) => instagramPresentationAnchors(item),
  };
  return Object.freeze(plugin);
}

export const instagramPlugin: SitePlugin = createInstagramPlugin();
