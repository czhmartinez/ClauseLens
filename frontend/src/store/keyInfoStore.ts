import { create } from "zustand";

import { api, ApiError } from "@/lib/api";
import { toast } from "@/components/ui/feedback";
import type { KeyInfoResponse, OpinionComputeOptions } from "@/lib/types";

type TaskKind = "compute" | "save" | "financial";
interface KeyInfoTaskState {
  contractId: number | null;
  tasks: Record<number, { kind: TaskKind; startedAt: number }>;
  completions: Record<number, { kind: TaskKind; succeeded: boolean; sequence: number }>;
  setContract: (id: number | null) => void;
  // 返回本次结果（同一合同已有任务在跑时为 null）：接入页一键流程要据此显示完成状态
  compute: (id: number, refresh: boolean, ctype?: string) => Promise<KeyInfoResponse | null>;
  save: (id: number, fields: Record<string, string>, version: number) => Promise<void>;
  generateFinancial: (id: number, options?: OpinionComputeOptions) => Promise<void>;
}

// 长任务跨页面继续运行；只发布完成通知，业务结果每次从服务端读取。
export const useKeyInfoStore = create<KeyInfoTaskState>((set, get) => {
  async function run(id: number, kind: TaskKind, action: () => Promise<KeyInfoResponse>): Promise<KeyInfoResponse | null> {
    if (get().tasks[id]) return null;
    set((s) => ({ tasks: { ...s.tasks, [id]: { kind, startedAt: Date.now() } } }));
    let succeeded = false;
    let result: KeyInfoResponse | null = null;
    try {
      const data = await action();
      succeeded = true;
      result = data;
      if (data.financial_opinion?.state === "failed") {
        toast.info(kind === "financial" ? "财务意见生成失败，请查看原因并重试" : "关键信息已保存，财务意见生成失败，请查看原因并重试");
      } else if (kind === "financial") toast.ok("财务意见已更新，请核对审核结论");
      else toast.ok(data.financial_opinion ? "关键信息与财务意见已更新，请核对审核结论" : "关键信息已更新");
    } catch (e) {
      let message = "更新失败，请刷新查看已保存结果后重试。";
      if (e instanceof ApiError) {
        try { message = String(JSON.parse(e.message)?.detail ?? `请求失败（${e.status}）`); }
        catch { message = e.message || `请求失败（${e.status}）`; }
      }
      toast.danger(message);
    } finally {
      set((s) => {
        const tasks = { ...s.tasks };
        delete tasks[id];
        return { tasks, completions: { ...s.completions, [id]: {
          kind, succeeded, sequence: (s.completions[id]?.sequence ?? 0) + 1,
        } } };
      });
    }
    return result;
  }
  return {
    contractId: null, tasks: {}, completions: {},
    setContract: (id) => set({ contractId: id }),
    compute: (id, refresh, ctype) => run(id, "compute", () => api.computeKeyInfo(id, refresh, ctype)),
    save: async (id, fields, version) => { await run(id, "save", () => api.updateKeyInfo(id, fields, version)); },
    generateFinancial: async (id, options) => { await run(id, "financial", async () => {
      await api.computeFinancialOpinion(id, options);
      return api.getKeyInfo(id);
    }); },
  };
});
