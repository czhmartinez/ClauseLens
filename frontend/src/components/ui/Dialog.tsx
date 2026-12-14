import type { ReactNode } from "react";
import { createPortal } from "react-dom";
import { useModalRegistration } from "@/store/overlayStore";
interface Props {
    open: boolean;
    onClose: () => void;
    children: ReactNode;
    className?: string;
}
export function Dialog({ open, onClose, children, className = "" }: Props) {
    const radius = "rounded-xl";
    // 向浮层队列登记：弹窗打开期间 StepTip 等引导气泡自动让位
    useModalRegistration(open);
    if (!open)
        return null;
    // Portal 到 body：脱离任何祖先的 overflow / transform / <label> 点击冒泡影响。
    // 弹窗面板底色必须用不透明的 --theme-elevated：ClauseLens 暗色的 --theme-surface 是半透明，会透出底层内容。
    return createPortal(<div className="fixed inset-0 z-modal flex items-start justify-center bg-black/30 pt-[12vh] backdrop-blur-sm" onClick={onClose} role="dialog" aria-modal="true">
      <div className={`w-full max-w-lg overflow-hidden border border-[var(--theme-border-strong)] bg-[var(--theme-elevated)] shadow-[var(--theme-shadow-lg)] ${radius} ${className}`} onClick={(e) => e.stopPropagation()}>
        {children}
      </div>
    </div>, document.body);
}
export function DialogHeader({ children, className = "" }: {
    children: ReactNode;
    className?: string;
}) {
    return <div className={`border-b border-[var(--theme-border)] px-4 py-3 ${className}`}>{children}</div>;
}
export function DialogBody({ children, className = "" }: {
    children: ReactNode;
    className?: string;
}) {
    return <div className={`px-4 py-3 ${className}`}>{children}</div>;
}
export function DialogFooter({ children, className = "" }: {
    children: ReactNode;
    className?: string;
}) {
    return <div className={`border-t border-[var(--theme-border)] px-4 py-3 ${className}`}>{children}</div>;
}
