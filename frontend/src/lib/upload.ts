import { ApiError, getToken } from "./api";
import type { FileInfo } from "./types";

/** Upload a file with progress reporting (fetch has no upload progress). */
export function uploadFile(
  file: File,
  onProgress?: (percent: number) => void,
  projectId?: string | null,
): Promise<FileInfo> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/files/upload");
    xhr.responseType = "text";

    const token = getToken();
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) {
        onProgress(Math.round((event.loaded / event.total) * 100));
      }
    };

    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as FileInfo);
        } catch {
          reject(new ApiError(xhr.status, "The server returned an unreadable response."));
        }
        return;
      }
      let detail: unknown;
      try {
        detail = JSON.parse(xhr.responseText)?.detail;
      } catch {
        /* ignore */
      }
      const message =
        typeof detail === "string"
          ? detail
          : (detail as { message?: string })?.message ?? `Upload failed (${xhr.status})`;
      reject(new ApiError(xhr.status, message, detail));
    };

    xhr.onerror = () => reject(new ApiError(0, "Network error while uploading."));
    xhr.onabort = () => reject(new ApiError(0, "Upload cancelled."));

    const form = new FormData();
    form.append("file", file);
    if (projectId) form.append("project_id", projectId);
    xhr.send(form);
  });
}
