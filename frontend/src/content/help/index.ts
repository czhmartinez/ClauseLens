/* 帮助中心内容统一入口。 */
import { GLOSSARY, glossaryHas, glossaryLinkLabel, searchGlossary } from "./glossary";
import { MANUAL } from "./manual";
import { PAGE_HELPS } from "./pages";
import type { GlossaryEntry, ManualRole, ManualSection, PageHelp, PageKey } from "./types";

export { GLOSSARY, glossaryHas, glossaryLinkLabel, MANUAL, PAGE_HELPS, searchGlossary };
export type { GlossaryEntry, ManualRole, ManualSection, PageHelp, PageKey };

/** 路径 → pageKey：/review/42 归并到 review；未知路径回退 home（帮助永远开得出）。 */
export function pageKeyFor(pathname: string): PageKey {
  if (pathname.startsWith("/review")) return "review";
  const seg = pathname.split("/")[1] || "home";
  return (seg in PAGE_HELPS ? seg : "home") as PageKey;
}

/** 手册排序：通用恒前，当前角色章节置顶其余角色之前，角色内按原序。 */
export function manualFor(role: string | undefined): ManualSection[] {
  const general = MANUAL.filter((s) => s.role === "通用");
  const mine = MANUAL.filter((s) => s.role === role);
  const rest = MANUAL.filter((s) => s.role !== "通用" && s.role !== role);
  return [...general, ...mine, ...rest];
}
