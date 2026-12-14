import { tr } from "@/locale/language";
import { useLocale } from "@/locale/language";
import { Component, lazy, Suspense, type ReactNode } from "react";
import { BrowserRouter, Link, Navigate, Route, Routes } from "react-router-dom";

import { Layout } from "@/app/Layout";
import { LoginGate } from "@/app/LoginGate";
import { FeatureGate } from "@/components/FeatureGate";
import { ConfirmDialogHost } from "@/components/ui/ConfirmDialog";
import { PageLoading, ToastHost } from "@/components/ui/feedback";
import { resolveBasename } from "./basename";
import { canAccess } from "@/lib/perm";
import { useAuthStore } from "@/store/authStore";

/* P1.2：路由懒加载（按页分包，首屏只载首页/布局）+ ErrorBoundary + 404 + ToastHost。 */

const HomePage = lazy(() => import("@/features/home/HomePage").then((m) => ({ default: m.HomePage })));
const IntakePage = lazy(() => import("@/features/intake/IntakePage").then((m) => ({ default: m.IntakePage })));
const ReviewPage = lazy(() => import("@/features/review/ReviewPage").then((m) => ({ default: m.ReviewPage })));
const RevisionPage = lazy(() => import("@/features/revision/RevisionPage").then((m) => ({ default: m.RevisionPage })));
const KeyInfoPage = lazy(() => import("@/features/keyinfo/KeyInfoPage").then((m) => ({ default: m.KeyInfoPage })));
const HistoryPage = lazy(() => import("@/features/history/HistoryPage").then((m) => ({ default: m.HistoryPage })));
const ComparePage = lazy(() => import("@/features/compare/ComparePage").then((m) => ({ default: m.ComparePage })));
const DraftPage = lazy(() => import("@/features/draft/DraftPage").then((m) => ({ default: m.DraftPage })));
const GateDashboardPage = lazy(() => import("@/features/eval/GateDashboardPage").then((m) => ({ default: m.GateDashboardPage })));
const RulesAdminPage = lazy(() => import("@/features/rules-admin/RulesAdminPage").then((m) => ({ default: m.RulesAdminPage })));
const LawsAdminPage = lazy(() => import("@/features/laws-admin/LawsAdminPage").then((m) => ({ default: m.LawsAdminPage })));
const ClausesAdminPage = lazy(() => import("@/features/clauses/ClausesAdminPage").then((m) => ({ default: m.ClausesAdminPage })));
const TemplatesAdminPage = lazy(() => import("@/features/templates/TemplatesAdminPage").then((m) => ({ default: m.TemplatesAdminPage })));
const OpinionTemplatesPage = lazy(() => import("@/features/opinion-templates/OpinionTemplatesPage").then((m) => ({ default: m.OpinionTemplatesPage })));
const UsersAdminPage = lazy(() => import("@/features/users/UsersAdminPage").then((m) => ({ default: m.UsersAdminPage })));
const SettingsPage = lazy(() => import("@/features/settings/SettingsPage").then((m) => ({ default: m.SettingsPage })));

/** 受限页面的路由闸：藏了导航还得挡直敲 URL，否则普通用户照样能进管理页外壳
 *  （真数据后端 403，但页面先白闪一下报错，不如直接当不存在）。 */
function Guard({ path, el }: { path: string; el: ReactNode }) {
  const role = useAuthStore((s) => s.user?.role);
  return canAccess(role, path) ? <>{el}</> : <Navigate to="/404" replace />;
}

function NotFound() {
  return (
    <section className="mx-auto max-w-md py-16 text-center">
      <div className="font-mono text-4xl font-semibold text-faint">404</div>
      <h1 className="mt-2 font-serif text-xl text-text">{"" + tr("页面不存在") + ""}</h1>
      <p className="mt-2 text-sm text-text-3">{"" + tr("你访问的地址没有对应页面。") + ""}</p>
      <Link to="/" className="mt-5 inline-block rounded-md bg-clay px-4 py-2 text-sm font-medium text-white hover:bg-clay-700">{"" + tr("回到首页") + "      "}</Link>
    </section>
  );
}

class ErrorBoundary extends Component<{ children: ReactNode }, { err: Error | null }> {
  constructor(p: { children: ReactNode }) { super(p); this.state = { err: null }; }
  static getDerivedStateFromError(err: Error) { return { err }; }
  componentDidCatch(err: Error, info: unknown) { console.error("[ErrorBoundary]", err, info); }
  render() {
    if (this.state.err) {
      return (
        <section className="mx-auto max-w-md py-16 text-center" role="alert">
          <div className="font-mono text-3xl text-danger">⚠</div>
          <h1 className="mt-2 font-serif text-xl text-text">{"" + tr("页面出现异常") + ""}</h1>
          <p className="mt-2 break-all text-xs text-text-3">{String(this.state.err?.message ?? this.state.err)}</p>
          <button onClick={() => { this.setState({ err: null }); window.location.href = "/"; }}
            className="mt-5 rounded-md bg-clay px-4 py-2 text-sm font-medium text-white hover:bg-clay-700">{"" + tr("回到首页") + "          "}</button>
        </section>
      );
    }
    return this.props.children;
  }
}

export function App() {
  useLocale();
  // basename 跟随 vite base：内网走 /contract-review/ 子路径挂载，公网单站为 "/"。
  // 不设的话前缀部署下所有路由都匹配不上（白屏）。去尾斜杠的原因与回归护栏见 ./basename。
  const basename = resolveBasename(import.meta.env.BASE_URL);
  return (
    <BrowserRouter basename={basename}>
      <LoginGate>
        <ErrorBoundary>
          <Suspense fallback={<div className="p-8"><PageLoading label={tr("加载页面…")} /></div>}>
            <Routes>
              <Route element={<Layout />}>
                <Route index element={<HomePage />} />
                <Route path="intake" element={<IntakePage />} />
                <Route path="review" element={<ReviewPage />} />
                <Route path="review/:reviewId" element={<ReviewPage />} />
                <Route path="revision" element={<FeatureGate feature="feature_revision"><RevisionPage /></FeatureGate>} />
                <Route path="revision/:reviewId" element={<FeatureGate feature="feature_revision"><RevisionPage /></FeatureGate>} />
                <Route path="key-info" element={<FeatureGate feature="feature_key_info"><KeyInfoPage /></FeatureGate>} />
                <Route path="history" element={<HistoryPage />} />
                <Route path="draft" element={<FeatureGate feature="feature_draft"><DraftPage /></FeatureGate>} />
                <Route path="compare" element={<FeatureGate feature="feature_compare"><ComparePage /></FeatureGate>} />
                <Route path="gate" element={<Guard path="/gate" el={<GateDashboardPage />} />} />
                <Route path="rules" element={<Guard path="/rules" el={<RulesAdminPage />} />} />
                <Route path="laws" element={<Guard path="/laws" el={<LawsAdminPage />} />} />
                <Route path="clauses" element={<Guard path="/clauses" el={<ClausesAdminPage />} />} />
                <Route path="templates" element={<Guard path="/templates" el={<TemplatesAdminPage />} />} />
                <Route path="opinion-templates" element={<Guard path="/opinion-templates" el={<OpinionTemplatesPage />} />} />
                <Route path="users" element={<Guard path="/users" el={<UsersAdminPage />} />} />
                <Route path="settings" element={<Guard path="/settings" el={<SettingsPage />} />} />
                <Route path="404" element={<NotFound />} />
                <Route path="*" element={<Navigate to="/404" replace />} />
              </Route>
            </Routes>
          </Suspense>
          <ToastHost />
          <ConfirmDialogHost />
        </ErrorBoundary>
      </LoginGate>
    </BrowserRouter>
  );
}
