import {tr, trf} from "@/locale/language";
import { useState } from "react";
import { Check, Minus, TriangleAlert, X, type LucideIcon } from "lucide-react";
import type { InternalRule } from "@/lib/types";
import { Hint } from "@/components/ui/Hint";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import { FeedbackButton } from "./FeedbackButton";
import { PositionSuggestButton } from "./PositionSuggestButton";
import { badgeColor, ordGlyph, type AnnotMatchLevel } from "./annotate";
import { statusStyle } from "./statusStyle";
import { scrollToDoc } from "./jumpDoc";
// 视觉编码：左 4px 边线 = 状态色；标题 ink + 状态图标；元数据降级为 mono 小字。
// 这是 IBM Carbon / BCG 风格——用字重 + 边线表达层级，不用彩色 chip 抢注意力。
// 图标用 lucide（禁 Unicode 符号当图标）；颜色类均为桥接覆写内的语义类。
const STATUS_ICON: Record<string, LucideIcon> = {
    "违反": X,
    "需确认": TriangleAlert,
    "通过": Check,
    "不适用": Minus,
};
const STATUS_COLOR: Record<string, string> = {
    "违反": "text-danger",
    "需确认": "text-warning",
    "通过": "text-success",
    "不适用": "text-text-3",
};
// 卡片右侧圆角分化：Gemini 16px（左栏状态条卡保留直左缘），ChatGPT 12px，ClauseLens 原值 6px。
const CARD_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-r-md",
};
// 定位等级诚实标签（数据真实纪律：推断就是推断，不装精确）。
// exact 不显示（默认即精确）；window/partial/segment → 推断位置；none → 未定位·仅描述。
export function LevelChip({ level }: {
    level: AnnotMatchLevel;
}) {
    if (level === "none") {
        return (<span className="shrink-0 rounded-sm border border-border-strong bg-surface-2 px-1.5 py-0.5 font-mono text-[10.5px] tracking-wider text-text-3" title={tr("AI 转述与原文差异过大，未能可靠定位——请按问题描述人工核对")}>{"" + tr("未定位 · 仅描述") + "      "}</span>);
    }
    const tip = level === "segment"
        ? "原文未逐字命中，按关键词推断到整段（右栏淡色虚线高亮）"
        : "AI 转述与原文有差异，按首尾/部分命中推断的范围（右栏虚线高亮），请人工核对";
    return (<span className="shrink-0 rounded-sm border border-dashed border-[color-mix(in_srgb,var(--theme-warning)_60%,transparent)] bg-[color-mix(in_srgb,var(--theme-warning-bg)_50%,transparent)] px-1.5 py-0.5 font-mono text-[10.5px] tracking-wider text-warning" title={tr(tip)}>{"" + tr("推断位置") + "    "}</span>);
}
export function RuleCard({ rule, ord, matchLevel, reviewId, softenedFrom }: {
    rule: InternalRule;
    ord?: number;
    matchLevel?: AnnotMatchLevel;
    reviewId?: number;
    softenedFrom?: string | null; // 签约背景软化（反馈 4）：原判定级别（如"高"），当前 severity 已是软化后
}) {
    const ds = useDesignSystem();
    const st = statusStyle(rule.status);
    const flagged = rule.status === "违反" || rule.status === "需确认";
    const [open, setOpen] = useState(flagged);
    const checks = rule.detail?.checks;
    const hasDetail = Boolean(checks?.length || rule.evidence || rule.remediation || rule.detail?.missing);
    // ord 决定徽标 tone（违反=高 / 需确认=中 / 通过=低）
    const ordTone: "high" | "med" | "low" = rule.status === "违反" ? "high" : rule.status === "需确认" ? "med" : "low";
    const StatusIcon = STATUS_ICON[rule.status];
    // 描边光圈原 outline-*/30·40 不透明度变体不在桥接覆写清单，换 color-mix（ClauseLens 逐位等值）。
    const rim = rule.status === "违反" ? "outline outline-1 outline-[color-mix(in_srgb,var(--theme-danger)_30%,transparent)] outline-offset-[-1px]"
        : rule.status === "需确认" ? "outline outline-1 outline-[color-mix(in_srgb,var(--theme-warning)_40%,transparent)] outline-offset-[-1px]"
            : rule.status === "通过" ? "outline outline-1 outline-[color-mix(in_srgb,var(--theme-success)_30%,transparent)] outline-offset-[-1px]"
                : "";
    return (<div id={`rule-${rule.rule_id}`} onClick={() => scrollToDoc(`rule-${rule.rule_id}`)} className={`group mb-2 scroll-mt-24 cursor-pointer border border-l-4 bg-surface px-4 py-3 hover:border-l-[5px] ${CARD_RADIUS[ds]} ${st.border} ${st.bar} ${rim}`}>
      <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
        {ord != null && (<span className={`ord-badge ${badgeColor(ordTone)} shrink-0`} title={trf("序号 #__0__ · 点击跳到原文位置", [ord])}>{ordGlyph(ord)}</span>)}
        {matchLevel != null && matchLevel !== "exact" && flagged && (<LevelChip level={matchLevel}/>)}
        {StatusIcon
            ? <StatusIcon className={`h-4 w-4 shrink-0 self-center ${STATUS_COLOR[rule.status] ?? "text-text-3"}`} strokeWidth={2.5} aria-label={tr(rule.status)}/>
            : <span className="shrink-0 font-mono text-base font-semibold leading-none text-text-3" aria-label={tr(rule.status)}>·</span>}
        <span className="min-w-0 text-sm font-medium text-text">{tr(rule.name)}</span>
        {hasDetail && (<button onClick={(e) => { e.stopPropagation(); setOpen(!open); }} className="ml-auto text-xs text-text-3 hover:text-[var(--theme-text)]">{open ? tr("收起") : tr("展开")}</button>)}
        {reviewId != null && (<FeedbackButton reviewId={reviewId} targetType="internal_rule" targetKey={rule.rule_id} targetName={tr(rule.name)} systemOutput={`${tr(rule.status)}${rule.reason ? `：${tr(rule.reason)}` : ""}`}/>)}
      </div>
      {/* 元数据合并一行 ink-3 mono 小字：状态 · rule_id · 严重度 · 判定方式 */}
      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-[11px] uppercase tracking-wider text-text-3">
        <span>{tr(rule.status)}</span>
        <span className="text-muted">·</span>
        <span>{rule.rule_id}</span>
        <span className="text-muted">·</span>
        <span>{tr(rule.severity)}</span>
        <span className="text-muted">·</span>
        <span className="inline-flex items-center gap-1 normal-case">{tr(rule.judge_method)}
          <Hint text={tr("确定性=纯代码勾稽必可信；混合=代码判定+模型解释；LLM=模型判断需人核。")} termKey="确定性规则" side="bottom" label={tr("判定方式说明")}/>
        </span>
        {softenedFrom && (<span className="inline-flex items-center gap-1 rounded-sm border border-[var(--theme-primary-soft)] bg-[color-mix(in_srgb,var(--theme-primary-soft)_30%,transparent)] px-1 py-0.5 text-[var(--theme-primary)] normal-case" title={tr("本条因签约背景被软化（仅本次审查展示，落库仍为系统原始判定）")}>{"" + tr("已考虑签约背景 · 原判定") + " "}{softenedFrom}{" " + tr("级") + "          "}</span>)}
      </div>

      {rule.reason && <div className="mt-2 text-[14.5px] leading-relaxed text-text-2 lede ink-opinion">{tr(rule.reason)}</div>}

      {/* 内规依据：左 2px 主色边线 + 缩进，不用背景色块（去吵） */}
      {rule.condition && (<div className="mt-2 border-l-2 border-[color-mix(in_srgb,var(--theme-primary)_55%,transparent)] pl-3 text-[13px] leading-relaxed text-text-2">
          <span className="font-mono text-[11px] uppercase tracking-wider text-clay">{"" + tr("内规依据 ·") + " "}{rule.rule_id}</span>
          <div className="mt-0.5">{tr(rule.condition)}</div>
        </div>)}

      {open && (<div className="mt-2 space-y-2">
          {rule.evidence && (<div className="border-l-2 border-border pl-3 font-mono text-xs leading-relaxed text-text-2">
              <span className="eyebrow text-text-3">{"" + tr("证据") + ""}</span>
              <div className="mt-0.5">{rule.evidence}</div>
            </div>)}
          {checks && checks.length > 0 && (<div className="overflow-hidden rounded-sm border border-border-strong">
              <div className="border-b border-border-strong bg-surface-2 px-2.5 py-1 eyebrow text-text-3">{"" + tr("勾稽明细 · 财务可逐项核对") + ""}</div>
              <table className="w-full text-[13.5px]">
                <thead>
                  <tr className="text-text-3">
                    <td className="px-2.5 py-1">{"" + tr("校验项") + ""}</td>
                    <td className="px-2.5 py-1 text-right">{"" + tr("左值") + ""}</td>
                    <td className="px-2.5 py-1 text-right">{"" + tr("右值") + ""}</td>
                    <td className="px-2.5 py-1 text-right">{"" + tr("差额") + ""}</td>
                    <td className="px-2.5 py-1 text-center">{"" + tr("结果") + ""}</td>
                  </tr>
                </thead>
                <tbody>
                  {checks.map((c, i) => (<tr key={i} className="border-t border-border-strong">
                      <td className="px-2.5 py-1 text-text">{c.项}</td>
                      <td className="px-2.5 py-1 text-right font-mono">{c.左值}</td>
                      <td className="px-2.5 py-1 text-right font-mono">{c.右值}</td>
                      <td className={`px-2.5 py-1 text-right font-mono ${c.通过 ? "" : "text-danger"}`}>{c.差额}</td>
                      <td className={`px-2.5 py-1 text-center ${c.通过 ? "text-success" : "text-danger"}`}>
                        <span className="inline-flex align-middle">
                          {c.通过
                        ? <Check className="h-3.5 w-3.5" strokeWidth={2.5} aria-label={tr("通过")}/>
                        : <X className="h-3.5 w-3.5" strokeWidth={2.5} aria-label={tr("不通过")}/>}
                        </span>
                      </td>
                    </tr>))}
                </tbody>
              </table>
            </div>)}
          {rule.remediation && (<div className="border-l-2 border-[color-mix(in_srgb,var(--theme-success)_60%,transparent)] pl-3 text-[13.5px] leading-relaxed text-success">
              <span className="eyebrow text-success">{"" + tr("整改") + ""}</span>
              <div className="mt-0.5">{tr(rule.remediation)}</div>
            </div>)}
          {/* 按公司立场生成建议稿（反馈 8 步骤3）：仅 LLM/混合判定且 playbook 已填立场时显示；
                立场未填不显示（不编造 红线3）；显式点击触发（不自动跑、不隐式烧 token）。 */}
          {rule.has_position && reviewId != null && (rule.judge_method === "LLM" || rule.judge_method === "混合") && (<PositionSuggestButton reviewId={reviewId} ruleId={rule.rule_id} onApplied={undefined}/>)}
        </div>)}
    </div>);
}
