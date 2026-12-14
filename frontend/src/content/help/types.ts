/* 帮助中心内容 schema：全部静态数据，随代码版本化（单人维护，不做后端化）。 */

export type PageKey =
  | "home" | "intake" | "review" | "revision" | "key-info" | "history"
  | "draft" | "compare" | "rules" | "laws" | "clauses" | "templates" | "settings";

export interface PageHelp {
  key: PageKey;
  title: string;          // 与导航同名
  answers: string;        // 这一页回答什么问题（一句）
  steps: string[];        // 怎么读（3-5 条，渲染时自动编号）
  next: string;           // 读完做什么（一句）
  nextTo?: string;        // 可选跳转路由（渲染为链接按钮）
  terms: string[];        // 本页高频术语（= glossary.term，点击跳词典并预填搜索）
}

export type ManualRole = "通用" | "业务" | "法务" | "财务" | "管理员";

export interface ManualSection {
  id: string;
  role: ManualRole;
  title: string;
  paragraphs: string[];
}

export interface GlossaryEntry {
  term: string;
  short: string;          // ≤40 字一句话
  detail: string;         // 2-4 句，含与相邻概念的区别
  aliases?: string[];     // 搜索别名
}
