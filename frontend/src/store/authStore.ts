import { create } from "zustand";

export interface AuthUser {
  name: string;
  role: string;
}

interface AuthState {
  token: string | null;
  user: AuthUser | null;
  setAuth: (token: string, user: AuthUser) => void;
  /** 会话失效的原因，登录页原样显示。手动登出不传。 */
  notice: string | null;
  logout: (notice?: string) => void;
}

// 会话凭证存 sessionStorage（**标签页级**：刷新/前进后退能续上，关掉标签页即失效，
// 不落磁盘、不跨标签、不跨窗口）。
//
// 为什么非存不可：友空间那条路进来的人手里只有一枚**一次性** sso_ticket，用掉就从
// 地址栏抹了；而自动建的号 password_hash 为空，登录框那条路对他是关着的。token 只
// 放内存的话，一次刷新（或 webview 被系统回收）就把人锁死在一个他永远过不去的登录页，
// 只能退回友空间重点一次按钮，审到一半的活儿一起没。
//
// 合同正文仍然**一个字节都不落**浏览器存储（见 TDD 7.2），这里只有一枚 8 小时的
// 会话凭证——和它在 Authorization 头里裸奔的那份是同一个东西，没有新增暴露面。
const KEY = "st-session";

/** JWT 的 exp 到点了就当没有：省得带着一枚死 token 进系统，每个请求 401 一遍。 */
function expired(token: string): boolean {
  try {
    const [, payload] = token.split(".");
    const { exp } = JSON.parse(atob(payload.replace(/-/g, "+").replace(/_/g, "/")));
    return typeof exp === "number" && exp * 1000 <= Date.now();
  } catch {
    return true; // 解不开的 token 一律当无效——失败关闭
  }
}

function restore(): { token: string | null; user: AuthUser | null } {
  try {
    const raw = sessionStorage.getItem(KEY);
    if (!raw) return { token: null, user: null };
    const { token, user } = JSON.parse(raw);
    if (!token || !user?.name || expired(token)) {
      sessionStorage.removeItem(KEY);
      return { token: null, user: null };
    }
    return { token, user };
  } catch {
    // 无痕模式/禁用存储会直接抛——退回原来的纯内存行为，功能不塌
    return { token: null, user: null };
  }
}

function persist(value: { token: string; user: AuthUser } | null) {
  try {
    if (value) sessionStorage.setItem(KEY, JSON.stringify(value));
    else sessionStorage.removeItem(KEY);
  } catch {
    /* 存不进去就算了，退化成内存会话 */
  }
}

export const useAuthStore = create<AuthState>((set) => ({
  ...restore(),
  notice: null,
  setAuth: (token, user) => {
    persist({ token, user });
    set({ token, user, notice: null });
  },
  logout: (notice) => {
    persist(null);
    set({ token: null, user: null, notice: notice ?? null });
  },
}));
