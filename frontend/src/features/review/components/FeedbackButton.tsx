import { tr } from "@/locale/language";
import { useState } from "react";
import { createPortal } from "react-dom";
import { Button } from "@/components/ui/Button";
import { toast } from "@/components/ui/feedback";
import { api } from "@/lib/api";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import type { FeedbackKind } from "@/lib/types";
import { useAuthStore } from "@/store/authStore";
import { useModalRegistration } from "@/store/overlayStore";
/* P2.4 纠错按钮：法务在审查条目上点「纠错」→ 弹层填误判/漏判/改法 → 提交 → 可选沉淀为新规则。 */
const CAN_EDIT = new Set(["管理员", "法务", "财务"]);
// 弹层圆角分化：Gemini 24px，ChatGPT 16px（与 ui/Dialog 同口径），ClauseLens 原值 12px。
const MODAL_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-xl",
};
const KIND_LABEL: Record<FeedbackKind, string> = {
    false_positive: "误判（系统报错，实为合规）",
    missed: "漏判（系统未报，实有风险）",
    wrong_fix: "改法（建议不当，给正确修订）",
};
export function FeedbackButton({ reviewId, targetType, targetKey, targetName, systemOutput, onDone }: {
    reviewId: number;
    targetType: "internal_rule" | "legal_risk";
    targetKey: string;
    targetName: string;
    systemOutput?: string | null;
    onDone?: () => void;
}) {
    const role = useAuthStore((s) => s.user?.role ?? "");
    const ds = useDesignSystem();
    const [open, setOpen] = useState(false);
    const [kind, setKind] = useState<FeedbackKind>("wrong_fix");
    const [correction, setCorrection] = useState("");
    const [busy, setBusy] = useState(false);
    useModalRegistration(open);
    if (!CAN_EDIT.has(role))
        return null;
    async function submit() {
        if (!correction.trim()) {
            toast.danger("请填写纠错内容");
            return;
        }
        setBusy(true);
        try {
            const fb = await api.createFeedback({
                review_id: reviewId, target_type: targetType, target_key: targetKey,
                target_name: targetName, kind, system_output: systemOutput ?? null, correction: correction.trim(),
            });
            // 漏判/改法可直接沉淀为新规则（误判提示去规则后台改原规则）
            if (kind !== "false_positive") {
                try {
                    await api.crystallizeFeedback(fb.id);
                    toast.ok("已纠错并沉淀为新规则（待归口确认后启用）");
                }
                catch {
                    toast.ok("已纠错（沉淀待处理）");
                }
            }
            else {
                toast.ok("已记录误判（请到规则后台修订原规则）");
            }
            setOpen(false);
            setCorrection("");
            onDone?.();
        }
        catch {
            toast.danger("纠错提交失败（需法务/财务/管理员权限）");
        }
        finally {
            setBusy(false);
        }
    }
    return (<>
      <button type="button" onClick={(e) => { e.stopPropagation(); setOpen(true); }} className="ml-auto rounded border border-border px-2 py-0.5 text-[11px] text-text-3 hover:border-[var(--theme-primary)] hover:text-[var(--theme-primary)]" title={tr("纠错：标记误判/漏判/改法，沉淀为新规则")}>{"" + tr("纠错") + "      "}</button>
      {open && createPortal(<div className="fixed inset-0 z-modal flex items-center justify-center bg-black/30 p-4 backdrop-blur-sm" onClick={() => setOpen(false)} role="dialog" aria-modal="true" aria-label={tr("纠错")}>
          <div className={`w-full max-w-lg border border-border-strong bg-[var(--theme-elevated)] p-5 shadow-[var(--theme-shadow-lg)] ${MODAL_RADIUS[ds]}`} onClick={(e) => e.stopPropagation()}>
            <div className="mb-1 font-serif text-lg text-text">{"" + tr("纠错 ·") + " "}{targetName}</div>
            <p className="mb-3 text-xs text-text-3">{"" + tr("标记此条审查结果的问题；漏判/改法可一键沉淀为新规则（待归口确认），规则库自我进化。") + ""}</p>
            {systemOutput && (<div className="mb-2 rounded border border-border bg-surface-2 px-2.5 py-1.5 text-xs text-text-2">
                <span className="eyebrow text-text-3">{"" + tr("系统输出") + ""}</span> {systemOutput}
              </div>)}
            <div className="mb-3 space-y-1.5">
              {(Object.keys(KIND_LABEL) as FeedbackKind[]).map((k) => (<label key={k} className="flex cursor-pointer items-center gap-2 text-sm text-text-2">
                  <input type="radio" name="fb-kind" checked={kind === k} onChange={() => setKind(k)}/>
                  {KIND_LABEL[k]}
                </label>))}
            </div>
            <textarea value={correction} onChange={(e) => setCorrection(e.target.value)} rows={4} placeholder={tr("正确判定/正确修订内容（必填）…")} className="w-full rounded-md border border-border bg-surface px-3 py-2 text-sm text-text"/>
            <div className="mt-3 flex items-center gap-2">
              <Button onClick={() => void submit()} disabled={busy}>
                {busy ? tr("提交中…") : kind === "false_positive" ? tr("记录误判") : tr("纠错并沉淀")}
              </Button>
              <Button variant="ghost" onClick={() => setOpen(false)}>{"" + tr("取消") + ""}</Button>
            </div>
          </div>
        </div>, document.body)}
    </>);
}
