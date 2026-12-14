import { tr } from "@/locale/language";
import { useEffect, useState } from "react";
import { MessageSquareText, X } from "lucide-react";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import { useCopilotStore } from "@/store/copilotStore";
// ClauseLens renew 副驾纪律：建·默认展开持久化；可一键收起为 48px 细条（dock 右栏，不遮画布）。
// 收起判定 === 'collapsed'（新用户落展开侧，与原 open 默认 false 不同——副驾是工作台常驻能力，
// 但历史行为是默认关；为不破坏既有用户习惯，持久化缺省仍取 store 初始值）。
/* ── 三主题条件映射（仅形状/结构差异；颜色一律用桥接变量或桥接层已覆写的旧类） ──
   clauselens 分支 = 原类名原值，保证默认主题像素级不变。 */
// 收起 dock：Gemini 半胶囊（Material You 大圆角），ChatGPT 卡片档 12px
const DOCK_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-l-lg",
};
// 消息气泡：Gemini = --gem-r-card 24px，ChatGPT = --cgpt-r-bubble 22px
const BUBBLE_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-lg",
};
// 提问输入框：与 ui/Input 同口径
const COMPOSER_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
// 发送按钮：与 ui/Button 同口径（胶囊）；bg-clay 在 Gemini/ChatGPT 下由桥接层覆写为 var(--theme-primary)，
// text-on-primary 在 ClauseLens 亮/暗均恒为 #FFFFFF（= 原 text-white，像素级不变），Gemini 暗色下反转为深墨保证对比度
const SEND_CLS: Record<DesignSystem, string> = {
    apple: "rounded-md bg-clay text-white",
};
// hover 变体不在桥接覆写范围（桥接只覆写基础类）：clauselens 保原类，新主题走桥接变量
const HOVER_TEXT: Record<DesignSystem, string> = {
    apple: "hover:text-text",
};
const DOCK_HOVER: Record<DesignSystem, string> = {
    apple: "hover:text-clay",
};
// 浮起阴影：clauselens 保留构建期固化的 config 阴影，新主题用各自弥散阴影
const FLOAT_SHADOW: Record<DesignSystem, string> = {
    apple: "shadow-lg",
};
export function CopilotPanel() {
    const { open, busy, messages, toggle, setOpen, clear } = useCopilotStore();
    const [input, setInput] = useState("");
    const ds = useDesignSystem();
    // 持久化只在用户显式操作后写入；初始读一次
    useEffect(() => {
        const saved = window.localStorage.getItem("clauselens-copilot");
        if (saved === "expanded")
            setOpen(true);
        else if (saved === "collapsed")
            setOpen(false);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);
    const persist = (o: boolean) => {
        window.localStorage.setItem("clauselens-copilot", o ? "expanded" : "collapsed");
        document.body.dataset.ai = o ? "expanded" : "collapsed";
    };
    function ask() {
        const q = input.trim();
        if (!q)
            return;
        void run_ask(q);
        setInput("");
    }
    const run = useCopilotStore((s) => s.run);
    function run_ask(q: string) { void run("ask", undefined, q); }
    if (!open) {
        // 收起态 = 48px 细条（钉在右缘，不占画布；tooltip 显名）
        return (<button onClick={() => { toggle(); persist(true); }} title={tr("展开 AI 副驾")} aria-label={tr("展开 AI 副驾")} className={`fixed bottom-6 right-0 z-40 hidden h-28 sm:flex w-12 flex-col items-center justify-center gap-2 ${DOCK_RADIUS[ds]} border border-r-0 border-border bg-[var(--theme-elevated)] text-text-3 ${FLOAT_SHADOW[ds]} ${DOCK_HOVER[ds]}`}>
        <MessageSquareText size={16} aria-hidden/>
        <span className="text-[11px] [writing-mode:vertical-rl]">{"" + tr("AI 副驾") + ""}</span>
      </button>);
    }
    return (<aside aria-label={tr("AI 副驾")} className="fixed inset-x-0 bottom-0 top-14 z-40 flex min-w-0 flex-col border-t border-border bg-surface sm:static sm:h-full sm:w-80 sm:shrink-0 sm:border-l sm:border-t-0 xl:w-96">
      <div className="flex items-center justify-between border-b border-border px-4 py-3">
        <div className="whitespace-nowrap font-medium text-text">{"" + tr("AI 副驾") + ""}</div>
        <div className="flex items-center gap-3 whitespace-nowrap text-xs text-text-3">
          <button onClick={clear} className={HOVER_TEXT[ds]}>{"" + tr("清空") + ""}</button>
          <button onClick={() => { toggle(); persist(false); }} className={`inline-flex items-center gap-1 ${HOVER_TEXT[ds]}`} aria-label={tr("收起副驾")}>
            <X size={13}/>{" " + tr("收起") + "          "}</button>
        </div>
      </div>

      <div className="min-h-0 flex-1 space-y-3 overflow-auto p-4" data-scrollwell>
        {messages.length === 0 && (<div className="text-xs leading-relaxed text-text-3">{"" + tr("在审查结果里划选任意文本，会弹出菜单：改写 / 找内规 / 找常法 / 解释 / 提问；也可在下方就整篇合同直接提问。") + "          "}</div>)}
        {messages.map((m, i) => (<div key={i} className={m.role === "user" ? "text-right" : ""}>
            <div className={`inline-block max-w-[92%] ${BUBBLE_RADIUS[ds]} px-3 py-2 text-[14.5px] leading-relaxed ${m.role === "user" ? "bg-clay-tint text-text" : "bg-surface-2 text-text"}`}>
              <div className="whitespace-pre-wrap text-left">{m.content}</div>
              {m.citations && m.citations.length > 0 && (<div className="mt-1.5 space-y-1 border-t border-border-strong pt-1.5 text-left">
                  {m.citations.map((c, j) => (<div key={j} className="text-[13px] text-text-2">
                      <span className="font-mono text-clay">{c.kind === "rule" ? tr("内规") : tr("法条")} {c.ref}</span>
                      {c.name ? ` · ${c.name}` : ""}{c.detail ? `：${c.detail}` : ""}
                    </div>))}
                </div>)}
              {m.disclaimers && m.disclaimers.length > 0 && (<div className="mt-1.5 text-left text-xs text-text-3">{m.disclaimers.join("　")}</div>)}
            </div>
          </div>))}
        {busy && <div className="text-xs text-text-3">{"" + tr("副驾思考中…") + ""}</div>}
      </div>

      <div className="border-t border-border p-3">
        <div className="flex gap-2">
          <input value={input} onChange={(e) => setInput(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter")
        ask(); }} placeholder={tr("就整篇合同提问…")} className={`flex-1 ${COMPOSER_RADIUS[ds]} border border-border bg-surface px-3 py-2 text-sm text-text`}/>
          <button disabled={busy || !input.trim()} onClick={ask} className={`${SEND_CLS[ds]} px-3 py-2 text-sm disabled:opacity-50`}>{"" + tr("发送") + ""}</button>
        </div>
      </div>
    </aside>);
}
