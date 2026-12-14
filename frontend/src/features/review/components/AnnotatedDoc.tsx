import { getLocale, tr } from "@/locale/language";
import { type JSX, useEffect, useMemo, useState } from "react";
import type { ReviewResult } from "@/lib/types";
import { sanitizeHtml } from "@/lib/htmlSanitize";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import { badgeColor, buildAnnots, collectAnnots, levelClass, ordGlyph, toneClass, type AnnotResolved, type AnnotSeg, } from "./annotate";
import { setJumpListener } from "./jumpDoc";
function annotationLabel(text: string): string {
    if (getLocale() !== "en") return text;
    const policy = /^内规：(.+)（([^（）]+)）$/u.exec(text);
    if (policy) return `Policy: ${tr(policy[1])} (${tr(policy[2])})`;
    const legal = /^常法：(.+)$/u.exec(text);
    if (legal) return `Legal: ${legal[1]}`;
    return tr(text);
}
export type HighlightMode = "spotlight" | "map";
// 容器 chrome 分化（mark-*/ord-badge/cv-chunk 功能类名不动，颜色走桥接）：
// Gemini 24px + 柔影（Material 卡片）；ChatGPT 12px 无装饰影；ClauseLens 原值 8px 发丝线。
const PANEL_CHROME: Record<DesignSystem, string> = {
    apple: "rounded-lg",
};
// 头部模式切换（segmented）：Gemini/ChatGPT 胶囊，ClauseLens 原值。
const TOGGLE_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
const TOGGLE_BTN_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded",
};
// 文档级问题条：次级容器圆角。
const STRIP_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
interface Props {
    result: ReviewResult;
    fullText: string;
    fullHtml?: string;
    onJump: (key: string) => void;
    /** 受控高亮模式。缺省 "map"（全文标注，原行为）；ReviewPage 传 "spotlight"（点选定位）作默认体验。 */
    mode?: HighlightMode;
    /** 提供时在栏头显示「点选定位 / 全文标注」切换开关（受控）；RevisionPage 不传 = 固定全文标注。 */
    onModeChange?: (m: HighlightMode) => void;
    /** 作为父网格的子网格（两行：图例头 / 滚动正文）。审查页左栏「结论头」与本栏图例头共用第一行，
     *  两栏分隔线因此天然对齐；不传则保持自带 flex 纵向布局（修订页）。className 用于父网格定位。 */
    subgrid?: boolean;
    className?: string;
    /** 合同内嵌图片的本地 OCR 文本（extracted_facts.ocr_texts）；仅供人工核对，不参与任何判定，不显示图片本身。 */
    ocrTexts?: string[];
}
/**
 * 审查页 / 修订页右栏的批注组件。
 *
 * 路径 1（fullHtml 非空，粘贴 Word 含表格）：把 sanitize 后的 HTML 用 DOMParser 解析，
 * 递归遍历 DOM：结构性节点（table/tr/td/p 等）原样保留；text node 按 segs 切片
 * 注入 `<mark>` + ord 徽标。表格视觉与接入页一致（共享 .rich-original / .annotated-html CSS）。
 *
 * 路径 2（fullText only，历史合同无 HTML）：whitespace-pre-wrap 纯文本切片渲染，
 * 同样的 ord 徽标和 fallback 虚线下划线。
 *
 * 共用 buildAnnots：
 * - 1-based ordinal 序号 #1..#N，左右共用；
 * - 分级定位：exact 实色 / window·partial 实色+底部虚线 / segment 淡底+虚线（推断如实标注）；
 * - 完全失配的 risk 进顶部「文档级问题条」（原文缺失/未定位），仍带可见徽标 + 可点跳。
 *
 * 升级2（2026-07-30）：
 * - 同步高亮：点 mark/徽标 → 内部 activeKey 持久高亮（mark-active），与 1.5s flash 并存，
 *   用户滚动后仍能找到"当前选中问题 ↔ 原文"对应关系；
 * - 大文档分段渲染：fullText > 20000 字时按段落块（~4000 字）包
 *   content-visibility:auto 容器，纯 CSS 跳过屏外渲染，零依赖；小文档行为不变。
 *
 * 双模式（2026-08-13，产品决策需求）：
 * - 点选定位（spotlight）：原文零高亮。点左侧问题卡 → scrollToDoc 经 jumpDoc 监听置 activeKey
 *   → 跳转并**仅**高亮该处（徽标 + 持久 mark-active + flash 脉冲）。静默锚点仍带 doc-id，
 *   保证 scrollToDoc 全部命中。
 * - 全文标注（map）：原行为，所有问题处高亮，点高亮回跳问题卡；原文缺失/未定位的问题
 *   在顶部「文档级问题条」列出（这类问题没有原文锚点，条内 chip 就是它们的锚）。
 */
export function AnnotatedDoc({ result, fullText, fullHtml, onJump, mode = "map", onModeChange, subgrid = false, className = "", ocrTexts = [] }: Props) {
    const ds = useDesignSystem();
    const { segs, unlocated, nMarks, sanitized } = useMemo(() => {
        const sources = collectAnnots(result, true);
        const sanitized = (fullHtml && fullHtml.trim()) ? sanitizeHtml(fullHtml) : "";
        // 锚点定位基于纯文本坐标；HTML 视图也用 fullText 找位置然后映射回 text node
        const { segs, unlocated, ranges } = buildAnnots(fullText, sources);
        return { segs, unlocated, nMarks: ranges.length, sanitized };
    }, [result, fullText, fullHtml]);
    // 同步高亮（组件自治）：先置 active 再调父 onJump（跳左栏卡片）
    const [activeKey, setActiveKey] = useState<string | null>(null);
    // 卡片 → 原文跳转（RuleCard/LegalPanel 都经 scrollToDoc）同步 activeKey：
    // 点选定位模式下仅高亮被点的那一处；全文标注模式下也获得持久 mark-active。
    useEffect(() => {
        setJumpListener((key) => setActiveKey(key));
        return () => setJumpListener(null);
    }, []);
    function handleJump(key: string) {
        setActiveKey(key);
        onJump(key);
    }
    if (!fullText.trim()) {
        return (<div className={`min-w-0 border border-border-strong bg-surface px-4 py-3 text-sm text-text-2 ${PANEL_CHROME[ds]} ${className}`}>{"" + tr("无合同正文可批注（重新发起一次审查即可加载全文）。") + "      "}</div>);
    }
    return (<div className={`${subgrid ? "row-span-2 grid min-h-0 grid-cols-[minmax(0,1fr)] grid-rows-subgrid" : "flex h-full flex-col"} min-w-0 overflow-hidden border border-border-strong bg-paper ${PANEL_CHROME[ds]} ${className}`}>
      <Header mode={mode} onModeChange={onModeChange}/>
      <div className="min-h-0 min-w-0 flex-1 overflow-auto px-4 py-4 [overflow-wrap:anywhere] sm:px-5">
        {unlocated.length > 0 && (<UnlocatedStrip unlocated={unlocated} onJump={handleJump}/>)}
        {/* 零锚点诚实态：本记录没有任何可定位的原文引用（LLM 判定当时不可用无证据摘录 /
            问题均为缺失类无原文可锚 / 常法未出带摘录的风险）——明示而非让模式开关看似失效。
            判据是真实标注数 nMarks（ranges），不是 segs——无标注时 segs 仍有一段全文纯文本。 */}
        {nMarks === 0 && unlocated.length === 0 && (<div className="note warn" role="note">{"" + tr("本记录没有可定位的原文引用——内规判定当时 LLM 不可用（无证据摘录），或问题均为「缺失类」 （缺字段/缺条款，原文中本就没有对应文字），常法也没有带来源摘录的风险。 点选定位 / 全文标注在此记录上没有可高亮的内容；左侧问题卡的结论不受影响。") + "          "}</div>)}
        {sanitized ? (<HtmlView html={sanitized} segs={segs} onJump={handleJump} activeKey={activeKey} mode={mode} chunked={fullText.length > CHUNK_THRESHOLD}/>) : (<TextView segs={segs} onJump={handleJump} activeKey={activeKey} mode={mode} chunked={fullText.length > CHUNK_THRESHOLD}/>)}
        {ocrTexts.length > 0 && <OcrSection texts={ocrTexts}/>}
      </div>
    </div>);
}
// 三态图例：实色=精确引用 / 虚线=推断位置（窗口·截断·段推断）/ 顶部条=未定位。文案如实。
// 点选定位模式下原文无底色，图例换为一句话说明；切换开关受控显示（RevisionPage 不传）。
function Header({ mode, onModeChange }: {
    mode: HighlightMode;
    onModeChange?: (m: HighlightMode) => void;
}) {
    const ds = useDesignSystem();
    return (<div className="sticky top-0 z-10 flex min-w-0 shrink-0 flex-wrap content-center items-center gap-x-3 gap-y-1 border-b border-border-strong bg-[color-mix(in_srgb,var(--theme-bg)_95%,transparent)] px-5 py-3 text-[13px] text-text-3 backdrop-blur">
      {mode === "map" ? (<>
          <span className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-danger-bg"/>{"" + tr("违反 / 高风险") + ""}</span>
          <span className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-warning-bg"/>{"" + tr("需确认 / 中风险") + ""}</span>
          <span className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-success-bg"/>{"" + tr("低风险") + ""}</span>
          <span className="flex items-center gap-1.5" title={tr("高亮与原文引用逐字对应")}>
            <span className="inline-block h-2.5 w-4 rounded-sm bg-warning-bg"/>{"" + tr("实色＝精确引用") + "          "}</span>
          <span className="flex items-center gap-1.5" title={tr("AI 转述与原文有差异，按首尾/关键词推断的范围，请人工核对")}>
            <span className="mark-fallback inline-block h-2.5 w-4 rounded-sm bg-[color-mix(in_srgb,var(--theme-warning-bg)_50%,transparent)]"/>{"" + tr("虚线＝推断位置") + "          "}</span>
          <span className="flex items-center gap-1.5">{"" + tr("顶部条＝原文缺失/未定位") + ""}</span>
        </>) : (<span className="min-w-0 flex-1 basis-48 [overflow-wrap:anywhere]" title={tr("原文保持干净；点左侧任一问题，跳转并仅高亮那一处（框线为当前选中，可再点回跳问题卡）")}>{"" + tr("点左侧问题 → 定位并仅高亮该处 · 顶部条＝原文缺失/未定位") + "        "}</span>)}
      {onModeChange && (<div className={`ml-auto flex max-w-full flex-wrap items-center border border-border-strong bg-surface p-0.5 ${TOGGLE_RADIUS[ds]}`} role="group" aria-label={tr("原文高亮模式")}>
          <button type="button" onClick={() => onModeChange("spotlight")} className={mode === "spotlight"
                ? `${TOGGLE_BTN_RADIUS[ds]} bg-clay px-2 py-0.5 font-medium text-[var(--theme-text-on-primary)]`
                : `${TOGGLE_BTN_RADIUS[ds]} px-2 py-0.5 hover:text-[var(--theme-text)]`} title={tr("问题在前、原文在后：原文保持干净，点哪个问题就跳转并仅高亮那一处")}>{"" + tr("点选定位") + "          "}</button>
          <button type="button" onClick={() => onModeChange("map")} className={mode === "map"
                ? `${TOGGLE_BTN_RADIUS[ds]} bg-clay px-2 py-0.5 font-medium text-[var(--theme-text-on-primary)]`
                : `${TOGGLE_BTN_RADIUS[ds]} px-2 py-0.5 hover:text-[var(--theme-text)]`} title={tr("原文在前、问题在后：原文全部问题处高亮，点高亮弹出对应问题；原文缺失的问题在顶部条列出")}>{"" + tr("全文标注") + "          "}</button>
        </div>)}
    </div>);
}
// ---------- 大文档分段渲染（content-visibility 跳过屏外渲染，零依赖） ----------
const CHUNK_THRESHOLD = 20000; // 超过此长度启用分块
const CHUNK_SIZE = 4000; // 每块目标字符数（按 seg 边界聚合）
function chunkSegs(segs: AnnotSeg[]): AnnotSeg[][] {
    const chunks: AnnotSeg[][] = [];
    let cur: AnnotSeg[] = [];
    let len = 0;
    for (const s of segs) {
        cur.push(s);
        len += s.text.length;
        // 在段落边界（双换行/句末）且够长时切块，避免从句子中间截断
        if (len >= CHUNK_SIZE && /(\n{2,}|[。！？；]\n?)$/.test(s.text)) {
            chunks.push(cur);
            cur = [];
            len = 0;
        }
    }
    if (cur.length)
        chunks.push(cur);
    return chunks;
}
// ---------- 图片 OCR 识别（只读，折叠） ----------
// Word 内嵌的图片（价格表截图、盖章页等）正文里没有文字，只能靠本地 OCR 读出来；原文栏不显示图片本身，
// 这里列出识别结果供人工对照。OCR 可能误识别，不参与内规/常法判定（价税勾稽等只读正文）。
function OcrSection({ texts }: {
    texts: string[];
}) {
    return (<details className="mt-5 border-t border-border-strong pt-3 text-xs text-text-2">
      <summary className="cursor-pointer select-none font-medium text-text-2">{"" + tr("图片 OCR 识别（仅供核对）·") + " "}{texts.length}{" " + tr("段") + "      "}</summary>
      <div className="mt-2 space-y-1.5">
        {texts.map((t, i) => (<div key={i} className="whitespace-pre-wrap rounded-[var(--theme-radius-md)] border border-border-strong bg-surface-2 px-3 py-2 text-sm text-text-2">
            <span className="mr-1.5 text-text-3">{"" + tr("图") + " "}{i + 1}</span>{t}
          </div>))}
      </div>
      <div className="mt-1.5 text-text-3">{"" + tr("本地 OCR 识别，图片不出境；可能误识别，不参与审查判定。") + ""}</div>
    </details>);
}
// ---------- 纯文本视图（无 HTML 时的兼容路径） ----------
function TextView({ segs, onJump, activeKey, mode, chunked }: {
    segs: AnnotSeg[];
    onJump: (key: string) => void;
    activeKey: string | null;
    mode: HighlightMode;
    chunked: boolean;
}) {
    const blocks = useMemo(() => (chunked ? chunkSegs(segs) : [segs]), [segs, chunked]);
    let base = 0;
    return (<div className="whitespace-pre-wrap text-[15px] leading-7 text-text">
      {blocks.map((block, bi) => {
            const start = base;
            base += block.length;
            const inner = block.map((s, i) => {
                const a = s.a;
                if (!a)
                    return <span key={start + i}>{s.text}</span>;
                return (<MarkSpan key={start + i} a={a} text={s.text} aliases={s.aliases} onJump={onJump} activeKey={activeKey} mode={mode}/>);
            });
            return chunked ? <div key={bi} className="cv-chunk">{inner}</div> : <span key={bi}>{inner}</span>;
        })}
    </div>);
}
// ---------- HTML 视图（粘贴 Word 表格保留） ----------
interface CursorState {
    segs: AnnotSeg[];
    segIdx: number; // 当前 segs 索引
    offsetInSeg: number; // 当前 seg 已消费的字符数
    outNodes: (string | JSX.Element)[];
    keyCounter: {
        v: number;
    };
}
function HtmlView({ html, segs, onJump, activeKey, mode, chunked }: {
    html: string;
    segs: AnnotSeg[];
    onJump: (key: string) => void;
    activeKey: string | null;
    mode: HighlightMode;
    chunked: boolean;
}) {
    const rendered = useMemo(() => renderHtmlWithSegs(html, segs, onJump, activeKey, mode, chunked), [html, segs, onJump, activeKey, mode, chunked]);
    return <div className="annotated-html">{rendered}</div>;
}
function renderHtmlWithSegs(html: string, segs: AnnotSeg[], onJump: (key: string) => void, activeKey: string | null, mode: HighlightMode, chunked: boolean): JSX.Element {
    let doc: Document;
    try {
        doc = new DOMParser().parseFromString(html, "text/html");
    }
    catch {
        // sanitize 后仍解析失败 → 降级纯文本视图
        return <TextView segs={segs} onJump={onJump} activeKey={activeKey} mode={mode} chunked={chunked}/>;
    }
    const cursor: CursorState = { segs, segIdx: 0, offsetInSeg: 0, outNodes: [], keyCounter: { v: 0 } };
    // 顶层节点按文本长度聚合分块（content-visibility 跳过屏外块），小文档单块行为不变
    const CHUNK_NODES = 60;
    let children: (string | JSX.Element)[] = [];
    let chunkLen = 0;
    let blockIdx = 0;
    const flush = () => {
        if (!chunked || children.length === 0)
            return;
        const block = children;
        children = [];
        cursor.outNodes.push(<div key={`blk${blockIdx++}`} className="cv-chunk">{block}</div>);
    };
    for (const node of Array.from(doc.body.childNodes)) {
        const r = renderNode(node, cursor, onJump, activeKey, mode);
        if (r != null) {
            children.push(r);
            chunkLen += node.textContent?.length ?? 0;
            if (chunked && (chunkLen >= CHUNK_SIZE || children.length >= CHUNK_NODES)) {
                flush();
                chunkLen = 0;
            }
        }
    }
    if (chunked) {
        flush();
        return <>{cursor.outNodes}</>;
    }
    return <>{children}</>;
}
function renderNode(node: Node, cursor: CursorState, onJump: (key: string) => void, activeKey: string | null, mode: HighlightMode): string | JSX.Element | null {
    if (node.nodeType === Node.TEXT_NODE) {
        return renderTextNode(node.textContent ?? "", cursor, onJump, activeKey, mode);
    }
    if (node.nodeType !== Node.ELEMENT_NODE)
        return null;
    const el = node as Element;
    const tag = el.tagName.toLowerCase();
    const children: (string | JSX.Element)[] = [];
    for (const c of Array.from(el.childNodes)) {
        const r = renderNode(c, cursor, onJump, activeKey, mode);
        if (r != null)
            children.push(r);
    }
    const key = `n${cursor.keyCounter.v++}`;
    // 仅渲染白名单标签（已经过 sanitize 但保险起见）
    switch (tag) {
        case "table": return <table key={key}>{children}</table>;
        case "thead": return <thead key={key}>{children}</thead>;
        case "tbody": return <tbody key={key}>{children}</tbody>;
        case "tfoot": return <tfoot key={key}>{children}</tfoot>;
        case "tr": return <tr key={key}>{children}</tr>;
        case "th": return <th key={key} colSpan={(el as HTMLTableCellElement).colSpan} rowSpan={(el as HTMLTableCellElement).rowSpan}>{children}</th>;
        case "td": return <td key={key} colSpan={(el as HTMLTableCellElement).colSpan} rowSpan={(el as HTMLTableCellElement).rowSpan}>{children}</td>;
        case "p": return <p key={key}>{children}</p>;
        case "br": return <br key={key}/>;
        case "strong":
        case "b": return <strong key={key}>{children}</strong>;
        case "em":
        case "i": return <em key={key}>{children}</em>;
        case "u": return <u key={key}>{children}</u>;
        case "h1": return <h1 key={key}>{children}</h1>;
        case "h2": return <h2 key={key}>{children}</h2>;
        case "h3": return <h3 key={key}>{children}</h3>;
        case "h4": return <h4 key={key}>{children}</h4>;
        case "h5": return <h5 key={key}>{children}</h5>;
        case "h6": return <h6 key={key}>{children}</h6>;
        case "ul": return <ul key={key}>{children}</ul>;
        case "ol": return <ol key={key}>{children}</ol>;
        case "li": return <li key={key}>{children}</li>;
        case "blockquote": return <blockquote key={key}>{children}</blockquote>;
        case "pre": return <pre key={key}>{children}</pre>;
        case "div":
        case "span":
        default: return <span key={key}>{children}</span>;
    }
}
function renderTextNode(text: string, cursor: CursorState, onJump: (key: string) => void, activeKey: string | null, mode: HighlightMode): JSX.Element | string {
    // 沿着 segs 流消费 text 长度，按需切出 mark/普通片段
    const out: (string | JSX.Element)[] = [];
    let remaining = text;
    while (remaining.length > 0 && cursor.segIdx < cursor.segs.length) {
        const seg = cursor.segs[cursor.segIdx];
        const segRest = seg.text.length - cursor.offsetInSeg;
        if (segRest <= 0) {
            // 当前 seg 用完（零宽 fallback：text=""），仍要渲染锚点徽标
            if (seg.a && cursor.offsetInSeg === 0 && seg.text.length === 0) {
                out.push(renderMark(seg.a, "", seg.aliases, cursor.keyCounter, onJump, activeKey, mode));
            }
            cursor.segIdx++;
            cursor.offsetInSeg = 0;
            continue;
        }
        const take = Math.min(segRest, remaining.length);
        const chunk = remaining.slice(0, take);
        if (seg.a) {
            // 标注段 → 包 mark；ord 徽标只在 seg 起点（offsetInSeg==0）显示一次
            const showBadge = cursor.offsetInSeg === 0;
            out.push(renderMark(seg.a, chunk, showBadge ? seg.aliases : undefined, cursor.keyCounter, onJump, activeKey, mode, !showBadge));
        }
        else {
            out.push(<span key={`t${cursor.keyCounter.v++}`}>{chunk}</span>);
        }
        cursor.offsetInSeg += take;
        remaining = remaining.slice(take);
        if (cursor.offsetInSeg >= seg.text.length) {
            cursor.segIdx++;
            cursor.offsetInSeg = 0;
        }
    }
    // 跨过所有 segs 后仍有 remaining（HTML 比 fullText 长，例如表格里换行/空白处理差异）→ 原样附加
    if (remaining.length > 0)
        out.push(<span key={`t${cursor.keyCounter.v++}`}>{remaining}</span>);
    return <>{out}</>;
}
// ---------- 基础渲染件 ----------
function MarkSpan({ a, text, aliases, onJump, activeKey, mode }: {
    a: AnnotResolved;
    text: string;
    aliases?: AnnotResolved[];
    onJump: (key: string) => void;
    activeKey: string | null;
    mode: HighlightMode;
}) {
    return renderMark(a, text, aliases, { v: 0 }, onJump, activeKey, mode);
}
function renderMark(a: AnnotResolved, text: string, aliases: AnnotResolved[] | undefined, keyCounter: {
    v: number;
}, onJump: (key: string) => void, activeKey: string | null, mode: HighlightMode, suppressBadge = false): JSX.Element {
    const active = activeKey != null && (a.key === activeKey || (aliases?.some((al) => al.key === activeKey) ?? false));
    if (mode === "spotlight" && !active) {
        // 点选定位：静默锚点——原文零高亮，仅保留 doc-id 让 scrollToDoc 必中；
        // 零宽 alias 锚点同样保留（重叠区间里每条问题都能被卡片跳转命中）。
        return (<span key={`m${keyCounter.v++}`} id={`doc-${a.key}`}>
        {aliases?.map((al) => (<span key={`al-${al.key}`} id={`doc-${al.key}`} aria-hidden="false"/>))}
        {text}
      </span>);
    }
    const cls = `cursor-pointer rounded-sm px-0.5 ${toneClass(a.tone)} ${levelClass(a.matchLevel)} ${active ? "mark-active" : ""}`;
    const levelTip = a.matchLevel === "exact" ? "精确引用"
        : a.matchLevel === "window" ? "推断位置 · AI 转述省略了中间内容，高亮为其对应原文范围"
            : a.matchLevel === "partial" ? "推断位置 · 仅部分命中，请人工核对"
                : "推断位置 · 按关键词命中的整段，请人工核对";
    return (<mark key={`m${keyCounter.v++}`} id={`doc-${a.key}`} title={`${annotationLabel(a.label)} · ${tr(levelTip)}`} onClick={(e) => { e.stopPropagation(); onJump(a.key); }} className={cls}>
      {!suppressBadge && (<OrdBadge ord={a.ord} tone={a.tone} title={`${a.kindLabel ? tr(a.kindLabel) + " · " : ""}#${a.ord} ${annotationLabel(a.label)} · ${tr(levelTip)}`}/>)}
      {/* aliases：同区间重叠的其他 annot，挂零宽锚点 + 紧跟徽标 */}
      {aliases?.map((al) => (<span key={`al-${al.key}`} id={`doc-${al.key}`} aria-hidden="false" className={activeKey === al.key ? "mark-active rounded-sm" : ""}>
          <OrdBadge ord={al.ord} tone={al.tone} title={`${tr(al.kindLabel ?? "")} · #${al.ord} ${annotationLabel(al.label)}`} onClick={(e) => { e.stopPropagation(); onJump(al.key); }}/>
        </span>))}
      {text}
    </mark>);
}
function OrdBadge({ ord, tone, title, onClick }: {
    ord: number;
    tone: "high" | "med" | "low";
    title: string;
    onClick?: (e: React.MouseEvent) => void;
}) {
    return (<span className={`ord-badge ${badgeColor(tone)}`} title={title} onClick={onClick} role={onClick ? "button" : undefined}>
      {ordGlyph(ord)}
    </span>);
}
// ---------- 文档级问题条（原文缺失/未定位兜底区，置顶） ----------
//
// 这类问题（如"缺少争议解决条款"）的共性是**没有原文锚点**，正文里无处高亮——这正是
// 全文标注模式的固有短板。解决：置顶列出可点击 chip（id 保持 doc-${key}，卡片反向跳转
// 同样能落到这里），点 chip 打开对应问题卡。点选定位模式同样保留（原文干净时唯一例外，
// 如实展示无法定位的问题，不假装它们不存在）。
function UnlocatedStrip({ unlocated, onJump }: {
    unlocated: AnnotResolved[];
    onJump: (key: string) => void;
}) {
    const ds = useDesignSystem();
    return (<div className={`mb-4 border border-border-strong bg-surface px-3 py-2 text-xs leading-relaxed text-text-3 ${STRIP_RADIUS[ds]}`}>
      <div className="mb-1.5 font-medium text-text-2">{"" + tr("文档级问题 ·") + " "}{unlocated.length}{" " + tr("条（原文缺失或 AI 转述与原文差异过大，无法在正文标注，请按问题描述人工核对）：") + "      "}</div>
      <div className="flex flex-wrap gap-1.5">
        {unlocated.map((a) => (<span key={a.key} id={`doc-${a.key}`} role="button" tabIndex={0} className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-border-strong bg-paper px-2.5 py-1 hover:border-[var(--theme-primary)] hover:bg-[var(--theme-primary-soft)]" title={annotationLabel(a.label)} onClick={() => onJump(a.key)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            onJump(a.key);
        } }}>
            <OrdBadge ord={a.ord} tone={a.tone} title={annotationLabel(a.label)}/>
            <span className="text-text-2">{annotationLabel(a.label)}</span>
          </span>))}
      </div>
    </div>);
}
