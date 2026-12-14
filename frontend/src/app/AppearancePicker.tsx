import { Monitor, Moon, Sun } from "lucide-react";
import { Select } from "@/components/ui/Select";
import { COLOR_MODE_LABELS, type ColorModePreference } from "@/lib/themes/types";
import { tr, trf, useLocale } from "@/locale/language";
import { useThemeStore } from "@/store/themeStore";

const icons = { light: Sun, dark: Moon, system: Monitor };
const modes = ["system", "light", "dark"] as const;
const isMode = (v: string): v is ColorModePreference => modes.some(mode => mode === v);

export function AppearancePicker() {
  useLocale();
  const mode = useThemeStore(s => s.mode);
  const setMode = useThemeStore(s => s.setMode);
  const Icon = icons[mode];
  const label = trf("外观：__0__", [tr(COLOR_MODE_LABELS[mode])]);

  return <Select
    value={mode}
    onChange={value => { if (isMode(value)) setMode(value); }}
    options={modes.map(value => ({ value, label: tr(COLOR_MODE_LABELS[value]) }))}
    aria-label={label}
    title={label}
    triggerContent={<Icon size={17} aria-hidden="true" />}
    className="h-9 w-9 shrink-0 !justify-center rounded-md border border-[var(--theme-border)] bg-[var(--theme-surface)] text-[var(--theme-text-2)] hover:bg-[var(--theme-surface-2)]"
  />;
}
