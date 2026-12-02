import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bot,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Trash2,
  Wand2,
} from "lucide-react";
import { useState } from "react";

import {
  Alert,
  Badge,
  Button,
  EmptyState,
  Field,
  Input,
  Modal,
  SectionHeader,
  Select,
  Textarea,
} from "../components/ui";
import { api } from "../lib/api";
import { formatRelative } from "../lib/format";
import type { Agent, ApiEnvelope } from "../lib/types";

interface CreateForm {
  agent_type: string;
  name: string;
  description: string;
}

interface EditForm {
  name: string;
  description: string;
  system_prompt: string;
}

export default function Agents() {
  const queryClient = useQueryClient();
  const agentsQuery = useQuery({
    queryKey: ["agents"],
    queryFn: () => api<ApiEnvelope<{ agents: Agent[] }>>("/api/agents/"),
  });
  const typesQuery = useQuery({
    queryKey: ["agent-types"],
    queryFn: () => api<ApiEnvelope<{ types: string[] }>>("/api/agents/types"),
    staleTime: Infinity,
  });

  const agents = agentsQuery.data?.data.agents ?? [];
  const types = typesQuery.data?.data.types ?? [];

  const [createOpen, setCreateOpen] = useState(false);
  const [createForm, setCreateForm] = useState<CreateForm>({
    agent_type: "file",
    name: "",
    description: "",
  });
  const [editing, setEditing] = useState<Agent | null>(null);
  const [editForm, setEditForm] = useState<EditForm>({
    name: "",
    description: "",
    system_prompt: "",
  });
  const [executing, setExecuting] = useState<Agent | null>(null);
  const [task, setTask] = useState("");
  const [contextText, setContextText] = useState('{\n  "task_type": "get_file_info",\n  "filename": ""\n}');
  const [execution, setExecution] = useState<{
    ok: boolean;
    message: string;
    output: string;
  } | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "error" | "success"; text: string } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<Agent | null>(null);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["agents"] });
    void queryClient.invalidateQueries({ queryKey: ["admin-stats"] });
  };

  const createAgent = async () => {
    setBusyKey("create");
    setNotice(null);
    try {
      const params = new URLSearchParams({
        agent_type: createForm.agent_type,
        name: createForm.name.trim(),
        description: createForm.description.trim(),
      });
      await api(`/api/agents/?${params.toString()}`, { method: "POST" });
      setCreateOpen(false);
      setCreateForm({ agent_type: types[0] ?? "file", name: "", description: "" });
      setNotice({ tone: "success", text: "Agent created." });
      invalidate();
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : "Create failed." });
    } finally {
      setBusyKey(null);
    }
  };

  const saveEdit = async () => {
    if (!editing) return;
    setBusyKey(`edit:${editing.agent_id}`);
    setNotice(null);
    try {
      await api(`/api/agents/${encodeURIComponent(editing.agent_id)}`, {
        method: "PATCH",
        body: {
          name: editForm.name.trim() || undefined,
          description: editForm.description,
          system_prompt: editForm.system_prompt,
        },
      });
      setEditing(null);
      setNotice({ tone: "success", text: "Agent updated." });
      invalidate();
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : "Update failed." });
    } finally {
      setBusyKey(null);
    }
  };

  const runAgent = async () => {
    if (!executing) return;
    let context: unknown = undefined;
    if (contextText.trim()) {
      try {
        context = JSON.parse(contextText);
      } catch {
        setNotice({ tone: "error", text: "Context must be valid JSON." });
        return;
      }
    }

    setBusyKey(`run:${executing.agent_id}`);
    setNotice(null);
    setExecution(null);
    try {
      const params = new URLSearchParams({ task: task.trim() });
      const envelope = await api<ApiEnvelope<{ result: Record<string, unknown>; agent: string }>>(
        `/api/agents/${encodeURIComponent(executing.agent_id)}/execute?${params.toString()}`,
        { method: "POST", body: context ?? null },
      );
      setExecution({
        ok: envelope.success,
        message: envelope.message,
        output: JSON.stringify(envelope.data.result, null, 2),
      });
      invalidate();
    } catch (error) {
      setExecution({
        ok: false,
        message: error instanceof Error ? error.message : "Execution failed.",
        output: "",
      });
    } finally {
      setBusyKey(null);
    }
  };

  const removeAgent = async () => {
    if (!deleteTarget) return;
    setBusyKey(`delete:${deleteTarget.agent_id}`);
    try {
      await api(`/api/agents/${encodeURIComponent(deleteTarget.agent_id)}`, { method: "DELETE" });
      setNotice({ tone: "success", text: `Deleted ${deleteTarget.name}.` });
      setDeleteTarget(null);
      invalidate();
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : "Delete failed." });
    } finally {
      setBusyKey(null);
    }
  };

  return (
    <div className="h-full overflow-y-auto px-4 py-6 sm:px-6 lg:px-8">
      <div className="mx-auto max-w-5xl space-y-6">
        <SectionHeader
          title="Agents"
          description="Run backend agent roles against a task. Agents are stored per account in PostgreSQL."
          actions={
            <>
              <Button
                variant="outline"
                onClick={() => void agentsQuery.refetch()}
                icon={<RefreshCw className={"h-4 w-4 " + (agentsQuery.isFetching ? "animate-spin" : "")} />}
              >
                Refresh
              </Button>
              <Button
                onClick={() => {
                  setCreateForm({ agent_type: types[0] ?? "file", name: "", description: "" });
                  setCreateOpen(true);
                }}
                icon={<Plus className="h-4 w-4" />}
              >
                New agent
              </Button>
            </>
          }
        />

        {notice ? <Alert tone={notice.tone}>{notice.text}</Alert> : null}

        <Alert tone="info" title="How agents work here">
          Agents are stored per account in PostgreSQL and exposed through{" "}
          <code className="font-mono text-[11px]">/api/agents</code>. The <strong>file</strong>{" "}
          role is the only role included in this build; it can inspect uploaded files and build
          base64 or multimodal payloads.
        </Alert>

        {agentsQuery.isError ? (
          <Alert tone="error" title="Could not load agents">
            {agentsQuery.error instanceof Error ? agentsQuery.error.message : "Request failed."}
          </Alert>
        ) : null}

        {agentsQuery.isPending ? (
          <div className="grid gap-3 sm:grid-cols-2">
            {[0, 1].map((index) => (
              <div key={index} className="h-40 animate-pulse rounded-2xl border border-line/60 bg-surface/40" />
            ))}
          </div>
        ) : agents.length === 0 ? (
          <EmptyState
            icon={<Bot className="h-5 w-5" />}
            title="No agents yet"
            description="Create an agent to run backend tasks such as inspecting uploaded files or preparing multimodal payloads."
            action={
              <Button onClick={() => setCreateOpen(true)} icon={<Plus className="h-4 w-4" />}>
                Create an agent
              </Button>
            }
          />
        ) : (
          <div className="grid gap-3 sm:grid-cols-2">
            {agents.map((agent) => (
              <div key={agent.agent_id} className="card flex flex-col gap-3 p-4">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex min-w-0 items-center gap-2.5">
                    <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-elevated text-accent">
                      <Wand2 className="h-4 w-4" />
                    </div>
                    <div className="min-w-0">
                      <p className="truncate text-sm font-semibold text-ink">{agent.name}</p>
                      <p className="font-mono text-[10px] text-muted">#{agent.agent_id}</p>
                    </div>
                  </div>
                  <Badge tone="slate">active {formatRelative(agent.last_active)}</Badge>
                </div>

                <p className="line-clamp-2 text-xs leading-relaxed text-muted">
                  {agent.description || "No description"}
                </p>

                <div className="flex flex-wrap gap-1.5">
                  {agent.capabilities.length === 0 ? (
                    <span className="chip">no capabilities</span>
                  ) : (
                    agent.capabilities.map((capability) => (
                      <span key={capability} className="chip">
                        {capability}
                      </span>
                    ))
                  )}
                </div>

                <div className="mt-auto flex flex-wrap gap-1.5 pt-1">
                  <Button
                    size="sm"
                    onClick={() => {
                      setExecuting(agent);
                      setTask("");
                      setExecution(null);
                    }}
                    icon={<Play className="h-3.5 w-3.5" />}
                  >
                    Execute
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => {
                      setEditing(agent);
                      setEditForm({
                        name: agent.name,
                        description: agent.description,
                        system_prompt: agent.system_prompt,
                      });
                    }}
                    icon={<Pencil className="h-3.5 w-3.5" />}
                  >
                    Edit
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="!text-rose-400 hover:!bg-rose-500/10"
                    onClick={() => setDeleteTarget(agent)}
                    icon={<Trash2 className="h-3.5 w-3.5" />}
                  >
                    Delete
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <Modal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="Create agent"
        description="Agents are backed by the server-side registry."
        footer={
          <>
            <Button variant="ghost" onClick={() => setCreateOpen(false)}>Cancel</Button>
            <Button
              loading={busyKey === "create"}
              disabled={!createForm.name.trim()}
              onClick={() => void createAgent()}
            >
              Create agent
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <Field label="Agent type" htmlFor="agent-type">
            <Select
              id="agent-type"
              value={createForm.agent_type}
              onChange={(event) => setCreateForm((current) => ({ ...current, agent_type: event.target.value }))}
            >
              {(types.length ? types : ["file"]).map((type) => (
                <option key={type} value={type}>
                  {type}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Name" htmlFor="agent-name">
            <Input
              id="agent-name"
              value={createForm.name}
              onChange={(event) => setCreateForm((current) => ({ ...current, name: event.target.value }))}
              placeholder="Research assistant"
            />
          </Field>
          <Field label="Description" htmlFor="agent-description">
            <Textarea
              id="agent-description"
              rows={3}
              value={createForm.description}
              onChange={(event) => setCreateForm((current) => ({ ...current, description: event.target.value }))}
              placeholder="What this agent is responsible for"
            />
          </Field>
        </div>
      </Modal>

      <Modal
        open={editing !== null}
        onClose={() => setEditing(null)}
        title={`Edit ${editing?.name ?? "agent"}`}
        footer={
          <>
            <Button variant="ghost" onClick={() => setEditing(null)}>Cancel</Button>
            <Button
              loading={busyKey === `edit:${editing?.agent_id}`}
              onClick={() => void saveEdit()}
            >
              Save changes
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <Field label="Name" htmlFor="edit-agent-name">
            <Input
              id="edit-agent-name"
              value={editForm.name}
              onChange={(event) => setEditForm((current) => ({ ...current, name: event.target.value }))}
            />
          </Field>
          <Field label="Description" htmlFor="edit-agent-description">
            <Textarea
              id="edit-agent-description"
              rows={3}
              value={editForm.description}
              onChange={(event) => setEditForm((current) => ({ ...current, description: event.target.value }))}
            />
          </Field>
          <Field label="System prompt" htmlFor="edit-agent-prompt" hint="Stored on the agent instance.">
            <Textarea
              id="edit-agent-prompt"
              rows={4}
              value={editForm.system_prompt}
              onChange={(event) => setEditForm((current) => ({ ...current, system_prompt: event.target.value }))}
            />
          </Field>
        </div>
      </Modal>

      <Modal
        open={executing !== null}
        onClose={() => {
          setExecuting(null);
          setExecution(null);
        }}
        title={`Execute ${executing?.name ?? "agent"}`}
        description="The task is sent to the agent's execute method with the JSON context."
        wide
        footer={
          <>
            <Button
              variant="ghost"
              onClick={() => {
                setExecuting(null);
                setExecution(null);
              }}
            >
              Close
            </Button>
            <Button
              loading={busyKey === `run:${executing?.agent_id}`}
              disabled={!task.trim()}
              onClick={() => void runAgent()}
              icon={<Play className="h-4 w-4" />}
            >
              Run agent
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <Field label="Task" htmlFor="agent-task">
            <Input
              id="agent-task"
              value={task}
              onChange={(event) => setTask(event.target.value)}
              placeholder="Inspect the uploaded report"
            />
          </Field>
          <Field
            label="Context (JSON)"
            htmlFor="agent-context"
            hint="For the file agent, task_type selects the operation: get_file_info, upload, encode_base64, decode_base64, multimodal."
          >
            <Textarea
              id="agent-context"
              rows={6}
              value={contextText}
              onChange={(event) => setContextText(event.target.value)}
              className="font-mono text-xs"
              spellCheck={false}
            />
          </Field>

          {execution ? (
            <div className="space-y-2">
              <Alert tone={execution.ok ? "success" : "error"} title={execution.message || (execution.ok ? "Completed" : "Failed")}>
                {execution.ok ? "The agent returned a structured result." : "The agent reported an error."}
              </Alert>
              {execution.output ? (
                <pre className="max-h-72 overflow-auto rounded-xl border border-line/60 bg-[#0a0e17] p-3 font-mono text-[11px] leading-5 text-slate-200">
                  {execution.output}
                </pre>
              ) : null}
            </div>
          ) : null}
        </div>
      </Modal>

      <Modal
        open={deleteTarget !== null}
        onClose={() => setDeleteTarget(null)}
        title="Delete agent"
        description={`Remove “${deleteTarget?.name ?? ""}” from the registry?`}
        footer={
          <>
            <Button variant="ghost" onClick={() => setDeleteTarget(null)}>Cancel</Button>
            <Button
              variant="danger"
              loading={busyKey === `delete:${deleteTarget?.agent_id}`}
              onClick={() => void removeAgent()}
            >
              Delete agent
            </Button>
          </>
        }
      >
        <p className="text-sm text-muted">This cannot be undone for the current server process.</p>
      </Modal>
    </div>
  );
}
