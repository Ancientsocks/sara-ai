import { Compass } from "lucide-react";
import { Link } from "react-router-dom";

import { Brand } from "../components/AppShell";

export default function NotFound() {
  return (
    <div className="flex min-h-full flex-col items-center justify-center gap-6 p-8 text-center">
      <Brand />
      <div className="flex h-14 w-14 items-center justify-center rounded-2xl border border-line/70 bg-surface text-accent">
        <Compass className="h-6 w-6" />
      </div>
      <div>
        <h1 className="text-2xl font-semibold">Page not found</h1>
        <p className="mt-1 text-sm text-muted">
          The page you were looking for does not exist in this workspace.
        </p>
      </div>
      <Link
        to="/chat"
        className="rounded-xl bg-gradient-to-r from-accent to-accent2 px-4 py-2.5 text-sm font-medium text-white"
      >
        Back to chat
      </Link>
    </div>
  );
}
