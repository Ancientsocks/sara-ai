import { create } from "zustand";

import { api } from "../lib/api";
import type { ChatUsage } from "../lib/types";
import { truncate } from "../lib/format";

export type MessageRole = "user" | "assistant" | "system" | "tool";

export interface ChatMessage {
  id: string;
  role: MessageRole;
  content: string;
  createdAt: string;
  model?: string;
  provider?: string;
  error?: string;
  stopped?: boolean;
  finishReason?: string | null;
  usage?: ChatUsage;
  latencyMs?: number | null;
}

export interface Conversation {
  id: string;
  title: string;
  model: string;
  provider?: string | null;
  messages: ChatMessage[];
  createdAt: string;
  updatedAt: string;
  messageCount?: number;
  preview?: string;
}

interface ChatState {
  conversations: Conversation[];
  activeId: string | null;
  loading: boolean;
  error: string | null;
  bootstrap: () => Promise<void>;
  loadConversation: (id: string) => Promise<void>;
  createConversation: (model: string, provider?: string | null) => Promise<string>;
  deleteConversation: (id: string) => Promise<void>;
  setActive: (id: string | null) => void;
  renameConversation: (id: string, title: string) => Promise<void>;
  setModel: (id: string, model: string, provider?: string | null) => Promise<void>;
  appendMessage: (conversationId: string, message: ChatMessage) => void;
  updateMessage: (
    conversationId: string,
    messageId: string,
    patch: Partial<ChatMessage>,
  ) => void;
  deleteMessage: (conversationId: string, messageId: string) => Promise<void>;
  truncateFrom: (conversationId: string, messageId: string) => void;
  clearAll: () => Promise<void>;
}

export function newId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `id-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function mapMessage(row: any): ChatMessage {
  return {
    id: String(row.id),
    role: row.role,
    content: row.content ?? "",
    createdAt: row.created_at,
    model: row.model ?? undefined,
    provider: row.provider ?? undefined,
    error: row.error ?? undefined,
    stopped: row.status === "stopped",
    finishReason: row.finish_reason ?? null,
    usage: row.usage ?? undefined,
    latencyMs: row.latency_ms ?? null,
  };
}

function mapConversation(row: any): Conversation {
  return {
    id: String(row.id),
    title: row.title ?? "New chat",
    model: row.model ?? "",
    provider: row.provider ?? null,
    messages: Array.isArray(row.messages) ? row.messages.map(mapMessage) : [],
    createdAt: row.created_at,
    updatedAt: row.updated_at,
    messageCount: row.message_count,
    preview: row.preview,
  };
}

export const useChat = create<ChatState>((set, get) => ({
  conversations: [],
  activeId: null,
  // Start in the loading state: bootstrap() must finish before Chat creates a
  // conversation, otherwise an empty list on first render creates duplicates.
  loading: true,
  error: null,

  bootstrap: async () => {
    set({ loading: true, error: null });
    try {
      const data = await api<{ conversations: any[] }>("/api/conversations");
      const conversations = (data.conversations ?? []).map(mapConversation);
      set({
        conversations,
        activeId: conversations[0]?.id ?? null,
        loading: false,
      });
      const activeId = get().activeId;
      if (activeId) await get().loadConversation(activeId);
    } catch (error) {
      set({
        loading: false,
        error: error instanceof Error ? error.message : "Failed to load conversations",
      });
    }
  },

  loadConversation: async (id) => {
    const data = await api<{ conversation: any }>(`/api/conversations/${id}`);
    const conversation = mapConversation(data.conversation);
    set((state) => ({
      conversations: state.conversations.map((item) =>
        item.id === id ? { ...conversation, messages: conversation.messages } : item,
      ),
    }));
  },

  createConversation: async (model, provider) => {
    const data = await api<{ conversation: any }>("/api/conversations", {
      method: "POST",
      body: {
        title: "New chat",
        provider: provider ?? null,
        model: model || null,
      },
    });
    const conversation = mapConversation(data.conversation);
    conversation.messages = [];
    set((state) => ({
      conversations: [conversation, ...state.conversations],
      activeId: conversation.id,
    }));
    return conversation.id;
  },

  deleteConversation: async (id) => {
    await api(`/api/conversations/${id}`, { method: "DELETE" });
    set((state) => {
      const remaining = state.conversations.filter((item) => item.id !== id);
      return {
        conversations: remaining,
        activeId:
          state.activeId === id ? (remaining[0]?.id ?? null) : state.activeId,
      };
    });
    const activeId = get().activeId;
    if (activeId) await get().loadConversation(activeId).catch(() => {});
  },

  setActive: (activeId) => {
    set({ activeId });
    if (activeId) void get().loadConversation(activeId);
  },

  renameConversation: async (id, title) => {
    const data = await api<{ conversation: any }>(`/api/conversations/${id}`, {
      method: "PATCH",
      body: { title: truncate(title, 60) || "New chat" },
    });
    const updated = mapConversation(data.conversation);
    set((state) => ({
      conversations: state.conversations.map((conversation) =>
        conversation.id === id
          ? { ...conversation, title: updated.title, updatedAt: updated.updatedAt }
          : conversation,
      ),
    }));
  },

  setModel: async (id, model, provider) => {
    const data = await api<{ conversation: any }>(`/api/conversations/${id}`, {
      method: "PATCH",
      body: { model: model || null, provider: provider ?? null },
    });
    const updated = mapConversation(data.conversation);
    set((state) => ({
      conversations: state.conversations.map((conversation) =>
        conversation.id === id
          ? {
              ...conversation,
              model: updated.model,
              provider: updated.provider,
              updatedAt: updated.updatedAt,
            }
          : conversation,
      ),
    }));
  },

  appendMessage: (conversationId, message) =>
    set((state) => ({
      conversations: state.conversations.map((conversation) =>
        conversation.id === conversationId
          ? {
              ...conversation,
              messages: [...conversation.messages, message],
              updatedAt: new Date().toISOString(),
            }
          : conversation,
      ),
    })),

  updateMessage: (conversationId, messageId, patch) =>
    set((state) => ({
      conversations: state.conversations.map((conversation) =>
        conversation.id === conversationId
          ? {
              ...conversation,
              messages: conversation.messages.map((message) =>
                message.id === messageId ? { ...message, ...patch } : message,
              ),
              updatedAt: new Date().toISOString(),
            }
          : conversation,
      ),
    })),

  deleteMessage: async (conversationId, messageId) => {
    await api(`/api/conversations/${conversationId}/messages/${messageId}`, {
      method: "DELETE",
    });
    set((state) => ({
      conversations: state.conversations.map((conversation) =>
        conversation.id === conversationId
          ? {
              ...conversation,
              messages: conversation.messages.filter(
                (message) => message.id !== messageId,
              ),
              updatedAt: new Date().toISOString(),
            }
          : conversation,
      ),
    }));
  },

  truncateFrom: (conversationId, messageId) =>
    set((state) => ({
      conversations: state.conversations.map((conversation) => {
        if (conversation.id !== conversationId) return conversation;
        const index = conversation.messages.findIndex(
          (item) => item.id === messageId,
        );
        if (index === -1) return conversation;
        return {
          ...conversation,
          messages: conversation.messages.slice(0, index),
          updatedAt: new Date().toISOString(),
        };
      }),
    })),

  clearAll: async () => {
    const ids = get().conversations.map((conversation) => conversation.id);
    await Promise.all(
      ids.map((id) =>
        api(`/api/conversations/${id}`, { method: "DELETE" }).catch(() => {}),
      ),
    );
    set({ conversations: [], activeId: null });
  },
}));
