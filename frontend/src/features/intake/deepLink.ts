// 友空间跳进来时"这次要怎么把合同带进系统"——纯函数，好测，别塞进 effect 里。
export type DeepLink =
  | { kind: "contract"; contractId: number; autoreview: boolean }   // 友空间后端已导入，带 id 过来
  | { kind: "form"; pkBo: string; pkBoins: string; autoreview: boolean }   // 表单按钮直跳，这边现取附件
  | { kind: "unsaved" };  // 有 pk_bo 没 pk_boins：表单还没保存成实例，服务端无从取附件

/**
 * 落地 URL 的 query → 深链意图；没有可用参数就是 `null`（照常让人手动上传，不是错误）。
 *
 * 两条规矩：
 * - `contract` 在但不是正整数 → `null`。坏值不静默改走表单那条路，宁可什么都不做。
 * - `pk_bo` / `pk_boins` **必须成对**。用户中心透传时会丢掉字面 `null`，所以少一个就是真没有，
 *   这时 queryFormData 调不动（两个 id 都必填），不如不发请求。
 * - 只有 `pk_bo` 没 `pk_boins` → `"unsaved"`：友空间新建表单没保存时页面 URL 就是 `pk_boins=null`，
 *   实例不存在、附件只在浏览器里，服务端取不到——要把原因告诉人，不能静默。
 */
export function decideDeepLink(search: string): DeepLink | null {
  const q = new URLSearchParams(search);
  const autoreview = q.get("autoreview") === "1";
  const contract = q.get("contract");
  if (contract !== null) {
    const contractId = Number(contract);
    return Number.isInteger(contractId) && contractId > 0
      ? { kind: "contract", contractId, autoreview }
      : null;
  }
  const pkBo = q.get("pk_bo");
  const pkBoins = q.get("pk_boins");
  if (pkBo && pkBoins) return { kind: "form", pkBo, pkBoins, autoreview };
  return pkBo ? { kind: "unsaved" } : null;
}

export const DEEP_LINK_KEYS = ["contract", "autoreview", "pk_bo", "pk_boins"] as const;

/**
 * 落地那一刻就用掉的键：只有 autoreview —— 它会真触发一轮审查（烧 LLM），只认第一次，刷新不重放。
 * contract / pk_bo+pk_boins 是"这一页在看哪份合同"的地址，留在 URL 里：页面重挂载（切页回来 /
 * 会话过期重登）甚至刷新，effect 都能照着它把状态补回来。提前清掉，人就卡在一个连按钮都没有的
 * "当前文件"上。
 */
export const LANDING_CONSUMED = ["autoreview"] as const;

/** 表单档导入成功后用掉的键：合同已落库，改用 ?contract=<id> 续（见 IntakePage 的地址栏同步）。 */
export const FORM_CONSUMED = ["pk_bo", "pk_boins", "autoreview"] as const;

/** 摘掉指定深链参数（默认全摘；其余 query 原样保留）。 */
export function stripDeepLink(search: string, keys: readonly string[] = DEEP_LINK_KEYS): string {
  const q = new URLSearchParams(search);
  for (const k of keys) q.delete(k);
  const rest = q.toString();
  return rest ? `?${rest}` : "";
}
