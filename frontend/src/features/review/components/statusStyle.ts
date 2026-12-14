// 状态/等级 → 色板映射。色值全部走桥接变量 var(--theme-*)：
// ClauseLens 下与 risk 色带逐值相等（risk-high=#C0392B=danger，med=warning，low=success），
// Gemini/ChatGPT 下随主题语义色自动切换。pill 沿用 bg-risk-*-bg/text-risk-*-deep
// （桥接层已在 gemini.css/chatgpt.css 覆写这两个类，等价于 var 引用）。
export function statusStyle(s: string) {
  switch (s) {
    case "违反": return { pill: "bg-risk-high-bg text-risk-high-deep", border: "border-[var(--theme-danger-line)]", bar: "border-l-[var(--theme-danger)]" };
    case "需确认": return { pill: "bg-risk-med-bg text-risk-med-deep", border: "border-[var(--theme-warning-line)]", bar: "border-l-[var(--theme-warning)]" };
    case "通过": return { pill: "bg-risk-low-bg text-risk-low-deep", border: "border-[var(--theme-success-line)]", bar: "border-l-[var(--theme-success)]" };
    // 中性兜底（原 bg-line-2/text-ink-2/border-l-ink-3 引用不存在的 token = 塌样式，已修）
    default: return { pill: "bg-[var(--theme-surface-3)] text-[var(--theme-text-2)]", border: "border-[var(--theme-border)]", bar: "border-l-[var(--theme-border-strong)]" };
  }
}

export function levelStyle(l: string) {
  if (l === "高") return { pill: "bg-risk-high-bg text-risk-high-deep", dot: "bg-[var(--theme-danger)]" };
  if (l === "中") return { pill: "bg-risk-med-bg text-risk-med-deep", dot: "bg-[var(--theme-warning)]" };
  if (l === "低") return { pill: "bg-risk-low-bg text-risk-low-deep", dot: "bg-[var(--theme-success)]" };
  return { pill: "bg-[var(--theme-surface-3)] text-[var(--theme-text-2)]", dot: "bg-[var(--theme-text-faint)]" };
}
