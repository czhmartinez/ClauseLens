import { tr } from "@/locale/language";
import type { GateDict } from "@/lib/types";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
// 步骤按钮/序号块的形状分化：Gemini 胶囊；ChatGPT 用主题半径（10px/6px）；ClauseLens 原值。
const STEP_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
const NUM_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-sm",
};
export function Stepper({ active, onSwitch, gate }: {
    active: "internal" | "legal";
    onSwitch: (s: "internal" | "legal") => void;
    gate: GateDict | null;
}) {
    const ds = useDesignSystem();
    const gateBad = gate ? gate.status !== "通过" : false;
    const Step = ({ k, n, label, tag }: {
        k: "internal" | "legal";
        n: number;
        label: string;
        tag: string;
    }) => {
        const isActive = active === k;
        return (<button type="button" aria-pressed={isActive} onClick={() => onSwitch(k)} className={`group relative flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-1 px-2 py-2 text-left sm:px-3 ${STEP_RADIUS[ds]} ${isActive ? "bg-surface" : "hover:bg-[color-mix(in_srgb,var(--theme-surface)_60%,transparent)]"}`}>
        <span className={`flex h-[20px] w-[20px] shrink-0 items-center justify-center font-mono text-xs ${NUM_RADIUS[ds]} ${isActive ? "bg-[var(--theme-text)] text-[var(--theme-bg)]" : "bg-surface-2 text-text-3"}`}>{n}</span>
        <span className={`min-w-0 flex-1 text-sm ${isActive ? "font-medium text-text" : "text-text-2"}`}>{label}</span>
        {k === "internal" && gate && (<span aria-hidden className={`h-1.5 w-1.5 shrink-0 rounded-full ${gateBad ? "bg-danger" : "bg-success"}`}/>)}
        <span className="eyebrow hidden basis-full pl-[26px] text-text-3 sm:block">{tr(tag)}</span>
        {/* 激活下划线：主色（原 bg-clay，同值换桥接变量） */}
        {isActive && (<span aria-hidden className="absolute inset-x-3 -bottom-px h-[2px] rounded-full bg-[var(--theme-primary)]"/>)}
      </button>);
    };
    return (<div className="grid min-w-0 grid-cols-2 items-stretch gap-1 border-b border-border-strong">
      <Step k="internal" n={1} label={tr("内部规则审核")} tag="优先门槛"/>
      <Step k="legal" n={2} label={tr("常规法律审核")} tag="法律风险"/>
    </div>);
}
