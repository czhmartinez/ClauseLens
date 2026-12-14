import {tr, trf} from "@/locale/language";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { BizContextItem, SigningDeadline } from "@/lib/api";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import { Hint } from "@/components/ui/Hint";
import { toast } from "@/components/ui/feedback";
import { DatePicker } from "@/components/ui/DatePicker";
/* 签约上下文卡（反馈 4 背景 + 反馈 2 时间节点）：业务方声明的签约背景与签约截止，
   注入 LLM 判定 prompt 供权衡。边界明示：确定性规则（价税勾稽等）不受影响（红线1）。
   内存态随合同水合、不落浏览器持久存储；每条服务端落审计哈希链（创建人留名）。 */
const BOX_R: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
// 预置背景维度（反馈 1：降低输入门槛，一键填充常见商业背景）。
const PRESET_CONTEXTS = ["对方为集团战略客户", "对方处于垄断/稀缺供应地位", "集团担保或关联方", "长期历史合作关系", "价格已多轮商务谈判锁定"];
export function BusinessContextCard({ contractId, businessContext, defaultCollapsed = false, onChanged, onUpdated, }: {
    contractId: number;
    businessContext?: BizContextItem[];
    defaultCollapsed?: boolean;
    onChanged?: () => void; // 追加/删除后回调（审查页引导「重新执行」）
    onUpdated?: (items: BizContextItem[]) => void;
}) {
    const ds = useDesignSystem();
    const [items, setItems] = useState<BizContextItem[]>(businessContext ?? []);
    const [deadline, setDeadline] = useState<SigningDeadline | null>(null);
    const [dlDate, setDlDate] = useState("");
    const [text, setText] = useState("");
    const [busy, setBusy] = useState(false);
    const [loaded, setLoaded] = useState(false);
    const [collapsed, setCollapsed] = useState(defaultCollapsed);
    useEffect(() => {
        if (businessContext && businessContext.length > 0 && !loaded) {
            setItems(businessContext);
        }
    }, [businessContext, loaded]);
    useEffect(() => {
        let alive = true;
        api.getContractContext(contractId)
            .then((r) => {
            if (!alive)
                return;
            const next = r.business_context || [];
            setItems(next);
            onUpdated?.(next);
            setDeadline(r.signing_deadline ?? null);
            setDlDate(r.signing_deadline?.date ?? "");
            setLoaded(true);
        })
            .catch(() => { if (alive)
            setLoaded(true); });
        return () => { alive = false; };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [contractId]);
    async function add(preset?: string) {
        const t = (preset ?? text).trim();
        if (!t || busy)
            return;
        setBusy(true);
        try {
            const r = await api.addContractContext(contractId, t);
            setItems((prev) => {
                const next = [...prev, r.item];
                onUpdated?.(next);
                return next;
            });
            if (!preset)
                setText("");
            toast.ok("已添加签约背景（下次审查生效，可在审查中随时追加）");
            onChanged?.();
        }
        catch {
            toast.danger("添加失败，请检查后端是否在线。");
        }
        finally {
            setBusy(false);
        }
    }
    async function remove(item: BizContextItem) {
        if (busy)
            return;
        setBusy(true);
        try {
            await api.deleteContractContext(contractId, item.id);
            setItems((prev) => {
                const next = prev.filter((x) => x.id !== item.id);
                onUpdated?.(next);
                return next;
            });
            onChanged?.();
        }
        catch {
            toast.danger("删除失败（仅本人添加的）。");
        }
        finally {
            setBusy(false);
        }
    }
    async function saveDeadline() {
        if (busy)
            return;
        setBusy(true);
        try {
            const r = await api.setContractDeadline(contractId, { date: dlDate.trim() });
            setDeadline(r.signing_deadline);
            if (r.signing_deadline)
                toast.ok("已设置签约截止（注入 AI 审查参考）");
            else
                toast.ok("已清除签约截止");
            onChanged?.();
        }
        catch {
            toast.danger("设置失败（日期格式须为 YYYY-MM-DD）。");
        }
        finally {
            setBusy(false);
        }
    }
    const daysLeft = deadline?.days_left;
    const deadlineTone = daysLeft == null ? "text-text-3"
        : daysLeft < 0 ? "text-danger" : daysLeft <= 7 ? "text-warning" : "text-text-2";
    return (<div className={`${BOX_R[ds]} border border-border bg-surface px-3 py-2`}>
      <div className="flex flex-wrap items-center gap-1.5 text-xs font-medium text-text-2">
        <span>{"" + tr("签约上下文") + ""}</span>
        <Hint termKey="签约背景" side="bottom" text={tr("业务方声明的签约背景与签约截止，会注入 AI 判断供权衡（背景可软化严重度、时效影响处理建议的优先级）；价税勾稽等确定性规则不受影响。每条留痕可追溯。")}/>
        {items.length > 0 ? (<span className="text-text-3">（{items.length}{" " + tr("条背景）") + ""}</span>) : (<span className="font-normal text-text-3">{"" + tr("选填 · 可补充商业背景或签约截止日期") + ""}</span>)}
        {deadline && daysLeft != null && (<span className={`text-[11px] font-medium ${deadlineTone}`}>
            · {daysLeft < 0 ? trf("已过截止 __0__ 天", [-daysLeft]) : trf("距截止 __0__ 天", [daysLeft])}
          </span>)}
        <button type="button" onClick={() => setCollapsed((c) => !c)} className="ml-auto text-xs font-normal text-clay hover:underline">
          {collapsed ? tr("展开补充 ▾") : tr("收起 ▴")}
        </button>
      </div>

      {!collapsed && (<>
          {/* 签约截止（反馈 2）：时间节点入背景 */}
          <div className="mt-1.5 flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-1.5 text-xs text-text-2">
              <span className="text-text-3">{"" + tr("须在") + ""}</span>
              <DatePicker value={dlDate} disabled={busy} onChange={setDlDate} aria-label={tr("签约截止日期")} className="rounded-[var(--theme-radius-sm)] border border-border bg-paper px-1.5 py-0.5 text-xs text-text"/>
              <span className="text-text-3">{"" + tr("前谈成") + ""}</span>
            </label>
            <button type="button" disabled={busy || !dlDate} onClick={() => void saveDeadline()} className="rounded-[var(--theme-radius-sm)] border border-border px-2 py-0.5 text-[11px] text-text-2 hover:text-[var(--theme-text)] disabled:opacity-50">
              {deadline ? tr("更新") : tr("设置")}
            </button>
            {deadline && (<button type="button" disabled={busy} onClick={() => { setDlDate(""); void api.setContractDeadline(contractId, { date: "" }).then((r) => { setDeadline(r.signing_deadline); onChanged?.(); }); }} className="text-[11px] text-text-3 hover:text-danger">{"" + tr("清除") + ""}</button>)}
            {deadline && daysLeft != null && (<span className={`text-[11px] font-medium ${deadlineTone}`}>
                {daysLeft < 0 ? trf("已过截止 __0__ 天", [-daysLeft]) : trf("距今 __0__ 天", [daysLeft])}
              </span>)}
          </div>

          {items.length > 0 && (<ul className="mt-1.5 space-y-1">
              {items.map((x) => (<li key={x.id} className="flex items-start gap-2 text-xs text-text-2">
                  <span className="mt-0.5 inline-block h-1 w-1 shrink-0 rounded-full bg-[var(--theme-primary)]"/>
                  <span className="min-w-0 flex-1">{x.text}</span>
                  <span className="shrink-0 text-text-3">{x.created_by ?? ""}</span>
                  <button type="button" disabled={busy} onClick={() => void remove(x)} className="shrink-0 text-text-3 hover:text-danger" title={tr("删除（仅本人或管理员）")}>×</button>
                </li>))}
            </ul>)}

          {/* 预置背景 chip（一键填充，降低输入门槛） */}
          <div className="mt-1.5 flex flex-wrap gap-1">
            {PRESET_CONTEXTS.filter((p) => !items.some((x) => x.text === p)).map((p) => (<button key={p} type="button" disabled={busy} onClick={() => void add(p)} className="rounded-full border border-dashed border-border px-2 py-0.5 text-[11px] text-text-3 hover:border-[var(--theme-primary)] hover:text-[var(--theme-primary)] disabled:opacity-50">
                + {p}
              </button>))}
          </div>

          <div className="mt-1.5 flex gap-1.5">
            <input value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter")
            void add(); }} placeholder={tr("补充其他签约背景（如：违约金已经谈判确认）…")} disabled={busy} className="min-w-0 flex-1 rounded-[var(--theme-radius-sm)] border border-border bg-paper px-2 py-1 text-xs text-text focus:outline-none focus:ring-1 focus:ring-[var(--theme-primary)]"/>
            <button type="button" disabled={busy || !text.trim()} onClick={() => void add()} className="shrink-0 rounded-[var(--theme-radius-sm)] bg-[var(--theme-primary)] px-2.5 py-1 text-xs font-medium text-[var(--theme-text-on-primary)] hover:bg-[var(--theme-primary-hover)] disabled:opacity-50">{"" + tr("添加") + "            "}</button>
          </div>
          {loaded && items.length === 0 && !deadline && (<div className="mt-1 text-xs text-text-3">{"" + tr("无背景/时效时按合同原文审查；添加后 AI 会在理由中点名依据。") + ""}</div>)}
        </>)}
    </div>);
}
