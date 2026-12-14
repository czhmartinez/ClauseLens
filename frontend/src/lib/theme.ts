// 图表调色板中央仓库（Light / Dark 成对 · 与 Design-ClauseLens2030 §03 色板对齐）
// 单色橙阶(橙)+ 风险红/成功绿/暖金（语义色 · spec v1.5 §03）
export interface RiskTone { 高: string; 中: string; 低: string }
export interface ChartPalette {
  trend: string; axis: string; track: string;
  risk: RiskTone;
  gate: { pass: string; confirm: string; fail: string };
  bar: string; label: string; center: string;
}

export const CHART_LIGHT: ChartPalette = {
  trend: "#0758BF", axis: "#5E6A81", track: "#E4EAF3",
  risk: { 高: "#A71E2B", 中: "#7C4B00", 低: "#146749" },
  gate: { pass: "#146749", confirm: "#7C4B00", fail: "#A71E2B" },
  bar: "#0758BF", label: "#29374B", center: "#182131",
};

export const CHART_DARK: ChartPalette = {
  // 纯黑基底暗色（ClauseLens renew）：橙阶提亮保对比，风险三档同浅色系
  trend: "#8EBCFF", axis: "rgba(255,255,255,.30)", track: "rgba(255,255,255,.10)",
  risk: { 高: "#EBA99D", 中: "#E7CD97", 低: "#C3CDA9" },
  gate: { pass: "#C3CDA9", confirm: "#E7CD97", fail: "#EBA99D" },
  bar: "#8EBCFF", label: "rgba(255,255,255,.72)", center: "rgba(255,255,255,.92)",
};

export const TOKENS = {
  ink: { fact: "#182131", forecast: "#6A9BCC", opinion: "#29374B", assumption: "#7C4B00" },
};

/** Apply persisted theme to <html> before first paint (avoid FOUC). */
export function applyTheme() {
  if (typeof window === "undefined" || typeof document === "undefined") return;
  const saved = window.localStorage.getItem("clauselens-theme");
  const prefers = window.matchMedia?.("(prefers-color-scheme: dark)").matches;
  const theme = saved === "dark" || saved === "light" ? saved : (prefers ? "dark" : "light");
  document.documentElement.classList.toggle("dark", theme === "dark");
}
