import {tr, trf} from "@/locale/language";
import { useEffect, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { BarTrend, Donut, GateBar, HBars } from "@/components/charts";
import { EmptyState } from "@/components/ui/feedback";
import { Hint } from "@/components/ui/Hint";
import { ReadinessCard } from "./ReadinessCard";
import { staggerDelay, useCountUp } from "@/lib/animations";
import { featureAllows, PATH_FEATURE } from "@/lib/features";
import type { ChartPalette } from "@/lib/theme";
import { getChartPalette, useDesignSystem, useResolvedMode, type DesignSystem } from "@/lib/themes";
import type { DashboardBrief, DashboardKpi, DashboardStats } from "@/lib/types";
import { canAccess } from "@/lib/perm";
import { useAuthStore } from "@/store/authStore";
import { useDashboardStore } from "@/store/dashboardStore";
import { useFeatureStore } from "@/store/featureStore";
const DECISION_ROLES = ["管理员", "法务", "财务"];
const PERIOD_LABEL: Record<string, string> = { month: "近 30 天", quarter: "近一季", year: "近一年" };
/* ── 设计系统条件映射（clauselens 分支 = 改造前原类名原值，像素级不变）─────────────
   bg-clay/15、bg-clay/[0.06]、bg-warning/90、bg-danger-bg/40、bg-text/text-paper、
   text-warning-700、group-hover:text-clay、hover:bg-surface-3 等是 Tailwind 静态色
   或透明度变体，桥接层覆写不到，在 Gemini/ChatGPT 下会漏出 ClauseLens 暖色，必须分流。 */
const HERO_CARD: Record<DesignSystem, string> = {
    apple: "rounded-lg border border-border-strong bg-surface shadow-sm",
};
const HERO_DARK_R: Record<DesignSystem, string> = {
    apple: "rounded-lg border border-border bg-surface p-[18px] shadow-[var(--theme-shadow)]",
};
const PANEL_CARD: Record<DesignSystem, string> = {
    apple: "rounded-md border border-border-strong bg-surface p-5",
};
const PANEL_DARK_R: Record<DesignSystem, string> = {
    apple: "rounded-lg border border-border bg-surface p-5 shadow-[var(--theme-shadow)]",
};
const BOX_R: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
const ROW_R: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
const ROW_HOVER: Record<DesignSystem, string> = {
    apple: "hover:bg-clay/[0.06]",
};
const SEG_WRAP_R: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
const SEG_BTN_R: Record<DesignSystem, string> = {
    apple: "rounded-sm",
};
const SEG_ACTIVE: Record<DesignSystem, string> = {
    apple: "bg-clay/15 font-medium text-clay",
};
const WARN_LABEL: Record<DesignSystem, string> = {
    apple: "text-warning-700",
};
const WARN_COUNT: Record<DesignSystem, string> = {
    apple: "bg-warning/90",
};
const ERR_BANNER: Record<DesignSystem, string> = {
    apple: "rounded-md border border-danger-line bg-danger-bg/40 px-4 py-3 text-sm text-danger",
};
const LINK_HOVER: Record<DesignSystem, string> = {
    apple: "group-hover:text-clay",
};
function fmtPct(r: number | null): string {
    return r === null || r === undefined ? "—" : `${(r * 100).toFixed(r >= 0.995 || r === 0 ? 0 : 1)}%`;
}
function fmtDuration(ms: number | null): string {
    if (ms === null || ms === undefined)
        return "—";
    return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`;
}
function fmtAmount(n: number | null | undefined): string {
    if (n === null || n === undefined || n === 0)
        return "—";
    if (n >= 1e8)
        return `¥${(n / 1e8).toFixed(n >= 1e10 ? 0 : 1)}亿`;
    if (n >= 1e4)
        return `¥${(n / 1e4).toFixed(n >= 1e6 ? 0 : 1)}万`;
    return `¥${n.toLocaleString("zh-CN")}`;
}
// ============ Hero KPI 块（1 主 3 支撑）============
// 主：本期审查的数字 — 70-96px serif light，旁边 metadata 12-14px 小字
// 支撑：高危拦截 / 平均出解 / 涉密合规端点处理 — 36-48px 数字
function HeroKpi({ kpi, palette }: {
    kpi: DashboardKpi;
    palette: "light" | "dark";
}) {
    const ds = useDesignSystem();
    const dark = palette === "dark";
    const tone = dark
        ? { num: "text-text", accent: "text-clay", lab: "text-text-3", sub: "text-muted", divider: "border-border" }
        : { num: "text-text", accent: "text-clay", lab: "text-text-3", sub: "text-text-3", divider: "border-border-strong" };
    // 主 hero 数字 count-up：从 0 缓动到目标值（600ms ease-out，prefers-reduced-motion 即跳过）
    const periodCount = useCountUp(kpi.period_total);
    return (<div className={dark ? HERO_DARK_R[ds] : HERO_CARD[ds]}>
      {/* 主锚点 */}
      <div className="px-7 pt-7 pb-5">
        <div className={`eyebrow ${tone.lab}`}>{"" + tr("本期审查") + ""}</div>
        <div className="mt-2 flex items-baseline gap-5">
          <span className={`num-hero ink-fact ${dark ? "text-6xl" : "text-5xl"} ${tone.num}`} style={{ fontVariantNumeric: "tabular-nums" }}>
            {periodCount}
          </span>
          <span className={`text-sm ${tone.sub}`}>{"" + tr("累计") + " "}<span className={`font-mono ${tone.num}`}>{kpi.total_all}</span>{" " + tr("份") + "          "}</span>
          <span className="idb fact"><span className="dot"/>{"" + tr("实测值") + ""}</span>
        </div>
      </div>

      {/* 支撑数据（细 hairline 分割 · 四栏） */}
      <div className={`grid grid-cols-2 border-t xl:grid-cols-4 ${tone.divider}`}>
        <SupportCell label={tr("高危拦截")} value={String(kpi.high_risk_intercepted)} accent hint={<Hint text="命中高危规则或高危常法风险的合同数——必须处理后才能往下走。" termKey="高危拦截"/>} sub={kpi.high_risk_rate === null ? "暂无数据" : trf("占比 __0__", [fmtPct(kpi.high_risk_rate)])} palette={palette}/>
        <SupportCell label={tr("平均出解")} value={fmtDuration(kpi.avg_duration_ms)} sub="单份审查耗时" palette={palette} divider/>
        <SupportCell label={tr("期间合同金额")} value={fmtAmount(kpi.period_amount_sum)} accent sub={kpi.period_amount_count ? `${kpi.period_amount_count} 份已识别金额` : "本期未识别金额"} palette={palette} divider/>
        <SupportCell label={tr("涉密合规端点处理")} hint={<Hint text="涉密/海外敏感合同的 LLM 调用只走签了保密协议的合规端点，这是路由层硬约束——这个比例是合规证据。" termKey="合规端点"/>} value={kpi.classified_total === 0 ? "—" : fmtPct(kpi.classified_local_rate)} accent sub={kpi.classified_total === 0 ? "本期无涉密合同" : `${kpi.classified_local}/${kpi.classified_total} 份 · 走合规端点`} palette={palette} divider/>
      </div>
    </div>);
}
function SupportCell({ label, value, sub, accent, palette, divider, hint }: {
    label: string;
    value: string;
    sub?: string;
    accent?: boolean;
    palette: "light" | "dark";
    divider?: boolean;
    hint?: ReactNode;
}) {
    const dark = palette === "dark";
    const num = accent ? "text-clay" : "text-text";
    return (<div className={`min-w-0 px-3 py-4 sm:px-5 lg:px-7 ${divider ? (dark ? "border-l border-border" : "border-l border-border-strong") : ""}`}>
      <div className={`flex flex-wrap items-center gap-1.5 eyebrow ${dark ? "text-muted" : "text-text-3"}`}>
        {label}
        {hint}
        <span className="idb fact sm"><span className="dot"/>{"" + tr("实测值") + ""}</span>
      </div>
      <div className={`mt-1.5 font-mono text-3xl font-medium tabular-nums ink-fact ${num}`}>{value}</div>
      {sub && <div className="mt-1 text-xs text-text-3">{tr(sub)}</div>}
    </div>);
}
// ============ 态势区（去 rounded-xl 包裹，改 hairline 1px 分隔） ============
function Panel({ title, palette, children }: {
    title: string;
    palette: "light" | "dark";
    children: ReactNode;
}) {
    const ds = useDesignSystem();
    const dark = palette === "dark";
    return (<div className={dark ? PANEL_DARK_R[ds] : PANEL_CARD[ds]}>
      <div className="eyebrow mb-3 text-text-3">{title}</div>
      {children}
    </div>);
}
function Situation({ stats, palette }: {
    stats: DashboardStats;
    palette: "light" | "dark";
}) {
    const ds = useDesignSystem();
    const p: ChartPalette = getChartPalette(ds, palette);
    const risk = [
        { label: "高", value: stats.risk_levels.高, color: p.risk.高 },
        { label: "中", value: stats.risk_levels.中, color: p.risk.中 },
        { label: "低", value: stats.risk_levels.低, color: p.risk.低 },
    ];
    return (<div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
      <Panel title={tr("审查量趋势 · 按周")} palette={palette}>
        <BarTrend data={stats.trend} color={p.trend} axis={p.axis}/>
      </Panel>
      <Panel title={tr("风险等级分布 · 常法")} palette={palette}>
        <Donut segs={risk} track={p.track} centerLabel="条风险" centerColor={p.center}/>
      </Panel>
      <Panel title={tr("内规违反 · 按归口部门")} palette={palette}>
        <HBars rows={stats.dept_violations.map((d) => ({ label: d.owner_dept, value: d.count }))} color={p.bar} labelColor={tr(p.label)} track={p.track}/>
      </Panel>
      <Panel title={tr("门槛结论分布")} palette={palette}>
        <GateBar data={stats.gate} colors={p.gate} labelColor={tr(p.label)} track={p.track}/>
      </Panel>
    </div>);
}
// ============ 列表行（紧凑、无每行 border、仅 hover 着色） ============
function BriefRow({ it, onClick }: {
    it: DashboardBrief;
    onClick: () => void;
}) {
    const ds = useDesignSystem();
    return (<button onClick={onClick} className={`group flex w-full items-center gap-3 ${ROW_R[ds]} px-3 py-2.5 text-left text-sm ${ROW_HOVER[ds]}`}>
      {it.high_count > 0
            ? <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-danger" title={trf("含 __0__ 项高危", [it.high_count])}/>
            : <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-surface-2"/>}
      <span className="min-w-0 flex-1 truncate text-text">{it.filename ?? "（未命名）"}</span>
      <span className="font-mono text-xs text-text-3">{it.ctype ?? "通用"}</span>
      <span className={`shrink-0 font-mono text-[12px] uppercase tracking-wider ${it.gate_status === "未通过" ? "text-danger"
            : it.gate_status === "通过但需确认" ? "text-warning" : "text-text-3"}`}>
        {it.gate_status ?? "—"}
      </span>
    </button>);
}
// ============ 主页 ============
export function HomePage() {
    const navigate = useNavigate();
    const ds = useDesignSystem();
    const mode = useResolvedMode();
    const user = useAuthStore((s) => s.user);
    const featureFlags = useFeatureStore((s) => s.flags);
    const { stats, todo, period, loading, err, setPeriod, load } = useDashboardStore();
    const isDecision = !!user && DECISION_ROLES.includes(user.role);
    useEffect(() => { void load(); }, [period, load]);
    // 上线准备卡仅决策层（业务角色 403，不发请求）
    const loadReadiness = useDashboardStore((s) => s.loadReadiness);
    useEffect(() => { if (isDecision)
        void loadReadiness(); }, [isDecision, loadReadiness]);
    const quickLinks = [
        { label: "合同起草", desc: "模板 + 要点 → 修订稿", to: "/draft" },
        { label: "历史记录", desc: "已审合同归档", to: "/history" },
        { label: "规则后台", desc: "维护组织规则", to: "/rules" },
        { label: "系统设置", desc: "Provider / 智能体", to: "/settings" },
    ].filter((l) => {
        // 两道显隐：系统管理页按角色（lib/perm），业务功能按可见性开关（lib/features）
        if (!canAccess(user?.role, l.to))
            return false;
        const f = PATH_FEATURE[l.to];
        return !f || featureAllows(featureFlags[f], user?.role);
    });
    return (<section className="mx-auto max-w-6xl space-y-6">
      {/* 欢迎条 + 主 CTA — 去渐变，改极简（与 Apple/Figma 一致：标题+副标=最克制开场） */}
      <header className="flex flex-wrap items-end gap-5 border-b border-border pb-5">
        <div className="min-w-0 flex-1">
          <div className="eyebrow text-clay">{tr(user?.role ?? "")}{" " + tr("工作台") + ""}</div>
          <h1 className="mt-1 font-serif text-3xl font-light text-text tracking-tight">{"" + tr("你好，") + ""}{user?.name ?? "用户"}
          </h1>
          <p className="mt-1.5 text-sm text-text-2">
            {isDecision ? tr("全局态势 + 待确认审查一屏掌握。") : tr("粘贴或上传合同即可发起双层审查（内规优先 + 常规法律）。")}
          </p>
        </div>
        {(<button onClick={() => navigate("/intake")} className="rounded-md bg-text px-5 py-2.5 text-sm font-medium text-paper shadow-sm hover:bg-text-2">{"" + tr("发起合同审查 →") + "          "}</button>)}
      </header>

      {err && <div className={ERR_BANNER[ds]}>{tr(err)}</div>}

      {/* 业务员：行动在上 */}
      {!isDecision && <ActionBlocks todo={todo} navigate={navigate} quickLinks={quickLinks}/>}

      {/* 周期切换 + Hero KPI（主锚点） */}
      <div className="flex items-center justify-between">
        <div className="text-sm font-medium text-text-2">{"" + tr("态势概览") + " "}<span className="text-text-3">· {stats?.scope === "self" ? tr("仅你创建的") : tr("全局")}</span>
        </div>
        <div className={`flex gap-1 border border-border-strong bg-surface p-1 ${SEG_WRAP_R[ds]}`}>
          {(["month", "quarter", "year"] as const).map((p) => (<button key={p} onClick={() => setPeriod(p)} className={`${SEG_BTN_R[ds]} px-3 py-1.5 text-xs ${period === p ? SEG_ACTIVE[ds] : "text-text-3 hover:text-text"}`}>
              {tr(PERIOD_LABEL[p])}
            </button>))}
        </div>
      </div>

      {stats ? <HeroKpi kpi={stats.kpi} palette={mode}/> : <SkeletonHero loading={loading}/>}
      {stats && <Situation stats={stats} palette={mode}/>}

      {/* 决策层：态势后看上线准备 + 最近高危 + 快捷入口 */}
      {isDecision && (<>
          <ReadinessCard />
          <RecentHigh todo={todo} navigate={navigate}/>
          <QuickLinks links={quickLinks} navigate={navigate}/>
        </>)}
    </section>);
}
function ActionBlocks({ todo, navigate, quickLinks }: {
    todo: ReturnType<typeof useDashboardStore.getState>["todo"];
    navigate: ReturnType<typeof useNavigate>;
    quickLinks: {
        label: string;
        desc: string;
        to: string;
    }[];
}) {
    const ds = useDesignSystem();
    const pending = todo?.todo ?? [];
    return (<>
      {pending.length > 0 && (<div className={`border-l-2 border-warning border border-border-strong bg-surface px-5 py-4 ${BOX_R[ds]}`}>
          <div className="mb-2 flex items-center gap-2">
            <span className={`eyebrow ${WARN_LABEL[ds]}`}>{"" + tr("待我确认") + ""}</span>
            <span className={`rounded-full px-1.5 py-0.5 font-mono text-[10px] text-white ${WARN_COUNT[ds]}`}>{pending.length}</span>
          </div>
          <div className="-mx-2 space-y-0.5">
            {pending.map((it, i) => (<div key={it.review_id} className="fade-up" style={staggerDelay(i, 50)}>
                <BriefRow it={it} onClick={() => navigate(`/review/${it.review_id}`)}/>
              </div>))}
          </div>
        </div>)}
      <QuickLinks links={quickLinks} navigate={navigate}/>
    </>);
}
function RecentHigh({ todo, navigate }: {
    todo: ReturnType<typeof useDashboardStore.getState>["todo"];
    navigate: ReturnType<typeof useNavigate>;
}) {
    const ds = useDesignSystem();
    const rows = todo?.recent_high ?? [];
    return (<div className={`border border-border-strong bg-surface p-5 ${BOX_R[ds]}`}>
      <div className="eyebrow mb-3 text-text-3">{"" + tr("最近高危 / 未通过合同") + ""}</div>
      {rows.length === 0
            ? <EmptyState kind="done" title={tr("暂无高危或未通过记录")} hint={tr("命中的合同会列在这里，点行进详情。")}/>
            : <div className="-mx-2 space-y-0.5">{rows.map((it, i) => (<div key={it.review_id} className="fade-up" style={staggerDelay(i, 50)}>
              <BriefRow it={it} onClick={() => navigate(`/review/${it.review_id}`)}/>
            </div>))}</div>}
    </div>);
}
function QuickLinks({ links, navigate }: {
    links: {
        label: string;
        desc: string;
        to: string;
    }[];
    navigate: ReturnType<typeof useNavigate>;
}) {
    const ds = useDesignSystem();
    return (<div className={`grid grid-cols-2 gap-px overflow-hidden border border-border-strong bg-surface-2 md:grid-cols-4 ${BOX_R[ds]}`}>
      {links.map((l, i) => (<button key={l.to} onClick={() => navigate(l.to)} className="group fade-up flex flex-col items-start gap-1 bg-surface px-4 py-4 text-left transition-[background-color,transform] duration-150 hover:bg-surface-2 hover:-translate-y-px" style={staggerDelay(i, 50)}>
          <span className={`text-sm font-medium text-text ${LINK_HOVER[ds]}`}>{tr(l.label)}</span>
          <span className="text-xs text-text-3">{tr(l.desc)}</span>
        </button>))}
    </div>);
}
function SkeletonHero({ loading }: {
    loading: boolean;
}) {
    const ds = useDesignSystem();
    return (<div className={`border border-border-strong bg-surface animate-pulse ${BOX_R[ds]}`}>
      <div className="px-7 pt-7 pb-5">
        <div className="h-3 w-16 rounded bg-surface-2"/>
        <div className="mt-3 h-12 w-32 rounded bg-surface-2"/>
        <div className="mt-2 text-xs text-text-3">{loading ? tr("读取中…") : ""}</div>
      </div>
      <div className="grid grid-cols-3 border-t border-border-strong">
        {[0, 1, 2].map((i) => (<div key={i} className={`px-7 py-5 ${i > 0 ? "border-l border-border-strong" : ""}`}>
            <div className="h-3 w-14 rounded bg-surface-2"/>
            <div className="mt-2 h-6 w-16 rounded bg-surface-2"/>
          </div>))}
      </div>
    </div>);
}
