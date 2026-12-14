import { tr, useLocale } from "@/locale/language";
/* 主题化下拉选择：替代原生 <select>。
   为什么：原生展开面板由系统绘制，不随 ClauseLens / Gemini / ChatGPT 三套主题与亮暗变化，暗色下是一块白板；
   为什么不用 Radix Select：它不允许空字符串作选项值，而本项目大量「全部 / 不限」选项的值就是 ""。
   面板 Portal 到 body、底色用不透明的 --theme-elevated（ClauseLens 暗色 surface 是半透明）；
   键盘：Enter/空格/↑↓ 打开，↑↓ 移动，Home/End，字母键跳转，Esc 关闭，Tab 离开。
   受控语义：onChange 直接给 value（不是事件），与原 e.target.value 等价。 */
import { autoUpdate, flip, FloatingPortal, offset, shift, size, useClick, useDismiss, useFloating, useInteractions, useListNavigation, useRole, useTypeahead, } from "@floating-ui/react";
import { Check, ChevronDown } from "lucide-react";
import { useMemo, useRef, useState, type ReactNode } from "react";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
export interface SelectOption {
    value: string;
    label: ReactNode;
    /** 键盘字母跳转与无障碍朗读用的纯文本；label 为字符串时可省略。 */
    text?: string;
    disabled?: boolean;
}
export interface SelectGroup {
    group: string;
    options: SelectOption[];
}
export type SelectItem = SelectOption | SelectGroup;
interface SelectProps {
    value: string;
    onChange: (value: string) => void;
    /** 平铺选项，或带分组标题的 { group, options }（对应原生 <optgroup>），可混排。 */
    options: SelectItem[];
    placeholder?: string;
    disabled?: boolean;
    /** 未传 className 时按尺寸套用默认「输入框」外观；传了则由调用方完全决定外观（沿用各页原 inputCls）。 */
    size?: "sm" | "md";
    className?: string;
    id?: string;
    title?: string;
    triggerContent?: ReactNode;
    "aria-label"?: string;
}
const isGroup = (i: SelectItem): i is SelectGroup => "group" in i;
const FIELD_R: Record<DesignSystem, string> = { apple: "rounded-md" };
const PANEL_R: Record<DesignSystem, string> = { apple: "rounded-lg" };
export function Select({ value, onChange, options, placeholder = "请选择", disabled, size: sz = "md", className, id, title, triggerContent, ...aria }: SelectProps) {
    useLocale();
    const ds = useDesignSystem();
    const [open, setOpen] = useState(false);
    const [activeIndex, setActiveIndex] = useState<number | null>(null);
    // 展平为带「所属分组」标记的线性序列：键盘导航按线性下标，渲染时在分组首项前插标题
    const flat = useMemo(() => {
        const out: Array<SelectOption & {
            groupLabel?: string;
            firstInGroup?: boolean;
        }> = [];
        for (const item of options) {
            if (isGroup(item))
                item.options.forEach((o, i) => out.push({ ...o, groupLabel: item.group, firstInGroup: i === 0 }));
            else
                out.push(item);
        }
        return out;
    }, [options]);
    const selectedIndex = flat.findIndex((o) => o.value === value);
    const selected = selectedIndex >= 0 ? flat[selectedIndex] : null;
    const listRef = useRef<Array<HTMLElement | null>>([]);
    const textRef = useRef<Array<string | null>>([]);
    textRef.current = flat.map((o) => (o.disabled ? null : tr(o.text ?? (typeof o.label === "string" ? o.label : o.value))));
    const { refs, floatingStyles, context } = useFloating({
        open,
        onOpenChange: setOpen,
        placement: "bottom-start",
        strategy: "fixed",
        whileElementsMounted: autoUpdate,
        middleware: [
            offset(4),
            flip({ padding: 8 }),
            shift({ padding: 8 }),
            size({
                padding: 8,
                apply({ rects, availableHeight, elements }) {
                    Object.assign(elements.floating.style, {
                        minWidth: `${Math.min(Math.max(rects.reference.width, triggerContent ? 144 : 0), window.innerWidth - 16)}px`,
                        maxWidth: `${window.innerWidth - 16}px`,
                        maxHeight: `${Math.max(120, Math.min(availableHeight, 320))}px`,
                    });
                },
            }),
        ],
    });
    function pick(index: number) {
        const o = flat[index];
        if (!o || o.disabled)
            return;
        if (o.value !== value)
            onChange(o.value);
        setOpen(false);
        (refs.domReference.current as HTMLElement | null)?.focus();
    }
    const disabledIndices = flat.flatMap((o, i) => (o.disabled ? [i] : []));
    const { getReferenceProps, getFloatingProps, getItemProps } = useInteractions([
        useClick(context, { event: "mousedown" }),
        useDismiss(context),
        useRole(context, { role: "listbox" }),
        useListNavigation(context, { listRef, activeIndex, selectedIndex, onNavigate: setActiveIndex, loop: true, disabledIndices }),
        useTypeahead(context, {
            listRef: textRef, activeIndex, selectedIndex,
            onMatch: (i) => { if (open)
                setActiveIndex(i);
            else
                pick(i); },
        }),
    ]);
    const base = "inline-flex min-w-0 max-w-full items-center justify-between gap-2 text-left outline-none disabled:cursor-not-allowed disabled:opacity-60";
    const field = className ?? `w-full border border-[var(--theme-border-strong)] bg-[var(--theme-surface)] text-[var(--theme-text)] focus:border-[var(--theme-primary)] focus:ring-2 focus:ring-[color:color-mix(in_srgb,var(--theme-primary)_20%,transparent)] ${FIELD_R[ds]} ${sz === "sm" ? "h-8 px-2.5 text-xs" : "h-9 px-3 text-sm"}`;
    return (<>
      <button ref={refs.setReference} type="button" id={id} title={title} disabled={disabled} aria-label={aria["aria-label"]} className={`${base} ${field}`} {...getReferenceProps()}>
        {triggerContent ?? <><span className={`min-w-0 flex-1 truncate ${selected ? "" : "text-[var(--theme-text-faint)]"}`}>
          {selected ? tr(selected.label) : tr(placeholder)}
        </span>
        <ChevronDown size={14} aria-hidden className={`shrink-0 text-[var(--theme-text-3)] transition-transform ${open ? "rotate-180" : ""}`}/></>}
      </button>
      {open && (<FloatingPortal>
          <div ref={refs.setFloating} style={floatingStyles} {...getFloatingProps()} className={`z-tooltip overflow-auto border border-[var(--theme-border-strong)] bg-[var(--theme-elevated)] p-1 shadow-[var(--theme-shadow-lg)] outline-none ${PANEL_R[ds]}`}>
            {flat.map((o, i) => {
                const active = activeIndex === i;
                const isSel = i === selectedIndex;
                return (<div key={`${o.value}-${i}`}>
                  {o.firstInGroup && (<div className="px-2.5 pb-1 pt-2 text-cap font-medium text-[var(--theme-text-muted)]">{tr(o.groupLabel)}</div>)}
                  <div ref={(n) => { listRef.current[i] = n; }} role="option" aria-selected={isSel} aria-disabled={o.disabled || undefined} tabIndex={active ? 0 : -1} className={`flex cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-sm outline-none ${o.disabled ? "cursor-not-allowed opacity-45" : active ? "bg-[var(--theme-surface-2)]" : ""} ${isSel ? "font-medium text-[var(--theme-primary)]" : "text-[var(--theme-text)]"} ${o.groupLabel ? "pl-4" : ""}`} {...getItemProps({ onClick: () => pick(i) })}>
                    <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{tr(o.label)}</span>
                    {isSel && <Check size={14} aria-hidden className="shrink-0"/>}
                  </div>
                </div>);
            })}
          </div>
        </FloatingPortal>)}
    </>);
}
