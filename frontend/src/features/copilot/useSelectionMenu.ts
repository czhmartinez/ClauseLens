import { useEffect, useState } from "react";
import type { RefObject } from "react";

export interface SelInfo {
  text: string;
  x: number;
  y: number;
}

/* 划选副驾入口（反馈 5）：mouseup 浮动菜单（原有）+ 右键 contextmenu（新增）双触发。
   右键接管的严格条件（吞掉原生菜单的唯一合理场景）：存在非空选区 + 选区在挂载容器内 +
   右键点落在选区矩形内——其余一律放行原生右键（复制/检查不受影响）。 */
export function useSelectionMenu<T extends HTMLElement>(surfaceRef: RefObject<T | null>) {
  const [sel, setSel] = useState<SelInfo | null>(null);

  useEffect(() => {
    // 取当前选区（校验：非空 + 在容器内），返回定位信息；不满足返回 null。
    function readSel(): SelInfo | null {
      const s = window.getSelection();
      const text = s?.toString().trim() ?? "";
      if (!text || !s || s.rangeCount === 0) return null;
      const range = s.getRangeAt(0);
      if (surfaceRef.current && !surfaceRef.current.contains(range.commonAncestorContainer)) return null;
      const r = range.getBoundingClientRect();
      return { text, x: r.left + r.width / 2, y: r.top };
    }

    function onMouseUp() {
      setSel(readSel());
    }

    function onContextMenu(e: MouseEvent) {
      const s = window.getSelection();
      const text = s?.toString().trim() ?? "";
      if (!text || !s || s.rangeCount === 0) return;   // 无选区：放行原生菜单
      const range = s.getRangeAt(0);
      if (surfaceRef.current && !surfaceRef.current.contains(range.commonAncestorContainer)) return;
      // 右键点须落在选区矩形内（点在选区外 = 用户要的是原生菜单）
      const r = range.getBoundingClientRect();
      if (e.clientX < r.left - 8 || e.clientX > r.right + 8 || e.clientY < r.top - 8 || e.clientY > r.bottom + 8) return;
      e.preventDefault();
      setSel({ text, x: r.left + r.width / 2, y: r.top });
    }

    document.addEventListener("mouseup", onMouseUp);
    document.addEventListener("contextmenu", onContextMenu);
    return () => {
      document.removeEventListener("mouseup", onMouseUp);
      document.removeEventListener("contextmenu", onContextMenu);
    };
  }, [surfaceRef]);

  return { sel, clear: () => setSel(null) };
}
