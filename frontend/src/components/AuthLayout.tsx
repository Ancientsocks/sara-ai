import { Cpu, MessagesSquare, ShieldCheck, Sparkles } from "lucide-react";
import type { ReactNode } from "react";

export function AuthLayout({
  title,
  subtitle,
  children,
  footer,
}: {
  title: string;
  subtitle: string;
  children: ReactNode;
  footer?: ReactNode;
}) {
  return (
    <div className="flex min-h-full items-stretch">
      <section className="relative hidden w-[46%] flex-col justify-between overflow-hidden border-r border-line/60 p-10 lg:flex">
        <div className="absolute inset-0 bg-gradient-to-br from-accent/20 via-transparent to-accent2/20" />
        <div className="relative flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-gradient-to-br from-accent to-accent2 text-white shadow-lg shadow-accent/30">
            <Sparkles className="h-5 w-5" />
          </div>
          <div>
            <p className="text-base font-semibold tracking-wide">SARA</p>
            <p className="text-[11px] uppercase tracking-[0.22em] text-muted">
              Private AI workspace
            </p>
          </div>
        </div>

        <div className="relative max-w-md">
          <h1 className="text-3xl font-semibold leading-tight tracking-tight">
            One private workspace for every model you run.
          </h1>
          <p className="mt-3 text-sm leading-relaxed text-muted">
            Create your free account, connect your own AI provider keys, and chat with
            any model you choose. Your conversations, files and credentials stay private
            to you.
          </p>
          <ul className="mt-8 space-y-3 text-sm text-muted">
            <li className="flex items-center gap-3">
              <Cpu className="h-4 w-4 text-accent" />
              Multi-provider model registry, discovered live
            </li>
            <li className="flex items-center gap-3">
              <MessagesSquare className="h-4 w-4 text-accent2" />
              Streaming chat with Markdown and code highlighting
            </li>
            <li className="flex items-center gap-3">
              <ShieldCheck className="h-4 w-4 text-accent" />
              Encrypted credentials, private workspace per user
            </li>
          </ul>
        </div>

        <p className="relative text-[11px] text-muted/70">
          Your API keys are encrypted at rest and never sent to the browser.
        </p>
      </section>

      <section className="flex flex-1 items-center justify-center px-5 py-10 sm:px-8">
        <div className="w-full max-w-sm animate-rise">
          <div className="mb-8 flex items-center gap-2.5 lg:hidden">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-accent to-accent2 text-white">
              <Sparkles className="h-4 w-4" />
            </div>
            <p className="text-sm font-semibold tracking-wide">SARA</p>
          </div>
          <h2 className="text-2xl font-semibold tracking-tight">{title}</h2>
          <p className="mt-1.5 text-sm text-muted">{subtitle}</p>
          <div className="mt-7">{children}</div>
          {footer ? <div className="mt-6 text-sm text-muted">{footer}</div> : null}
        </div>
      </section>
    </div>
  );
}
