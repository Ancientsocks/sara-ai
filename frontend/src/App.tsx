import { useEffect, type ReactNode } from "react";
import { Navigate, Outlet, Route, Routes } from "react-router-dom";

import { AppShell } from "./components/AppShell";
import { FullPageLoader } from "./components/ui";
import Admin from "./pages/Admin";
import AuthCallback from "./pages/AuthCallback";
import Agents from "./pages/Agents";
import Chat from "./pages/Chat";
import Connections from "./pages/Connections";
import Files from "./pages/Files";
import Login from "./pages/Login";
import NotFound from "./pages/NotFound";
import Projects from "./pages/Projects";
import Register from "./pages/Register";
import SettingsPage from "./pages/Settings";
import { queryClient } from "./lib/queryClient";
import { useAuth } from "./stores/auth";
import { useChat } from "./stores/chat";
import { setPrefsOwner } from "./stores/prefs";
import { applyTheme, useUI } from "./stores/ui";

function SessionGate({ children }: { children: ReactNode }) {
  const status = useAuth((state) => state.status);
  const user = useAuth((state) => state.user);

  if (status === "loading") return <FullPageLoader label="Restoring session" />;
  if (status !== "authenticated" || !user) return <Navigate to="/login" replace />;
  return <>{children}</>;
}

function GuestGate({ children }: { children: ReactNode }) {
  const status = useAuth((state) => state.status);
  const user = useAuth((state) => state.user);

  if (status === "loading") return <FullPageLoader />;
  if (status === "authenticated" && user) {
    return <Navigate to="/chat" replace />;
  }
  return <>{children}</>;
}

function AdminGate({ children }: { children: ReactNode }) {
  const user = useAuth((state) => state.user);
  if (!user?.is_admin) return <Navigate to="/chat" replace />;
  return <>{children}</>;
}

export default function App() {
  const bootstrap = useAuth((state) => state.bootstrap);
  const userId = useAuth((state) => state.user?.id ?? null);
  const theme = useUI((state) => state.theme);

  useEffect(() => {
    void bootstrap();
  }, [bootstrap]);

  // Chat preferences are stored per account in this browser, so two accounts
  // using the same browser never see each other's settings.
  useEffect(() => {
    setPrefsOwner(userId);
  }, [userId]);

  useEffect(() => {
    applyTheme(theme);
    if (theme !== "system") return;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const handler = () => applyTheme("system");
    media.addEventListener("change", handler);
    return () => media.removeEventListener("change", handler);
  }, [theme]);

  useEffect(() => {
    const onExpired = () => {
      queryClient.clear();
      useChat.setState({
        conversations: [],
        activeId: null,
        loading: true,
        error: null,
        projectId: null,
      });
      useAuth.setState({ user: null, status: "anonymous" });
    };
    window.addEventListener("sara:session-expired", onExpired);
    return () => window.removeEventListener("sara:session-expired", onExpired);
  }, []);

  return (
    <Routes>
      <Route
        path="/login"
        element={
          <GuestGate>
            <Login />
          </GuestGate>
        }
      />
      <Route
        path="/register"
        element={
          <GuestGate>
            <Register />
          </GuestGate>
        }
      />
      <Route path="/oauth/callback" element={<AuthCallback />} />

      <Route
        element={
          <SessionGate>
            <AppShell />
          </SessionGate>
        }
      >
        <Route path="/" element={<Navigate to="/chat" replace />} />
        <Route path="/chat" element={<Chat />} />
        <Route path="/projects" element={<Projects />} />
        <Route path="/projects/:projectId" element={<Chat />} />
        <Route path="/agents" element={<Agents />} />
        <Route path="/files" element={<Files />} />
        <Route path="/providers" element={<Navigate to="/settings/connections" replace />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="/settings/connections" element={<Connections />} />
        <Route
          path="/admin"
          element={
            <AdminGate>
              <Admin />
            </AdminGate>
          }
        />
      </Route>

      <Route path="*" element={<NotFound />} />
    </Routes>
  );
}
