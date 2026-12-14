import { create } from "zustand";

import { api, ApiError } from "@/lib/api";
import type { ReviewListFilters, ReviewListItem } from "@/lib/types";

// 审查历史（§7 持久化 / GET /reviews）：筛选 + 分页 + 列表。
// 筛选条与页码存 store：切页再回来不丢；改任一筛选回到第 1 页。
export interface HistoryFilters {
  ctype: string;
  sensitivity: string;
  gate: string;
  q: string;
  date_from: string;
  date_to: string;
}

const EMPTY_FILTERS: HistoryFilters = { ctype: "", sensitivity: "", gate: "", q: "", date_from: "", date_to: "" };

interface HistoryState {
  items: ReviewListItem[];
  total: number;
  page: number;
  size: number;
  filters: HistoryFilters;
  loading: boolean;
  err: string | null;
  deletingId: number | null;
  batchBusy: boolean;

  setFilter: (k: keyof HistoryFilters, v: string) => void;
  resetFilters: () => void;
  setPage: (p: number) => void;
  load: () => Promise<void>;
  remove: (id: number) => Promise<void>;
  batchRemove: (ids: number[]) => Promise<{ deleted: number[]; skipped: { review_id: number; reason: string }[] } | null>;
}

export const useHistoryStore = create<HistoryState>((set, get) => ({
  items: [],
  total: 0,
  page: 1,
  size: 20,
  filters: { ...EMPTY_FILTERS },
  loading: false,
  err: null,
  deletingId: null,
  batchBusy: false,

  // 改筛选回到第 1 页（避免停在越界页码看空列表）
  setFilter: (k, v) => set((s) => ({ filters: { ...s.filters, [k]: v }, page: 1 })),
  resetFilters: () => set({ filters: { ...EMPTY_FILTERS }, page: 1 }),
  setPage: (page) => set({ page }),

  load: async () => {
    const { page, size, filters } = get();
    set({ loading: true, err: null });
    try {
      const params: ReviewListFilters = { page, size, ...filters };
      const res = await api.listReviews(params);
      set({ items: res.items, total: res.total, page: res.page, size: res.size, loading: false });
    } catch (e) {
      const msg = e instanceof ApiError ? `加载历史失败（${e.status}）` : "加载历史失败，请检查后端是否运行。";
      set({ loading: false, err: msg, items: [], total: 0 });
    }
  },

  remove: async (id) => {
    set({ deletingId: id, err: null });
    try {
      await api.deleteReview(id);
      // 行淡出微交互：先让该行 opacity-0 过渡 200ms 再重拉（reduced-motion 跳过延时）
      if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
        await new Promise((r) => setTimeout(r, 200));
      }
      const { page, items } = get();
      // 删的是当前页唯一一条且非首页 → 退回上一页（effect 会重拉），否则原页重拉
      if (items.length === 1 && page > 1) set({ deletingId: null, page: page - 1 });
      else { await get().load(); set({ deletingId: null }); }
    } catch (e) {
      // 404=记录已不存在（可能他处/他人已删，或列表为旧数据）→ 自愈：静默刷新，不当报错
      if (e instanceof ApiError && e.status === 404) {
        await get().load();
        set({ deletingId: null });
        return;
      }
      const msg = e instanceof ApiError
        ? (e.status === 403 ? "无权删除：仅管理员或创建者本人可删该记录。" : `删除失败（${e.status}）`)
        : "删除失败，请检查后端是否运行。";
      set({ deletingId: null, err: msg });
    }
  },

  batchRemove: async (ids) => {
    if (ids.length === 0) return null;
    set({ batchBusy: true, err: null });
    try {
      const res = await api.batchDeleteReviews(ids);
      await get().load();
      const { items, page } = get();
      if (items.length === 0 && page > 1) set({ batchBusy: false, page: page - 1 });
      else {
        const noPerm = res.skipped.filter((s) => s.reason === "无权限").length;
        set({ batchBusy: false, err: noPerm > 0 ? `${noPerm} 条无权限已跳过；其余已删除。` : null });
      }
      return res;
    } catch (e) {
      const msg = e instanceof ApiError ? `批量删除失败（${e.status}）` : "批量删除失败，请检查后端是否运行。";
      set({ batchBusy: false, err: msg });
      return null;
    }
  },
}));
