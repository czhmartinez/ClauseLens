import type { InputHTMLAttributes } from "react";
import { FieldError } from "@/components/ui/FieldError";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
interface Props extends InputHTMLAttributes<HTMLInputElement> {
    /** 行内校验错误（blur 触发、change 清错、submit 终检三层约定）；无 error 时渲染与旧版完全一致。 */
    error?: string | null;
}
const RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
export function Input({ className = "", error, ...rest }: Props) {
    const ds = useDesignSystem();
    const input = (<input aria-invalid={error ? true : undefined} className={`h-9 w-full border bg-[var(--theme-surface)] px-3 text-sm text-[var(--theme-text)] placeholder:text-[var(--theme-text-faint)] outline-none transition-colors ${error
            ? "border-[var(--theme-danger)] focus:border-[var(--theme-danger)] focus:ring-2 focus:ring-[color:color-mix(in_srgb,var(--theme-danger)_20%,transparent)]"
            : "border-[var(--theme-border-strong)] focus:border-[var(--theme-primary)] focus:ring-2 focus:ring-[color:color-mix(in_srgb,var(--theme-primary)_20%,transparent)]"} ${RADIUS[ds]} ${className}`} {...rest}/>);
    if (!error)
        return input;
    return (<div className="w-full">
      {input}
      <FieldError message={error}/>
    </div>);
}
