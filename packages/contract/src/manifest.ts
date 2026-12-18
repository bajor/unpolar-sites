export type SiteId = string & { readonly __brand: "SiteId" };

export type RegistrableDomain = string & { readonly __brand: "RegistrableDomain" };

export type LiteralHttpsMatchPattern = string & {
  readonly __brand: "LiteralHttpsMatchPattern";
};

export interface PluginManifest {
  readonly schema: 1;
  readonly siteId: SiteId;
  readonly name: string;
  readonly matches: readonly LiteralHttpsMatchPattern[];
  readonly canonicalDomainAliases?: Readonly<Record<RegistrableDomain, RegistrableDomain>>;
  readonly reads: readonly string[];
}
