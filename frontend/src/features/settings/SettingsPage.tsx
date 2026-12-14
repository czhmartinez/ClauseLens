import {tr, trf} from "@/locale/language";
import { useEffect, useState, type ReactNode } from "react";
import { Check, Pencil, X } from "lucide-react";
import { api, ApiError, BASE } from "@/lib/api";
import { Button } from "@/components/ui/Button";
import { Skeleton } from "@/components/ui/feedback";
import { Hint } from "@/components/ui/Hint";
import { Input } from "@/components/ui/Input";
import { Select } from "@/components/ui/Select";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import { confirmDialog } from "@/components/ui/ConfirmDialog";
import { contractTypeItems } from "@/lib/contractTypes";
import type { AppSettings, AppSettingsPatch, FormCtypeRow, FormFieldRow, FormFieldView, ProviderInfo, ProviderPatch } from "@/lib/types";
import { useOcrStore } from "@/store/ocrStore";
import { useFeatureStore } from "@/store/featureStore";
import { useSettingsStore } from "@/store/settingsStore";
/* provider 三档（provider_override 表）与运行时开关（app_setting 表）都可改，管理员限定，
 * 保存即生效；**环境变量仍是默认值**，没覆盖过的项照旧走 env。
 * 历史：2026-09-02 去状态化时整页改只读（理由是热改要落盘、得挂 PVC），09-08 改回来 ——
 * 走 PG 不落盘，那条理由不成立；接了 AI 网关和法宝之后，端点和开关都得能当场试。
 * COMPLIANT_TIER 例外，仍只认环境变量：涉密发去哪一档是红线2 的信任锚。 */
/* ── 三设计系统形状/深 shade 映射（clauselens 分支 = 改造前原类名原值，像素级一致） ── */
const CARD_RADIUS: Record<DesignSystem, string> = { apple: "rounded-lg" };
const INNER_RADIUS: Record<DesignSystem, string> = { apple: "rounded-md" };
const ACCENT: Record<DesignSystem, string> = { apple: "" };
const WARNING_DEEP: Record<DesignSystem, string> = { apple: "text-warning-700" };
const SUCCESS_DEEP: Record<DesignSystem, string> = { apple: "text-success-700" };
/* 卡片容器：border-strong/bg-surface 桥接已覆写；shadow-sm 与 --theme-shadow-sm 的 clauselens 值逐字相同 */
function cardCls(ds: DesignSystem): string {
    return `border border-border-strong bg-surface p-5 shadow-[var(--theme-shadow-sm)] ${CARD_RADIUS[ds]}`;
}
export function SettingsPage() {
    const { providers, loading, err, load, appSettings, loadApp } = useSettingsStore();
    const ds = useDesignSystem();
    const [tab, setTab] = useState<"providers" | "agent" | "compliance" | "parsing" | "upstream" | "yonyou" | "features">("providers");
    useEffect(() => {
        if (providers.length === 0)
            void load();
        if (!appSettings)
            void loadApp();
    }, [providers.length, load, appSettings, loadApp]);
    const TABS: {
        key: typeof tab;
        label: string;
    }[] = [
        { key: "providers", label: "模型端点" },
        { key: "agent", label: "智能体与检索" },
        { key: "compliance", label: "合规与数据" },
        { key: "parsing", label: "识别与解析" },
        { key: "upstream", label: "上游系统接入" },
        ...(appSettings?.legacy_upstream_adapter_enabled ? [{ key: "yonyou" as const, label: "旧版表单适配" }] : []),
        { key: "features", label: "功能可见性" },
    ];
    return (<section className="mx-auto min-w-0 max-w-3xl pb-10 [overflow-wrap:anywhere]">
      <div className="mb-1 font-mono text-[12px] uppercase tracking-widest text-clay">{"" + tr("系统设置") + ""}</div>
      <h1 className="font-serif text-2xl text-text">{"" + tr("模型 / API 配置") + ""}</h1>
      <p className="mt-2 text-sm text-text-2">
        <b>{"" + tr("provider 三档与运行时开关都可以在本页改") + ""}</b>{"" + tr("（管理员；改动落库，保存即生效，重启与多副本都在， 环境变量仍是默认值），provider 还可测试连通。 涉密 / 海外敏感只走合规端点（是哪一档由") + " "}<code className="font-mono text-[12px]">COMPLIANT_TIER</code>{" " + tr("决定，") + "        "}<b>{"" + tr("本页改不了") + ""}</b>{"" + tr("——它是红线2 的信任锚，只认部署配置）；本地档为手动备选，不进自动降级。仅管理员可见。") + "      "}</p>

      {/* 页内分 tab：设置项增多后按类型归类，避免单页平铺过长 */}
      <div className="mt-5 flex flex-wrap gap-1 border-b border-border">
        {TABS.map((t) => (<button key={t.key} type="button" onClick={() => setTab(t.key)} className={`px-4 py-2 text-sm font-medium transition-colors border-b-2 -mb-px ${tab === t.key
                ? "border-[var(--theme-primary)] text-text"
                : "border-transparent text-text-3 hover:text-text-2"}`}>
            {tr(t.label)}
          </button>))}
      </div>

      {loading && <div className="mt-6 max-w-xl"><Skeleton lines={4}/></div>}
      {err && (<div className={`mt-6 border border-danger-line bg-[color:color-mix(in_srgb,var(--theme-danger-bg)_50%,transparent)] px-3 py-2 text-sm text-danger ${INNER_RADIUS[ds]}`}>{err}</div>)}

      {tab === "providers" && (<div className="mt-6 space-y-5">
          {providers.map((p) => <ProviderCard key={p.tier} p={p}/>)}
        </div>)}
      {tab === "agent" && appSettings && <AgentSettingsCard s={appSettings}/>}
      {tab === "compliance" && (<>
          <ComplianceCard />
          <GroupEntityCard />
        </>)}
      {tab === "features" && <FeatureVisibilityCard />}
      {tab === "upstream" && <UpstreamCard />}
      {tab === "yonyou" && appSettings?.legacy_upstream_adapter_enabled && (<>
          <FormCtypeCard />
          <FormFieldCard />
        </>)}
      {tab === "parsing" && (<>
          <ParsingCard />
          <OcrTierCard />
        </>)}
    </section>);
}
function UpstreamCard() {
    const ds = useDesignSystem();
    const endpoints = [
        ["GET", "/integration/v1/capabilities", "查询支持的文件类型、审批字段和声明版本"],
        ["POST", "/integration/v1/contracts", "登记合同及审批字段"],
        ["POST", "/contracts/{id}/attachments", "补充附件"],
        ["POST", "/review/{id}/internal", "显式触发内规审查"],
        ["GET", "/review/{review_id}", "读取已生成的审查结果"],
    ];
    return (<section className={`mt-6 ${cardCls(ds)}`} aria-label={tr("通用接入 API")}>
        <h2 className="text-base font-semibold text-text">{tr("通用接入 API")}</h2>
        <p className="mt-2 text-sm text-text-2">{tr("OA、ERP 或合同管理系统可按统一结构提交合同文字或文件、来源单号及审批字段，不需要厂商专用参数。")}</p>
        <ul className="mt-4 space-y-2">
            {endpoints.map(([method, path, description]) => (<li key={path} className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-border py-2">
                <code className="max-w-full text-xs text-clay">{method} {path}</code>
                <span className="text-xs text-text-2">{tr(description)}</span>
            </li>))}
        </ul>
        <p className="mt-3 text-xs text-text-3">{tr("通过本系统 Bearer 令牌鉴权。同一来源及版本可安全重试；接入不会自动启动审查或回写上游。")}</p>
        <a href={`${BASE.replace(/\/$/, "")}/docs`} target="_blank" rel="noreferrer" className="mt-3 inline-flex font-medium text-clay hover:underline">{tr("查看 OpenAPI 文档")} ↗</a>
    </section>);
}
// 本机 OCR 档位（纯前端、localStorage，与上方 admin 全局 ocr_enabled 开关正交）。
// 默认 server 零下载；浏览器档首次需下载模型到本机 IndexedDB（图像不出浏览器，红线2）。
function OcrTierCard() {
    const tier = useOcrStore((s) => s.tier);
    const setTier = useOcrStore((s) => s.setTier);
    const [cached, setCached] = useState<Record<string, boolean>>({});
    const [meta, setMeta] = useState<Record<string, {
        label: string;
        desc: string;
        bytes: number;
    }>>({});
    const ds = useDesignSystem();
    useEffect(() => {
        let alive = true;
        import("@/lib/ocr/loader").then(async (m) => {
            if (!alive)
                return;
            setMeta(m.OCR_TIER_META as unknown as Record<string, {
                label: string;
                desc: string;
                bytes: number;
            }>);
            const [small, tiny] = await Promise.all([
                m.isBrowserModelCached("browser_small"),
                m.isBrowserModelCached("browser_tiny"),
            ]);
            if (alive)
                setCached({ browser_small: small, browser_tiny: tiny });
        }).catch(() => { });
        return () => { alive = false; };
    }, [tier]);
    return (<div className={`mt-6 ${cardCls(ds)}`}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="font-mono text-[13px] uppercase tracking-widest text-clay">ocr</span>
        <span className="text-sm font-medium text-text">{"" + tr("扫描件 OCR 档位") + ""}</span>
        <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[11px] text-text-3">{"" + tr("仅本机生效") + ""}</span>
      </div>
      <p className="mb-3 text-xs text-text-2">{"" + tr("扫描件 PDF（无文字层）的文字识别方式。") + ""}<b>{"" + tr("默认「服务端」零下载") + ""}</b>{"" + tr("；浏览器档模型下载到本机后离线识别、 图像不出浏览器（红线2）。仅在选择浏览器档且上传扫描件、模型未下载时才会提示下载——平时不下载任何模型。") + "      "}</p>
      <div className="space-y-2">
        {(["server", "browser_small", "browser_tiny"] as const).map((t) => {
            const m = meta[t];
            const state = t === "server" ? "零下载" : cached[t] ? "已就绪" : `需下载 ${m ? (m.bytes / 1e6).toFixed(1) : "?"}MB`;
            return (<label key={t} className={`flex cursor-pointer items-start gap-3 border px-3 py-2.5 ${INNER_RADIUS[ds]} ${tier === t ? "border-clay bg-[color:color-mix(in_srgb,var(--theme-primary-soft)_30%,transparent)]" : "border-border hover:border-border-strong"}`}>
              <input type="radio" name="ocr-tier" className={`mt-1 ${ACCENT[ds]}`} checked={tier === t} onChange={() => setTier(t)}/>
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-center gap-2 text-sm font-medium text-text">
                  {m?.label ?? t}
                  <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${t === "server" || cached[t] ? "bg-success-bg text-success" : `bg-warning-bg ${WARNING_DEEP[ds]}`}`}>{state}</span>
                </span>
                <span className="mt-0.5 block text-xs leading-snug text-text-3">{m?.desc}</span>
              </span>
            </label>);
        })}
      </div>
    </div>);
}
// 保存开关并闪「已保存」（开关卡共用的提交助手）
function useSaveSwitch() {
    const { saveApp, savingApp } = useSettingsStore();
    const [savedTick, setSavedTick] = useState(false);
    async function onChange(body: AppSettingsPatch) {
        const ok = await saveApp(body);
        if (ok) {
            setSavedTick(true);
            setTimeout(() => setSavedTick(false), 1500);
        }
    }
    return { onChange, savingApp, savedTick };
}
function SavedTick({ show }: {
    show: boolean;
}) {
    if (!show)
        return null;
    return <span className="inline-flex items-center gap-1 text-xs text-success"><Check size={12} strokeWidth={2.5} aria-hidden/>{"" + tr("已保存") + ""}</span>;
}
// 合规审计日志导出行：一键下载 CSV（含哈希链未篡改结论），导出动作本身留痕审计。
function AuditExportRow() {
    const [busy, setBusy] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const [done, setDone] = useState(false);
    async function onExport() {
        setBusy(true);
        setErr(null);
        setDone(false);
        try {
            await api.downloadAuditLog();
            setDone(true);
            setTimeout(() => setDone(false), 2500);
        }
        catch (e) {
            setErr(e instanceof ApiError && e.status === 403 ? "仅管理员可导出审计日志" : "导出失败，请稍后重试");
        }
        finally {
            setBusy(false);
        }
    }
    return (<div className="mt-4 flex flex-wrap items-center gap-3 border-t border-border pt-4">
      <Button variant="secondary" onClick={() => void onExport()} disabled={busy}>
        {busy ? tr("导出中…") : done ? <><Check size={14} strokeWidth={2.5} aria-hidden/>{"" + tr("已下载") + ""}</> : tr("导出审计日志（CSV）")}
      </Button>
      <span className="text-xs text-text-3">{"" + tr("含全部合规处理留痕与哈希链「未篡改」结论，可交审计方核对；导出动作本身会记入审计。") + "      "}</span>
      {err && <span className="text-xs text-danger">{err}</span>}
    </div>);
}
// 合规与数据：敏感识别三层（L0/L1/L2）+ 识别模型下载 + 对抗复核。
// 页内只讲三层在「脱敏」与「合规管控」上各自管什么，不展开实现细节。
function ComplianceCard() {
    const { appSettings } = useSettingsStore();
    const { onChange, savingApp, savedTick } = useSaveSwitch();
    const ds = useDesignSystem();
    if (!appSettings)
        return null;
    return (<div className={`mt-6 ${cardCls(ds)}`}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="font-mono text-[13px] uppercase tracking-widest text-clay">compliance</span>
        <span className="text-sm font-medium text-text">{"" + tr("合规与数据 · 敏感识别分层") + ""}</span>
        <SavedTick show={savedTick}/>
      </div>
      <p className="mb-3 text-xs text-text-2">{"" + tr("数据分级路由、涉密合规端点、录入事先声明为系统硬约束（红线1/2），在代码层强制，此处不可改。 下方三层敏感识别只决定「识别得多不多」，不改变「涉密不出境」这一底线。") + "      "}</p>

      <div className="mb-4 space-y-2">
        <div className={`flex gap-3 border border-border bg-surface-2 px-3 py-2 text-xs ${INNER_RADIUS[ds]}`}>
          <span className="shrink-0 font-mono font-medium text-clay">L0</span>
          <div className="text-text-2">
            <span className="font-medium text-text">{"" + tr("规则识别（始终开启）") + ""}</span>{"" + tr("——识别格式确定的信息 （信用代码、银行账号、金额、手机号、身份证号、密级字样）。") + "            "}<span className="text-text-3">{"" + tr("脱敏：外发前的唯一确定性拦截，凡外发必过这层；合规管控：所有审查判定结论只由这层做出，可解释、可复核。") + ""}</span>
          </div>
        </div>
        <div className={`flex gap-3 border border-border bg-surface-2 px-3 py-2 text-xs ${INNER_RADIUS[ds]}`}>
          <span className="shrink-0 font-mono font-medium text-clay">L1</span>
          <div className="text-text-2">
            <span className="font-medium text-text">{"" + tr("实体识别（本地模型）") + ""}</span>{"" + tr("——补规则漏掉的\"裸\"信息： 不带头衔的人名、不带\"有限公司\"等后缀的机构名、地名。") + "            "}<span className="text-text-3">{"" + tr("脱敏：让外发脱敏更彻底（人名/对手方识别更全）；合规管控：只提示，不做判定。") + ""}</span>
          </div>
        </div>
        <div className={`flex gap-3 border border-border bg-surface-2 px-3 py-2 text-xs ${INNER_RADIUS[ds]}`}>
          <span className="shrink-0 font-mono font-medium text-clay">L2</span>
          <div className="text-text-2">
            <span className="font-medium text-text">{"" + tr("语义研判（本地模型）") + ""}</span>{"" + tr("——对规则和实体都拿不准的文本， 整体判断它\"读起来像不像涉密/敏感\"。") + "            "}<span className="text-text-3">{"" + tr("脱敏：不直接脱敏；合规管控：当研判比所选敏感度更严时提醒人工\"建议升档\"，绝不自动放行或降档。") + ""}</span>
          </div>
        </div>
        <p className="text-xs leading-snug text-text-3">{"" + tr("三层均为本地处理、敏感数据不出境；模型只负责\"识别得更全/给提醒\"，最终判定与放行永远由确定性规则和人做出。") + "        "}</p>
      </div>

      <div className="grid grid-cols-2 gap-3">
        <Field label={tr("实体识别（L1）")}>
          <label className="flex items-center gap-2 py-2 text-sm text-text-2">
            <input type="checkbox" className={ACCENT[ds]} checked={appSettings.ner_enabled ?? true} disabled={savingApp} onChange={(e) => void onChange({ ner_enabled: e.target.checked })}/>{"" + tr("启用 · 外发脱敏更彻底（本地，不出境）") + "          "}</label>
        </Field>
        <Field label={tr("语义研判（L2）")}>
          <label className="flex items-center gap-2 py-2 text-sm text-text-2">
            <input type="checkbox" className={ACCENT[ds]} checked={appSettings.semantic_gate_enabled ?? true} disabled={savingApp} onChange={(e) => void onChange({ semantic_gate_enabled: e.target.checked })}/>{"" + tr("启用 · 灰色地带提醒升档（本地，不出境）") + "          "}</label>
        </Field>
        <Field label={tr("识别模型下载")} wide>
          <label className="flex items-center gap-2 py-2 text-sm text-text-2">
            <input type="checkbox" className={ACCENT[ds]} checked={appSettings.ner_model_download ?? false} disabled={savingApp} onChange={(e) => void onChange({ ner_model_download: e.target.checked })}/>{"" + tr("允许下载识别模型到本机（默认关=只用已缓存模型，未缓存自动回退规则识别；开启后首次使用才下载，约 776MB。生产内网建议保持关）") + "          "}</label>
        </Field>
        <Field label={tr("对抗复核 adversarial_review")} wide>
          <label className="flex items-center gap-2 py-2 text-sm text-text-2">
            <input type="checkbox" className={ACCENT[ds]} checked={appSettings.adversarial_review ?? false} disabled={savingApp} onChange={(e) => void onChange({ adversarial_review: e.target.checked })}/>{"" + tr("启用（默认关；开启后审查页可对常法发现显式触发 挑战者质疑+漏报猎人+代码仲裁，涉密走合规端点）") + "          "}</label>
        </Field>
      </div>

      {/* 合规审计日志导出（CSV，含哈希链未篡改结论）；导出动作本身留痕 */}
      <AuditExportRow />
    </div>);
}
// 集团主体名录（R-03）：合同主体名称含任一关键字即视为我方集团主体——据此判定我方是买方还是卖方、
// 按收付款角色核对主体字段、校验合同类型方向。改动保存后新审查立即生效。
function GroupEntityCard() {
    const { appSettings, saveApp, savingApp } = useSettingsStore();
    const ds = useDesignSystem();
    const saved = appSettings?.group_entity_keywords ?? [];
    const [draft, setDraft] = useState<string[]>(saved);
    const [input, setInput] = useState("");
    const [inputErr, setInputErr] = useState<string | null>(null);
    const [savedTick, setSavedTick] = useState(false);
    const savedKey = saved.join("\u0000");
    useEffect(() => { setDraft(saved); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [savedKey]);
    if (!appSettings)
        return null;
    const dirty = draft.join("\u0000") !== savedKey;
    function add() {
        const v = input.trim();
        if (!v) {
            setInputErr("请输入关键字");
            return;
        }
        if (v.length > 30) {
            setInputErr("单个关键字不超过 30 字");
            return;
        }
        if (draft.includes(v)) {
            setInputErr("该关键字已在名录中");
            return;
        }
        setDraft([...draft, v]);
        setInput("");
        setInputErr(null);
    }
    async function save() {
        const ok = await saveApp({ group_entity_keywords: draft });
        if (ok) {
            setSavedTick(true);
            setTimeout(() => setSavedTick(false), 1500);
        }
    }
    return (<div className={`mt-6 ${cardCls(ds)}`}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="font-mono text-[13px] uppercase tracking-widest text-clay">group</span>
        <span className="text-sm font-medium text-text">{"" + tr("集团主体名录") + ""}</span>
        <SavedTick show={savedTick}/>
      </div>
      <p className="mb-3 text-xs text-text-2">{"" + tr("合同主体名称含下列任一关键字，即视为我方集团主体。系统据此判断我方是买方还是卖方（甲方/乙方不代表买卖方向）、 按收付款角色核对主体字段、提醒合同类型是否选错；双方都命中时按集团内部关联交易处理。") + "      "}</p>
      <div className="mb-3 flex flex-wrap gap-2">
        {draft.length === 0 && <span className="text-xs text-text-3">{"" + tr("名录为空，保存时至少保留 1 个关键字。") + ""}</span>}
        {draft.map((k) => (<span key={k} className={`inline-flex items-center gap-1 border border-border-strong bg-surface-2 px-2 py-1 text-sm text-text ${INNER_RADIUS[ds]}`}>
            {k}
            <button type="button" aria-label={trf("移除 __0__", [k])} disabled={savingApp} onClick={() => setDraft(draft.filter((x) => x !== k))} className="text-text-3 hover:text-danger disabled:opacity-50"><X size={13} aria-hidden/></button>
          </span>))}
      </div>
      <div className="flex flex-wrap items-start gap-2">
        <div className="min-w-[14rem] flex-1">
          <Input value={input} placeholder={tr("输入集团主体名称中的关键字，如：本组织")} error={inputErr} disabled={savingApp} onChange={(e) => { setInput(e.target.value); setInputErr(null); }} onKeyDown={(e) => { if (e.key === "Enter") {
        e.preventDefault();
        add();
    } }}/>
        </div>
        <Button variant="secondary" onClick={add} disabled={savingApp}>{"" + tr("添加") + ""}</Button>
        <Button variant="primary" onClick={() => void save()} disabled={!dirty || savingApp || draft.length === 0}>
          {savingApp ? tr("保存中…") : tr("保存名录")}
        </Button>
        {dirty && <Button variant="ghost" onClick={() => { setDraft(saved); setInputErr(null); }} disabled={savingApp}>{"" + tr("放弃修改") + ""}</Button>}
      </div>
    </div>);
}
// 友空间审批单模板 → 合同类型：从表单按钮进来时按模板预选类型（用户仍可改）；没配的模板解析后按内容判定。
function FormCtypeCard() {
    const ds = useDesignSystem();
    const [rows, setRows] = useState<FormCtypeRow[] | null>(null);
    const [name, setName] = useState("");
    const [pkBo, setPkBo] = useState("");
    const [ctype, setCtype] = useState("");
    const [busy, setBusy] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const [savedTick, setSavedTick] = useState(false);
    useEffect(() => {
        api.listFormCtypes().then(setRows).catch((e) => setErr(e instanceof ApiError ? e.message : String(e)));
    }, []);
    async function run(op: () => Promise<FormCtypeRow[]>, after?: () => void) {
        setBusy(true);
        setErr(null);
        try {
            setRows(await op());
            after?.();
            setSavedTick(true);
            setTimeout(() => setSavedTick(false), 1500);
        }
        catch (e) {
            setErr(e instanceof ApiError ? e.message : String(e));
        }
        finally {
            setBusy(false);
        }
    }
    function save() {
        if (!name.trim() || !pkBo.trim() || !ctype) {
            setErr("审批单名称、模板编号、合同类型都要填");
            return;
        }
        void run(() => api.putFormCtype(pkBo.trim(), name.trim(), ctype), () => { setName(""); setPkBo(""); setCtype(""); });
    }
    async function remove(r: FormCtypeRow) {
        const ok = await confirmDialog({ title: "删除对照", message: `删除「${r.form_name}」的类型对照后，从该审批单进来需手动选择合同类型。`, confirmLabel: "删除", danger: true });
        if (ok)
            void run(() => api.deleteFormCtype(r.pk_bo));
    }
    const editing = rows?.some((r) => r.pk_bo === pkBo.trim()) ?? false;
    return (<div className={`mt-6 ${cardCls(ds)}`}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="font-mono text-[13px] uppercase tracking-widest text-clay">forms</span>
        <span className="text-sm font-medium text-text">{"" + tr("审批单 → 合同类型") + ""}</span>
        <SavedTick show={savedTick}/>
      </div>
      <p className="mb-3 text-xs text-text-2">{"" + tr("从友空间审批单点「AI审核」进入时，按下表预选合同类型，使用者仍可改选；表中没有的审批单，解析后按合同内容判定类型。 模板编号是跳转地址中") + " "}<code className="font-mono text-[12px]">pk_bo=</code>{" " + tr("后面的编号，同一种审批单的所有单据相同。") + "      "}</p>
      {err && <div className="mb-3 text-sm text-danger">{err}</div>}
      {rows === null && !err && <Skeleton lines={2}/>}
      {rows && rows.length === 0 && <div className="mb-3 text-xs text-text-3">{"" + tr("暂无对照。") + ""}</div>}
      {rows && rows.length > 0 && (<table className="mb-4 w-full text-sm">
          <thead>
            <tr className="border-b border-border text-left text-xs text-text-3">
              <th className="py-1.5 pr-3 font-normal">{"" + tr("审批单") + ""}</th>
              <th className="py-1.5 pr-3 font-normal">{"" + tr("合同类型") + ""}</th>
              <th className="py-1.5 pr-3 font-normal">{"" + tr("模板编号") + ""}</th>
              <th className="py-1.5 font-normal"/>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (<tr key={r.pk_bo} className="border-b border-border last:border-0">
                <td className="py-2 pr-3 text-text">{r.form_name}</td>
                <td className="py-2 pr-3 text-text">{tr(r.ctype)}</td>
                <td className="py-2 pr-3 font-mono text-[12px] text-text-3">{r.pk_bo}</td>
                <td className="whitespace-nowrap py-2 text-right">
                  <button type="button" disabled={busy} aria-label={trf("编辑 __0__", [r.form_name])} onClick={() => { setName(r.form_name); setPkBo(r.pk_bo); setCtype(r.ctype); setErr(null); }} className="mr-2 text-text-3 hover:text-text disabled:opacity-50"><Pencil size={14} aria-hidden/></button>
                  <button type="button" disabled={busy} aria-label={trf("删除 __0__", [r.form_name])} onClick={() => void remove(r)} className="text-text-3 hover:text-danger disabled:opacity-50"><X size={14} aria-hidden/></button>
                </td>
              </tr>))}
          </tbody>
        </table>)}
      <div className="grid min-w-0 gap-2 sm:grid-cols-2">
        <Input value={name} placeholder={tr("审批单名称，如：备件采购合同审批单（标准件）")} disabled={busy} onChange={(e) => { setName(e.target.value); setErr(null); }}/>
        <Input value={pkBo} placeholder={tr("模板编号（pk_bo）")} disabled={busy} className="font-mono" onChange={(e) => { setPkBo(e.target.value); setErr(null); }}/>
        <Select value={ctype} onChange={(v) => { setCtype(v); setErr(null); }} disabled={busy} options={contractTypeItems("请选择合同类型")} aria-label={tr("合同类型")}/>
        <div className="flex gap-2">
          <Button variant="primary" onClick={save} disabled={busy}>{busy ? tr("保存中…") : editing ? tr("保存修改") : tr("添加对照")}</Button>
          {(name || pkBo || ctype) && (<Button variant="ghost" disabled={busy} onClick={() => { setName(""); setPkBo(""); setCtype(""); setErr(null); }}>{"" + tr("清空") + ""}</Button>)}
        </div>
      </div>
    </div>);
}
// 友空间表单字段 → 三方对齐用途：接入表单时按下表取值，与合同、附件逐条对齐。字段编码按完整编码对照（同前缀可能是不同字段）。
function FormFieldCard() {
    const ds = useDesignSystem();
    const [view, setView] = useState<FormFieldView | null>(null);
    const [code, setCode] = useState("");
    const [name, setName] = useState("");
    const [role, setRole] = useState("");
    const [matchValue, setMatchValue] = useState("");
    const [busy, setBusy] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const [savedTick, setSavedTick] = useState(false);
    useEffect(() => {
        api.listFormFields().then(setView).catch((e) => setErr(e instanceof ApiError ? e.message : String(e)));
    }, []);
    const roleLabel = (key: string) => {
        const r = view?.roles.find((x) => x.key === key);
        return r ? `${r.rule} ${tr(r.label)}`.trim() : key;
    };
    const isFlag = (key: string) => view?.roles.find((x) => x.key === key)?.flag ?? false;
    function clear() { setCode(""); setName(""); setRole(""); setMatchValue(""); setErr(null); }
    async function run(op: () => Promise<FormFieldView>, after?: () => void) {
        setBusy(true);
        setErr(null);
        try {
            setView(await op());
            after?.();
            setSavedTick(true);
            setTimeout(() => setSavedTick(false), 1500);
        }
        catch (e) {
            setErr(e instanceof ApiError ? e.message : String(e));
        }
        finally {
            setBusy(false);
        }
    }
    function save() {
        if (!code.trim() || !name.trim() || !role) {
            setErr("字段编码、字段名称、对齐用途都要填");
            return;
        }
        if (isFlag(role) && !matchValue.trim()) {
            setErr("请填写表示「是」的取值（下拉框存的是选项编码）");
            return;
        }
        void run(() => api.putFormField(code.trim(), name.trim(), role, isFlag(role) ? matchValue.trim() : undefined), clear);
    }
    async function remove(r: FormFieldRow) {
        const ok = await confirmDialog({ title: "删除字段对照", message: `删除「${r.field_name}」后，此后接入的表单不再取这个字段参与三方对齐。`, confirmLabel: "删除", danger: true });
        if (ok)
            void run(() => api.deleteFormField(r.column_code));
    }
    const rows = view?.items ?? null;
    const editing = rows?.some((r) => r.column_code === code.trim()) ?? false;
    return (<div className={`mt-6 ${cardCls(ds)}`}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="font-mono text-[13px] uppercase tracking-widest text-clay">fields</span>
        <span className="text-sm font-medium text-text">{"" + tr("表单字段 → 三方对齐") + ""}</span>
        <SavedTick show={savedTick}/>
      </div>
      <p className="mb-3 text-xs text-text-2">{"" + tr("从友空间表单接入合同时，按下表取表单字段的值，与合同正文、定标单等附件逐条对齐。参照档案类字段（如供应商）自动取名称； 组织类字段只存编号，请改用表单里带出名称的字段（如「合同公司名称」）。「是否使用制式范本」取到「是」时， 按正文自动选制式模板比对；下拉框存的是选项编码，需填表示「是」的那个编码。修改只影响此后接入的表单。") + "      "}</p>
      {err && <div className="mb-3 text-sm text-danger">{err}</div>}
      {rows === null && !err && <Skeleton lines={2}/>}
      {rows && rows.length === 0 && <div className="mb-3 text-xs text-text-3">{"" + tr("暂无对照，表单接入的合同不会出三方对齐结果。") + ""}</div>}
      {rows && rows.length > 0 && (<table className="mb-4 w-full text-sm">
          <thead>
            <tr className="border-b border-border text-left text-xs text-text-3">
              <th className="py-1.5 pr-3 font-normal">{"" + tr("表单字段") + ""}</th>
              <th className="py-1.5 pr-3 font-normal">{"" + tr("对齐用途") + ""}</th>
              <th className="py-1.5 pr-3 font-normal">{"" + tr("字段编码") + ""}</th>
              <th className="py-1.5 font-normal"/>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (<tr key={r.column_code} className="border-b border-border last:border-0">
                <td className="py-2 pr-3 text-text">{r.field_name}</td>
                <td className="py-2 pr-3 text-text">
                  {roleLabel(r.role)}
                  {r.match_value && <div className="font-mono text-[11px] text-text-3">{"" + tr("「是」=") + " "}{r.match_value}</div>}
                </td>
                <td className="py-2 pr-3 font-mono text-[12px] text-text-3">{r.column_code}</td>
                <td className="whitespace-nowrap py-2 text-right">
                  <button type="button" disabled={busy} aria-label={trf("编辑 __0__", [r.field_name])} onClick={() => { setCode(r.column_code); setName(r.field_name); setRole(r.role); setMatchValue(r.match_value ?? ""); setErr(null); }} className="mr-2 text-text-3 hover:text-text disabled:opacity-50"><Pencil size={14} aria-hidden/></button>
                  <button type="button" disabled={busy} aria-label={trf("删除 __0__", [r.field_name])} onClick={() => void remove(r)} className="text-text-3 hover:text-danger disabled:opacity-50"><X size={14} aria-hidden/></button>
                </td>
              </tr>))}
          </tbody>
        </table>)}
      <div className="grid min-w-0 gap-2 sm:grid-cols-2">
        <Input value={name} placeholder={tr("表单字段名称，如：供应商名称")} disabled={busy} onChange={(e) => { setName(e.target.value); setErr(null); }}/>
        <Input value={code} placeholder={tr("字段编码，如 supplier_name")} disabled={busy} className="font-mono" onChange={(e) => { setCode(e.target.value); setErr(null); }}/>
        <Select value={role} onChange={(v) => { setRole(v); setErr(null); }} disabled={busy} aria-label={tr("对齐用途")} options={[{ value: "", label: "请选择对齐用途" },
            ...(view?.roles ?? []).map((r) => ({ value: r.key, label: `${r.rule} ${tr(r.label)}`.trim() }))]}/>
        {isFlag(role) && (<Input value={matchValue} placeholder={tr("表示「是」的取值（选项编码）")} disabled={busy} className="font-mono" onChange={(e) => { setMatchValue(e.target.value); setErr(null); }}/>)}
        <div className="flex gap-2">
          <Button variant="primary" onClick={save} disabled={busy}>{busy ? tr("保存中…") : editing ? tr("保存修改") : tr("添加对照")}</Button>
          {(code || name || role || matchValue) && <Button variant="ghost" disabled={busy} onClick={clear}>{"" + tr("清空") + ""}</Button>}
        </div>
      </div>
    </div>);
}
// 识别与解析：图片 OCR / 文本修复（本地推理，涉密零出境）
function ParsingCard() {
    const { appSettings } = useSettingsStore();
    const { onChange, savingApp, savedTick } = useSaveSwitch();
    const ds = useDesignSystem();
    if (!appSettings)
        return null;
    return (<div className={`mt-6 ${cardCls(ds)}`}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="font-mono text-[13px] uppercase tracking-widest text-clay">parsing</span>
        <span className="text-sm font-medium text-text">{"" + tr("识别与解析") + ""}</span>
        <SavedTick show={savedTick}/>
      </div>
      <p className="mb-3 text-xs text-text-2">{"" + tr("文档文字识别与修复（本地处理，涉密不出境；识别结果仅供人工核对，不参与判定）。") + "      "}</p>
      <div className="grid grid-cols-2 gap-3">
        <Field label={tr("图片 OCR ocr_enabled")}>
          <label className="flex items-center gap-2 py-2 text-sm text-text-2">
            <input type="checkbox" className={ACCENT[ds]} checked={appSettings.ocr_enabled} disabled={savingApp} onChange={(e) => void onChange({ ocr_enabled: e.target.checked })}/>{"" + tr("启用（导入 docx 图片 · 本地 OCR 识别、不出境；未装 rapidocr 自动降级）") + "          "}</label>
        </Field>
        <Field label={tr("文本修复 text_repair_enabled")}>
          <label className="flex items-center gap-2 py-2 text-sm text-text-2">
            <input type="checkbox" className={ACCENT[ds]} checked={appSettings.text_repair_enabled ?? true} disabled={savingApp} onChange={(e) => void onChange({ text_repair_enabled: e.target.checked })}/>{"" + tr("启用（内容解析同轮修复 OCR/错别字 · 修复点 exact 校验可核对；数字/日期类须人工确认后才应用）") + "          "}</label>
        </Field>
        <Field label={tr("正文重构 text_restructure_enabled")}>
          <label className="flex items-center gap-2 py-2 text-sm text-text-2">
            <input type="checkbox" className={ACCENT[ds]} checked={appSettings.text_restructure_enabled ?? true} disabled={savingApp} onChange={(e) => void onChange({ text_restructure_enabled: e.target.checked })}/>{"" + tr("启用（PDF 分栏/表格把句子拆断、段落交错时，AI 只还原顺序与断句 · 字符构成校验不过即回退原文）") + "          "}</label>
        </Field>
      </div>
    </div>);
}
// 功能可见性（三档）：入口显隐 + 接口拦截；白名单与红线守护在后端 api/features.py。
function FeatureVisibilityCard() {
    const { appSettings } = useSettingsStore();
    const { onChange, savingApp, savedTick } = useSaveSwitch();
    const ds = useDesignSystem();
    const refreshFlags = useFeatureStore((s) => s.load);
    if (!appSettings?.features)
        return null;
    const labels = appSettings.feature_state_label ?? {};
    const states = appSettings.feature_states ?? ["all", "staff", "off"];
    async function change(key: string, value: string) {
        await onChange({ [key]: value } as AppSettingsPatch);
        // 让侧栏/⌘K 立刻跟上（管理员自己也在用这套开关）
        await refreshFlags(true);
    }
    return (<div className={`mt-6 ${cardCls(ds)}`}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="font-mono text-[13px] uppercase tracking-widest text-clay">features</span>
        <span className="inline-flex items-center gap-1 text-sm font-medium text-text">{"" + tr("功能可见性") + "          "}<Hint text={tr("这里只控制业务功能的入口与接口，绝不改变审查结论。涉密合规端点、外发脱敏、确定性执行器与审计留痕都是代码层硬约束，不受本页开关影响。")} termKey="功能可见性" label={tr("开关边界说明")}/>
        </span>
        <SavedTick show={savedTick}/>
      </div>
      <p className="mb-3 text-xs text-text-2">{tr("三档：全员可用、仅内部岗（管理员／法务／财务）、关闭。关闭会隐藏入口并阻止相关 API 请求，不删除已有数据；重新启用即可恢复。")}</p>

      <div className="space-y-2">
        {Object.entries(appSettings.features).map(([key, f]) => (<div key={key} className={`flex flex-wrap items-center gap-3 border border-border bg-surface-2 px-3 py-2 ${INNER_RADIUS[ds]}`}>
            <div className="min-w-0 flex-1">
              <div className="text-sm font-medium text-text">{tr(f.label)}</div>
              <div className="text-xs text-text-3">{tr(f.desc)}</div>
            </div>
            <Select value={f.state} disabled={savingApp} aria-label={trf("__0__可见性", [tr(f.label)])} onChange={(v) => void change(key, v)} options={states.map((s) => ({ value: s, label: labels[s] ?? s }))}/>
          </div>))}
      </div>
      <p className="mt-3 text-xs leading-snug text-text-3">{"" + tr("保存即生效：本页入口立即更新，其他已登录用户刷新页面后生效。") + "      "}</p>
    </div>);
}
/* 界面上可改的开关。env 名一并显示：部署里配的是同一个键，出问题时两边对得上。
 * 后端的可改名单（core/app_settings.OVERRIDABLE）是这份的超集——company_verify /
 * multimodal 这两个要额外端点或密钥才有意义，只留 API 可配，不摆到界面上误导人。
 * 图片 OCR 在「识别与解析」页、对抗复核在「合规与数据」页，各只出现一处。 */
const TOGGLES: {
    key: keyof AppSettings;
    env: string;
    label: string;
    note: string;
}[] = [
    { key: "law_search_enabled", env: "LAW_SEARCH_ENABLED", label: "联网查法条", note: "仅一般国内合同 · 走海外搜索引擎；内网出不了公网，保持关" },
    { key: "pkulaw_enabled", env: "PKULAW_ENABLED", label: "北大法宝", note: "境内权威法规+判例检索 · 经 AI 网关调用；token 配在网关 MCP「pkulaw」上" },
    { key: "agent_internal", env: "AGENT_INTERNAL", label: "内规走编排", note: "默认关=直连提速（无工具编排纯增延迟）" },
    { key: "agent_legal", env: "AGENT_LEGAL", label: "常法走编排", note: "默认关=直连提速；agent 工具引用无法并入 grounding 依据" },
    { key: "case_search_enabled", env: "CASE_SEARCH_ENABLED", label: "判例检索", note: "仅一般国内 · 参考判例，非 grounding 依据" },
];
function OnOff({ on, ds }: {
    on: boolean;
    ds: DesignSystem;
}) {
    return (<span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${on ? `bg-success-bg ${SUCCESS_DEEP[ds]}` : "bg-surface-2 text-text-3"}`}>
      {on ? tr("开") : tr("关")}
    </span>);
}
/** 这一项是界面上改过的（区别于"来自部署配置"）—— 排查线上行为时得能一眼分清。
 *  底色用 surface-2 而不是 bg-info-bg：后者在 tailwind 配置里没定义，写了会静默变透明
 *  （P-D 那批"被引用但未定义 = 样式塌"的同款坑）。 */
function OverriddenTag({ on }: {
    on: boolean;
}) {
    if (!on)
        return null;
    return <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[11px] text-info">{"" + tr("已在本页改过") + ""}</span>;
}
/* 运行时开关：可改（管理员）。2026-09-02 曾整层改只读（配置只认环境变量），09-08 恢复 ——
 * 法宝刚接上、agent 编排开关本身就是为了对比效果做的，每试一次都要改 deploy 仓 + 滚动重启，
 * 等于不试。保存即生效（本副本立刻；其他副本在它的下一个请求跟上）。
 * COMPLIANT_TIER 仍只读：涉密发去哪一档是红线2 的信任锚，不该能在网页上点两下改掉。 */
function AgentSettingsCard({ s }: {
    s: AppSettings;
}) {
    const ds = useDesignSystem();
    const { saveApp, savingApp } = useSettingsStore();
    const overridden = new Set(s.overridden ?? []);
    const [mode, setMode] = useState(s.agent_mode);
    const modeDirty = mode !== s.agent_mode;
    // 开关是"点一下就存"：它们是布尔量、后端立刻生效，多一步"保存"按钮只会让人以为点了没用。
    // agent_mode 是下拉，改完再点确认（选错枚举会让下一次审查直接抛，值得一次确认）。
    const toggle = (key: keyof AppSettings, next: boolean) => void saveApp({ [key]: next });
    return (<div className={`mt-6 ${cardCls(ds)}`}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="font-mono text-[13px] uppercase tracking-widest text-clay">agent</span>
        <span className="inline-flex items-center gap-1 text-sm font-medium text-text">{"" + tr("智能体编排 / 运行时开关") + "          "}<Hint text={tr("涉密合同的 LLM 调用只走合规端点——这是路由层硬约束，开关改不掉；联网查法条对涉密仍然禁用。")} termKey="合规端点" label={tr("合规红线说明")}/>
        </span>
        <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[11px] text-text-3">
          {savingApp ? tr("保存中…") : tr("点开关即保存 · 立即生效")}
        </span>
      </div>
      <p className="mb-3 text-xs text-text-2">{"" + tr("编排开启后，起草 / 副驾的 LLM 子任务改走智能体（可主动联网查法条）；内规与常法默认直连提速。 确定性执行器、内规、grounding、涉密合规端点守护全不变。 环境变量是默认值，这里改的存进库、重启与多副本都在。") + "      "}</p>

      {/* 红线2 的那颗螺丝：涉密/海外敏感/含商业秘密发去哪一档，只由 COMPLIANT_TIER 决定。
            此前界面上完全看不到 —— 管理员核对不了，也没法向法务交代"涉密到底发给谁"。 */}
      {s.compliant_endpoint && (<div className={`mb-3 border border-border bg-surface-2 px-3 py-2 text-sm ${INNER_RADIUS[ds]}`}>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-[12px] text-text-3">COMPLIANT_TIER</span>
            <span className="font-medium text-text">{s.compliant_tier}</span>
            <span className="text-text-2">{s.compliant_endpoint.model || tr("（未配置模型）")}</span>
            <span className="font-mono text-[12px] text-text-3">{s.compliant_endpoint.base_url || tr("（未配置地址）")}</span>
            {s.compliant_endpoint.is_external
                ? <span className="rounded bg-warning-bg px-1.5 py-0.5 text-[11px] text-warning">{"" + tr("外部端点") + ""}</span>
                : <span className="rounded bg-success-bg px-1.5 py-0.5 text-[11px] text-success">{"" + tr("本地/内网") + ""}</span>}
            {!s.compliant_endpoint.has_key && s.compliant_endpoint.is_external && (<span className="rounded bg-danger-bg px-1.5 py-0.5 text-[11px] text-danger">{"" + tr("未配密钥") + ""}</span>)}
          </div>
          <p className="mt-1 text-xs text-text-2">{tr("涉密、海外敏感及含商业秘密的合同仅通过此端点调用模型，不允许降级，其他外部端点会被阻止。COMPLIANT_TIER 只能通过环境变量修改。")}</p>
        </div>)}

      <div className={`mb-3 flex flex-wrap items-center gap-2 border border-border bg-surface-2 px-3 py-2 text-sm ${INNER_RADIUS[ds]}`}>
        <span className="font-mono text-[12px] text-text-3">AGENT_MODE</span>
        <Select value={mode} onChange={setMode} disabled={savingApp} size="sm" aria-label={tr("编排模式")} options={s.agent_modes.map((m) => ({ value: m, label: s.agent_mode_label[m] ?? m }))}/>
        {/* 下拉不即时保存：选到没配端点的 SDK 会让下一次审查直接抛（get_agent_backend 刻意
            不静默降级），值得一次显式确认。 */}
        {modeDirty && (<>
            <Button onClick={async () => { if (!(await saveApp({ agent_mode: mode })))
            setMode(s.agent_mode); }} disabled={savingApp}>{savingApp ? tr("保存中…") : tr("应用")}</Button>
            <Button variant="secondary" onClick={() => setMode(s.agent_mode)} disabled={savingApp}>{"" + tr("取消") + ""}</Button>
          </>)}
        <OverriddenTag on={overridden.has("agent_mode")}/>
      </div>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {TOGGLES.map((t) => (<label key={t.key} className={`flex items-start gap-2 border border-border px-3 py-2 ${INNER_RADIUS[ds]} ${savingApp ? "opacity-60" : "cursor-pointer"}`}>
            <input type="checkbox" className={`mt-1 ${ACCENT[ds]}`} checked={Boolean(s[t.key])} disabled={savingApp} onChange={(e) => toggle(t.key, e.target.checked)}/>
            <span className="min-w-0 flex-1">
              <span className="flex flex-wrap items-center gap-2 text-sm text-text">
                {tr(t.label)}<OnOff on={Boolean(s[t.key])} ds={ds}/>
                <span className="font-mono text-[11px] text-text-3">{t.env}</span>
                <OverriddenTag on={overridden.has(String(t.key))}/>
              </span>
              <span className="mt-0.5 block text-xs leading-snug text-text-3">{tr(t.note)}</span>
            </span>
          </label>))}
      </div>

      {s.agent_mode === "claude_sdk" && (<div className={`mt-2 border border-warning-line bg-[color:color-mix(in_srgb,var(--theme-warning-bg)_40%,transparent)] px-3 py-2 text-xs text-warning ${INNER_RADIUS[ds]}`}>{"" + tr("claude_sdk 需把 provider 配成 Anthropic Messages 协议端点（DeepSeek/OpenRouter 原生；OpenAI 格式如 LM Studio 须 LiteLLM 转）。") + "        "}</div>)}

      {(s.pkulaw_enabled && s.pkulaw_via_gateway === false) && (<div className={`mt-2 border border-warning-line bg-[color:color-mix(in_srgb,var(--theme-warning-bg)_40%,transparent)] px-3 py-2 text-xs text-warning ${INNER_RADIUS[ds]}`}>{"" + tr("北大法宝已启用，但没有档位勾「经 AI 网关取 key」——检索会如实降级说明，不会报错中断。法宝 token 配在网关 MCP 服务 pkulaw 上，本页不持有。") + "        "}</div>)}

      {s.agent_circuit && (<div className={`mt-2 flex flex-wrap items-center gap-2 border border-border bg-surface-2 px-3 py-2 text-xs text-text-2 ${INNER_RADIUS[ds]}`}>
          <span className="font-medium text-text">{"" + tr("熔断器") + ""}</span>
          {/* 每副本各算各的（业界惯例）：多副本时这里显示的是**你这次请求落到的那个 pod**。 */}
          <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[11px] text-text-3">{"" + tr("本副本") + ""}</span>
          <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${s.agent_circuit.state === "closed" ? `bg-success-bg ${SUCCESS_DEEP[ds]}`
                : s.agent_circuit.state === "open" ? "bg-danger-bg text-danger"
                    : `bg-warning-bg ${WARNING_DEEP[ds]}`}`}>
            {s.agent_circuit.state === "closed" ? tr("正常")
                : s.agent_circuit.state === "open" ? tr("熔断中 · 已回退确定性路径")
                    : tr("半开试探")}
          </span>
          <span>{"" + tr("近") + " "}{s.agent_circuit.window_calls}{" " + tr("次调用 · 失败") + " "}{s.agent_circuit.window_failures}</span>
          <span>{"" + tr("累计熔断") + " "}{s.agent_circuit.trip_total}{" " + tr("次") + ""}</span>
          <span className="text-text-3">{"" + tr("阈值：连续失败 ≥") + ""}{s.agent_circuit.thresholds.consecutive_failures}{" " + tr("或失败率 ≥") + ""}{Math.round(s.agent_circuit.thresholds.failure_rate * 100)}%（≥{s.agent_circuit.thresholds.min_calls}{" " + tr("次）→ 熔断") + " "}{s.agent_circuit.thresholds.recovery_seconds}{"" + tr("s，审查/起草自动回退确定性路径不中断") + "          "}</span>
        </div>)}
    </div>);
}
function Row({ k, v, mono }: {
    k: string;
    v: string;
    mono?: boolean;
}) {
    return (<div className="min-w-0">
      <div className="mb-0.5 text-xs text-text-2">{k}</div>
      <div className={`truncate text-sm text-text ${mono ? "font-mono text-[13px]" : ""}`} title={v}>{v || <span className="text-text-3">{"" + tr("未配置") + ""}</span>}</div>
    </div>);
}
type Draft = {
    base_url: string;
    model: string;
    api_style: string;
    api_key: string;
    timeout_seconds: string;
    max_retries: string;
    no_cache: boolean;
    enabled: boolean;
    use_gateway_key: boolean;
};
const toDraft = (p: ProviderInfo): Draft => ({
    base_url: p.base_url, model: p.model, api_style: p.api_style, api_key: "",
    timeout_seconds: String(p.timeout_seconds), max_retries: String(p.max_retries),
    no_cache: p.no_cache, enabled: p.enabled, use_gateway_key: p.use_gateway_key,
});
/** 只送真改过的字段：照抄一遍生效值会把本来来自环境变量的项静默钉成覆盖。 */
function diff(p: ProviderInfo, d: Draft): ProviderPatch {
    const patch: ProviderPatch = {};
    if (d.base_url !== p.base_url)
        patch.base_url = d.base_url;
    if (d.model !== p.model)
        patch.model = d.model;
    if (d.api_style !== p.api_style)
        patch.api_style = d.api_style;
    if (d.api_key.trim())
        patch.api_key = d.api_key.trim(); // 空 = 不改（界面只拿得到尾号）
    if (Number(d.timeout_seconds) !== p.timeout_seconds)
        patch.timeout_seconds = Number(d.timeout_seconds);
    if (Number(d.max_retries) !== p.max_retries)
        patch.max_retries = Number(d.max_retries);
    if (d.no_cache !== p.no_cache)
        patch.no_cache = d.no_cache;
    if (d.enabled !== p.enabled)
        patch.enabled = d.enabled;
    if (d.use_gateway_key !== p.use_gateway_key)
        patch.use_gateway_key = d.use_gateway_key;
    return patch;
}
const CLEAR_ALL: ProviderPatch = {
    base_url: null, model: null, api_key: null, api_style: null, timeout_seconds: null,
    max_retries: null, no_cache: null, enabled: null, use_gateway_key: null,
};
function Check_({ label, note, checked, onChange, disabled }: {
    label: string;
    note?: string;
    checked: boolean;
    disabled?: boolean;
    onChange: (v: boolean) => void;
}) {
    const ds = useDesignSystem();
    return (<label className={`flex items-start gap-2 text-sm ${disabled ? "opacity-50" : "cursor-pointer"}`}>
      <input type="checkbox" className={`mt-0.5 ${ACCENT[ds]}`} checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)}/>
      <span className="min-w-0">
        <span className="text-text">{label}</span>
        {note && <span className="mt-0.5 block text-xs leading-snug text-text-3">{note}</span>}
      </span>
    </label>);
}
function ProviderCard({ p }: {
    p: ProviderInfo;
}) {
    const { test, testing, testResult, save, saving } = useSettingsStore();
    const result = testResult[p.tier];
    const ds = useDesignSystem();
    const busyTest = testing === p.tier;
    const busySave = saving === p.tier;
    const ENV = `${p.tier.toUpperCase()}_PROVIDER__`;
    const [draft, setDraft] = useState<Draft | null>(null);
    const set = (patch: Partial<Draft>) => setDraft((d) => (d ? { ...d, ...patch } : d));
    const over = (field: string) => (p.overridden.includes(field) ? " · 已覆盖" : "");
    return (<div className={cardCls(ds)}>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <span className="font-mono text-[13px] uppercase tracking-widest text-clay">{p.tier}</span>
        <span className="text-sm font-medium text-text">{tr(p.label)}</span>
        <span className={`rounded-full border px-2 py-0.5 text-[12px] ${p.is_external ? "border-warning-line bg-warning-bg text-warning" : "border-success-line bg-success-bg text-success"}`}>
          {p.is_external ? tr("外部端点") : tr("本地 · 不出境")}
        </span>
        {!p.enabled && (<span className="rounded-full border border-danger-line bg-danger-bg px-2 py-0.5 text-[12px] text-danger">{"" + tr("已停用") + ""}</span>)}
        {p.use_gateway_key && (<span className="rounded-full border border-border-strong bg-surface-2 px-2 py-0.5 text-[12px] text-text-2">{"" + tr("key 按登录用户取") + ""}</span>)}
        {p.overridden.length > 0 && (<span className="rounded-full border border-border-strong bg-surface-2 px-2 py-0.5 text-[12px] text-text-2" title={trf("覆盖了：__0__", [p.overridden.join("、")])}>
            {p.overridden.length}{" " + tr("项已覆盖环境变量") + "          "}</span>)}
        {p.locked_external && <span className="text-[12px] text-text-3">{"" + tr("· is_external 锁定 false（红线2）") + ""}</span>}
      </div>

      {!draft ? (<div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="sm:col-span-2"><Row k={`Base URL · ${ENV}BASE_URL${over("base_url")}`} v={p.base_url} mono/></div>
          <Row k={trf("模型 · __0__", [ENV+"MODEL"+over("model")])} v={p.model} mono/>
          <Row k={trf("接口形态 · __0__", [ENV+"API_STYLE"+over("api_style")])} v={p.api_style} mono/>
          <Row k={`API Key · ${ENV}API_KEY${over("api_key")}`} v={p.use_gateway_key ? "由 AI 网关按登录用户下发" : (p.has_key ? `已设置 ${p.key_hint}` : "")} mono/>
          <Row k={trf("超时 / 重试 · __0__", [ENV+"TIMEOUT_SECONDS / MAX_RETRIES"])} v={trf("__0__s / __1__ 次", [p.timeout_seconds,p.max_retries])}/>
        </div>) : (<div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className="sm:col-span-2">
            <span className="mb-0.5 block text-xs text-text-2">Base URL · {ENV}BASE_URL</span>
            <Input value={draft.base_url} onChange={(e) => set({ base_url: e.target.value })} className="font-mono text-[13px]" placeholder="http://127.0.0.1:4000/v1"/>
          </label>
          <label>
            <span className="mb-0.5 block text-xs text-text-2">{"" + tr("模型 ·") + " "}{ENV}MODEL</span>
            <Input value={draft.model} onChange={(e) => set({ model: e.target.value })} className="font-mono text-[13px]"/>
          </label>
          <label>
            <span className="mb-0.5 block text-xs text-text-2">{"" + tr("接口形态 ·") + " "}{ENV}API_STYLE</span>
            <Select value={draft.api_style} onChange={(v) => set({ api_style: v })} aria-label={tr("接口形态")} options={[
                { value: "chat", label: "chat · /chat/completions（DeepSeek/Ollama 等）" },
                { value: "responses", label: "responses · /v1/responses（gpt-5.x / 部分 Azure）" },
                { value: "anthropic", label: "anthropic · /v1/messages（Claude / DeepSeek-anthropic 等）" },
            ]}/>
          </label>
          <label className="sm:col-span-2">
            <span className="mb-0.5 block text-xs text-text-2">
              API Key · {ENV}API_KEY{draft.use_gateway_key ? tr("（走网关时由后端按人取，这里填了也不会用）") : tr("（留空 = 不改）")}
            </span>
            <Input type="password" autoComplete="new-password" value={draft.api_key} disabled={draft.use_gateway_key} onChange={(e) => set({ api_key: e.target.value })} className="font-mono text-[13px]" placeholder={p.has_key ? trf("已设置 __0__", [p.key_hint]) : tr("未配置")}/>
          </label>
          <label>
            <span className="mb-0.5 block text-xs text-text-2">{"" + tr("超时（秒）") + ""}</span>
            <Input type="number" min={1} max={3600} value={draft.timeout_seconds} onChange={(e) => set({ timeout_seconds: e.target.value })}/>
          </label>
          <label>
            <span className="mb-0.5 block text-xs text-text-2">{"" + tr("重试次数") + ""}</span>
            <Input type="number" min={0} max={10} value={draft.max_retries} onChange={(e) => set({ max_retries: e.target.value })}/>
          </label>
          <div className="sm:col-span-2 space-y-2 border-t border-border pt-3">
            <Check_ label={tr("启用这一档")} checked={draft.enabled} onChange={(v) => set({ enabled: v })} note="停用后：一般国内沿 domestic→frontier→local 降级；敏感档停用直接报错（红线2 不降级）。"/>
            <Check_ label={tr("经 AI 网关取 key（按登录用户计额度）")} checked={draft.use_gateway_key} onChange={(v) => set({ use_gateway_key: v, api_key: v ? "" : draft.api_key })} note="开了之后 key 由后端向用户中心按当前登录用户要，上面填的那把不再参与。只对指向网关的档开。"/>
            <Check_ label={tr("绕开网关响应缓存（no_cache）")} checked={draft.no_cache} onChange={(v) => set({ no_cache: v })} note="经网关时开：不然“重新执行”会拿回上次答案，对抗复核也失去独立判断。直连端点别开，未知字段会 400。"/>
          </div>
        </div>)}

      <div className="mt-4 flex flex-wrap items-center gap-3">
        {!draft ? (<>
            <Button variant="secondary" onClick={() => setDraft(toDraft(p))}>
              <Pencil size={13} strokeWidth={2} aria-hidden/>{" " + tr("修改") + "            "}</Button>
            <Button variant="secondary" onClick={() => test(p.tier)} disabled={busyTest}>
              {busyTest ? tr("测试中…") : tr("测试连接")}
            </Button>
          </>) : (<>
            <Button onClick={async () => {
                const patch = diff(p, draft);
                if (Object.keys(patch).length === 0) {
                    setDraft(null);
                    return;
                }
                if (await save(p.tier, patch))
                    setDraft(null);
            }} disabled={busySave}>{busySave ? tr("保存中…") : tr("保存")}</Button>
            <Button variant="secondary" onClick={() => setDraft(null)} disabled={busySave}>{"" + tr("取消") + ""}</Button>
            {p.overridden.length > 0 && (<Button variant="secondary" disabled={busySave} onClick={async () => {
                    if (!window.confirm(`把「${p.label}」全部改回环境变量的值？`))
                        return;
                    if (await save(p.tier, CLEAR_ALL))
                        setDraft(null);
                }}>{"" + tr("恢复环境变量默认") + ""}</Button>)}
          </>)}
        {result && !draft && (<span className={`inline-flex items-center gap-1 rounded-md border px-2.5 py-1 text-xs ${result.ok ? "border-success-line bg-success-bg text-success" : "border-danger-line bg-danger-bg text-danger"}`} title={`${result.how ? result.how + " · " : ""}${result.detail}`}>
            {result.ok ? <Check size={12} strokeWidth={2.5} aria-hidden/> : <X size={12} strokeWidth={2.5} aria-hidden/>}
            {result.ok ? tr("连通") : tr("不通")}：{result.detail.slice(0, 80)}
          </span>)}
      </div>
    </div>);
}
function Field({ label, wide, children }: {
    label: string;
    wide?: boolean;
    children: ReactNode;
}) {
    return (<div className={wide ? "col-span-2" : ""}>
      <label className="mb-1 block text-xs text-text-2">{label}</label>
      {children}
    </div>);
}
