import { tr } from "@/locale/language";
import { useEffect, useState, type ReactNode } from "react";
import { AlertTriangle, Ban, CheckCircle2, XCircle } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { BusyTimer, Skeleton } from "@/components/ui/feedback";
import { Badge } from "@/components/ui/Badge";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import type { GateItem, GateResult, GateStandardMetric } from "@/lib/types";
import { useGateStore } from "@/store/gateStore";
const KIND_LABEL: Record<string, string> = { hard: "硬指标", target: "目标" };
const OP_SYM: Record<string, string> = { ">=": "≥", "<=": "≤" };
// ── 三系差异映射（clauselens 分支 = 改造前原类名原值，像素不变）────────────────
// 面板容器圆角（对齐 Card 组件）：gemini 大圆角、chatgpt 12px
const PANEL_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-lg",
};
// 提示条圆角（比面板低一级）
const NOTE_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
// 输入框圆角（对齐 Input 组件）
const INPUT_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
// warning 深文字：clauselens 用 warning-700（原值）；gemini/chatgpt 走桥接语义色
const WARN_TEXT: Record<DesignSystem, string> = {
    apple: "text-warning-700",
};
// 柔和底色：clauselens 保留 10% 透明度原视觉；gemini/chatgpt 用语义底
const DANGER_SOFT_BG: Record<DesignSystem, string> = {
    apple: "bg-danger/10",
};
const SUCCESS_SOFT_BG: Record<DesignSystem, string> = {
    apple: "bg-success/10",
};
function pct(v: number | null | undefined): string {
    if (v === null || v === undefined)
        return "—（待数据）";
    return `${+(v * 100).toFixed(1)}%`;
}
export function GateDashboardPage() {
    const { standard, report, emptyMsg, loadingStd, running, err, loadStandard, run } = useGateStore();
    const [baseline, setBaseline] = useState("");
    const ds = useDesignSystem();
    useEffect(() => {
        if (!standard)
            void loadStandard();
    }, [standard, loadStandard]);
    return (<section className="mx-auto max-w-4xl pb-10">
      <div className="mb-1 font-mono text-[12px] uppercase tracking-widest text-clay">{"" + tr("质量门槛 · go/no-go") + ""}</div>
      <h1 className="font-serif text-2xl text-text">{"" + tr("质量门槛看板") + ""}</h1>
      <p className="mt-2 text-sm text-text-2">{"" + tr("对齐业内最高标准：全部硬指标达标才放量；任一未达 / 数据不足 / 较基线回归 → no-go，转人工 / 外部律所。") + "      "}</p>

      {standard?.decision_note && (<div className={`mt-4 border border-[var(--theme-warning-line)] bg-[var(--theme-warning-bg)] px-4 py-3 text-xs leading-relaxed ${PANEL_RADIUS[ds]} ${WARN_TEXT[ds]}`}>
          <span className="font-medium">{"" + tr("门槛决策（") + ""}{standard.decided_by ?? "业务决策层"}）：</span>{standard.decision_note}
        </div>)}

      {/* 运行控制 */}
      <div className="mt-5 flex flex-wrap items-center gap-3">
        <Button onClick={() => run(baseline ? Number(baseline) : undefined)} disabled={running}>
          {running ? tr("评测运行中…") : tr("运行评测 · 出门槛报告")}
        </Button>
        <label className="flex items-center gap-1.5 text-xs text-text-3">{"" + tr("回归基线 run id（可选）") + "          "}<input value={baseline} onChange={(e) => setBaseline(e.target.value.replace(/[^0-9]/g, ""))} placeholder={tr("如 3")} className={`w-20 border border-border bg-surface px-2 py-1 text-sm ${INPUT_RADIUS[ds]}`}/>
        </label>
        {running && <span className="text-xs text-text-2">{"" + tr("跑评测集 · 算 Q1–Q8 · 出 go/no-go…") + " "}<BusyTimer busy={running} className="text-faint"/></span>}
      </div>

      {err && <div className={`mt-3 border border-[var(--theme-danger)] px-3 py-2 text-xs text-danger ${NOTE_RADIUS[ds]} ${DANGER_SOFT_BG[ds]}`}>{err}</div>}
      {emptyMsg && <div className={`mt-3 border border-[var(--theme-warning-line)] bg-[var(--theme-warning-bg)] px-3 py-2 text-xs ${NOTE_RADIUS[ds]} ${WARN_TEXT[ds]}`}>{emptyMsg}</div>}

      {/* 报告 */}
      {report && (<div className="mt-5">
          <VerdictBanner result={report.overall}/>
          <h2 className="mt-5 mb-2 font-serif text-lg text-text">{"" + tr("指标结果") + ""}</h2>
          <MetricTable items={report.overall.items}/>
          <CtypeRelease releasable={report.releasable_ctypes} blocked={report.blocked_ctypes} byCtype={report.by_ctype}/>
        </div>)}

      {/* 门槛标准（始终可看；运行评测需权限） */}
      <h2 className="mt-7 mb-2 font-serif text-lg text-text">{"" + tr("门槛标准 · Q1–Q8") + ""}</h2>
      {loadingStd && <div className="max-w-xl"><Skeleton lines={4}/></div>}
      {standard && <StandardTable metrics={standard.metrics}/>}
      {standard?.grounding_refs && standard.grounding_refs.length > 0 && (<div className={`mt-3 border border-border-strong bg-surface px-3 py-2 text-[13px] leading-relaxed text-text-3 ${NOTE_RADIUS[ds]}`}>
          <div className="mb-1 font-medium text-text-2">{"" + tr("阈值依据") + ""}</div>
          {standard.grounding_refs.map((r, i) => <div key={i}>· {r}</div>)}
        </div>)}
    </section>);
}
function VerdictBanner({ result }: {
    result: GateResult;
}) {
    const ds = useDesignSystem();
    const go = result.verdict === "go";
    return (<div className={`border px-5 py-4 ${PANEL_RADIUS[ds]} ${go ? "border-[var(--theme-success)] bg-[var(--theme-success-bg)]" : "border-[var(--theme-danger)] bg-[var(--theme-danger-bg)]"}`}>
      <div className="flex items-center gap-3">
        <span className={`font-serif text-2xl ${go ? "text-success" : "text-danger"}`}>
          {go ? tr("GO · 可放量") : "NO-GO"}
        </span>
        <span className="font-mono text-[12px] uppercase tracking-widest text-text-3">{result.standard} v{result.standard_version}</span>
        <span className={`gate ${go ? "approved" : "rejected"}`}>{go ? tr("已核准") : tr("未核准")}</span>
      </div>
      <div className="mt-1 text-sm text-text-2">{result.reason}</div>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {result.hard_fail.length > 0 && <Tag tone="high">{"" + tr("硬指标未达") + " "}{result.hard_fail.length}</Tag>}
        {result.hard_missing.length > 0 && <Tag tone="brass">{"" + tr("待数据") + " "}{result.hard_missing.length}</Tag>}
        {result.regressions.length > 0 && <Tag tone="high">{"" + tr("回归") + " "}{result.regressions.length}</Tag>}
        {result.target_fail.length > 0 && <Tag tone="brass">{"" + tr("目标待打磨") + " "}{result.target_fail.length}</Tag>}
        {go && result.target_fail.length === 0 && <Tag tone="low">{"" + tr("全部达标") + ""}</Tag>}
      </div>
    </div>);
}
function MetricTable({ items }: {
    items: GateItem[];
}) {
    const ds = useDesignSystem();
    return (<div className={`overflow-hidden border border-border-strong ${PANEL_RADIUS[ds]}`}>
      <table className="w-full text-left text-[14.5px]">
        <thead className="bg-surface-2 text-text-3">
          <tr>
            <th className="px-3 py-2 font-medium">{"" + tr("指标") + ""}</th>
            <th className="px-3 py-2 font-medium">{"" + tr("性质") + ""}</th>
            <th className="px-3 py-2 font-medium">{"" + tr("适用") + ""}</th>
            <th className="px-3 py-2 font-medium">{"" + tr("实测") + ""}</th>
            <th className="px-3 py-2 font-medium">{"" + tr("门槛") + ""}</th>
            <th className="px-3 py-2 font-medium">{"" + tr("结论") + ""}</th>
          </tr>
        </thead>
        <tbody>
          {items.map((it) => (<tr key={it.key} className="border-t border-border-strong">
              <td className="px-3 py-2 text-text">{it.name}</td>
              <td className="px-3 py-2 text-text-2">{tr(KIND_LABEL[it.kind] ?? it.kind)}</td>
              <td className="px-3 py-2 text-text-3">{it.scope}</td>
              <td className="px-3 py-2 font-mono text-text tabular-nums ink-fact">{pct(it.value)}</td>
              <td className="px-3 py-2 font-mono text-text-2">{OP_SYM[it.op] ?? it.op} {pct(it.threshold)}</td>
              <td className="px-3 py-2">
                <Verdict pass={it.pass} regressed={it.regressed}/>
              </td>
            </tr>))}
        </tbody>
      </table>
    </div>);
}
function Verdict({ pass, regressed }: {
    pass: boolean | null;
    regressed: boolean;
}) {
    const ds = useDesignSystem();
    const base = pass === true
        ? <span className="gate approved"><CheckCircle2 size={12} aria-hidden/>{"" + tr("达标") + ""}</span>
        : pass === false
            ? <span className="gate rejected"><XCircle size={12} aria-hidden/>{"" + tr("未达") + ""}</span>
            : <span className="gate pending"><AlertTriangle size={12} aria-hidden/>{"" + tr("待数据") + ""}</span>;
    return (<span className="inline-flex items-center gap-1.5">
      {base}
      {regressed && (<span className={`border border-[var(--theme-danger)] px-1 text-[12px] text-danger ${DANGER_SOFT_BG[ds]} ${"rounded"}`}>{"" + tr("回归") + ""}</span>)}
    </span>);
}
function CtypeRelease({ releasable, blocked, byCtype }: {
    releasable: string[];
    blocked: string[];
    byCtype: Record<string, GateResult>;
}) {
    const ds = useDesignSystem();
    if (Object.keys(byCtype).length === 0)
        return null;
    return (<div className="mt-5">
      <h2 className="mb-2 font-serif text-lg text-text">{"" + tr("分合同类型放量") + ""}</h2>
      <div className="flex flex-wrap gap-2">
        {releasable.map((ct) => (<span key={ct} className={`inline-flex items-center gap-1 rounded-full border border-[var(--theme-success)] px-2.5 py-1 text-xs text-success ${SUCCESS_SOFT_BG[ds]}`}>
            <CheckCircle2 size={12} aria-hidden/>{ct}{" " + tr("· 可放量") + "          "}</span>))}
        {blocked.map((ct) => (<span key={ct} className={`inline-flex items-center gap-1 rounded-full border border-[var(--theme-warning-line)] bg-[var(--theme-warning-bg)] px-2.5 py-1 text-xs ${WARN_TEXT[ds]}`} title={byCtype[ct]?.reason}>
            <Ban size={12} aria-hidden/>{ct}{" " + tr("· 暂不放量") + "          "}</span>))}
        {releasable.length === 0 && blocked.length === 0 && <span className="text-xs text-text-3">{"" + tr("（无分类型数据）") + ""}</span>}
      </div>
    </div>);
}
function StandardTable({ metrics }: {
    metrics: GateStandardMetric[];
}) {
    const ds = useDesignSystem();
    return (<div className={`overflow-hidden border border-border-strong ${PANEL_RADIUS[ds]}`}>
      <table className="w-full text-left text-[14.5px]">
        <thead className="bg-surface-2 text-text-3">
          <tr>
            <th className="px-3 py-2 font-medium">{"" + tr("指标") + ""}</th>
            <th className="px-3 py-2 font-medium">{"" + tr("性质") + ""}</th>
            <th className="px-3 py-2 font-medium">{"" + tr("适用") + ""}</th>
            <th className="px-3 py-2 font-medium">{"" + tr("门槛") + ""}</th>
            <th className="px-3 py-2 font-medium">{"" + tr("依据") + ""}</th>
          </tr>
        </thead>
        <tbody>
          {metrics.map((m) => (<tr key={m.key} className="border-t border-border-strong align-top">
              <td className="px-3 py-2 text-text">{m.name}</td>
              <td className="px-3 py-2">
                <Badge tone={m.kind === "hard" ? "danger" : "neutral"}>
                  {tr(KIND_LABEL[m.kind] ?? m.kind)}
                </Badge>
              </td>
              <td className="px-3 py-2 text-text-3">{m.scope}</td>
              <td className="px-3 py-2 font-mono text-text-2 tabular-nums">{OP_SYM[m.op] ?? m.op} {pct(m.threshold)}</td>
              <td className="px-3 py-2 text-[13px] leading-relaxed text-text-3">{m.rationale}</td>
            </tr>))}
        </tbody>
      </table>
    </div>);
}
function Tag({ tone, children }: {
    tone: "high" | "low" | "brass";
    children: ReactNode;
}) {
    const ds = useDesignSystem();
    const cls = tone === "high" ? `border-[var(--theme-danger)] ${DANGER_SOFT_BG[ds]} text-danger`
        : tone === "low" ? `border-[var(--theme-success)] ${SUCCESS_SOFT_BG[ds]} text-success`
            : `border-[var(--theme-warning-line)] bg-[var(--theme-warning-bg)] ${WARN_TEXT[ds]}`;
    return <span className={`rounded-full border px-2 py-0.5 text-[12px] font-medium ${cls}`}>{children}</span>;
}
