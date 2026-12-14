// 公共批注算法（AnnotatedDoc + RevisionPage.DiffTab 共用）。
//
// 产品决策 2026-06-28 重构：
// 1) **统一 1-based ordinal**：所有 annot 按"在原文中出现的位置"分配序号 #1..#N；左侧条目卡和
//    右侧原文锚点共用同一序号——视觉对应一一致（左 #5 ↔ 右 ⑤）。
// 2) **绝不静默丢锚点**：精确 indexOf → 宽松正则 → segment 关键词推断 → 文末保底，**每条都有
//    可见徽标 + 可跳转 id**（带 data-fallback 虚线下划线区分"段级推断"vs"精确匹配"）。
// 3) **HTML 视图友好**：buildAnnotatedSegs 返回纯文本段切片；AnnotatedDoc HTML-aware 模式
//    自己把切片喂给 DOM walker，只在 text node 上插 mark + ord 徽标，表格 / 段落结构原样保留。
//
// 升级2（2026-07-30）分级定位：**matchLevel 五级如实标注**（数据真实纪律：推断就是推断）——
//   exact   精确/宽松正则命中原文引用；
//   window  AI 转述省略中间内容，首尾窗口命中（高亮覆盖被省略区间，正确行为）；
//   partial 仅单端命中，截断区间；
//   segment 精确全失配，关键词推断出的整段（淡高亮+虚线）；
//   none    完全未定位 → 文末透明列出。
// fallback 字段保留兼容旧渲染：window/partial/segment/none 均 fallback=true。
//
// 红线零影响：算法层不动确定性执行器 / 路由 / grounding。

import type { ReviewResult } from "@/lib/types";
import { findBestSegment, findInText, type MatchLevel as AnchorLevel } from "./anchor";

export type AnnotTone = "high" | "med" | "low";
export type AnnotMatchLevel = AnchorLevel | "segment" | "none";

export interface AnnotSource {
  key: string;                  // 唯一锚点 id（用于 doc-${key} / scrollToCard）
  text: string;                 // 引用原文（指 problematic_text / evidence）
  tone: AnnotTone;
  label: string;                // 鼠标 hover 提示 + 文末未定位列出
  kindLabel?: string;           // "内规" / "常法"——徽标 tooltip 用
  issueText?: string;           // 关键词推断段用：从 issue/reason 抽 keyword
}

export interface AnnotResolved extends AnnotSource {
  ord: number;                  // 1-based 序号 #N
  fallback: boolean;            // 非精确匹配（window/partial/segment/none）→ 虚线提示
  matchLevel: AnnotMatchLevel;  // 定位等级（卡片侧诚实标签 / 渲染分级样式用）
}

export interface AnnotRange {
  start: number;
  end: number;
  ord: number;
  a: AnnotResolved;
}

export interface AnnotSeg {
  text: string;
  a?: AnnotResolved;
  aliases?: AnnotResolved[];    // 同区间重叠的其他 annot（共享父 mark 的 boundingRect 跳转用）
}

// ---------- 1. 从 ReviewResult 抽 annots ----------

/** includeHints：把跨条款对账提示的原文摘录也作为锚点（审查页：点摘录跳原文，与问题卡共用序号体系）。 */
export function collectAnnots(result: ReviewResult, includeHints = false): AnnotSource[] {
  const out: AnnotSource[] = [];
  for (const r of result.internal) {
    if ((r.status === "违反" || r.status === "需确认") && r.evidence && r.evidence.length >= 4) {
      out.push({
        key: `rule-${r.rule_id}`,
        text: r.evidence,
        tone: r.status === "违反" ? "high" : "med",
        label: `内规：${r.name}（${r.status}）`,
        kindLabel: "内规",
        issueText: `${r.reason ?? ""} ${r.evidence ?? ""} ${r.name ?? ""}`.trim(),
      });
    }
  }
  result.legal.risks.forEach((rk, i) => {
    if (rk.problematic_text && rk.problematic_text.length >= 4) {
      out.push({
        key: `legal-${i}`,
        text: rk.problematic_text,
        tone: rk.level === "高" ? "high" : rk.level === "中" ? "med" : "low",
        label: `常法：${rk.issue ?? rk.level}`,
        kindLabel: "常法",
        issueText: `${rk.issue ?? ""} ${rk.problematic_text ?? ""} ${rk.clause_ref ?? ""}`.trim(),
      });
    }
  });
  if (includeHints) {
    (result.cross_clause_hints ?? []).forEach((h, i) => {
      h.evidences.forEach((ev, j) => {
        if (ev.text && ev.text.length >= 4) {
          out.push({
            key: `xc-${i}-${j}`, text: ev.text, tone: "low",
            label: `跨条款对账：${h.title}`, kindLabel: "对账", issueText: `${h.title} ${ev.text}`,
          });
        }
      });
    });
  }
  return out;
}

// ---------- 2. 锚点定位 + 排序 + 分配 ordinal ----------

export interface BuildResult {
  ranges: AnnotRange[];         // located + segment-推断 都进 ranges（统一渲染锚点）
  unlocated: AnnotResolved[];   // 关键词推断完全失配的兜底（文末显示徽标+label，可跳转）
  segs: AnnotSeg[];             // 切片：text-only 视图直接渲染；HTML walker 也以此为切片输入
  ordMap: Map<string, number>;  // key → ord（左侧 panel 透传徽标）
  levelMap: Map<string, AnnotMatchLevel>;  // key → 定位等级（卡片侧诚实标签）
}

/**
 * 把 ReviewResult 解析成「带 ordinal 的批注 ranges + 文本切片」。
 *
 * 算法（分级，如实标注）：
 * 1) findInText：精确/宽松 → exact；首尾窗口 → window；单端截断 → partial；
 * 2) findBestSegment 关键词推断 → segment（整段区间，淡高亮+虚线）；
 * 3) 推断都失败 → unlocated（none）文末透明列出（仍带可跳转徽标）。
 *
 * 序号统一：把 located + fallback 按 start 升序排号 #1..#K，
 * 然后 unlocated 接续 #K+1..#N。**所有 annot 都有 ord，绝不丢编号**。
 */
export function buildAnnots(fullText: string, sources: AnnotSource[]): BuildResult {
  if (!fullText.trim()) {
    // 没原文：把所有 source 当 unlocated 列文末（仍 ord 排）
    const unlocated = sources.map((s, i) => ({ ...s, ord: i + 1, fallback: true, matchLevel: "none" as const }));
    return {
      ranges: [], unlocated, segs: [],
      ordMap: new Map(unlocated.map((a) => [a.key, a.ord])),
      levelMap: new Map(unlocated.map((a) => [a.key, a.matchLevel])),
    };
  }

  const locatedRaw: { start: number; end: number; a: AnnotSource; level: AnnotMatchLevel }[] = [];
  const unlocatedRaw: AnnotSource[] = [];
  for (const a of sources) {
    const span = findInText(fullText, a.text);
    if (span) { locatedRaw.push({ start: span[0], end: span[1], a, level: span[2] }); continue; }
    const seg = findBestSegment(fullText, a.issueText || a.text);
    if (seg) { locatedRaw.push({ start: seg[0], end: seg[1], a, level: "segment" }); continue; }
    unlocatedRaw.push(a);
  }

  // 按 start 升序排序 → 分配 ordinal #1..#K
  locatedRaw.sort((x, y) => x.start - y.start || y.end - x.end);
  const ranges: AnnotRange[] = locatedRaw.map((r, i) => {
    const ord = i + 1;
    const fallback = r.level !== "exact";
    return { start: r.start, end: r.end, ord, a: { ...r.a, ord, fallback, matchLevel: r.level } };
  });
  // unlocated 接续 #K+1..#N
  const unlocated: AnnotResolved[] = unlocatedRaw.map((a, i) => ({
    ...a, ord: ranges.length + i + 1, fallback: true, matchLevel: "none",
  }));

  // 切片：重叠时把 alias 推到上一段
  const segs: AnnotSeg[] = [];
  let cur = 0;
  let lastSeg: AnnotSeg | null = null;
  for (const r of ranges) {
    if (r.start < cur) {
      // 重叠：作为 alias 挂到上一段（共享父 mark 的 boundingRect）
      if (lastSeg) { lastSeg.aliases = lastSeg.aliases || []; lastSeg.aliases.push(r.a); }
      continue;
    }
    if (r.start > cur) segs.push({ text: fullText.slice(cur, r.start) });
    const text = fullText.slice(r.start, r.end);
    const seg: AnnotSeg = { text, a: r.a, aliases: [] };
    segs.push(seg);
    lastSeg = seg;
    cur = r.end;
  }
  if (cur < fullText.length) segs.push({ text: fullText.slice(cur) });

  const ordMap = new Map<string, number>();
  const levelMap = new Map<string, AnnotMatchLevel>();
  for (const r of ranges) { ordMap.set(r.a.key, r.ord); levelMap.set(r.a.key, r.a.matchLevel); }
  for (const a of unlocated) { ordMap.set(a.key, a.ord); levelMap.set(a.key, a.matchLevel); }

  return { ranges, unlocated, segs, ordMap, levelMap };
}

// ---------- 3. 渲染辅助 ----------

export function toneClass(tone: AnnotTone): string {
  if (tone === "high") return "bg-risk-high-bg text-risk-high-deep";
  if (tone === "med") return "bg-risk-med-bg text-risk-med-deep";
  return "bg-risk-low-bg text-risk-low-deep";
}

export function badgeColor(tone: AnnotTone): string {
  if (tone === "high") return "bg-risk-high-deep text-paper";
  if (tone === "med") return "bg-risk-med-deep text-paper";
  return "bg-risk-low-deep text-paper";
}

/** 定位等级 → mark 附加 class：exact=实色；window/partial=实色+底部虚线；segment=淡底+虚线。 */
export function levelClass(level: AnnotMatchLevel): string {
  if (level === "segment" || level === "none") return "mark-fallback";
  if (level === "window" || level === "partial") return "mark-window";
  return "";
}

/** 定位等级 → 中文短标签（卡片侧诚实标注 + 图例）。 */
export function levelLabel(level: AnnotMatchLevel): string {
  switch (level) {
    case "exact": return "精确引用";
    case "window": return "推断位置";
    case "partial": return "推断位置";
    case "segment": return "推断位置";
    default: return "未定位";
  }
}

/** 把 1..50 转 ①②③……Ⅰ Ⅱ Ⅲ（>20 用 #N 数字）。统一徽标符号。 */
export function ordGlyph(ord: number): string {
  if (ord >= 1 && ord <= 20) {
    return String.fromCodePoint(0x2460 + ord - 1);  // ①(2460) - ⑳(2473)
  }
  return `#${ord}`;
}
