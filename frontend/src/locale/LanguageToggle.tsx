import { Languages } from "lucide-react";
import { getLocale, setLocale, useLocale } from "./language";
export function LanguageToggle({ floating = false }: { floating?: boolean }) {
  const locale = useLocale();
  return <button type="button" onClick={() => setLocale(getLocale() === "zh" ? "en" : "zh")}
    className={`${floating ? "fixed right-4 top-4 z-50" : ""} inline-flex h-9 shrink-0 items-center gap-1.5 rounded-md border border-[var(--theme-border)] bg-[var(--theme-surface)] px-2.5 text-xs font-medium text-[var(--theme-text-2)]`}
    aria-label={locale === "zh" ? "Switch interface to English" : "切换界面至简体中文"}>
    <Languages size={15} aria-hidden="true" />{locale === "zh" ? "English" : "简体中文"}
  </button>;
}
