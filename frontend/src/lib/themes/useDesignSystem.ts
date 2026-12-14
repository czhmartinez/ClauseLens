import { useThemeStore } from "@/store/themeStore";
import type { DesignSystem, ResolvedColorMode } from "./types";

export function useDesignSystem(): DesignSystem {
  return useThemeStore((s) => s.designSystem);
}

export function useResolvedMode(): ResolvedColorMode {
  return useThemeStore((s) => s.resolvedMode);
}
