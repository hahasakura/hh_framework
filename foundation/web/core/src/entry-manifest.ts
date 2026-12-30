export interface EntryRule {
  readonly apiBasePaths: readonly string[];
  readonly loginPaths: readonly string[];
  readonly featureFlags: readonly string[];
}

export interface EntryManifest {
  readonly apps: Readonly<Record<string, EntryRule>>;
}

/**
 * Controlled entry manifest. Runtime configuration can only reference values
 * declared here; it cannot authorize itself.
 */
export const DEFAULT_ENTRY_MANIFEST: EntryManifest = Object.freeze({
  apps: Object.freeze({
    'sandbox-web': Object.freeze({
      apiBasePaths: Object.freeze(['/', '/api']),
      loginPaths: Object.freeze(['/login']),
      featureFlags: Object.freeze(['baseRuntime', 'probeRefresh']),
    }),
  }),
});

export function entryRule(manifest: EntryManifest, appId: string): EntryRule | undefined {
  if (!manifest || typeof manifest !== 'object' || !manifest.apps) return undefined;
  if (!Object.prototype.hasOwnProperty.call(manifest.apps, appId)) return undefined;
  return manifest.apps[appId];
}