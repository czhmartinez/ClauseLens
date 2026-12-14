// 审查页双向跳转 + 跳转后短暂高亮（之后恢复标记状态）。
// 主锚点 = 违反/风险条目：点条目 → 原文滚到对应高亮段并闪烁（scrollToDoc）。
// 次要方向 = 点原文高亮 → 左栏对应条目卡滚动并边框强调（scrollToCard）。

// 卡片 → 原文跳转的单一注入点：RuleCard / LegalPanel 全部经 scrollToDoc 定位原文。
// AnnotatedDoc 挂监听把「卡片点击」同步为自己的 activeKey——「点选定位」模式因此只高亮
// 被点的那一处；「全文标注」模式也获得持久 mark-active（滚动后仍能看到当前问题 ↔ 原文对应）。
export const REVEAL_DOC_EVENT = "st:reveal-doc";
export const REVEAL_CARD_EVENT = "st:reveal-card";

type JumpListener = (key: string) => void;
let jumpListener: JumpListener | null = null;

export function setJumpListener(fn: JumpListener | null): void {
  jumpListener = fn;
}

function flashEl(el: HTMLElement): void {
  el.classList.remove("flash-jump");
  void el.offsetWidth;            // 强制 reflow：连点同一目标也能重启动画
  el.classList.add("flash-jump");
  window.setTimeout(() => el.classList.remove("flash-jump"), 1500);
}

// 找最近的可滚动祖先（原文面板 sticky+overflow / 页面 MAIN overflow）。
function findScroller(el: HTMLElement): HTMLElement | null {
  let p = el.parentElement;
  while (p) {
    const oy = getComputedStyle(p).overflowY;
    if ((oy === "auto" || oy === "scroll") && p.scrollHeight > p.clientHeight + 2) return p;
    p = p.parentElement;
  }
  return null;
}

// 把元素滚到其滚动容器的可视中部。手动算位置、直接置 scrollTop 滚容器——不用 scrollIntoView：
// ① sticky + overflow 嵌套面板里 scrollIntoView 常滚错容器（滚 window 而非内层面板）；
// ② 直接置 scrollTop 瞬时落位、所有环境可靠（不依赖 behavior:smooth，部分内核对容器 smooth 无效）。
function scrollToCenter(el: HTMLElement): void {
  const scroller = findScroller(el);
  if (!scroller) {
    el.scrollIntoView({ block: "center" });
    return;
  }
  const er = el.getBoundingClientRect();
  const sr = scroller.getBoundingClientRect();
  scroller.scrollTop = Math.max(0, scroller.scrollTop + (er.top - sr.top) - scroller.clientHeight / 2 + er.height / 2);
}

// 条目 → 原文：滚动右栏原文到对应高亮段并短暂闪烁；闪烁结束自动恢复原标记色。
// G11：新算法已让每条 annot 都有可见徽标（精确/段级 fallback/文末兜底）→ scrollToDoc 应总能命中。
// 仍 miss 的情况只剩 race condition（点击早于渲染）：dev 期 warn 帮调试；prod 静默。
export function scrollToDoc(key: string): void {
  jumpListener?.(key);
  // 窄屏下问题列表与原文是两个页签，目标栏可能是隐藏的：先通知页面切到原文栏再滚动
  document.dispatchEvent(new CustomEvent(REVEAL_DOC_EVENT));
  // 置 activeKey 触发 React 重渲染 → mark 的 className 被重建，flash class 若立即加会被覆盖。
  // 与 scrollToCard 同策略：等 React 提交后再滚 + 闪（点击是离散事件，setTimeout 回调必在提交后）。
  window.setTimeout(() => {
    const el = document.getElementById(`doc-${key}`);
    if (!el) {
      if (import.meta.env.DEV) {
        console.warn(`[jumpDoc] 锚点未找到：doc-${key}（可能 race / 渲染未完成 / key 不一致）`);
      }
      return;
    }
    scrollToCenter(el);
    flashEl(el);
  }, 50);
}

// 按文字在容器内定位（接入页原文预览是可编辑富文本，没有批注锚点）：找到首个命中并选中、滚到可视中部。
// 摘录可能被换行/空白切开，只取前 24 个非空白字符匹配；命中不到返回 false（调用方提示"未能定位"）。
export function scrollToText(root: HTMLElement | null, text: string): boolean {
  const needle = text.replace(/\s+/g, "").slice(0, 24);
  if (!root || !needle) return false;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes: Text[] = [];
  for (let n = walker.nextNode(); n; n = walker.nextNode()) nodes.push(n as Text);
  // 拼接去空白文本并记录每个字符所属节点/偏移，跨节点命中也能还原 Range
  const map: { node: Text; offset: number }[] = [];
  let flat = "";
  for (const node of nodes) {
    const s = node.data;
    for (let i = 0; i < s.length; i++) {
      if (/\s/.test(s[i])) continue;
      flat += s[i];
      map.push({ node, offset: i });
    }
  }
  const at = flat.indexOf(needle);
  if (at < 0) return false;
  const a = map[at], b = map[at + needle.length - 1];
  const range = document.createRange();
  range.setStart(a.node, a.offset);
  range.setEnd(b.node, b.offset + 1);
  const sel = window.getSelection();
  sel?.removeAllRanges();
  sel?.addRange(range);
  const el = a.node.parentElement;
  if (el) scrollToCenter(el);
  return true;
}

// 原文高亮 → 左栏对应条目卡：滚动并边框强调（次要方向）。
export function scrollToCard(key: string): void {
  document.dispatchEvent(new CustomEvent(REVEAL_CARD_EVENT));
  // 窄屏切页签后目标栏才从 display:none 恢复，等提交后再量位置
  window.setTimeout(() => {
    const el = document.getElementById(key);
    if (!el) return;
    scrollToCenter(el);
    flashEl(el);
  }, 50);
}
