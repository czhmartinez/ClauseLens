import { tr } from "@/locale/language";
import { TriangleAlert } from "lucide-react";
import type { CompanyVerifyResult } from "@/lib/types";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
/* 主体真实性核验（顾问层，天眼查工商信息）。只展示、不参与判定、不影响 gate（红线1）。
   查询词只含公司名/信用代码（公开工商信息，红线2）。未启用/未配置 → 如实标注，不渲染空结果。 */
// 面板圆角分化：Gemini 16px，ChatGPT 12px，ClauseLens 原值 6px。
const PANEL_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
function _statusTone(p: {
    verified: boolean;
    registration_status: string | null;
}): string {
    if (p.verified)
        return "text-success";
    const s = p.registration_status || "";
    if (/注销|吊销|撤销|清算/.test(s))
        return "text-danger";
    return "text-warning";
}
export function CompanyVerifyPanel({ data }: {
    data: CompanyVerifyResult | null | undefined;
}) {
    const ds = useDesignSystem();
    if (!data)
        return null; // 开关关 → 不渲染，零占位
    if (!data.enabled) {
        return (<div className={`border border-border bg-surface-2 px-3 py-2 text-xs text-text-3 ${PANEL_RADIUS[ds]}`}>{"" + tr("主体真实性核验：") + ""}{data.note || "未启用"}
      </div>);
    }
    const hasWarning = data.parties.some((p) => !p.verified || p.warnings.length > 0);
    return (<div className={`border border-border bg-surface-2 px-3 py-2.5 ${PANEL_RADIUS[ds]}`}>
      <div className="mb-1.5 flex items-center gap-2">
        <span className="text-xs font-medium text-text-2">{"" + tr("主体真实性核验") + ""}</span>
        <span className="text-[10px] text-text-3">{"" + tr("天眼查工商登记 · 不含行业资质 · 仅供核对，不影响审查结论") + ""}</span>
        {data.parties.length > 0 && (hasWarning
            ? <span className="rounded bg-danger-bg px-1.5 py-0.5 text-[10px] font-medium text-danger">{"" + tr("有警示") + ""}</span>
            : <span className="rounded bg-success-bg px-1.5 py-0.5 text-[10px] font-medium text-success">{"" + tr("核验通过") + ""}</span>)}
      </div>

      {data.parties.length === 0 ? (<div className="text-xs text-text-3">{data.note || "未识别到可核验的公司主体"}</div>) : (<ul className="space-y-2">
          {data.parties.map((p, i) => (<li key={i} className="rounded border border-border bg-surface px-2.5 py-2">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                <span className="text-xs font-medium text-text">{data.roles[i] || "主体"}</span>
                <span className="text-xs text-text-2">{p.company_name || "（未查到登记名）"}</span>
                {p.registration_status && (<span className={`text-[11px] font-medium ${_statusTone(p)}`}>{p.registration_status}</span>)}
                {p.verified && !p.warnings.length && (<span className="text-[11px] text-success">{"" + tr("存续·一致") + ""}</span>)}
              </div>
              {(p.legal_person || p.credit_code) && (<div className="mt-0.5 flex flex-wrap gap-x-3 text-[11px] text-text-3">
                  {p.legal_person && <span>{"" + tr("法人：") + ""}{p.legal_person}</span>}
                  {p.credit_code && <span className="font-mono">{p.credit_code}</span>}
                </div>)}
              {p.warnings.length > 0 && (<ul className="mt-1 space-y-0.5">
                  {p.warnings.map((w, j) => (<li key={j} className="flex items-start gap-1 text-[11px] text-danger">
                      <TriangleAlert className="mt-px h-3 w-3 shrink-0" aria-hidden/><span>{w}</span>
                    </li>))}
                </ul>)}
              {p.note && p.warnings.length === 0 && !p.verified && (<div className="mt-0.5 text-xs text-text-3">{p.note}</div>)}
            </li>))}
        </ul>)}
    </div>);
}
