import {
  Check,
  KeyRound,
  LogOut,
  Monitor,
  Moon,
  RotateCcw,
  ShieldCheck,
  Sun,
  User as UserIcon,
} from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { SettingsNav } from "../components/SettingsNav";
import {
  Alert,
  Badge,
  Button,
  Field,
  Input,
  PasswordInput,
  SectionHeader,
  Textarea,
  Toggle,
  cn,
} from "../components/ui";
import { formatDate } from "../lib/format";
import { useAuth } from "../stores/auth";
import { DEFAULT_SYSTEM_PROMPT, usePrefs } from "../stores/prefs";
import { useUI, type Theme } from "../stores/ui";

const themes: { value: Theme; label: string; icon: typeof Sun }[] = [
  { value: "dark", label: "Dark", icon: Moon },
  { value: "light", label: "Light", icon: Sun },
  { value: "system", label: "System", icon: Monitor },
];

export default function SettingsPage() {
  const user = useAuth((state) => state.user);
  const logout = useAuth((state) => state.logout);
  const navigate = useNavigate();

  const theme = useUI((state) => state.theme);
  const setTheme = useUI((state) => state.setTheme);

  const systemPrompt = usePrefs((state) => state.systemPrompt);
  const temperature = usePrefs((state) => state.temperature);
  const maxTokens = usePrefs((state) => state.maxTokens);
  const streaming = usePrefs((state) => state.streaming);
  const setSystemPrompt = usePrefs((state) => state.setSystemPrompt);
  const setTemperature = usePrefs((state) => state.setTemperature);
  const setMaxTokens = usePrefs((state) => state.setMaxTokens);
  const setStreaming = usePrefs((state) => state.setStreaming);

  const [tokenInput, setTokenInput] = useState(maxTokens ? String(maxTokens) : "");
  const [saved, setSaved] = useState(false);

  const changePassword = useAuth((state) => state.changePassword);
  const setPassword = useAuth((state) => state.setPassword);
  const hasPassword = user?.has_password !== false;
  const [passwords, setPasswords] = useState({ current: "", next: "", confirm: "" });
  const [passwordBusy, setPasswordBusy] = useState(false);
  const [passwordNotice, setPasswordNotice] = useState<
    { tone: "error" | "success"; text: string } | null
  >(null);

  const submitPassword = async () => {
    setPasswordNotice(null);
    if (passwords.next.length < 8) {
      setPasswordNotice({ tone: "error", text: "The new password must be at least 8 characters." });
      return;
    }
    if (passwords.next !== passwords.confirm) {
      setPasswordNotice({ tone: "error", text: "The new passwords do not match." });
      return;
    }
    setPasswordBusy(true);
    try {
      if (hasPassword) {
        await changePassword(passwords.current, passwords.next);
      } else {
        await setPassword(passwords.next);
      }
      setPasswords({ current: "", next: "", confirm: "" });
      setPasswordNotice({
        tone: "success",
        text: hasPassword
          ? "Password updated. Other sessions have been signed out."
          : "Password set. You can now sign in with email and password too.",
      });
    } catch (error) {
      setPasswordNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "Could not change the password.",
      });
    } finally {
      setPasswordBusy(false);
    }
  };

  const flashSaved = () => {
    setSaved(true);
    window.setTimeout(() => setSaved(false), 1800);
  };

  return (
    <div className="h-full overflow-y-auto px-4 py-6 sm:px-6 lg:px-8">
      <div className="mx-auto max-w-3xl space-y-6">
        <SectionHeader
          title="Settings"
          description="Your profile, appearance and chat defaults. Preferences are stored in this browser."
        />

        <SettingsNav active="general" />

        <section className="card p-5">
          <div className="mb-4 flex items-center gap-2">
            <UserIcon className="h-4 w-4 text-accent" />
            <h2 className="text-sm font-semibold text-ink">Profile</h2>
          </div>
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center">
            <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-accent to-accent2 text-xl font-semibold uppercase text-white">
              {user?.email?.slice(0, 1) ?? "?"}
            </div>
            <div className="min-w-0 flex-1 space-y-1">
              <p className="truncate text-sm font-medium text-ink">{user?.email}</p>
              <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted">
                <Badge tone={user?.is_admin ? "violet" : "slate"}>
                  {user?.is_admin ? (
                    <>
                      <ShieldCheck className="h-3 w-3" /> administrator
                    </>
                  ) : (
                    "member"
                  )}
                </Badge>
                <span>member since {formatDate(user?.created_at)}</span>
              </div>
              <p className="font-mono text-[10px] text-muted/70">{user?.id}</p>
            </div>
          </div>
        </section>

        <section className="card p-5">
          <div className="mb-4 flex items-center gap-2">
            <KeyRound className="h-4 w-4 text-accent" />
            <h2 className="text-sm font-semibold text-ink">
              {hasPassword ? "Password" : "Set a password"}
            </h2>
          </div>
          {!hasPassword ? (
            <p className="mb-3 text-xs text-muted">
              You signed in with Google. Add a password to also sign in with email and
              password. You do not need a current password.
            </p>
          ) : null}
          {passwordNotice ? <Alert tone={passwordNotice.tone}>{passwordNotice.text}</Alert> : null}
          <div className="mt-3 space-y-3">
            {hasPassword ? (
              <Field label="Current password" htmlFor="current-password">
                <PasswordInput
                  id="current-password"
                  autoComplete="current-password"
                  value={passwords.current}
                  onChange={(event) =>
                    setPasswords((state) => ({ ...state, current: event.target.value }))
                  }
                />
              </Field>
            ) : null}
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="New password" htmlFor="new-password" hint="Minimum 8 characters.">
                <PasswordInput
                  id="new-password"
                  autoComplete="new-password"
                  value={passwords.next}
                  onChange={(event) =>
                    setPasswords((state) => ({ ...state, next: event.target.value }))
                  }
                />
              </Field>
              <Field label="Confirm new password" htmlFor="confirm-password">
                <PasswordInput
                  id="confirm-password"
                  autoComplete="new-password"
                  value={passwords.confirm}
                  onChange={(event) =>
                    setPasswords((state) => ({ ...state, confirm: event.target.value }))
                  }
                />
              </Field>
            </div>
            <div className="flex justify-end">
              <Button loading={passwordBusy} onClick={() => void submitPassword()}>
                {hasPassword ? "Update password" : "Set password"}
              </Button>
            </div>
          </div>
        </section>

        <section className="card p-5">
          <h2 className="mb-1 text-sm font-semibold text-ink">Appearance</h2>
          <p className="mb-4 text-xs text-muted">Choose how SARA looks on this device.</p>
          <div className="grid grid-cols-3 gap-2">
            {themes.map((option) => (
              <button
                key={option.value}
                type="button"
                onClick={() => setTheme(option.value)}
                className={cn(
                  "flex flex-col items-center gap-2 rounded-xl border px-3 py-4 text-xs transition",
                  theme === option.value
                    ? "border-accent/60 bg-accent/10 text-ink"
                    : "border-line/60 bg-bg/40 text-muted hover:bg-elevated/60 hover:text-ink",
                )}
              >
                <option.icon className="h-4 w-4" />
                {option.label}
                {theme === option.value ? <Check className="h-3 w-3 text-accent" /> : null}
              </button>
            ))}
          </div>
        </section>

        <section className="card space-y-4 p-5">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-ink">Chat preferences</h2>
              <p className="text-xs text-muted">Applied to new messages in this browser.</p>
            </div>
            {saved ? (
              <span className="flex items-center gap-1 text-xs text-emerald-400">
                <Check className="h-3.5 w-3.5" /> Saved
              </span>
            ) : null}
          </div>

          <Field
            label="System prompt"
            htmlFor="system-prompt"
            hint="Sent with every request as the system message."
          >
            <Textarea
              id="system-prompt"
              rows={4}
              value={systemPrompt}
              onChange={(event) => setSystemPrompt(event.target.value)}
              onBlur={flashSaved}
            />
          </Field>

          <div className="grid gap-4 sm:grid-cols-2">
            <Field label={`Temperature · ${temperature.toFixed(1)}`} htmlFor="temperature">
              <input
                id="temperature"
                type="range"
                min={0}
                max={2}
                step={0.1}
                value={temperature}
                onChange={(event) => setTemperature(Number(event.target.value))}
                onMouseUp={flashSaved}
                className="mt-2 w-full accent-[rgb(var(--c-accent))]"
              />
              <div className="mt-1 flex justify-between text-[10px] text-muted">
                <span>precise</span>
                <span>creative</span>
              </div>
            </Field>

            <Field
              label="Max output tokens"
              htmlFor="max-tokens"
              hint="Blank uses the provider's default."
            >
              <Input
                id="max-tokens"
                type="number"
                min={1}
                value={tokenInput}
                onChange={(event) => setTokenInput(event.target.value)}
                onBlur={() => {
                  const parsed = Number(tokenInput);
                  setMaxTokens(tokenInput.trim() && parsed > 0 ? Math.floor(parsed) : null);
                  flashSaved();
                }}
                placeholder="provider default"
              />
            </Field>
          </div>

          <Toggle
            checked={streaming}
            onChange={(value) => {
              setStreaming(value);
              flashSaved();
            }}
            label="Stream responses"
            description="Show tokens as they arrive. Turn off to wait for the complete response."
          />

          <div className="flex justify-end">
            <Button
              variant="ghost"
              size="sm"
              icon={<RotateCcw className="h-3.5 w-3.5" />}
              onClick={() => {
                setSystemPrompt(DEFAULT_SYSTEM_PROMPT);
                setTemperature(0.7);
                setMaxTokens(null);
                setStreaming(true);
                setTokenInput("");
                flashSaved();
              }}
            >
              Reset defaults
            </Button>
          </div>
        </section>

        <section className="card flex flex-col items-start justify-between gap-3 p-5 sm:flex-row sm:items-center">
          <div>
            <h2 className="text-sm font-semibold text-ink">Session</h2>
            <p className="text-xs text-muted">
              Signing out revokes every refresh token for this account.
            </p>
          </div>
          <Button
            variant="outline"
            icon={<LogOut className="h-4 w-4" />}
            onClick={() => {
              void logout().then(() => navigate("/login"));
            }}
          >
            Sign out
          </Button>
        </section>
      </div>
    </div>
  );
}
