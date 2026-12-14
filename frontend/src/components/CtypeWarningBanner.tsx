import { tr } from "@/locale/language";
/* 合同类型方向提示条：类型与我方买卖方向冲突（可能选错类型），或双方均为集团主体（关联交易）。
   只提示、不阻断、不改类型——是否换类型由使用者决定。 */
export function CtypeWarningBanner({ text, className = "" }: {
    text?: string | null;
    className?: string;
}) {
    if (!text)
        return null;
    const internal = text.startsWith("集团内部关联交易");
    const radius = "rounded-md";
    const warnText = "text-warning-700";
    return (<div role="note" className={`${radius} border px-3 py-2 text-xs ${className} ${internal
            ? "border-border bg-surface-2 text-text-2"
            : "border-warning-line bg-[color-mix(in_srgb,var(--theme-warning-bg)_40%,transparent)]"}`}>
      <span className={`font-medium ${internal ? "text-text" : warnText}`}>
        {internal ? tr("关联交易提示") : tr("合同类型提示 · 请确认类型是否选对")}
      </span>
      <span className="ml-2">{text}</span>
    </div>);
}
