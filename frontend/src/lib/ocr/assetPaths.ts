/** Resolve public deployment assets from Vite's configured base, not the page URL. */
export function ocrAssetPath(relativePath: string, base = import.meta.env.BASE_URL): string {
  return `${base.endsWith("/") ? base : base + "/"}${relativePath}`;
}
