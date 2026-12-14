import {tr, trf} from "@/locale/language";
import { useEffect, useRef, useState } from "react";
import { ClipboardCopy, Plus, Save, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { BusyTimer, toast } from "@/components/ui/feedback";
import { confirmDialog } from "@/components/ui/ConfirmDialog";
import { api } from "@/lib/api";
import { formatBeijingTime } from "@/lib/time";
import { useDesignSystem } from "@/lib/themes";
import type { ContractSession, OpinionField, OpinionSubtype, OpinionTemplate } from "@/lib/types";
import { businessReason, editorBody, opinionApi, storedDraft, templateError, type OpinionResult, type TemplateDirectory, type TemplateDraft } from "./api";
const TYPES: Record<OpinionField["type"], string> = { text: "原文短语", number: "数值", amount: "金额", percent: "百分数", date: "日期", duration: "期限", choice: "指定选项" };
const blankField = (): OpinionField => ({ key: `f_${crypto.randomUUID().replace(/-/g, "")}`, label: "", type: "text", source: "extract", hint: "", unit: "", include_unit: false, decimals: null, choices: [], on_missing: "confirm" });
export function OpinionTemplatesPage() {
    const ds = useDesignSystem();
    const radius = { apple: "rounded-lg" }[ds];
    const input = "mt-1 w-full min-w-0 rounded-md border border-border-strong bg-surface px-3 py-2 text-sm text-text focus:outline-none focus:ring-2 focus:ring-clay/50";
    const panel = `${radius} border border-border-strong bg-surface`;
    const [directory, setDirectory] = useState<TemplateDirectory | null>(null);
    const [category, setCategory] = useState("");
    const [subtype, setSubtype] = useState<OpinionSubtype | undefined>();
    const [subform, setSubform] = useState({ name: "", condition: "", enabled: true });
    const [current, setCurrent] = useState<OpinionTemplate | undefined>();
    const [draft, setDraft] = useState<TemplateDraft | null>(null);
    const [dirty, setDirty] = useState(false);
    const [makeDefault, setMakeDefault] = useState(true);
    const [busy, setBusy] = useState("");
    const [error, setError] = useState("");
    const [contracts, setContracts] = useState<ContractSession[]>([]);
    const [contractId, setContractId] = useState("");
    const [preview, setPreview] = useState<OpinionResult | null>(null);
    const [versions, setVersions] = useState<Awaited<ReturnType<typeof opinionApi.versions>>>([]);
    const textarea = useRef<HTMLTextAreaElement>(null);
    async function reload() { const data = await opinionApi.list(); setDirectory(data); return data; }
    useEffect(() => {
        let active = true;
        Promise.all([opinionApi.list(), api.listContracts()]).then(([data, list]) => {
            if (!active)
                return;
            setDirectory(data);
            setContracts(list.items);
            setCategory(data.categories.find((c) => c.name.includes("备件"))?.id ?? data.categories[0]?.id ?? "");
        }).catch((e) => { if (active)
            setError(templateError(e)); });
        return () => { active = false; };
    }, []);
    function resetEditor() { setCurrent(undefined); setDraft(null); setDirty(false); setPreview(null); setVersions([]); }
    function chooseSubtype(s?: OpinionSubtype) {
        setSubtype(s);
        setSubform(s ? { name: s.name, condition: s.condition, enabled: s.enabled } : { name: "", condition: "", enabled: true });
        resetEditor();
    }
    async function canLeave() { return !dirty || await confirmDialog("模板草稿尚未保存，离开编辑将丢失这些修改。继续？"); }
    function openTemplate(t: OpinionTemplate) {
        setCurrent(t);
        setDraft({ name: t.name, body: editorBody(t), fields: structuredClone(t.fields), requirements: t.requirements, subtype_id: t.subtype_id, enabled: t.enabled });
        setDirty(false);
        setPreview(null);
        setVersions([]);
        setMakeDefault(t.is_default || !t.published_version);
        setError("");
    }
    function edit(patch: Partial<TemplateDraft>) { setDraft((d) => d && { ...d, ...patch }); setDirty(true); setPreview(null); }
    function editField(index: number, patch: Partial<OpinionField>) {
        if (!draft)
            return;
        let body = draft.body;
        if (patch.label !== undefined && draft.fields[index].label)
            body = body.split(`〔${draft.fields[index].label}〕`).join(`〔${patch.label}〕`);
        edit({ body, fields: draft.fields.map((f, i) => i === index ? { ...f, ...patch } : f) });
    }
    function insert(field: OpinionField) {
        if (!draft || !field.label.trim()) {
            setError("请先填写字段名称。");
            return;
        }
        const start = textarea.current?.selectionStart ?? draft.body.length;
        const end = textarea.current?.selectionEnd ?? start;
        edit({ body: draft.body.slice(0, start) + `〔${field.label}〕` + draft.body.slice(end) });
        textarea.current?.focus();
    }
    async function perform(label: string, action: () => Promise<void>) {
        setBusy(label);
        setError("");
        try {
            await action();
        }
        catch (e) {
            setError(templateError(e));
        }
        finally {
            setBusy("");
        }
    }
    async function persist() {
        if (!draft)
            throw new Error("请选择或新建模板。");
        if (!dirty && current)
            return current;
        const saved = await opinionApi.save(storedDraft(draft), current);
        setCurrent(saved);
        setDirty(false);
        await reload();
        return saved;
    }
    const subtypes = directory?.subtypes.filter((s) => s.category_id === category) ?? [];
    const templates = directory?.templates.filter((t) => t.subtype_id === subtype?.id) ?? [];
    return <section className="mx-auto max-w-[1440px] pb-12">
    <div className="mb-5 flex flex-wrap items-center gap-3">
      <h1 className="mr-auto text-xl font-semibold text-text">{"" + tr("审批意见模板") + ""}</h1>
      <Button variant="secondary" disabled={!category || !!busy} onClick={() => void perform("载入备件模板", async () => {
            const result = await opinionApi.starter(category);
            await reload();
            toast.ok(result.created.length ? `已载入 ${result.created.length} 份草稿；新子类默认停用，核对条件并启用子类后再发布模板` : "备件模板已存在，未覆盖现有内容");
        })}>{"" + tr("载入备件模板") + ""}</Button>
    </div>
    {error && <p role="alert" className="mb-4 whitespace-pre-wrap rounded-md border border-danger/30 bg-danger-bg p-3 text-sm text-danger">{error}</p>}
    {busy && <BusyTimer busy prefix={`${busy}中 `} className="mb-4 text-sm text-text-2"/>}
    {!directory && !error && <p className="text-sm text-text-2">{"" + tr("正在加载模板配置…") + ""}</p>}
    <fieldset disabled={!!busy} className="min-w-0">
    <div className="grid items-start gap-5 xl:grid-cols-[270px_minmax(0,1fr)]">
      <aside className={`${panel} p-4`}>
        <label className="block text-sm text-text-2">{"" + tr("合同分类") + ""}<select aria-label={tr("合同分类")} className={input} value={category} onChange={async (e) => {
            const value = e.target.value;
            if (await canLeave()) {
                setCategory(value);
                chooseSubtype();
            }
        }}>{directory?.categories.map((c) => <option key={c.id} value={c.id}>{tr(c.name)}</option>)}</select></label>
        <div className="mb-2 mt-5 flex items-center justify-between"><h2 className="text-sm font-medium">{"" + tr("业务子类") + ""}</h2>
          <Button variant="ghost" size="sm" onClick={async () => { if (await canLeave())
        chooseSubtype(); }}><Plus size={14}/>{"" + tr("新建") + ""}</Button></div>
        <div className="space-y-1">{subtypes.map((s) => <button key={s.id} type="button" onClick={async () => { if (await canLeave())
            chooseSubtype(s); }} className={`w-full rounded-md px-3 py-2 text-left text-sm ${subtype?.id === s.id ? "bg-clay/15 text-clay" : "text-text-2 hover:bg-surface-2"}`}>
          {s.name}{!s.enabled && <span className="ml-2 text-xs text-text-3">{"" + tr("已停用") + ""}</span>}</button>)}</div>
        {!subtypes.length && <p className="mt-2 text-xs text-text-3">{"" + tr("此分类尚未配置业务子类。") + ""}</p>}
        <div className="mt-5 space-y-3 border-t border-border pt-4">
          <label className="block text-xs text-text-2">{"" + tr("子类名称") + ""}<input aria-label={tr("子类名称")} className={input} value={subform.name} onChange={(e) => setSubform({ ...subform, name: e.target.value })}/></label>
          <label className="block text-xs text-text-2">{"" + tr("适用条件") + ""}<textarea aria-label={tr("子类适用条件")} className={input} rows={5} value={subform.condition} onChange={(e) => setSubform({ ...subform, condition: e.target.value })}/></label>
          <label className="flex items-center gap-2 text-xs text-text-2"><input type="checkbox" checked={subform.enabled} onChange={(e) => setSubform({ ...subform, enabled: e.target.checked })}/>{"" + tr("启用子类") + ""}</label>
          <Button variant="secondary" size="sm" disabled={!subform.name.trim() || !subform.condition.trim()} onClick={() => void perform("保存子类", async () => {
            const saved = await opinionApi.subtype({ ...subform, category_id: category }, subtype);
            setSubtype(saved);
            await reload();
            toast.ok("子类条件已保存，新的匹配将使用此条件");
        })}>{"" + tr("保存子类条件") + ""}</Button>
        </div>
      </aside>
      <div className="min-w-0 space-y-5">
        <div className={`${panel} p-4`}>
          <div className="mb-3 flex flex-wrap items-center gap-3"><h2 className="mr-auto font-medium">{subtype ? trf("__0__ · 模板", [subtype.name]) : tr("先选择或创建业务子类")}</h2>
            <Button variant="secondary" size="sm" disabled={!subtype} onClick={async () => {
            if (!subtype || !(await canLeave()))
                return;
            resetEditor();
            setDraft({ name: "", body: "", fields: [], requirements: "", subtype_id: subtype.id, enabled: true });
            setDirty(true);
            setMakeDefault(true);
        }}><Plus size={14}/>{"" + tr("新建模板") + ""}</Button></div>
          <div className="flex flex-wrap gap-2">{templates.map((t) => <button key={t.id} type="button" onClick={async () => { if (await canLeave())
            openTemplate(t); }} className={`rounded-md border px-3 py-2 text-left text-sm ${current?.id === t.id ? "border-clay bg-clay/10" : "border-border hover:bg-surface-2"}`}>
            <span className="block font-medium">{t.name}</span><span className="mt-1 block text-xs text-text-3">
              {!t.enabled ? tr("已停用") : t.published_version ? trf("已发布第 __0__ 版", [t.published_version]) : tr("草稿")}{t.is_default && (" · " + tr("默认模板"))}</span></button>)}</div>
          {subtype && !templates.length && <p className="text-sm text-text-3">{"" + tr("尚无模板，可新建或载入备件模板后编辑。") + ""}</p>}
        </div>
        {draft && <>
          <div className={`${panel} overflow-hidden`}>
            <div className="flex flex-wrap items-center gap-3 border-b border-border-strong bg-surface-2 px-5 py-3">
              <h2 className="mr-auto text-sm font-medium">{"" + tr("编辑草稿") + " "}{dirty && <span className="ml-2 text-warning">{"" + tr("未保存") + ""}</span>}</h2>
              {current && <Button variant="ghost" size="sm" onClick={() => { setCurrent(undefined); edit({ name: `${draft.name}（副本）` }); setVersions([]); }}><ClipboardCopy size={14}/>{"" + tr("复制为新模板") + ""}</Button>}
              <Button variant="secondary" size="sm" onClick={() => void perform("保存草稿", async () => { await persist(); toast.ok("草稿已保存，已发布版本保持不变"); })}><Save size={14}/>{"" + tr("保存草稿") + ""}</Button>
            </div>
            <div className="space-y-5 p-5">
              <label className="block text-sm text-text-2">{"" + tr("模板名称") + ""}<input aria-label={tr("模板名称")} className={input} value={draft.name} onChange={(e) => edit({ name: e.target.value })}/></label>
              <label className="block text-sm text-text-2">{"" + tr("标准正文") + ""}<textarea ref={textarea} aria-label={tr("标准正文")} className={`${input} leading-7`} rows={7} value={draft.body} onChange={(e) => edit({ body: e.target.value })}/></label>
              <p className="text-xs text-text-3">{"" + tr("〔字段名称〕处填入合同信息，其余文字、标点与换行按此正文保留。") + ""}</p>
              <div className="flex flex-wrap items-center gap-2">{draft.fields.map((f) => <Button key={f.key} size="sm" variant="accent" disabled={!f.label} onClick={() => insert(f)}>{"" + tr("插入") + ""}{f.label || "字段"}</Button>)}</div>
              <div className="flex items-center justify-between"><h3 className="text-sm font-medium">{"" + tr("提取字段") + ""}</h3><Button variant="secondary" size="sm" onClick={() => edit({ fields: [...draft.fields, blankField()] })}><Plus size={14}/>{"" + tr("添加字段") + ""}</Button></div>
              {draft.fields.map((field, i) => <div key={field.key} className="space-y-3 rounded-md border border-border p-4" aria-label={trf("字段配置 __0__", [i + 1])}>
                <div className="grid gap-3 md:grid-cols-3">
                  <label className="text-xs text-text-2">{"" + tr("字段名称") + ""}<input aria-label={trf("字段__0__名称", [i + 1])} className={input} value={field.label} onChange={(e) => editField(i, { label: e.target.value })}/></label>
                  <label className="text-xs text-text-2">{"" + tr("字段类型") + ""}<select className={input} value={field.type} onChange={(e) => editField(i, { type: e.target.value as OpinionField["type"] })}>{Object.entries(TYPES).map(([k, label]) => <option key={k} value={k}>{label}</option>)}</select></label>
                  <label className="text-xs text-text-2">{"" + tr("数据来源") + ""}<select className={input} value={field.source} onChange={(e) => editField(i, { source: e.target.value })}><option value="extract">{"" + tr("从合同原文提取") + ""}</option>{directory?.sources.map((s) => <option key={s.key} value={s.key}>{tr(s.label)}{"" + tr("（已有合同字段）") + ""}</option>)}</select></label>
                </div>
                <label className="block text-xs text-text-2">{"" + tr("提取说明及起算条件") + ""}<textarea className={input} rows={2} value={field.hint} onChange={(e) => editField(i, { hint: e.target.value })}/></label>
                <div className="grid items-end gap-3 sm:grid-cols-2 lg:grid-cols-4">
                  <label className="text-xs text-text-2">{"" + tr("单位") + ""}<input className={input} value={field.unit} onChange={(e) => editField(i, { unit: e.target.value })}/></label>
                  <label className="text-xs text-text-2">{"" + tr("小数位") + ""}<select className={input} value={field.decimals ?? ""} onChange={(e) => editField(i, { decimals: e.target.value === "" ? null : Number(e.target.value) })}><option value="">{"" + tr("保留原精度") + ""}</option>{Array.from({ length: 9 }, (_, n) => <option key={n} value={n}>{n}{" " + tr("位") + ""}</option>)}</select></label>
                  <label className="text-xs text-text-2">{"" + tr("合同缺失时") + ""}<select className={input} value={field.on_missing} onChange={(e) => editField(i, { on_missing: e.target.value as OpinionField["on_missing"] })}><option value="confirm">{"" + tr("保留待确认标记") + ""}</option><option value="omit_paragraph">{"" + tr("省略该字段所在段落") + ""}</option></select></label>
                  <label className="flex min-h-10 items-center gap-2 text-xs text-text-2"><input type="checkbox" checked={field.include_unit} onChange={(e) => editField(i, { include_unit: e.target.checked })}/>{"" + tr("填入时附带单位") + ""}</label>
                </div>
                {field.type === "choice" && <label className="block text-xs text-text-2">{"" + tr("可选值（用顿号分隔）") + ""}<input className={input} value={field.choices.join("、")} onChange={(e) => editField(i, { choices: e.target.value.split("、").filter(Boolean) })}/></label>}
                <Button variant="ghost" size="sm" onClick={() => edit({ fields: draft.fields.filter((_, index) => index !== i), body: draft.body.split(`〔${field.label}〕`).join("") })}>{"" + tr("移除此字段") + ""}</Button>
              </div>)}
              <label className="block text-sm text-text-2">{"" + tr("固定表述的适用前提") + ""}<textarea aria-label={tr("模板适用前提")} className={input} rows={3} value={draft.requirements} onChange={(e) => edit({ requirements: e.target.value })}/></label>
              <label className="flex items-center gap-2 text-sm text-text-2"><input type="checkbox" checked={draft.enabled} onChange={(e) => edit({ enabled: e.target.checked })}/>{"" + tr("启用模板（停用保存后不再匹配）") + ""}</label>
            </div>
          </div>
          <div className={`${panel} p-5`}>
            <h2 className="mb-3 text-sm font-medium">{"" + tr("用合同试填") + ""}</h2>
            <div className="flex flex-wrap items-end gap-3"><label className="min-w-[220px] flex-1 text-xs text-text-2">{"" + tr("选择已接入合同") + ""}<select aria-label={tr("试填合同")} className={input} value={contractId} onChange={(e) => { setContractId(e.target.value); setPreview(null); }}><option value="">{"" + tr("请选择与模板同分类的合同") + ""}</option>{contracts.map((c) => <option key={c.contract_id} value={c.contract_id}>{c.filename ?? c.ctype ?? "未命名合同"} · {c.ctype}</option>)}</select></label>
              <Button variant="secondary" disabled={!contractId} onClick={() => void perform("合同试填", async () => { setPreview(await opinionApi.preview(storedDraft(draft), Number(contractId))); })}><Sparkles size={14}/>{"" + tr("试填草稿") + ""}</Button></div>
            <p className="mt-2 text-xs text-text-3">{"" + tr("试填使用当前草稿，不修改合同中已保存的意见。") + ""}</p>
            {preview && <div className="mt-4 space-y-3 border-t border-border pt-4" aria-label={tr("试填结果")}>
              <Badge tone={preview.state === "ready" ? "success" : "warning"}>{preview.status}</Badge>
              <p className="whitespace-pre-wrap text-sm leading-7" data-testid="template-preview">{preview.text}</p>
              <ul className="space-y-1 text-sm text-warning">{preview.missing.map((m, i) => <li key={i}>{businessReason(m)}</li>)}</ul>
              {preview.values?.map((v) => <details key={v.key} className="text-sm text-text-2"><summary className="cursor-pointer">{tr(v.label)}：{v.value || "待确认"}</summary><div className="mt-2 space-y-2">{v.evidence.map((q, i) => <blockquote key={i} className="border-l-2 border-border pl-3">{q}</blockquote>)}</div></details>)}
              <p className="text-xs text-text-3">{preview.model} · {((preview.duration_ms ?? 0) / 1000).toFixed(1)}{" " + tr("秒") + ""}</p>
            </div>}
          </div>
          <div className={`${panel} flex flex-wrap items-center gap-4 p-5`}>
            <label className="mr-auto flex items-center gap-2 text-sm text-text-2"><input type="checkbox" checked={makeDefault} onChange={(e) => setMakeDefault(e.target.checked)}/>{"" + tr("发布为此子类的默认模板") + ""}</label>
            <Button disabled={!draft.enabled || !subtype?.enabled} onClick={() => void perform("发布模板", async () => {
                const saved = await persist();
                const published = await opinionApi.publish(saved, makeDefault);
                await reload();
                openTemplate(published);
                toast.ok(`第 ${published.published_version} 版已发布；已有意见保留原版，重新生成时使用新版本`);
            })}>{"" + tr("发布新版本") + ""}</Button>
          </div>
          {current?.published_version && <details className={`${panel} p-5`} onToggle={(e) => {
                    if (e.currentTarget.open)
                        void opinionApi.versions(current.id).then(setVersions).catch((err) => setError(templateError(err)));
                }}><summary className="cursor-pointer text-sm font-medium">{"" + tr("已发布版本") + ""}</summary><div className="mt-4 space-y-4">{versions.map((v) => <div key={v.version} className="border-t border-border pt-3">
            <p className="text-xs text-text-3">{"" + tr("第") + " "}{v.version}{" " + tr("版 ·") + " "}{formatBeijingTime(v.published_at, true)} · {v.published_by}</p><p className="mt-2 whitespace-pre-wrap text-sm leading-7">{editorBody(v)}</p>
            <Button size="sm" variant="ghost" className="mt-2" onClick={async () => { if (await canLeave()) {
                    edit({ name: v.name, body: editorBody(v), fields: structuredClone(v.fields), requirements: v.requirements });
                } }}>{"" + tr("载入为编辑草稿") + ""}</Button>
          </div>)}</div></details>}
        </>}
      </div>
    </div>
    </fieldset>
  </section>;
}
