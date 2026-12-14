/** 系统管理模块的可见性：谁能看到左侧「系统」那组、以及能不能直接敲 URL 进去。
 *
 * 从友空间进来的人默认是「普通用户」（用户中心签的 apps claim 里角色为空 → 本系统「业务」），
 * 他只该看到工作流那几项。要给谁开管理权限，去**用户中心「权限管理」**给他单独加一条
 * 授权挑「管理员」——名单只维护在用户中心一处，本系统不再建第二份（见 api/integration.py）。
 *
 * 这里只管**看不看得见**；真正的闸在后端 require_role，前端藏了不等于调得动。
 */
const PATH_ROLES: Record<string, readonly string[]> = {
  "/rules": ["管理员", "法务", "财务"],
  "/laws": ["管理员"],
  "/clauses": ["管理员", "法务", "财务"],
  "/templates": ["管理员", "法务"],
  "/opinion-templates": ["管理员", "财务"],
  "/settings": ["管理员"],
  "/users": ["管理员"],
  "/gate": ["管理员", "法务", "财务"],
};

/** 没登记的路径一律放行（工作流那些页面人人可用）。 */
export function canAccess(role: string | undefined | null, path: string): boolean {
  const allowed = PATH_ROLES[path];
  return !allowed || (!!role && allowed.includes(role));
}
