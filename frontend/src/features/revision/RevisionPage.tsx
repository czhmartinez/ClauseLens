import {tr, trf} from "@/locale/language";
import { useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { toast, ElapsedLive, BusyTimer, EmptyState } from "@/components/ui/feedback";
import { Link, useParams } from "react-router-dom";

import { findInText } from "@/features/review/components/anchor";
import {
  badgeColor, buildAnnots, collectAnnots, ordGlyph, type AnnotMatchLevel,
} from "@/features/review/components/annotate";
import { AnnotatedDoc } from "@/features/review/components/AnnotatedDoc";
import { normalize } from "@/features/review/ReviewPage";
import { StructuredDiff } from "@/features/revision/components/StructuredDiff";
import { StepTip } from "@/components/help/StepTip";
import { STEP_TIPS } from "@/content/help/stepTips";
import { api } from "@/lib/api";
import { useDesignSystem } from "@/lib/themes";
import type { InternalRule, LegalRisk, ReviewResult } from "@/lib/types";
import { useReviewStore } from "@/store/reviewStore";
import { useRevisionStore } from "@/store/revisionStore";

// 修改建议页：拆 ①问题↔原文对照（点条目跳原文，类似审查页）+ ②AI 生成建议稿（独立生成 + 历史暂存）。
// 产品决策 #5：两个二级 tab；#6：「建议新增/补充条款」放到 ②tab 右侧作说明栏。

type Tab = "diff" | "redline" | "ai";

function statusTone(s: string): string {
  if (s === "违反") return "border-danger-line bg-danger-bg text-danger";
  if (s === "需确认") return "border-warning-line bg-warning-bg text-warning";
  return "border-border-strong bg-surface-2 text-text-2";
}
function levelTone(l: string): string {
  if (l === "高") return "border-danger-line bg-danger-bg text-danger";
  if (l === "中") return "border-warning-line bg-warning-bg text-warning";
  return "border-success-line bg-success-bg text-success";
}

// 定位等级诚实标签（对照页条目卡用，语义同审查页 RuleCard.LevelChip）
function LocChip({ level }: { level: AnnotMatchLevel }) {
  if (level === "none") {
    return (
      <span className="rounded-[var(--theme-radius-sm)] border border-border-strong bg-surface-2 px-1.5 py-0.5 font-mono text-[10.5px] tracking-wider text-text-3"
        title={tr("AI 转述与原文差异过大，未能可靠定位——请按问题描述人工核对")}>{"" + tr("未定位 · 仅描述") + "      "}</span>
    );
  }
  return (
    <span className="rounded-[var(--theme-radius-sm)] border border-dashed border-[color:color-mix(in_srgb,var(--theme-warning)_60%,transparent)] bg-[color-mix(in_srgb,var(--theme-warning-bg)_50%,transparent)] px-1.5 py-0.5 font-mono text-[10.5px] tracking-wider text-warning"
      title={tr("AI 转述与原文有差异，按推断定位（右栏虚线高亮），请人工核对")}>{"" + tr("推断位置") + "    "}</span>
  );
}

function RedlineText({ text }: { text: string }) {
  // 兼容三种红线标注：【新增…】【修订：…】【删除：…】【新增条款】…【/新增条款】
  // 抓取所有【…】并加色；其余原样。
  const parts = text.split(/(【[^】]+】)/g);
  return (
    <>
      {parts.map((p, i) => {
        if (!p.startsWith("【")) return <span key={i}>{p}</span>;
        let cls = "rounded-[var(--theme-radius-sm)] bg-success-bg px-0.5 font-medium text-success";
        if (/^【删除/.test(p)) cls = "rounded-[var(--theme-radius-sm)] bg-danger-bg px-0.5 font-medium text-danger line-through";
        else if (/^【修订/.test(p)) cls = "rounded-[var(--theme-radius-sm)] bg-warning-bg px-0.5 font-medium text-warning";
        return <mark key={i} className={cls}>{p}</mark>;
      })}
    </>
  );
}

export function RevisionPage() {
  const { result, fullText, fullHtml, sensitivity, redline, generating, genErr, loadSource, generate } = useRevisionStore();
  const recent = useReviewStore((s) => s.result);
  const recentText = useReviewStore((s) => s.contractFullText);
  const recentHtml = useReviewStore((s) => s.contractFullHtml);
  const recentSens = useReviewStore((s) => s.sensitivity);
  const ds = useDesignSystem();

  const [tab, setTab] = useState<Tab>("diff");

  // 深链 /revision/:reviewId（反馈 3+9：修改建议撤出一级导航后，从历史页/审查页直达）：
  // 无内存态（刷新/冷启动）时按 reviewId 冷加载审查结果 + 合同原文，复用 ReviewPage 的 normalize。
  const { reviewId } = useParams();
  const [coldLoading, setColdLoading] = useState(false);
  const [coldErr, setColdErr] = useState<string | null>(null);
  const coldTried = useRef<string | null>(null);
  useEffect(() => {
    if (result || !reviewId || coldTried.current === reviewId) return;
    coldTried.current = reviewId;
    const rid = Number(reviewId);
    if (!Number.isFinite(rid) || rid <= 0) return;
    setColdLoading(true); setColdErr(null);
    (async () => {
      try {
        const d = await api.getReview(rid);
        const norm = normalize(d);
        const c = await api.getContract(d.contract_id);
        const text = c.full_text || "";
        loadSource(norm, text, d.sensitivity ?? "一般国内", c.original_html ?? "");
      } catch (e: any) {
        setColdErr(e?.status === 404 ? "该审查记录不存在（可能已被删除）。" : "载入审查结果失败，请检查后端是否在线。");
      } finally {
        setColdLoading(false);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reviewId, result]);

  // 空态：还没载入来源
  if (!result) {
    if (reviewId && coldLoading) {
      return (
        <section className="mx-auto max-w-2xl">
          <div className="mb-1 font-mono text-xs uppercase tracking-widest text-clay">{"" + tr("修改建议") + ""}</div>
          <h1 className="font-serif text-2xl text-text">{"" + tr("修改建议稿") + ""}</h1>
          <div className="mt-6 flex items-center gap-3 rounded-[var(--theme-radius-lg)] border border-border-strong bg-surface p-6 text-sm text-text-2">
            <span className="inline-block h-3 w-3 animate-pulse rounded-full bg-[var(--theme-primary)]" />{"" + tr("正在载入审查记录 #") + ""}{reviewId}{" " + tr("并重建上下文…") + "          "}</div>
        </section>
      );
    }
    if (reviewId && coldErr) {
      return (
        <section className="mx-auto max-w-2xl">
          <div className="mb-1 font-mono text-xs uppercase tracking-widest text-clay">{"" + tr("修改建议") + ""}</div>
          <h1 className="font-serif text-2xl text-text">{"" + tr("修改建议稿") + ""}</h1>
          <div className="mt-6 rounded-[var(--theme-radius-lg)] border border-border-strong bg-surface p-6 text-sm text-text-2">
            <div className="text-danger">{coldErr}</div>
            <Link to="/history" className="mt-3 inline-block text-sm font-medium text-clay hover:underline">{"" + tr("去历史记录另选 →") + ""}</Link>
          </div>
        </section>
      );
    }
    return (
      <section className="mx-auto max-w-2xl">
        <div className="mb-1 font-mono text-xs uppercase tracking-widest text-clay">{"" + tr("修改建议") + ""}</div>
        <h1 className="font-serif text-2xl text-text">{"" + tr("修改建议稿") + ""}</h1>
        <p className="mt-2 text-sm text-text-2">{"" + tr("基于一次双层审查，先看「问题↔原文对照」，再生成「AI 修订建议稿」。") + ""}</p>
        <div className="mt-6 rounded-[var(--theme-radius-lg)] border border-border-strong bg-surface p-6 text-sm text-text-2 shadow-[var(--theme-shadow-sm)]">
          {recent ? (
            <>
              <div>{"" + tr("检测到最近一次审查结果（记录 #") + ""}{recent.review_id}）。</div>
              <button onClick={() => loadSource(recent, recentText, recentSens, recentHtml)}
                className={ds === "apple"
                  ? "mt-3 rounded-md bg-text px-4 py-2.5 text-sm font-medium text-paper"
                  : "mt-3 rounded-full bg-[var(--theme-primary)] px-5 py-2.5 text-sm font-medium text-[var(--theme-text-on-primary)] transition-colors hover:bg-[var(--theme-primary-hover)]"}>{"" + tr("以最近审查结果生成修改建议 →") + "              "}</button>
            </>
          ) : (
            <EmptyState kind="first" title={tr("还没有可用的审查结果")}
              hint={tr("先在「合同接入」审一份合同，或从「历史记录」打开一条审查后点「生成修改建议稿」。")}
              action={<Link to="/intake"
                className={ds === "apple"
                  ? "rounded-md bg-text px-4 py-2.5 text-sm font-medium text-paper"
                  : "rounded-full bg-[var(--theme-primary)] px-5 py-2.5 text-sm font-medium text-[var(--theme-text-on-primary)] transition-colors hover:bg-[var(--theme-primary-hover)]"}>{"" + tr("去合同接入 →") + "              "}</Link>} />
          )}
        </div>
      </section>
    );
  }

  const internalIssues = result.internal.filter((r) => r.status === "违反" || r.status === "需确认");
  const legalIssues = result.legal.risks;
  const empty = internalIssues.length === 0 && legalIssues.length === 0;
  const canGenerate = fullText.trim().length > 0;

  return (
    <section className="mx-auto flex h-full min-w-0 max-w-[1440px] flex-col [overflow-wrap:anywhere]">
      {/* 标题栏 · 整页定高，下方两栏框内滚动 */}
      <div className="shrink-0">
        <div className="flex flex-wrap items-center gap-3 pb-3">
          <div>
            <div className="font-mono text-xs uppercase tracking-widest text-clay">{"" + tr("修改建议") + ""}</div>
            <h1 className="text-xl font-semibold text-text">{"" + tr("修改建议稿") + ""}</h1>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs text-text-3">
            {result.matched_category && <span>{"" + tr("规则集") + " "}{tr(result.matched_category)}</span>}
            <span>{"" + tr("审查 #") + ""}{result.review_id}</span>
            <span>{"" + tr("敏感度") + " "}{tr(sensitivity)}</span>
          </div>
          <div className="ml-auto flex items-center gap-2">
            <Link to={`/review/${result.review_id}`} className="text-xs text-text-3 hover:text-[var(--theme-text)]">{"" + tr("← 返回审查结论") + ""}</Link>
          </div>
        </div>

        {/* 二级 tab */}
        <div className="flex flex-wrap items-end gap-1 border-b border-border-strong">
          <TabBtn active={tab === "diff"} onClick={() => setTab("diff")}>{"" + tr("问题点 ↔ 原文 对照") + ""}</TabBtn>
          <TabBtn active={tab === "redline"} onClick={() => setTab("redline")}>{"" + tr("结构化红线（采纳/驳回）") + ""}</TabBtn>
          <TabBtn active={tab === "ai"} onClick={() => setTab("ai")}>{"" + tr("AI 生成建议稿") + ""}</TabBtn>
          {/* 到步提示（反馈 6b）：首访修改建议页自动展开一次「逐条定夺」。 */}
          <StepTip def={STEP_TIPS["revision-decide"]} active side="bottom" className="ml-1 self-center" />
        </div>
      </div>

      {/* 内容区 · 充满剩余高度并各自框内滚动 */}
      <div className="mt-3 min-h-0 flex-1">
        {tab === "diff" ? (
          <DiffTab result={result} fullText={fullText} fullHtml={fullHtml}
            internalIssues={internalIssues} legalIssues={legalIssues} empty={empty} />
        ) : tab === "redline" ? (
          <StructuredDiff result={result} fullText={fullText} />
        ) : (
          <AiTab result={result} fullText={fullText} canGenerate={canGenerate}
            generating={generating} genErr={genErr} redline={redline} onGenerate={() => void generate()} />
        )}
      </div>
    </section>
  );
}

function TabBtn({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button onClick={onClick}
      className={`-mb-px rounded-t-[var(--theme-radius-md)] border-b-2 px-2.5 py-2 text-sm transition-colors sm:px-4 ${
        active ? "border-clay font-medium text-text" : "border-transparent text-text-3 hover:text-[var(--theme-text-2)]"
      }`}>
      {children}
    </button>
  );
}

// =============== Tab 1：问题点↔原文对照（点条目跳原文，类似审查页） ===============

function DiffTab({ result, fullText, fullHtml, internalIssues, legalIssues, empty }: {
  result: ReviewResult;
  fullText: string;
  fullHtml: string;
  internalIssues: InternalRule[]; legalIssues: LegalRisk[]; empty: boolean;
}) {
  // 复用公共 annotate 算出 ordMap/levelMap，左条目卡序号与右栏一致（右栏直接复用 AnnotatedDoc）
  const { ordMap, levelMap } = useMemo(() => {
    const b = buildAnnots(fullText, collectAnnots(result));
    return { ordMap: b.ordMap, levelMap: b.levelMap };
  }, [result, fullText]);

  function jumpToOriginal(key: string) {
    const el = document.getElementById(`doc-${key}`);
    if (!el) return;
    el.scrollIntoView({ block: "center", behavior: "smooth" });
    el.classList.remove("flash-jump"); void (el as HTMLElement).offsetWidth; el.classList.add("flash-jump");
    window.setTimeout(() => el.classList.remove("flash-jump"), 1500);
  }
  function jumpToIssue(key: string) {
    const el = document.getElementById(key);
    if (!el) return;
    el.scrollIntoView({ block: "center", behavior: "smooth" });
    el.classList.remove("flash-jump"); void (el as HTMLElement).offsetWidth; el.classList.add("flash-jump");
    window.setTimeout(() => el.classList.remove("flash-jump"), 1500);
  }

  if (empty) {
    return (
      <div className="flex h-full items-center justify-center">
        <div className="rounded-[var(--theme-radius-lg)] border border-success-line bg-success-bg px-6 py-4 text-sm text-success">{"" + tr("本次审查未发现需修改的问题点（无内规违反 / 需确认，且未识别常法风险）。") + "        "}</div>
      </div>
    );
  }

  return (
    <div className="grid h-full grid-cols-[minmax(0,1fr)] gap-5 lg:grid-cols-12">
      {/* 左：问题点列表（点项跳原文） */}
      <div className="flex min-h-0 min-w-0 flex-col overflow-hidden lg:col-span-5">
        <div className="mb-2 shrink-0 text-sm font-medium text-text-2">{"" + tr("审查问题点（点条目 → 右栏原文高亮位置 · 共") + " "}{internalIssues.length + legalIssues.length}{" " + tr("条）") + "        "}</div>
        <div className="min-h-0 flex-1 space-y-2 overflow-auto pr-1">
          {internalIssues.length > 0 && (
            <>
              <div className="flex items-center gap-2 px-1 pb-1 text-xs uppercase tracking-widest text-text-3">
                <span className="font-medium text-text-2">{"" + tr("内规审查") + ""}</span>
                <span className="rounded-full bg-surface-2 px-2 py-0.5">{internalIssues.length}</span>
              </div>
              {internalIssues.map((r) => {
                const key = `rule-${r.rule_id}`;
                const ord = ordMap.get(key);
                const lvl = levelMap.get(key);
                const ordTone: "high" | "med" | "low" = r.status === "违反" ? "high" : "med";
                return (
                <div key={r.rule_id} id={key}
                  onClick={() => jumpToOriginal(key)}
                  className="cursor-pointer scroll-mt-4 rounded-[var(--theme-radius-md)] border border-border-strong bg-surface px-3.5 py-3 hover:border-[var(--theme-primary)]">
                  <div className="flex flex-wrap items-center gap-2">
                    {ord != null && (
                      <span className={`ord-badge ${badgeColor(ordTone)} shrink-0`} title={trf("#__0__ 点击跳到原文位置", [ord])}>{ordGlyph(ord)}</span>
                    )}
                    <span className={`rounded-[var(--theme-radius-sm)] border px-1.5 py-0.5 text-xs font-medium ${statusTone(r.status)}`}>{tr(r.status)}</span>
                    <span className="text-sm font-medium text-text">{tr(r.name)}</span>
                    <span className="text-xs text-text-3">{r.rule_id}</span>
                    {lvl != null && lvl !== "exact" && <LocChip level={lvl} />}
                  </div>
                  {(r.reason || r.evidence) && (
                    <div className="mt-1.5 text-sm text-text-2">{"" + tr("问题：") + ""}{r.reason ? tr(r.reason) : r.evidence}</div>
                  )}
                  {r.condition && (
                    <div className="mt-1.5 rounded-[var(--theme-radius-md)] border-l-2 border-[color:color-mix(in_srgb,var(--theme-primary)_60%,transparent)] bg-[color-mix(in_srgb,var(--theme-primary-soft)_40%,transparent)] px-2.5 py-1 text-[13px] text-warning">
                      <span className="font-medium">{"" + tr("内规依据 ·") + " "}{r.rule_id}</span>
                      <span className="ml-1 text-text-2">{tr(r.condition)}</span>
                    </div>
                  )}
                  {r.remediation && (
                    <div className="mt-1.5 rounded-[var(--theme-radius-md)] bg-success-bg px-2.5 py-1 text-[13px] text-success">{"" + tr("建议：") + ""}{tr(r.remediation)}</div>
                  )}
                </div>
                );
              })}
            </>
          )}
          {legalIssues.length > 0 && (
            <>
              <div className="flex items-center gap-2 px-1 pb-1 pt-2 text-xs uppercase tracking-widest text-text-3">
                <span className="font-medium text-text-2">{"" + tr("常规法律") + ""}</span>
                <span className="rounded-full bg-surface-2 px-2 py-0.5">{legalIssues.length}</span>
              </div>
              {legalIssues.map((r, i) => {
                const key = `legal-${i}`;
                const ord = ordMap.get(key);
                const lvl = levelMap.get(key);
                const ordTone: "high" | "med" | "low" = r.level === "高" ? "high" : r.level === "中" ? "med" : "low";
                return (
                <div key={i} id={key}
                  onClick={() => jumpToOriginal(key)}
                  className="cursor-pointer scroll-mt-4 rounded-[var(--theme-radius-md)] border border-border-strong bg-surface px-3.5 py-3 hover:border-[var(--theme-primary)]">
                  <div className="flex flex-wrap items-center gap-2">
                    {ord != null && (
                      <span className={`ord-badge ${badgeColor(ordTone)} shrink-0`} title={trf("#__0__ 点击跳到原文位置", [ord])}>{ordGlyph(ord)}</span>
                    )}
                    <span className={`rounded-[var(--theme-radius-sm)] border px-1.5 py-0.5 text-xs font-medium ${levelTone(r.level)}`}>{r.level}{"" + tr("风险") + ""}</span>
                    {r.clause_ref && <span className="text-xs text-text-3">{r.clause_ref}</span>}
                    {lvl != null && lvl !== "exact" && <LocChip level={lvl} />}
                  </div>
                  {r.issue && <div className="mt-1.5 text-sm text-text-2">{"" + tr("问题：") + ""}{r.issue}</div>}
                  {r.legal_basis && (
                    <div className="mt-1.5 rounded-[var(--theme-radius-md)] border-l-2 border-[color:color-mix(in_srgb,var(--theme-primary)_60%,transparent)] bg-[color-mix(in_srgb,var(--theme-primary-soft)_40%,transparent)] px-2.5 py-1 text-[13px] text-warning">
                      <span className="font-medium">{"" + tr("常法依据") + ""}</span>
                      <span className="ml-1 text-text-2">{r.legal_basis}</span>
                    </div>
                  )}
                  {r.suggestion && <div className="mt-1.5 text-sm text-text-2">{"" + tr("建议：") + ""}{r.suggestion}</div>}
                </div>
                );
              })}
            </>
          )}
        </div>
      </div>

      {/* 右：复用 AnnotatedDoc 渲染（与审查页右栏完全同算法/同视觉）；点高亮回跳左条目卡 */}
      <div className="flex min-h-0 min-w-0 flex-col overflow-hidden lg:col-span-7">
        <AnnotatedDoc result={result} fullText={fullText} fullHtml={fullHtml} onJump={jumpToIssue} />
      </div>
    </div>
  );
}

// =============== Tab 2：AI 生成建议稿 + 右侧"建议新增/补充条款"说明 ===============

function AiTab({ result, fullText, canGenerate, generating, genErr, redline, onGenerate }: {
  result: ReviewResult; fullText: string; canGenerate: boolean;
  generating: boolean; genErr: string | null; redline: ReturnType<typeof useRevisionStore.getState>["redline"];
  onGenerate: () => void;
}) {
  const [copied, setCopied] = useState(false);
  async function copyRedline() {
    if (!redline) return;
    try {
      await navigator.clipboard.writeText(redline.draft_text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch { setCopied(false); }
  }
  async function exportRedline() {
    if (!redline) return;
    try {
      await api.exportDraftDocx({ draft_text: redline.draft_text, title: "修订版合同", open_items: redline.open_items });
    } catch { toast.danger("导出失败，请检查后端是否在线。"); }
  }
  async function exportServerRedline() {
    if (!result) return;
    try { await api.downloadRedline(result.review_id); }
    catch { toast.danger("导出失败，请检查后端是否在线。"); }
  }

  // 产品决策 #6：「建议新增/补充条款」从原文下方移到这里——基于审查问题点里"原文无对应锚点"的条目汇总。
  // 用 findInText（同 DiffTab 锚点判定），避免换行/空白差异导致两栏"能否定位"判断不一致。
  const additions = useMemo(() => {
    const out: { key: string; tone: "high" | "med" | "low"; label: string; issue: string; suggestion: string }[] = [];
    for (const r of result.internal) {
      if (r.status !== "违反" && r.status !== "需确认") continue;
      const anchor = (r.evidence || "").trim();
      const hasInDoc = anchor.length >= 4 && findInText(fullText, anchor) !== null;
      if (hasInDoc) continue;
      out.push({
        key: `add-rule-${r.rule_id}`,
        tone: r.status === "违反" ? "high" : "med",
        label: `内规 · ${tr(r.name)}（${tr(r.status)}）`,
        issue: r.reason || r.evidence || "",
        suggestion: r.remediation || "",
      });
    }
    result.legal.risks.forEach((rk, i) => {
      const anchor = (rk.problematic_text || "").trim();
      const hasInDoc = anchor.length >= 4 && findInText(fullText, anchor) !== null;
      if (hasInDoc) return;
      out.push({
        key: `add-legal-${i}`,
        tone: rk.level === "高" ? "high" : rk.level === "中" ? "med" : "low",
        label: `常法 · ${rk.issue ?? rk.level + "风险"}`,
        issue: rk.issue || "",
        suggestion: rk.revised_text || rk.suggestion || "",
      });
    });
    return out;
  }, [result, fullText]);

  // 生成时执行的决策（采纳=必改、驳回=不修改、待定=交模型判断）
  const decisions = useRevisionStore((s) => s.decisions);
  const decisionStats = useMemo(() => {
    let a = 0, rj = 0, total = 0;
    for (const r of result.internal) {
      if (r.status !== "违反" && r.status !== "需确认") continue;
      total++;
      const d = decisions[`int-${r.rule_id}`];
      if (d === "accepted") a++; else if (d === "rejected") rj++;
    }
    result.legal.risks.forEach((_, i) => {
      total++;
      const d = decisions[`leg-${i}`];
      if (d === "accepted") a++; else if (d === "rejected") rj++;
    });
    return { accepted: a, rejected: rj, pending: total - a - rj, total };
  }, [result, decisions]);

  return (
    <div className="grid h-full grid-cols-[minmax(0,1fr)] gap-5 lg:grid-cols-12">
      {/* 左：AI 生成建议稿区 */}
      <div className="flex min-h-0 min-w-0 flex-col overflow-hidden lg:col-span-8">
        <div className="mb-2 flex shrink-0 flex-wrap items-center gap-2">
          <span className="text-sm font-medium text-text-2">{"" + tr("AI 生成 · 修订建议稿（基于原稿、保留原结构、按问题点逐处红线）") + ""}</span>
          <span className="text-xs text-text-3"
            title={trf("共 __0__ 条建议，生成时执行：采纳=必改、驳回=不修改、待定=交模型判断", [decisionStats.total])}>{"" + tr("决策：采纳") + " "}{decisionStats.accepted}{" " + tr("· 驳回") + " "}{decisionStats.rejected}{" " + tr("· 待定") + " "}{decisionStats.pending}
          </span>
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <Button onClick={onGenerate} disabled={generating || !canGenerate} variant="primary">
              {generating ? tr("生成中…") : redline ? tr("重新生成") : tr("生成修订建议稿")}
            </Button>
            <BusyTimer busy={generating} className="text-xs text-faint" />
            {redline && (
              <>
                <Button onClick={() => void exportRedline()} variant="secondary">{"" + tr("导出 Word") + "                "}</Button>
                <Button onClick={() => void copyRedline()} variant="secondary">
                  {copied ? tr("已复制") : tr("复制全文")}
                </Button>
                <Button onClick={() => void exportServerRedline()} variant="ghost"
                  title={tr("服务端按本次审查直接生成的批注版 Word")}>{"" + tr("服务端红线") + "                "}</Button>
              </>
            )}
          </div>
        </div>

        {!canGenerate && (
          <div className="mb-2 shrink-0 text-xs text-text-3">{"" + tr("合同全文未加载，请从审查结果页进入后再生成。") + ""}</div>
        )}

        {/* 建议稿主体 · 框内滚动 */}
        <div className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-[var(--theme-radius-lg)] border border-border-strong bg-paper shadow-[var(--theme-shadow-sm)]">
          {redline ? (
            <>
              <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border px-4 py-2.5">
                <span className="font-mono text-xs uppercase tracking-widest text-text-3">{"" + tr("完整修订稿") + ""}</span>
                {redline.needs_human_review && (
                  <span className="rounded-full border border-[color:color-mix(in_srgb,var(--theme-danger)_40%,transparent)] bg-[color-mix(in_srgb,var(--theme-danger)_10%,transparent)] px-2 py-0.5 text-xs font-medium text-danger">{"" + tr("需人工 / 外部律所复核") + ""}</span>
                )}
                {redline.playbook_status && (
                  <span className="text-xs text-warning">· {redline.playbook_status}</span>
                )}
              </div>
              <div className="min-h-0 flex-1 overflow-auto whitespace-pre-wrap px-5 py-4 text-[14.5px] leading-relaxed text-text">
                {redline.draft_text ? <RedlineText text={redline.draft_text} /> : (
                  <span className="text-text-3">{"" + tr("（模型未返回有效初稿，请重试或转人工）") + ""}</span>
                )}
              </div>
              {redline.disclaimers.length > 0 && (
                <div className="shrink-0 border-t border-border-strong bg-surface-2 px-4 py-2 text-[13px] leading-relaxed text-text-3">
                  {redline.disclaimers.map((d, i) => <div key={i}>· {d}</div>)}
                </div>
              )}
            </>
          ) : (
            <div className="flex h-full items-center justify-center px-6 text-center text-sm text-text-3">
              {generating ? (
                <div className="space-y-2">
                  <div className="mx-auto h-1.5 w-40 overflow-hidden rounded-full bg-surface-2">
                    <div className="h-full w-2/5 animate-pulse rounded-full bg-clay" />
                  </div>
                  <div>{"" + tr("正在把原稿 + 审查问题点交模型逐处改写，长合同较慢…") + ""}</div>
                  <ElapsedLive className="text-xs text-faint" />
                </div>
              ) : (
                <div>
                  {genErr ? <div className="mb-2 text-danger">{genErr}</div> : null}{"" + tr("点右上「生成修订建议稿」——基于原稿与本次审查的问题点，逐处红线、保留原结构。") + "                "}</div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* 右：说明栏「建议新增/补充条款」+ AI 落实清单 / 未落实清单 */}
      <div className="flex min-h-0 min-w-0 flex-col overflow-hidden lg:col-span-4">
        <div className="mb-2 shrink-0 text-sm font-medium text-text-2">{"" + tr("说明 · 建议新增 / 补充条款（") + ""}{additions.length}）
        </div>
        <div className="min-h-0 flex-1 space-y-3 overflow-auto pr-1">
          {additions.length === 0 ? (
            <div className="rounded-[var(--theme-radius-md)] border border-border-strong bg-surface px-3 py-2 text-xs text-text-3">{"" + tr("本次审查的所有问题点在原稿中均有对应位置，无需\"无对应原文\"的新增建议。") + "            "}</div>
          ) : (
            <div className="space-y-2">
              {additions.map((a) => {
                const t = a.tone === "high" ? "border-danger-line" : a.tone === "med" ? "border-warning-line" : "border-success-line";
                return (
                  <div key={a.key} className={`rounded-[var(--theme-radius-md)] border border-l-4 ${t} bg-surface px-3 py-2 text-[13px]`}>
                    <div className="font-medium text-text">＋ {tr(a.label)}</div>
                    {a.issue && <div className="mt-0.5 text-text-2">{"" + tr("问题：") + ""}{tr(a.issue)}</div>}
                    {a.suggestion && <div className="mt-0.5 text-success">{"" + tr("建议：") + ""}{tr(a.suggestion)}</div>}
                  </div>
                );
              })}
              <div className="rounded-[var(--theme-radius-md)] border border-border-strong bg-surface-2 px-3 py-2 text-[13px] leading-relaxed text-text-3">{"" + tr("这些问题点在原稿中未找到对应位置，AI 建议稿会以「新增条款」形式补到合理位置；请人工复核插入位置是否得当。") + "              "}</div>
            </div>
          )}

          {redline && (
            <>
              {redline.changes.length > 0 && (
                <div className="rounded-[var(--theme-radius-md)] border border-border-strong bg-surface px-3 py-2 text-xs leading-relaxed">
                  <div className="mb-1 font-medium text-text-2">{"" + tr("已落实的修订（") + ""}{redline.changes.length}）</div>
                  {redline.changes.map((c, i) => <div key={i} className="text-text-2">· {c}</div>)}
                </div>
              )}
              {redline.open_items.length > 0 && (
                <div className="rounded-[var(--theme-radius-md)] border border-warning-line bg-[color-mix(in_srgb,var(--theme-warning-bg)_50%,transparent)] px-3 py-2 text-xs leading-relaxed text-warning">
                  <div className="mb-1 font-medium text-text-2">{"" + tr("未落实 / 需人工核实（") + ""}{redline.open_items.length}）</div>
                  {redline.open_items.map((it, i) => <div key={i} className="text-text-2">· {it}</div>)}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
