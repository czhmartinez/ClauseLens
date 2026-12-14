import { tr } from "@/locale/language";
import { Link, useLocation } from "react-router-dom";

/* P-D 面包屑：核心页层级导航（P1.2 未做项收尾）。映射驱动、轻量，首页/未知页不显示。 */

const CRUMB: Record<string, string[]> = {
  "/intake": ["首页", "合同接入"],
  "/review": ["首页", "审查结果"],
  "/revision": ["首页", "修改建议"],
  "/key-info": ["首页", "关键信息"],
  "/history": ["首页", "历史记录"],
  "/draft": ["首页", "合同起草"],
  "/compare": ["首页", "合同比对"],
  "/gate": ["首页", "质量门槛"],
  "/rules": ["首页", "规则后台"],
  "/laws": ["首页", "常法库"],
  "/clauses": ["首页", "条款库"],
  "/templates": ["首页", "制式模板"],
  "/opinion-templates": ["首页", "审批意见模板"],
  "/settings": ["首页", "系统设置"],
};

function crumbsFor(pathname: string): string[] | null {
  if (pathname.startsWith("/review/")) return ["首页", "历史记录", "审查详情"];
  // 修改建议/关键信息是审查的下游动作（反馈 3+9 收敛）：父级指向历史记录而非首页。
  if (pathname.startsWith("/revision")) return ["首页", "历史记录", "修改建议"];
  return CRUMB[pathname] ?? null;
}

export function Breadcrumb() {
  const { pathname } = useLocation();
  const crumbs = crumbsFor(pathname);
  if (!crumbs || crumbs.length < 2) return null;
  return (
    <nav aria-label={tr("面包屑")} className="hidden shrink-0 items-center gap-1.5 whitespace-nowrap text-xs text-[var(--theme-text-3)] lg:flex">
      {crumbs.map((c, i) => (
        <span key={i} className="flex shrink-0 items-center gap-1.5 whitespace-nowrap">
          {i > 0 && <span className="text-[var(--theme-text-faint)]" aria-hidden>/</span>}
          {i === 0 ? (
            <Link to="/" className="whitespace-nowrap hover:text-[var(--theme-text)]">{tr(c)}</Link>
          ) : (
            <span className={`whitespace-nowrap ${i === crumbs.length - 1 ? "text-[var(--theme-text-2)]" : ""}`}>{tr(c)}</span>
          )}
        </span>
      ))}
    </nav>
  );
}
