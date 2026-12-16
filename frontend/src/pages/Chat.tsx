import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowUp,
  Braces,
  FileText,
  FolderKanban,
  Mail,
  Mic,
  Paperclip,
  Plus,
  Sparkles,
  Square,
  Trash2,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { ChatMessage } from "../components/ChatMessage";
import { ProjectPanel } from "../components/ProjectPanel";
import { ModelPicker } from "../components/ModelPicker";
import { Alert, Button, Modal, Spinner } from "../components/ui";
import { api } from "../lib/api";
import { streamChat } from "../lib/sse";
import type { FileInfo, LiveVoiceOptions, ModelListResponse, Project } from "../lib/types";
import { uploadFile } from "../lib/upload";
import { useLiveVoice } from "../lib/liveVoice";
import { LiveVoiceMode } from "../components/LiveVoiceMode";
import { newId, useChat } from "../stores/chat";
import { usePrefs } from "../stores/prefs";

const SUGGESTIONS = [
  { icon: Braces, label: "Explain a code snippet", prompt: "Explain what this code does and suggest one improvement:\n\n```\n\n```" },
  { icon: FileText, label: "Summarise a document", prompt: "Summarise the following text in five bullet points:\n\n" },
  { icon: Mail, label: "Draft a reply", prompt: "Draft a concise, friendly reply to this message:\n\n" },
];

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** List uploaded files under the message so the transcript keeps the links. */
function withAttachments(text: string, files: FileInfo[]): string {
  if (files.length === 0) return text;
  const lines = files.map(
    (file) => `- [${file.filename}](${file.url}) (${formatFileSize(file.file_size)})`,
  );
  const block = `Attached file${files.length > 1 ? "s" : ""}:\n${lines.join("\n")}`;
  return text ? `${text}\n\n${block}` : block;
}

export default function Chat() {
  const { projectId: routeProjectId } = useParams<{ projectId?: string }>();
  const projectId = routeProjectId ?? null;
  const navigate = useNavigate();
  const queryClient = useQueryClient();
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

  const voiceOptionsQuery = useQuery({
    queryKey: ["voice-options"],
    queryFn: () => api<LiveVoiceOptions>("/api/voice/options"),
    staleTime: 60_000,
  });
  const voiceOptions = voiceOptionsQuery.data;

  const projectsQuery = useQuery({
    queryKey: ["projects"],
    queryFn: () => api<{ projects: Project[] }>("/api/projects"),
    staleTime: 30_000,
  });
  const projects = projectsQuery.data?.projects ?? [];
  const project = projectId ? projects.find((item) => item.id === projectId) ?? null : null;

  const active = conversations.find((conversation) => conversation.id === activeId) ?? null;

  const [draft, setDraft] = useState("");
  const attachmentsRef = useRef<FileInfo[]>([]);
  const [attachments, setAttachments] = useState<FileInfo[]>([]);
  attachmentsRef.current = attachments;
  const [uploading, setUploading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [noticeTitle, setNoticeTitle] = useState("Before you send");
  const showNotice = (message: string, title = "Before you send") => {
    setNoticeTitle(title);
    setNotice(message);
  };
  const [streamingId, setStreamingId] = useState<string | null>(null);
  const [panelOpen, setPanelOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [liveOpen, setLiveOpen] = useState(false);
  const [voiceModel, setVoiceModel] = useState("");
  const activeVoiceModel = voiceModel || voiceOptions?.selected_model || "";

  const [deleting, setDeleting] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const hasMessages = Boolean(active && active.messages.length > 0);
  const selectedUnavailable = Boolean(
    active?.model && models.length > 0 && !models.some((model) => model.id === active.model),
  );

  // Load the conversations for the current scope (a project, or the ungrouped
  // list) every time the route changes.
  useEffect(() => {
    void bootstrapConversations(projectId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  // Ensure there is always a conversation to work in once the list has loaded.
  useEffect(() => {
    if (loadingConversations) return;
    if (conversations.length === 0) {
      void createConversation(models[0]?.id ?? "", models[0]?.provider ?? null, projectId);
    } else if (!activeId) {
      setActive(conversations[0].id);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadingConversations, conversations.length, activeId, projectId]);

  // Keep the chat on a valid text model. A fresh conversation gets the best
  // model, and an old voice model saved as the chat model is replaced too.
  useEffect(() => {
    if (!active || models.length === 0) return;
    const current = models.find(
      (model) =>
        model.id === active.model &&
        (!active.provider || model.provider === active.provider),
    );
    if (!current) {
      const best = models[0];
      void setModel(active.id, best.id, best.provider).catch(() => {});
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active?.id, active?.model, active?.provider, models]);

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

  const ensureModel = (): string | null => {
    if (!active) return null;
    if (modelsQuery.isPending) {
      showNotice("Models are still loading. Try again in a moment.");
      return null;
    }
    if (models.length === 0) {
      showNotice(
        "No models are available yet. Add a provider and run model discovery first.",
      );
      return null;
    }
    if (!active.model) {
      showNotice("Choose a model before sending a message.");
      return null;
    }
    if (
      !models.some(
        (model) =>
          model.id === active.model &&
          (!active.provider || model.provider === active.provider),
      )
    ) {
      showNotice("The selected model is no longer available. Pick another model.");
      return null;
    }
    return active.model;
  };

  /** Run one completion and resolve with the assistant text, if any. */
  const runCompletion = async (
    conversationId: string,
    model: string,
    provider: string | null,
    content: string,
    clientId: string | null = null,
    regenerateMessageId: string | null = null,
    editMessageId: string | null = null,
    options?: { onDelta?: (delta: string) => void; fileIds?: string[] },
  ): Promise<string> => {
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
          const message =
            error?.message ??
            error?.error ??
            "The provider returned an error while streaming.";
          if (assistantId)
            updateMessage(conversationId, assistantId, { error: message });
          const lowered = String(message).toLowerCase();
          if (
            error?.error === "token_insufficient" ||
            lowered.includes("token") ||
            lowered.includes("quota") ||
            lowered.includes("credit") ||
            lowered.includes("insufficient")
          ) {
            showNotice(
              "This model ran out of tokens, quota or credits. Choose another " +
                "model in the model selector above, or add a model / check your " +
                "model credits.",
              "Model problem",
            );
          }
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
          options?.onDelta?.(delta);
        };
      } else {
        // Non-streaming providers still feed the voice pipeline through the
        // final reply; surface it as a single delta so speech can start.
        options?.onDelta?.("");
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
          document_ids: options?.fileIds ?? undefined,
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

    const finalContent = assistantId
      ? (getMessage(conversationId, assistantId)?.content ?? "")
      : "";
    if (!streaming && finalContent) options?.onDelta?.(finalContent);
    return finalContent;
  };

  // Voice chat: the backend relays audio to Gemini Live, so the reply starts
  // while the model is still speaking.
  const live = useLiveVoice({
    conversationId: active?.id ?? null,
    system: systemPrompt,
    onNotice: showNotice,
    onTurn: () => {
      if (active) void loadConversation(active.id).catch(() => {});
    },
  });

  const startLive = () => {
    if (!active) return;
    setNotice(null);
    setLiveOpen(true);
    live.start({ model: activeVoiceModel || undefined });
  };

  const changeVoiceModel = (next: string) => {
    setVoiceModel(next);
    void api("/api/voice/options", { method: "PUT", body: { model: next } })
      .then(() => queryClient.invalidateQueries({ queryKey: ["voice-options"] }))
      .catch((error) =>
        showNotice(
          error instanceof Error ? error.message : "Could not save the voice model.",
          "Voice",
        ),
      );
    if (live.active) {
      live.stop();
      window.setTimeout(() => {
        live.start({ model: next });
      }, 300);
    }
  };

  // A new conversation cannot continue the old voice turn.
  useEffect(() => {
    live.stop();
    setLiveOpen(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId]);

  const attachFiles = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    const files = Array.from(fileList);
    if (fileInputRef.current) fileInputRef.current.value = "";
    setUploading(true);
    setNotice(null);
    try {
      const uploaded: FileInfo[] = [];
      for (const file of files) {
        const stored = await uploadFile(file, undefined, projectId);
        uploaded.push(stored);
        if (stored.has_text === false) {
          showNotice(
            stored.extraction_message ||
              `${stored.filename}: no readable text could be extracted.`,
            "File not readable",
          );
        }
      }
      setAttachments((current) => [...current, ...uploaded]);
    } catch (error) {
      showNotice(
        error instanceof Error ? error.message : "The file could not be uploaded.",
        "Upload failed",
      );
    } finally {
      setUploading(false);
    }
  };

  const removeAttachment = (fileId: string) => {
    setAttachments((current) => current.filter((file) => file.file_id !== fileId));
  };

  const send = async () => {
    if (!active || busy || uploading) return;
    if (!draft.trim() && attachments.length === 0) return;
    const text = withAttachments(draft.trim(), attachments);
    const model = ensureModel();
    if (!model) return;

    const fileIds = attachments.map((file) => file.file_id);
    const clientId = newId();
    setDraft("");
    setAttachments([]);
    setNotice(null);
    await runCompletion(active.id, model, active.provider ?? null, text, clientId, null, null, {
      fileIds,
    });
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

  const deleteProject = async () => {
    if (!projectId) return;
    setDeleting(true);
    try {
      await api(`/api/projects/${projectId}`, { method: "DELETE" });
      setDeleteOpen(false);
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
      navigate("/projects");
    } catch (error) {
      showNotice(
        error instanceof Error ? error.message : "The project could not be deleted.",
        "Delete failed",
      );
      setDeleteOpen(false);
    } finally {
      setDeleting(false);
    }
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
      <header className="flex shrink-0 flex-col gap-2 border-b border-line/60 px-3 py-2 sm:flex-row sm:flex-wrap sm:items-center sm:gap-3 sm:px-6 sm:py-3">
        <div className="flex min-w-0 items-center gap-2 sm:flex-1">
          <div className="min-w-0 flex-1">
            <h1 className="truncate text-sm font-semibold text-ink">
              {projectId ? project?.name ?? "Project" : active.title}
            </h1>
            <p className="truncate text-[11px] text-muted">
              {projectId ? `${active.title} · ` : ""}
              {active.messages.length} message{active.messages.length === 1 ? "" : "s"} · saved
              to your account
            </p>
          </div>
        </div>
        <div className="flex min-w-0 items-center gap-2 sm:contents">
        {projectId ? (
          <>
            <Button
              variant="outline"
              size="sm"
              icon={<FolderKanban className="h-3.5 w-3.5" />}
              onClick={() => setPanelOpen(true)}
            >
              Project
            </Button>
            <button
              type="button"
              onClick={() => setDeleteOpen(true)}
              title="Delete project"
              aria-label="Delete project"
              className="rounded-lg p-2 text-muted transition hover:bg-rose-500/10 hover:text-rose-400"
            >
              <Trash2 className="h-4 w-4" />
            </button>
          </>
        ) : null}
        <div className="min-w-0 flex-1 sm:flex-none">
          <ModelPicker
            value={active.model || null}
            onChange={(model) => {
              if (!model) return;
              setModel(active.id, model.id, model.provider);
              setNotice(null);
            }}
            align="right"
          />
        </div>
        <Button
          variant="outline"
          size="sm"
          icon={<Plus className="h-3.5 w-3.5" />}
          onClick={() =>
            createConversation(models[0]?.id ?? "", models[0]?.provider ?? null, projectId)
          }
          className="hidden sm:inline-flex"
        >
          New
        </Button>
        </div>
      </header>

      {projectId && panelOpen ? (
        <ProjectPanel projectId={projectId} onClose={() => setPanelOpen(false)} />
      ) : null}

      {liveOpen && live.active ? (
        <LiveVoiceMode
          live={live}
          voiceModels={voiceOptions?.models ?? []}
          voiceModel={activeVoiceModel}
          onVoiceModelChange={changeVoiceModel}
          voiceBusy={live.status === "connecting" || live.status === "reconnecting"}
          onClose={() => {
            live.stop();
            setLiveOpen(false);
            if (active) void loadConversation(active.id).catch(() => {});
          }}
        />
      ) : null}

      {projectId ? (
        <Modal
          open={deleteOpen}
          onClose={() => setDeleteOpen(false)}
          title="Delete project"
          description={`Delete “${project?.name ?? "this project"}”?`}
          footer={
            <>
              <Button variant="ghost" onClick={() => setDeleteOpen(false)}>
                Cancel
              </Button>
              <Button
                variant="danger"
                loading={deleting}
                onClick={() => void deleteProject()}
              >
                Delete project
              </Button>
            </>
          }
        >
          <p className="text-sm text-muted">
            The project and its instructions are removed. Its conversations, files and agents are
            kept and moved out of the project.
          </p>
        </Modal>
      ) : null}

      <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden px-3 py-4 sm:px-6 sm:py-6">
        <div className="mx-auto flex max-w-3xl flex-col gap-5 sm:gap-6">
          {projectId && !project && !projectsQuery.isPending ? (
            <Alert tone="warning" title="Project not found">
              This project no longer exists.{" "}
              <Link to="/projects" className="underline">
                Back to projects
              </Link>
            </Alert>
          ) : null}
          {notice ? (
            <Alert tone="warning" title={noticeTitle}>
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
                  {active.model && models.some((model) => model.id === active.model)
                    ? `Ready with ${active.model}. Talk out loud, or start from an idea below.`
                    : models.length > 0
                      ? "Choose a model from the picker above to begin."
                      : "Connect a provider and discover models to begin."}
                </p>
              </div>
              {project?.instructions ? (
                <div className="w-full rounded-xl border border-line/60 bg-surface/50 px-4 py-3 text-left">
                  <p className="text-[10px] font-semibold uppercase tracking-wider text-muted">
                    Project instructions
                  </p>
                  <p className="mt-1 line-clamp-3 whitespace-pre-wrap text-xs leading-relaxed text-muted">
                    {project.instructions}
                  </p>
                </div>
              ) : null}
              <div className="flex flex-col items-center gap-2">
                <Button
                  onClick={startLive}
                  disabled={models.length === 0}
                  icon={<Mic className="h-4 w-4" />}
                >
                  Talk to SARA
                </Button>
                <p className="text-[11px] text-muted">
                  Voice chat: SARA asks, you answer out loud, and replies are spoken back.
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

      <div className="safe-bottom shrink-0 border-t border-line/60 bg-bg/60 px-2.5 pt-2 backdrop-blur sm:px-6 sm:py-3">
        <div className="mx-auto max-w-3xl">
            <div className="rounded-2xl border border-line/70 bg-surface/80 p-2 shadow-panel focus-within:border-accent/50">
              {attachments.length > 0 || uploading ? (
                <div className="flex flex-wrap items-center gap-1.5 px-2 pt-1.5 pb-1">
                  {attachments.map((file) => (
                    <span
                      key={file.file_id}
                      className="flex max-w-[16rem] items-center gap-1.5 rounded-lg border border-line/60 bg-elevated/60 px-2 py-1 text-[11px] text-muted"
                      title={`${file.filename} · ${formatFileSize(file.file_size)}`}
                    >
                      <FileText className="h-3.5 w-3.5 shrink-0 text-accent" />
                      <span className="truncate">{file.filename}</span>
                      <span className="shrink-0 text-muted/60">
                        {formatFileSize(file.file_size)}
                      </span>
                      <button
                        type="button"
                        onClick={() => removeAttachment(file.file_id)}
                        aria-label={`Remove ${file.filename}`}
                        title="Remove"
                        className="shrink-0 rounded p-0.5 text-muted transition hover:bg-surface hover:text-ink"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </span>
                  ))}
                  {uploading ? (
                    <span className="flex items-center gap-1.5 px-1 py-1 text-[11px] text-muted">
                      <Spinner className="h-3 w-3" /> Uploading…
                    </span>
                  ) : null}
                </div>
              ) : null}
              <textarea
                ref={textareaRef}
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={onKeyDown}
                rows={1}
                placeholder={
                  models.length === 0
                    ? "Discover a model to start chatting…"
                    : "Message SARA…"
                }
                title="Enter to send, Shift+Enter for a new line"
                className="max-h-40 w-full resize-none bg-transparent px-3 py-2 text-base text-ink placeholder:text-muted/60 focus:outline-none sm:max-h-56 sm:text-[0.95rem]"
                disabled={busy || models.length === 0}
              />
              <div className="flex items-center justify-between gap-2 px-2 pb-1">
                <div className="hidden flex-wrap items-center gap-2 text-[10px] text-muted/80 sm:flex">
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

                <div className="ml-auto flex items-center gap-1">
                  <input
                    ref={fileInputRef}
                    type="file"
                    multiple
                    className="hidden"
                    onChange={(event) => void attachFiles(event.target.files)}
                  />
                  <button
                    type="button"
                    title="Attach files"
                    aria-label="Attach files"
                    onClick={() => fileInputRef.current?.click()}
                    disabled={busy || uploading || models.length === 0}
                    className="flex h-10 min-w-10 items-center justify-center gap-1.5 rounded-lg px-2.5 text-xs font-medium text-muted transition hover:bg-elevated hover:text-ink disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <Paperclip className="h-[18px] w-[18px]" />
                  </button>
                  <button
                    type="button"
                    title="Start voice chat"
                    aria-label="Start voice chat"
                    onClick={startLive}
                    disabled={busy || models.length === 0}
                    className="flex h-10 min-w-10 items-center justify-center gap-1.5 rounded-lg px-2.5 text-xs font-medium text-muted transition hover:bg-elevated hover:text-ink disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <Mic className="h-[18px] w-[18px]" />
                    <span className="hidden sm:inline">Voice</span>
                  </button>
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
                      disabled={(!draft.trim() && attachments.length === 0) || uploading || models.length === 0}
                      icon={<ArrowUp className="h-3.5 w-3.5" />}
                      className="!px-3"
                    >
                      Send
                    </Button>
                  )}
                </div>
              </div>
            </div>
          <p className="mt-2 text-center text-[10px] text-muted/60">
            {live.active
              ? "Voice is on — speak naturally, interrupt any time, and every turn is saved here."
              : "Conversations are saved to your account. Responses come from the provider you selected — verify important information."}
          </p>
        </div>
      </div>
    </div>
  );
}
