import {
  type ColorModePreference,
  type DesignSystem,
  type ResolvedColorMode,
  HTML_ATTRS,
  STORAGE_KEYS,
} from "./types";

function isColorModePreference(v: unknown): v is ColorModePreference {
  return v === "light" || v === "dark" || v === "system";
}

export const SYSTEM_DARK_QUERY = "(prefers-color-scheme: dark)";

export function getSystemColorMode(): ResolvedColorMode {
  if (typeof window === "undefined") return "light";
  return window.matchMedia?.(SYSTEM_DARK_QUERY).matches ? "dark" : "light";
}

export function resolveMode(mode: ColorModePreference): ResolvedColorMode {
  if (mode === "system") return getSystemColorMode();
  return mode;
}

export interface PersistedTheme {
  designSystem: DesignSystem;
  mode: ColorModePreference;
}

export function readPersistedTheme(): PersistedTheme | null {
  if (typeof window === "undefined") return null;

  try {
    const modeRaw = window.localStorage.getItem(STORAGE_KEYS.colorMode);
    if (isColorModePreference(modeRaw)) return { designSystem: "apple", mode: modeRaw };
    const legacy = window.localStorage.getItem(STORAGE_KEYS.legacyTheme);
    if (legacy === "light" || legacy === "dark") return { designSystem: "apple", mode: legacy };
  } catch { /* storage can be disabled */ }

  return null;
}

export function writePersistedTheme(designSystem: DesignSystem, mode: ColorModePreference): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(STORAGE_KEYS.designSystem, designSystem);
    window.localStorage.setItem(STORAGE_KEYS.colorMode, mode);
  } catch { /* the current page still uses the chosen mode */ }
}

export function applyDesignSystem(designSystem: DesignSystem): void {
  if (typeof document === "undefined") return;
  document.documentElement.setAttribute(HTML_ATTRS.designSystem, designSystem);
}

export function applyResolvedMode(resolvedMode: ResolvedColorMode): void {
  if (typeof document === "undefined") return;
  document.documentElement.setAttribute(HTML_ATTRS.theme, resolvedMode);
  document.documentElement.classList.toggle("dark", resolvedMode === "dark");
}

export function applyTheme(partial?: Partial<PersistedTheme>): PersistedTheme {
  const persisted = readPersistedTheme();
  const designSystem = "apple";
  const mode = partial?.mode ?? persisted?.mode ?? "system";
  const resolvedMode = resolveMode(mode);

  applyDesignSystem(designSystem);
  applyResolvedMode(resolvedMode);

  return { designSystem, mode };
}
