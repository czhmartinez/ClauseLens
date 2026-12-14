import {tr, trf} from "@/locale/language";
import { useEffect, useRef, useState, type MouseEvent } from "react";
import { confirmDialog } from "@/components/ui/ConfirmDialog";
import { toast, EmptyState, Skeleton } from "@/components/ui/feedback";
import { Badge } from "@/components/ui/Badge";
import { Hint } from "@/components/ui/Hint";
import { useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Select";
import { DatePicker } from "@/components/ui/DatePicker";
import { api, ApiError } from "@/lib/api";
import { formatBeijingTime } from "@/lib/time";
import { contractTypeItems, SENSITIVITIES } from "@/lib/contractTypes";
import { STAFF_ROLES } from "@/lib/features"; // 内部岗 = 决策层（管理员/法务/财务），与后端可见口径一致
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import type { ContractSession, ReviewListItem } from "@/lib/types";
import { useAuthStore } from "@/store/authStore";
import { useFeatureVisible } from "@/store/featureStore";
import { useHistoryStore } from "@/store/historyStore";
import { useIntakeStore } from "@/store/intakeStore";
// ── 设计系统条件映射（clauselens 分支 = 改造前原类名，像素不变）─────────────────
// 说明：border-danger / bg-danger/10 / bg-clay/5 / border-clay-tint / bg-clay-tint/20 /
// ring-clay / bg-text / text-paper 等是 Tailwind 静态色或透明度变体，桥接层覆写不到，
// 在 Gemini/ChatGPT 下会漏出 ClauseLens 暖色，必须按设计系统分流。
const PANEL_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-lg",
};
const ITEM_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
const INPUT_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
const BADGE_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded",
};
const BTN_SM_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
const DANGER_BAR: Record<DesignSystem, string> = {
    apple: "border-danger bg-danger/10",
};
const DANGER_SOFT: Record<DesignSystem, string> = {
    apple: "border-danger bg-danger/10 text-danger hover:bg-danger/20",
};
const ROW_HOVER: Record<DesignSystem, string> = {
    apple: "hover:bg-clay/5",
};
const RESUME_PANEL: Record<DesignSystem, string> = {
    apple: "border-clay-tint bg-clay-tint/20",
};
const CHECKED_RING: Record<DesignSystem, string> = {
    apple: "ring-1 ring-clay",
};
const RESUME_BTN: Record<DesignSystem, string> = {
    apple: "bg-text text-paper",
};
// 续审阶段徽标：显示已完成阶段 + 下一步提示。
function stageInfo(stage: string): {
    tone: "warning" | "neutral";
    label: string;
} {
    if (stage === "内规")
        return { tone: "warning", label: "内规已审 · 待常法" };
    return { tone: "neutral", label: "已解析 · 待内规" }; // 解析
}
const GATE_OPTIONS = ["通过", "通过但需确认", "未通过"];
type BadgeTone = "neutral" | "success" | "warning" | "danger";
function gateBadge(s: string | null): {
    tone: BadgeTone;
    label: string;
} {
    if (!s)
        return { tone: "neutral", label: "—" };
    if (s === "通过")
        return { tone: "success", label: s };
    if (s === "通过但需确认")
        return { tone: "warning", label: s };
    return { tone: "danger", label: s }; // 未通过
}
function sensTone(s: string): BadgeTone {
    if (s === "涉密" || s === "海外敏感")
        return "danger";
    if (s === "含商业秘密")
        return "warning";
    return "neutral"; // 一般国内
}
function fmtAmount(n: number | null): string {
    if (n === null || n === undefined || n === 0)
        return "—";
    if (n >= 1e8)
        return `¥${(n / 1e8).toFixed(n >= 1e10 ? 0 : 1)}亿`;
    if (n >= 1e4)
        return `¥${(n / 1e4).toFixed(n >= 1e6 ? 0 : 1)}万`;
    return `¥${n.toLocaleString("zh-CN")}`;
}
// 合规证据列（红线2）：涉密/海外敏感记录展示实际走的合规端点档位，一般国内可省略（默认 domestic）。
function routeLabel(it: ReviewListItem): string | null {
    if (!it.route)
        return null;
    if (it.sensitivity === "涉密" || it.sensitivity === "海外敏感")
        return it.route;
    return it.route === "domestic" ? null : it.route;
}
type Tab = "completed" | "resuming";
export function HistoryPage() {
    const user = useAuthStore((s) => s.user);
    const [tab, setTab] = useState<Tab>("completed");
    return (<section className="mx-auto flex h-full max-w-6xl flex-col">
      <div>
        <div className="mb-1 font-mono text-[12px] uppercase tracking-widest text-clay">{"" + tr("审查历史") + ""}</div>
        <h1 className="flex items-center gap-1.5 font-serif text-2xl text-text">{"" + tr("历史审核记录") + "          "}<Hint text={tr("删除是彻底的（连同逐条结果），但合同与审计留痕保留。权限：管理员可删任意记录，其他角色仅本人创建的。")} label={tr("删除与权限说明")}/>
        </h1>
        <p className="mt-2 text-sm text-text-2">
          {tab === "completed"
            ? tr("所有已审查合同的归档记录，按时间倒序。点任意一行查看完整双层审查结论与原文批注。")
            : tr("未完成的会话——点「继续」从已完成步骤接着跑；不再需要的可勾选批量删除（连同半成品）。")}
        </p>
        {!STAFF_ROLES.has(user?.role ?? "") && (<p className="mt-1 text-xs text-text-3">{"" + tr("可见范围：仅本人相关的记录（本人发起的审查，或所属合同由本人上传）。需要查看全公司合同请由法务/财务账号处理。") + "          "}</p>)}
      </div>

      {/* 二级 tab */}
      <div className="mt-4 flex items-end gap-1 border-b border-border-strong">
        <TabBtn active={tab === "completed"} onClick={() => setTab("completed")}>{"" + tr("已完成记录") + ""}</TabBtn>
        <TabBtn active={tab === "resuming"} onClick={() => setTab("resuming")}>{"" + tr("断点续审 · 进行中") + ""}</TabBtn>
      </div>

      <div className="mt-4 min-h-0 flex-1">
        {tab === "completed" ? <CompletedTab user={user}/> : <ResumingTab user={user}/>}
      </div>
    </section>);
}
function TabBtn({ active, onClick, children }: {
    active: boolean;
    onClick: () => void;
    children: React.ReactNode;
}) {
    return (<button onClick={onClick} className={`-mb-px rounded-t-md border-b-2 px-4 py-2 text-sm transition-colors ${active ? "border-clay font-medium text-text" : "border-transparent text-text-3 hover:text-text-2"}`}>
      {children}
    </button>);
}
// =============== 已完成记录 ===============
function CompletedTab({ user }: {
    user: {
        name: string;
        role: string;
    } | null;
}) {
    const navigate = useNavigate();
    const canRevision = useFeatureVisible("feature_revision");
    const ds = useDesignSystem();
    const { items, total, page, size, filters, loading, err, deletingId, batchBusy, setFilter, resetFilters, setPage, load, remove, batchRemove } = useHistoryStore();
    const [checked, setChecked] = useState<Set<number>>(new Set());
    // 搜索/筛选用 250ms debounce 避免逐字符敲打触发并发 fetch（会按返回乱序覆盖 items）。
    // 仅 q 输入框需要 debounce（select/date 是离散选项一次性切完）——为简化，整 filters 共用一个 debounce。
    useEffect(() => {
        const t = window.setTimeout(() => { void load(); }, 250);
        return () => window.clearTimeout(t);
    }, [page, filters, load]);
    useEffect(() => { setChecked(new Set()); }, [page, filters]);
    const totalPages = Math.max(1, Math.ceil(total / size));
    const hasFilter = Object.values(filters).some((v) => v !== "");
    const inputCls = `${INPUT_RADIUS[ds]} border border-border bg-surface px-2.5 py-1.5 text-sm`;
    const canDelete = (it: ReviewListItem) => user?.role === "管理员" || (!!user?.name && it.created_by === user.name);
    const deletableOnPage = items.filter(canDelete);
    const allChecked = deletableOnPage.length > 0 && deletableOnPage.every((it) => checked.has(it.review_id));
    function toggleOne(id: number) {
        setChecked((c) => { const n = new Set(c); n.has(id) ? n.delete(id) : n.add(id); return n; });
    }
    function toggleAll() {
        setChecked(allChecked ? new Set() : new Set(deletableOnPage.map((it) => it.review_id)));
    }
    async function handleDelete(e: MouseEvent, it: ReviewListItem) {
        e.stopPropagation();
        if (deletingId || batchBusy)
            return;
        const ok = await confirmDialog(`确定彻底删除「${it.filename ?? "未命名"}」的这条审查记录吗？\n合同与审计留痕保留，但该审查结论不可恢复。`);
        if (ok)
            void remove(it.review_id);
    }
    async function handleBatchDelete() {
        if (checked.size === 0 || batchBusy)
            return;
        const ok = await confirmDialog(`确定彻底删除选中的 ${checked.size} 条审查记录吗？\n合同与审计留痕保留，但这些审查结论不可恢复。`);
        if (!ok)
            return;
        await batchRemove([...checked]);
        setChecked(new Set());
    }
    return (<div className="flex h-full flex-col">
      {/* 筛选条 */}
      <div className={`flex flex-wrap items-center gap-2 ${PANEL_RADIUS[ds]} border border-border-strong bg-surface px-4 py-3`}>
        <input value={filters.q} onChange={(e) => setFilter("q", e.target.value)} placeholder={tr("按合同名搜索…")} className={`${inputCls} w-44`}/>
        <Select value={filters.ctype} onChange={(v) => setFilter("ctype", v)} className={inputCls} options={contractTypeItems("全部类型")}/>
        <Select value={filters.sensitivity} onChange={(v) => setFilter("sensitivity", v)} className={inputCls} options={[{ value: "", label: "全部敏感度" }, ...SENSITIVITIES.map((s) => ({ value: s.value, label: s.value }))]}/>
        <Select value={filters.gate} onChange={(v) => setFilter("gate", v)} className={inputCls} options={[{ value: "", label: "全部门槛" }, ...GATE_OPTIONS.map((g) => ({ value: g, label: g }))]}/>
        <label className="text-xs text-text-3">{"" + tr("从（北京时间）") + ""}</label>
        <DatePicker value={filters.date_from} onChange={(v) => setFilter("date_from", v)} className={inputCls} placeholder={tr("起始日期")} aria-label={tr("起始日期")}/>
        <label className="text-xs text-text-3">{"" + tr("至") + ""}</label>
        <DatePicker value={filters.date_to} onChange={(v) => setFilter("date_to", v)} className={inputCls} placeholder={tr("截止日期")} aria-label={tr("截止日期")}/>
        {hasFilter && (<button onClick={resetFilters} className="text-xs text-text-3 hover:text-text">{"" + tr("清除筛选") + ""}</button>)}
      </div>

      {err && <div className="mt-3 text-xs text-danger">{err}</div>}

      {/* 批量操作条 */}
      {checked.size > 0 && (<div className={`mt-3 flex items-center gap-3 ${PANEL_RADIUS[ds]} border ${DANGER_BAR[ds]} px-4 py-2.5`}>
          <span className="text-sm text-text-2">{"" + tr("已选") + " "}<b className="text-text">{checked.size}</b>{" " + tr("条") + ""}</span>
          <Button variant="danger" size="sm" onClick={handleBatchDelete} disabled={batchBusy}>
            {batchBusy ? tr("删除中…") : trf("批量删除 (__0__)", [checked.size])}
          </Button>
          <button onClick={() => setChecked(new Set())} disabled={batchBusy} className="text-xs text-text-3 hover:text-text">{"" + tr("取消选择") + ""}</button>
        </div>)}

      {/* 列表 · 框内滚动（参照接入页） */}
      <div className={`mt-4 flex min-h-0 flex-1 flex-col overflow-hidden ${PANEL_RADIUS[ds]} border border-border-strong bg-surface`}>
        <div className="min-h-0 flex-1 overflow-auto">
          <table className="w-full text-[14.5px]">
            <thead className="sticky top-0 z-10 bg-surface-2">
              <tr className="border-b border-border-strong text-text-3">
                <td className="w-9 px-3 py-2">
                  <input type="checkbox" checked={allChecked} onChange={toggleAll} disabled={deletableOnPage.length === 0} aria-label={tr("全选本页可删记录")}/>
                </td>
                <td className="px-3 py-2">{"" + tr("审查时间（北京时间）") + ""}</td>
                <td className="px-3 py-2">{"" + tr("合同名") + ""}</td>
                <td className="px-3 py-2">{"" + tr("类型") + ""}</td>
                <td className="px-3 py-2">{"" + tr("金额") + ""}</td>
                <td className="px-3 py-2">{"" + tr("敏感度") + ""}</td>
                <td className="px-3 py-2">{"" + tr("档位") + ""}</td>
                <td className="px-3 py-2">{"" + tr("内规门槛") + ""}</td>
                <td className="px-3 py-2">{"" + tr("路由") + ""}</td>
                <td className="px-3 py-2">{"" + tr("审查人") + ""}</td>
                <td className="px-3 py-2 text-right">{"" + tr("操作") + ""}</td>
              </tr>
            </thead>
            <tbody>
              {items.map((it) => {
            const g = gateBadge(it.gate_status);
            return (<tr key={it.review_id} onClick={() => navigate(`/review/${it.review_id}`)} className={`cursor-pointer border-b border-border-strong last:border-0 transition-opacity duration-200 ${ROW_HOVER[ds]} ${deletingId === it.review_id ? "opacity-0" : ""}`}>
                    <td className="px-3 py-2" onClick={(e) => e.stopPropagation()}>
                      {canDelete(it) && (<input type="checkbox" checked={checked.has(it.review_id)} onChange={() => toggleOne(it.review_id)} aria-label={trf("选择 __0__", [it.filename ?? it.review_id])}/>)}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2 font-mono text-[13px] text-text-3">{formatBeijingTime(it.created_at)}</td>
                    <td className="px-3 py-2 text-text">{it.filename ?? <span className="text-text-3">{"" + tr("（未命名）") + ""}</span>}</td>
                    <td className="px-3 py-2 text-text-2">{tr(it.ctype ?? "（通用）")}</td>
                    <td className="whitespace-nowrap px-3 py-2 font-mono text-[13px] text-text-2">{fmtAmount(it.amount)}</td>
                    <td className="px-3 py-2">
                      <Badge tone={sensTone(it.sensitivity)}>{tr(it.sensitivity)}</Badge>
                    </td>
                    <td className="px-3 py-2 text-text-2">{tr(it.depth)}</td>
                    <td className="px-3 py-2">
                      <Badge tone={g.tone}>{tr(g.label)}</Badge>
                    </td>
                    <td className="whitespace-nowrap px-3 py-2">
                      {routeLabel(it) ? (<span className={`${BADGE_RADIUS[ds]} px-1.5 py-0.5 text-[12.5px] text-clay`} title={tr("分级路由（涉密走合规端点）")}>{tr(routeLabel(it))}</span>) : <span className="text-[12.5px] text-text-3">—</span>}
                    </td>
                    <td className="px-3 py-2 text-text-2">{it.created_by ?? "—"}</td>
                    <td className="px-3 py-2 text-right" onClick={(e) => e.stopPropagation()}>
                      <div className="inline-flex items-center gap-2">
                        {/* 修改建议深链（反馈 3+9）：修改建议是审查的下游动作，入口归位到审查上下文。 */}
                        {canRevision && (<button onClick={() => navigate(`/revision/${it.review_id}`)} className={`${BTN_SM_RADIUS[ds]} border border-border px-2 py-1 text-[12.5px] text-text-2 hover:text-[var(--theme-text)]`}>{"" + tr("修改建议") + "                          "}</button>)}
                        {canDelete(it) ? (<button onClick={(e) => handleDelete(e, it)} disabled={deletingId === it.review_id} className={`${BTN_SM_RADIUS[ds]} border ${DANGER_SOFT[ds]} px-2 py-1 text-[12.5px] disabled:opacity-50`}>
                            {deletingId === it.review_id ? tr("删除中…") : tr("删除")}
                          </button>) : null}
                      </div>
                    </td>
                  </tr>);
        })}
              {!loading && items.length === 0 && (<tr><td colSpan={11} className="px-3 py-4">
                  {hasFilter
                ? <EmptyState kind="no-result" hint={tr("调整筛选条件或清空关键词再试。")}/>
                : <EmptyState kind="first" title={tr("还没有审查记录")} hint={tr("审完的合同会归档在这里，含门槛结论与双层结果。")} action={<Button variant="secondary" size="sm" onClick={() => navigate("/intake")}>{"" + tr("去合同接入") + ""}</Button>}/>}
                </td></tr>)}
              {loading && (<tr><td colSpan={11} className="px-3 py-6"><Skeleton lines={4}/></td></tr>)}
            </tbody>
          </table>
        </div>
      </div>

      {/* 分页 */}
      <div className="mt-3 flex items-center justify-between text-sm text-text-2">
        <span>{"" + tr("共") + " "}{total}{" " + tr("条 · 第") + " "}{page} / {totalPages}{" " + tr("页") + ""}</span>
        <div className="flex items-center gap-1.5 text-[12.5px] text-muted">
          <button disabled={page <= 1 || loading} onClick={() => setPage(page - 1)} className="h-7 rounded-lg border border-border bg-surface px-2 text-text-2 transition-colors hover:bg-surface-2 disabled:opacity-40">{"" + tr("上一页") + ""}</button>
          <button disabled={page >= totalPages || loading} onClick={() => setPage(page + 1)} className="h-7 rounded-lg border border-border bg-surface px-2 text-text-2 transition-colors hover:bg-surface-2 disabled:opacity-40">{"" + tr("下一页") + ""}</button>
        </div>
      </div>
    </div>);
}
// =============== 断点续审 · 进行中 ===============
function ResumingTab({ user }: {
    user: {
        name: string;
        role: string;
    } | null;
}) {
    const navigate = useNavigate();
    const ds = useDesignSystem();
    const resume = useIntakeStore((s) => s.resume);
    const [list, setList] = useState<ContractSession[]>([]);
    const [loading, setLoading] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const [resumingId, setResumingId] = useState<number | null>(null);
    const [checked, setChecked] = useState<Set<number>>(new Set());
    const [deletingId, setDeletingId] = useState<number | null>(null);
    const [batchBusy, setBatchBusy] = useState(false);
    // 切 tab 中途 fetch 未回时组件 unmount → setState 警告。用 mounted ref 守住所有 setState。
    const mountedRef = useRef(true);
    useEffect(() => { mountedRef.current = true; return () => { mountedRef.current = false; }; }, []);
    async function reload() {
        if (!mountedRef.current)
            return;
        setLoading(true);
        setErr(null);
        try {
            const r = await api.listContracts(true);
            if (mountedRef.current)
                setList(r.items);
        }
        catch (e) {
            if (mountedRef.current) {
                setErr(e instanceof ApiError ? `读取失败（${e.status}）` : "读取失败，请检查后端是否在线。");
                setList([]);
            }
        }
        finally {
            if (mountedRef.current)
                setLoading(false);
        }
    }
    useEffect(() => { void reload(); /* eslint-disable-line react-hooks/exhaustive-deps */ }, []);
    async function resumeSession(s: ContractSession) {
        setResumingId(s.contract_id);
        try {
            await resume(s.contract_id, s.review_id);
            navigate("/intake");
        }
        finally {
            setResumingId(null);
        }
    }
    // 权限：管理员可删任意；其他角色后端要求 uploader == 本人——这里前端用「allow=true」放行交互（无 uploader 字段不阻拦），
    // 真正鉴权交后端 403。批量则全部勾选传给后端，跳过的会在 skipped 报告。
    const canDelete = (_s: ContractSession) => !!user; // 后端兜底鉴权（403→skipped）
    const deletableOnPage = list.filter(canDelete);
    const allChecked = deletableOnPage.length > 0 && deletableOnPage.every((s) => checked.has(s.contract_id));
    function toggleOne(id: number) {
        setChecked((c) => { const n = new Set(c); n.has(id) ? n.delete(id) : n.add(id); return n; });
    }
    function toggleAll() {
        setChecked(allChecked ? new Set() : new Set(deletableOnPage.map((s) => s.contract_id)));
    }
    async function handleDelete(e: MouseEvent, s: ContractSession) {
        e.stopPropagation();
        if (deletingId || batchBusy)
            return;
        const ok = await confirmDialog(`确定彻底删除「${s.filename ?? "未命名"}」这份未完成的合同吗？\n` +
            `连同当前阶段（${s.stage}）的半成品（解析要素/已审内规）一并清除，不可恢复。`);
        if (!ok)
            return;
        setDeletingId(s.contract_id);
        try {
            await api.deleteContract(s.contract_id);
            setList((cur) => cur.filter((x) => x.contract_id !== s.contract_id));
            setChecked((c) => { const n = new Set(c); n.delete(s.contract_id); return n; });
        }
        catch (ex) {
            if (ex instanceof ApiError && ex.status === 404) {
                await reload();
            }
            else if (ex instanceof ApiError && ex.status === 403) {
                toast.danger("无权删除：仅管理员或上传者本人可删该合同。");
            }
            else {
                toast.danger("删除失败，请检查后端是否在线。");
            }
        }
        finally {
            setDeletingId(null);
        }
    }
    async function handleBatchDelete() {
        if (checked.size === 0 || batchBusy)
            return;
        const ok = await confirmDialog(`确定彻底删除选中的 ${checked.size} 份未完成合同吗？\n` +
            `连同各自的半成品（解析要素/已审内规）一并清除，不可恢复。`);
        if (!ok)
            return;
        setBatchBusy(true);
        try {
            const res = await api.batchDeleteContracts([...checked]);
            const deletedSet = new Set(res.deleted);
            setList((cur) => cur.filter((x) => !deletedSet.has(x.contract_id)));
            setChecked(new Set());
            const noPerm = res.skipped.filter((s) => s.reason === "无权限").length;
            if (noPerm > 0)
                toast.danger(`${noPerm} 份无权限已跳过；其余已删除。`);
        }
        catch {
            toast.danger("批量删除失败，请检查后端是否在线。");
        }
        finally {
            setBatchBusy(false);
        }
    }
    return (<div className="flex h-full flex-col">
      <div className="flex items-center gap-3 text-sm text-text-2">{"" + tr("共") + " "}<b className="text-text">{list.length}</b>{" " + tr("份未完成会话") + "        "}<button onClick={() => void reload()} disabled={loading} className="ml-auto text-xs text-text-3 hover:text-text disabled:opacity-50">{loading ? tr("刷新中…") : tr("刷新")}</button>
      </div>

      {err && <div className="mt-3 text-xs text-danger">{err}</div>}

      {checked.size > 0 && (<div className={`mt-3 flex items-center gap-3 ${PANEL_RADIUS[ds]} border ${DANGER_BAR[ds]} px-4 py-2.5`}>
          <span className="text-sm text-text-2">{"" + tr("已选") + " "}<b className="text-text">{checked.size}</b>{" " + tr("份") + ""}</span>
          <Button variant="danger" size="sm" onClick={() => void handleBatchDelete()} disabled={batchBusy}>
            {batchBusy ? tr("删除中…") : trf("批量删除 (__0__)", [checked.size])}
          </Button>
          <button onClick={() => setChecked(new Set())} disabled={batchBusy} className="text-xs text-text-3 hover:text-text">{"" + tr("取消选择") + ""}</button>
        </div>)}

      <div className={`mt-4 flex min-h-0 flex-1 flex-col overflow-hidden ${PANEL_RADIUS[ds]} border ${RESUME_PANEL[ds]}`}>
        <div className="min-h-0 flex-1 overflow-auto p-3">
          <div className="mb-2 flex items-center gap-2 px-1">
            <input type="checkbox" checked={allChecked} onChange={toggleAll} disabled={deletableOnPage.length === 0} aria-label={tr("全选未完成会话")}/>
            <span className="text-xs text-text-3">{"" + tr("本页全选可删项") + ""}</span>
          </div>
          <div className="space-y-2">
            {list.map((s) => {
            const st = stageInfo(s.stage);
            const isChecked = checked.has(s.contract_id);
            return (<div key={s.contract_id} className={`flex flex-wrap items-center gap-3 ${ITEM_RADIUS[ds]} border border-border-strong bg-surface px-3 py-2 ${isChecked ? CHECKED_RING[ds] : ""}`}>
                  <input type="checkbox" checked={isChecked} onChange={() => toggleOne(s.contract_id)} aria-label={trf("选择 __0__", [s.filename ?? s.contract_id])}/>
                  <span className="whitespace-nowrap font-mono text-[12px] text-text-3">{formatBeijingTime(s.created_at)}</span>
                  <span className="text-sm text-text">{s.filename ?? <span className="text-text-3">{"" + tr("（未命名）") + ""}</span>}</span>
                  <span className="text-xs text-text-2">{tr(s.ctype ?? "（通用）")}</span>
                  <Badge tone={st.tone}>{tr(st.label)}</Badge>
                  <div className="ml-auto flex items-center gap-2">
                    <button onClick={() => void resumeSession(s)} disabled={resumingId === s.contract_id} className={`${BTN_SM_RADIUS[ds]} ${RESUME_BTN[ds]} px-3 py-1.5 text-sm font-medium disabled:opacity-50`}>
                      {resumingId === s.contract_id ? tr("载入中…") : tr("继续 →")}
                    </button>
                    <button onClick={(e) => void handleDelete(e, s)} disabled={deletingId === s.contract_id} className={`${BTN_SM_RADIUS[ds]} border ${DANGER_SOFT[ds]} px-2 py-1 text-[12.5px] disabled:opacity-50`}>
                      {deletingId === s.contract_id ? tr("删除中…") : tr("删除")}
                    </button>
                  </div>
                </div>);
        })}
            {!loading && list.length === 0 && (<EmptyState kind="done" title={tr("没有未完成的会话")} hint={tr("所有合同都已审完或还未开始；新接入的合同会出现在这里。")}/>)}
          </div>
        </div>
      </div>
    </div>);
}
