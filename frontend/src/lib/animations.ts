// 轻量动效工具（不引 GSAP，纯 Web Animations API + CSS animation-delay）。
// 这套覆盖 Apple/Figma 工程感动效的 90% 场景：count-up、stagger、scale+fade、underline 滑动。
// 不依赖任何 npm 包；尊重 prefers-reduced-motion（在 index.css 全局守护）。
import { useEffect, useRef, useState } from "react";

/** 数字 count-up（hero KPI 用）：从 0 缓动到目标值，duration=600ms ease-out。 */
export function useCountUp(target: number, durationMs = 600): number {
  const [v, setV] = useState(0);
  const startRef = useRef<number | null>(null);
  const rafRef = useRef<number | null>(null);
  useEffect(() => {
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      setV(target); return;
    }
    startRef.current = null;
    const tick = (now: number) => {
      if (startRef.current === null) startRef.current = now;
      const t = Math.min(1, (now - startRef.current) / durationMs);
      // ease-out cubic
      const eased = 1 - Math.pow(1 - t, 3);
      setV(Math.round(target * eased));
      if (t < 1) rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
    return () => { if (rafRef.current) cancelAnimationFrame(rafRef.current); };
  }, [target, durationMs]);
  return v;
}

/** stagger 工具：返回行内 style，按 index 偏移延迟。配合 CSS .fade-up 用。
 *  例：<div className="fade-up" style={staggerDelay(i, 60)}>。 */
export function staggerDelay(i: number, stepMs = 60): { animationDelay: string } {
  return { animationDelay: `${i * stepMs}ms` };
}
