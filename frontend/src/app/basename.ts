/** 由 vite 的 BASE_URL 推出 react-router 的 basename。
 *
 * 为什么值得单独一个文件：2026-08-31 生产白屏就出在这一行上。
 * BASE_URL 是 "/contract-review/"（带尾斜杠），直接当 basename 传进去时，
 * react-router 的 stripBasename 第一步是 `pathname.startsWith(basename)`：
 * 用户少打一个尾斜杠访问 /contract-review，
 * "/contract-review".startsWith("/contract-review/") === false → 返回 null
 * → 一条路由都不匹配 → 整站渲染空白。JS 不报错、资源全 200，只有 #root 是空的。
 *
 * 去掉尾斜杠后走 stripBasename 的 startIndex/nextChar 分支，带不带斜杠都匹配；
 * 公网单站的 "/" 保持原样（basename="/" 是 stripBasename 的直通分支）。
 */
export function resolveBasename(baseUrl: string): string {
  return baseUrl.replace(/\/+$/, "") || "/";
}
