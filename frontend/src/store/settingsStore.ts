import { create } from "zustand";

import { api, ApiError } from "@/lib/api";
import type { AppSettings, AppSettingsPatch, ProviderInfo, ProviderPatch, ProviderTestResult } from "@/lib/types";

// provider 三档与运行时开关都可改（管理员；分别写 provider_override / app_setting 表），
// **环境变量仍是默认值**：没覆盖过的项照旧走 env。COMPLIANT_TIER 不可改（红线2 信任锚，只读展示）。
interface SettingsState {
  providers: ProviderInfo[];
  loading: boolean;
  err: string | null;
  testing: string | null;                         // 正在测试的 tier
  testResult: Record<string, ProviderTestResult>; // tier -> 探活结果
  saving: string | null;                          // 正在保存的 tier
  load: () => Promise<void>;
  test: (tier: string) => Promise<void>;
  save: (tier: string, patch: ProviderPatch) => Promise<boolean>;
  appSettings: AppSettings | null;                // 智能体编排 / 联网查法条 / OCR 等全局开关
  savingApp: boolean;
  loadApp: () => Promise<void>;
  saveApp: (patch: AppSettingsPatch) => Promise<boolean>;
}

function describe(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    if (e.status === 403) return "需管理员权限（当前账号无权访问系统设置）。";
    return `${fallback}（${e.status}）：${e.message.slice(0, 160)}`;
  }
  return `${fallback}，请检查后端是否运行。`;
}

export const useSettingsStore = create<SettingsState>((set, get) => ({
  providers: [],
  loading: false,
  err: null,
  testing: null,
  saving: null,
  testResult: {},
  appSettings: null,
  savingApp: false,

  load: async () => {
    set({ loading: true, err: null });
    try {
      const { providers } = await api.getProviders();
      set({ providers, loading: false });
    } catch (e) {
      set({ loading: false, err: describe(e, "加载配置失败") });
    }
  },

  test: async (tier) => {
    set({ testing: tier });
    try {
      const res = await api.testProvider(tier);
      set((s) => ({ testing: null, testResult: { ...s.testResult, [tier]: res } }));
    } catch (e) {
      set((s) => ({
        testing: null,
        testResult: {
          ...s.testResult,
          [tier]: { ok: false, tier, model: "", base_url: "", api_style: "", detail: describe(e, "测试失败") },
        },
      }));
    }
  },

  save: async (tier, patch) => {
    set({ saving: tier, err: null });
    try {
      const current = get().providers.find((p) => p.tier === tier);
      if (!current) throw new Error("配置不存在，请刷新后重试");
      const updated = await api.patchProvider(tier, patch, current.version);
      // 只换这一档：别整表重拉，会把别的卡片正在编辑的内容顶掉。
      set((s) => ({ saving: null, providers: s.providers.map((p) => (p.tier === tier ? updated : p)) }));
      return true;
    } catch (e) {
      set({ saving: null, err: describe(e, "保存失败") });
      return false;
    }
  },

  loadApp: async () => {
    try {
      set({ appSettings: await api.getAppSettings() });
    } catch (e) {
      set({ err: describe(e, "加载智能体设置失败") });
    }
  },

  // 后端 PUT 回的就是改完之后的整份视图（含 overridden / 熔断器状态），直接换上，
  // 不再多拉一次 —— 也避免"保存成功但界面还是旧值"那一瞬间的错觉。
  saveApp: async (patch) => {
    set({ savingApp: true, err: null });
    try {
      const current = get().appSettings;
      if (!current) throw new Error("配置未加载，请刷新后重试");
      set({ savingApp: false, appSettings: await api.putAppSettings(patch, current.versions) });
      return true;
    } catch (e) {
      set({ savingApp: false, err: describe(e, "保存开关失败") });
      return false;
    }
  },
}));
