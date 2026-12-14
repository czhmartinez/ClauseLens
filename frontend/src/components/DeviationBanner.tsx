import {tr, trf} from "@/locale/language";
import type { DeviationReport, TemplateSnapshot } from "@/lib/types";
import { Hint } from "@/components/ui/Hint";
/* 制式合同偏离摘要卡：两种数据形态共用——
   - 实时：DeviationReport（含条款列表 fill_items/deviation_clauses/deleted_clauses + template 标识）
   - 历史冷加载：TemplateSnapshot（统计 + code/name/version + 删除条款列表，偏离条款列表不落库）
   诚实口径：免审范围由 diff 决定、不由声明决定；实质偏离/低一致率一律如实标注「已全量审查」。 */
type DeviationData = DeviationReport | TemplateSnapshot;
function identityOf(d: DeviationData): {
    code: string;
    name: string;
    version: string;
} | null {
    const t = (d as DeviationReport).template;
    if (t)
        return t;
    const s = d as TemplateSnapshot;
    return s.code ? { code: s.code, name: s.name, version: s.version } : null;
}
export function DeviationBanner({ data, note }: {
    data: DeviationData;
    note?: string | null;
}) {
    const t = identityOf(data);
    const zeroOk = data.zero_substantive && !data.low_consistency;
    const deleted = data.deleted_clauses; // 早期审查记录只存了统计，没有列表
    const devClauses = (data as DeviationReport).deviation_clauses;
    const pct = Math.round((data.consistency_ratio ?? 0) * 100);
    /* 主题条件映射：clauselens 保留 warning-700 深琥珀原值；gemini/chatgpt 走主题 warning 变量 */
    const warnText = "text-warning-700";
    const outerRadius = "rounded-md";
    const innerRadius = "rounded";
    const badgeRadius = "rounded";
    return (<div className={`${outerRadius} border px-3 py-2 text-xs ${zeroOk
            ? "border-success-line bg-[color-mix(in_srgb,var(--theme-success-bg)_40%,transparent)]"
            : "border-warning-line bg-[color-mix(in_srgb,var(--theme-warning-bg)_40%,transparent)]"}`}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className={`${badgeRadius} border px-1.5 py-0.5 font-medium ${zeroOk ? "border-success-line bg-success-bg text-success" : `border-warning-line bg-warning-bg ${warnText}`}`}>{"" + tr("制式合同") + "        "}</span>
        {t && <span className="text-text-2">{t.name} <span className="text-text-3">v{t.version} · {t.code}</span></span>}
        <span className="text-text-3">{"" + tr("一致率") + " "}{pct}%</span>
        <span className="ml-auto inline-flex items-center gap-1 font-medium text-text-2">
          {zeroOk ? tr("预置内容免审") : tr("实质偏离 · 已全量审查")}
          <Hint text={tr("免审范围由与模板的真实条款比对决定，不由声明决定：仅填空免审，实质改/增/删保守全量审查。")} termKey="零偏离" side="top" label={tr("免审机制说明")}/>
        </span>
      </div>

      <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-0.5 text-text-3">
        <span>{"" + tr("未变") + " "}{data.n_same}</span>
        <span>{"" + tr("填空") + " "}{data.n_fill}</span>
        {data.n_modified > 0 && <span className={warnText}>{"" + tr("实质修改") + " "}{data.n_modified}</span>}
        {data.n_added > 0 && <span className={warnText}>{"" + tr("新增条款") + " "}{data.n_added}</span>}
        {data.n_deleted > 0 && <span className="font-medium text-danger">{"" + tr("删除模板条款") + " "}{data.n_deleted}</span>}
      </div>

      {zeroOk && (<div className="mt-1.5 text-text-2">{"" + tr("模板预置内容（未变 + 仅填空）内规 LLM 规则未启动；填入的价税/日期/主体等已由确定性校验勾稽（红线1）。") + "        "}</div>)}

      {data.low_consistency && (<div className={`mt-1.5 ${warnText}`}>{"" + tr("声明模板与合同内容一致率仅") + " "}{pct}{"" + tr("%——已按非标全量审查（免审范围由实际比对决定，防误标逃审）。") + "        "}</div>)}

      {data.n_deleted > 0 && (<div className={`mt-1.5 ${innerRadius} border border-danger-line bg-[color-mix(in_srgb,var(--theme-danger-bg)_40%,transparent)] px-2 py-1.5 text-danger`}>
          <div className="font-medium">{"" + tr("对方删除了") + " "}{data.n_deleted}{" " + tr("条模板条款（高风险信号，已触发全量审查）") + ""}{deleted?.length ? "：" : ""}</div>
          {deleted && deleted.length > 0 && (<ul className="mt-1 list-inside list-disc space-y-0.5">
              {deleted.slice(0, 5).map((c, i) => <li key={i} className="line-through">{c.slice(0, 80)}{c.length > 80 ? "…" : ""}</li>)}
              {deleted.length > 5 && <li>{"" + tr("… 共") + " "}{data.n_deleted}{" " + tr("条") + ""}</li>}
            </ul>)}
        </div>)}

      {!zeroOk && devClauses && devClauses.length > 0 && (<details className="mt-1.5">
          <summary className="cursor-pointer text-text-2 hover:text-[var(--theme-text)]">{"" + tr("查看实质偏离条款（") + ""}{devClauses.length}{data.n_modified + data.n_added > devClauses.length ? trf("，共 __0__ 处", [data.n_modified + data.n_added]) : ""}）</summary>
          <div className="mt-1 space-y-1.5">
            {devClauses.slice(0, 10).map((d, i) => (<div key={i} className={`${innerRadius} border border-border bg-surface px-2 py-1.5`}>
                <div className="mb-0.5 font-medium text-text-3">{d.kind === "added" ? tr("新增条款") : tr("实质修改")}</div>
                {d.template && <div className="text-text-3 line-through">{d.template.slice(0, 100)}{d.template.length > 100 ? "…" : ""}</div>}
                <div className="text-text-2">{d.contract.slice(0, 100)}{d.contract.length > 100 ? "…" : ""}</div>
              </div>))}
          </div>
        </details>)}

      {note && <div className={`mt-1.5 ${warnText}`}>{note}</div>}
    </div>);
}
