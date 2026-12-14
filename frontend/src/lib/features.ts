/* 功能可见性注册表（三档：all 全员 / staff 仅内部岗 / off 关闭）。

   单一事实源：导航、⌘K、首页快捷入口、路由守卫、页内跳转都从这里取 key，
   不再各写各的字面量（此前「合同起草」的入口散在 4 处，加第 5 处必漏）。

   后端同名白名单见 `backend/app/api/features.py::FEATURE_KEYS`，两处须同步；
   前端只做**渲染层**显隐，接口拦截由后端 `require_feature` 兜底（隐藏 ≠ 停用）。 */

export type FeatureState = "all" | "staff" | "off";

export type FeatureKey =
  | "feature_draft"
  | "feature_compare"
  | "feature_key_info"
  | "feature_revision"
  | "feature_copilot"
  | "feature_attachments";

export const FEATURE_KEYS: FeatureKey[] = [
  "feature_draft", "feature_compare", "feature_key_info", "feature_revision", "feature_copilot",
  "feature_attachments",
];

export const FEATURE_LABELS: Record<FeatureKey, string> = {
  feature_draft: "合同起草",
  feature_compare: "合同比对",
  feature_key_info: "关键信息",
  feature_revision: "修改建议",
  feature_copilot: "AI 副驾",
  feature_attachments: "附件核对",
};

/** 「仅内部岗」可用的角色（与首页驾驶舱决策层口径一致）。 */
export const STAFF_ROLES = new Set(["管理员", "法务", "财务"]);

/** 路由/入口路径 → 所属功能（未列出的路径不归属任何开关，始终可见）。 */
export const PATH_FEATURE: Record<string, FeatureKey> = {
  "/draft": "feature_draft",
  "/compare": "feature_compare",
  "/key-info": "feature_key_info",
  "/revision": "feature_revision",
};

export const DEFAULT_FLAGS: Record<FeatureKey, FeatureState> = {
  feature_draft: "all",
  feature_compare: "all",
  feature_key_info: "all",
  feature_revision: "all",
  feature_copilot: "all",
  feature_attachments: "all",
};

/** 状态 + 角色 → 是否可用。state 缺失（未加载完/接口失败）按 all 放行：
 *  前端显隐只是体验，越权由后端 403 兜底；宁可闪一下入口，也不要把功能误锁死。 */
export function featureAllows(
  state: FeatureState | undefined,
  role: string | null | undefined,
): boolean {
  if (!state || state === "all") return true;
  if (state === "off") return false;
  return !!role && STAFF_ROLES.has(role);
}
