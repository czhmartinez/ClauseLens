import { tr, useLocale } from "@/locale/language";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { CircleHelp, ClipboardList, FileEdit, FileText, GraduationCap, History, Home, ListChecks, PencilLine, Search, Users, } from "lucide-react";
import { api } from "@/lib/api";
import { useModalRegistration } from "@/store/overlayStore";
import { featureAllows, PATH_FEATURE, type FeatureKey } from "@/lib/features";
import type { RuleAdminOut } from "@/lib/types";
import { useAuthStore } from "@/store/authStore";
import { useFeatureStore } from "@/store/featureStore";
import { useHelpStore } from "@/store/helpStore";
import { canAccess } from "@/lib/perm";
/* P1.2 Cmd+K 命令面板 + WS5 记录搜索：页面直达 + 主题/帮助动作 + 异步搜合同记录/模板/规则。
   ⌘K 或 Ctrl+K 唤起（另有 header 按钮经 "st:open-palette" 事件唤起），Esc 关闭。
   异步层纪律：≥2 字才请求、300ms 防抖、reqSeq 丢旧响应；静态命令永远可用，远端失败不阻塞。 */
interface Cmd {
    id: string;
    label: string;
    hint?: string;
    group: string;
    icon?: React.ReactNode;
    run: () => void;
}
type Remote = {
    status: "idle";
} | {
    status: "loading";
} | {
    status: "done";
    items: Cmd[];
} | {
    status: "error";
};
// 规则全量一次性缓存（287 条，模块级；token 失效刷新即新会话，缓存随模块卸载）
let rulesCache: RuleAdminOut[] | null = null;
let rulesPromise: Promise<RuleAdminOut[]> | null = null;
function rulesCached(): Promise<RuleAdminOut[]> {
    if (rulesCache)
        return Promise.resolve(rulesCache);
    if (!rulesPromise) {
        rulesPromise = api.listRules().then((rs) => { rulesCache = rs; return rs; })
            .catch((e) => { rulesPromise = null; throw e; });
    }
    return rulesPromise;
}
export function CommandPalette() {
    const locale = useLocale();
    const [open, setOpen] = useState(false);
    const [q, setQ] = useState("");
    const [idx, setIdx] = useState(0);
    const [remote, setRemote] = useState<Remote>({ status: "idle" });
    const nav = useNavigate();
    const inputRef = useRef<HTMLInputElement>(null);
    const reqSeq = useRef(0);
    const user = useAuthStore((s) => s.user);
    const featureFlags = useFeatureStore((s) => s.flags);
    /* 主题条件映射：面板 gemini 24px 大圆角柔影 / chatgpt 12px 轻影 / clauselens 现状 rounded-xl */
    const panelRadius = "rounded-xl";
    const itemRadius = "rounded-md";
    const role = useAuthStore((s) => s.user?.role);
    const cmds = useMemo<Cmd[]>(() => {
        const go = (to: string, label: string, icon: React.ReactNode, hint = "页面"): Cmd => ({ id: to, label, hint, group: "跳转", icon, run: () => nav(to) });
        const helpCmds: Cmd[] = [
            { id: "help", label: "打开帮助中心", hint: "本页怎么读 / 手册 / 术语", group: "帮助",
                icon: <CircleHelp size={15}/>, run: () => useHelpStore.getState().openHelp("page") },
            { id: "onboarding", label: "新手引导", hint: "重新观看首登引导", group: "帮助",
                icon: <GraduationCap size={15}/>, run: () => useHelpStore.getState().openOnboarding() },
        ];
        return [
            go("/", "首页 · 驾驶舱", <Home size={15}/>),
            go("/intake", "合同接入", <FileText size={15}/>),
            go("/review", "审查结果", <ListChecks size={15}/>),
            go("/revision", "修改建议稿", <PencilLine size={15}/>),
            go("/key-info", "关键信息提炼 · 审批填报", <ClipboardList size={15}/>),
            go("/history", "历史记录", <History size={15}/>),
            go("/draft", "合同起草", <FileEdit size={15}/>),
            go("/compare", "合同比对", <FileEdit size={15}/>),
            go("/gate", "质量门槛 · 内部", <ListChecks size={15}/>),
            go("/rules", "规则后台", <FileText size={15}/>),
            go("/laws", "常法库", <FileText size={15}/>),
            go("/clauses", "条款库", <FileText size={15}/>),
            go("/templates", "制式模板", <FileText size={15}/>),
            go("/settings", "系统设置", <FileText size={15}/>),
            go("/users", "账户管理", <Users size={15}/>),
            ...helpCmds,
            
            
            
            // 跳转命令的 id 就是路径：藏在导航里的系统管理页，⌘K 里也别露出来。
        ].filter((c) => canAccess(role, c.id));
    }, [nav, role]);
    const filtered = useMemo(() => {
        // 功能开关：关闭/无权限的功能不出现（与导航同源，见 lib/features.ts PATH_FEATURE）
        const allowed = cmds.filter((c) => {
            const f: FeatureKey | undefined = PATH_FEATURE[c.id];
            return !f || featureAllows(featureFlags[f], user?.role);
        });
        const s = q.trim().toLowerCase();
        if (!s)
            return allowed;
        return allowed.filter((c) => [c.label, c.hint ?? "", tr(c.label), tr(c.hint ?? ""), tr(c.group)].join(" ").toLowerCase().includes(s));
    }, [cmds, q, featureFlags, user?.role, locale]);
    // ── 异步记录搜索：≥2 字触发，防抖 + 序号丢旧 ──
    useEffect(() => {
        const s = q.trim();
        if (!open || s.length < 2) {
            setRemote({ status: "idle" });
            return;
        }
        setRemote({ status: "loading" });
        const seq = ++reqSeq.current;
        const timer = setTimeout(() => {
            const toCmd = (kind: string, id: string, label: string, hint: string, to: string): Cmd => ({
                id: `${kind}-${id}`, label, hint, group: kind, icon: <Search size={15}/>, run: () => nav(to),
            });
            const reviewsP = api.listReviews({ q: s, size: 5 }).then((r) => r.items.map((it) => toCmd("合同记录", String(it.review_id), `${it.filename ?? "（未命名）"}`, `${it.ctype ?? "通用"} · ${it.gate_status ?? "—"}`, `/review/${it.review_id}`)));
            const templatesP = api.listTemplates({ q: s }).then((r) => r.items.slice(0, 5).map((t) => toCmd("模板", t.code, `${t.name}`, `code ${t.code} · v${t.version}`, "/templates")));
            const rulesP = rulesCached().then((rs) => rs.filter((r) => (r.id + r.name).toLowerCase().includes(s.toLowerCase())).slice(0, 5)
                .map((r) => toCmd("规则", r.id, r.name, r.id, "/rules")));
            Promise.allSettled([reviewsP, templatesP, rulesP]).then(([rv, tp, rl]) => {
                if (seq !== reqSeq.current)
                    return; // 已有更新的查询，丢旧
                const items = [rv, tp, rl].flatMap((x) => (x.status === "fulfilled" ? x.value : []));
                const allFailed = [rv, tp, rl].every((x) => x.status === "rejected");
                setRemote(allFailed ? { status: "error" } : { status: "done", items });
            });
        }, 300);
        return () => clearTimeout(timer);
    }, [q, open, nav]);
    useEffect(() => {
        function onKey(e: KeyboardEvent) {
            if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
                e.preventDefault();
                setOpen((o) => !o);
                setQ("");
                setIdx(0);
            }
            else if (e.key === "Escape")
                setOpen(false);
        }
        function onOpenEvent() { setOpen(true); setQ(""); setIdx(0); }
        window.addEventListener("keydown", onKey);
        window.addEventListener("st:open-palette", onOpenEvent);
        return () => {
            window.removeEventListener("keydown", onKey);
            window.removeEventListener("st:open-palette", onOpenEvent);
        };
    }, []);
    useEffect(() => { if (open)
        setTimeout(() => inputRef.current?.focus(), 30); }, [open]);
    useModalRegistration(open);
    useEffect(() => { setIdx(0); }, [q]);
    // 键盘导航作用于「静态命令 + 远端结果」合并后的扁平列表
    const remoteItems = remote.status === "done" ? remote.items : [];
    const flat = useMemo(() => [...filtered, ...remoteItems], [filtered, remoteItems]);
    if (!open)
        return null;
    function runAt(i: number) {
        const c = flat[i];
        if (!c)
            return;
        setOpen(false);
        c.run();
    }
    const showRemote = q.trim().length >= 2;
    const remoteGroups = (["合同记录", "模板", "规则"] as const)
        .map((g) => ({ group: g, items: remoteItems.filter((c) => c.group === g) }))
        .filter((g) => g.items.length > 0);
    let rowNo = -1; // 静态与远端统一编号（idx 对应 flat 下标）
    const renderCmd = (c: Cmd) => {
        rowNo += 1;
        const my = rowNo;
        return (<button key={c.id} onClick={() => runAt(my)} onMouseEnter={() => setIdx(my)} className={`flex w-full items-center gap-3 ${itemRadius} px-3 py-2.5 text-left text-sm ${my === idx ? "bg-[var(--theme-primary-soft)] text-text" : "text-text-2"}`} role="option" aria-selected={my === idx}>
        <span className="shrink-0 text-text-3">{c.icon}</span>
        <span className="min-w-0 flex-1 truncate">{tr(c.label)}</span>
        {c.hint && <span className="shrink-0 font-mono text-[11px] text-faint">{tr(c.hint)}</span>}
        <span className="shrink-0 text-xs text-faint">{tr(c.group)}</span>
      </button>);
    };
    return (<div className="fixed inset-0 z-modal flex items-start justify-center bg-black/30 pt-[12vh] backdrop-blur-sm" onClick={() => setOpen(false)} role="dialog" aria-modal="true" aria-label={tr("命令面板")}>
      <div className={`w-full max-w-lg overflow-hidden border border-border-strong bg-[var(--theme-elevated)] shadow-[var(--theme-shadow-lg)] fade-up ${panelRadius}`} onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-2.5 border-b border-border px-4 py-3">
          <Search size={16} className="shrink-0 text-text-3"/>
          <input ref={inputRef} value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => {
            if (e.key === "ArrowDown") {
                e.preventDefault();
                setIdx((i) => Math.min(i + 1, flat.length - 1));
            }
            else if (e.key === "ArrowUp") {
                e.preventDefault();
                setIdx((i) => Math.max(i - 1, 0));
            }
            else if (e.key === "Enter") {
                e.preventDefault();
                runAt(idx);
            }
        }} placeholder={tr("搜页面、动作，或输入 ≥2 字搜合同 / 模板 / 规则…")} className="w-full bg-transparent text-sm text-text outline-none placeholder:text-[var(--theme-text-faint)]" aria-label={tr("命令搜索")}/>
          <kbd className="rounded border border-[var(--theme-border)] bg-[var(--theme-surface-2)] px-1.5 py-0.5 [font-family:var(--theme-font-mono)] text-[10px] text-[var(--theme-text-3)]">Esc</kbd>
        </div>
        <div className="max-h-80 overflow-auto p-1.5" role="listbox">
          {flat.length === 0 && remote.status !== "loading" && (<div className="px-3 py-6 text-center text-sm text-muted">{"" + tr("无匹配项") + ""}</div>)}
          {filtered.map(renderCmd)}
          {showRemote && (<>
              {remote.status === "loading" && (<div className="space-y-1.5 px-3 py-2" aria-label={tr("搜索中")}>
                  {[0, 1, 2].map((i) => (<div key={i} className="h-8 animate-pulse rounded-md bg-[var(--theme-surface-2)]" style={{ opacity: 1 - i * 0.25 }}/>))}
                </div>)}
              {remote.status === "error" && (<div className="px-3 py-2 text-xs text-[var(--theme-text-3)]">{"" + tr("记录搜索暂时不可用，页面命令不受影响。") + ""}</div>)}
              {remoteGroups.map((g) => (<div key={g.group}>
                  <div className="px-3 pb-1 pt-2.5 text-[11px] font-medium text-[var(--theme-text-faint)]">{tr(g.group)}</div>
                  {g.items.map(renderCmd)}
                </div>))}
              {remote.status === "done" && remoteItems.length === 0 && (<div className="px-3 py-2 text-xs text-[var(--theme-text-3)]">{locale === "en" ? <>No contracts, templates, or rules match “{q.trim()}”.</> : <>没有与「{q.trim()}」匹配的合同、模板或规则。</>}</div>)}
            </>)}
        </div>
        <div className="border-t border-border px-4 py-2 text-xs text-faint">{"" + tr("⌘K / Ctrl+K 唤起 · ≥2 字搜合同记录 / 模板 / 规则 · 双层审查 · 内规优先 + 常规法律") + "        "}</div>
      </div>
    </div>);
}
