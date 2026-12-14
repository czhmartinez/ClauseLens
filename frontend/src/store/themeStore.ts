import { create } from "zustand";

import {
  applyDesignSystem,
  applyResolvedMode,
  type ColorModePreference,
  type DesignSystem,
  type ResolvedColorMode,
  resolveMode,
  readPersistedTheme,
  SYSTEM_DARK_QUERY,
  writePersistedTheme,
} from "@/lib/themes";

interface ThemeState {
  designSystem: DesignSystem;
  mode: ColorModePreference;
  resolvedMode: ResolvedColorMode;
  setDesignSystem: (ds: DesignSystem) => void;
  setMode: (m: ColorModePreference) => void;
  toggleMode: () => void;
}

function initialDesignSystem(): DesignSystem { return "apple"; }

function initialMode(): ColorModePreference {
  return readPersistedTheme()?.mode ?? "system";
}

const initialDesignSystemValue = initialDesignSystem();
const initialModeValue = initialMode();
const initialResolvedMode =
  typeof window === "undefined" ? "light" : resolveMode(initialModeValue);

export const useThemeStore = create<ThemeState>((set, get) => ({
  designSystem: initialDesignSystemValue,
  mode: initialModeValue,
  resolvedMode: initialResolvedMode,

  setDesignSystem: (ds) => {
    const { mode } = get();
    const resolved = resolveMode(mode);
    set({ designSystem: ds, resolvedMode: resolved });
    applyDesignSystem(ds);
    applyResolvedMode(resolved);
    writePersistedTheme(ds, mode);
  },

  setMode: (m) => {
    const { designSystem } = get();
    const resolved = resolveMode(m);
    set({ mode: m, resolvedMode: resolved });
    applyResolvedMode(resolved);
    writePersistedTheme(designSystem, m);
  },

  toggleMode: () => {
    const { designSystem, mode, resolvedMode } = get();
    // toggle 只在 light/dark 之间切换；若当前是 system，则基于 resolvedMode 切到对立显式模式
    const next: ColorModePreference =
      mode === "dark" ? "light" : mode === "light" ? "dark" : resolvedMode === "dark" ? "light" : "dark";
    const resolved = resolveMode(next);
    set({ mode: next, resolvedMode: resolved });
    applyResolvedMode(resolved);
    writePersistedTheme(designSystem, next);
  },
}));

/** Keep the document and React consumers in sync when the system preference changes. */
export function watchSystemAppearance() {
  if (typeof window === "undefined" || !window.matchMedia) return () => {};
  const query = window.matchMedia(SYSTEM_DARK_QUERY);
  const update = () => {
    const { mode, resolvedMode } = useThemeStore.getState();
    if (mode !== "system") return;
    const resolved = resolveMode(mode);
    if (resolvedMode === resolved) return;
    applyResolvedMode(resolved);
    useThemeStore.setState({ resolvedMode: resolved });
  };
  query.addEventListener("change", update);
  update();
  return () => query.removeEventListener("change", update);
}
