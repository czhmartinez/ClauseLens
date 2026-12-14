import {tr, trf} from "@/locale/language";
import { useEffect, useMemo, useRef, useState } from "react";
import { Check, X } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { Hint } from "@/components/ui/Hint";
import { findInText } from "@/features/review/components/anchor";
import {
  applyDecisions, buildDiffItems, type DiffItem, type DiffStatus,
} from "@/lib/redlineDiff";
import type { ReviewResult } from "@/lib/types";
import { useAuthStore } from "@/store/authStore";
import { useRevisionStore } from "@/store/revisionStore";

/* P1.3 结构化红线 diff 视图：条款级 before/after 对照 + 行内增删 + 单条采纳/驳回。
   决策工作流（拍板跨 tab 保留、落库留痕，采纳=正向纠错）；右侧「快速预览」零成本合成
   （仅应用已定位的采纳条款，不调 LLM）——正式成稿出口是「AI 生成建议稿」tab（决策注入）。 */

const LEVEL_TONE: Record<string, string> = {
  "违反": "border-danger-line bg-danger-bg text-danger",
  "高": "border-danger-line bg-danger-bg text-danger",
  "需确认": "border-warning-line bg-warning-bg text-warning",
  "中": "border-warning-line bg-warning-bg text-warning",
  "低": "border-success-line bg-success-bg text-success",
};

// 决策留痕权限（对齐后端 /feedback/decision）：无权限角色本地决策仍生效，仅不落库。
const CAN_PERSIST = new Set(["管理员", "法务", "财务"]);

// 锚点定位器：仅 exact 级（含标点/空白容忍 + 大写金额归一）可用于替换——
// window/partial 覆盖区间含原文被省略内容，替换会删改原文，按锚点缺失跳过（不静默改错）。
function locateExact(full: string, needle: string): [number, number] | null {
  const m = findInText(full, needle);
  return m && m[2] === "exact" ? [m[0], m[1]] : null;
}

function Tokens({ item, side }: { item: DiffItem; side: "before" | "after" }) {
  // before 侧：same + del（删除线）；after 侧：same + ins（新增高亮）
  return (
    <div className="whitespace-pre-wrap text-[13.5px] leading-relaxed">
      {item.hunk.tokens.map((t, i) => {
        if (t.type === "same") return <span key={i} className="text-text-2">{t.text}</span>;
        if (t.type === "del") {
          return side === "before"
            ? <mark key={i} className="rounded-[var(--theme-radius-sm)] bg-danger-bg px-0.5 text-danger line-through">{t.text}</mark>
            : null;
        }
        return side === "after"
          ? <mark key={i} className="rounded-[var(--theme-radius-sm)] bg-success-bg px-0.5 font-medium text-success">{t.text}</mark>
          : null;
      })}
      {item.hunk.tokens.every((t) => t.type !== "same" && (side === "before" ? t.type !== "del" : t.type !== "ins")) && (
        <span className="text-text-3">（{side === "before" ? tr("无原文锚点") : tr("整条新增")}）</span>
      )}
    </div>
  );
}

function DiffCard({ item, status, onDecide }: {
  item: DiffItem; status: DiffStatus; onDecide: (s: DiffStatus) => void;
}) {
  const [open, setOpen] = useState(true);
  // 决策脉冲：采纳/驳回瞬间赤陶脉冲一次（微交互定心丸），reduced-motion 由全局 @media 压制
  const [pulse, setPulse] = useState(false);
  const prevStatus = useRef(status);
  useEffect(() => {
    const changed = prevStatus.current !== status;
    prevStatus.current = status;
    if (changed && status !== "pending") {
      setPulse(true);
      const t = window.setTimeout(() => setPulse(false), 950);
      return () => window.clearTimeout(t);
    }
  }, [status]);
  return (
    <div className={`rounded-[var(--theme-radius-md)] border bg-surface px-3.5 py-3 transition-[border-color,opacity] duration-200 ${pulse ? "flash-jump" : ""} ${
      status === "accepted" ? "border-success-line" : status === "rejected" ? "border-border opacity-60" : "border-border-strong"}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className={`rounded-[var(--theme-radius-sm)] border px-1.5 py-0.5 text-xs font-medium ${LEVEL_TONE[item.level] ?? "border-border-strong bg-surface-2 text-text-2"}`}>
          {item.level}
        </span>
        <span className="rounded-[var(--theme-radius-sm)] bg-surface-2 px-1.5 py-0.5 font-mono text-[11px] uppercase text-text-3">
          {item.source === "internal" ? tr("内规") : tr("常法")}
        </span>
        <button onClick={() => setOpen((o) => !o)} className="text-left text-sm font-medium text-text hover:text-[var(--theme-primary)]">
          {tr(item.title)}
        </button>
        {/* 决策状态移到卡片底部双大卡（反馈 7：左绿采纳 / 右红驳回，点一下即完成；点已选卡复位待定） */}
        {status !== "pending" && (
          <span className={`ml-auto text-xs font-medium ${status === "accepted" ? "text-success" : "text-danger"}`}>
            {status === "accepted" ? tr("已采纳") : tr("已驳回")}
          </span>
        )}
      </div>
      {item.basis && (
        <div className="mt-1.5 rounded-[var(--theme-radius-sm)] border-l-2 border-[color:color-mix(in_srgb,var(--theme-primary)_60%,transparent)] bg-[color-mix(in_srgb,var(--theme-primary-soft)_40%,transparent)] px-2.5 py-1 text-[12px] text-text-2">
          <span className="eyebrow text-clay">{item.source === "internal" ? tr("内规依据") : tr("常法依据")}</span> {item.basis}
        </div>
      )}
      {open && (
        <div className="mt-2.5 grid grid-cols-1 gap-2 md:grid-cols-2">
          <div className="rounded-[var(--theme-radius-md)] border border-[color:color-mix(in_srgb,var(--theme-danger-line)_50%,transparent)] bg-[color-mix(in_srgb,var(--theme-danger-bg)_30%,transparent)] px-2.5 py-2">
            <div className="eyebrow mb-1 text-danger">{"" + tr("原文 · 删除") + ""}</div>
            <Tokens item={item} side="before" />
          </div>
          <div className="rounded-[var(--theme-radius-md)] border border-[color:color-mix(in_srgb,var(--theme-success-line)_50%,transparent)] bg-[color-mix(in_srgb,var(--theme-success-bg)_30%,transparent)] px-2.5 py-2">
            <div className="eyebrow mb-1 text-success">{"" + tr("建议 · 新增") + ""}</div>
            <Tokens item={item} side="after" />
          </div>
        </div>
      )}
      {/* 决策双大卡（反馈 7）：左绿「采纳此建议」/ 右红「不采纳」，视线落在 diff 双栏之后；
          语义与落库链路不变（setDecision/persistDecision），点已激活卡复位待定（决策可撤销=留痕语义要求）。 */}
      <div className="mt-2.5 grid grid-cols-2 gap-2">
        <button onClick={() => onDecide(status === "accepted" ? "pending" : "accepted")}
          className={`flex min-h-11 items-center justify-center gap-1.5 rounded-[var(--theme-radius-md)] border px-3 py-2 text-sm font-medium transition-colors ${
            status === "accepted"
              ? "border-success-line bg-success-bg text-success"
              : status === "rejected"
                ? "border-border text-text-3 opacity-50 hover:opacity-80"
                : "border-border text-text-2 hover:border-success-line hover:bg-[var(--theme-success-bg)] hover:text-success"}`}>
          <Check className="h-4 w-4" strokeWidth={2.5} aria-hidden />
          <span>{status === "accepted" ? tr("已采纳 · 点击撤销") : tr("采纳此建议")}</span>
          {status !== "accepted" && <span className="hidden text-xs font-normal opacity-70 sm:inline">{"" + tr("按建议修改") + ""}</span>}
        </button>
        <button onClick={() => onDecide(status === "rejected" ? "pending" : "rejected")}
          className={`flex min-h-11 items-center justify-center gap-1.5 rounded-[var(--theme-radius-md)] border px-3 py-2 text-sm font-medium transition-colors ${
            status === "rejected"
              ? "border-danger-line bg-danger-bg text-danger"
              : status === "accepted"
                ? "border-border text-text-3 opacity-50 hover:opacity-80"
                : "border-border text-text-2 hover:border-danger-line hover:bg-[var(--theme-danger-bg)] hover:text-danger"}`}>
          <X className="h-4 w-4" strokeWidth={2.5} aria-hidden />
          <span>{status === "rejected" ? tr("已驳回 · 点击撤销") : tr("不采纳")}</span>
          {status !== "rejected" && <span className="hidden text-xs font-normal opacity-70 sm:inline">{"" + tr("维持原文不动") + ""}</span>}
        </button>
      </div>
    </div>
  );
}

export function StructuredDiff({ result, fullText }: { result: ReviewResult; fullText: string }) {
  const items = useMemo(() => buildDiffItems(result), [result]);
  const decisions = useRevisionStore((s) => s.decisions);
  const setDecision = useRevisionStore((s) => s.setDecision);
  const setAllDecisions = useRevisionStore((s) => s.setAllDecisions);
  const role = useAuthStore((s) => s.user?.role ?? "");
  const [showFinal, setShowFinal] = useState(false);
  const [copied, setCopied] = useState(false);

  const accepted = Object.values(decisions).filter((s) => s === "accepted").length;
  const rejected = Object.values(decisions).filter((s) => s === "rejected").length;
  const pending = items.length - accepted - rejected;
  const final = useMemo(
    () => (showFinal ? applyDecisions(fullText, items, decisions, locateExact) : null),
    [showFinal, fullText, items, decisions],
  );

  function decide(it: DiffItem, status: DiffStatus) {
    setDecision(it.id, {
      targetType: it.targetType, targetKey: it.targetKey,
      targetName: it.title, systemOutput: it.hunk.after || undefined,
    }, status);
  }
  function decideAll(status: DiffStatus) {
    setAllDecisions(items.map((it) => ({
      id: it.id, status,
      target: {
        targetType: it.targetType, targetKey: it.targetKey,
        targetName: it.title, systemOutput: it.hunk.after || undefined,
      },
    })));
  }
  async function copyFinal() {
    if (!final) return;
    try { await navigator.clipboard.writeText(final.text); setCopied(true); setTimeout(() => setCopied(false), 1500); }
    catch { setCopied(false); }
  }

  if (items.length === 0) {
    return (
      <div className="flex h-full items-center justify-center">
        <div className="rounded-[var(--theme-radius-lg)] border border-success-line bg-success-bg px-6 py-4 text-sm text-success">{"" + tr("本次审查未产出可结构化的修订建议（无内规违反/需确认 或 无常法风险建议）。") + "        "}</div>
      </div>
    );
  }

  return (
    <div className="grid h-full grid-cols-1 gap-5 lg:grid-cols-12">
      {/* 左：diff 条目卡（决策工作流） */}
      <div className="flex min-h-0 flex-col overflow-hidden lg:col-span-7">
        <div className="mb-2 flex shrink-0 flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1 text-sm font-medium text-text-2">{"" + tr("结构化修订建议（逐条采纳/驳回 · 共") + " "}{items.length}{" " + tr("条）") + "            "}<Hint text={tr("采纳/驳回会落库留痕并注入 AI 建议稿：采纳的必改、驳回的明确不改。锚点缺失的条款会跳过，不静默改错。")}
              termKey="标准立场" label={tr("采纳/驳回说明")} />
          </span>
          <span className="text-xs text-text-3">{"" + tr("待定") + " "}{pending}{" " + tr("· 采纳") + " "}{accepted}{" " + tr("· 驳回") + " "}{rejected}</span>
          {!CAN_PERSIST.has(role) && (
            <span className="text-xs text-text-3" title={tr("决策留痕落库需法务/财务/管理员权限")}>{"" + tr("决策仅用于本页生成，不落库留痕") + "            "}</span>
          )}
          <div className="ml-auto flex gap-1.5">
            <button onClick={() => decideAll("accepted")} className="rounded-[var(--theme-radius-sm)] border border-success-line px-2 py-0.5 text-xs text-success hover:bg-[var(--theme-success-bg)]">{"" + tr("全部采纳") + ""}</button>
            <button onClick={() => decideAll("pending")} className="rounded-[var(--theme-radius-sm)] border border-border px-2 py-0.5 text-xs text-text-2 hover:bg-[var(--theme-surface-2)]">{"" + tr("重置") + ""}</button>
          </div>
        </div>
        <div className="min-h-0 flex-1 space-y-2 overflow-auto pr-1">
          {items.map((it) => (
            <DiffCard key={it.id} item={it} status={decisions[it.id] ?? "pending"}
              onDecide={(s) => decide(it, s)} />
          ))}
        </div>
      </div>

      {/* 右：快速预览（零成本合成，仅应用已定位的采纳条款） */}
      <div className="flex min-h-0 flex-col overflow-hidden lg:col-span-5">
        <div className="mb-2 flex shrink-0 items-center gap-2">
          <span className="text-sm font-medium text-text-2">{"" + tr("快速预览（零成本 · 仅已定位条款）") + ""}</span>
          <div className="ml-auto flex gap-1.5">
            <Button onClick={() => setShowFinal((v) => !v)} disabled={accepted === 0 && !showFinal} variant="primary">
              {showFinal ? tr("隐藏") : trf("生成预览（采纳 __0__ 条）", [accepted])}
            </Button>
            {showFinal && final && (
              <Button onClick={() => void copyFinal()} variant="secondary">{copied ? tr("已复制") : tr("复制")}</Button>
            )}
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-auto rounded-[var(--theme-radius-lg)] border border-border-strong bg-paper px-4 py-3 shadow-[var(--theme-shadow-sm)]">
          {showFinal && final ? (
            <>
              <div className="mb-2 text-xs text-text-3">
                {(() => {
                  const parts = [`已应用 ${final.applied} 条`];
                  if (final.rejected > 0) parts.push(`${final.rejected} 条被驳回未应用`);
                  if (final.anchorMissing > 0) parts.push(`${final.anchorMissing} 条锚点未定位跳过`);
                  const undecided = items.length - final.applied - final.rejected - final.anchorMissing;
                  if (undecided > 0) parts.push(`${undecided} 条未决策未应用`);
                  return parts.join("；") + "。";
                })()}
              </div>
              <div className="whitespace-pre-wrap text-[13.5px] leading-relaxed text-text">{final.text}</div>
              <div className="mt-3 rounded-[var(--theme-radius-sm)] border border-border-strong bg-surface-2 px-3 py-2 text-xs text-text-3">{"" + tr("预览仅应用锚点已定位的采纳条款（不调模型）；正式成稿请到「AI 生成建议稿」tab 生成并导出，生成时会执行本页的采纳/驳回决策。") + "              "}</div>
            </>
          ) : (
            <div className="flex h-full items-center justify-center px-4 text-center text-sm text-text-3">
              {accepted === 0
                ? tr("在左侧对修订建议点「采纳」，再点「生成预览」合成快速预览稿。")
                : trf("已采纳 __0__ 条，点「生成预览」合成。", [accepted])}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
