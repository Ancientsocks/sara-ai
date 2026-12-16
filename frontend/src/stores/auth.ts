import { create } from "zustand";

import { api, getToken, refreshSession, setToken } from "../lib/api";
import { queryClient } from "../lib/queryClient";
import type { TokenResponse, User } from "../lib/types";
import { useChat } from "./chat";

type AuthStatus = "loading" | "authenticated" | "anonymous";

/** Drop everything cached for the previous account from browser memory. */
function resetAccountState() {
  queryClient.clear();
  useChat.setState({
    conversations: [],
    activeId: null,
    loading: true,
    error: null,
    projectId: null,
  });
}

interface AuthState {
  user: User | null;
  status: AuthStatus;
  bootstrap: () => Promise<void>;
  login: (email: string, password: string) => Promise<User>;
  register: (email: string, password: string) => Promise<User>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
  changePassword: (currentPassword: string, newPassword: string) => Promise<void>;
  setPassword: (newPassword: string) => Promise<void>;
}

export const useAuth = create<AuthState>((set, get) => ({
  user: null,
  status: "loading",

  bootstrap: async () => {
    try {
      if (!getToken()) {
        const renewed = await refreshSession();
        if (!renewed) {
          resetAccountState();
          set({ user: null, status: "anonymous" });
          return;
        }
      }
      const data = await api<{ user: User }>("/auth/me");
      set({ user: data.user, status: "authenticated" });
    } catch {
      setToken(null);
      resetAccountState();
      set({ user: null, status: "anonymous" });
    }
  },

  login: async (email, password) => {
    const data = await api<TokenResponse>("/auth/login", {
      method: "POST",
      body: { email, password },
    });
    setToken(data.access_token);
    let user = data.user ?? null;
    if (!user) {
      const me = await api<{ user: User }>("/auth/me");
      user = me.user;
    }
    resetAccountState();
    set({ user, status: "authenticated" });
    return user;
  },

  register: async (email, password) => {
    // Public registration: the account is active at once and the response
    // already contains a valid session.
    const data = await api<TokenResponse>("/auth/signup", {
      method: "POST",
      body: { email, password },
    });
    setToken(data.access_token);
    const user = data.user ?? (await api<{ user: User }>("/auth/me")).user;
    resetAccountState();
    set({ user, status: "authenticated" });
    return user;
  },

  logout: async () => {
    try {
      await api("/auth/logout", { method: "POST" });
    } catch {
      /* the local session is cleared regardless */
    }
    setToken(null);
    resetAccountState();
    set({ user: null, status: "anonymous" });
  },

  refreshUser: async () => {
    try {
      const data = await api<{ user: User }>("/auth/me");
      set({ user: data.user, status: "authenticated" });
    } catch {
      /* handled by the global 401 flow */
    }
  },

  changePassword: async (currentPassword, newPassword) => {
    await api("/auth/change-password", {
      method: "POST",
      body: { current_password: currentPassword, new_password: newPassword },
    });
  },

  setPassword: async (newPassword) => {
    await api("/auth/set-password", {
      method: "POST",
      body: { new_password: newPassword },
    });
    await get().refreshUser();
  },
}));
