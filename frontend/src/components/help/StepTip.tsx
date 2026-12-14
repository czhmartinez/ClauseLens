import { tr } from "@/locale/language";
/* 到步提示气泡（反馈 6b）：进展到某步时自动展开一次的引导 popover（复用 Hint 骨架与三主题圆角）。
   与 Hint 的差别：自动展开（非被动点击）+ 「知道了」永久标记（st-steptip-v1:{name}:{step}）。
   浮层纪律（U-03）：Portal 到 body 不被祖先裁切；与 Hint / 引导弹窗共用 overlayStore 队列，
   同一时刻只出一个，任何模态 Dialog 打开期间自动隐藏、关闭后若仍未读则重新弹出。 */
import { useEffect, useId, useState } from "react";
import { AnchoredPopover } from "@/components/ui/AnchoredPopover";
import { glossaryHas, glossaryLinkLabel } from "@/content/help";
import type { StepTipDef } from "@/content/help/stepTips";
import { useAuthStore } from "@/store/authStore";
import { markStepTip, seenStepTip, shouldShowOnboarding, useHelpStore } from "@/store/helpStore";
import { useOverlayStore } from "@/store/overlayStore";
export function StepTip({ def, active, side = "bottom", className = "" }: {
    def: StepTipDef;
    active: boolean; // 当前是否进展到这一步（到了才弹）
    side?: "top" | "bottom";
    className?: string;
}) {
    const name = useAuthStore((s) => s.user?.name ?? "");
    const id = useId();
    const [anchor, setAnchor] = useState<HTMLSpanElement | null>(null);
    const [dismissed, setDismissed] = useState(false);
    const [collapsed, setCollapsed] = useState(false); // 外点收起：本次到步不再自动重弹
    const openHelp = useHelpStore((s) => s.openHelp);
    const onboardingOpen = useHelpStore((s) => s.onboardingOpen);
    const dialogs = useOverlayStore((s) => s.dialogs);
    const floatingId = useOverlayStore((s) => s.floatingId);
    const claim = useOverlayStore((s) => s.claim);
    const release = useOverlayStore((s) => s.release);
    // 想弹的条件：到步 + 本人未看过 + 无模态弹窗/新手引导（订阅式：弹窗开关会重新判定）
    const wants = active && !!name && !dismissed && !collapsed && !seenStepTip(name, def.step)
        && !onboardingOpen && !shouldShowOnboarding(name) && dialogs === 0;
    const holdsSlot = floatingId === id;
    const slotFree = floatingId === null;
    useEffect(() => {
        if (wants && slotFree)
            claim(id);
    }, [wants, slotFree, claim, id]);
    useEffect(() => () => release(id), [release, id]);
    useEffect(() => { if (!active)
        setCollapsed(false); }, [active]);
    // 不再想弹（弹窗打开/离开此步）时让出位置
    useEffect(() => {
        if (!wants && holdsSlot)
            release(id);
    }, [wants, holdsSlot, release, id]);
    const open = wants && holdsSlot;
    function dismiss() {
        setDismissed(true);
        release(id);
        if (name)
            markStepTip(name, def.step);
    }
    useEffect(() => {
        if (!open)
            return;
        function onDoc(e: MouseEvent) {
            const t = e.target as Element;
            if (anchor?.contains(t) || t.closest?.(`[data-overlay-id="${CSS.escape(id)}"]`))
                return;
            // 外点只收起不标记已读：下次到步仍会提示
            setCollapsed(true);
            release(id);
        }
        function onKey(e: KeyboardEvent) { if (e.key === "Escape")
            dismiss(); }
        document.addEventListener("mousedown", onDoc);
        document.addEventListener("keydown", onKey);
        return () => { document.removeEventListener("mousedown", onDoc); document.removeEventListener("keydown", onKey); };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [open, anchor, id]);
    const radius = "rounded-lg";
    const { termKey } = def;
    const hasTerm = termKey !== undefined && glossaryHas(termKey);
    return (<span ref={setAnchor} className={open ? `inline-flex ${className}` : "hidden"}>
      <AnchoredPopover reference={anchor} open={open} side={side} align="start" width={288} overlayId={id} className={`border border-[var(--theme-primary-soft)] bg-[var(--theme-elevated)] p-3 text-left shadow-[var(--theme-shadow-lg)] ${radius}`}>
        <>
          <div className="text-xs font-medium text-[var(--theme-text)]">{tr(def.title)}</div>
          <p className="mt-1 text-xs leading-relaxed text-[var(--theme-text-2)]">{tr(def.body)}</p>
          <div className="mt-2 flex items-center justify-between">
            {hasTerm ? (<button type="button" onClick={() => { dismiss(); openHelp("glossary", termKey); }} className="text-cap font-medium text-[var(--theme-primary)] hover:text-[var(--theme-primary-hover)]">{glossaryLinkLabel(termKey)}
              </button>) : <span />}
            <button type="button" onClick={dismiss} className="rounded-md bg-[var(--theme-primary)] px-2.5 py-1 text-cap font-medium text-[var(--theme-text-on-primary)] hover:bg-[var(--theme-primary-hover)]">{"" + tr("知道了") + "            "}</button>
          </div>
        </>
      </AnchoredPopover>
    </span>);
}
