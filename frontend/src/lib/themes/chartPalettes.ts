import { type ChartPalette } from "@/lib/theme";
import type { DesignSystem, ResolvedColorMode } from "./types";

import { CHART_LIGHT, CHART_DARK } from "@/lib/theme";

export const CHART_PALETTES: Record<DesignSystem, Record<ResolvedColorMode, ChartPalette>> = {
  apple: { light: CHART_LIGHT, dark: CHART_DARK },
};

export function getChartPalette(designSystem: DesignSystem, mode: ResolvedColorMode): ChartPalette {
  return CHART_PALETTES[designSystem][mode];
}
