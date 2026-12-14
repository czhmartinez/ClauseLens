import { tr } from "@/locale/language";
import { useEffect, useState } from "react";
import { confirmDialog } from "@/components/ui/ConfirmDialog";
import { BusyTimer, EmptyState } from "@/components/ui/feedback";
import { Hint } from "@/components/ui/Hint";
import { api, ApiError } from "@/lib/api";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import type { LawChunkOut, LawLibraryItem, LawLibraryResponse } from "@/lib/types";
import { useAuthStore } from "@/store/authStore";
import { useModalRegistration } from "@/store/overlayStore";
// 「常法库」管理页 · 对标 RulesAdminPage：
// 左栏：法律清单（动态扫盘 backend/data/laws/*.txt，未写死，新增文件即出现）
// 右栏：已入库法条列表（按法律名筛选 + 关键词搜索 + 分页 + 点击查看原文）
const ADMIN_ONLY = new Set(["管理员"]); // build / delete 仅管理员；列表所有登录用户可看
/* 主题分轨映射：clauselens 分支 = 原类名原值（ClauseLens 亮/暗像素不变）；
   gemini/chatgpt 走桥接变量与各自圆角语言。桥接只覆写基类，hover:/opacity 变体与深阶色需分轨。 */
const R_PANEL: Record<DesignSystem, string> = { apple: "rounded-md" };
const R_MODAL: Record<DesignSystem, string> = { apple: "rounded-lg" };
const R_BTN: Record<DesignSystem, string> = { apple: "rounded-md" };
const R_BTN_SM: Record<DesignSystem, string> = { apple: "rounded-sm" };
const R_INPUT: Record<DesignSystem, string> = { apple: "rounded-sm" };
function fmtNum(n: number | null | undefined): string {
    return n == null ? "—" : String(n);
}
// 状态徽章：META.status 不空时展示（如"待法务核校"等）
function StatusBadge({ status }: {
    status?: string | null;
}) {
    if (!status)
        return null;
    return (<span className={`rounded bg-warning-bg px-1.5 py-0.5 font-mono text-[11px] ${"text-warning-700"}`}>
      {status}
    </span>);
}
// 已入库 / 待入库 圆形徽标
function ImportedDot({ imported }: {
    imported: boolean;
}) {
    return (<span aria-hidden className={`inline-block h-2 w-2 shrink-0 rounded-full ${imported ? "bg-success" : "bg-border-subtle"}`} title={imported ? tr("已入库") : tr("未入库")}/>);
}
export function LawsAdminPage() {
    const ds = useDesignSystem();
    const role = useAuthStore((s) => s.user?.role ?? "");
    const isAdmin = ADMIN_ONLY.has(role);
    // 桥接未覆写的类按系统分轨（clauselens = 原类名原值；gemini/chatgpt = 桥接变量）
    const sun = true;
    const successDeep = sun ? "text-success-700" : "text-[var(--theme-success)]";
    const itemSel = sun ? "bg-clay/[0.08]" : "bg-[var(--theme-primary-soft)]";
    const rowHov = sun ? "hover:bg-clay/[0.04]" : "hover:bg-[var(--theme-primary-soft)]";
    const hovBd = sun ? "hover:border-border" : "hover:border-[var(--theme-border)]";
    const hovSurface2 = sun ? "hover:bg-surface-2" : "hover:bg-[var(--theme-surface-2)]";
    const hovText = sun ? "hover:text-text" : "hover:text-[var(--theme-text)]";
    const hovDanger = sun ? "hover:bg-danger-bg/40" : "hover:bg-[var(--theme-danger-bg)]";
    const outlineInk = sun ? "border-text" : "border-[var(--theme-border-strong)]";
    const decoLink = sun
        ? "decoration-clay/40 hover:decoration-clay"
        : "decoration-[color:color-mix(in_srgb,var(--theme-primary)_40%,transparent)] hover:decoration-[var(--theme-primary)]";
    const ctaCls = sun
        ? `${R_BTN[ds]} bg-text text-paper`
        : `${R_BTN[ds]} bg-[var(--theme-primary)] text-[var(--theme-text-on-primary)] hover:bg-[var(--theme-primary-hover)]`;
    const [library, setLibrary] = useState<LawLibraryResponse | null>(null);
    const [selLawName, setSelLawName] = useState<string>("");
    const [items, setItems] = useState<LawChunkOut[]>([]);
    const [total, setTotal] = useState(0);
    const [page, setPage] = useState(1);
    const [size] = useState(50);
    const [q, setQ] = useState("");
    const [qDeb, setQDeb] = useState("");
    const [err, setErr] = useState<string | null>(null);
    const [msg, setMsg] = useState<string | null>(null);
    const [busy, setBusy] = useState(false);
    const [detail, setDetail] = useState<LawChunkOut | null>(null);
    useModalRegistration(detail !== null);
    // 搜索框 debounce（与 HistoryPage 一致 250ms）防 race
    useEffect(() => {
        const t = window.setTimeout(() => setQDeb(q), 250);
        return () => window.clearTimeout(t);
    }, [q]);
    async function loadLibrary() {
        try {
            const r = await api.lawLibrary();
            setLibrary(r);
            // 默认选第一个已入库（若没有则第一个文件）
            if (!selLawName) {
                const firstImported = r.items.find((it) => it.imported);
                const pick = firstImported ?? r.items[0];
                if (pick)
                    setSelLawName(pick.law_name);
            }
        }
        catch (e) {
            setErr(e instanceof ApiError ? `加载法条库清单失败（${e.status}）` : "加载法条库清单失败，请确认后端在运行。");
        }
    }
    useEffect(() => { void loadLibrary(); /* eslint-disable-line react-hooks/exhaustive-deps */ }, []);
    async function loadChunks() {
        if (!selLawName) {
            setItems([]);
            setTotal(0);
            return;
        }
        try {
            const r = await api.listLaws({ law_name: selLawName, q: qDeb, page, size });
            setItems(r.items);
            setTotal(r.total);
        }
        catch (e) {
            setErr(e instanceof ApiError ? `加载法条失败（${e.status}）` : "加载法条失败");
        }
    }
    useEffect(() => { void loadChunks(); /* eslint-disable-line react-hooks/exhaustive-deps */ }, [selLawName, qDeb, page]);
    useEffect(() => { setPage(1); }, [selLawName, qDeb]);
    const selMeta = library?.items.find((it) => it.law_name === selLawName);
    const totalPages = Math.max(1, Math.ceil(total / size));
    async function buildAll() {
        if (!isAdmin || busy)
            return;
        setBusy(true);
        setErr(null);
        setMsg(null);
        try {
            const r = await api.buildAllLaws();
            setMsg(`全量构建完成：${r.total_chunks} 条法条入库`);
            await loadLibrary();
            await loadChunks();
        }
        catch (e) {
            setErr(e instanceof ApiError ? `构建失败（${e.status}）：${e.message.slice(0, 120)}` : "构建失败");
        }
        finally {
            setBusy(false);
        }
    }
    async function buildOne(it: LawLibraryItem) {
        if (!isAdmin || busy)
            return;
        const stem = it.file.replace(/\.txt$/i, "");
        setBusy(true);
        setErr(null);
        setMsg(null);
        try {
            const r = await api.buildOneLaw(stem);
            setMsg(`已入库「${r.law_name}」共 ${r.chunks} 条`);
            await loadLibrary();
            if (it.law_name === selLawName)
                await loadChunks();
        }
        catch (e) {
            setErr(e instanceof ApiError ? `导入失败（${e.status}）` : "导入失败");
        }
        finally {
            setBusy(false);
        }
    }
    async function deleteOne(it: LawLibraryItem) {
        if (!isAdmin || busy)
            return;
        if (!it.imported)
            return;
        if (!(await confirmDialog(`确定删除「${it.law_name}」已入库的 ${it.imported_chunks} 条法条吗？\n（TXT 源文件保留，可随时重新导入）`)))
            return;
        setBusy(true);
        setErr(null);
        setMsg(null);
        try {
            const r = await api.deleteLawChunks(it.law_name);
            setMsg(`已删除「${r.law_name}」入库的 ${r.deleted} 条`);
            await loadLibrary();
            if (it.law_name === selLawName) {
                setItems([]);
                setTotal(0);
            }
        }
        catch (e) {
            setErr(e instanceof ApiError ? `删除失败（${e.status}）` : "删除失败");
        }
        finally {
            setBusy(false);
        }
    }
    function openDetail(it: LawChunkOut) {
        void api.getLawChunk(it.id).then(setDetail).catch(() => setDetail(it));
    }
    return (<section className="mx-auto flex h-full max-w-6xl flex-col">
      <div className="shrink-0">
        <div className="eyebrow text-clay">{"" + tr("常法库") + ""}</div>
        <h1 className="flex items-center gap-1.5 font-serif text-2xl text-text">{"" + tr("法律法规库 · 动态目录") + "          "}<Hint text={tr("常法审查的依据来自这里的官方原文检索：命中才 grounded，未命中如实标注需法务复核——绝不编造法条。")} termKey="常法" label={tr("常法库与 grounding 说明")}/>
        </h1>
        <p className="mt-2 text-sm text-text-2">{"" + tr("常法 grounding 的真实依据来源——左侧动态扫盘") + " "}<span className="font-mono text-[12.5px]">{library?.laws_dir ?? "backend/data/laws/"}</span>{"" + tr("， 法务/管理员将新法律 TXT 丢进目录即出现；点「构建入库」即可被常法审查检索。") + "        "}</p>

        {/* 顶部操作条（仅管理员） + 全局状态消息 */}
        {isAdmin && (<div className={`mt-4 flex flex-wrap items-center gap-3 ${R_PANEL[ds]} border border-border-strong bg-surface px-4 py-3`}>
            <span className="text-sm font-medium text-text">{"" + tr("全局操作") + ""}</span>
            <button onClick={() => void buildAll()} disabled={busy} className={`${ctaCls} px-3 py-1.5 text-sm font-medium disabled:opacity-50`}>
              {busy ? <>{"" + tr("构建中…") + " "}<BusyTimer busy={busy} prefix="" className="tabular-nums"/></> : tr("全量重建法条库")}
            </button>
            <button onClick={() => void loadLibrary()} disabled={busy} className={`${R_BTN[ds]} border border-border bg-surface px-3 py-1.5 text-sm text-text-2 ${sun ? "hover:border-text-3" : "hover:border-[var(--theme-text-3)]"} ${hovText} disabled:opacity-50`}>{"" + tr("刷新清单") + "            "}</button>
            {library && (<span className="ml-auto font-mono text-xs text-text-3">{"" + tr("共") + " "}{library.stats.total_files}{" " + tr("个文件 · 已入库") + " "}<b className="text-success">{library.stats.imported_files}</b>{" " + tr("· 待入库") + " "}<b className="text-text">{library.stats.pending_files}</b>
              </span>)}
          </div>)}

        {err && <div className="mt-3 text-xs text-danger">{err}</div>}
        {msg && <div className="mt-3 text-xs text-success">{msg}</div>}
      </div>

      {/* 两栏 · 框内滚动（与 review/revision 一致的"整页定高、内部各滚"模式） */}
      <div className="mt-4 grid min-h-0 flex-1 grid-cols-1 gap-5 lg:grid-cols-12">
        {/* 左：动态法律清单 */}
        <aside className="flex min-h-0 flex-col overflow-hidden lg:col-span-4">
          <div className="mb-2 flex shrink-0 items-center justify-between">
            <span className="text-sm font-medium text-text-2">{"" + tr("法律目录（动态扫盘）") + ""}</span>
            <span className="font-mono text-xs text-text-3">{library?.items.length ?? 0}</span>
          </div>
          <div className={`min-h-0 flex-1 space-y-1.5 overflow-auto ${R_PANEL[ds]} border border-border-strong bg-surface p-2`}>
            {library?.items.length === 0 && (<EmptyState kind="first" title={tr("目录暂无 .txt 法律文件")} hint={tr("将有可靠出处的法律 TXT 放入指定目录，再刷新。")}/>)}
            {library?.items.map((it) => {
            const isSel = selLawName === it.law_name;
            return (<div key={it.file} className={`group ${"rounded-md"} border px-3 py-2.5 transition-colors ${isSel ? `border-clay ${itemSel}` : `border-transparent ${hovBd} ${rowHov}`}`}>
                  <button onClick={() => setSelLawName(it.law_name)} className="block w-full text-left">
                    <div className="flex items-center gap-2">
                      <ImportedDot imported={it.imported}/>
                      <span className={`flex-1 text-sm ${isSel ? "font-medium text-text" : "text-text"}`}>{it.law_name}</span>
                      <span className="font-mono text-[11px] text-text-3">{fmtNum(it.article_count)}{" " + tr("条") + ""}</span>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-[11px] text-text-3">
                      <span>{it.file}</span>
                      {it.effective && <><span className="text-muted">·</span><span>{it.effective}</span></>}
                      {it.version && <><span className="text-muted">·</span><span>{it.version}</span></>}
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5">
                      <StatusBadge status={it.status}/>
                      {it.imported && (<span className={`rounded bg-success-bg px-1.5 py-0.5 font-mono text-[11px] ${successDeep}`}>{"" + tr("已入库") + " "}{it.imported_chunks}
                        </span>)}
                      {!it.imported && (<span className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[11px] text-text-3">{"" + tr("未入库") + ""}</span>)}
                    </div>
                  </button>
                  {isAdmin && (<div className="mt-2 flex items-center gap-2 border-t border-border-strong pt-2">
                      <button onClick={() => void buildOne(it)} disabled={busy} className={`${R_BTN_SM[ds]} border ${outlineInk} px-2.5 py-0.5 font-mono text-[11px] text-text ${hovSurface2} disabled:opacity-50`}>
                        {it.imported ? tr("重建") : tr("构建入库")}
                      </button>
                      {it.imported && (<button onClick={() => void deleteOne(it)} disabled={busy} className={`${R_BTN_SM[ds]} border border-danger-line px-2.5 py-0.5 font-mono text-[11px] text-danger ${hovDanger} disabled:opacity-50`}>{"" + tr("删除入库") + "                        "}</button>)}
                    </div>)}
                </div>);
        })}
          </div>
        </aside>

        {/* 右：已入库法条列表（搜索 + 分页 + 点击查看原文） */}
        <div className="flex min-h-0 flex-col overflow-hidden lg:col-span-8">
          <div className="mb-2 flex shrink-0 flex-wrap items-center gap-2">
            <span className="text-sm font-medium text-text-2">
              {selLawName || tr("（未选择法律）")}
            </span>
            {selMeta?.source && (<a href={selMeta.source} target="_blank" rel="noopener noreferrer" className={`font-mono text-[11.5px] text-clay underline underline-offset-2 ${decoLink}`}>{"" + tr("来源 ↗") + "              "}</a>)}
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder={tr("搜索条号或正文…")} className={`ml-auto w-56 ${R_INPUT[ds]} border border-border bg-surface px-2.5 py-1 text-sm ${sun ? "focus:border-clay" : "focus:border-[var(--theme-primary)]"} focus:outline-none`}/>
          </div>

          <div className={`flex min-h-0 flex-1 flex-col overflow-hidden ${R_PANEL[ds]} border border-border-strong bg-surface`}>
            <div className="min-h-0 flex-1 overflow-auto">
              <table className="w-full text-[14.5px]">
                <thead className="sticky top-0 z-10 bg-surface-2">
                  <tr className="border-b border-border-strong text-text-3">
                    <td className="w-24 px-3 py-2">{"" + tr("条号") + ""}</td>
                    <td className="px-3 py-2">{"" + tr("正文（点行查看完整原文）") + ""}</td>
                  </tr>
                </thead>
                <tbody>
                  {items.map((it) => (<tr key={it.id} onClick={() => openDetail(it)} className={`cursor-pointer border-b border-border-strong last:border-0 ${rowHov}`}>
                      <td className="px-3 py-2 align-top font-mono text-[13px] text-clay">{it.article_no ?? "—"}</td>
                      <td className="px-3 py-2 text-text-2">
                        <div className="line-clamp-2">{it.text}</div>
                      </td>
                    </tr>))}
                  {items.length === 0 && (<tr><td colSpan={2} className="px-3 py-4">
                      {selLawName
                ? selMeta?.imported
                    ? <EmptyState kind={qDeb ? "no-result" : "cleared"} title={qDeb ? tr("无匹配条目") : tr("暂无入库条目")} hint={qDeb ? tr("换个关键词再试。") : tr("该法已入库但无条目，可尝试重建法条库。")}/>
                    : <EmptyState kind="first" title={tr("未入库")} hint={tr("点左侧「构建入库」将该法灌入检索库，常法审查才有真实依据。")}/>
                : <EmptyState kind="first" title={tr("请从左侧选择一部法律")} hint={tr("选择后可检索条文、查看入库状态。")}/>}
                    </td></tr>)}
                </tbody>
              </table>
            </div>
          </div>

          <div className="mt-3 flex shrink-0 items-center justify-between text-sm text-text-2">
            <span>{"" + tr("共") + " "}{total}{" " + tr("条 · 第") + " "}{page} / {totalPages}{" " + tr("页") + ""}</span>
            <div className="flex items-center gap-2">
              <button disabled={page <= 1} onClick={() => setPage(page - 1)} className={`${R_BTN[ds]} border border-border bg-surface px-3 py-1.5 disabled:opacity-40`}>{"" + tr("上一页") + ""}</button>
              <button disabled={page >= totalPages} onClick={() => setPage(page + 1)} className={`${R_BTN[ds]} border border-border bg-surface px-3 py-1.5 disabled:opacity-40`}>{"" + tr("下一页") + ""}</button>
            </div>
          </div>
        </div>
      </div>

      {/* 详情浮层（点行查看完整原文） */}
      {detail && (<div className="fixed inset-0 z-40 flex items-center justify-center bg-black/30 backdrop-blur-sm" onClick={() => setDetail(null)}>
          <div onClick={(e) => e.stopPropagation()} className={`max-h-[80vh] w-full max-w-2xl overflow-hidden ${R_MODAL[ds]} border border-border-strong bg-[var(--theme-elevated)] ${sun ? "shadow-lg" : "shadow-[var(--theme-shadow-lg)]"}`}>
            <div className="flex items-center justify-between border-b border-border-strong bg-surface-2 px-5 py-3">
              <div className="flex items-center gap-2">
                <span className="font-mono text-[12px] text-clay">{detail.article_no}</span>
                <span className="text-sm font-medium text-text">{detail.law_name}</span>
              </div>
              <button onClick={() => setDetail(null)} className={`text-xs text-text-3 ${hovText}`}>{"" + tr("关闭") + ""}</button>
            </div>
            <div className="max-h-[60vh] overflow-auto px-5 py-4 text-[14.5px] leading-relaxed text-text">
              {detail.text}
            </div>
            <div className="flex items-center justify-between border-t border-border-strong bg-surface-2 px-5 py-2.5 text-xs text-text-3">
              <span>{"" + tr("版本") + " "}{detail.version ?? "—"}</span>
              {detail.source && (<a href={/^https?:\/\//.test(detail.source) ? detail.source : "#"} target="_blank" rel="noopener noreferrer" className={`font-mono text-clay underline underline-offset-2 ${decoLink}`}>{"" + tr("来源") + " "}{detail.source.length > 50 ? detail.source.slice(0, 50) + "…" : detail.source} ↗
                </a>)}
            </div>
          </div>
        </div>)}
    </section>);
}
