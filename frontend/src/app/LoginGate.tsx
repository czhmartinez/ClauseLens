import { AppearancePicker } from "./AppearancePicker";
import { BrandMark } from "./BrandMark";
import { tr } from "@/locale/language";
import { LanguageToggle } from "@/locale/LanguageToggle";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { api, ApiError, BASE } from "@/lib/api";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { useAuthStore } from "@/store/authStore";
export function takeSsoTicket(): {
    ticket: string;
    src: "wecom" | "yonyou";
} | null {
    const url = new URL(window.location.href);
    const hashQuery = url.hash.indexOf("?");
    const hashParams = new URLSearchParams(hashQuery < 0 ? "" : url.hash.slice(hashQuery + 1));
    const params = url.searchParams.has("wecom_ticket") || url.searchParams.has("sso_ticket")
        ? url.searchParams : hashParams;
    const wecomTicket = params.get("wecom_ticket");
    const ticket = wecomTicket || params.get("sso_ticket");
    if (!ticket)
        return null;
    const src = wecomTicket || params.get("src") === "wecom" ? "wecom" : "yonyou";
    for (const query of [url.searchParams, hashParams]) {
        for (const field of ["sso_ticket", "wecom_ticket", "src", "wecom_exp", "wecom_emp_no"])
            query.delete(field);
    }
    if (hashQuery >= 0)
        url.hash = url.hash.slice(0, hashQuery) + (hashParams.size ? `?${hashParams}` : "");
    window.history.replaceState(null, "", url.pathname + url.search + url.hash);
    return { ticket, src };
}
// 左舞台特性列（仅 ClauseLens 分支使用）：系统能力一句话。
const RINGS = [
    { n: "01", t: "双层审查", d: "公司内规优先 + 常规法律，两层不重叠" },
    { n: "02", t: "双档深度", d: "业务初筛快速把关 · 法务专家深度复核" },
    { n: "03", t: "确定性规则", d: "价税勾稽 / 日期 / 份数 纯代码判定零幻觉" },
    { n: "04", t: "AI 副驾", d: "划选即问 · 依据可溯源不编造法条" },
    { n: "05", t: "分级路由", d: "涉密合同走合规端点，数据不出域" },
];
type SsoState = "idle" | "exchanging" | "failed";
type BackendState = "checking" | "online" | "offline";
interface LoginFormController {
    token: string | null;
    username: string;
    setUsername: (v: string) => void;
    password: string;
    setPassword: (v: string) => void;
    err: string | null;
    busy: boolean;
    ssoState: SsoState;
    backend: BackendState;
    submit: (e: FormEvent) => Promise<void>;
}
// 登录表单 / SSO 票据兑换 / 后端探活 / 错误处理：三个设计系统分支共用同一份逻辑，视觉各自独立。
function useLoginForm(): LoginFormController {
    const { token, setAuth, notice } = useAuthStore();
    const [username, setUsername] = useState("");
    const [password, setPassword] = useState("");
    const [err, setErr] = useState<string | null>(notice); // 被 401 踢回来时先说清楚原因
    const [busy, setBusy] = useState(false);
    const [ssoState, setSsoState] = useState<SsoState>("idle");
    const [backend, setBackend] = useState<BackendState>("checking");
    useEffect(() => {
        let alive = true;
        api.healthz().then(() => alive && setBackend("online")).catch(() => alive && setBackend("offline"));
        return () => { alive = false; };
    }, []);
    // 友空间跳转登录：URL 带 sso_ticket → 兑换正式 token → 进系统；失败回普通登录页并提示。
    useEffect(() => {
        // 先摘票再看现有会话：**新票永远优先**。同一个标签页里换人从友空间进来时
        // （会话现在存 sessionStorage 了，刷新能续上），不能让上一个人的会话把新票挡掉串号。
        const ticket = takeSsoTicket();
        if (!ticket)
            return;
        setSsoState("exchanging");
        setErr(null);
        api.integrationExchange(ticket.ticket, ticket.src)
            .then((r) => {
            setAuth(r.access_token, { name: r.name, role: r.role });
            setSsoState("idle");
        })
            .catch((e) => {
            setSsoState("failed");
            setErr(e instanceof ApiError
                ? `统一登录失败（${e.status}）：票据无效、已使用或已过期，请重新进入`
                : `统一登录失败：无法连接后端 ${BASE}`);
        });
    }, [token, setAuth]);
    async function submit(e: FormEvent) {
        e.preventDefault();
        setBusy(true);
        setErr(null);
        try {
            const r = await api.login(username, password);
            setAuth(r.access_token, { name: username, role: r.role });
        }
        catch (e) {
            if (e instanceof ApiError) {
                setErr(e.status === 401 ? "用户名或密码错误（确认已跑 seed_user.py）" : `登录失败（${e.status}）：${e.message.slice(0, 160)}`);
            }
            else {
                setErr(`无法连接后端 ${BASE}。请确认：① 后端服务在线；② 浏览器直接打开 ${BASE}/healthz 能看到 JSON；③ 后端 CORS 已放行本页面域名。`);
            }
        }
        finally {
            setBusy(false);
        }
    }
    return { token, username, setUsername, password, setPassword, err, busy, ssoState, backend, submit };
}
export function LoginGate({ children }: {
    children: ReactNode;
}) {
    const form = useLoginForm();
    if (form.token)
        return <>{children}</>;
    // SSO 兑换中：全屏过渡态，不闪普通登录表单。
    if (form.ssoState === "exchanging")
        return <SsoExchanging/>;
    return <><div className="fixed right-4 top-4 z-50 flex items-center gap-2"><AppearancePicker/><LanguageToggle/></div><ClauseLensLogin form={form}/></>;
}
// 新分支（Gemini/ChatGPT）共用的后端状态点与文案；ClauseLens 分支保留原始内联实现不动像素。
// SSO 兑换过渡态：ClauseLens 为原始类名（桥接层已覆写配色）；新分支用桥接变量 + 各自圆角。
function SsoExchanging() {
    return (<div className="flex h-full items-center justify-center bg-paper">
      <div className="w-[22rem] rounded-lg border border-border-strong bg-surface p-7 text-center shadow">
        <div className="mb-2 font-serif text-xl text-text">{"" + "ClauseLens" + ""}</div>
        <div className="text-sm text-text-3">{"" + tr("友空间跳转登录中…") + ""}</div>
      </div>
    </div>);
}
// ── ClauseLens 分支：品牌舞台页（印章 / 窑印 / 赤陶径向渐变 / 左舞台右表单），视觉与改造前一致 ──
function ClauseLensLogin({ form }: {
    form: LoginFormController;
}) {
    const { username, setUsername, password, setPassword, err, busy, backend, submit } = form;
    return (<div className="loginwrap">
      {/* 左舞台：品牌 + 价值主张 + 特性列 + 窑印脚标 */}
      <aside className="aside">
        <div className="rise rise-1">
          <div className="flex items-center" style={{ gap: 11 }}>
            <BrandMark/>
            <div>
              <b style={{ fontSize: 15 }} className="text-text">{"" + "ClauseLens" + ""}</b>
              <div className="text-[11px] text-muted">{"" + tr("AI 合同审查与起草系统 · 双层把关") + ""}</div>
            </div>
          </div>

          <h1 className="font-serif text-text" style={{ fontSize: "clamp(34px, 3.2vw, 46px)", fontWeight: 600, letterSpacing: "-.018em", lineHeight: 1.12, marginTop: "clamp(28px, 5vh, 56px)", maxWidth: "14ch" }}>{"" + tr("内规优先") + ""}<br />{"" + tr("依据可溯") + ""}<br />{"" + tr("涉密不出域") + "          "}</h1>
          <p style={{ fontSize: 13.5, lineHeight: 1.85, marginTop: 18, maxWidth: "46ch" }} className="text-text-2">{"" + tr("在同一工作台核对合同条款、组织规则和审查证据。") + "          "}</p>
        </div>

        <div className="rise rise-3" style={{ display: "grid", gap: 22 }}>
          <div className="ringlist" style={{ maxWidth: 460 }}>
            {RINGS.map((r) => (<div key={tr(r.t)} className="it">
                <span className="ix">{r.n}</span>
                <span className="tt">{tr(r.t)}</span>
                <span className="dd">{tr(r.d)}</span>
              </div>))}
          </div>

          <div className="flex" style={{ gap: 14, alignItems: "flex-end" }}>
            
            <div className="text-[11px] text-muted" style={{ lineHeight: 1.75 }}>{"" + tr("通用合同审查工作台") + "              "}<br />{"" + tr("双层审查 · 双档深度 · AI 副驾 · 合同起草 ·") + ""}{" "}
              <span className="text-warning">{"" + tr("AI 输出非法律意见，重大条款请法务复核。") + ""}</span>
            </div>
          </div>
        </div>
      </aside>

      {/* 右表单：账号密码登录 */}
      <form className="form" onSubmit={submit}>
        <div className="rise rise-1">
          <div className="eyebrow" style={{ fontSize: 11, letterSpacing: ".12em", color: "var(--clay)" }}>{"" + tr("登录") + ""}</div>
          <h2 className="font-serif text-text" style={{ fontSize: 26, fontWeight: 600, marginTop: 5 }}>{"" + tr("进入合同审查系统") + ""}</h2>
          <p className="text-[13px] text-muted" style={{ marginTop: 6, lineHeight: 1.7 }}>{"" + tr("不同角色看到的导航、待办与可执行动作不同。权限在服务端强制——前端隐藏不构成边界。") + "          "}</p>
        </div>

        <div className="rise rise-2" style={{ alignContent: "start", display: "grid", gap: 12 }}>
          <div>
            <label className="mb-1.5 block text-[13px] font-medium text-text-2" htmlFor="lg-user">{"" + tr("用户名") + ""}</label>
            <Input id="lg-user" placeholder={tr("用户名")} autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} autoFocus/>
          </div>
          <div>
            <label className="mb-1.5 block text-[13px] font-medium text-text-2" htmlFor="lg-pass">{"" + tr("密码") + ""}</label>
            <Input id="lg-pass" type="password" placeholder={tr("密码")} autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)}/>
          </div>
        </div>

        {err && (<div className="rise rise-3 rounded-md border border-danger-50 bg-danger-50 px-3 py-2 text-xs leading-relaxed text-danger">{tr(err)}</div>)}

        <div className="rise rise-4">
          <Button size="lg" disabled={busy || !username} className="w-full">
            {busy ? tr("登录中…") : tr("进入系统")}
          </Button>
        </div>

        <div className="rise rise-5 flex items-center gap-2 text-[11px] text-muted" style={{ lineHeight: 1.75 }}>
          <span className={`h-2 w-2 rounded-full ${backend === "online" ? "bg-success" : backend === "offline" ? "bg-danger" : "bg-faint"}`}/>
          {backend === "online" ? tr("后端在线") : backend === "offline" ? tr("后端不可达") : tr("检测后端中…")}
          <span className="ml-auto">{"" + tr("会话 8 小时 · 涉密走合规端点") + ""}</span>
        </div>
      </form>
    </div>);
}
