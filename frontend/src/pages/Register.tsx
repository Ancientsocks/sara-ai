import { UserPlus } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";

import { AuthLayout } from "../components/AuthLayout";
import { AuthDivider, GoogleSignInButton } from "../components/GoogleButton";
import { Alert, Button, Field, Input, PasswordInput } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../stores/auth";

export default function Register() {
  const register = useAuth((state) => state.register);
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Google sign-up is kept in the code but hidden while the server's temporary
  // switch is off.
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

    if (password.length < 8) {
      setError("Password must be at least 8 characters.");
      return;
    }
    if (password !== confirm) {
      setError("Passwords do not match.");
      return;
    }

    setBusy(true);
    try {
      await register(email.trim(), password);
      navigate("/chat", { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Registration failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthLayout
      title="Create your account"
      subtitle="Anyone can join. Every account gets its own private workspace."
      footer={
        <span>
          Already have an account?{" "}
          <Link to="/login" className="font-medium text-accent2 hover:underline">
            Sign in
          </Link>
        </span>
      }
    >
      {googleReady ? (
        <>
          <GoogleSignInButton label="Sign up with Google" />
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

        <Field label="Password" htmlFor="password" hint="Minimum 8 characters.">
          <PasswordInput
            id="password"
            autoComplete="new-password"
            required
            minLength={8}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            placeholder="Choose a strong password"
          />
        </Field>

        <Field label="Confirm password" htmlFor="confirm">
          <PasswordInput
            id="confirm"
            autoComplete="new-password"
            required
            value={confirm}
            onChange={(event) => setConfirm(event.target.value)}
            placeholder="Repeat your password"
          />
        </Field>

        <Button type="submit" loading={busy} className="w-full" icon={<UserPlus className="h-4 w-4" />}>
          Create account
        </Button>

        <p className="text-center text-xs text-muted/80">
          Your account is ready immediately. You bring your own AI provider keys, and your
          chats, files and connections stay private to you.
        </p>
      </form>
    </AuthLayout>
  );
}
