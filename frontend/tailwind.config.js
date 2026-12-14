/**
 * Design-ClauseLens2030 · Claude 视觉语言 · tokens 唯一真源(与 spec v1.5 §03/§04 对齐)
 * 参考 reference/UI设计规范_v1.5.html :root 与 [data-theme="dark"]
 *
 * 语义命名(业务层只引用语义 token,禁硬编码 hex、禁新增色相):
 *   paper        暖米白底
 *   surface      卡/面板白  ·  surface-2 表头/斑马  ·  surface-3 密封条/占位
 *   text / text-2 / text-3 / muted  墨轴(暖,无冷灰)
 *   clay         赤陶主色(=brand-orange · 主按钮/品牌/焦点)
 *   clay-tint    浅色赤陶次色(浅底)
 *   danger / success / warning / info + shade scale
 *   border / border-strong / border-subtle  发丝线优先
 */
import containerQueries from "@tailwindcss/container-queries";

// Keep utility classes, including slash-opacity variants, on the active palette.
const token = (name) => ({ opacityValue } = {}) => {
  const color = `var(--theme-${name})`;
  return opacityValue === undefined || opacityValue === "1"
    ? color
    : `color-mix(in srgb, ${color} calc(${opacityValue} * 100%), transparent)`;
};

export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        paper: token("bg"),
        surface: { DEFAULT: token("surface"), "2": token("surface-2"), "3": token("surface-3") },
        sidebar: "#1C2027", // Invariant backdrop for transient selection controls.
        text: { DEFAULT: token("text"), "2": token("text-2"), "3": token("text-3") },
        muted: token("text-muted"),
        faint: token("text-faint"),
        clay: {
          DEFAULT: token("primary"), "50": token("primary-soft"), "100": token("primary-soft"),
          "300": "#93BDF3", "500": token("primary"), "700": token("primary-hover"), "900": "#0B3D79",
          tint: token("primary-soft"), tint2: token("surface-2"),
        },
        danger: {
          DEFAULT: token("danger"), "50": token("danger-bg"), "200": "#EBA99D", "300": "#D46A57",
          "500": token("danger"), "700": token("danger"), bg: token("danger-bg"), line: token("danger-line"),
        },
        success: {
          DEFAULT: token("success"), "50": token("success-bg"), "200": "#C3CDA9", "300": "#9BAA7C",
          "500": token("success"), "700": token("success"), bg: token("success-bg"), line: token("success-line"),
        },
        warning: {
          DEFAULT: token("warning"), "50": token("warning-bg"), "200": token("warning-line"), "300": "#D2A85C",
          "500": token("warning"), "700": token("warning"), bg: token("warning-bg"), line: token("warning-line"),
        },
        info: { DEFAULT: token("info"), bg: token("info-bg") },
        manila: token("warning-bg"),

        // ── 品牌印章(朱砂) ──────────────────────────────────────────────────
        seal: { DEFAULT: "#9E2C20", line: "#FBE5D9" },   // Layout 印章 marque 底/描边

        // ── 风险色带(审查状态/风险等级 · 文字=deep、底=bg、边=line) ─────────
        risk: {
          high: { DEFAULT: token("danger"), deep: token("danger"), bg: token("danger-bg"), line: token("danger-line") },
          med: { DEFAULT: token("warning"), deep: token("warning"), bg: token("warning-bg"), line: token("warning-line") },
          low: { DEFAULT: token("success"), deep: token("success"), bg: token("success-bg"), line: token("success-line") },
        },

        // ── 侧栏(固定暗面板 · 亮暗主题共用) ─────────────────────────────────
        side: {
          DEFAULT: "#1C2027",
          text: "#C7CCD6", bright: "#F2F4F7", active: "#F0E7D3",
          muted: "#9AA1AF", faint: "#7E8593", dim: "#6E7585",
        },

        // ── Borders(发丝线优先) ───────────────────────────────────────────────
        border: { DEFAULT: token("border"), strong: token("border-strong"), subtle: token("border-subtle") },
      },

      fontFamily: {
        // Shared typeface for legacy heading, label and number styles; code uses the semantic CSS stack.
        sans: ["var(--theme-font-sans)"],
        serif: ["var(--theme-font-sans)"],
        mono: ["var(--theme-font-sans)"],
        num: ["var(--theme-font-sans)"],
      },
      fontSize: {
        // Display / H1..H3 / Body / Sm / Cap / Eyebrow / Code — 与 spec v1.5 对齐
        display: ["2.125rem", "1.2"],       // Display 34 → H1 级
        h1: ["1.625rem", "1.25"],           // H1 26
        h2: ["1.3125rem", "1.3"],           // H2 21
        h3: ["0.9375rem", "1.4"],           // H3 15
        xs: ["0.8125rem", "1.3"],           // Sm 13
        sm: ["0.9375rem", "1.5"],           // Body/UI 15
        base: ["1.03125rem", "1.6"],        // Reading 16.5
        lg: ["1.1875rem", "1.85rem"],       // 19
        xl: ["1.375rem", "1.95rem"],        // 22
        "2xl": ["1.625rem", "2.15rem"],     // 26
        "3xl": ["2rem", "2.45rem"],         // 32
        "4xl": ["2.75rem", "3.25rem"],      // 44
        cap: ["0.75rem", "1.4"],            // Caption 12
        eyebrow: ["0.6875rem", "1.3"],      // Eyebrow 11
        code: ["0.8125rem", "1.6"],         // Code 13
        kpi: ["1.625rem", "1.1"],           // KPI val 26
      },
      borderRadius: {
        // 圆角走主题桥接变量：Gemini/ChatGPT 的卡片与控件圆角各自不同，写死 px 会让外圆内方差 2-4px。
        // ClauseLens 的变量值 4/6/8/12px 与原写死值一致（像素级不变）。圆角用 var() 安全，不涉及 rgb(var()) 颜色注入的坑。
        xs: "4px",                          // 进度条/徽标内标（各主题通用，不随主题）
        sm: "var(--theme-radius-sm)",       // 按钮/输入小尺寸
        md: "var(--theme-radius-md)",       // 按钮/输入
        lg: "var(--theme-radius-lg)",       // 卡片/面板
        xl: "var(--theme-radius-xl)",       // 模态/抽屉
        pill: "var(--theme-radius-pill)",   // 药丸
        bubble: "10px",                     // 气泡/Toast
      },
      boxShadow: {
        none: "none",
        sm: "0 1px 2px rgba(20,20,19,.06), 0 1px 3px rgba(20,20,19,.04)",
        DEFAULT: "0 2px 6px rgba(20,20,19,.06), 0 8px 24px rgba(20,20,19,.07)",
        lg: "0 8px 26px rgba(20,20,19,.10)",
        glow: "0 0 0 1px var(--clay)",
      },
      letterSpacing: { eyebrow: ".12em" },
      lineHeight: { tight: "1.2", heading: "1.3", read: "1.75" },
      maxWidth: { prose: "70ch" },
      transitionDuration: { fast: "120ms", base: "200ms", slow: "320ms" },
      transitionTimingFunction: {
        DEFAULT: "cubic-bezier(.4,0,.2,1)",
        out: "cubic-bezier(.22,.61,.36,1)",
        outback: "cubic-bezier(.34,1.36,.64,1)",
      },
      zIndex: {
        sticky: "20", dropdown: "100", popover: "200",
        drawer: "900", modal: "1000", toast: "1100", tooltip: "1200",
      },
      keyframes: {
        flashJump: {
          "0%": { boxShadow: "0 0 0 0 rgba(7,88,191,0)" },
          "12%": { boxShadow: "0 0 0 3px rgba(7,88,191,.55)" },
          "100%": { boxShadow: "0 0 0 0 rgba(7,88,191,0)" },
        },
        fadeUpIn: {
          from: { opacity: "0", transform: "translateY(4px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
      },
      animation: {
        flashJump: "flashJump 1.4s ease-out",
        fadeUp: "fadeUpIn var(--dur-base) var(--ease-out) both",
      },
    },
  },
  plugins: [containerQueries],
};
