import { tr } from "@/locale/language";
import { useState } from "react";
import type { ReviewResult } from "@/lib/types";
import { Hint } from "@/components/ui/Hint";
import { toast } from "@/components/ui/feedback";
import { api } from "@/lib/api";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
// 决策层一页纸合成结论（竞品「审查后」差距补齐）：
// 可签性 verdict = 纯代码从既有结果组装（内规违反/门禁/常法高风险），不调 LLM、不新增判定。
// 已知边界如实标注：常法未审时无法给出可签性 → 「待常法审查」并提示原因。
// 反馈1（业务与合规平衡）：措辞从「不可签署」软化为谈判参考——系统是助攻不是门卫，
// 合规结论摆出来供权衡，最终商业决策由业务作出（并提供留痕的「继续推进」出口）。
export function buildVerdict(r: ReviewResult): {
    verdict: "可签署" | "修改后签署" | "需重点处理" | "待常法审查" | "待复核";
    tone: "success" | "warning" | "danger" | "muted";
    points: string[];
} {
    const internalViolations = (r.internal ?? []).filter((x) => x.status === "违反").length;
    const highLegal = (r.legal?.risks ?? []).filter((x) => x.level === "高").length;
    const gate = r.gate;
    const points: string[] = [];
    if (internalViolations > 0)
        points.push(`内规违反 ${internalViolations} 条`);
    if (highLegal > 0)
        points.push(`常法高风险 ${highLegal} 条`);
    if (gate) {
        if (gate.status === "未通过")
            points.push(`门禁未通过（${gate.violations.length} 项违反）`);
        else if (gate.status === "待复核")
            points.push("模型服务暂不可用 · 待复核");
        else if (gate.status === "通过但需确认")
            points.push("门禁通过但需确认");
        else
            points.push("内规门禁通过");
    }
    // LLM 503 降级：门禁为「待复核」时明确告警，不误标为未通过
    if (gate?.status === "待复核" && internalViolations === 0 && highLegal === 0) {
        return { verdict: "待复核", tone: "warning", points };
    }
    // 常法未审：诚实降级，不给可签性结论
    if (r.legal?.legal_reviewed === false) {
        return { verdict: "待常法审查", tone: "muted", points };
    }
    const blocking = gate?.status === "未通过";
    const hasHigh = highLegal > 0;
    const hasViolation = internalViolations > 0 || (gate != null && gate.status !== "通过");
    if (blocking || hasHigh)
        return { verdict: "需重点处理", tone: "danger", points };
    if (hasViolation)
        return { verdict: "修改后签署", tone: "warning", points };
    return { verdict: "可签署", tone: "success", points };
}
// bg 用 color-mix 40% 复现原 bg-*-bg/40（桥接只覆写不透明度变体之外的精确类，
// 且 color-mix 在 ClauseLens 下与原值逐位相等）。
const TONE: Record<"success" | "warning" | "danger" | "muted", string> = {
    success: "border-[var(--theme-success-line)] bg-[color-mix(in_srgb,var(--theme-success-bg)_40%,transparent)] text-[var(--theme-success)]",
    warning: "border-[var(--theme-warning-line)] bg-[color-mix(in_srgb,var(--theme-warning-bg)_40%,transparent)] text-[var(--theme-warning)]",
    danger: "border-[var(--theme-danger-line)] bg-[color-mix(in_srgb,var(--theme-danger-bg)_40%,transparent)] text-[var(--theme-danger)]",
    muted: "border-border-strong bg-surface-2 text-text-3",
};
// 大横幅形状按设计系统分化：Gemini 24px 胶囊感 + 柔和弥散阴影；ChatGPT 12px 克制无装饰影。
const CHROME: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
export function VerdictBanner({ result, contractId, compact = false }: {
    result: ReviewResult;
    contractId?: number | null;
    /** 折叠态：只留结论标签与「继续推进」入口，依据明细与免责说明收起，给下方问题列表让出纵向空间。 */
    compact?: boolean;
}) {
    const ds = useDesignSystem();
    const v = buildVerdict(result);
    const [proceedOpen, setProceedOpen] = useState(false);
    const [reason, setReason] = useState("");
    const [proceeded, setProceeded] = useState(false);
    const [busy, setBusy] = useState(false);
    const label = v.verdict === "可签署" ? "签约参考 · 可签署"
        : v.verdict === "修改后签署" ? "签约参考 · 建议修改后签署"
            : v.verdict === "需重点处理" ? "签约参考 · 需重点处理"
                : v.verdict === "待复核" ? "模型服务暂不可用 · 待复核"
                    : "签约参考 · 待常法审查";
    async function proceed() {
        const r = reason.trim();
        if (!r || busy)
            return;
        if (contractId == null) {
            setProceeded(true);
            setProceedOpen(false);
            return;
        } // 冷加载无合同上下文：仅本地标记
        setBusy(true);
        try {
            await api.proceedWithRisk(contractId, { review_id: result.review_id, reason: r });
            setProceeded(true);
            setProceedOpen(false);
            toast.ok("已记录「继续推进」决策（审计留痕），风险已知悉");
        }
        catch {
            toast.danger("记录失败，请检查后端是否在线；本地已标记。");
            setProceeded(true);
            setProceedOpen(false);
        }
        finally {
            setBusy(false);
        }
    }
    // 「继续推进」出口仅在有实质风险时显示（可签署/待常法审查不需要）。
    const showProceed = (v.verdict === "需重点处理" || v.verdict === "修改后签署") && !proceeded;
    return (<div className={`mb-2 border border-l-4 px-3 py-1.5 text-xs ${CHROME[ds]} ${TONE[v.tone]}`}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-medium">{proceeded ? tr("已确认推进 · 风险已知悉") : tr(label)}</span>
        <Hint text={tr("以下为合规与谈判参考，供权衡；最终商业决策由业务作出。高危项给出争取/留证建议，细节在下方问题卡。")} termKey="门槛结论" side="bottom"/>
        {!compact && v.points.some((p) => p !== label) && (<span className="opacity-80">{tr("依据：")} {v.points.filter((p) => p !== label).map(tr).join(" · ")}</span>)}
        {!compact && v.verdict === "待常法审查" && (<span className="opacity-70">{"" + tr("常法层未执行，完成「常法审查」步骤后给出参考结论") + ""}</span>)}
        {showProceed && (<button onClick={() => setProceedOpen((o) => !o)} className="ml-auto shrink-0 rounded-md border border-current px-2.5 py-1 text-xs font-medium opacity-80 hover:opacity-100">{"" + tr("已知悉风险，继续推进 →") + "          "}</button>)}
      </div>
      {!compact && <div className="mt-0.5 text-xs opacity-70">{"" + tr("合规与谈判参考，供权衡——最终商业决策由业务作出。") + ""}</div>}

      {proceedOpen && (<div className="mt-2 border-t border-current/20 pt-2">
          <label className="block text-xs opacity-80">{"" + tr("请填写继续推进的商业理由（审计留痕，法务可追溯）：") + ""}</label>
          <div className="mt-1 flex gap-2">
            <input value={reason} onChange={(e) => setReason(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter")
            void proceed(); }} placeholder={tr("如：对方为战略客户且月底须签约锁定产能，违约金风险经商务谈判已知悉…")} className="min-w-0 flex-1 rounded-md border border-border bg-paper px-2 py-1 text-xs text-text focus:outline-none focus:ring-1 focus:ring-[var(--theme-primary)]"/>
            <button onClick={() => void proceed()} disabled={!reason.trim() || busy} className="shrink-0 rounded-md bg-[var(--theme-primary)] px-3 py-1 text-xs font-medium text-[var(--theme-text-on-primary)] disabled:opacity-50">
              {busy ? tr("记录中…") : tr("确认推进")}
            </button>
            <button onClick={() => setProceedOpen(false)} className="shrink-0 px-2 py-1 text-xs opacity-70 hover:opacity-100">{"" + tr("取消") + ""}</button>
          </div>
        </div>)}
    </div>);
}
