import type { ButtonHTMLAttributes, ReactNode } from "react";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
type Variant = "primary" | "secondary" | "ghost" | "danger" | "accent";
type Size = "sm" | "md" | "lg";
interface Props extends ButtonHTMLAttributes<HTMLButtonElement> {
    variant?: Variant;
    size?: Size;
    children: ReactNode;
}
const RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
const HEIGHT: Record<DesignSystem, Record<Size, string>> = {
    apple: { sm: "min-h-8", md: "min-h-9", lg: "min-h-11" },
};
const SIZE_TEXT: Record<Size, string> = {
    sm: "px-3 text-xs",
    md: "px-4 text-sm",
    lg: "px-5 text-base font-semibold",
};
export function Button({ variant = "primary", size = "md", className = "", children, ...rest }: Props) {
    const ds = useDesignSystem();
    const variantClass: Record<Variant, string> = {
        primary: "bg-[var(--theme-primary)] text-[var(--theme-text-on-primary)] hover:bg-[var(--theme-primary-hover)]",
        secondary: "bg-[var(--theme-surface)] text-[var(--theme-text)] border border-[var(--theme-border-strong)] hover:bg-[var(--theme-surface-2)]",
        ghost: "text-[var(--theme-text-2)] hover:bg-[var(--theme-surface-2)]",
        danger: "bg-[var(--theme-danger)] text-white hover:opacity-90",
        accent: "border border-[color:color-mix(in_srgb,var(--theme-primary)_40%,transparent)] bg-[var(--theme-primary-soft)] text-[var(--theme-primary)] hover:bg-[color-mix(in_srgb,var(--theme-primary)_10%,transparent)]",
    };
    return (<button className={`inline-flex max-w-full items-center justify-center gap-2 py-1 text-center leading-snug [overflow-wrap:anywhere] font-medium transition-[background-color,border-color,color,box-shadow,transform] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--theme-primary)] focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--theme-bg)] disabled:opacity-45 disabled:pointer-events-none ${RADIUS[ds]} ${HEIGHT[ds][size]} ${SIZE_TEXT[size]} ${variantClass[variant]} ${className}`} style={{ transitionDuration: "var(--theme-dur-fast)", transitionTimingFunction: "var(--theme-ease)" }} {...rest}>
      {children}
    </button>);
}
