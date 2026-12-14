// HTML 白名单 sanitize（粘贴 Word → contenteditable + 跨页透传 + 审查页 DOM walker 共用）。
//
// 产品决策 2026-06-28：Word 粘贴的 HTML 带内联 `border:none`、`mso-*` 命名空间、`<o:p>`/`<w:*>`
// 标签，会覆盖类选择器边框 + 污染样式。本模块用 DOMParser 走白名单（保留结构标签 + 剥所有
// style/class/mso-*/外链属性），让粘贴 / 渲染 / 落库 共用同一份"干净 HTML"。
//
// 红线 1：仅显示用，判定层仍只读 full_text 纯文本。
// 红线 2：白名单不含 <img src=>/<a href=>/<script>/<iframe>，原文不引外链资源。

const ALLOWED_TAGS = new Set([
  "TABLE", "THEAD", "TBODY", "TFOOT", "TR", "TH", "TD",
  "P", "BR", "DIV", "SPAN", "STRONG", "B", "EM", "I", "U",
  "H1", "H2", "H3", "H4", "H5", "H6",
  "UL", "OL", "LI", "BLOCKQUOTE", "PRE",
]);
const KEEP_ATTRS_BY_TAG: Record<string, Set<string>> = {
  TD: new Set(["colspan", "rowspan"]), TH: new Set(["colspan", "rowspan"]),
};

function isAllowed(el: Element): boolean {
  return ALLOWED_TAGS.has(el.tagName);
}

// 图片占位块（lib/docx.ts 生成）：矢量图/无法预览的图以带说明的占位呈现，class 须保留才能显示成醒目占位框
const PLACEHOLDER_CLASS = "docx-img-fallback";

function stripAttrs(el: Element) {
  const isPlaceholder = el.tagName === "SPAN" && el.classList.contains(PLACEHOLDER_CLASS);
  const keep = KEEP_ATTRS_BY_TAG[el.tagName] ?? new Set<string>();
  // 收集要删的 attr name（直接 removeAttribute 在遍历中安全）
  const names: string[] = [];
  for (const a of Array.from(el.attributes)) names.push(a.name);
  for (const n of names) {
    if (!keep.has(n.toLowerCase())) el.removeAttribute(n);
  }
  if (isPlaceholder) el.setAttribute("class", PLACEHOLDER_CLASS);
}

function walk(node: Node): Node[] {
  // 返回应替换当前 node 的"输出节点列表"（不允许的元素 → unwrap 成子节点）
  if (node.nodeType === Node.TEXT_NODE) return [node];
  if (node.nodeType !== Node.ELEMENT_NODE) return [];
  const el = node as Element;
  // Word 残留命名空间元素（<o:p>/<w:*>/<xml>）直接删
  if (el.tagName.includes(":") || el.tagName === "XML") return [];
  // 不允许的标签 → unwrap（保留其子节点）
  if (!isAllowed(el)) {
    const out: Node[] = [];
    for (const c of Array.from(el.childNodes)) out.push(...walk(c));
    return out;
  }
  // 允许的标签：剥属性 + 递归子节点
  stripAttrs(el);
  const newChildren: Node[] = [];
  for (const c of Array.from(el.childNodes)) newChildren.push(...walk(c));
  // 清空旧子节点，挂上新的
  while (el.firstChild) el.removeChild(el.firstChild);
  for (const c of newChildren) el.appendChild(c);
  return [el];
}

/** 把 Word HTML（或任何 HTML）走白名单 sanitize 成"干净 HTML 串"。失败/为空返回 ""。 */
export function sanitizeHtml(html: string): string {
  if (!html || !html.trim()) return "";
  try {
    const parser = new DOMParser();
    const doc = parser.parseFromString(html, "text/html");
    const body = doc.body;
    if (!body) return "";
    const out: Node[] = [];
    for (const c of Array.from(body.childNodes)) out.push(...walk(c));
    // 拼回字符串
    const wrap = doc.createElement("div");
    for (const n of out) wrap.appendChild(n);
    return wrap.innerHTML;
  } catch {
    return "";
  }
}
