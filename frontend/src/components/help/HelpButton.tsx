import { tr } from "@/locale/language";
/* header 圆圈问号按钮：打开帮助中心（本页怎么读）。复用 ThemeSwitcher 按钮样式。 */
import { CircleHelp } from "lucide-react";

import { useHelpStore } from "@/store/helpStore";

export function HelpButton() {
  const openHelp = useHelpStore((s) => s.openHelp);
  return (
    <button
      onClick={() => openHelp("page")}
      className="inline-flex h-9 w-9 items-center justify-center rounded-md border border-[var(--theme-border)] bg-[var(--theme-surface)] text-[var(--theme-text-2)] hover:bg-[var(--theme-surface-2)]"
      aria-label={tr("帮助中心")} title={tr("帮助中心")}
    >
      <CircleHelp size={16} />
    </button>
  );
}
