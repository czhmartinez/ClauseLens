import { useEffect, useState } from "react";
import { resolveMode } from "./apply";
import type { ColorModePreference, ResolvedColorMode } from "./types";

export function useResolvedTheme(mode: ColorModePreference): ResolvedColorMode {
  const [resolved, setResolved] = useState<ResolvedColorMode>(() => resolveMode(mode));

  useEffect(() => {
    setResolved(resolveMode(mode));
    if (mode !== "system") return;

    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => setResolved(mq.matches ? "dark" : "light");
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, [mode]);

  return resolved;
}
