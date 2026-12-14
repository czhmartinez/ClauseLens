import { tr } from "@/locale/language";
import type { ReactNode } from "react";

import { ElapsedLive, fmtElapsedMs } from "@/components/ui/feedback";

/* 审查流程思想流（反馈·横向轴）：三环节串在一条横向轴上，每环节一个环形节点——
   wait 灰圈 / ready 主色描边（可点开始）/ running 旋转弧（有真实 SSE/token 进度时环心叠加 % 或
   圆弧按真实进度填充）/ done 绿圈✓。「重新执行」收至环节正下方，不再占整行横条，节约纵向空间。
   进度必须真实：内规=SSE 逐条 done/total；常法=token 流近似（口径"模型生成中"，非精确完成度）；
   解析=OCR 逐页或不确定旋转。不编假百分比。 */

export type StepState = "wait" | "ready" | "running" | "done";

export interface FlowStep {
  key: string;
  label: string;
  state: StepState;
  /** running 且有真实进度（0-100）时填；否则 undefined=不确定旋转 */
  pct?: number;
  /** 运行中附在用时后的真实进度说明（如「OCR 第 3/12 页」）；没有真实信号时不传，不编造。 */
  runningNote?: string;
  /** 任务真实起点（store 记的 performance.now()）：切页重挂载计时不归零 */
  startAt?: number | null;
  /** 完成定格用时 */
  durationMs?: number | null;
  /** wait/ready 时显示的一句话说明（如"单次约 1-2 分钟"） */
  hint?: string;
  /** 到步提示 */
  tip?: ReactNode;
  /** 主行动（ready 态）：点开始 */
  onRun?: () => void;
  runLabel?: string;
  /** 重跑（done 态） */
  onRerun?: () => void;
  /** done 态结果摘要（一行小字 + 色调） */
  summary?: { text: string; tone: "ok" | "warn" | "bad" };
  /** 是否不可用（busy 时按钮禁用） */
  disabled?: boolean;
}

const RING = 30;          // 环形直径（半径 15，stroke 2.5）
const CIRC = 2 * Math.PI * 13.5;  // r=13.5 周长
// 横轴在环外缘留缝截断：不靠底色遮罩盖线（遮罩色与所在卡片底色不一致时会露出方块），任何主题/底色都干净
const AXIS_GAP = `calc(50% + ${RING / 2 + 6}px)`;

function Ring({ state, pct }: { state: StepState; pct?: number }) {
  const hasPct = state === "running" && pct != null;
  return (
    <span className="relative inline-grid place-items-center" style={{ width: RING, height: RING }}>
      <svg width={RING} height={RING} viewBox="0 0 30 30" className="block">
        {/* 底环 */}
        <circle cx="15" cy="15" r="13.5" fill="none" strokeWidth="2.5"
          className={
            state === "done" ? "stroke-[var(--theme-success)]"
            : state === "running" ? "stroke-[var(--theme-primary-soft)]"
            : state === "ready" ? "stroke-[var(--theme-primary)]"
            : "stroke-[var(--theme-border-strong)]"
          }
          opacity={state === "ready" ? 0.7 : state === "wait" ? 0.5 : 1} />
        {/* running 有真实 %：圆弧按进度填充；无 %：旋转弧（CSS 动画） */}
        {state === "running" && hasPct && (
          <circle cx="15" cy="15" r="13.5" fill="none" strokeWidth="2.5" strokeLinecap="round"
            className="stroke-[var(--theme-primary)] transition-[stroke-dashoffset] duration-300"
            strokeDasharray={CIRC} strokeDashoffset={CIRC * (1 - pct / 100)}
            transform="rotate(-90 15 15)" />
        )}
      </svg>
      {/* 中心内容：done ✓ / running 有% 数字 / 其余序号在调用方 */}
      {state === "running" && !hasPct && (
        <span className="absolute inset-0 animate-spin rounded-full border-2 border-transparent border-t-[var(--theme-primary)]" />
      )}
      <span className={`absolute inset-0 grid place-items-center text-[11px] font-semibold ${
        state === "done" ? "text-[var(--theme-success)]"
        : state === "running" ? "text-[var(--theme-primary)]"
        : state === "ready" ? "text-[var(--theme-primary)]"
        : "text-text-3"}`}>
        {state === "done" ? "✓" : hasPct ? `${pct}%` : ""}
      </span>
    </span>
  );
}

const SUMMARY_TONE: Record<"ok" | "warn" | "bad", string> = {
  ok: "text-success", warn: "text-warning", bad: "text-danger",
};

export function StepFlow({ steps, head, action }: {
  steps: FlowStep[];
  head?: ReactNode;      // 行首标题（「审查流程」）
  action?: ReactNode;    // 行首主行动（一键审查按钮）
}) {
  return (
    <div>
      {(head || action) && (
        <div className="mb-2 flex flex-wrap items-center gap-3">
          {head && <span className="text-sm font-medium text-text-2">{tr(head)}</span>}
          {action}
        </div>
      )}
      <div className="grid" style={{ gridTemplateColumns: `repeat(${steps.length}, minmax(0,1fr))` }}>
        {steps.map((s, i) => {
          const prevDone = i > 0 && (steps[i - 1].state === "done");
          const curDone = s.state === "done";
          return (
            <div key={s.key} className="relative flex flex-col items-center px-2 text-center">
              {/* 横轴：左半段（连接到上一节点），随上一环节完成染色 */}
              {i > 0 && (
                <span aria-hidden className="absolute left-0 top-[15px] h-[2px] -translate-y-1/2" style={{ right: AXIS_GAP }}>
                  <span className={`block h-full transition-colors duration-500 ${prevDone || curDone || s.state === "running" ? "bg-[var(--theme-primary)]" : "bg-[var(--theme-border-strong)]"}`}
                    style={{ opacity: prevDone ? 1 : 0.45 }} />
                </span>
              )}
              {/* 横轴：右半段 */}
              {i < steps.length - 1 && (
                <span aria-hidden className="absolute right-0 top-[15px] h-[2px] -translate-y-1/2" style={{ left: AXIS_GAP }}>
                  <span className={`block h-full transition-colors duration-500 ${curDone ? "bg-[var(--theme-primary)]" : "bg-[var(--theme-border-strong)]"}`}
                    style={{ opacity: curDone ? 1 : 0.45 }} />
                </span>
              )}
              <Ring state={s.state} pct={s.pct} />
              <div className={`mt-1 flex items-center gap-1 text-[13px] font-medium ${s.state === "wait" ? "text-text-3" : "text-text"}`}>
                {tr(s.label)}{s.tip}
              </div>
              <div className="mt-0.5 min-h-4 text-xs tabular-nums text-text-3">
                {s.state === "running" ? (
                  <b className="font-medium text-[var(--theme-primary)]">
                    <ElapsedLive prefix="" startAt={s.startAt ?? undefined} />
                    {s.runningNote ? ` · ${tr(s.runningNote)}` : s.pct != null ? tr("· 生成中") : ""}
                  </b>
                ) : s.state === "done" && s.durationMs != null ? (
                  <>{"" + tr("用时") + " "}<b className="text-text-2">{fmtElapsedMs(s.durationMs)}</b></>
                ) : (
                  tr(s.hint ?? "")
                )}
              </div>
              {s.state === "done" && s.summary && (
                <div className={`mt-0.5 text-xs ${SUMMARY_TONE[s.summary.tone]}`}>{tr(s.summary.text)}</div>
              )}
              {/* 主行动（ready）/ 重新执行（done）收至环节正下方 */}
              {s.state === "ready" && s.onRun && (
                <button onClick={s.onRun} disabled={s.disabled}
                  className="mt-1 rounded-md bg-[var(--theme-primary)] px-3 py-1 text-xs font-medium text-[var(--theme-text-on-primary)] hover:bg-[var(--theme-primary-hover)] disabled:opacity-50">
                  {tr(s.runLabel ?? "开始")}
                </button>
              )}
              {s.state === "done" && s.onRerun && (
                <button onClick={s.onRerun} disabled={s.disabled}
                  className="mt-1 rounded-md border border-border bg-surface px-2.5 py-0.5 text-xs text-text-2 hover:border-[var(--theme-text-3)] hover:text-[var(--theme-text)] disabled:opacity-50">{"" + tr("重新执行") + "                "}</button>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
