import { tr, trf } from "@/locale/language";
import type { GateDict } from "@/lib/types";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
// 大横幅形状分化：Gemini 24px + 柔影；ChatGPT 12px 无装饰影；ClauseLens 保持原值。
const CHROME: Record<DesignSystem, string> = {
    apple: "rounded-lg",
};
// 「命中规则集」chip：ClauseLens 保持原赤陶 tint + 深琥珀字（逐类原值）；
// Gemini 换 primary tonal chip（Material You 调性），ChatGPT 换中性灰 chip（黑白灰纪律）。
// （原 border-clay-tint / text-warning-700 不在桥接覆写清单，直接留用会在新主题漏 ClauseLens 色。）
const CATEGORY_CHIP: Record<DesignSystem, string> = {
    apple: "border-clay-tint bg-clay-tint text-warning-700",
};
export function GateBanner({ gate, category }: {
    gate: GateDict | null;
    category: string | null;
}) {
    const ds = useDesignSystem();
    if (!gate) {
        return (<div className={`mb-2.5 border border-border-strong bg-surface px-3.5 py-2.5 text-sm text-text-2 ${CHROME[ds]}`}>{"" + tr("未匹配到对应内规规则集，已跳过内规层，可直接进入常法审核。") + "      "}</div>);
    }
    const pass = gate.status === "通过";
    const pendingReview = gate.status === "待复核";
    const confirm = gate.status === "通过但需确认" || pendingReview;
    const cls = pass ? "border-success-line bg-success-bg" : confirm ? "border-warning-line bg-warning-bg" : "border-danger-line bg-danger-bg";
    const color = pass ? "text-success" : confirm ? "text-warning" : "text-danger";
    const verdict = pass
        ? "内规审核通过"
        : pendingReview
            ? trf("模型服务暂不可用 · 待复核（__0__ 项待确认__1__）", [gate.confirms.length, gate.violations.length ? trf("，__0__ 项违反", [gate.violations.length]) : ""])
            : confirm
                ? trf("内规基本通过，有 __0__ 项需人工确认", [gate.confirms.length])
                : gate.violations.length
                    ? trf("未通过内规：__0__ 项违反__1__", [gate.violations.length, gate.confirms.length ? trf("，__0__ 项需确认", [gate.confirms.length]) : ""])
                    : "未通过内规（见下方违反条目）";
    const hint = pass ? "已具备推进到常法审核的条件"
        : pendingReview ? "确定性规则已执行，LLM 规则因模型服务不可用已转人工确认。"
            : "建议先整改内规问题；也可直接查看常法审核。门槛策略：强提示（可配置）。";
    return (<div className={`mb-2.5 flex items-start gap-3 border px-3.5 py-2.5 ${CHROME[ds]} ${cls}`}>
      <div className="min-w-0 flex-1">
        <div className={`font-serif text-[19px] font-medium ${color}`}>{tr(verdict)}</div>
        <div className={`mt-0.5 text-xs ${color} opacity-80`}>{tr(hint)}</div>
      </div>
      {category && (<span className={`shrink-0 rounded-full border px-2 py-1 font-mono text-[12px] ${CATEGORY_CHIP[ds]}`}>{"" + tr("命中：") + ""}{tr(category)}</span>)}
    </div>);
}
