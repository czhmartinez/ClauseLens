import { tr } from "@/locale/language";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import { useCopilotStore } from "@/store/copilotStore";
import type { SelInfo } from "./useSelectionMenu";
const ACTIONS = [
    { key: "rewrite", label: "改写" },
    { key: "find_internal", label: "找内规" },
    { key: "find_legal", label: "找常法" },
    { key: "explain", label: "解释" },
    { key: "ask", label: "提问" },
];
/* 划选浮动操作条 = 固定暗色浮层（bg-sidebar #1C2027 / text-side-bright / hover:bg-white/10），
   三主题共用：tailwind.config.js 对 sidebar 的注释明确其为「浮层深色（划选菜单等）」的有意设计
   （类 macOS 全局深色上下文菜单，亮于任何页面底色之上保持同一视觉锚点），非 ClauseLens 专属色泄漏，故保留；
   仅圆角/阴影按设计系统条件映射，clauselens 分支 = 原类名原值。 */
const MENU_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-lg",
};
const ITEM_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
const MENU_SHADOW: Record<DesignSystem, string> = {
    apple: "shadow-lg",
};
export function SelectionMenu({ sel, onClose }: {
    sel: SelInfo;
    onClose: () => void;
}) {
    const run = useCopilotStore((s) => s.run);
    const ds = useDesignSystem();
    return (<div style={{ position: "fixed", left: sel.x, top: Math.max(8, sel.y - 44), transform: "translateX(-50%)", zIndex: 50 }} className={`flex gap-0.5 ${MENU_RADIUS[ds]} bg-sidebar p-1 ${MENU_SHADOW[ds]}`}>
      {/* 复制 = 接管右键后的必要补偿（原生「复制」随右键菜单被替换，漏了会制造新抱怨） */}
      <button onMouseDown={(e) => { e.preventDefault(); void navigator.clipboard.writeText(sel.text); onClose(); }} className={`${ITEM_RADIUS[ds]} px-2.5 py-1 text-[13.5px] text-side-bright hover:bg-white/10`}>{"" + tr("复制") + "      "}</button>
      {ACTIONS.map((a) => (<button key={a.key} onMouseDown={(e) => { e.preventDefault(); void run(a.key, sel.text); onClose(); }} className={`${ITEM_RADIUS[ds]} px-2.5 py-1 text-[13.5px] text-side-bright hover:bg-white/10`}>
          {tr(a.label)}
        </button>))}
    </div>);
}
