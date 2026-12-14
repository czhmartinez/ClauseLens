import type { DesignSystem } from "./types";

export interface DesignSystemMeta {
  id: DesignSystem;
  label: string;
  description: string;
}

export const THEME_REGISTRY: Record<DesignSystem, DesignSystemMeta> = {
  apple: {
    id: "apple",
    label: "ClauseLens",
    description: "Apple-inspired workspace",
  },
};
