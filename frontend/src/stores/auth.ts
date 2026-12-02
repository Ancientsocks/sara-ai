import { create } from "zustand";

import { api, getToken, refreshSession, setToken } from "../lib/api";
import type { TokenResponse, User } from "../lib/types";

type AuthStatus = "loading" | "authenticated" | "anonymous";

interface AuthState {
  user: User | null;
  status: AuthStatus;
  bootstrap: () => Promise<void>;
  login: (email: string, password: string) => Promise<User>;
  register: (email: string, password: string) => Promise<User>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
  changePassword: (currentPassword: string, newPassword: string) => Promise<void>;
}

export const useAuth = create<AuthState>((set, get) => ({
  user: null,
  status: "loading",

  bootstrap: async () => {
    try {
      if (!getToken()) {
        const renewed = await refreshSession();
        if (!renewed) {
          set({ user: null, status: "anonymous" });
          return;
        }
      }
      const data = await api<{ user: User }>("/auth/me");
      set({ user: data.user, status: "authenticated" });
    } catch {
      setToken(null);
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
    set({ user, status: "authenticated" });
    return user;
  },

  register: async (email, password) => {
    // 201 is returned only for the bootstrap (administrator) account; other
    // accounts receive 403 pending_approval from the backend.
    const data = await api<TokenResponse>("/auth/signup", {
      method: "POST",
      body: { email, password },
    });
    setToken(data.access_token);
    const user = data.user ?? (await api<{ user: User }>("/auth/me")).user;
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
    set({ user: null, status: "anonymous" });
  },

  refreshUser: async () => {
    if (!get().user) return;
    try {
      const data = await api<{ user: User }>("/auth/me");
      set({ user: data.user });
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
}));
