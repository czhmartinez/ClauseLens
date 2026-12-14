import { tr } from "@/locale/language";
import type { CrossClauseHint } from "@/lib/types";
const KIND_LABEL: Record<CrossClauseHint["kind"], string> = {
    quantity: "数量", effective: "生效", attachment: "附件",
};
/* 跨条款对账提示：正文里数量 / 生效 / 附件口径可能前后不一致的线索（纯代码比对，不计入门槛）。
   evidences 为原文摘录，点击在原文中定位；`evidenceTag` 给出该摘录的序号徽标（审查页与原文标注同号）。 */
export function CrossClauseHints({ hints, onLocate, evidenceTag, className = "" }: {
    hints?: CrossClauseHint[] | null;
    onLocate: (text: string, key: string) => void;
    evidenceTag?: (key: string) => string | undefined;
    className?: string;
}) {
    if (!hints || hints.length === 0)
        return null;
    const radius = "rounded-md";
    const chipRadius = "rounded";
    return (<section aria-label={tr("跨条款对账提示")} className={`${radius} border border-border bg-surface-2 px-3 py-2 text-xs ${className}`}>
      <div className="mb-1.5 flex flex-wrap items-center gap-x-2">
        <span className="font-medium text-text">{"" + tr("跨条款对账提示") + ""}</span>
        <span className="text-text-3">{"" + tr("不计入门槛 · 共") + " "}{hints.length}{" " + tr("条，请对照原文核对") + ""}</span>
      </div>
      <ul className="space-y-2">
        {hints.map((h, i) => (<li key={i}>
            <div className="flex flex-wrap items-center gap-1.5">
              <span className={`${chipRadius} border border-border-strong px-1.5 py-0.5 text-[11px] text-text-2`}>{KIND_LABEL[h.kind] ?? h.kind}</span>
              <span className="font-medium text-text">{tr(h.title)}</span>
            </div>
            <div className="mt-0.5 leading-relaxed text-text-2">{h.detail}</div>
            {h.evidences.length > 0 && (<div className="mt-1 flex flex-wrap gap-1.5">
                {h.evidences.map((ev, j) => {
                    const key = `xc-${i}-${j}`;
                    const tag = evidenceTag?.(key);
                    return (<button key={j} id={key} type="button" onClick={() => onLocate(ev.text, key)} title={tr("在原文中定位这一处")} className={`${chipRadius} max-w-full border border-border bg-surface px-2 py-0.5 text-left text-text-2 hover:border-[var(--theme-text-3)] hover:text-[var(--theme-text)]`}>
                      {tag && <span className="mr-1 font-mono text-text-3">{tag}</span>}
                      <span className="line-clamp-1">{ev.text}</span>
                    </button>);
                })}
              </div>)}
          </li>))}
      </ul>
    </section>);
}
