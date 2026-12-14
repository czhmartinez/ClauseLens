import {tr, trf} from "@/locale/language";
import type { GateDict, GroundingMode, LawCitation, LegalResult, RefCase } from "@/lib/types";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/Button";
import { BusyTimer } from "@/components/ui/feedback";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import { FeedbackButton } from "./FeedbackButton";
import { badgeColor, ordGlyph, type AnnotMatchLevel } from "./annotate";
import { Disclaimer } from "./Disclaimer";
import { LevelChip } from "./RuleCard";
import { levelStyle } from "./statusStyle";
import { scrollToDoc } from "./jumpDoc";
// 左侧状态条色：桥接变量（ClauseLens 下与 risk-* 逐值相等；原 border-l-ink-3 是不存在的 token，已修）
const LEVEL_BORDER: Record<string, string> = {
    "高": "border-l-[var(--theme-danger)]",
    "中": "border-l-[var(--theme-warning)]",
    "低": "border-l-[var(--theme-success)]",
};
const LEVEL_COLOR: Record<string, string> = {
    "高": "text-danger",
    "中": "text-warning",
    "低": "text-success",
};
// 横幅/面板圆角分化：Gemini 16px 次级圆角，ChatGPT 12px，ClauseLens 原值 6px。
const BANNER_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
// 左侧状态条卡：右缘圆角分化（左缘保持直角贴状态条）。
const CARD_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-r-md",
};
// 风险分类六维度（2.2）：后端 category 字段的中文展示标签
const CATEGORY_LABEL: Record<string, string> = {
    liability: "效力",
    termination: "解除终止",
    payment: "支付价税",
    ip: "知产保密",
    governing_law: "适用法律管辖",
    other: "其他",
};
// 对抗复核裁决徽标（SPEC-19）：confirmed=对抗确认 / downgraded=对抗降级 / refuted=对抗驳回 /
// disputed=有争议·待法务裁决（高危被质疑，不降级不隐藏——召回保护）。裁决只标注，发现从不删除。
const ADV_CHIP: Record<string, {
    label: string;
    cls: string;
}> = {
    confirmed: { label: "对抗确认", cls: "border-success-line text-success" },
    downgraded: { label: "对抗降级", cls: "border-warning-line text-warning" },
    refuted: { label: "对抗驳回", cls: "border-border-strong text-text-3" },
    disputed: { label: "有争议 · 待法务裁决", cls: "border-danger-line text-danger" },
};
// 法务可信度横幅：让法务一眼看清本次依据真实性，避免被模型自由文本误导（红线3）。
// 底色用 color-mix 40% 复现原 bg-*-bg/40（桥接只覆写精确类，不透明度变体须走变量）。
function GroundingBanner({ mode, hasRisks }: {
    mode?: GroundingMode;
    hasRisks: boolean;
}) {
    const ds = useDesignSystem();
    if (!hasRisks)
        return null;
    if (mode === "library_hit") {
        return (<div className={`mb-3 flex items-start gap-2 border-l-2 border border-success-line bg-[color-mix(in_srgb,var(--theme-success-bg)_40%,transparent)] px-3 py-2 text-xs leading-relaxed text-success ${BANNER_RADIUS[ds]}`}>
        <span className="eyebrow shrink-0">{"" + tr("法条库命中") + ""}</span>
        <span>{"" + tr("本次依据来自本地权威法条库，每条 risk 引用都可溯源到具体 chunk_id。") + ""}</span>
      </div>);
    }
    if (mode === "web_search") {
        return (<div className={`mb-3 flex items-start gap-2 border-l-2 border border-[color-mix(in_srgb,var(--theme-primary)_40%,transparent)] bg-[color-mix(in_srgb,var(--theme-primary-soft)_40%,transparent)] px-3 py-2 text-xs leading-relaxed text-warning ${BANNER_RADIUS[ds]}`}>
        <span className="eyebrow shrink-0">{"" + tr("联网检索") + ""}</span>
        <span>{"" + tr("本次依据来自外部联网检索（非本地法条库），已附官方来源链接；最终结论须法务/外部律所核实。") + ""}</span>
      </div>);
    }
    if (mode === "blocked") {
        return (<div className={`mb-3 flex items-start gap-2 border-l-2 border border-danger-line bg-[color-mix(in_srgb,var(--theme-danger-bg)_40%,transparent)] px-3 py-2 text-xs leading-relaxed text-danger ${BANNER_RADIUS[ds]}`}>
        <span className="eyebrow shrink-0">{"" + tr("联网已禁") + ""}</span>
        <span>{"" + tr("当前合同敏感度禁用外部联网（红线 2）。本次为 AI 常识初判，未引用真实法条 → 须法务核实。") + ""}</span>
      </div>);
    }
    // ungrounded（默认）
    return (<div className={`mb-3 flex items-start gap-2 border-l-2 border border-warning-line bg-[color-mix(in_srgb,var(--theme-warning-bg)_40%,transparent)] px-3 py-2 text-xs leading-relaxed text-warning ${BANNER_RADIUS[ds]}`}>
      <span className="eyebrow shrink-0">{"" + tr("未引用法条") + ""}</span>
      <span>{"" + tr("法条库未命中、外部联网检索未启用——本次为 AI 基于常识的初步风险提示，") + ""}<b>{"" + tr("未引用真实法条") + ""}</b>{"" + tr("，可能存在幻觉。 建议管理员到「系统设置 → 智能体 → 联网查法条」开启外部联网检索，获得真实法律法规来源。") + "      "}</span>
    </div>);
}
// 单条 risk 的来源链接区——可点击跳到官方来源。
function CitationLinks({ citations }: {
    citations: LawCitation[];
}) {
    if (!citations || citations.length === 0)
        return null;
    return (<div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs leading-relaxed">
      <span className="eyebrow text-clay">{"" + tr("来源") + ""}</span>
      {citations.map((c, i) => (<a key={c.url + i} href={c.url} target="_blank" rel="noopener noreferrer" className="font-mono text-[12px] text-clay underline decoration-[color-mix(in_srgb,var(--theme-primary)_40%,transparent)] underline-offset-2 hover:decoration-[var(--theme-primary)]">
          [{i + 1}] {c.title?.trim() || hostname(c.url)} ↗
        </a>))}
    </div>);
}
function hostname(url: string): string {
    try {
        return new URL(url).hostname.replace(/^www\./, "");
    }
    catch {
        return url.slice(0, 40);
    }
}
// 参考判例区——附加信息，**非 grounding 依据**（法条才是）。让法务看到司法实践倾向。
function RefCasesSection({ cases }: {
    cases: RefCase[];
}) {
    const ds = useDesignSystem();
    if (!cases || cases.length === 0)
        return null;
    return (<div className={`mt-4 border border-border-strong bg-surface px-4 py-3 ${BANNER_RADIUS[ds]}`}>
      <div className="mb-2 flex items-center gap-2">
        <span className="eyebrow text-clay">{"" + tr("参考判例") + ""}</span>
        <span className="text-[11px] text-text-3">{"" + tr("仅供法务参考 · 非法律意见 · 须人工核实") + ""}</span>
      </div>
      <ul className="space-y-2.5">
        {cases.map((c, i) => (<li key={c.case_number + i} className="border-l-2 border-[color-mix(in_srgb,var(--theme-primary)_40%,transparent)] pl-3">
            <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
              {c.authoritative && (<span className="rounded-sm border border-[color-mix(in_srgb,var(--theme-primary)_50%,transparent)] bg-[color-mix(in_srgb,var(--theme-primary-soft)_40%,transparent)] px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-clay">{"" + tr("权威") + "                "}</span>)}
              <span className="font-mono text-[12.5px] font-medium text-text">{c.case_number || "—"}</span>
              {c.title && <span className="text-[12.5px] text-text-2">{tr(c.title)}</span>}
            </div>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-2 font-mono text-[11px] text-text-3">
              {c.court && <span>{c.court}</span>}
              {c.cause && <><span className="text-muted">·</span><span>{c.cause}</span></>}
              {c.doc_type && <><span className="text-muted">·</span><span>{c.doc_type}</span></>}
              {c.judgment_date && <><span className="text-muted">·</span><span>{c.judgment_date}</span></>}
            </div>
            {c.summary && (<div className="mt-1 text-xs leading-relaxed text-text-2">{c.summary}</div>)}
            {c.source_url && (<a href={c.source_url} target="_blank" rel="noopener noreferrer" className="mt-0.5 inline-block font-mono text-[11.5px] text-clay underline decoration-[color-mix(in_srgb,var(--theme-primary)_40%,transparent)] underline-offset-2 hover:decoration-[var(--theme-primary)]">
                {hostname(c.source_url)} ↗
              </a>)}
          </li>))}
      </ul>
    </div>);
}
function GateChip({ gate, onClick }: {
    gate: GateDict | null;
    onClick: () => void;
}) {
    const bad = gate ? gate.status !== "通过" : false;
    const label = gate
        ? gate.status === "待复核"
            ? "待复核"
            : bad
                ? (gate.violations.length ? trf("__0__ 项违反", [gate.violations.length]) : "未通过")
                : "通过"
        : "—";
    return (<button onClick={onClick} className={`rounded-sm border px-2.5 py-1 font-mono text-[11px] uppercase tracking-wider transition-colors ${bad ? "border-danger-line text-danger hover:bg-[color-mix(in_srgb,var(--theme-danger-bg)_40%,transparent)]"
            : "border-success-line text-success hover:bg-[color-mix(in_srgb,var(--theme-success-bg)_40%,transparent)]"}`}>{trf("内规：__0__ · 回看", [tr(label)])}</button>);
}
export function LegalPanel({ legal, gate, onGoInternal, ordMap, levelMap, reviewId, advEnabled, advRunning, onRunAdversarial }: {
    legal: LegalResult;
    gate: GateDict | null;
    onGoInternal: () => void;
    ordMap?: Map<string, number>; // key=legal-${i} → 1-based ord（与右栏徽标一致）
    levelMap?: Map<string, AnnotMatchLevel>; // key → 定位等级（卡片诚实标签）
    reviewId?: number; // P2.4 纠错入口
    advEnabled?: boolean; // SPEC-19：对抗复核开关（后端 meta 透出）
    advRunning?: boolean;
    onRunAdversarial?: () => void;
}) {
    const ds = useDesignSystem();
    // 冷加载诚实性：常法尚未审查（分步审查只做了内规）——显式提示，不得渲染成低风险（A3）。
    if (legal.legal_reviewed === false && legal.risks.length === 0 && !legal.foreign_law) {
        return (<div>
        <div className="mb-3"><GateChip gate={gate} onClick={onGoInternal}/></div>
        <div className={`border border-dashed border-[var(--theme-border-strong)] bg-surface px-4 py-4 ${BANNER_RADIUS[ds]}`}>
          <div className="text-sm text-text">{"" + tr("常法审查尚未进行") + ""}</div>
          <div className="mt-1 text-xs leading-relaxed text-text-3">{"" + tr("本次记录仅完成内规审查。需要常法风险结论时，请返回接入页对该合同执行「常法审查」步骤。") + "            "}<div className="mt-2"><Link to="/intake" className="text-clay underline">{"" + tr("前往合同接入 →") + ""}</Link></div>
          </div>
        </div>
        <Disclaimer />
      </div>);
    }
    if (legal.foreign_law) {
        return (<div>
        <div className="mb-3"><GateChip gate={gate} onClick={onGoInternal}/></div>
        <div className={`border-l-4 border border-warning-line bg-[color-mix(in_srgb,var(--theme-warning-bg)_40%,transparent)] px-4 py-4 text-warning ${BANNER_RADIUS[ds]}`}>
          <div className="eyebrow">{"" + tr("外法域 · 须外部律所") + ""}</div>
          <div className="mt-1 text-sm">{"" + tr("识别到外国法适用条款：常法层不出实质法律结论，仅形式提示，请转外部律所把关。") + ""}</div>
        </div>
        <Disclaimer />
      </div>);
    }
    const ov = levelStyle(legal.overall_risk);
    // 高风险未接地且红线2 未阻断 → 提示法务批准
    const highUngrounded = legal.risks.some((r) => r.level === "高" && !r.grounded);
    return (<div>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <GateChip gate={gate} onClick={onGoInternal}/>
        {highUngrounded && (<span className="idb cand"><span className="dot"/>{"" + tr("候选 · 待复核") + ""}</span>)}
        <span className={`rounded-sm border border-border-strong px-2.5 py-1 font-mono text-[11px] uppercase tracking-wider ${LEVEL_COLOR[legal.overall_risk] ?? "text-text-2"}`}>{trf("整体风险：__0__", [tr(legal.overall_risk)])}
        </span>
        {advEnabled && legal.risks.length > 0 && onRunAdversarial && (<Button variant="secondary" size="sm" disabled={advRunning} onClick={onRunAdversarial} title={tr("多智能体对抗复核：挑战者逐条质疑 + 漏报猎人补漏 + 代码仲裁。裁决只标注不删除；高危被质疑转「有争议·待法务裁决」。")}>
            {advRunning ? <>{"" + tr("对抗复核中") + " "}<BusyTimer busy={advRunning} prefix="" className="tabular-nums"/></> : tr("对抗复核")}
          </Button>)}
        <span aria-hidden className={`inline-block h-1.5 w-1.5 rounded-full ${ov.dot}`}/>
      </div>

      {/* 产品决策 2026-06-27：法务可信度横幅——避免幻觉，明确法条依据来源 */}
      <GroundingBanner mode={legal.grounding_mode} hasRisks={legal.risks.length > 0}/>

      {legal.notes.length > 0 && (<div className="note warn">
          {legal.notes.map((n, i) => <div key={i}>{n}</div>)}
        </div>)}

      {legal.risks.length === 0 && (<div className={`border border-border-strong bg-surface px-4 py-3 text-sm text-text-2 ${BANNER_RADIUS[ds]}`}>
          {legal.abstained
                ? tr("常法未形成有效结论，请人工复核或重新审查。")
                : tr("本次常法审查未列出风险项，请结合审查依据核对。")}
        </div>)}

      {legal.risks.map((r, i) => {
            const ord = ordMap?.get(`legal-${i}`);
            const lvl = levelMap?.get(`legal-${i}`);
            const ordTone: "high" | "med" | "low" = r.level === "高" ? "high" : r.level === "中" ? "med" : "low";
            const advChip = r.adv_verdict ? ADV_CHIP[r.adv_verdict] : undefined;
            return (<div key={i} id={`legal-${i}`} onClick={() => scrollToDoc(`legal-${i}`)} className={`mb-2 scroll-mt-24 cursor-pointer border border-border border-l-4 bg-surface px-4 py-3 hover:border-l-[5px] ${CARD_RADIUS[ds]} ${LEVEL_BORDER[r.level] ?? "border-l-[var(--theme-border-strong)]"} ${r.adv_verdict === "refuted" ? "opacity-55" : ""}`}>
          <div className="flex flex-wrap items-baseline gap-2.5">
            {ord != null && (<span className={`ord-badge ${badgeColor(ordTone)} shrink-0`} title={trf("序号 #__0__ · 点击跳到原文位置", [ord])}>{ordGlyph(ord)}</span>)}
            {lvl != null && lvl !== "exact" && (<LevelChip level={lvl}/>)}
            {/* 风险等级色点：CSS 圆点继承 LEVEL_COLOR（原 ● 字符，禁 Unicode 符号当图标） */}
            <span aria-hidden className={`h-2 w-2 shrink-0 self-center rounded-full bg-current ${LEVEL_COLOR[r.level] ?? "text-text-3"}`}/>
            <span className="text-sm font-medium text-text">{r.clause_ref ?? trf("常法风险 #__0__", [i + 1])}</span>
            {r.adv_origin === "hunter" && (<span className="rounded-sm border border-[color-mix(in_srgb,var(--theme-primary)_50%,transparent)] bg-[color-mix(in_srgb,var(--theme-primary-soft)_40%,transparent)] px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-clay" title={tr("漏报猎人在对抗复核中补漏发现，法条依据由检索派生，须法务复核")}>{"" + tr("补漏发现") + ""}</span>)}
            {advChip && (<span className={`rounded-sm border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider ${advChip.cls}`} title={r.adv_reason ?? undefined}>{tr(advChip.label)}</span>)}
            {r.needs_human_review && (<span className="ml-auto font-mono text-[11px] uppercase tracking-wider text-warning">{"" + tr("需人工复核") + ""}</span>)}
            {reviewId != null && (<FeedbackButton reviewId={reviewId} targetType="legal_risk" targetKey={`legal-${i}`} targetName={r.issue ?? r.clause_ref ?? `${r.level}风险`} systemOutput={r.issue ?? null}/>)}
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-x-2 font-mono text-[11px] uppercase tracking-wider text-text-3">
            <span>{trf("__0__风险", [tr(r.level)])}</span>
            {r.category && r.category !== "other" && (<>
                <span className="text-muted">·</span>
                <span className="rounded-sm border border-border-strong px-1.5 py-0.5 text-[10px] normal-case tracking-normal text-text-2">
                  {tr(CATEGORY_LABEL[r.category] ?? r.category)}
                </span>
              </>)}
            {!r.grounded && (<>
                <span className="text-muted">·</span>
                <span className="text-warning">{"" + tr("未引用法条") + ""}</span>
              </>)}
          </div>

          {r.issue && <div className="mt-2 text-[14.5px] leading-relaxed text-text-2">{r.issue}</div>}

          {/* 对抗意见：非「确认」裁决或猎人补漏时展示理由（对抗确认理由多为"成立"，不刷屏） */}
          {r.adv_reason && ((r.adv_verdict && r.adv_verdict !== "confirmed") || r.adv_origin === "hunter") && (<div className="mt-2 border-l-2 border-[color-mix(in_srgb,var(--theme-warning)_55%,transparent)] pl-3 text-xs leading-relaxed text-text-2">
              <span className="eyebrow text-warning">{"" + tr("对抗意见") + ""}</span>
              <div className="mt-0.5">{r.adv_reason}</div>
            </div>)}

          {/* 常法依据：左 2px 主色边线 + 缩进；含 web_citations 时下方接可点击来源链接 */}
          {r.legal_basis && (<div className="mt-2 border-l-2 border-[color-mix(in_srgb,var(--theme-primary)_55%,transparent)] pl-3 text-[13px] leading-relaxed text-text-2">
              <span className="eyebrow text-clay">{"" + tr("常法依据") + ""}</span>
              {r.basis_origin === "derived" && (<span className="ml-1.5 rounded bg-warning-bg px-1 text-[12px] text-warning" title={tr("模型未给出依据，系统按风险议题检索法条库匹配，须法务复核是否对应")}>{"" + tr("系统匹配") + ""}</span>)}
              <div className="mt-0.5">{r.legal_basis}</div>
              <CitationLinks citations={r.web_citations ?? []}/>
            </div>)}
          {/* 若有 web_citations 但没 legal_basis（罕见 edge），单独展示 */}
          {!r.legal_basis && (r.web_citations?.length ?? 0) > 0 && (<div className="mt-2 border-l-2 border-[color-mix(in_srgb,var(--theme-primary)_55%,transparent)] pl-3 text-[13px] leading-relaxed text-text-2">
              <CitationLinks citations={r.web_citations ?? []}/>
            </div>)}

          {!r.grounded && (r.legal_basis || r.suggestion) && (<div className="mt-2">
              <span className="idb cand"><span className="dot"/>{"" + tr("候选 · 待复核") + ""}</span>
            </div>)}

          {r.problematic_text && (<div className="mt-2 border-l-2 border-border pl-3 font-mono text-xs leading-relaxed text-text-2">
              <span className="eyebrow text-text-3">{"" + tr("原文") + ""}</span>
              <div className="mt-0.5">{r.problematic_text}</div>
            </div>)}

          {r.suggestion && (<div className="mt-2 border-l-2 border-[color-mix(in_srgb,var(--theme-success)_60%,transparent)] pl-3 text-[13.5px] leading-relaxed text-success">
              <span className="eyebrow text-success">{"" + tr("建议") + ""}</span>
              <div className="mt-0.5">{r.suggestion}</div>
            </div>)}
        </div>);
        })}
      <RefCasesSection cases={legal.ref_cases ?? []}/>
      <Disclaimer />
    </div>);
}
