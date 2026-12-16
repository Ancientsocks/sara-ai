import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CloudUpload,
  Download,
  File as FileIcon,
  FileImage,
  FileText,
  FolderOpen,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { useRef, useState, type DragEvent } from "react";

import {
  Alert,
  Button,
  EmptyState,
  Modal,
  SectionHeader,
  Spinner,
  cn,
} from "../components/ui";
import { api, downloadFile } from "../lib/api";
import { formatBytes, formatDate } from "../lib/format";
import type { FileInfo } from "../lib/types";
import { uploadFile } from "../lib/upload";

interface UploadTask {
  id: string;
  name: string;
  size: number;
  progress: number;
  status: "uploading" | "done" | "error";
  error?: string;
}

function iconFor(contentType: string) {
  if (contentType.startsWith("image/")) return FileImage;
  if (contentType.startsWith("text/") || contentType.includes("json") || contentType.includes("pdf")) {
    return FileText;
  }
  return FileIcon;
}

export default function Files() {
  const queryClient = useQueryClient();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [uploads, setUploads] = useState<UploadTask[]>([]);
  const [dragging, setDragging] = useState(false);
  const [notice, setNotice] = useState<{ tone: "error" | "success"; text: string } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<FileInfo | null>(null);
  const [deleting, setDeleting] = useState(false);

  const filesQuery = useQuery({
    queryKey: ["files"],
    queryFn: () => api<FileInfo[]>("/api/files"),
  });
  const files = filesQuery.data ?? [];

  const startUpload = async (fileList: FileList | File[]) => {
    const items = Array.from(fileList);
    if (items.length === 0) return;
    setNotice(null);

    for (const file of items) {
      const id = `${file.name}-${file.size}-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      setUploads((current) => [
        { id, name: file.name, size: file.size, progress: 0, status: "uploading" },
        ...current,
      ]);

      try {
        await uploadFile(file, (percent) => {
          setUploads((current) =>
            current.map((task) => (task.id === id ? { ...task, progress: percent } : task)),
          );
        });
        setUploads((current) =>
          current.map((task) => (task.id === id ? { ...task, status: "done", progress: 100 } : task)),
        );
        void queryClient.invalidateQueries({ queryKey: ["files"] });
      } catch (error) {
        const message = error instanceof Error ? error.message : "Upload failed.";
        setUploads((current) =>
          current.map((task) => (task.id === id ? { ...task, status: "error", error: message } : task)),
        );
        setNotice({ tone: "error", text: `${file.name}: ${message}` });
      }
    }
  };

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    if (event.dataTransfer.files?.length) void startUpload(event.dataTransfer.files);
  };

  const remove = async () => {
    if (!deleteTarget) return;
    setDeleting(true);
    try {
      await api(`/api/files/${encodeURIComponent(deleteTarget.file_id)}`, { method: "DELETE" });
      setNotice({ tone: "success", text: `Deleted ${deleteTarget.filename}.` });
      setDeleteTarget(null);
      void queryClient.invalidateQueries({ queryKey: ["files"] });
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : "Delete failed." });
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="h-full overflow-y-auto px-4 py-6 sm:px-6 lg:px-8">
      <div className="mx-auto max-w-4xl space-y-6">
        <SectionHeader
          title="Files"
          description="Upload files to the server. Stored files can be downloaded again from this page."
          actions={
            <Button
              variant="outline"
              onClick={() => void filesQuery.refetch()}
              icon={<RefreshCw className={cn("h-4 w-4", filesQuery.isFetching && "animate-spin")} />}
            >
              Refresh
            </Button>
          }
        />

        {notice ? <Alert tone={notice.tone}>{notice.text}</Alert> : null}

        <div
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          className={cn(
            "flex flex-col items-center justify-center gap-3 rounded-2xl border-2 border-dashed px-6 py-10 text-center transition",
            dragging
              ? "border-accent/70 bg-accent/5"
              : "border-line/70 bg-surface/40 hover:border-accent/40",
          )}
        >
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-elevated text-accent">
            <CloudUpload className="h-5 w-5" />
          </div>
          <div>
            <p className="text-sm font-medium text-ink">Drop files here</p>
            <p className="mt-0.5 text-xs text-muted">
              or choose files from your computer · any file type
            </p>
          </div>
          <input
            ref={inputRef}
            type="file"
            multiple
            className="hidden"
            onChange={(event) => {
              if (event.target.files) void startUpload(event.target.files);
              event.target.value = "";
            }}
          />
          <Button variant="outline" onClick={() => inputRef.current?.click()}>
            Browse files
          </Button>
        </div>

        {uploads.length > 0 ? (
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-muted">
                Upload activity
              </h2>
              <button
                type="button"
                className="text-xs text-muted underline underline-offset-2 hover:text-ink"
                onClick={() => setUploads((current) => current.filter((task) => task.status === "uploading"))}
              >
                Clear finished
              </button>
            </div>
            {uploads.map((task) => (
              <div key={task.id} className="card flex items-center gap-3 px-4 py-3">
                <FileIcon className="h-4 w-4 shrink-0 text-muted" />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between gap-2">
                    <p className="truncate text-sm text-ink">{task.name}</p>
                    <span className="shrink-0 text-[11px] text-muted">
                      {task.status === "uploading"
                        ? `${task.progress}%`
                        : task.status === "done"
                          ? formatBytes(task.size)
                          : "failed"}
                    </span>
                  </div>
                  <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-elevated">
                    <div
                      className={cn(
                        "h-full rounded-full transition-all",
                        task.status === "error"
                          ? "bg-rose-500"
                          : task.status === "done"
                            ? "bg-emerald-500"
                            : "bg-accent",
                      )}
                      style={{ width: `${task.status === "error" ? 100 : task.progress}%` }}
                    />
                  </div>
                  {task.error ? <p className="mt-1 text-[11px] text-rose-400">{task.error}</p> : null}
                </div>
                {task.status === "uploading" ? <Spinner /> : null}
              </div>
            ))}
          </div>
        ) : null}

        <div>
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted">
            Stored files {filesQuery.isSuccess ? `(${files.length})` : ""}
          </h2>

          {filesQuery.isError ? (
            <Alert tone="error" title="Could not load files">
              {filesQuery.error instanceof Error ? filesQuery.error.message : "Request failed."}
            </Alert>
          ) : filesQuery.isPending ? (
            <div className="space-y-2">
              {[0, 1, 2].map((index) => (
                <div key={index} className="h-14 animate-pulse rounded-xl border border-line/60 bg-surface/40" />
              ))}
            </div>
          ) : files.length === 0 ? (
            <EmptyState
              icon={<FolderOpen className="h-5 w-5" />}
              title="No files uploaded yet"
              description="Uploaded files are stored in the backend's uploads directory and served read-only."
            />
          ) : (
            <div className="card divide-y divide-line/50 overflow-hidden">
              {files.map((file) => {
                const Icon = iconFor(file.content_type);
                return (
                  <div key={file.file_id} className="flex items-center gap-3 px-4 py-3">
                    <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-elevated text-muted">
                      <Icon className="h-4 w-4" />
                    </div>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm text-ink" title={file.filename}>
                        {file.filename}
                      </p>
                      <p className="text-[11px] text-muted">
                        {file.content_type} · {formatBytes(file.file_size)} · {formatDate(file.uploaded_at)}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        void downloadFile(file.url, file.filename).catch((error) =>
                          setNotice({
                            tone: "error",
                            text: error instanceof Error ? error.message : "Download failed.",
                          }),
                        );
                      }}
                      className="rounded-lg p-2 text-muted transition hover:bg-elevated hover:text-ink"
                      title="Download file"
                      aria-label={`Download ${file.filename}`}
                    >
                      <Download className="h-4 w-4" />
                    </button>
                    <button
                      type="button"
                      onClick={() => setDeleteTarget(file)}
                      className="rounded-lg p-2 text-muted transition hover:bg-rose-500/10 hover:text-rose-400"
                      title="Delete file"
                      aria-label={`Delete ${file.filename}`}
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <p className="text-xs text-muted/70">
          Uploads are private to your account. Each download checks your sign-in and file
ownership on the server, together with a short-lived signed link.
        </p>
      </div>

      <Modal
        open={deleteTarget !== null}
        onClose={() => setDeleteTarget(null)}
        title="Delete file"
        description={`Permanently remove “${deleteTarget?.filename ?? ""}” from the server?`}
        footer={
          <>
            <Button variant="ghost" onClick={() => setDeleteTarget(null)}>Cancel</Button>
            <Button variant="danger" loading={deleting} onClick={() => void remove()}>
              Delete file
            </Button>
          </>
        }
      >
        <p className="text-sm text-muted">This cannot be undone.</p>
      </Modal>
    </div>
  );
}
