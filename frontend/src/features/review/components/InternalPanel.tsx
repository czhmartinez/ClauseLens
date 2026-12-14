import { tr } from "@/locale/language";
import { DeviationBanner } from "@/components/DeviationBanner";
import { CrossClauseHints } from "@/components/CrossClauseHints";
import { CtypeWarningBanner } from "@/components/CtypeWarningBanner";
import type { CrossClauseHint, DeviationReport, GateDict, InternalRule, TemplateSnapshot } from "@/lib/types";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import { GateBanner } from "./GateBanner";
import { RuleCard } from "./RuleCard";
import { ordGlyph, type AnnotMatchLevel } from "./annotate";
import { scrollToDoc } from "./jumpDoc";
const ORDER: Record<string, number> = { "违反": 0, "需确认": 1, "通过": 2, "不适用": 3 };
// 主行动按钮形状：Gemini/ChatGPT 胶囊（两体系按钮均 999px 纪律），ClauseLens 原值。
const CTA_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
export function InternalPanel({ gate, rules, category, onGoLegal, ordMap, levelMap, reviewId, deviation, templateSnapshot, contextApplied, ctypeWarning, crossClauseHints }: {
    gate: GateDict | null;
    rules: InternalRule[];
    category: string | null;
    onGoLegal: () => void;
    ordMap?: Map<string, number>; // key=rule-${rule_id} → 1-based ord（与 AnnotatedDoc 右栏一致）
    levelMap?: Map<string, AnnotMatchLevel>; // key → 定位等级（卡片诚实标签）
    reviewId?: number; // P2.4 纠错入口
    deviation?: DeviationReport | null; // 制式合同偏离报告（实时路径）
    templateSnapshot?: TemplateSnapshot | null; // 偏离快照（历史冷加载路径）
    // 签约背景软化快照（反馈 4，实时路径）：rule_id → 原判定级别；软化不落库，冷加载无此数据。
    contextApplied?: {
        rule_id: string | null;
        from: string;
    }[];
    ctypeWarning?: string | null; // 合同类型与我方买卖方向冲突 / 关联交易提示（只提示不改类型）
    crossClauseHints?: CrossClauseHint[]; // 跨条款对账提示（不计门槛）
}) {
    // 先按状态（违反 → 需确认 → …），同状态内按严重度：高 → 中 → 低。
    // 审核人先看「真正要紧的」，低危/形式类排在后面，避免被细枝末节淹没。
    const SEV_ORDER: Record<string, number> = { "高": 0, "中": 1, "低": 2 };
    const sorted = [...rules].sort((a, b) => {
        const byStatus = (ORDER[a.status] ?? 9) - (ORDER[b.status] ?? 9);
        if (byStatus !== 0)
            return byStatus;
        return (SEV_ORDER[a.severity] ?? 3) - (SEV_ORDER[b.severity] ?? 3);
    });
    const violations = rules.filter((r) => r.status === "违反").length;
    const confirms = rules.filter((r) => r.status === "需确认").length;
    const devData = deviation ?? templateSnapshot ?? null;
    const ds = useDesignSystem();
    const softenMap = new Map((contextApplied ?? []).map((a) => [a.rule_id, a.from]));
    return (<div>
      <GateBanner gate={gate} category={category}/>
      {ctypeWarning && <CtypeWarningBanner text={ctypeWarning} className="mb-2"/>}
      <CrossClauseHints hints={crossClauseHints} className="mb-2" onLocate={(_text, key) => scrollToDoc(key)} evidenceTag={(key) => { const o = ordMap?.get(key); return o ? ordGlyph(o) : undefined; }}/>
      {devData && <div className="mb-2"><DeviationBanner data={devData}/></div>}
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="text-xs text-text-2">{"" + tr("共") + " "}{rules.length}{" " + tr("条 ·") + " "}<span className="text-danger">{violations}{" " + tr("违反") + ""}</span> · <span className="text-warning">{confirms}{" " + tr("需确认") + ""}</span>
        </div>
        <button onClick={onGoLegal} className={`max-w-full text-left bg-clay px-3 py-1 text-xs font-medium text-[var(--theme-text-on-primary)] ${CTA_RADIUS[ds]}`}>{"" + tr("进入常规法律审核 ›") + ""}</button>
      </div>
      {sorted.map((r) => <RuleCard key={r.rule_id} rule={r} ord={ordMap?.get(`rule-${r.rule_id}`)} matchLevel={levelMap?.get(`rule-${r.rule_id}`)} reviewId={reviewId} softenedFrom={softenMap.get(r.rule_id) ?? null}/>)}
    </div>);
}
