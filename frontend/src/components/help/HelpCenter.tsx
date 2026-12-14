import {tr, trf} from "@/locale/language";
/* 帮助中心：PCDS 式三页签弹层——本页怎么读 / 使用手册 / 术语词典。
   内容全部来自 content/help 静态数据；复用 ui/Dialog 原语（三设计系统圆角分流）。 */
import { BookOpen, CircleHelp, FileQuestion, GraduationCap, Search } from "lucide-react";
import { useEffect } from "react";
import { Link, useLocation } from "react-router-dom";
import { Dialog, DialogBody, DialogFooter, DialogHeader } from "@/components/ui/Dialog";
import { GLOSSARY, glossaryHas, manualFor, PAGE_HELPS, pageKeyFor, searchGlossary } from "@/content/help";
import { useAuthStore } from "@/store/authStore";
import { useHelpStore, type HelpTab } from "@/store/helpStore";
const TABS: {
    key: HelpTab;
    label: string;
    icon: typeof FileQuestion;
}[] = [
    { key: "page", label: "本页怎么读", icon: FileQuestion },
    { key: "manual", label: "使用手册", icon: BookOpen },
    { key: "glossary", label: "术语词典", icon: GraduationCap },
];
export function HelpCenter() {
    const { helpOpen, tab, glossaryQ, glossaryTermKey, closeHelp, openHelp, openOnboarding } = useHelpStore();
    const { pathname } = useLocation();
    const user = useAuthStore((s) => s.user);
    const pageKey = pageKeyFor(pathname);
    const help = PAGE_HELPS[pageKey];
    // Esc 关闭（Dialog 原语不带键盘处理）
    useEffect(() => {
        if (!helpOpen)
            return;
        const onKey = (e: KeyboardEvent) => { if (e.key === "Escape")
            closeHelp(); };
        window.addEventListener("keydown", onKey);
        return () => window.removeEventListener("keydown", onKey);
    }, [helpOpen, closeHelp]);
    // 路由变化时「本页怎么读」跟随（开着的状态下切页）
    useEffect(() => { }, [pathname]);
    const chipR = "rounded-md";
    return (<Dialog open={helpOpen} onClose={closeHelp} className="max-w-2xl">
      <DialogHeader className="flex items-center gap-3">
        <CircleHelp size={17} className="shrink-0 text-[var(--theme-primary)]"/>
        <div className="min-w-0 flex-1">
          <div className="text-sm font-medium text-[var(--theme-text)]">{"" + tr("帮助中心") + ""}</div>
          <div className="mt-0.5 text-[11px] text-[var(--theme-text-3)]">{"" + tr("当前页：") + ""}{tr(help.title)}</div>
        </div>
        <button onClick={closeHelp} aria-label={tr("关闭帮助中心")} className="rounded-md px-2 py-1 text-xs text-[var(--theme-text-3)] hover:bg-[var(--theme-surface-2)] hover:text-[var(--theme-text)]">{"" + tr("Esc 关闭") + "        "}</button>
      </DialogHeader>

      {/* 页签条 */}
      <div className="flex gap-1 border-b border-[var(--theme-border)] px-4 pt-2" role="tablist">
        {TABS.map((t) => (<button key={t.key} role="tab" aria-selected={tab === t.key} onClick={() => useHelpStore.setState({ tab: t.key })} className={`flex items-center gap-1.5 border-b-2 px-3 pb-2 text-[13px] transition-colors ${tab === t.key
                ? "border-[var(--theme-primary)] font-medium text-[var(--theme-text)]"
                : "border-transparent text-[var(--theme-text-3)] hover:text-[var(--theme-text)]"}`}>
            <t.icon size={14} aria-hidden/>
            {t.key === "glossary" ? trf("术语词典 __0__", [GLOSSARY.length]) : tr(t.label)}
          </button>))}
      </div>

      <DialogBody className="max-h-[62vh] min-h-[300px] overflow-auto">
        {tab === "page" && <PageTab helpKey={pageKey} onTerm={(t) => openHelp("glossary", t)} chipR={chipR}/>}
        {tab === "manual" && <ManualTab role={user?.role}/>}
        {tab === "glossary" && <GlossaryTab q={glossaryTermKey ? tr(glossaryTermKey) : glossaryQ}/>}
      </DialogBody>

      <DialogFooter className="flex items-center justify-between">
        <span className="text-[11px] text-[var(--theme-text-faint)]">{"" + tr("内容与系统版本同步更新；找不到答案请联系管理员。") + "        "}</span>
        <button onClick={openOnboarding} className="inline-flex items-center gap-1.5 rounded-md border border-[var(--theme-border)] bg-[var(--theme-surface-2)] px-3 py-1.5 text-xs text-[var(--theme-text-2)] hover:text-[var(--theme-text)]">
          <GraduationCap size={13}/>{" " + tr("再看一遍新手引导") + "        "}</button>
      </DialogFooter>
    </Dialog>);
}
function SectionLabel({ children }: {
    children: string;
}) {
    return <div className="eyebrow mb-2 mt-5 first:mt-0 text-[var(--theme-text-muted)]">{children}</div>;
}
function PageTab({ helpKey, onTerm, chipR }: {
    helpKey: keyof typeof PAGE_HELPS;
    onTerm: (t: string) => void;
    chipR: string;
}) {
    const help = PAGE_HELPS[helpKey];
    return (<div>
      <SectionLabel>{"" + tr("这一页回答什么问题") + ""}</SectionLabel>
      <p className="text-sm font-medium text-[var(--theme-text)]">{tr(help.answers)}</p>

      <SectionLabel>{"" + tr("怎么读") + ""}</SectionLabel>
      <ol className="space-y-2">
        {help.steps.map((s, i) => (<li key={i} className="flex gap-2.5 text-[13px] leading-relaxed text-[var(--theme-text-2)]">
            <span className="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full bg-[var(--theme-primary-soft)] font-mono text-[11px] text-[var(--theme-primary)]">{i + 1}</span>
            <span>{tr(s)}</span>
          </li>))}
      </ol>

      <SectionLabel>{"" + tr("读完做什么") + ""}</SectionLabel>
      <p className="text-[13px] text-[var(--theme-text-2)]">{tr(help.next)}</p>
      {help.nextTo && (<Link to={help.nextTo} onClick={() => useHelpStore.getState().closeHelp()} className="mt-2 inline-flex items-center gap-1 text-[13px] font-medium text-[var(--theme-primary)] hover:text-[var(--theme-primary-hover)]">{"" + tr("前往 →") + "        "}</Link>)}

      <SectionLabel>{"" + tr("本页高频术语") + ""}</SectionLabel>
      <div className="flex flex-wrap gap-1.5">
        {help.terms.filter(glossaryHas).map((t) => (<button key={t} onClick={() => onTerm(t)} className={`border border-[var(--theme-border)] bg-[var(--theme-surface-2)] px-2.5 py-1 text-xs text-[var(--theme-text-2)] hover:border-[var(--theme-primary)] hover:text-[var(--theme-primary)] ${chipR}`}>
            {tr(t)}
          </button>))}
      </div>
    </div>);
}
function ManualTab({ role }: {
    role?: string;
}) {
    const sections = manualFor(role);
    return (<div className="space-y-4">
      {sections.map((s) => (<details key={s.id} className="group rounded-lg border border-[var(--theme-border)] bg-[var(--theme-surface-2)] open:bg-[var(--theme-surface)]" open={s.id === "login" || s.role === role}>
          <summary className="flex cursor-pointer list-none items-center gap-2 px-3.5 py-2.5 text-[13px] font-medium text-[var(--theme-text)]">
            <span className="rounded bg-[var(--theme-primary-soft)] px-1.5 py-0.5 text-[10px] text-[var(--theme-primary)]">{tr(s.role)}</span>
            {tr(s.title)}
          </summary>
          <div className="space-y-2 border-t border-[var(--theme-border)] px-3.5 py-3">
            {s.paragraphs.map((p, i) => (<p key={i} className="text-[13px] leading-relaxed text-[var(--theme-text-2)]">{tr(p)}</p>))}
          </div>
        </details>))}
    </div>);
}
function GlossaryTab({ q }: {
    q: string;
}) {
    const results = searchGlossary(q);
    return (<div>
      <div className="mb-3 flex items-center gap-2 rounded-lg border border-[var(--theme-border-strong)] bg-[var(--theme-surface)] px-3 py-2">
        <Search size={14} className="shrink-0 text-[var(--theme-text-3)]"/>
        <input value={q} onChange={(e) => useHelpStore.setState({ glossaryQ: e.target.value, glossaryTermKey: undefined })} placeholder={tr("搜索术语，如 内规、涉密、零偏离…")} className="w-full bg-transparent text-sm text-[var(--theme-text)] outline-none placeholder:text-[var(--theme-text-faint)]" aria-label={tr("搜索术语")}/>
      </div>
      {results.length === 0 && (<div className="py-8 text-center text-sm text-[var(--theme-text-muted)]">{"" + tr("没有匹配的术语，换个关键词试试。") + ""}</div>)}
      <div className="divide-y divide-[var(--theme-border-subtle)]">
        {results.map((e) => (<details key={e.term} className="group py-2.5" open={results.length <= 2}>
            <summary className="flex cursor-pointer list-none items-baseline gap-2.5">
              <span className="shrink-0 text-sm font-medium text-[var(--theme-text)]">{tr(e.term)}</span>
              <span className="min-w-0 flex-1 truncate text-xs text-[var(--theme-text-3)]">{tr(e.short)}</span>
              <span className="shrink-0 text-[11px] text-[var(--theme-primary)] group-open:hidden">{"" + tr("详解") + ""}</span>
            </summary>
            <p className="mt-1.5 pl-0.5 text-[13px] leading-relaxed text-[var(--theme-text-2)]">{tr(e.detail)}</p>
          </details>))}
      </div>
    </div>);
}
