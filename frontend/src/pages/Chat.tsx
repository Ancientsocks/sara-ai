import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowUp,
  Braces,
  FileText,
  Mail,
  Plus,
  Sparkles,
  Square,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Link } from "react-router-dom";

import { ChatMessage } from "../components/ChatMessage";
import { ModelPicker } from "../components/ModelPicker";
import { Alert, Button, Spinner } from "../components/ui";
import { api } from "../lib/api";
import { streamChat } from "../lib/sse";
import type { ChatRequestMessage, ChatResult, ModelListResponse } from "../lib/types";
import { newId, useChat } from "../stores/chat";
import { usePrefs } from "../stores/prefs";

const SUGGESTIONS = [
  { icon: Braces, label: "Explain a code snippet", prompt: "Explain what this code does and suggest one improvement:\n\n```\n\n```" },
  { icon: FileText, label: "Summarise a document", prompt: "Summarise the following text in five bullet points:\n\n" },
  { icon: Mail, label: "Draft a reply", prompt: "Draft a concise, friendly reply to this message:\n\n" },
];

export default function Chat() {
  const conversations = useChat((state) => state.conversations);
  const activeId = useChat((state) => state.activeId);
  const loadingConversations = useChat((state) => state.loading);
  const bootstrapConversations = useChat((state) => state.bootstrap);
  const loadConversation = useChat((state) => state.loadConversation);
  const createConversation = useChat((state) => state.createConversation);
  const setActive = useChat((state) => state.setActive);
  const setModel = useChat((state) => state.setModel);
  const appendMessage = useChat((state) => state.appendMessage);
  const updateMessage = useChat((state) => state.updateMessage);
  const deleteMessage = useChat((state) => state.deleteMessage);
  const truncateFrom = useChat((state) => state.truncateFrom);

  const systemPrompt = usePrefs((state) => state.systemPrompt);
  const temperature = usePrefs((state) => state.temperature);
  const maxTokens = usePrefs((state) => state.maxTokens);
  const streaming = usePrefs((state) => state.streaming);

  const modelsQuery = useQuery({
    queryKey: ["models"],
    queryFn: () => api<ModelListResponse>("/api/models"),
    staleTime: 15_000,
  });
  const models = modelsQuery.data?.models ?? [];

  const active = conversations.find((conversation) => conversation.id === activeId) ?? null;

  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [streamingId, setStreamingId] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const hasMessages = Boolean(active && active.messages.length > 0);
  const selectedUnavailable = Boolean(
    active?.model && models.length > 0 && !models.some((model) => model.id === active.model),
  );

  // Load the signed-in user's conversations from the backend on first render.
  useEffect(() => {
    void bootstrapConversations();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Ensure there is always a conversation to work in once the list has loaded.
  useEffect(() => {
    if (loadingConversations) return;
    if (conversations.length === 0) {
      void createConversation(models[0]?.id ?? "", models[0]?.provider ?? null);
    } else if (!activeId) {
      setActive(conversations[0].id);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadingConversations, conversations.length, activeId]);

  // Adopt the first discovered model for a fresh conversation.
  useEffect(() => {
    if (active && !active.model && models.length > 0) {
      setModel(active.id, models[0].id, models[0].provider);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active?.id, active?.model, models.length]);

  const lastContentLength = useMemo(
    () => active?.messages.reduce((total, message) => total + message.content.length, 0) ?? 0,
    [active?.messages],
  );

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [active?.id, active?.messages.length, lastContentLength, streamingId]);

  const getMessage = (conversationId: string, messageId: string) =>
    useChat
      .getState()
      .conversations.find((conversation) => conversation.id === conversationId)
      ?.messages.find((message) => message.id === messageId);

  const buildHistory = (
    messages: { role: "user" | "assistant"; content: string; error?: string }[],
  ): ChatRequestMessage[] =>
    messages
      .filter((message) => message.content.trim().length > 0 && !message.error)
      .map((message) => ({ role: message.role, content: message.content }));

  const ensureModel = (): string | null => {
    if (!active) return null;
    if (modelsQuery.isPending) {
      setNotice("Models are still loading. Try again in a moment.");
      return null;
    }
    if (models.length === 0) {
      setNotice(
        "No models are available yet. Add a provider and run model discovery first.",
      );
      return null;
    }
    if (!active.model) {
      setNotice("Choose a model before sending a message.");
      return null;
    }
    if (!models.some((model) => model.id === active.model)) {
      setNotice("The selected model is no longer available. Pick another model.");
      return null;
    }
    return active.model;
  };

  const runCompletion = async (
    conversationId: string,
    model: string,
    provider: string | null,
    content: string,
    clientId: string | null = null,
    regenerateMessageId: string | null = null,
    editMessageId: string | null = null,
  ) => {
    let assistantId: string | null = null;
    setBusy(true);
    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const handlers: any = {
        onStart: (meta: any) => {
          if (!regenerateMessageId && !editMessageId) {
            appendMessage(conversationId, {
              id: meta.user_message_id,
              role: "user",
              content,
              createdAt: new Date().toISOString(),
            });
          } else if (editMessageId) {
            appendMessage(conversationId, {
              id: editMessageId,
              role: "user",
              content,
              createdAt: new Date().toISOString(),
            });
            updateMessage(conversationId, editMessageId, { content });
          }
          appendMessage(conversationId, {
            id: meta.assistant_message_id,
            role: "assistant",
            content: "",
            createdAt: new Date().toISOString(),
            model: meta.model || model,
            provider: meta.provider || provider || undefined,
          });
          assistantId = meta.assistant_message_id;
          setStreamingId(meta.assistant_message_id);
          updateMessage(conversationId, meta.assistant_message_id, {
            provider: meta.provider,
            model: meta.model || model,
          });
        },
        onFinish: (reason: string | null) => {
          if (assistantId)
            updateMessage(conversationId, assistantId, { finishReason: reason });
        },
        onUsage: (usage: any) => {
          if (assistantId) updateMessage(conversationId, assistantId, { usage });
        },
        onError: (error: any) => {
          if (assistantId)
            updateMessage(conversationId, assistantId, {
              error:
                error?.message ??
                error?.error ??
                "The provider returned an error while streaming.",
            });
        },
      };
      if (streaming) {
        handlers.onDelta = (delta: string) => {
          if (!assistantId) return;
          const current =
            getMessage(conversationId, assistantId)?.content ?? "";
          updateMessage(conversationId, assistantId, {
            content: current + delta,
          });
        };
      }

      await streamChat(
        {
          conversation_id: conversationId,
          model,
          provider: provider || undefined,
          messages: [],
          content,
          stream: streaming,
          system: systemPrompt || undefined,
          temperature,
          max_tokens: maxTokens ?? undefined,
          client_message_id: clientId ?? undefined,
          regenerate_message_id: regenerateMessageId ?? undefined,
          edit_message_id: editMessageId ?? undefined,
        } as any,
        handlers,
        controller.signal,
      );
    } catch (error) {
      if ((error as DOMException)?.name === "AbortError") {
        if (assistantId) {
          const current =
            getMessage(conversationId, assistantId)?.content ?? "";
          updateMessage(conversationId, assistantId, {
            stopped: true,
            content: current || "Generation stopped.",
          });
        }
      } else if (assistantId) {
        updateMessage(conversationId, assistantId, {
          error: error instanceof Error ? error.message : "The request failed.",
        });
      }
    } finally {
      setBusy(false);
      setStreamingId(null);
      abortRef.current = null;
      await loadConversation(conversationId).catch(() => {});
    }
  };

  const send = async () => {
    if (!active || busy) return;
    const text = draft.trim();
    if (!text) return;
    const model = ensureModel();
    if (!model) return;

    const clientId = newId();
    setDraft("");
    setNotice(null);
    await runCompletion(active.id, model, active.provider ?? null, text, clientId, null, null);
  };

  const regenerate = async (messageId: string) => {
    if (!active || busy) return;
    const model = ensureModel();
    if (!model) return;
    const index = active.messages.findIndex((message) => message.id === messageId);
    if (index < 0) return;
    truncateFrom(active.id, messageId);
    setNotice(null);
    await runCompletion(
      active.id,
      model,
      active.provider ?? null,
      "",
      null,
      messageId,
      null,
    );
  };

  const editMessage = async (messageId: string, content: string) => {
    if (!active || busy) return;
    const model = ensureModel();
    if (!model) return;
    const index = active.messages.findIndex((message) => message.id === messageId);
    if (index < 0) return;
    truncateFrom(active.id, messageId);
    setNotice(null);
    await runCompletion(
      active.id,
      model,
      active.provider ?? null,
      content,
      null,
      null,
      messageId,
    );
  };

  const stop = () => abortRef.current?.abort();

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void send();
    }
  };

  useEffect(() => {
    const node = textareaRef.current;
    if (!node) return;
    node.style.height = "auto";
    node.style.height = `${Math.min(node.scrollHeight, 220)}px`;
  }, [draft]);

  if (!active) {
    return <div className="flex h-full items-center justify-center"><Spinner /></div>;
  }

  return (
    <div className="flex h-full flex-col">
      <header className="flex shrink-0 flex-wrap items-center gap-3 border-b border-line/60 px-4 py-3 sm:px-6">
        <div className="min-w-0 flex-1">
          <h1 className="truncate text-sm font-semibold text-ink">{active.title}</h1>
          <p className="text-[11px] text-muted">
            {active.messages.length} message{active.messages.length === 1 ? "" : "s"} · saved
            to your account
          </p>
        </div>
        <ModelPicker
          value={active.model || null}
          onChange={(model) => {
            if (!model) return;
            setModel(active.id, model.id, model.provider);
            setNotice(null);
          }}
          align="right"
        />
        <Button
          variant="outline"
          size="sm"
          icon={<Plus className="h-3.5 w-3.5" />}
          onClick={() => createConversation(models[0]?.id ?? "", models[0]?.provider ?? null)}
          className="hidden sm:inline-flex"
        >
          New
        </Button>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-6 sm:px-6">
        <div className="mx-auto flex max-w-3xl flex-col gap-6">
          {notice ? (
            <Alert tone="warning" title="Before you send">
              {notice}
            </Alert>
          ) : null}

          {modelsQuery.isError ? (
            <Alert tone="error" title="Could not load models">
              The model registry request failed. Check that the backend is running, then retry.
            </Alert>
          ) : null}

          {!modelsQuery.isPending && models.length === 0 ? (
            <Alert tone="info" title="No models yet">
              Connect a provider and run <span className="font-medium">Discover models</span> to
              populate the registry.{" "}
              <Link to="/providers" className="underline">
                Open providers
              </Link>
            </Alert>
          ) : null}

          {selectedUnavailable ? (
            <div className="flex items-start gap-2 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-300">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              <span>
                “{active.model}” is not offered by any enabled provider right now. Pick another
                model to continue this conversation.
              </span>
            </div>
          ) : null}

          {!hasMessages ? (
            <div className="flex flex-col items-center justify-center gap-6 py-10 text-center animate-rise">
              <div className="flex h-16 w-16 items-center justify-center rounded-3xl bg-gradient-to-br from-accent to-accent2 text-white shadow-glow">
                <Sparkles className="h-7 w-7" />
              </div>
              <div>
                <h2 className="text-2xl font-semibold tracking-tight">How can I help?</h2>
                <p className="mt-1.5 text-sm text-muted">
                  {active.model
                    ? `Ready with ${active.model}. Ask anything, or start from an idea below.`
                    : "Choose a model from the picker above to begin."}
                </p>
              </div>
              <div className="grid w-full gap-2 sm:grid-cols-3">
                {SUGGESTIONS.map((suggestion) => (
                  <button
                    key={suggestion.label}
                    type="button"
                    onClick={() => {
                      setDraft(suggestion.prompt);
                      textareaRef.current?.focus();
                    }}
                    className="flex items-start gap-2 rounded-xl border border-line/60 bg-surface/50 p-3 text-left text-xs text-muted transition hover:border-accent/40 hover:bg-elevated/60 hover:text-ink"
                  >
                    <suggestion.icon className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
                    {suggestion.label}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="flex flex-col gap-7">
              {active.messages.map((message, index) => (
                <ChatMessage
                  key={message.id}
                  message={message}
                  streaming={streamingId === message.id}
                  canRegenerate={
                    message.role === "assistant" && !busy && index === active.messages.length - 1
                  }
                  onEdit={(content) => void editMessage(message.id, content)}
                  onDelete={() => deleteMessage(active.id, message.id)}
                  onRegenerate={() => void regenerate(message.id)}
                />
              ))}
            </div>
          )}
          <div ref={bottomRef} />
        </div>
      </div>

      <div className="shrink-0 border-t border-line/60 bg-bg/60 px-4 py-3 backdrop-blur sm:px-6">
        <div className="mx-auto max-w-3xl">
          <div className="rounded-2xl border border-line/70 bg-surface/80 p-2 shadow-panel focus-within:border-accent/50">
            <textarea
              ref={textareaRef}
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={onKeyDown}
              rows={1}
              placeholder={
                models.length === 0
                  ? "Discover a model to start chatting…"
                  : "Message SARA…  (Enter to send, Shift+Enter for a new line)"
              }
              className="max-h-56 w-full resize-none bg-transparent px-3 py-2 text-[0.95rem] text-ink placeholder:text-muted/60 focus:outline-none"
              disabled={busy || models.length === 0}
            />
            <div className="flex items-center justify-between gap-2 px-2 pb-1">
              <div className="flex flex-wrap items-center gap-2 text-[10px] text-muted/80">
                <span className="chip !border-line/50 !py-0.5">
                  temp {temperature.toFixed(1)}
                </span>
                <span className="chip !border-line/50 !py-0.5">
                  {maxTokens ? `${maxTokens} max tokens` : "provider default tokens"}
                </span>
                <span className="chip !border-line/50 !py-0.5">
                  {streaming ? "streaming" : "single response"}
                </span>
                {selectedUnavailable ? (
                  <span className="text-amber-400">model unavailable</span>
                ) : null}
              </div>

              {busy ? (
                <Button
                  variant="danger"
                  size="sm"
                  onClick={stop}
                  icon={<Square className="h-3 w-3 fill-current" />}
                >
                  Stop
                </Button>
              ) : (
                <Button
                  type="button"
                  size="sm"
                  onClick={() => void send()}
                  disabled={!draft.trim() || models.length === 0}
                  icon={<ArrowUp className="h-3.5 w-3.5" />}
                  className="!px-3"
                >
                  Send
                </Button>
              )}
            </div>
          </div>
          <p className="mt-2 text-center text-[10px] text-muted/60">
            Conversations are saved to your account. Responses come from the provider you
            selected — verify important information.
          </p>
        </div>
      </div>
    </div>
  );
}
