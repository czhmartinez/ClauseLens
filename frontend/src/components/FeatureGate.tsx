import {tr, trf} from "@/locale/language";
/* 功能开关的路由守卫：关闭/无权限时渲染说明页，而不是白屏或撞接口 403。
   注意这是**渲染层**拦截——真正的权限由后端 `require_feature` 负责，绕过路由也调不通接口。 */
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import { EmptyState } from "@/components/ui/feedback";
import { FEATURE_LABELS, featureAllows, type FeatureKey } from "@/lib/features";
import { useFeatureStore } from "@/store/featureStore";
import { useAuthStore } from "@/store/authStore";

export function FeatureOffNotice({ feature }: { feature: FeatureKey }) {
  const state = useFeatureStore((s) => s.flags[feature]);
  const label = FEATURE_LABELS[feature];
  const off = state === "off";
  return (
    <section className="mx-auto max-w-xl py-16">
      <EmptyState
        kind="first"
        title={off ? trf("__0__已关闭", [label]) : trf("__0__仅对内部管理岗开放", [label])}
        hint={off
          ? tr("该功能已由管理员关闭。如需使用，请联系系统管理员在「系统设置 · 功能可见性」中开启。")
          : tr("管理员 / 法务 / 财务可用；业务岗位如需使用，请联系系统管理员调整开关。")}
        action={<Link to="/" className="text-sm font-medium text-clay hover:underline">{"" + tr("回到首页 →") + ""}</Link>}
      />
    </section>
  );
}

export function FeatureGate({ feature, children }: { feature: FeatureKey; children: ReactNode }) {
  const loaded = useFeatureStore((s) => s.loaded);
  const state = useFeatureStore((s) => s.flags[feature]);
  const role = useAuthStore((s) => s.user?.role ?? null);
  // 开关尚未拉到（首屏/接口失败）→ 先渲染；后端仍会按真实开关拦（fail-open 只影响一瞬的入口显隐）
  if (!loaded || featureAllows(state, role)) return <>{children}</>;
  return <FeatureOffNotice feature={feature} />;
}
