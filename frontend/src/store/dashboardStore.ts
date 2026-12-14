import { create } from "zustand";

import { api, ApiError } from "@/lib/api";
import type { DashboardReadiness, DashboardStats, DashboardTodo } from "@/lib/types";

// 首页驾驶舱：KPI/趋势/风险结构 + 待办/最近高危 + 上线准备（决策层）。纯读，切周期重拉。
type Period = "month" | "quarter" | "year";

interface DashboardState {
  stats: DashboardStats | null;
  todo: DashboardTodo | null;
  period: Period;
  loading: boolean;
  err: string | null;
  readiness: DashboardReadiness | null;
  readinessLoading: boolean;
  setPeriod: (p: Period) => void;
  load: () => Promise<void>;
  /** 仅决策层调用（业务角色 403）；静默失败不影响主页。 */
  loadReadiness: () => Promise<void>;
}

export const useDashboardStore = create<DashboardState>((set, get) => ({
  stats: null,
  todo: null,
  period: "month",
  loading: false,
  err: null,
  readiness: null,
  readinessLoading: false,

  setPeriod: (period) => set({ period }),

  load: async () => {
    set({ loading: true, err: null });
    try {
      const [stats, todo] = await Promise.all([
        api.dashboardStats(get().period),
        api.dashboardTodo(8),
      ]);
      set({ stats, todo, loading: false });
    } catch (e) {
      const msg = e instanceof ApiError ? `加载驾驶舱失败（${e.status}）` : "加载驾驶舱失败，请检查后端是否运行。";
      set({ loading: false, err: msg });
    }
  },

  loadReadiness: async () => {
    set({ readinessLoading: true });
    try {
      const readiness = await api.dashboardReadiness();
      set({ readiness, readinessLoading: false });
    } catch {
      set({ readinessLoading: false }); // 静默：主页不因就绪度失败而坏
    }
  },
}));
