import type { ReactNode } from "react";

type Tone = "neutral" | "primary" | "success" | "warning" | "danger";

interface Props {
  children: ReactNode;
  tone?: Tone;
  className?: string;
}

const TONE: Record<Tone, string> = {
  neutral: "bg-[var(--theme-surface-2)] text-[var(--theme-text-2)]",
  primary: "bg-[var(--theme-primary-soft)] text-[var(--theme-primary)]",
  success: "bg-[var(--theme-success-bg)] text-[var(--theme-success)]",
  warning: "bg-[var(--theme-warning-bg)] text-[var(--theme-warning)]",
  danger: "bg-[var(--theme-danger-bg)] text-[var(--theme-danger)]",
};

export function Badge({ children, tone = "neutral", className = "" }: Props) {
  return (
    <span className={`inline-flex h-5 items-center gap-1.5 rounded-full px-2 text-[11px] font-semibold ${TONE[tone]} ${className}`}>
      {children}
    </span>
  );
}
