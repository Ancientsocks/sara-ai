import { Clock, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";

import { AuthLayout } from "../components/AuthLayout";
import { Alert, Button } from "../components/ui";
import { useAuth } from "../stores/auth";

export default function Pending() {
  const user = useAuth((state) => state.user);
  const status = useAuth((state) => state.status);
  const refreshUser = useAuth((state) => state.refreshUser);
  const logout = useAuth((state) => state.logout);
  const navigate = useNavigate();
  const location = useLocation();
  const email = (location.state as { email?: string })?.email ?? user?.email ?? "";
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (status !== "authenticated" || user?.is_approved !== false) return;
    const timer = window.setInterval(() => {
      void refreshUser().then(() => {
        if (useAuth.getState().user?.is_approved) {
          navigate("/chat", { replace: true });
        }
      });
    }, 5000);
    return () => window.clearInterval(timer);
  }, [status, user?.is_approved, refreshUser, navigate]);

  if (status === "authenticated" && user?.is_approved !== false) {
    return <Navigate to="/chat" replace />;
  }

  const check = async () => {
    setBusy(true);
    setNotice(null);
    try {
      await refreshUser();
      const latest = useAuth.getState().user;
      if (latest?.is_approved) {
        navigate("/chat", { replace: true });
      } else {
        setNotice("Your account is still waiting for approval.");
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthLayout
      title="Approval pending"
      subtitle="Your account exists, but an administrator has not enabled it yet."
      footer={
        <button
          type="button"
          className="text-xs text-muted underline underline-offset-2 hover:text-ink"
          onClick={() => {
            void logout().then(() => navigate("/login"));
          }}
        >
          Sign out and use another account
        </button>
      }
    >
      <div className="space-y-5">
        <div className="flex items-center gap-3 rounded-2xl border border-amber-500/25 bg-amber-500/10 px-4 py-3">
          <Clock className="h-5 w-5 shrink-0 text-amber-400" />
          <div className="min-w-0">
            <p className="text-sm font-medium text-ink">Waiting for approval</p>
            <p className="truncate text-xs text-muted">{email || "this account"}</p>
          </div>
        </div>

        {notice ? <Alert tone="info">{notice}</Alert> : null}

        <div className="flex flex-col gap-2">
          <Button
            type="button"
            onClick={() => void check()}
            loading={busy}
            icon={<RefreshCw className="h-4 w-4" />}
            className="w-full"
          >
            Check status
          </Button>
          <Link
            to="/login"
            className="rounded-xl border border-line/70 px-4 py-2.5 text-center text-sm text-muted transition hover:bg-elevated hover:text-ink"
          >
            Back to sign in
          </Link>
        </div>

        <p className="text-xs leading-relaxed text-muted/80">
          Ask the workspace owner to approve this account from Admin → Users. Once
          approved, signing in again will open the workspace.
        </p>
      </div>
    </AuthLayout>
  );
}
