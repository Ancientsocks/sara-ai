import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderKanban, MessageSquare, Pencil, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import {
  Alert,
  Button,
  EmptyState,
  Field,
  Input,
  Modal,
  SectionHeader,
  Textarea,
} from "../components/ui";
import { api } from "../lib/api";
import type { Project } from "../lib/types";

interface ProjectForm {
  name: string;
  description: string;
  instructions: string;
}

const EMPTY_FORM: ProjectForm = { name: "", description: "", instructions: "" };

export default function Projects() {
  const queryClient = useQueryClient();
  const projectsQuery = useQuery({
    queryKey: ["projects"],
    queryFn: () => api<{ projects: Project[] }>("/api/projects"),
  });
  const projects = projectsQuery.data?.projects ?? [];

  const [createOpen, setCreateOpen] = useState(false);
  const [createForm, setCreateForm] = useState<ProjectForm>(EMPTY_FORM);
  const [editing, setEditing] = useState<Project | null>(null);
  const [editForm, setEditForm] = useState<ProjectForm>(EMPTY_FORM);
  const [deleteTarget, setDeleteTarget] = useState<Project | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "error" | "success"; text: string } | null>(null);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["projects"] });
  };

  const createProject = async () => {
    setBusy("create");
    setNotice(null);
    try {
      await api("/api/projects", {
        method: "POST",
        body: {
          name: createForm.name.trim(),
          description: createForm.description,
          instructions: createForm.instructions,
        },
      });
      setCreateOpen(false);
      setCreateForm(EMPTY_FORM);
      setNotice({ tone: "success", text: "Project created." });
      invalidate();
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : "Create failed." });
    } finally {
      setBusy(null);
    }
  };

  const saveEdit = async () => {
    if (!editing) return;
    setBusy(`edit:${editing.id}`);
    setNotice(null);
    try {
      await api(`/api/projects/${editing.id}`, {
        method: "PATCH",
        body: {
          name: editForm.name.trim(),
          description: editForm.description,
          instructions: editForm.instructions,
        },
      });
      setEditing(null);
      setNotice({ tone: "success", text: "Project updated." });
      invalidate();
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : "Update failed." });
    } finally {
      setBusy(null);
    }
  };

  const removeProject = async () => {
    if (!deleteTarget) return;
    setBusy(`delete:${deleteTarget.id}`);
    setNotice(null);
    try {
      await api(`/api/projects/${deleteTarget.id}`, { method: "DELETE" });
      setDeleteTarget(null);
      setNotice({ tone: "success", text: "Project deleted. Its chats and files were kept." });
      invalidate();
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : "Delete failed." });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="h-full overflow-y-auto px-4 py-6 sm:px-6 lg:px-8">
      <div className="mx-auto max-w-5xl space-y-6">
        <SectionHeader
          title="Projects"
          description="Isolated workspaces, each with its own conversations, files, instructions and agents."
          actions={
            <Button
              onClick={() => {
                setCreateForm(EMPTY_FORM);
                setCreateOpen(true);
              }}
              icon={<Plus className="h-4 w-4" />}
            >
              New project
            </Button>
          }
        />

        {notice ? <Alert tone={notice.tone}>{notice.text}</Alert> : null}

        {projectsQuery.isError ? (
          <Alert tone="error" title="Could not load projects">
            {projectsQuery.error instanceof Error ? projectsQuery.error.message : "Request failed."}
          </Alert>
        ) : null}

        {projectsQuery.isPending ? (
          <div className="grid gap-3 sm:grid-cols-2">
            {[0, 1, 2].map((index) => (
              <div
                key={index}
                className="h-36 animate-pulse rounded-2xl border border-line/60 bg-surface/40"
              />
            ))}
          </div>
        ) : projects.length === 0 ? (
          <EmptyState
            icon={<FolderKanban className="h-5 w-5" />}
            title="No projects yet"
            description="Group related chats, files and instructions into a project. Everything inside a project stays isolated from your other chats."
            action={
              <Button
                onClick={() => {
                  setCreateForm(EMPTY_FORM);
                  setCreateOpen(true);
                }}
                icon={<Plus className="h-4 w-4" />}
              >
                Create a project
              </Button>
            }
          />
        ) : (
          <div className="grid gap-3 sm:grid-cols-2">
            {projects.map((project) => (
              <div key={project.id} className="card flex flex-col gap-3 p-4">
                <div className="flex items-start gap-2.5">
                  <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-elevated text-accent">
                    <FolderKanban className="h-4 w-4" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <Link
                      to={`/projects/${project.id}`}
                      className="truncate text-sm font-semibold text-ink hover:underline"
                    >
                      {project.name}
                    </Link>
                    <p className="line-clamp-2 text-xs text-muted">
                      {project.description || "No description"}
                    </p>
                  </div>
                </div>

                <div className="flex flex-wrap gap-1.5">
                  <span className="chip">
                    {project.conversation_count} chat{project.conversation_count === 1 ? "" : "s"}
                  </span>
                  <span className="chip">
                    {project.file_count} file{project.file_count === 1 ? "" : "s"}
                  </span>
                  <span className="chip">
                    {project.agent_count} agent{project.agent_count === 1 ? "" : "s"}
                  </span>
                </div>

                <div className="mt-auto flex flex-wrap gap-1.5 pt-1">
                  <Link
                    to={`/projects/${project.id}`}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-accent to-accent2 px-3 py-1.5 text-xs font-medium text-white shadow-lg shadow-accent/20 transition hover:brightness-110"
                  >
                    <MessageSquare className="h-3.5 w-3.5" />
                    Open workspace
                  </Link>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => {
                      setEditing(project);
                      setEditForm({
                        name: project.name,
                        description: project.description,
                        instructions: project.instructions,
                      });
                    }}
                    icon={<Pencil className="h-3.5 w-3.5" />}
                  >
                    Rename
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="!text-rose-400 hover:!bg-rose-500/10"
                    onClick={() => setDeleteTarget(project)}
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
        title="New project"
        description="Projects keep their own chats, files, instructions and agents."
        footer={
          <>
            <Button variant="ghost" onClick={() => setCreateOpen(false)}>
              Cancel
            </Button>
            <Button
              loading={busy === "create"}
              disabled={!createForm.name.trim()}
              onClick={() => void createProject()}
            >
              Create project
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <Field label="Project name" htmlFor="project-name">
            <Input
              id="project-name"
              value={createForm.name}
              onChange={(event) =>
                setCreateForm((current) => ({ ...current, name: event.target.value }))
              }
              placeholder="Q4 research"
            />
          </Field>
          <Field label="Description" htmlFor="project-description">
            <Textarea
              id="project-description"
              rows={2}
              value={createForm.description}
              onChange={(event) =>
                setCreateForm((current) => ({ ...current, description: event.target.value }))
              }
              placeholder="What this project is for"
            />
          </Field>
          <Field
            label="Custom instructions"
            htmlFor="project-instructions"
            hint="Added to every conversation in this project."
          >
            <Textarea
              id="project-instructions"
              rows={4}
              value={createForm.instructions}
              onChange={(event) =>
                setCreateForm((current) => ({ ...current, instructions: event.target.value }))
              }
              placeholder="You are helping with…"
            />
          </Field>
        </div>
      </Modal>

      <Modal
        open={editing !== null}
        onClose={() => setEditing(null)}
        title={`Rename ${editing?.name ?? "project"}`}
        footer={
          <>
            <Button variant="ghost" onClick={() => setEditing(null)}>
              Cancel
            </Button>
            <Button
              loading={busy === `edit:${editing?.id}`}
              disabled={!editForm.name.trim()}
              onClick={() => void saveEdit()}
            >
              Save changes
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <Field label="Project name" htmlFor="edit-project-name">
            <Input
              id="edit-project-name"
              value={editForm.name}
              onChange={(event) =>
                setEditForm((current) => ({ ...current, name: event.target.value }))
              }
            />
          </Field>
          <Field label="Description" htmlFor="edit-project-description">
            <Textarea
              id="edit-project-description"
              rows={2}
              value={editForm.description}
              onChange={(event) =>
                setEditForm((current) => ({ ...current, description: event.target.value }))
              }
            />
          </Field>
          <Field label="Custom instructions" htmlFor="edit-project-instructions">
            <Textarea
              id="edit-project-instructions"
              rows={4}
              value={editForm.instructions}
              onChange={(event) =>
                setEditForm((current) => ({ ...current, instructions: event.target.value }))
              }
            />
          </Field>
        </div>
      </Modal>

      <Modal
        open={deleteTarget !== null}
        onClose={() => setDeleteTarget(null)}
        title="Delete project"
        description={`Delete “${deleteTarget?.name ?? ""}”?`}
        footer={
          <>
            <Button variant="ghost" onClick={() => setDeleteTarget(null)}>
              Cancel
            </Button>
            <Button
              variant="danger"
              loading={busy === `delete:${deleteTarget?.id}`}
              onClick={() => void removeProject()}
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
    </div>
  );
}
