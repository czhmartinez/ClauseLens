import { create } from "zustand";

import { api, ApiError } from "@/lib/api";
import type { GateStandard, QualityReport } from "@/lib/types";

interface GateState {
  standard: GateStandard | null;
  report: QualityReport | null;
  evalRunId: number | null;
  emptyMsg: string | null;     // 评测集为空时的提示
  loadingStd: boolean;
  running: boolean;
  err: string | null;

  loadStandard: () => Promise<void>;
  run: (baselineRunId?: number) => Promise<void>;
}

export const useGateStore = create<GateState>((set) => ({
  standard: null,
  report: null,
  evalRunId: null,
  emptyMsg: null,
  loadingStd: false,
  running: false,
  err: null,

  loadStandard: async () => {
    set({ loadingStd: true, err: null });
    try {
      const standard = await api.gateStandard();
      set({ standard, loadingStd: false });
    } catch (e) {
      const msg = e instanceof ApiError ? `加载标准失败（${e.status}）` : "加载标准失败，请检查后端是否运行。";
      set({ loadingStd: false, err: msg });
    }
  },

  run: async (baselineRunId) => {
    set({ running: true, err: null, emptyMsg: null });
    try {
      const res = await api.runEval(baselineRunId);
      if (!res.report) {
        // 评测集为空：后端把提示放在 metrics.status
        const status = (res.metrics as { status?: string } | null)?.status ?? "评测集为空，请先导入评测用例。";
        set({ running: false, report: null, evalRunId: res.eval_run_id, emptyMsg: status });
        return;
      }
      set({ running: false, report: res.report, evalRunId: res.eval_run_id });
    } catch (e) {
      let msg = "运行评测失败，请检查后端是否运行。";
      if (e instanceof ApiError) {
        msg = e.status === 403
          ? "运行评测需管理员 / 法务 / 财务权限（当前账号无权限）。门槛标准仍可查看。"
          : `运行评测失败（${e.status}）：${e.message.slice(0, 160)}`;
      }
      set({ running: false, err: msg });
    }
  },
}));
