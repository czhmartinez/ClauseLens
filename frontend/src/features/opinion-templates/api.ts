import { apiFetch } from "@/lib/api";
import type { KeyInfoResponse, OpinionCatalog, OpinionContent, OpinionSubtype, OpinionTemplate } from "@/lib/types";

export interface TemplateDirectory {
  categories: { id: string; name: string }[];
  subtypes: OpinionSubtype[]; templates: OpinionTemplate[];
  sources: { key: string; label: string; hint: string }[];
}
export type TemplateDraft = OpinionContent & { subtype_id: number; enabled: boolean };
export type OpinionResult = NonNullable<KeyInfoResponse["financial_opinion"]>;
const post = (body: unknown) => ({ method: "POST", body: JSON.stringify(body) });
export const opinionApi = {
  list: () => apiFetch<TemplateDirectory>("/opinion-templates"),
  starter: (category_id: string) => apiFetch<{ created: string[] }>("/opinion-templates/starter", post({ category_id })),
  subtype: (body: Omit<OpinionSubtype, "id" | "version">, current?: OpinionSubtype) => apiFetch<OpinionSubtype>(
    current ? `/opinion-templates/subtypes/${current.id}` : "/opinion-templates/subtypes",
    { method: current ? "PUT" : "POST", body: JSON.stringify({ ...body, ...(current ? { expected_version: current.version } : {}) }) }),
  save: (body: TemplateDraft, current?: OpinionTemplate) => apiFetch<OpinionTemplate>(
    current ? `/opinion-templates/${current.id}` : "/opinion-templates",
    { method: current ? "PUT" : "POST", body: JSON.stringify({ ...body, ...(current ? { expected_version: current.version } : {}) }) }),
  publish: (current: OpinionTemplate, is_default: boolean) => apiFetch<OpinionTemplate>(`/opinion-templates/${current.id}/publish`,
    post({ expected_version: current.version, is_default })),
  preview: (body: TemplateDraft, contract_id: number) => {
    const { enabled: _enabled, ...content } = body;
    return apiFetch<OpinionResult>("/opinion-templates/preview", post({ ...content, contract_id }));
  },
  versions: (id: number) => apiFetch<(OpinionContent & { version: number; published_at: string; published_by: string })[]>(`/opinion-templates/${id}/versions`),
  choices: (id: number) => apiFetch<OpinionCatalog>(`/contracts/${id}/opinion-templates`),
};

export function editorBody(content: OpinionContent): string {
  return content.body.replace(/\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}/g,
    (_, key) => `〔${content.fields.find((f) => f.key === key)?.label ?? key}〕`);
}
export function storedDraft(draft: TemplateDraft): TemplateDraft {
  const body = draft.body.replace(/〔([^〕]+)〕/g, (_, label) => {
    const field = draft.fields.find((f) => f.label === label);
    if (!field) throw new Error(`正文中的“${label}”尚未配置，请添加字段或调整正文。`);
    return `{{${field.key}}}`;
  });
  return { ...draft, body };
}

export function templateError(error: unknown): string {
  if (!(error instanceof Error)) return "操作失败，请重试。";
  try {
    const parsed = JSON.parse(error.message);
    if (Array.isArray(parsed.detail)) return parsed.detail.map((e: { msg: string }) => e.msg.replace(/^Value error, /, "")).join("；");
  } catch { /* 接口已提供业务错误文本 */ }
  return error.message;
}

export function businessReason(reason: string): string {
  const labels: Record<string, string> = { matched: "符合条件", not_matched: "不符合条件", missing: "缺少约定", conflicting: "存在冲突", found: "已取得依据" };
  return reason.replace(/\b(not_matched|matched|missing|conflicting|found)\b/g, (word) => labels[word]);
}
