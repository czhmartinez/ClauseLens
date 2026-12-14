import { tr } from "@/locale/language";
import { useState } from "react";
import { api } from "@/lib/api";
import { toast } from "@/components/ui/feedback";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import { useReviewStore } from "@/store/reviewStore";
/* 按公司立场生成建议稿（反馈 8 步骤3）：对 playbook 已填立场的内规条目，显式点击调一次 LLM
   产出可直接套用的替换文本（成稿语言）。立场未填则按钮不出现（不编造 红线3）；涉密走合规端点（红线2）。 */
const BTN_R: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
export function PositionSuggestButton({ reviewId, ruleId, onApplied }: {
    reviewId: number;
    ruleId: string;
    onApplied?: (revisedText: string) => void; // 应用回调（暂留接口，接入应用队列时启用）
}) {
    const ds = useDesignSystem();
    const contractId = useReviewStore((s) => s.contractId);
    const [busy, setBusy] = useState(false);
    const [result, setResult] = useState<{
        revised_text: string;
        rationale: string;
        stance: string;
    } | null>(null);
    async function run() {
        if (busy || contractId == null)
            return;
        setBusy(true);
        try {
            const r = await api.positionSuggest(reviewId, { rule_id: ruleId, contract_id: contractId });
            setResult({ revised_text: r.revised_text, rationale: r.rationale, stance: r.stance });
        }
        catch (e: any) {
            const detail = (() => { try {
                return JSON.parse(e?.message ?? "")?.detail;
            }
            catch {
                return null;
            } })();
            if (e?.status === 409)
                toast.danger(detail ?? "该规则未设公司立场（playbook 未填）");
            else
                toast.danger(detail ?? "立场生成失败，请重试或转人工");
        }
        finally {
            setBusy(false);
        }
    }
    if (result) {
        return (<div className="rounded-[var(--theme-radius-md)] border border-[var(--theme-primary-soft)] bg-[color-mix(in_srgb,var(--theme-primary-soft)_25%,transparent)] px-3 py-2">
        <div className="flex items-center gap-2 text-[11px] font-medium text-[var(--theme-primary)]">
          <span>{"" + tr("按公司立场「") + ""}{result.stance}{"" + tr("」生成的建议稿") + ""}</span>
          <button onClick={() => setResult(null)} className="ml-auto text-text-3 hover:text-[var(--theme-text)]">{"" + tr("收起") + ""}</button>
        </div>
        <div className="mt-1 whitespace-pre-wrap text-[13px] leading-relaxed text-text">{result.revised_text}</div>
        <div className="mt-1 text-xs text-text-3">{result.rationale}</div>
        <button onClick={() => { onApplied?.(result.revised_text); toast.ok("已生成建议稿（请到「修改建议」页应用/导出）"); }} className={`mt-2 ${BTN_R[ds]} bg-[var(--theme-primary)] px-2.5 py-1 text-xs font-medium text-[var(--theme-text-on-primary)] hover:bg-[var(--theme-primary-hover)]`}>{"" + tr("用作建议稿") + "        "}</button>
      </div>);
    }
    return (<button onClick={() => void run()} disabled={busy || contractId == null} title={contractId == null ? tr("冷加载历史无合同上下文，暂不可用") : tr("按 playbook 立场生成可直接套用的替换文本（调一次模型）")} className={`inline-flex items-center gap-1 ${BTN_R[ds]} border border-[var(--theme-primary-soft)] bg-[color-mix(in_srgb,var(--theme-primary-soft)_20%,transparent)] px-2.5 py-1 text-xs font-medium text-[var(--theme-primary)] hover:bg-[color-mix(in_srgb,var(--theme-primary-soft)_45%,transparent)] disabled:opacity-50`}>
      {busy ? tr("生成中…") : tr("按公司立场生成建议稿")}
    </button>);
}
