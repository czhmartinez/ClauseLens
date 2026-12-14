import {tr, trf} from "@/locale/language";
import { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
import { confirmDialog } from "@/components/ui/ConfirmDialog";
import { EmptyState, Skeleton } from "@/components/ui/feedback";
import { api } from "@/lib/api";
import { Select } from "@/components/ui/Select";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import type { ClauseIn, ClauseOut } from "@/lib/types";
import { useAuthStore } from "@/store/authStore";
/* P-A 条款库前端管理页（P2.1 收尾）：法务自助维护标准条款，风险标签驱动审查推荐。
   复用 RulesAdminPage 范式：左侧分类筛选 + 右侧表格 + CAN_EDIT 角色门控。 */
const CAN_EDIT = new Set(["管理员", "法务", "财务"]); // 与后端 require_role(ADMIN, LEGAL, FINANCE) 对齐
const CAN_DELETE = new Set(["管理员"]); // 删除仅管理员（后端 require_role(ADMIN)）
/* 主题分轨映射：clauselens 分支 = 原类名原值（ClauseLens 亮/暗像素不变）；
   gemini/chatgpt 走桥接变量与各自圆角语言。桥接只覆写基类，hover:/opacity 变体需分轨。 */
const R_PANEL: Record<DesignSystem, string> = { apple: "rounded-lg" };
const R_BTN: Record<DesignSystem, string> = { apple: "rounded-md" };
const R_BTN_SM: Record<DesignSystem, string> = { apple: "rounded" };
const R_INPUT: Record<DesignSystem, string> = { apple: "rounded-md" };
interface Draft {
    ctype: string;
    category: string;
    title: string;
    body: string;
    risk_tags: string; // 逗号分隔编辑，保存时拆数组
    source: string;
    owner_dept: string;
    enabled: boolean;
}
const EMPTY: Draft = {
    ctype: "", category: "", title: "", body: "", risk_tags: "", source: "", owner_dept: "", enabled: true,
};
function toDraft(c: ClauseOut): Draft {
    return {
        ctype: c.ctype ?? "", category: c.category, title: c.title, body: c.body,
        risk_tags: (c.risk_tags ?? []).join("，"), source: c.source ?? "", owner_dept: c.owner_dept ?? "",
        enabled: c.enabled,
    };
}
function toPayload(d: Draft): ClauseIn {
    return {
        ctype: d.ctype.trim() || null,
        category: d.category.trim(),
        title: d.title.trim(),
        body: d.body,
        risk_tags: d.risk_tags.split(/[,，、\s]+/).map((t) => t.trim()).filter(Boolean),
        source: d.source.trim() || null,
        owner_dept: d.owner_dept.trim() || null,
        enabled: d.enabled,
    };
}
export function ClausesAdminPage() {
    const ds = useDesignSystem();
    const role = useAuthStore((s) => s.user?.role ?? "");
    const canEdit = CAN_EDIT.has(role);
    const canDelete = CAN_DELETE.has(role);
    // 桥接未覆写的类按系统分轨（clauselens = 原类名原值；gemini/chatgpt = 桥接变量）
    const sun = true;
    const claySoft = sun ? "bg-clay/15 text-clay" : "bg-[var(--theme-primary-soft)] text-[var(--theme-primary)]";
    const accentBd = sun ? "border-clay/40" : "border-[var(--theme-primary)]";
    const hovSurface2 = sun ? "hover:bg-surface-2" : "hover:bg-[var(--theme-surface-2)]";
    const hovText = sun ? "hover:text-text" : "hover:text-[var(--theme-text)]";
    const hovDanger = sun ? "hover:bg-danger-bg" : "hover:bg-[var(--theme-danger-bg)]";
    const outlineInk = sun ? "border-text" : "border-[var(--theme-border-strong)]";
    const fieldCls = `mt-1 w-full ${R_INPUT[ds]} border border-border bg-surface px-2.5 py-1.5 text-sm`;
    const [items, setItems] = useState<ClauseOut[]>([]);
    const [cat, setCat] = useState(""); // 分类筛选（"" = 全部）
    const [q, setQ] = useState("");
    const [showDisabled, setShowDisabled] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const [msg, setMsg] = useState<string | null>(null);
    const [busy, setBusy] = useState(false);
    const [loading, setLoading] = useState(true);
    const [editId, setEditId] = useState<number | null>(null); // null+editing=新建；否则编辑该 id
    const [editVersion, setEditVersion] = useState<string | null>(null);
    const [draft, setDraft] = useState<Draft | null>(null);
    function reload() {
        setLoading(true);
        api.listClauses({ category: cat || undefined, q: q || undefined, enabled_only: !showDisabled, size: 500 })
            .then((r) => setItems(r.items))
            .catch(() => setErr("加载条款失败，请确认后端在运行。"))
            .finally(() => setLoading(false));
    }
    useEffect(reload, [cat, showDisabled]); // eslint-disable-line react-hooks/exhaustive-deps
    const cats = useMemo(() => [...new Set(items.map((c) => c.category))].sort((a, b) => a.localeCompare(b, "zh")), [items]);
    function openNew() {
        setEditId(null);
        setEditVersion(null);
        setDraft({ ...EMPTY, category: cat });
        setErr(null);
        setMsg(null);
    }
    function openEdit(c: ClauseOut) {
        setEditId(c.id);
        setEditVersion(c.version);
        setDraft(toDraft(c));
        setErr(null);
        setMsg(null);
    }
    async function save() {
        if (!draft)
            return;
        if (!draft.category.trim() || !draft.title.trim() || !draft.body.trim()) {
            setErr("分类 / 标题 / 条款正文为必填");
            return;
        }
        setBusy(true);
        setErr(null);
        setMsg(null);
        try {
            const payload = toPayload(draft);
            if (editId === null) {
                await api.createClause(payload);
                setMsg("条款已新建（风险标签将参与审查推荐）");
            }
            else {
                if (!editVersion)
                    throw new Error("条款版本缺失，请刷新后重试");
                await api.updateClause(editId, payload, editVersion);
                setMsg("条款已保存");
            }
            setDraft(null);
            setEditId(null);
            setEditVersion(null);
            reload();
        }
        catch {
            setErr("保存失败（需管理员/法务/财务权限）");
        }
        finally {
            setBusy(false);
        }
    }
    async function toggleEnabled(c: ClauseOut) {
        setBusy(true);
        setErr(null);
        setMsg(null);
        try {
            await api.updateClause(c.id, { enabled: !c.enabled }, c.version);
            setMsg(`已${c.enabled ? "停用" : "启用"}「${c.title}」`);
            reload();
        }
        catch {
            setErr("启停失败（需管理员/法务/财务权限）");
        }
        finally {
            setBusy(false);
        }
    }
    async function remove(c: ClauseOut) {
        if (!(await confirmDialog(`确认删除条款「${c.title}」？此操作不可撤销（删除留痕）。`)))
            return;
        setBusy(true);
        setErr(null);
        setMsg(null);
        try {
            await api.deleteClause(c.id);
            setMsg(`已删除「${c.title}」`);
            reload();
        }
        catch {
            setErr("删除失败（仅管理员可删除）");
        }
        finally {
            setBusy(false);
        }
    }
    return (<section className="mx-auto max-w-5xl">
      <div className="mb-1 font-mono text-[12px] uppercase tracking-widest text-clay">{"" + tr("条款库") + ""}</div>
      <h1 className="font-serif text-2xl text-text">{"" + tr("标准条款库") + ""}</h1>
      <p className="mt-2 text-sm text-text-2">{"" + tr("法务自助维护标准条款；审查命中风险标签 / 分类 / 标题关键词时自动推荐。条款文本由法务显式录入并记来源，系统不改写条款。") + "      "}</p>

      <div className={`mt-4 flex flex-wrap items-center gap-3 ${R_PANEL[ds]} border border-border-strong bg-surface px-4 py-3`}>
        <Select value={cat} onChange={setCat} aria-label={tr("按分类筛选")} className={`${R_INPUT[ds]} border border-border bg-surface px-2.5 py-1.5 text-sm`} options={[{ value: "", label: "全部分类" }, ...cats.map((c) => ({ value: c, label: c }))]}/>
        <input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && reload()} placeholder={tr("搜索标题 / 正文…")} className={`w-56 ${R_INPUT[ds]} border border-border bg-surface px-2.5 py-1.5 text-sm`} aria-label={tr("关键词搜索")}/>
        <button type="button" onClick={reload} className={`${R_BTN[ds]} border border-border bg-surface px-3 py-1.5 text-sm text-text-2 ${hovSurface2}`}>{"" + tr("搜索") + ""}</button>
        <label className="flex items-center gap-1.5 text-xs text-text-2">
          <input type="checkbox" checked={showDisabled} onChange={(e) => setShowDisabled(e.target.checked)}/>{"" + tr("显示已停用") + "        "}</label>
        <div className="flex-1"/>
        {canEdit && (<button type="button" disabled={busy} onClick={openNew} className={`${R_BTN[ds]} border ${outlineInk} bg-surface px-3 py-1.5 text-sm font-medium text-text ${hovSurface2} disabled:opacity-50`}>{"" + tr("+ 新建条款") + "          "}</button>)}
      </div>

      {err && <div className="mt-3 text-xs text-danger">{err}</div>}
      {msg && <div className="mt-3 text-xs text-success">{msg}</div>}

      {draft && (<div className={`mt-4 ${R_PANEL[ds]} border ${accentBd} bg-surface px-4 py-3`}>
          <div className="mb-2 text-sm font-medium text-text">{editId === null ? tr("新建条款") : trf("编辑条款 · #__0__", [editId])}</div>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <label className="text-xs text-text-2">{"" + tr("分类 *") + "              "}<input value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value })} className={fieldCls} placeholder={tr("如：质量验收")}/>
            </label>
            <label className="text-xs text-text-2">{"" + tr("标题 *") + "              "}<input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} className={fieldCls} placeholder={tr("如：质量标准按 YS/T 285")}/>
            </label>
            <label className="text-xs text-text-2">{"" + tr("适用合同类型（留空 = 通用）") + "              "}<input value={draft.ctype} onChange={(e) => setDraft({ ...draft, ctype: e.target.value })} className={fieldCls} placeholder={tr("如：采购合同")}/>
            </label>
            <label className="text-xs text-text-2">{"" + tr("风险标签（逗号分隔，审查问题点命中即推荐）") + "              "}<input value={draft.risk_tags} onChange={(e) => setDraft({ ...draft, risk_tags: e.target.value })} className={fieldCls} placeholder={tr("如：违约金，质量标准")}/>
            </label>
            <label className="text-xs text-text-2">{"" + tr("来源") + "              "}<input value={draft.source} onChange={(e) => setDraft({ ...draft, source: e.target.value })} className={fieldCls} placeholder={tr("如：法务模板库 v3")}/>
            </label>
            <label className="text-xs text-text-2">{"" + tr("归口部门") + "              "}<input value={draft.owner_dept} onChange={(e) => setDraft({ ...draft, owner_dept: e.target.value })} className={fieldCls} placeholder={tr("如：法务")}/>
            </label>
          </div>
          <label className="mt-2.5 block text-xs text-text-2">{"" + tr("条款正文 *") + "            "}<textarea value={draft.body} onChange={(e) => setDraft({ ...draft, body: e.target.value })} rows={5} className={`mt-1 w-full ${R_INPUT[ds]} border border-border bg-surface px-2.5 py-2 text-sm text-text`}/>
          </label>
          <label className="mt-2 flex items-center gap-1.5 text-xs text-text-2">
            <input type="checkbox" checked={draft.enabled} onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })}/>{"" + tr("启用（停用后不参与推荐）") + "          "}</label>
          <div className="mt-3 flex items-center gap-2">
            <button type="button" disabled={busy} onClick={save} className={`${R_BTN[ds]} border ${outlineInk} bg-surface px-3 py-1.5 text-sm font-medium text-text ${hovSurface2} disabled:opacity-50`}>{"" + tr("保存") + ""}</button>
            <button type="button" disabled={busy} onClick={() => { setDraft(null); setEditId(null); }} className={`rounded-md px-3 py-1.5 text-sm text-text-3 ${hovText}`}>{"" + tr("取消") + ""}</button>
          </div>
        </div>)}

      <div className={`mt-5 overflow-hidden ${R_PANEL[ds]} border border-border-strong bg-surface`}>
        <table className="w-full text-[14.5px]">
          <thead>
            <tr className="border-b border-border-strong bg-surface-2 text-text-3">
              <td className="px-3 py-2">{"" + tr("分类") + ""}</td>
              <td className="px-3 py-2">{"" + tr("标题") + ""}</td>
              <td className="px-3 py-2">{"" + tr("风险标签") + ""}</td>
              <td className="px-3 py-2">{"" + tr("适用类型") + ""}</td>
              <td className="px-3 py-2">{"" + tr("归口") + ""}</td>
              <td className="px-3 py-2">{"" + tr("状态") + ""}</td>
              {canEdit && <td className="px-3 py-2">{"" + tr("操作") + ""}</td>}
            </tr>
          </thead>
          <tbody>
            {loading && (<tr><td colSpan={7} className="px-3 py-6"><Skeleton lines={4}/></td></tr>)}
            {!loading && items.length === 0 && (<tr><td colSpan={7} className="px-3 py-4">
                {cat || q
                ? <EmptyState kind="no-result" hint={tr("调整筛选或关键词再试。")}/>
                : <EmptyState kind="first" title={tr("条款库为空")} hint={tr("录入标准条款后，审查命中相关风险时会自动推荐。")} action={canEdit ? <Button variant="secondary" size="sm" onClick={openNew}>{"" + tr("新建条款") + ""}</Button> : undefined}/>}
              </td></tr>)}
            {items.map((c) => (<tr key={c.id} className="border-b border-border-strong last:border-0">
                <td className="px-3 py-2 text-text-2">{c.category}</td>
                <td className="px-3 py-2 text-text">
                  {tr(c.title)}
                  {c.source && <span className="ml-1 text-[12px] text-text-3" title={trf("来源：__0__", [c.source])}>· {c.source}</span>}
                </td>
                <td className="px-3 py-2">
                  {(c.risk_tags ?? []).map((t) => (<span key={t} className={`mr-1 rounded px-1 text-[12px] ${claySoft}`}>{t}</span>))}
                </td>
                <td className="px-3 py-2 text-text-2">{c.ctype ?? "通用"}</td>
                <td className="px-3 py-2 text-text-2">{c.owner_dept ?? "—"}</td>
                <td className="px-3 py-2">{c.enabled ? <span className="text-success">{"" + tr("启用") + ""}</span> : <span className="text-text-3">{"" + tr("停用") + ""}</span>}</td>
                {canEdit && (<td className="px-3 py-2">
                    <div className="flex items-center gap-1.5">
                      <button type="button" disabled={busy} onClick={() => openEdit(c)} className={`${R_BTN_SM[ds]} border border-border bg-surface px-2 py-0.5 text-[12px] text-text-2 ${hovSurface2} disabled:opacity-50`}>{"" + tr("编辑") + ""}</button>
                      <button type="button" disabled={busy} onClick={() => toggleEnabled(c)} className={`${R_BTN_SM[ds]} border border-border bg-surface px-2 py-0.5 text-[12px] text-text-2 ${hovSurface2} disabled:opacity-50`}>
                        {c.enabled ? tr("停用") : tr("启用")}
                      </button>
                      {canDelete && (<button type="button" disabled={busy} onClick={() => remove(c)} className={`${R_BTN_SM[ds]} border border-danger-line bg-surface px-2 py-0.5 text-[12px] text-danger ${hovDanger} disabled:opacity-50`}>{"" + tr("删除") + ""}</button>)}
                    </div>
                  </td>)}
              </tr>))}
          </tbody>
        </table>
      </div>
    </section>);
}
