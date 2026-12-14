import { tr } from "@/locale/language";
import { useEffect, useRef, useState, type ReactNode } from "react";

/* P1.1/P1.2 反馈组件：Skeleton / EmptyState / ErrorState — 13 页统一三态的载体。
   全部走 Tailwind 工具类 + --theme-* 桥接变量（WS10 起不再消费旧 @apply 原语）。 */

/* 运行计时：给"长耗时 busy"一个"还在跑、没卡死"的实时信号（真实墙钟，非编造进度）。 */

export function fmtElapsedMs(ms: number): string {
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.max(0, Math.round(ms))}ms`;
}

/** 实时跳动计时：mount 起算（或传入 startAt 起算），每 0.1s 自增；只重渲染本 span。prefix 默认「已运行 」。
   startAt（performance.now() 时刻）：任务真实起点由调用方（store 记的任务开始时刻）传入——
   缺省回退 mount 起算；传入后切页重挂载不会归零（切页不打断计时的根因修复）。 */
export function ElapsedLive({ prefix = "已运行 ", className = "", startAt }: { prefix?: string; className?: string; startAt?: number }) {
  const [mountStart] = useState(() => performance.now());
  const start = startAt ?? mountStart;
  const [, force] = useState(0);
  useEffect(() => {
    const t = setInterval(() => force((x) => x + 1), 100);
    return () => clearInterval(t);
  }, []);
  return <span className={`tabular-nums ${className}`}>{prefix}{fmtElapsedMs(performance.now() - start)}</span>;
}

/** 便捷封装：busy 时挂 ElapsedLive（起算点=busy 变 true 的那次渲染或传入的 startAt），busy 结束卸载。 */
export function BusyTimer({ busy, prefix, className, startAt }: { busy: boolean; prefix?: string; className?: string; startAt?: number }) {
  if (!busy) return null;
  return <ElapsedLive prefix={prefix} className={className} startAt={startAt} />;
}

/** busy 期间实时计时、完成后定格最终耗时（finalMs 由调用方记录，null 时保持计时）。 */
export function BusyOrFinalMs({ busy, finalMs, prefix = "用时 ", className = "" }: {
  busy: boolean; finalMs: number | null | undefined; prefix?: string; className?: string;
}) {
  const startRef = useRef(0);
  if (busy && !startRef.current) startRef.current = performance.now();
  if (!busy) startRef.current = 0;
  if (busy) return <ElapsedLive prefix={prefix} className={className} />;
  if (finalMs == null) return null;
  return <span className={`tabular-nums ${className}`}>{prefix}{fmtElapsedMs(finalMs)}</span>;
}

export function Skeleton({ lines = 3, className = "" }: { lines?: number; className?: string }) {
  return (
    <div className={`space-y-2.5 ${className}`} aria-hidden>
      {Array.from({ length: lines }).map((_, i) => (
        <div key={i}
          className="h-4 animate-pulse rounded-md bg-surface-3"
          style={{ width: `${88 - i * 12}%` }} />
      ))}
    </div>
  );
}

export function SkeletonCard({ className = "" }: { className?: string }) {
  return (
    <div className={`rounded-lg border border-border bg-surface p-4 ${className}`} aria-hidden>
      <div className="mb-3 h-3.5 w-1/3 animate-pulse rounded bg-surface-3" />
      <Skeleton lines={3} />
    </div>
  );
}

type EmptyKind = "first" | "cleared" | "no-result" | "done";

const EMPTY_COPY: Record<EmptyKind, { title: string; hint: string }> = {
  first: { title: "还没有数据", hint: "从这里开始第一步。" },
  cleared: { title: "已清空", hint: "当前没有内容。" },
  "no-result": { title: "没有匹配结果", hint: "换个关键词或筛选条件试试。" },
  done: { title: "全部完成", hint: "没有待处理的事项。" },
};

export function EmptyState({ kind = "first", title, hint, action, icon }: {
  kind?: EmptyKind; title?: string; hint?: string; action?: ReactNode; icon?: ReactNode;
}) {
  const copy = EMPTY_COPY[kind];
  return (
    <div className="px-5 py-8 text-center text-muted" role="status">
      {icon && <div className="mb-2 flex justify-center text-faint">{icon}</div>}
      <div className="text-sm font-medium text-text-2">{title ?? copy.title}</div>
      <div className="mt-1 text-xs text-muted">{hint ?? copy.hint}</div>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function ErrorState({ title = "出错了", message, onRetry, }: {
  title?: string; message?: string; onRetry?: () => void;
}) {
  return (
    <div className="rounded-lg border border-danger-line bg-danger-bg/40 px-4 py-4" role="alert">
      <div className="text-sm font-medium text-danger">{title}</div>
      {message && <div className="mt-1 text-xs text-text-2">{tr(message)}</div>}
      {onRetry && (
        <button onClick={onRetry}
          className="mt-3 rounded-md border border-danger-line bg-surface px-3 py-1.5 text-xs font-medium text-danger hover:bg-danger-bg">{"" + tr("重试") + "        "}</button>
      )}
    </div>
  );
}

export function PageLoading({ label = "加载中…" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2.5 py-8 text-sm text-text-3" role="status" aria-live="polite">
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-clay border-t-transparent" aria-hidden />
      {label}
      <ElapsedLive className="text-xs text-faint" />
    </div>
  );
}

/* Toast（轻量，挂 window 事件；P1.2 替换 window.alert 用）。
   用法：toast.success("已保存") / toast.danger("删除失败") */
export type ToastKind = "ok" | "danger" | "info";
export interface ToastItem { id: number; kind: ToastKind; text: string }

let _push: ((t: Omit<ToastItem, "id">) => void) | null = null;
export const toast = {
  _register(fn: (t: Omit<ToastItem, "id">) => void) { _push = fn; },
  show(kind: ToastKind, text: string) { _push?.({ kind, text }); },
  ok(text: string) { this.show("ok", text); },
  danger(text: string) { this.show("danger", text); },
  info(text: string) { this.show("info", text); },
};

export function ToastHost() {
  const [items, setItems] = useState<ToastItem[]>([]);
  useEffect(() => {
    let seq = 0;
    toast._register((t) => {
      const id = ++seq;
      setItems((xs) => [...xs, { ...t, id }]);
      setTimeout(() => setItems((xs) => xs.filter((x) => x.id !== id)), 3600);
    });
  }, []);
  return (
    <div className="pointer-events-none fixed bottom-5 right-5 z-toast flex w-80 flex-col gap-2" aria-live="polite">
      {items.map((t) => (
        <div key={t.id}
          className={`pointer-events-auto fade-up flex gap-2.5 rounded-lg border border-border bg-[var(--theme-elevated)] px-3.5 py-3 text-[13.5px] shadow-[var(--theme-shadow-sm)] ${
            t.kind === "danger" ? "border-l-[3px] border-l-[var(--theme-danger)]"
              : t.kind === "ok" ? "border-l-[3px] border-l-[var(--theme-success)]" : ""}`}
          role="status">
          <span className={t.kind === "danger" ? "text-danger" : t.kind === "ok" ? "text-success" : "text-info"} aria-hidden>●</span>
          <span className="text-text-2">{tr(t.text)}</span>
        </div>
      ))}
    </div>
  );
}
