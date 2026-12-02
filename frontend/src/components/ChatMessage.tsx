import clsx from "clsx";
import {
  AlertCircle,
  Check,
  Copy,
  Pencil,
  RotateCcw,
  Sparkles,
  Trash2,
} from "lucide-react";
import { useState, type ReactNode } from "react";

import { formatTokens } from "../lib/format";
import type { ChatMessage as ChatMessageModel } from "../stores/chat";
import { Markdown } from "./Markdown";
import { Button, Textarea } from "./ui";

interface ChatMessageProps {
  message: ChatMessageModel;
  streaming?: boolean;
  canRegenerate?: boolean;
  onEdit: (content: string) => void;
  onDelete: () => void;
  onRegenerate: () => void;
}

export function ChatMessage({
  message,
  streaming,
  canRegenerate,
  onEdit,
  onDelete,
  onRegenerate,
}: ChatMessageProps) {
  const [copied, setCopied] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(message.content);

  const isUser = message.role === "user";

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(message.content);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard unavailable */
    }
  };

  const saveEdit = () => {
    const next = draft.trim();
    if (!next || next === message.content) {
      setEditing(false);
      setDraft(message.content);
      return;
    }
    setEditing(false);
    onEdit(next);
  };

  if (isUser) {
    return (
      <div className="group flex flex-col items-end gap-1.5 animate-rise">
        {editing ? (
          <div className="w-full max-w-2xl rounded-2xl border border-line/70 bg-surface p-3">
            <Textarea
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              rows={Math.min(12, Math.max(3, draft.split("\n").length + 1))}
              autoFocus
            />
            <div className="mt-2 flex justify-end gap-2">
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setEditing(false);
                  setDraft(message.content);
                }}
              >
                Cancel
              </Button>
              <Button size="sm" onClick={saveEdit}>
                Save & resend
              </Button>
            </div>
          </div>
        ) : (
          <div className="max-w-2xl rounded-2xl rounded-br-md border border-accent/25 bg-accent/10 px-4 py-3">
            <p className="whitespace-pre-wrap text-[0.95rem] leading-7 text-ink">
              {message.content}
            </p>
          </div>
        )}

        <div className="flex items-center gap-1 opacity-0 transition group-hover:opacity-100 focus-within:opacity-100">
          <IconButton label="Edit message" onClick={() => { setDraft(message.content); setEditing(true); }}>
            <Pencil className="h-3.5 w-3.5" />
          </IconButton>
          <IconButton label="Copy message" onClick={copy}>
            {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
          </IconButton>
          <IconButton label="Delete message" onClick={onDelete} danger>
            <Trash2 className="h-3.5 w-3.5" />
          </IconButton>
        </div>
      </div>
    );
  }

  return (
    <div className="group flex gap-3 animate-rise">
      <div className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-accent to-accent2 text-white shadow-lg shadow-accent/20">
        <Sparkles className="h-4 w-4" />
      </div>

      <div className="min-w-0 flex-1">
        <div className="mb-1 flex flex-wrap items-center gap-2 text-[11px] text-muted">
          <span className="font-semibold text-ink">SARA</span>
          {message.model ? (
            <span className="truncate font-mono">{message.model}</span>
          ) : null}
          {message.usage?.total_tokens != null ? (
            <span>· {formatTokens(message.usage.total_tokens)} tokens</span>
          ) : null}
          {message.latencyMs ? <span>· {message.latencyMs} ms</span> : null}
          {message.stopped ? <span className="text-amber-400">· stopped</span> : null}
        </div>

        {message.error ? (
          <div className="flex items-start gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-sm text-rose-200">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{message.error}</span>
          </div>
        ) : null}

        {message.content ? (
          <div className={clsx(streaming && "after:ml-0.5 after:inline-block after:h-4 after:w-1.5 after:animate-pulseDot after:rounded-sm after:bg-accent after:align-text-bottom")}>
            <Markdown content={message.content} />
          </div>
        ) : streaming ? (
          <div className="flex items-center gap-1.5 py-2">
            {[0, 1, 2].map((index) => (
              <span
                key={index}
                className="h-1.5 w-1.5 rounded-full bg-accent animate-pulseDot"
                style={{ animationDelay: `${index * 140}ms` }}
              />
            ))}
            <span className="ml-1 text-xs text-muted">Thinking…</span>
          </div>
        ) : null}

        {!streaming ? (
          <div className="mt-2 flex items-center gap-1 opacity-0 transition group-hover:opacity-100 focus-within:opacity-100">
            <IconButton label="Copy response" onClick={copy}>
              {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
            </IconButton>
            {canRegenerate ? (
              <IconButton label="Regenerate response" onClick={onRegenerate}>
                <RotateCcw className="h-3.5 w-3.5" />
              </IconButton>
            ) : null}
            <IconButton label="Delete message" onClick={onDelete} danger>
              <Trash2 className="h-3.5 w-3.5" />
            </IconButton>
          </div>
        ) : null}
      </div>
    </div>
  );
}

function IconButton({
  label,
  onClick,
  children,
  danger,
}: {
  label: string;
  onClick: () => void;
  children: ReactNode;
  danger?: boolean;
}) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      onClick={onClick}
      className={clsx(
        "rounded-lg p-1.5 text-muted transition hover:bg-elevated hover:text-ink",
        danger && "hover:text-rose-400",
      )}
    >
      {children}
    </button>
  );
}
