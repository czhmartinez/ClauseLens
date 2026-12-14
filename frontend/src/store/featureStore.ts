/* 功能可见性开关的运行时状态（登录后拉一次；管理员改动后刷新页面即生效）。
   只做入口显隐，接口侧由后端 `require_feature` 独立拦截——前端状态不构成权限。 */
import { create } from "zustand";

import { api } from "@/lib/api";
import { DEFAULT_FLAGS, featureAllows, FEATURE_KEYS, type FeatureKey, type FeatureState } from "@/lib/features";
import { useAuthStore } from "@/store/authStore";

interface FeatureFlagState {
  flags: Record<FeatureKey, FeatureState>;
  loaded: boolean;
  /** force=true 强制重拉（管理员在设置页改完开关后让导航立即跟上）。 */
  load: (force?: boolean) => Promise<void>;
}

export const useFeatureStore = create<FeatureFlagState>((set, get) => ({
  flags: { ...DEFAULT_FLAGS },
  loaded: false,

  load: async (force = false) => {
    if (get().loaded && !force) return;
    // 未登录（登出瞬间/首屏前）不发请求：否则只会在控制台留下一串 401
    if (!useAuthStore.getState().token) return;
    try {
      const r = await api.getFeatures();
      const flags = { ...DEFAULT_FLAGS };
      for (const k of FEATURE_KEYS) {
        const v = r.features?.[k];
        if (v === "all" || v === "staff" || v === "off") flags[k] = v;
      }
      set({ flags, loaded: true });
    } catch {
      // 拉不到就按全开渲染（fail-open），后端仍会按真实开关拦截
      set({ loaded: true });
    }
  },
}));

/** 当前用户对该功能是否可见（登录角色参与 `staff` 档判定）。 */
export function useFeatureVisible(key: FeatureKey): boolean {
  const state = useFeatureStore((s) => s.flags[key]);
  const role = useAuthStore((s) => s.user?.role ?? null);
  return featureAllows(state, role);
}

/** 非 hook 场景（事件回调里取当前值）。 */
export function isFeatureVisible(key: FeatureKey): boolean {
  const state = useFeatureStore.getState().flags[key];
  const role = useAuthStore.getState().user?.role ?? null;
  return featureAllows(state, role);
}
