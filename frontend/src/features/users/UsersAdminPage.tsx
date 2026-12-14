import { tr } from "@/locale/language";
import { useEffect, useState } from "react";

import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { confirmDialog } from "@/components/ui/ConfirmDialog";
import { EmptyState, Skeleton, toast } from "@/components/ui/feedback";
import { Input } from "@/components/ui/Input";
import { Select } from "@/components/ui/Select";

import { api, ApiError } from "@/lib/api";
import type { UserAccount } from "@/lib/types";
import { useAuthStore } from "@/store/authStore";

/* 账户管理页：仅管理员可见（后端全部端点 require_role(ADMIN) 硬门控，前端显隐只是体验层）。
   能力：新增账户（用户名/密码/角色）、维护（改角色=即时生效、重置密码）、删除（即时失效）。
   护栏在后端：不能删/降级自己、系统至少保留一个管理员、有副驾会话的账户不可删。 */

const ROLES = ["管理员", "法务", "财务", "业务"] as const;

const ROLE_TONE: Record<string, "primary" | "neutral" | "success" | "warning"> = {
  管理员: "primary",
  法务: "warning",
  财务: "success",
  业务: "neutral",
};

interface Draft {
  name: string;
  password: string;
  role: string;
}

const EMPTY: Draft = { name: "", password: "", role: "业务" };

function fmtTime(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("zh-CN", { hour12: false });
}

/** 从 ApiError 的 JSON 响应体里取 detail 文案（后端 409/422 均返回 {"detail": ...}）。 */
function detailOf(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    try { return (JSON.parse(e.message) as { detail?: string }).detail ?? fallback; }
    catch { return fallback; }
  }
  return fallback;
}

export function UsersAdminPage() {
  const me = useAuthStore((s) => s.user);
  const isAdmin = me?.role === "管理员";

  const [items, setItems] = useState<UserAccount[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);   // null=收起表单
  const [editId, setEditId] = useState<number | null>(null); // 编辑卡目标
  const [editRole, setEditRole] = useState("");
  const [editPw, setEditPw] = useState("");
  const [nameErr, setNameErr] = useState<string | null>(null);
  const [pwErr, setPwErr] = useState<string | null>(null);

  function reload() {
    setLoading(true);
    api.listUsers()
      .then(setItems)
      .catch(() => setErr("加载账户列表失败，请确认后端在运行。"))
      .finally(() => setLoading(false));
  }
  useEffect(() => {
    if (isAdmin) reload();
  }, [isAdmin]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!isAdmin) {
    return (
      <EmptyState
        title={tr("无此页面权限")}
        hint={tr("账户管理仅管理员可用。你的角色没有访问权限。")}
        action={<a href="/" className="text-sm text-clay hover:underline">{"" + tr("回到首页") + ""}</a>}
      />
    );
  }

  function validate(d: Draft): boolean {
    const name = d.name.trim();
    setNameErr(!name ? "用户名不能为空" : null);
    setPwErr(d.password.length < 6 ? "密码至少 6 位" : null);
    return !!name && d.password.length >= 6;
  }

  async function submitCreate() {
    if (!draft) return;
    if (!validate(draft)) return;
    setBusy(true);
    try {
      await api.createUser({ name: draft.name.trim(), password: draft.password, role: draft.role });
      toast.ok(`账户 ${draft.name.trim()} 已创建`);
      setDraft(null);
      reload();
    } catch (e) {
      toast.danger(e instanceof ApiError && e.status === 409
        ? detailOf(e, "用户名已存在") : "创建失败，请重试");
    } finally {
      setBusy(false);
    }
  }

  async function submitEdit(u: UserAccount) {
    const body: { role?: string; password?: string } = {};
    if (editRole && editRole !== u.role) body.role = editRole;
    if (editPw) body.password = editPw;
    if (!Object.keys(body).length) { setEditId(null); return; }
    if (editPw && editPw.length < 6) { toast.danger("密码至少 6 位"); return; }
    setBusy(true);
    try {
      await api.updateUser(u.id, body);
      toast.ok(`账户 ${u.name} 已更新`);
      setEditId(null);
      setEditPw("");
      reload();
    } catch (e) {
      toast.danger(e instanceof ApiError ? `更新失败：${detailOf(e, "请重试")}` : "更新失败，请重试");
    } finally {
      setBusy(false);
    }
  }

  async function remove(u: UserAccount) {
    if (!(await confirmDialog(`确认删除账户「${u.name}」（${tr(u.role)}）？删除后立即无法登录。`))) return;
    setBusy(true);
    try {
      await api.deleteUser(u.id);
      toast.ok(`账户 ${u.name} 已删除`);
      reload();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        toast.danger(detailOf(e, "该账户不可删除"));
      } else {
        toast.danger("删除失败，请重试");
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="mx-auto max-w-3xl px-6 py-8">
      <header className="flex items-center justify-between">
        <div>
          <h1 className="font-serif text-xl text-text">{"" + tr("账户管理") + ""}</h1>
          <p className="mt-1 text-sm text-text-3">{"" + tr("新增、维护、删除登录账户。角色决定权限层级，变更即时生效。") + "          "}</p>
        </div>
        <Button size="sm" onClick={() => { setDraft(EMPTY); setEditId(null); setNameErr(null); setPwErr(null); }}>{"" + tr("新增账户") + "        "}</Button>
      </header>

      {err && <p className="mt-4 text-sm text-danger">{err}</p>}

      {draft && (
        <div className="mt-5 rounded-lg border border-border bg-surface p-4">
          <h2 className="text-sm font-semibold text-text">{"" + tr("新增账户") + ""}</h2>
          <div className="mt-3 grid gap-3 sm:grid-cols-3">
            <label className="block text-xs text-text-3">{"" + tr("用户名") + "              "}<Input className="mt-1" value={draft.name} error={nameErr} placeholder={tr("登录名")}
                onChange={(e) => { setDraft({ ...draft, name: e.target.value }); if (nameErr) setNameErr(null); }}
                onBlur={() => setNameErr(draft.name.trim() ? null : "用户名不能为空")} />
            </label>
            <label className="block text-xs text-text-3">{"" + tr("初始密码") + "              "}<Input className="mt-1" type="password" value={draft.password} error={pwErr} placeholder={tr("至少 6 位")}
                onChange={(e) => { setDraft({ ...draft, password: e.target.value }); if (pwErr) setPwErr(null); }}
                onBlur={() => setPwErr(draft.password.length >= 6 ? null : "密码至少 6 位")} />
            </label>
            <label className="block text-xs text-text-3">{"" + tr("角色（权限层级）") + "              "}<Select className="mt-1 h-9 w-full rounded-md border border-border bg-surface px-3 text-sm text-text"
                value={draft.role} onChange={(v) => setDraft({ ...draft, role: v })}
                options={ROLES.map((r) => ({ value: r, label: r }))} />
            </label>
          </div>
          <div className="mt-4 flex gap-2">
            <Button size="sm" disabled={busy} onClick={submitCreate}>{"" + tr("创建") + ""}</Button>
            <Button size="sm" variant="ghost" onClick={() => setDraft(null)}>{"" + tr("取消") + ""}</Button>
          </div>
        </div>
      )}

      <div className="mt-6 overflow-hidden rounded-lg border border-border bg-surface">
        {loading ? (
          <div className="p-4"><Skeleton lines={4} /></div>
        ) : items.length === 0 ? (
          <EmptyState title={tr("暂无账户")} hint={tr("点击右上角「新增账户」创建。")} />
        ) : (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border text-left text-xs text-text-3">
                <th className="px-4 py-2.5 font-medium">{"" + tr("用户名") + ""}</th>
                <th className="px-4 py-2.5 font-medium">{"" + tr("角色") + ""}</th>
                <th className="px-4 py-2.5 font-medium">{"" + tr("友空间映射") + ""}</th>
                <th className="px-4 py-2.5 font-medium">{"" + tr("创建时间") + ""}</th>
                <th className="px-4 py-2.5 text-right font-medium">{"" + tr("操作") + ""}</th>
              </tr>
            </thead>
            <tbody>
              {items.map((u) => (
                <tr key={u.id} className="border-b border-border/60 last:border-0">
                  <td className="px-4 py-2.5 font-medium text-text">
                    {u.name}
                    {u.name === me?.name && <span className="ml-2 text-xs text-text-3">{"" + tr("（当前登录）") + ""}</span>}
                  </td>
                  <td className="px-4 py-2.5"><Badge tone={ROLE_TONE[u.role] ?? "neutral"}>{tr(u.role)}</Badge></td>
                  <td className="px-4 py-2.5 text-text-3">{u.external_user_id ?? "—"}</td>
                  <td className="px-4 py-2.5 text-text-3">{fmtTime(u.created_at)}</td>
                  <td className="px-4 py-2.5 text-right">
                    {editId === u.id ? null : (
                      <span className="inline-flex gap-1">
                        <Button size="sm" variant="ghost" onClick={() => {
                          setEditId(u.id); setEditRole(u.role); setEditPw(""); setDraft(null);
                        }}>{"" + tr("维护") + ""}</Button>
                        <Button size="sm" variant="ghost" disabled={busy}
                          className="text-danger hover:bg-danger-bg" onClick={() => remove(u)}>{"" + tr("删除") + ""}</Button>
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {items.map((u) => editId === u.id && (
        <div key={`edit-${u.id}`} className="mt-4 rounded-lg border border-clay/40 bg-surface p-4">
          <h2 className="text-sm font-semibold text-text">{"" + tr("维护账户") + " "}{u.name}</h2>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <label className="block text-xs text-text-3">{"" + tr("角色（留空=不变）") + "              "}<Select className="mt-1 h-9 w-full rounded-md border border-border bg-surface px-3 text-sm text-text"
                value={editRole} onChange={setEditRole}
                options={ROLES.map((r) => ({ value: r, label: r }))} />
            </label>
            <label className="block text-xs text-text-3">{"" + tr("重置密码（留空=不变）") + "              "}<Input className="mt-1" type="password" value={editPw} placeholder={tr("至少 6 位")}
                onChange={(e) => setEditPw(e.target.value)} />
            </label>
          </div>
          <p className="mt-2 text-xs text-text-3">{"" + tr("角色变更即时生效；该账户已签发的登录态按最新角色刷新。") + ""}</p>
          <div className="mt-4 flex gap-2">
            <Button size="sm" disabled={busy} onClick={() => submitEdit(u)}>{"" + tr("保存") + ""}</Button>
            <Button size="sm" variant="ghost" onClick={() => { setEditId(null); setEditPw(""); }}>{"" + tr("取消") + ""}</Button>
          </div>
        </div>
      ))}
    </section>
  );
}
