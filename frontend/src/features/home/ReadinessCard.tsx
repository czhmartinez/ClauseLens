import { tr } from "@/locale/language";
/* 上线准备卡（决策层）：六项数据就绪度 未开始/进行中/就绪 三档 + 总进度条 + 逐项链接。
   赋予进度效应：已完成项（法条库等）天然打勾，清单不是从零开始。 */
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/Badge";
import { ErrorState, SkeletonCard } from "@/components/ui/feedback";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import type { ReadinessStatus } from "@/lib/types";
import { useDashboardStore } from "@/store/dashboardStore";
const STATUS_TONE: Record<ReadinessStatus, {
    tone: "neutral" | "warning" | "success";
    label: string;
}> = {
    "not-started": { tone: "neutral", label: "未开始" },
    "in-progress": { tone: "warning", label: "进行中" },
    "ready": { tone: "success", label: "就绪" },
};
const ROW_R: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
export function ReadinessCard() {
    const ds = useDesignSystem();
    const { readiness, readinessLoading } = useDashboardStore();
    if (readinessLoading && !readiness)
        return <SkeletonCard />;
    if (!readinessLoading && !readiness) {
        return <ErrorState title={tr("上线准备数据不可用")} message={tr("就绪度接口读取失败；不影响其他功能。")} onRetry={() => void useDashboardStore.getState().loadReadiness()}/>;
    }
    if (!readiness)
        return null;
    const pct = readiness.total ? Math.round((readiness.ready / readiness.total) * 100) : 0;
    return (<div className={"rounded-md border border-border-strong bg-surface p-5"}>
      <div className="mb-3 flex items-center gap-3">
        <div className="eyebrow text-text-3">{"" + tr("上线准备 · 数据就绪度") + ""}</div>
        <div className="flex-1">
          <div className="h-1.5 overflow-hidden rounded-full bg-surface-2">
            <div className="h-full rounded-full bg-[var(--theme-primary)] transition-all duration-500" style={{ width: `${pct}%` }}/>
          </div>
        </div>
        <span className="font-mono text-xs text-text-3">{readiness.ready}/{readiness.total}{" " + tr("就绪") + ""}</span>
      </div>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {readiness.items.map((it) => {
            const meta = STATUS_TONE[it.status];
            return (<Link key={it.key} to={it.link} className={`flex items-center gap-2.5 border border-border px-3 py-2.5 transition-colors hover:border-[var(--theme-primary)] ${ROW_R[ds]}`}>
              <Badge tone={meta.tone}>{tr(meta.label)}</Badge>
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline gap-2">
                  <span className="text-[13px] font-medium text-text">{tr(it.label)}</span>
                  <span className="font-mono text-[11px] text-text-3">{tr(it.display)}</span>
                </div>
                <div className="mt-0.5 truncate text-[11px] text-text-3" title={tr(it.hint)}>{tr(it.hint)}</div>
              </div>
            </Link>);
        })}
      </div>
    </div>);
}
