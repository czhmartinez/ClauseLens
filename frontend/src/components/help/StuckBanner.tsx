import { tr } from "@/locale/language";
/* 卡住救援横幅（反馈 6c）：用户在主漏斗停滞超阈值时，页面顶部出醒目指引。
   保守触发（宁可不弹不可误报）；「不再提示」永久标记（st-stuck-v1:{name}）；零轮询。 */
import { useEffect, useState } from "react";
import { useAuthStore } from "@/store/authStore";
import { markStuckDismissed, stuckDismissed, useHelpStore } from "@/store/helpStore";
export function StuckBanner({ show, message, actionLabel, onAction }: {
    show: boolean;
    message: string;
    actionLabel?: string;
    onAction?: () => void;
}) {
    const name = useAuthStore((s) => s.user?.name ?? "");
    const openHelp = useHelpStore((s) => s.openHelp);
    const [gone, setGone] = useState(false);
    useEffect(() => { if (show)
        setGone(false); }, [show]);
    if (!show || gone || (name && stuckDismissed(name)))
        return null;
    return (<div className={`mb-3 flex flex-wrap items-center gap-3 border border-[var(--theme-primary-soft)] bg-[color-mix(in_srgb,var(--theme-primary-soft)_30%,transparent)] px-3.5 py-2.5 text-sm text-text ${"rounded-lg"}`} role="status">
      <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[var(--theme-primary)] text-[11px] font-bold text-[var(--theme-text-on-primary)]">?</span>
      <span className="min-w-0 flex-1">{message}</span>
      {actionLabel && onAction && (<button onClick={onAction} className="shrink-0 rounded-md bg-[var(--theme-primary)] px-3 py-1.5 text-xs font-medium text-[var(--theme-text-on-primary)] hover:bg-[var(--theme-primary-hover)]">
          {actionLabel}
        </button>)}
      <button onClick={() => openHelp("page")} className="shrink-0 text-xs font-medium text-[var(--theme-primary)] hover:underline">{"" + tr("查看本页帮助 →") + "      "}</button>
      <button onClick={() => { setGone(true); if (name)
        markStuckDismissed(name); }} className="shrink-0 text-xs text-text-3 hover:text-[var(--theme-text)]" title={tr("不再提示")}>{"" + tr("不再提示") + "      "}</button>
    </div>);
}
