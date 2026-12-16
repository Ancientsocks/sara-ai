/**
 * Centralised API client.
 *
 * - Sends the bearer access token on every request.
 * - Persists the access token in localStorage so a reload keeps the session.
 * - Uses the backend's httpOnly refresh cookie (same-origin via the dev proxy)
 *   to renew an expired access token exactly once per 401.
 * - Normalises FastAPI/Pydantic error shapes into `ApiError`.
 */

const TOKEN_KEY = "sara.access_token";

let accessToken: string | null =
  typeof window !== "undefined" ? window.localStorage.getItem(TOKEN_KEY) : null;

export function getToken(): string | null {
  return accessToken;
}

export function setToken(next: string | null): void {
  accessToken = next;
  if (typeof window === "undefined") return;
  if (next) window.localStorage.setItem(TOKEN_KEY, next);
  else window.localStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  status: number;
  detail: unknown;
  code?: string;

  constructor(status: number, message: string, detail?: unknown, code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

function describe(detail: unknown, fallback: string): string {
  if (detail == null) return fallback;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) =>
        typeof item === "string"
          ? item
          : typeof item === "object" && item && "msg" in item
            ? String((item as { msg: unknown }).msg)
            : JSON.stringify(item),
      )
      .join("; ");
  }
  if (typeof detail === "object") {
    const record = detail as Record<string, unknown>;
    if (typeof record.message === "string" && record.message) return record.message;
    if (typeof record.error === "string") {
      const suffix =
        typeof record.status_code === "number" ? ` (HTTP ${record.status_code})` : "";
      return `${record.error}${suffix}`;
    }
  }
  return fallback;
}

export async function readError(response: Response): Promise<ApiError> {
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    /* non-JSON error body */
  }
  const detail =
    payload && typeof payload === "object" && "detail" in payload
      ? (payload as { detail: unknown }).detail
      : payload;
  const message = describe(detail, response.statusText || `Request failed (${response.status})`);
  const code =
    detail && typeof detail === "object" && typeof (detail as { error?: unknown }).error === "string"
      ? (detail as { error: string }).error
      : undefined;
  return new ApiError(response.status, message, detail, code);
}

let refreshInFlight: Promise<boolean> | null = null;

/** Renew the access token using the httpOnly refresh cookie. */
export function refreshSession(): Promise<boolean> {
  if (!refreshInFlight) {
    refreshInFlight = (async () => {
      try {
        const response = await fetch("/auth/refresh", {
          method: "POST",
          credentials: "include",
        });
        if (!response.ok) return false;
        const data = (await response.json()) as { access_token?: string };
        if (!data.access_token) return false;
        setToken(data.access_token);
        return true;
      } catch {
        return false;
      } finally {
        window.setTimeout(() => {
          refreshInFlight = null;
        }, 0);
      }
    })();
  }
  return refreshInFlight;
}

export async function authedFetch(
  input: string,
  init: RequestInit = {},
  allowRetry = true,
): Promise<Response> {
  const headers = new Headers(init.headers);
  if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);

  let response: Response;
  try {
    response = await fetch(input, { ...init, headers, credentials: "include" });
  } catch (error) {
    if ((error as DOMException)?.name === "AbortError") throw error;
    throw new ApiError(0, "Cannot reach the SARA backend. Is it running?", error);
  }

  if (response.status === 401 && allowRetry) {
    const renewed = await refreshSession();
    if (renewed) return authedFetch(input, init, false);
    setToken(null);
    window.dispatchEvent(new Event("sara:session-expired"));
  }
  return response;
}

/**
 * Download a private file with the bearer token and save it in the browser.
 * Uploaded files require authentication, so a plain <a href> cannot be used.
 */
export async function downloadFile(url: string, filename?: string): Promise<void> {
  const response = await authedFetch(url);
  if (!response.ok) throw await readError(response);
  const blob = await response.blob();
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = filename || "download";
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 10_000);
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "DELETE" | "PUT";
  body?: unknown;
  signal?: AbortSignal;
}

export async function api<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const init: RequestInit = {
    method: options.method ?? "GET",
    signal: options.signal,
  };
  if (options.body !== undefined) {
    init.body = JSON.stringify(options.body);
    init.headers = { "Content-Type": "application/json" };
  }

  const response = await authedFetch(path, init);
  if (!response.ok) throw await readError(response);
  if (response.status === 204) return undefined as T;
  const text = await response.text();
  return (text ? JSON.parse(text) : undefined) as T;
}
