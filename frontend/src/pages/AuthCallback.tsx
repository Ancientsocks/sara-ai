import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { AuthLayout } from "../components/AuthLayout";
import { Alert, Button, FullPageLoader } from "../components/ui";
import { refreshSession } from "../lib/api";
import { useAuth } from "../stores/auth";

const ERROR_TITLES: Record<string, string> = {
  access_denied: "Google sign-in was cancelled",
  invalid_state: "The sign-in request expired",
  email_unverified: "Email not verified",
  account_conflict: "Account conflict",
  google_not_configured: "Google sign-in is not set up",
};

export default function AuthCallback() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const bootstrap = useAuth((state) => state.bootstrap);
  const [error, setError] = useState<string | null>(null);
  const [working, setWorking] = useState(true);

  const errorCode = params.get("error");
  const errorMessage = params.get("message");
  const status = params.get("status");

  useEffect(() => {
    let cancelled = false;
    const run = async () => {
      if (errorCode) {
        setError(errorMessage || "Google sign-in failed.");
        setWorking(false);
        return;
      }
      // The refresh cookie was set by the backend callback. Exchange it for an
      // access token, then load the profile.
      const renewed = await refreshSession();
      if (cancelled) return;
      if (!renewed) {
        setError("The Google sign-in could not be completed. Try again.");
        setWorking(false);
        return;
      }
      await bootstrap();
      if (cancelled) return;
      const current = useAuth.getState();
      if (current.status === "authenticated" && current.user) {
        navigate("/chat", { replace: true });
      } else {
        setError("Your session could not be started. Try again.");
        setWorking(false);
      }
    };
    void run();
    return () => {
      cancelled = true;
    };
  }, [bootstrap, errorCode, errorMessage, navigate, status]);

  if (working && !error) {
    return <FullPageLoader label="Finishing Google sign-in" />;
  }

  return (
    <AuthLayout
      title="Google sign-in"
      subtitle="SARA uses your real Google account to sign you in."
      footer={
        <Link to="/login" className="font-medium text-accent2 hover:underline">
          Back to sign in
        </Link>
      }
    >
      <div className="space-y-4">
        <Alert tone="error" title={ERROR_TITLES[errorCode ?? ""] ?? "Sign-in failed"}>
          {error}
        </Alert>
        <Button onClick={() => navigate("/login", { replace: true })} className="w-full">
          Try again
        </Button>
      </div>
    </AuthLayout>
  );
}
