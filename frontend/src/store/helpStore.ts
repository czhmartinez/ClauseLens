/* 帮助中心 + 首登引导状态。引导已看标记走 localStorage（st-onboarded-v1:{name}），
   按用户名隔离、非敏感、不改后端 schema；token 不落盘红线不破。 */
import { create } from "zustand";

export type HelpTab = "page" | "manual" | "glossary";

export const onboardKey = (name: string) => `st-onboarded-v2:${name}`;   // v2：过程引导改造后全量重触达一次
export const shouldShowOnboarding = (name: string) => !localStorage.getItem(onboardKey(name));
export const markOnboarded = (name: string) => localStorage.setItem(onboardKey(name), "1");

// 到步提示（StepTip）与卡住救援（StuckBanner）标记：同款按用户名隔离的 localStorage 一次性标记。
export const stepTipKey = (name: string, step: string) => `st-steptip-v1:${name}:${step}`;
export const seenStepTip = (name: string, step: string) => !!localStorage.getItem(stepTipKey(name, step));
export const markStepTip = (name: string, step: string) => localStorage.setItem(stepTipKey(name, step), "1");
export const stuckKey = (name: string) => `st-stuck-v1:${name}`;
export const stuckDismissed = (name: string) => !!localStorage.getItem(stuckKey(name));
export const markStuckDismissed = (name: string) => localStorage.setItem(stuckKey(name), "1");

interface HelpState {
  helpOpen: boolean;
  tab: HelpTab;
  glossaryQ: string;
  glossaryTermKey?: string;
  onboardingOpen: boolean;
  openHelp: (tab?: HelpTab, glossaryTermKey?: string) => void;
  closeHelp: () => void;
  openOnboarding: () => void;
  /** 跳过/完成同路径：有 name 即写已看标记（引导内容版本升级时 bump v1 重新触达）。 */
  finishOnboarding: (name?: string) => void;
}

export const useHelpStore = create<HelpState>((set) => ({
  helpOpen: false,
  tab: "page",
  glossaryQ: "",
  onboardingOpen: false,
  openHelp: (tab = "page", glossaryTermKey) =>
    set({ helpOpen: true, tab, ...(glossaryTermKey !== undefined ? { glossaryTermKey, glossaryQ: "" } : {}) }),
  closeHelp: () => set({ helpOpen: false }),
  openOnboarding: () => set({ onboardingOpen: true, helpOpen: false }),
  finishOnboarding: (name) => {
    if (name) markOnboarded(name);
    set({ onboardingOpen: false });
  },
}));
