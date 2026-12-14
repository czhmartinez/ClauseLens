/* 锚定气泡：Portal 到 body + floating-ui 的 flip / shift / size / autoUpdate。
   为什么 Portal：审查页左栏 overflow-hidden 会裁掉子孙层的 absolute 气泡；挂到 body 后不再受任何祖先裁切。
   flip 的回退顺序先试对侧再试左右，尽量不盖住页面顶部的结论横幅与流程轴。 */
import {
  autoUpdate, flip, FloatingPortal, offset, shift, size, useFloating,
  type Placement,
} from "@floating-ui/react";
import type { ReactNode } from "react";

interface Props {
  reference: Element | null;
  open: boolean;
  side?: "top" | "bottom";
  align?: "start" | "center";
  /** 气泡理想宽度（px）；视口不够时由 size 中间件收窄。 */
  width: number;
  className?: string;
  role?: string;
  /** 写到气泡根节点的 data-overlay-id，供持有者做「点在气泡内不算外点」判断（Portal 后 DOM 不再嵌套）。 */
  overlayId?: string;
  children: ReactNode;
}

export function AnchoredPopover({ reference, open, side = "bottom", align = "center", width, className = "", role = "tooltip", overlayId, children }: Props) {
  const placement = (align === "start" ? `${side}-start` : side) as Placement;
  const fallback: Placement[] = side === "bottom" ? ["top", "right", "left"] : ["bottom", "right", "left"];
  const { refs, floatingStyles } = useFloating({
    open,
    placement,
    strategy: "fixed",
    elements: { reference },
    whileElementsMounted: autoUpdate,
    middleware: [
      offset(6),
      flip({ padding: 12, fallbackPlacements: fallback }),
      shift({ padding: 12 }),
      size({
        padding: 12,
        apply({ availableWidth, availableHeight, elements }) {
          Object.assign(elements.floating.style, {
            maxWidth: `${Math.max(180, Math.min(width, availableWidth))}px`,
            maxHeight: `${Math.max(120, availableHeight)}px`,
          });
        },
      }),
    ],
  });
  if (!open || !reference) return null;
  return (
    <FloatingPortal>
      <div ref={refs.setFloating} role={role} data-overlay-id={overlayId} style={{ ...floatingStyles, width }}
        className={`z-tooltip overflow-auto ${className}`}>
        {children}
      </div>
    </FloatingPortal>
  );
}
