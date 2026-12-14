import { AppearancePicker } from "./AppearancePicker";
import { BrandMark } from "./BrandMark";
import { tr } from "@/locale/language";
import { LanguageToggle } from "@/locale/LanguageToggle";
import { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { LayoutDashboard, FileText, History, FileEdit, BookOpen, Settings, LogOut, Menu, X, MessageSquareText, GitCompareArrows, ClipboardList, PanelLeftClose, PanelLeftOpen, Search, Sparkles, Users, } from "lucide-react";
import { Breadcrumb } from "@/components/Breadcrumb";
import { HealthChip } from "@/app/HealthChip";
import { CommandPalette } from "@/components/CommandPalette";
import { HelpButton } from "@/components/help/HelpButton";
import { HelpCenter } from "@/components/help/HelpCenter";
import { OnboardingDialog } from "@/components/help/OnboardingDialog";
import { CopilotPanel } from "@/features/copilot/CopilotPanel";
import { useCopilotStore } from "@/store/copilotStore";
import { useAuthStore } from "@/store/authStore";
import { canAccess } from "@/lib/perm";
import { useFeatureStore } from "@/store/featureStore";
import { featureAllows, type FeatureKey } from "@/lib/features";
import { shouldShowOnboarding, useHelpStore } from "@/store/helpStore";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
// 工作流组（业务高频）。审查结果/修改建议是审查的下游动作（无具体审查时直达=空页），
// 收敛为上下文入口（审查页/历史页/接入页），不占一级导航（反馈 3+9）；路由全保留，⌘K 直达。
// feature：归属某个功能可见性开关（`lib/features.ts`），关掉即从导航消失；未标注的始终可见。
const NAV_WORK: {
    to: string;
    label: string;
    icon: typeof FileText;
    end: boolean;
    feature?: FeatureKey;
}[] = [
    { to: "/", label: "首页", icon: LayoutDashboard, end: true },
    { to: "/intake", label: "合同接入", icon: FileText, end: false },
    { to: "/key-info", label: "关键信息", icon: ClipboardList, end: false, feature: "feature_key_info" },
    { to: "/history", label: "历史记录", icon: History, end: false },
    { to: "/draft", label: "合同起草", icon: FileEdit, end: false, feature: "feature_draft" },
    { to: "/compare", label: "合同比对", icon: GitCompareArrows, end: false, feature: "feature_compare" },
];
// 系统组（管理/法务低频）。逐项按角色显隐（lib/perm.canAccess；仅前端显隐，后端 require_role 才是闸）。
const NAV_SYS = [
    { to: "/rules", label: "规则后台", icon: BookOpen, end: false },
    { to: "/laws", label: "常法库", icon: FileText, end: false },
    { to: "/clauses", label: "条款库", icon: BookOpen, end: false },
    { to: "/templates", label: "制式模板", icon: FileText, end: false },
    { to: "/opinion-templates", label: "审批意见模板", icon: ClipboardList, end: false },
    { to: "/users", label: "账户管理", icon: Users, end: false },
    { to: "/settings", label: "系统设置", icon: Settings, end: false },
];
const SIDEBAR_WIDTH: Record<DesignSystem, {
    expanded: string;
    collapsed: string;
}> = {
    apple: { expanded: "w-[232px]", collapsed: "w-[60px]" },
};
const NAV_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-sm",
};
const NAV_ACTIVE: Record<DesignSystem, string> = {
    apple: "bg-clay/15 text-clay",
};
export function Layout() {
    const { user, logout } = useAuthStore();
    const ds = useDesignSystem();
    const [navOpen, setNavOpen] = useState(false);
    const [navCollapsed, setNavCollapsed] = useState(() => typeof window !== "undefined" && window.localStorage.getItem("clauselens-nav") === "collapsed");
    useEffect(() => {
        window.localStorage.setItem("clauselens-nav", navCollapsed ? "collapsed" : "expanded");
        document.body.dataset.nav = navCollapsed ? "collapsed" : "expanded";
    }, [navCollapsed]);
    // 首次登录弹新手引导（localStorage 按用户名标记，同人同浏览器只弹一次；
    // 账密/SSO 两条登录路径都经 Layout 挂载，全覆盖）
    const openOnboarding = useHelpStore((s) => s.openOnboarding);
    useEffect(() => {
        if (user && shouldShowOnboarding(user.name))
            openOnboarding();
    }, [user, openOnboarding]);
    // 「系统」那组按角色显隐：普通用户（业务）一项都看不到，整组连标题一起收起。
    const navSys = NAV_SYS.filter((n) => canAccess(user?.role, n.to));
    const widths = SIDEBAR_WIDTH[ds];
    const navRadius = NAV_RADIUS[ds];
    const navActive = NAV_ACTIVE[ds];
    // 功能可见性开关：每次登录用户变化都强制重拉（同一标签页内换账号/管理员改过开关后不能沿用旧值）
    const loadFeatures = useFeatureStore((s) => s.load);
    const featureFlags = useFeatureStore((s) => s.flags);
    const userName = user?.name ?? null;
    useEffect(() => { if (userName)
        void loadFeatures(true); }, [loadFeatures, userName]);
    const navWork = NAV_WORK.filter((n) => !n.feature || featureAllows(featureFlags[n.feature], user?.role));
    const copilotVisible = featureAllows(featureFlags.feature_copilot, user?.role);
    return (<div className="flex h-full">
      <a href="#main-content" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded-md focus:bg-clay focus:px-3 focus:py-2 focus:text-sm focus:text-white">{"" + tr("跳到主内容") + "      "}</a>
      {navOpen && (<div className="fixed inset-0 z-30 bg-black/40 md:hidden" aria-hidden onClick={() => setNavOpen(false)}/>)}

      <aside className={`apple-sidebar fixed inset-y-0 left-0 z-40 flex shrink-0 flex-col border-r border-[var(--theme-border)] transition-[width,transform] duration-200 md:static md:translate-x-0 ${navCollapsed ? widths.collapsed : widths.expanded} ${navOpen ? "translate-x-0" : "-translate-x-full"}`} style={{ backgroundColor: "var(--theme-surface-2)" }} aria-label={tr("主导航")}>
        {(<div className={`flex items-center gap-3 py-5 ${navCollapsed ? "justify-center px-0" : "px-5"}`}>
            <BrandMark/>
            {!navCollapsed && (<div className="min-w-0">
                <div className="truncate text-sm font-medium tracking-wide text-[var(--theme-text)]">{"" + "ClauseLens" + ""}</div>
                <div className="eyebrow text-[var(--theme-text-faint)]">{tr("智能合同审查")}</div>
              </div>)}
          </div>)}

        {false && (<div className="px-4 pt-5 pb-2">
            <button className="inline-flex h-10 w-full items-center justify-center gap-2 rounded-full border border-[var(--theme-border)] bg-[var(--theme-surface)] px-4 text-sm font-medium text-[var(--theme-text)] shadow-[var(--theme-shadow-sm)] hover:bg-[var(--theme-surface-2)]">
              <Sparkles size={16}/>{" " + tr("发起新审查") + "            "}</button>
          </div>)}

        <nav className="flex-1 overflow-auto px-3 py-1" data-scrollwell>
          {!navCollapsed && true && (<div className="eyebrow px-3 pb-1.5 pt-2 text-[var(--theme-text-muted)]">{"" + tr("工作流") + ""}</div>)}
          {navWork.map((n) => (<NavLink key={n.to} to={n.to} end={n.end} onClick={() => setNavOpen(false)} title={navCollapsed ? tr(n.label) : undefined} className={({ isActive }) => `mb-0.5 flex items-center gap-2.5 px-3 py-2 text-[13px] transition-colors ${navRadius} ${navCollapsed ? "justify-center px-0" : ""} ${isActive ? `${navActive} font-medium` : "text-[var(--theme-text-3)] hover:bg-[var(--theme-surface-3)] hover:text-[var(--theme-text)]"}`}>
              <n.icon size={16} className="shrink-0 opacity-80" aria-hidden/>
              {!navCollapsed && <span className="truncate">{tr(n.label)}</span>}
            </NavLink>))}

          {navSys.length > 0 && !navCollapsed && true && (<div className="eyebrow px-3 pb-1.5 pt-4 text-[var(--theme-text-muted)]">{"" + tr("系统") + ""}</div>)}
          {navSys.length > 0 && navCollapsed && <div className="mx-3 my-2 border-t border-[var(--theme-border)]" aria-hidden/>}
          {navSys.map((n) => (<NavLink key={n.to} to={n.to} end={n.end} onClick={() => setNavOpen(false)} title={navCollapsed ? tr(n.label) : undefined} className={({ isActive }) => `mb-0.5 flex items-center gap-2.5 px-3 py-2 text-[13px] transition-colors ${navRadius} ${navCollapsed ? "justify-center px-0" : ""} ${isActive ? `${navActive} font-medium` : "text-[var(--theme-text-3)] hover:bg-[var(--theme-surface-3)] hover:text-[var(--theme-text)]"}`}>
              <n.icon size={16} className="shrink-0 opacity-80" aria-hidden/>
              {!navCollapsed && <span className="truncate">{tr(n.label)}</span>}
            </NavLink>))}
        </nav>

        <div className="border-t border-[var(--theme-border)] px-3 py-3 text-xs text-[var(--theme-text-3)]">
          {!navCollapsed && (<div className="mb-2 flex items-center justify-between gap-2 px-1">
              <span className="truncate">{user?.name} · {tr(user?.role)}</span>
              <button onClick={() => logout()} className="inline-flex items-center gap-1 text-[var(--theme-text-3)] hover:text-[var(--theme-text)]">
                <LogOut size={13}/>{" " + tr("退出") + "              "}</button>
            </div>)}
          {!navCollapsed && <HealthChip />}
          <button onClick={() => setNavCollapsed((c) => !c)} className="mt-2 hidden w-full items-center justify-center gap-1.5 rounded-md py-1.5 text-[var(--theme-text-3)] hover:bg-[var(--theme-surface-3)] hover:text-[var(--theme-text)] md:inline-flex" aria-label={navCollapsed ? tr("展开导航") : tr("收起导航")} aria-expanded={!navCollapsed}>
            {navCollapsed ? <PanelLeftOpen size={15}/> : <><PanelLeftClose size={15}/>{" " + tr("收起导航") + ""}</>}
          </button>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className={`apple-toolbar sticky top-0 z-20 flex h-14 items-center gap-2 border-b sm:gap-3 border-[var(--theme-border)] px-4 backdrop-blur sm:px-5 ${"bg-[color-mix(in_srgb,var(--theme-bg)_85%,transparent)]"}`}>
          <button onClick={() => setNavOpen((o) => !o)} className="inline-flex h-9 w-9 items-center justify-center rounded-md border border-[var(--theme-border)] bg-[var(--theme-surface)] text-[var(--theme-text-2)] hover:bg-[var(--theme-surface-2)] md:hidden" aria-label={navOpen ? tr("关闭导航") : tr("打开导航")} aria-expanded={navOpen}>
            {navOpen ? <X size={17}/> : <Menu size={17}/>}
          </button>
          <div className="min-w-0 truncate text-sm font-medium tracking-wide sm:text-base text-[var(--theme-text)]">{"" + tr("合同智能审查") + ""}</div>
          <div className="eyebrow hidden min-w-0 truncate text-[var(--theme-text-3)] xl:block">{"" + tr("双层审查 · 内规优先 + 常规法律") + ""}</div>
          <div className="min-w-0 flex-1"/>
          <Breadcrumb />
          <button onClick={() => window.dispatchEvent(new CustomEvent("st:open-palette"))} className="hidden h-9 items-center gap-2 rounded-md border border-[var(--theme-border)] bg-[var(--theme-surface)] px-2.5 text-[var(--theme-text-3)] hover:bg-[var(--theme-surface-2)] hover:text-[var(--theme-text-2)] sm:inline-flex" aria-label={tr("打开命令面板")} title={tr("命令面板（⌘K / Ctrl+K）")}>
            <Search size={14}/>
            <kbd className="rounded border border-[var(--theme-border)] bg-[var(--theme-surface-2)] px-1 py-0.5 [font-family:var(--theme-font-mono)] text-[10px]">⌘K</kbd>
          </button>
          {copilotVisible && <button type="button" className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-md border border-[var(--theme-border)] bg-[var(--theme-surface)] text-[var(--theme-text-2)] sm:hidden" aria-label={tr("展开 AI 副驾")} title={tr("展开 AI 副驾")} onClick={() => {
            useCopilotStore.getState().setOpen(true);
            window.localStorage.setItem("clauselens-copilot", "expanded");
            document.body.dataset.ai = "expanded";
          }}><MessageSquareText size={16} aria-hidden/></button>}
          <HelpButton />
          <AppearancePicker />
          <LanguageToggle />
          
        </header>
        <main className="min-h-0 flex-1 overflow-auto p-4 sm:p-6" id="main-content" data-scrollwell style={{ background: "var(--theme-bg)" }}>
          <Outlet />
        </main>
      </div>
      {copilotVisible && <CopilotPanel />}
      <CommandPalette />
      <HelpCenter />
      <OnboardingDialog />
    </div>);
}
