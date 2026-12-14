import { tr } from "@/locale/language";
/* 主题化日期选择：替代原生 <input type="date">。
   为什么：原生日历弹层同样由系统绘制、不随三套主题与亮暗变化。
   值与原生保持一致：value / onChange 均为 "YYYY-MM-DD" 字符串，清空为 ""，因此调用方的受控逻辑与后端筛选参数零改动。
   键盘：打开后方向键 ←→ 按天、↑↓ 按周、PageUp/PageDown 按月，Enter 选中，Esc 关闭。 */
import { autoUpdate, flip, FloatingPortal, offset, shift, useDismiss, useFloating, useInteractions, useRole, } from "@floating-ui/react";
import { Calendar, ChevronLeft, ChevronRight } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
interface DatePickerProps {
    value: string;
    onChange: (value: string) => void;
    placeholder?: string;
    disabled?: boolean;
    /** 同 Select：传了则由调用方决定触发器外观。 */
    className?: string;
    id?: string;
    "aria-label"?: string;
}
const WEEK = ["一", "二", "三", "四", "五", "六", "日"];
const pad = (n: number) => String(n).padStart(2, "0");
const fmt = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const addDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
const addMonths = (d: Date, n: number) => {
    // 月末钳制：1 月 31 日 +1 月 = 2 月末而不是 3 月初
    const last = new Date(d.getFullYear(), d.getMonth() + n + 1, 0).getDate();
    return new Date(d.getFullYear(), d.getMonth() + n, Math.min(d.getDate(), last));
};
function parse(v: string): Date | null {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(v);
    if (!m)
        return null;
    const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    return Number.isNaN(d.getTime()) ? null : d;
}
const FIELD_R: Record<DesignSystem, string> = { apple: "rounded-md" };
const PANEL_R: Record<DesignSystem, string> = { apple: "rounded-lg" };
export function DatePicker({ value, onChange, placeholder = "选择日期", disabled, className, id, ...aria }: DatePickerProps) {
    const ds = useDesignSystem();
    const [open, setOpen] = useState(false);
    const selected = parse(value);
    const [cursor, setCursor] = useState<Date>(() => selected ?? new Date()); // 键盘焦点日
    const gridRef = useRef<HTMLDivElement>(null);
    const { refs, floatingStyles, context } = useFloating({
        open, onOpenChange: setOpen, placement: "bottom-start", strategy: "fixed",
        whileElementsMounted: autoUpdate,
        middleware: [offset(4), flip({ padding: 8 }), shift({ padding: 8 })],
    });
    const { getReferenceProps, getFloatingProps } = useInteractions([useDismiss(context), useRole(context, { role: "dialog" })]);
    // 打开时光标回到已选日期（无则今天）并把焦点交给日历格，方向键才能直接用
    useEffect(() => {
        if (!open)
            return;
        setCursor(parse(value) ?? new Date());
        requestAnimationFrame(() => gridRef.current?.focus());
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [open]);
    function close(refocus = true) {
        setOpen(false);
        if (refocus)
            (refs.domReference.current as HTMLElement | null)?.focus();
    }
    function choose(d: Date) { onChange(fmt(d)); close(); }
    function onKey(e: React.KeyboardEvent) {
        const step: Record<string, () => Date> = {
            ArrowLeft: () => addDays(cursor, -1), ArrowRight: () => addDays(cursor, 1),
            ArrowUp: () => addDays(cursor, -7), ArrowDown: () => addDays(cursor, 7),
            PageUp: () => addMonths(cursor, -1), PageDown: () => addMonths(cursor, 1),
        };
        if (step[e.key]) {
            e.preventDefault();
            setCursor(step[e.key]());
        }
        else if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            choose(cursor);
        }
    }
    // 当月网格：周一为首列，前后补齐到整周
    const first = new Date(cursor.getFullYear(), cursor.getMonth(), 1);
    const lead = (first.getDay() + 6) % 7;
    const start = addDays(first, -lead);
    const days = Array.from({ length: 42 }, (_, i) => addDays(start, i));
    const todayStr = fmt(new Date());
    const base = "inline-flex items-center justify-between gap-2 text-left outline-none disabled:cursor-not-allowed disabled:opacity-60";
    const field = className ?? `h-9 w-full border border-[var(--theme-border-strong)] bg-[var(--theme-surface)] px-3 text-sm text-[var(--theme-text)] focus:border-[var(--theme-primary)] ${FIELD_R[ds]}`;
    return (<>
      <button ref={refs.setReference} type="button" id={id} disabled={disabled} aria-label={aria["aria-label"]} className={`${base} ${field}`} {...getReferenceProps({ onClick: () => setOpen((o) => !o) })}>
        <span className={`min-w-0 flex-1 truncate ${selected ? "" : "text-[var(--theme-text-faint)]"}`}>{selected ? value : placeholder}</span>
        <Calendar size={14} aria-hidden className="shrink-0 text-[var(--theme-text-3)]"/>
      </button>
      {open && (<FloatingPortal>
          <div ref={refs.setFloating} style={floatingStyles} {...getFloatingProps()} className={`z-tooltip w-[17.5rem] border border-[var(--theme-border-strong)] bg-[var(--theme-elevated)] p-3 shadow-[var(--theme-shadow-lg)] ${PANEL_R[ds]}`}>
            <div className="mb-2 flex items-center justify-between">
              <button type="button" aria-label={tr("上个月")} onClick={() => setCursor(addMonths(cursor, -1))} className="rounded-md p-1 text-[var(--theme-text-2)] hover:bg-[var(--theme-surface-2)]"><ChevronLeft size={16} aria-hidden/></button>
              <span className="text-sm font-medium text-[var(--theme-text)]">{cursor.getFullYear()}{" " + tr("年") + " "}{cursor.getMonth() + 1}{" " + tr("月") + ""}</span>
              <button type="button" aria-label={tr("下个月")} onClick={() => setCursor(addMonths(cursor, 1))} className="rounded-md p-1 text-[var(--theme-text-2)] hover:bg-[var(--theme-surface-2)]"><ChevronRight size={16} aria-hidden/></button>
            </div>
            <div className="grid grid-cols-7 text-center text-cap text-[var(--theme-text-muted)]">
              {WEEK.map((w) => <div key={w} className="py-1">{w}</div>)}
            </div>
            <div ref={gridRef} tabIndex={0} onKeyDown={onKey} role="grid" aria-label={tr("日期")} className="grid grid-cols-7 gap-y-0.5 text-center outline-none">
              {days.map((d) => {
                const s = fmt(d);
                const inMonth = d.getMonth() === cursor.getMonth();
                const isSel = s === value;
                const isCursor = s === fmt(cursor);
                return (<button key={s} type="button" tabIndex={-1} role="gridcell" aria-selected={isSel} onClick={() => choose(d)} className={`mx-auto h-8 w-8 rounded-full text-sm ${isSel ? "bg-[var(--theme-primary)] text-[var(--theme-text-on-primary)]"
                        : `hover:bg-[var(--theme-surface-2)] ${inMonth ? "text-[var(--theme-text)]" : "text-[var(--theme-text-faint)]"}`} ${isCursor && !isSel ? "ring-2 ring-[color:color-mix(in_srgb,var(--theme-primary)_45%,transparent)]" : ""} ${s === todayStr && !isSel ? "font-semibold text-[var(--theme-primary)]" : ""}`}>
                    {d.getDate()}
                  </button>);
            })}
            </div>
            <div className="mt-2 flex items-center justify-between border-t border-[var(--theme-border)] pt-2 text-xs">
              <button type="button" className="text-[var(--theme-text-3)] hover:text-[var(--theme-text)]" onClick={() => { onChange(""); close(); }}>{"" + tr("清除") + ""}</button>
              <button type="button" className="font-medium text-[var(--theme-primary)] hover:text-[var(--theme-primary-hover)]" onClick={() => choose(new Date())}>{"" + tr("今天") + ""}</button>
            </div>
          </div>
        </FloatingPortal>)}
    </>);
}
