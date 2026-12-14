import {tr, trf} from "@/locale/language";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { AlertTriangle } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Select";
import { Fold, MATCH_STATUS, Quote, SectionTitle, StatusChip, VerdictRow } from "@/features/keyinfo/OpinionParts";
import { canAccess } from "@/lib/perm";
import { useAuthStore } from "@/store/authStore";
import type { OpinionCatalog, OpinionComputeOptions } from "@/lib/types";
import { businessReason, opinionApi, templateError, type OpinionResult } from "./api";

export function ContractOpinionFields({ contractId, opinion, disabled, onChange }: {
  contractId: number; opinion: OpinionResult; disabled: boolean;
  onChange: (options?: OpinionComputeOptions) => void;
}) {
  const [catalog, setCatalog] = useState<OpinionCatalog | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [overrides, setOverrides] = useState<Record<string, string>>({});
  const [changed, setChanged] = useState(false);
  const [error, setError] = useState("");
  const role = useAuthStore((s) => s.user?.role);
  useEffect(() => {
    let active = true;
    opinionApi.choices(contractId).then((data) => {
      if (!active) return;
      setCatalog(data); setSelected(data.selection.template_id ?? null);
      setOverrides(data.selection.overrides ?? {}); setChanged(false); onChange(); setError("");
    }).catch((e) => { if (active) setError(templateError(e)); });
    return () => { active = false; };
  }, [contractId, opinion.generated_at, opinion.state, onChange]);
  const template = catalog?.templates.find((t) => t.id === (selected ?? opinion.template?.id));
  const input = "w-full min-w-0 rounded-md border border-border-strong bg-surface px-3 py-2 text-sm text-text";
  function change(id: number | null, fields: Record<string, string>) {
    setSelected(id); setOverrides(fields); setChanged(true); onChange({ template_id: id, overrides: fields });
  }
  if (error) return <p className="mt-3 text-sm text-danger">{error}</p>;
  if (!catalog || (!catalog.templates.length && opinion.mode !== "template")) return null;
  const subtypeName = (id: number) => catalog.subtypes.find((s) => s.id === id)?.name ?? "已调整的子类";
  return <fieldset disabled={disabled} className="min-w-0 space-y-4 border-t border-border pt-5">
    <div className="space-y-2">
      <div className="flex items-baseline justify-between gap-3">
        <SectionTitle>{"" + tr("审批模板") + ""}</SectionTitle>
        {canAccess(role, "/opinion-templates") && <Link to="/opinion-templates" className="text-xs text-clay">{"" + tr("管理模板 →") + ""}</Link>}
      </div>
      <Select aria-label={tr("审批模板")} disabled={disabled} className={input} value={selected ? String(selected) : ""}
        onChange={(v) => change(v ? Number(v) : null, {})}
        options={[{ value: "", label: "按合同分类和业务子类自动匹配" },
          ...catalog.subtypes.map((s) => ({ group: s.name, options: catalog.templates.filter((t) => t.subtype_id === s.id)
            .map((t) => ({ value: String(t.id), label: `${t.name} · 第 ${t.published_version} 版${t.is_default ? "（默认）" : ""}` })) }))
            .filter((g) => g.options.length)]} />
    </div>
    {changed && <div role="note" className="flex flex-wrap items-center gap-3 rounded-md border border-[var(--theme-warning-line)] bg-[color-mix(in_srgb,var(--theme-warning-bg)_55%,transparent)] px-4 py-2.5">
      <p className="text-sm text-text">{"" + tr("模板或字段已修改，点") + ""}<strong className="font-semibold">{"" + tr("「重新生成财务意见」") + ""}</strong>{"" + tr("后生效。") + ""}</p>
      <Button variant="ghost" size="sm" className="ml-auto" onClick={() => {
        setSelected(catalog.selection.template_id ?? null); setOverrides(catalog.selection.overrides ?? {}); setChanged(false); onChange();
      }}>{"" + tr("撤销未保存修改") + ""}</Button></div>}
    {opinion.matches && opinion.matches.length > 0 && <Fold title={tr("业务子类匹配依据")} extra={`${opinion.matches.length} 个子类`} defaultOpen={!opinion.template}>
      <ul className="divide-y divide-[var(--theme-border)]">{opinion.matches.map((m) => {
        const status = MATCH_STATUS[m.status] ?? MATCH_STATUS.not_matched;
        return <VerdictRow key={m.subtype_id} name={subtypeName(m.subtype_id)} chip={<StatusChip {...status} />}
          reason={m.reason || (m.status === "matched" ? "符合适用条件" : "不符合或依据不足")} evidence={m.evidence} />;
      })}</ul>
    </Fold>}
    {template && <Fold title={tr("核对与修订模板字段")} extra={`${template.fields.length} 项`}>
      <div className="grid gap-3 md:grid-cols-2">{template.fields.map((f) => {
        const value = opinion.template?.id === template.id ? opinion.values?.find((v) => v.key === f.key) : undefined;
        return <div key={f.key} className="min-w-0 rounded-md border border-border p-3">
          <div className="flex items-baseline justify-between gap-2">
            <label htmlFor={`opinion-field-${f.key}`} className="text-xs font-semibold text-text">{tr(f.label)}{f.unit && <span className="font-normal text-text-3">（{f.unit}）</span>}</label>
            <span className="text-cap text-text-3">{f.key in overrides || value?.source === "manual" ? tr("人工修订") : value?.source === "facts" ? tr("已有合同字段") : tr("原文提取")}</span>
          </div>
          <input id={`opinion-field-${f.key}`} aria-label={trf("修订__0__", [f.label])} className={`${input} mt-1.5`} value={overrides[f.key] ?? value?.value ?? ""} placeholder={tr("生成后填入合同值")}
            onChange={(e) => change(template.id, { ...overrides, [f.key]: e.target.value })} />
          {f.key in overrides && <div className="mt-1 text-right"><Button size="sm" variant="ghost" onClick={() => { const next = { ...overrides }; delete next[f.key]; change(template.id, next); }}>{"" + tr("恢复提取") + ""}</Button></div>}
          {value?.reason && <p className="mt-2 flex gap-1.5 text-xs leading-5 text-text-2"><AlertTriangle size={14} aria-hidden className="mt-0.5 shrink-0 text-[var(--theme-warning)]" />{businessReason(value.reason)}</p>}
          {value?.evidence.map((q, i) => <Quote key={i}>{q}</Quote>)}
        </div>;
      })}</div>
    </Fold>}
  </fieldset>;
}
