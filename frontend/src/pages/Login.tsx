import { ArrowRight } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { AuthLayout } from "../components/AuthLayout";
import { Alert, Button, Field, Input } from "../components/ui";
import { ApiError } from "../lib/api";
import { useAuth } from "../stores/auth";

interface PendingDetail {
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
  const [pending, setPending] = useState(false);
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setPending(false);
    setBusy(true);
    try {
      await login(email.trim(), password);
      navigate("/chat", { replace: true });
    } catch (err) {
      const detail = err instanceof ApiError ? (err.detail as PendingDetail | undefined) : undefined;
      if (detail?.status === "pending_approval") {
        setPending(true);
        navigate("/pending", { replace: true, state: { email: email.trim() } });
      } else if (detail?.status === "disabled") {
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
      subtitle="Sign in to your SARA AI workspace."
      footer={
        <span>
          Need an account?{" "}
          <Link to="/register" className="font-medium text-accent2 hover:underline">
            Request access
          </Link>
        </span>
      }
    >
      <form onSubmit={submit} className="space-y-4">
        {error ? <Alert tone="error">{error}</Alert> : null}
        {pending ? (
          <Alert tone="warning" title="Approval required">
            An administrator must approve your account before you can sign in.
          </Alert>
        ) : null}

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
          <Input
            id="password"
            type="password"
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
