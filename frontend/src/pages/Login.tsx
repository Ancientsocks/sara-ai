import { ArrowRight } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { AuthLayout } from "../components/AuthLayout";
import { AuthDivider, GoogleSignInButton } from "../components/GoogleButton";
import { Alert, Button, Field, Input, PasswordInput } from "../components/ui";
import { ApiError, api } from "../lib/api";
import { useAuth } from "../stores/auth";

interface DisabledDetail {
  status?: string;
  message?: string;
}

export default function Login() {
  const login = useAuth((state) => state.login);
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState((location.state as { email?: string })?.email ?? "");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Google sign-in is kept in the code but hidden while the server's temporary
  // switch is off. The server decides; this page only follows its answer.
  const [googleReady, setGoogleReady] = useState(false);

  useEffect(() => {
    let alive = true;
    api<{ google?: boolean }>("/auth/providers")
      .then((data) => {
        if (alive) setGoogleReady(Boolean(data.google));
      })
      .catch(() => {
        if (alive) setGoogleReady(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await login(email.trim(), password);
      navigate("/chat", { replace: true });
    } catch (err) {
      const detail = err instanceof ApiError ? (err.detail as DisabledDetail | undefined) : undefined;
      if (detail?.status === "disabled") {
        setError(detail.message ?? "This account has been disabled.");
      } else {
        setError(err instanceof Error ? err.message : "Sign-in failed.");
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthLayout
      title="Welcome back"
      subtitle="Sign in to your SARA workspace."
      footer={
        <span>
          Need an account?{" "}
          <Link to="/register" className="font-medium text-accent2 hover:underline">
            Create an account
          </Link>
        </span>
      }
    >
      {googleReady ? (
        <>
          <GoogleSignInButton />
          <AuthDivider />
        </>
      ) : null}
      <form onSubmit={submit} className="space-y-4">
        {error ? <Alert tone="error">{error}</Alert> : null}

        <Field label="Email" htmlFor="email">
          <Input
            id="email"
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            placeholder="you@example.com"
          />
        </Field>

        <Field label="Password" htmlFor="password">
          <PasswordInput
            id="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            placeholder="••••••••"
          />
        </Field>

        <Button type="submit" loading={busy} className="w-full" icon={<ArrowRight className="h-4 w-4" />}>
          Sign in
        </Button>
      </form>
    </AuthLayout>
  );
}
