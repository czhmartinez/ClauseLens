export type DesignSystem = "apple";
export type ColorModePreference = "light" | "dark" | "system";
export type ResolvedColorMode = "light" | "dark";

export interface ThemeState {
  designSystem: DesignSystem;
  mode: ColorModePreference;
  resolvedMode: ResolvedColorMode;
  setDesignSystem: (ds: DesignSystem) => void;
  setMode: (m: ColorModePreference) => void;
  toggleMode: () => void;
}

export const DESIGN_SYSTEMS: DesignSystem[] = ["apple"];

export const DESIGN_SYSTEM_LABELS: Record<DesignSystem, string> = {
  apple: "ClauseLens",
};

export const COLOR_MODE_LABELS: Record<ColorModePreference, string> = {
  light: "浅色",
  dark: "深色",
  system: "跟随系统",
};

export const STORAGE_KEYS = {
  designSystem: "st-design-system",
  colorMode: "st-color-mode",
  legacyTheme: "clauselens-theme",
};

export const HTML_ATTRS = {
  designSystem: "data-design-system",
  theme: "data-theme",
};
