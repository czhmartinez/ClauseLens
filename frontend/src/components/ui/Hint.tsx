import { tr } from "@/locale/language";
/* 场景化 ? 气泡（范式 #5）：解释「为什么」，不复述标签。click 开关 + 外点关 + Esc；
   termKey 命中术语词典时底部出「词典详解 →」跳帮助中心并预填搜索。
   气泡 Portal 到 body（不被祖先 overflow 裁切），与 StepTip 共用浮层队列：同一时刻只出一个。 */
import { CircleHelp } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { glossaryHas, glossaryLinkLabel } from "@/content/help";
import { useHelpStore } from "@/store/helpStore";
import { useOverlayStore } from "@/store/overlayStore";
import { AnchoredPopover } from "./AnchoredPopover";
interface HintProps {
    text: string; // 1-2 句场景化解释（讲为什么）
    termKey?: string; // 命中 glossary.term 时出「词典详解 →」
    side?: "top" | "bottom";
    className?: string;
    label?: string; // aria-label
}
export function Hint({ text, termKey, side = "bottom", className = "", label = "说明" }: HintProps) {
    const [open, setOpen] = useState(false);
    const [anchor, setAnchor] = useState<HTMLButtonElement | null>(null);
    const id = useId();
    const openHelp = useHelpStore((s) => s.openHelp);
    const floatingId = useOverlayStore((s) => s.floatingId);
    const claim = useOverlayStore((s) => s.claim);
    const release = useOverlayStore((s) => s.release);
    // 打开即占位（挤掉自动弹出的 StepTip）；被别的浮层抢走位置则自行收起
    useEffect(() => {
        if (open)
            claim(id);
        return () => release(id);
    }, [open, id, claim, release]);
    useEffect(() => {
        if (open && floatingId !== null && floatingId !== id)
            setOpen(false);
    }, [open, floatingId, id]);
    useEffect(() => {
        if (!open)
            return;
        function onDoc(e: MouseEvent) {
            const t = e.target as Element;
            if (anchor?.contains(t) || t.closest?.(`[data-overlay-id="${CSS.escape(id)}"]`))
                return;
            setOpen(false);
        }
        function onKey(e: KeyboardEvent) { if (e.key === "Escape")
            setOpen(false); }
        document.addEventListener("mousedown", onDoc);
        document.addEventListener("keydown", onKey);
        return () => { document.removeEventListener("mousedown", onDoc); document.removeEventListener("keydown", onKey); };
    }, [open, anchor, id]);
    const radius = "rounded-lg";
    const hasTerm = termKey !== undefined && glossaryHas(termKey);
    return (<span className={`inline-flex align-middle ${className}`}>
      <button ref={setAnchor} type="button" onClick={() => setOpen((o) => !o)} className="inline-flex items-center justify-center rounded-full border border-[var(--theme-border-strong)] text-[var(--theme-text-3)] hover:border-[var(--theme-primary)] hover:text-[var(--theme-primary)]" style={{ height: 18, width: 18 }} aria-label={tr(label)} aria-expanded={open} aria-haspopup="true">
        <CircleHelp size={12} aria-hidden/>
      </button>
      <AnchoredPopover reference={anchor} open={open} side={side} width={256} overlayId={id} className={`border border-[var(--theme-border-strong)] bg-[var(--theme-elevated)] p-3 text-left text-xs leading-relaxed text-[var(--theme-text-2)] shadow-[var(--theme-shadow-lg)] ${radius}`}>
        <>
          {tr(text)}
          {hasTerm && (<button type="button" onClick={() => { setOpen(false); openHelp("glossary", termKey); }} className="mt-2 block text-cap font-medium text-[var(--theme-primary)] hover:text-[var(--theme-primary-hover)]">{glossaryLinkLabel(termKey)}
            </button>)}
        </>
      </AnchoredPopover>
    </span>);
}
