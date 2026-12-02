import { ApiError, authedFetch, readError } from "./api";
import type { ChatUsage, StreamStartMeta } from "./types";

export interface StreamHandlers {
  onStart?: (meta: StreamStartMeta) => void;
  onDelta?: (text: string) => void;
  onFinish?: (reason: string | null) => void;
  onUsage?: (usage: ChatUsage) => void;
  onError?: (error: { error?: string; message?: string; [key: string]: unknown }) => void;
  onDone?: () => void;
}

export interface StreamPayload {
  model: string;
  provider?: string | null;
  messages: { role: string; content: string }[];
  system?: string | null;
  temperature?: number | null;
  max_tokens?: number | null;
}

function dispatch(raw: string, handlers: StreamHandlers): void {
  let event = "message";
  const dataLines: string[] = [];

  for (const line of raw.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).replace(/^ /, ""));
  }

  const data = dataLines.join("\n");
  if (!data) return;

  let parsed: unknown = data;
  try {
    parsed = JSON.parse(data);
  } catch {
    /* plain-text data */
  }

  switch (event) {
    case "start":
      handlers.onStart?.(parsed as StreamStartMeta);
      break;
    case "delta": {
      const delta = (parsed as { delta?: string })?.delta ?? "";
      if (delta) handlers.onDelta?.(delta);
      break;
    }
    case "finish":
      handlers.onFinish?.((parsed as { finish_reason?: string })?.finish_reason ?? null);
      break;
    case "usage":
      handlers.onUsage?.(parsed as ChatUsage);
      break;
    case "error":
      handlers.onError?.(parsed as { error?: string; message?: string });
      break;
    case "done":
      handlers.onDone?.();
      break;
    default:
      break;
  }
}

/**
 * Stream a chat completion. Throws AbortError when the caller stops it, an
 * ApiError for HTTP failures, and surfaces mid-stream provider errors through
 * `onError` (the backend always terminates the stream cleanly afterwards).
 */
export async function streamChat(
  payload: StreamPayload,
  handlers: StreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const response = await authedFetch("/api/chat/stream", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify(payload),
    signal,
  });

  if (!response.ok) throw await readError(response);
  if (!response.body) {
    throw new ApiError(0, "This browser does not support streaming responses.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let sawError = false;

  const wrappedError = handlers.onError;
  const errorHandler: StreamHandlers["onError"] = (error) => {
    sawError = true;
    wrappedError?.(error);
  };

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      let boundary = buffer.indexOf("\n\n");
      while (boundary !== -1) {
        const chunk = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        dispatch(chunk, { ...handlers, onError: errorHandler });
        boundary = buffer.indexOf("\n\n");
      }
    }
    if (buffer.trim()) dispatch(buffer, { ...handlers, onError: errorHandler });
  } catch (error) {
    if ((error as DOMException)?.name === "AbortError") throw error;
    if (error instanceof ApiError) throw error;
    throw new ApiError(0, "The response stream was interrupted.", error);
  }

  if (sawError) {
    // Provider errors are reported inline by the message bubble; the stream is
    // complete, so callers should not treat this as a transport failure.
  }
}
