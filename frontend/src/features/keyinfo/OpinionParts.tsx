import type { ReactNode } from "react";
import { AlertTriangle, CircleX } from "lucide-react";

import { businessReason, type OpinionResult } from "@/features/opinion-templates/api";

/* 财务意见卡的展示零件：正文（填入值加粗、待确认项标色）、复核事项、规则与子类核对行。
   层级：卡标题 16.5px 加粗 → 区块标题 13px 加粗 → 正文 16.5px / 理由 15px → 原文引用与元信息 12–13px。 */

type Tone = "success" | "warning" | "danger" | "neutral";

const CHIP: Record<Tone, string> = {
  success: "bg-[var(--theme-success-bg)] text-[var(--theme-success)]",
  warning: "bg-[var(--theme-warning-bg)] text-[var(--theme-warning)]",
  danger: "bg-[var(--theme-danger-bg)] text-[var(--theme-danger)]",
  neutral: "bg-[var(--theme-surface-2)] text-[var(--theme-text-3)]",
};

const CHECK_TONE: Record<string, Tone> = { 通过: "success", 违反: "danger", 需确认: "warning", 不适用: "neutral" };
const CHECK_ORDER = ["违反", "需确认", "通过", "不适用"];
export const MATCH_STATUS: Record<string, { text: string; tone: Tone }> = {
  matched: { text: "符合", tone: "success" },
  conflicting: { text: "冲突", tone: "danger" },
  missing: { text: "缺少约定", tone: "warning" },
  not_matched: { text: "不符合", tone: "neutral" },
};

export function StatusChip({ text, tone }: { text: string; tone: Tone }) {
  return <span className={`inline-flex h-6 min-w-[3.5rem] shrink-0 items-center justify-center rounded px-2 text-cap font-semibold ${CHIP[tone]}`}>{text}</span>;
}

export function SectionTitle({ children, extra }: { children: ReactNode; extra?: ReactNode }) {
  return <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
    <h3 className="text-xs font-semibold text-text">{children}</h3>
    {extra && <span className="text-cap text-text-3">{extra}</span>}
  </div>;
}

/** 可折叠区块：标题行与 SectionTitle 同级，展开内容缩进对齐。 */
export function Fold({ title, extra, defaultOpen = false, children }: {
  title: ReactNode; extra?: ReactNode; defaultOpen?: boolean; children: ReactNode;
}) {
  return <details open={defaultOpen} className="group">
    <summary className="flex cursor-pointer list-none items-baseline gap-2 select-none [&::-webkit-details-marker]:hidden">
      <span aria-hidden className="inline-block w-3 text-cap text-text-3 transition-transform group-open:rotate-90">▶</span>
      <span className="text-xs font-semibold text-text">{title}</span>
      {extra && <span className="text-cap text-text-3">{extra}</span>}
    </summary>
    <div className="mt-2 pl-5">{children}</div>
  </details>;
}

export function Quote({ children }: { children: ReactNode }) {
  return <blockquote className="mt-1.5 whitespace-pre-wrap border-l-2 border-[var(--theme-border-strong)] pl-3 text-xs leading-5 text-text-3">{children}</blockquote>;
}

/** 状态 + 名称 + 理由 + 原文引用的一行（财务规则、业务子类共用）。 */
export function VerdictRow({ chip, name, reason, evidence }: {
  chip: ReactNode; name: ReactNode; reason?: string | null; evidence?: string[];
}) {
  return <li className="flex gap-3 py-3 first:pt-1 last:pb-0">
    {chip}
    <div className="min-w-0 flex-1">
      <p className="text-sm font-semibold leading-6 text-text">{name}</p>
      {reason && <p className="text-sm leading-6 text-text-2">{businessReason(reason)}</p>}
      {evidence?.filter(Boolean).map((q, i) => <Quote key={i}>{q}</Quote>)}
    </div>
  </li>;
}

type Check = OpinionResult["checks"][number];

export function sortedChecks(checks: Check[]): Check[] {
  const rank = (s: string) => { const i = CHECK_ORDER.indexOf(s); return i < 0 ? CHECK_ORDER.length : i; };
  return [...checks].sort((a, b) => rank(a.status) - rank(b.status));
}

export function checkSummary(checks: Check[]): string {
  const counts = CHECK_ORDER.map((s) => [s, checks.filter((c) => c.status === s).length] as const).filter(([, n]) => n);
  return counts.map(([s, n]) => `${s} ${n}`).join(" · ");
}

export function CheckList({ checks }: { checks: Check[] }) {
  return <ul className="divide-y divide-[var(--theme-border)]">
    {sortedChecks(checks).map((c) => <VerdictRow key={c.rule_id} name={c.name} reason={c.reason}
      evidence={c.evidence ? [c.evidence] : []}
      chip={<StatusChip text={c.status} tone={CHECK_TONE[c.status] ?? "neutral"} />} />)}
  </ul>;
}

/** 后端把未通过的规则也写进 missing（「规则名：违反，请展开…」）；规则区已逐条展示，复核清单里不再重复。 */
export function reviewIssues(opinion: OpinionResult): string[] {
  return opinion.missing.filter((m) => !opinion.checks.some((c) => m.startsWith(`${c.name}：`)));
}

function IssueLine({ text }: { text: string }) {
  const reason = businessReason(text);
  const m = reason.match(/^([^：]{1,14})：([\s\S]+)$/);
  return <li className="text-sm leading-6 text-text-2">
    {m ? <><span className="font-semibold text-text">{m[1]}</span>：{m[2]}</> : reason}
  </li>;
}

/** 需复核事项：有正文时是「请核对这些」，没正文时说明为什么没生成。 */
export function IssueCallout({ title, issues, tone }: { title: string; issues: string[]; tone: "warning" | "danger" }) {
  const Icon = tone === "danger" ? CircleX : AlertTriangle;
  return <div role="note" className={`rounded-md border px-4 py-3 ${tone === "danger"
    ? "border-[var(--theme-danger-line)] bg-[color-mix(in_srgb,var(--theme-danger-bg)_55%,transparent)]"
    : "border-[var(--theme-warning-line)] bg-[color-mix(in_srgb,var(--theme-warning-bg)_55%,transparent)]"}`}>
    <p className="flex items-center gap-2 text-sm font-semibold text-text">
      <Icon size={16} aria-hidden className={tone === "danger" ? "text-[var(--theme-danger)]" : "text-[var(--theme-warning)]"} />{title}
    </p>
    {issues.length > 0 && <ul className={`mt-2 space-y-1.5 pl-6 ${issues.length > 1 ? "list-decimal marker:text-text-3" : ""}`}>
      {issues.map((m) => <IssueLine key={m} text={m} />)}
    </ul>}
  </div>;
}

type Segment = { text: string; kind: "plain" | "value" | "pending" };
const SLOT = /\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}/g;
const PENDING = /(【待确认：[^】]+】)/;

/** 按已发布模板正文还原「固定句 + 填入值」的分段；与后端渲染结果逐字一致才采用，否则只标出待确认占位。 */
function segments(opinion: OpinionResult): Segment[][] {
  const plain = opinion.text.split("\n").map((line) => line.split(PENDING).filter(Boolean)
    .map((text): Segment => ({ text, kind: PENDING.test(text) ? "pending" : "plain" })));
  const body = opinion.template?.body;
  if (!body || !opinion.values) return plain;
  const byKey = new Map(opinion.values.map((v) => [v.key, v]));
  const lines = body.split("\n").map((line) => {
    const out: Segment[] = [];
    let last = 0;
    for (const m of line.matchAll(SLOT)) {
      if (m.index > last) out.push({ text: line.slice(last, m.index), kind: "plain" });
      const v = byKey.get(m[1]);
      out.push(v?.value ? { text: v.value, kind: "value" } : { text: `【待确认：${v?.label ?? m[1]}】`, kind: "pending" });
      last = m.index + m[0].length;
    }
    if (last < line.length) out.push({ text: line.slice(last), kind: "plain" });
    return out;
  });
  const join = (segs: Segment[]) => segs.map((s) => s.text).join("");
  const rendered = new Set(opinion.text.split("\n"));
  const kept = lines.filter((segs) => rendered.has(join(segs)));
  return kept.map(join).join("\n") === opinion.text ? kept : plain;
}

export function OpinionText({ opinion }: { opinion: OpinionResult }) {
  return <div data-testid="financial-opinion"
    className="space-y-1 rounded-md border border-[var(--theme-border)] bg-[var(--theme-surface-2)] px-5 py-4 text-base leading-8 text-text [overflow-wrap:anywhere]">
    {segments(opinion).map((line, i) => <p key={i} className="min-h-[1em] whitespace-pre-wrap">
      {line.map((s, j) => s.kind === "value" ? <strong key={j} className="font-semibold">{s.text}</strong>
        : s.kind === "pending" ? <mark key={j} className="rounded bg-[var(--theme-warning-bg)] px-1 font-semibold text-text">{s.text}</mark>
        : <span key={j}>{s.text}</span>)}
    </p>)}
  </div>;
}
