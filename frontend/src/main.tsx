import { StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { Loader2 } from "lucide-react";
import "./index.css";
import { AuthProvider, hasRole, isStaff, useAuth } from "./auth";
import type { Role } from "./authTypes";
import { Layout } from "./components/Layout";
import { ToastProvider } from "./components/Toast";
import { AccountPage } from "./pages/AccountPage";
import { AiTranscriptionPage } from "./pages/AiTranscriptionPage";
import { AnnotatePage } from "./pages/AnnotatePage";
import { BenchmarkPage } from "./pages/BenchmarkPage";
import { CollectionPage } from "./pages/CollectionPage";
import { DashboardPage } from "./pages/DashboardPage";
import { ExportPage } from "./pages/ExportPage";
import { LibraryPage } from "./pages/LibraryPage";
import { ForcedPasswordChangePage, LoginPage, ReauthDialog } from "./pages/LoginPage";
import { ModelsPage } from "./pages/ModelsPage";
import { MyWorkPage } from "./pages/MyWorkPage";
import { ReviewPage } from "./pages/ReviewPage";
import { ActivityPage } from "./pages/admin/ActivityPage";
import { BackupsPage } from "./pages/admin/BackupsPage";
import { TeamPage } from "./pages/admin/TeamPage";
import { UsersPage } from "./pages/admin/UsersPage";

const STAFF: Role[] = ["admin", "researcher"];
const ADMIN: Role[] = ["admin"];

/** Hides pages a role cannot use. The server enforces every permission on its own; this only keeps the UI tidy. */
function RequireRole({ roles, children }: { roles: Role[]; children: ReactNode }) {
  const { user } = useAuth();
  return hasRole(user, roles) ? <>{children}</> : <Navigate to="/" replace />;
}

function Home() {
  const { user } = useAuth();
  return isStaff(user) ? <DashboardPage /> : <MyWorkPage />;
}

function AppRoutes() {
  const { status, user, expired } = useAuth();
  if (status === "loading")
    return (
      <div className="grid h-full place-items-center">
        <Loader2 className="size-6 animate-spin text-ink-500" aria-label="Loading" />
      </div>
    );
  if (status === "anonymous" || !user) return <LoginPage />;
  if (user.must_change_password) return <ForcedPasswordChangePage />;

  const staff = (el: ReactNode) => <RequireRole roles={STAFF}>{el}</RequireRole>;
  const adminOnly = (el: ReactNode) => <RequireRole roles={ADMIN}>{el}</RequireRole>;
  return (
    <>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<Home />} />
          <Route path="annotate" element={<AnnotatePage />} />
          <Route path="annotate/:id" element={<AnnotatePage />} />
          <Route path="account" element={<AccountPage />} />
          <Route path="my" element={<MyWorkPage />} />
          <Route path="library" element={staff(<LibraryPage />)} />
          <Route path="review" element={staff(<ReviewPage />)} />
          <Route path="export" element={staff(<ExportPage />)} />
          <Route path="benchmark" element={staff(<BenchmarkPage />)} />
          <Route path="ai" element={staff(<AiTranscriptionPage />)} />
          <Route path="models" element={staff(<ModelsPage />)} />
          <Route path="collection" element={adminOnly(<CollectionPage />)} />
          <Route path="import" element={<Navigate to="/collection" replace />} />
          <Route path="admin/team" element={adminOnly(<TeamPage />)} />
          <Route path="admin/users" element={adminOnly(<UsersPage />)} />
          <Route path="admin/activity" element={adminOnly(<ActivityPage />)} />
          <Route path="admin/backups" element={adminOnly(<BackupsPage />)} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
      {expired && <ReauthDialog />}
    </>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ToastProvider>
      <AuthProvider>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </AuthProvider>
    </ToastProvider>
  </StrictMode>,
);
