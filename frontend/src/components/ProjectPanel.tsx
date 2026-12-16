import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Download,
  FileText,
  Plus,
  Trash2,
  Upload,
  Wand2,
  X,
} from "lucide-react";
import { useRef, useState } from "react";

import { Alert, Button, Field, Input, Spinner, Textarea, cn } from "./ui";
import { api } from "../lib/api";
import { formatBytes, formatRelative } from "../lib/format";
import type { Agent, ApiEnvelope, FileInfo, Project } from "../lib/types";
import { uploadFile } from "../lib/upload";
import { useChat } from "../stores/chat";

type Tab = "instructions" | "files" | "agents" | "chats";

const TABS: { id: Tab; label: string }[] = [
  { id: "instructions", label: "Instructions" },
  { id: "files", label: "Files" },
  { id: "agents", label: "Agents" },
  { id: "chats", label: "Chats" },
];

/** Slide-over panel with everything that belongs to one project. */
export function ProjectPanel({
  projectId,
  onClose,
}: {
  projectId: string;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<Tab>("instructions");
  const [notice, setNotice] = useState<{ tone: "error" | "success"; text: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const [instructions, setInstructions] = useState<string | null>(null);
  const [agentName, setAgentName] = useState("");
  const [uploading, setUploading] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const projectQuery = useQuery({
    queryKey: ["project", projectId],
    queryFn: () => api<{ project: Project }>(`/api/projects/${projectId}`),
  });
  const project = projectQuery.data?.project;

  const filesQuery = useQuery({
    queryKey: ["project-files", projectId],
    queryFn: () => api<FileInfo[]>(`/api/projects/${projectId}/files`),
  });
  const agentsQuery = useQuery({
    queryKey: ["project-agents", projectId],
    queryFn: () =>
      api<ApiEnvelope<{ agents: Agent[] }>>(`/api/projects/${projectId}/agents`),
  });
  const chatsQuery = useQuery({
    queryKey: ["project-conversations", projectId],
    queryFn: () => api<{ conversations: any[] }>(`/api/projects/${projectId}/conversations`),
  });

  const files = filesQuery.data ?? [];
  const agents = agentsQuery.data?.data.agents ?? [];
  const chats = chatsQuery.data?.conversations ?? [];
  const draft = instructions ?? project?.instructions ?? "";

  const invalidateProject = () => {
    void queryClient.invalidateQueries({ queryKey: ["project", projectId] });
    void queryClient.invalidateQueries({ queryKey: ["projects"] });
  };

  const saveInstructions = async () => {
    setSaving(true);
    setNotice(null);
    try {
      await api(`/api/projects/${projectId}`, {
        method: "PATCH",
        body: { instructions: draft },
      });
      setInstructions(null);
      setNotice({ tone: "success", text: "Project instructions saved." });
      invalidateProject();
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "Could not save instructions.",
      });
    } finally {
      setSaving(false);
    }
  };

  const onUpload = async (fileList: FileList | null) => {
    if (!fileList?.length) return;
    setUploading(true);
    setNotice(null);
    try {
      for (const file of Array.from(fileList)) {
        await uploadFile(file, undefined, projectId);
      }
      void queryClient.invalidateQueries({ queryKey: ["project-files", projectId] });
      invalidateProject();
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "Upload failed.",
      });
    } finally {
      setUploading(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  };

  const removeFile = async (fileId: string) => {
    try {
      await api(`/api/files/${encodeURIComponent(fileId)}`, { method: "DELETE" });
      void queryClient.invalidateQueries({ queryKey: ["project-files", projectId] });
      invalidateProject();
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "Delete failed.",
      });
    }
  };

  const createAgent = async () => {
    const name = agentName.trim();
    if (!name) return;
    setNotice(null);
    try {
      const params = new URLSearchParams({
        agent_type: "file",
        name,
        project_id: projectId,
      });
      await api(`/api/agents/?${params.toString()}`, { method: "POST" });
      setAgentName("");
      void queryClient.invalidateQueries({ queryKey: ["project-agents", projectId] });
      invalidateProject();
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "Could not create the agent.",
      });
    }
  };

  const removeAgent = async (agentId: string) => {
    try {
      await api(`/api/agents/${encodeURIComponent(agentId)}`, { method: "DELETE" });
      void queryClient.invalidateQueries({ queryKey: ["project-agents", projectId] });
      invalidateProject();
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "Delete failed.",
      });
    }
  };

  const moveOut = async (conversationId: string) => {
    try {
      await api(`/api/conversations/${conversationId}`, {
        method: "PATCH",
        body: { project_id: "" },
      });
      void queryClient.invalidateQueries({ queryKey: ["project-conversations", projectId] });
      invalidateProject();
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "Could not move the conversation.",
      });
    }
  };

  return (
    <div className="fixed inset-0 z-40 flex justify-end">
      <div className="absolute inset-0 bg-black/50 backdrop-blur-sm" onClick={onClose} aria-hidden />
      <aside className="relative z-10 flex h-full w-full max-w-md flex-col border-l border-line/70 bg-surface shadow-panel">
        <header className="flex items-start justify-between gap-3 border-b border-line/60 px-5 py-4">
          <div className="min-w-0">
            <p className="text-[10px] uppercase tracking-[0.18em] text-muted">Project</p>
            <h2 className="truncate text-lg font-semibold text-ink">
              {project?.name ?? "Loading…"}
            </h2>
            {project ? (
              <p className="mt-0.5 text-[11px] text-muted">
                {project.conversation_count} chat{project.conversation_count === 1 ? "" : "s"} ·{" "}
                {project.file_count} file{project.file_count === 1 ? "" : "s"} ·{" "}
                {project.agent_count} agent{project.agent_count === 1 ? "" : "s"}
              </p>
            ) : null}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-muted transition hover:bg-elevated hover:text-ink"
            aria-label="Close project panel"
          >
            <X className="h-4 w-4" />
          </button>
        </header>

        <nav className="flex gap-1 border-b border-line/60 px-3 py-2">
          {TABS.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              className={cn(
                "rounded-lg px-2.5 py-1.5 text-xs font-medium transition",
                tab === item.id
                  ? "bg-elevated text-ink"
                  : "text-muted hover:bg-elevated/60 hover:text-ink",
              )}
            >
              {item.label}
            </button>
          ))}
        </nav>

        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          {notice ? (
            <div className="mb-4">
              <Alert tone={notice.tone}>{notice.text}</Alert>
            </div>
          ) : null}

          {tab === "instructions" ? (
            <div className="space-y-3">
              <Field
                label="Custom instructions"
                htmlFor="project-instructions"
                hint="Added to the system context of every conversation in this project."
              >
                <Textarea
                  id="project-instructions"
                  rows={12}
                  value={draft}
                  onChange={(event) => setInstructions(event.target.value)}
                  placeholder="You are helping with…"
                />
              </Field>
              <Button loading={saving} onClick={() => void saveInstructions()}>
                Save instructions
              </Button>
            </div>
          ) : null}

          {tab === "files" ? (
            <div className="space-y-3">
              <input
                ref={inputRef}
                type="file"
                multiple
                className="hidden"
                onChange={(event) => void onUpload(event.target.files)}
              />
              <Button
                variant="outline"
                onClick={() => inputRef.current?.click()}
                loading={uploading}
                icon={<Upload className="h-4 w-4" />}
              >
                Upload project files
              </Button>
              {filesQuery.isPending ? <Spinner /> : null}
              {files.length === 0 && filesQuery.isSuccess ? (
                <p className="text-xs text-muted">No files in this project yet.</p>
              ) : null}
              <div className="space-y-2">
                {files.map((file) => (
                  <div
                    key={file.file_id}
                    className="flex items-center gap-2 rounded-xl border border-line/60 bg-bg/40 px-3 py-2"
                  >
                    <FileText className="h-4 w-4 shrink-0 text-accent" />
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-xs text-ink" title={file.filename}>
                        {file.filename}
                      </p>
                      <p className="text-[10px] text-muted">{formatBytes(file.file_size)}</p>
                    </div>
                    <a
                      href={file.url}
                      download={file.filename}
                      className="rounded p-1.5 text-muted hover:bg-elevated hover:text-ink"
                      aria-label={`Download ${file.filename}`}
                    >
                      <Download className="h-3.5 w-3.5" />
                    </a>
                    <button
                      type="button"
                      onClick={() => void removeFile(file.file_id)}
                      className="rounded p-1.5 text-muted hover:bg-rose-500/10 hover:text-rose-400"
                      aria-label={`Delete ${file.filename}`}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          ) : null}

          {tab === "agents" ? (
            <div className="space-y-3">
              <Field label="New agent" htmlFor="project-agent-name">
                <Input
                  id="project-agent-name"
                  value={agentName}
                  onChange={(event) => setAgentName(event.target.value)}
                  placeholder="Research assistant"
                />
              </Field>
              <Button
                variant="outline"
                disabled={!agentName.trim()}
                onClick={() => void createAgent()}
                icon={<Plus className="h-4 w-4" />}
              >
                Add agent to project
              </Button>
              {agents.length === 0 && agentsQuery.isSuccess ? (
                <p className="text-xs text-muted">
                  No agents in this project yet. Agents created here only see this project.
                </p>
              ) : null}
              <div className="space-y-2">
                {agents.map((agent) => (
                  <div
                    key={agent.agent_id}
                    className="flex items-start gap-2 rounded-xl border border-line/60 bg-bg/40 px-3 py-2"
                  >
                    <Wand2 className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-xs font-medium text-ink">{agent.name}</p>
                      <p className="text-[10px] text-muted">
                        {agent.description || "No description"} · active{" "}
                        {formatRelative(agent.last_active)}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => void removeAgent(agent.agent_id)}
                      className="rounded p-1.5 text-muted hover:bg-rose-500/10 hover:text-rose-400"
                      aria-label={`Delete ${agent.name}`}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          ) : null}

          {tab === "chats" ? (
            <div className="space-y-2">
              <p className="text-xs text-muted">
                Conversations in this project keep their own history, separate from every other
                project.
              </p>
              {chats.map((chat) => (
                <div
                  key={chat.id}
                  className="flex items-center gap-2 rounded-xl border border-line/60 bg-bg/40 px-3 py-2"
                >
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-xs text-ink">{chat.title}</p>
                    <p className="text-[10px] text-muted">
                      {chat.message_count} message{chat.message_count === 1 ? "" : "s"}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      useChat.getState().setActive(chat.id);
                      onClose();
                    }}
                    className="rounded px-2 py-1 text-[11px] text-muted hover:bg-elevated hover:text-ink"
                  >
                    Open
                  </button>
                  <button
                    type="button"
                    onClick={() => void moveOut(chat.id)}
                    className="rounded px-2 py-1 text-[11px] text-muted hover:bg-elevated hover:text-ink"
                  >
                    Move out
                  </button>
                </div>
              ))}
              {chats.length === 0 && chatsQuery.isSuccess ? (
                <p className="text-xs text-muted">No conversations yet.</p>
              ) : null}
            </div>
          ) : null}
        </div>
      </aside>
    </div>
  );
}
