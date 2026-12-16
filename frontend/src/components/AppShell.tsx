import clsx from "clsx";
import {
  Cable,
  FolderKanban,
  LogOut,
  Menu,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Settings,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";

import { api } from "../lib/api";
import type { ModelListResponse, Project } from "../lib/types";
import { useAuth } from "../stores/auth";
import { useChat } from "../stores/chat";
import { useUI } from "../stores/ui";
import { cn } from "./ui";

const navigation = [
  { to: "/chat", label: "Chat", icon: MessageSquare },
  { to: "/projects", label: "Projects", icon: FolderKanban },
  { to: "/settings/connections", label: "Connections", icon: Cable },
  { to: "/settings", label: "Settings", icon: Settings },
];

export function Brand({ compact }: { compact?: boolean }) {
  return (
    <div className="flex items-center gap-2.5">
      <div className="relative flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-accent to-accent2 text-white shadow-lg shadow-accent/25">
        <Sparkles className="h-4 w-4" />
      </div>
      {!compact ? (
        <div className="leading-tight">
          <p className="text-sm font-semibold tracking-wide text-ink">SARA</p>
          <p className="text-[10px] uppercase tracking-[0.18em] text-muted">Workspace</p>
        </div>
      ) : null}
    </div>
  );
}

function SidebarContent({
  collapsed,
  onNavigate,
}: {
  collapsed: boolean;
  onNavigate?: () => void;
}) {
  const user = useAuth((state) => state.user);
  const logout = useAuth((state) => state.logout);
  const conversations = useChat((state) => state.conversations);
  const activeId = useChat((state) => state.activeId);
  const setActive = useChat((state) => state.setActive);
  const createConversation = useChat((state) => state.createConversation);
  const deleteConversation = useChat((state) => state.deleteConversation);
  const toggleSidebar = useUI((state) => state.toggleSidebar);
  const navigate = useNavigate();
  const location = useLocation();

  const modelsQuery = useQuery({
    queryKey: ["models"],
    queryFn: () => api<ModelListResponse>("/api/models"),
    staleTime: 30_000,
  });
  const firstModel = modelsQuery.data?.models[0];

  const projectsQuery = useQuery({
    queryKey: ["projects"],
    queryFn: () => api<{ projects: Project[] }>("/api/projects"),
    staleTime: 15_000,
  });
  const projects = projectsQuery.data?.projects ?? [];

  const startNewChat = () => {
    void createConversation(firstModel?.id ?? "", firstModel?.provider ?? null).then(() => {
      navigate("/chat");
      onNavigate?.();
    });
  };

  return (
    <div className="flex h-full flex-col gap-3 p-3">
      <div className={cn("flex items-center", collapsed ? "justify-center" : "justify-between")}>
        <Brand compact={collapsed} />
        <button
          type="button"
          onClick={toggleSidebar}
          className={cn(
            "hidden rounded-lg p-1.5 text-muted transition hover:bg-elevated hover:text-ink md:inline-flex",
            collapsed && "hidden",
          )}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        >
          <PanelLeftClose className="h-4 w-4" />
        </button>
      </div>

      {collapsed ? (
        <button
          type="button"
          onClick={toggleSidebar}
          className="mx-auto rounded-lg p-2 text-muted transition hover:bg-elevated hover:text-ink"
          title="Expand sidebar"
          aria-label="Expand sidebar"
        >
          <PanelLeftOpen className="h-4 w-4" />
        </button>
      ) : null}

      <button
        type="button"
        onClick={startNewChat}
        className={cn(
          "flex items-center gap-2 rounded-xl bg-gradient-to-r from-accent to-accent2 px-3 py-2.5 text-sm font-medium text-white shadow-lg shadow-accent/20 transition hover:brightness-110",
          collapsed ? "justify-center px-2" : "justify-center",
        )}
        title="New chat"
      >
        <Plus className="h-4 w-4" />
        {!collapsed ? "New chat" : null}
      </button>

      <nav className="flex flex-col gap-1">
        {navigation.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            onClick={onNavigate}
            title={item.label}
            className={({ isActive }) =>
              cn("nav-item", isActive && "nav-item-active", collapsed && "justify-center px-2")
            }
          >
            <item.icon className="h-4 w-4 shrink-0" />
            {!collapsed ? <span>{item.label}</span> : null}
          </NavLink>
        ))}
        {user?.is_admin ? (
          <NavLink
            to="/admin"
            onClick={onNavigate}
            title="Admin"
            className={({ isActive }) =>
              cn("nav-item", isActive && "nav-item-active", collapsed && "justify-center px-2")
            }
          >
            <ShieldCheck className="h-4 w-4 shrink-0" />
            {!collapsed ? <span>Admin</span> : null}
          </NavLink>
        ) : null}
      </nav>

      {!collapsed ? (
        <div className="flex flex-col">
          <div className="flex items-center justify-between px-2 pb-1.5">
            <p className="text-[10px] font-semibold uppercase tracking-widest text-muted/80">
              Projects
            </p>
            <button
              type="button"
              onClick={() => {
                navigate("/projects");
                onNavigate?.();
              }}
              className="rounded p-1 text-muted transition hover:bg-elevated hover:text-ink"
              title="Manage projects"
              aria-label="Manage projects"
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
          </div>
          <div className="max-h-44 space-y-0.5 overflow-y-auto pr-1">
            {projects.length === 0 ? (
              <p className="px-2 py-1 text-xs text-muted/70">No projects yet.</p>
            ) : (
              projects.map((project) => (
                <button
                  key={project.id}
                  type="button"
                  onClick={() => {
                    navigate(`/projects/${project.id}`);
                    onNavigate?.();
                  }}
                  title={project.name}
                  className={cn(
                    "flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm transition",
                    location.pathname === `/projects/${project.id}`
                      ? "bg-elevated text-ink"
                      : "text-muted hover:bg-elevated/60 hover:text-ink",
                  )}
                >
                  <FolderKanban className="h-3.5 w-3.5 shrink-0 text-accent" />
                  <span className="truncate">{project.name}</span>
                  <span className="ml-auto shrink-0 text-[10px] text-muted/70">
                    {project.conversation_count}
                  </span>
                </button>
              ))
            )}
          </div>
        </div>
      ) : null}

      {!collapsed ? (
        <>
          <div className="divider" />
          <div className="flex min-h-0 flex-1 flex-col">
            <p className="px-2 pb-2 text-[10px] font-semibold uppercase tracking-widest text-muted/80">
              Conversations
            </p>
            <div className="min-h-0 flex-1 space-y-1 overflow-y-auto pr-1">
              {conversations.length === 0 ? (
                <p className="px-2 py-3 text-xs text-muted/70">No conversations yet.</p>
              ) : (
                conversations.map((conversation) => {
                  const isActiveConversation =
                    location.pathname === "/chat" && conversation.id === activeId;
                  // The list endpoint returns summaries without a messages array.
                  const messageCount =
                    conversation.messageCount ?? conversation.messages.length;
                  return (
                    <div
                      key={conversation.id}
                      className={cn(
                        "group flex items-center gap-2 rounded-lg px-2 py-2 text-sm transition",
                        isActiveConversation
                          ? "bg-elevated text-ink"
                          : "text-muted hover:bg-elevated/60 hover:text-ink",
                      )}
                    >
                      <button
                        type="button"
                        className="min-w-0 flex-1 text-left"
                        onClick={() => {
                          setActive(conversation.id);
                          navigate("/chat");
                          onNavigate?.();
                        }}
                        title={conversation.title}
                      >
                        <span className="block truncate">{conversation.title}</span>
                        <span className="block truncate text-[10px] text-muted/70">
                          {messageCount} message
                          {messageCount === 1 ? "" : "s"}
                        </span>
                      </button>
                      <button
                        type="button"
                        onClick={() => deleteConversation(conversation.id)}
                        className="rounded p-1 text-muted/70 opacity-0 transition hover:bg-rose-500/10 hover:text-rose-400 group-hover:opacity-100"
                        title="Delete conversation"
                        aria-label={`Delete ${conversation.title}`}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        </>
      ) : (
        <div className="flex-1" />
      )}

      <div className="divider" />
      <div className={cn("flex items-center gap-2", collapsed && "justify-center")}>
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-line/70 bg-elevated text-xs font-semibold uppercase text-ink">
          {user?.email?.slice(0, 1) ?? "?"}
        </div>
        {!collapsed ? (
          <div className="min-w-0 flex-1">
            <p className="truncate text-xs text-ink" title={user?.email}>
              {user?.email}
            </p>
            <p className="text-[10px] uppercase tracking-wider text-muted">
              {user?.is_admin ? "Administrator" : "Member"}
            </p>
          </div>
        ) : null}
        <button
          type="button"
          onClick={() => {
            void logout().then(() => navigate("/login"));
          }}
          className="rounded-lg p-1.5 text-muted transition hover:bg-elevated hover:text-rose-400"
          title="Sign out"
          aria-label="Sign out"
        >
          <LogOut className="h-4 w-4" />
        </button>
      </div>
    </div>
  );
}

export function AppShell() {
  const collapsed = useUI((state) => state.sidebarCollapsed);
  const mobileOpen = useUI((state) => state.mobileNavOpen);
  const setMobileNav = useUI((state) => state.setMobileNav);

  return (
    <div className="flex h-full min-h-0">
      <aside
        className={cn(
          "hidden shrink-0 border-r border-line/60 bg-surface/60 backdrop-blur-xl transition-[width] duration-200 md:flex",
          collapsed ? "w-[76px]" : "w-[272px]",
        )}
      >
        <div className="w-full">
          <SidebarContent collapsed={collapsed} />
        </div>
      </aside>

      {/* Mobile drawer */}
      <div
        className={cn(
          "fixed inset-0 z-40 md:hidden",
          mobileOpen ? "pointer-events-auto" : "pointer-events-none",
        )}
        aria-hidden={!mobileOpen}
      >
        <div
          className={cn(
            "absolute inset-0 bg-black/60 backdrop-blur-sm transition-opacity",
            mobileOpen ? "opacity-100" : "opacity-0",
          )}
          onClick={() => setMobileNav(false)}
        />
        <aside
          className={cn(
            "absolute left-0 top-0 h-full w-[min(290px,86vw)] border-r border-line/60 bg-surface shadow-panel transition-transform duration-200",
            mobileOpen ? "translate-x-0" : "-translate-x-full",
          )}
        >
          <button
            type="button"
            onClick={() => setMobileNav(false)}
            className="absolute right-3 top-3 rounded-lg p-1.5 text-muted hover:bg-elevated hover:text-ink"
            aria-label="Close navigation"
          >
            <X className="h-4 w-4" />
          </button>
          <SidebarContent collapsed={false} onNavigate={() => setMobileNav(false)} />
        </aside>
      </div>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="safe-top flex items-center gap-2.5 border-b border-line/60 bg-bg/70 px-3 py-2 backdrop-blur md:hidden">
          <button
            type="button"
            onClick={() => setMobileNav(true)}
            className="rounded-lg border border-line/70 p-2 text-muted"
            aria-label="Open navigation"
          >
            <Menu className="h-4 w-4" />
          </button>
          <Brand />
        </header>
        <main className="min-h-0 flex-1 overflow-hidden">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
