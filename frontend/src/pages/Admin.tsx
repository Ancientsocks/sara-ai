import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bot,
  Cpu,
  Search,
  ShieldCheck,
  ShieldOff,
  UserCheck,
  UserX,
  Trash2,
  Users,
} from "lucide-react";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import {
  Alert,
  Badge,
  Button,
  Input,
  SectionHeader,
  cn,
} from "../components/ui";
import { api } from "../lib/api";
import { formatDate } from "../lib/format";
import type { AdminStats, User } from "../lib/types";
import { useAuth } from "../stores/auth";

export default function Admin() {
  const queryClient = useQueryClient();
  const currentUser = useAuth((state) => state.user);
  const [search, setSearch] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "error" | "success"; text: string } | null>(null);

  const statsQuery = useQuery({
    queryKey: ["admin-stats"],
    queryFn: () => api<{ stats: AdminStats }>("/api/admin/stats"),
  });
  const usersQuery = useQuery({
    queryKey: ["admin-users"],
    queryFn: () => api<{ users: User[] }>("/api/admin/users"),
  });

  const stats = statsQuery.data?.stats;
  const users = usersQuery.data?.users ?? [];

  const filtered = useMemo(() => {
    const term = search.trim().toLowerCase();
    if (!term) return users;
    return users.filter((user) => user.email.toLowerCase().includes(term));
  }, [users, search]);

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["admin-users"] });
    void queryClient.invalidateQueries({ queryKey: ["admin-stats"] });
    void queryClient.invalidateQueries({ queryKey: ["providers"] });
    void queryClient.invalidateQueries({ queryKey: ["models"] });
    void queryClient.invalidateQueries({ queryKey: ["agents"] });
  };

  const updateUser = async (user: User, payload: Record<string, unknown>, label: string) => {
    setBusyId(user.id);
    setNotice(null);
    try {
      await api(`/api/admin/users/${user.id}`, { method: "PATCH", body: payload });
      setNotice({ tone: "success", text: label });
      refresh();
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "Update failed.",
      });
    } finally {
      setBusyId(null);
    }
  };

  const deleteUser = async (user: User) => {
    if (!window.confirm(`Delete ${user.email} and all of their data? This cannot be undone.`)) {
      return;
    }
    setBusyId(user.id);
    setNotice(null);
    try {
      await api(`/api/admin/users/${user.id}`, { method: "DELETE" });
      setNotice({ tone: "success", text: `${user.email} deleted.` });
      refresh();
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "Delete failed.",
      });
    } finally {
      setBusyId(null);
    }
  };

  const cards = [
    { label: "Members", value: stats?.users, icon: Users, tone: "text-sky-400" },
    { label: "Disabled", value: stats?.disabled_users, icon: UserX, tone: "text-rose-400" },
    { label: "Admins", value: stats?.admins, icon: ShieldCheck, tone: "text-violet-400" },
    { label: "Providers", value: stats?.providers, icon: Cpu, tone: "text-cyan-400" },
    { label: "Models", value: stats?.models, icon: Cpu, tone: "text-emerald-400" },
    { label: "Agents", value: stats?.agents, icon: Bot, tone: "text-accent" },
  ];

  return (
    <div className="h-full overflow-y-auto px-4 py-6 sm:px-6 lg:px-8">
      <div className="mx-auto max-w-6xl space-y-6">
        <SectionHeader
          title="Administration"
          description="Control access and review what is connected. Admin APIs return 403 for non-administrators."
          actions={
            <Button variant="outline" onClick={refresh}>
              Refresh
            </Button>
          }
        />

        {notice ? <Alert tone={notice.tone}>{notice.text}</Alert> : null}
        {statsQuery.isError || usersQuery.isError ? (
          <Alert tone="error" title="Admin data unavailable">
            {statsQuery.error instanceof Error
              ? statsQuery.error.message
              : usersQuery.error instanceof Error
                ? usersQuery.error.message
                : "The request failed."}
          </Alert>
        ) : null}

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {cards.map((card) => (
            <div key={card.label} className="card p-4">
              <div className="flex items-center justify-between">
                <p className="text-[11px] uppercase tracking-wider text-muted">{card.label}</p>
                <card.icon className={cn("h-4 w-4", card.tone)} />
              </div>
              <p className="mt-2 text-2xl font-semibold text-ink">
                {card.value ?? "—"}
              </p>
            </div>
          ))}
        </div>

        <section className="card overflow-hidden">
          <div className="flex flex-col gap-3 border-b border-line/60 p-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h2 className="text-sm font-semibold text-ink">Users</h2>
              <p className="text-xs text-muted">
                Disable access or change administrator roles. New accounts are active at once.
              </p>
            </div>
            <div className="relative w-full sm:w-64">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted" />
              <Input
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Filter by email"
                className="!py-2 pl-8 text-xs"
              />
            </div>
          </div>

          {usersQuery.isPending ? (
            <div className="space-y-2 p-4">
              {[0, 1, 2].map((index) => (
                <div key={index} className="h-12 animate-pulse rounded-lg bg-elevated/50" />
              ))}
            </div>
          ) : filtered.length === 0 ? (
            <p className="p-6 text-center text-sm text-muted">
              {users.length === 0 ? "No accounts yet." : "No accounts match that filter."}
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[46rem]">
                <thead className="border-b border-line/60 bg-elevated/30">
                  <tr>
                    <th className="table-head">Account</th>
                    <th className="table-head">Status</th>
                    <th className="table-head">Role</th>
                    <th className="table-head">Created</th>
                    <th className="table-head text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line/50">
                  {filtered.map((user) => {
                    const isSelf = user.id === currentUser?.id;
                    const busy = busyId === user.id;
                    return (
                      <tr key={user.id} className="hover:bg-elevated/20">
                        <td className="table-cell">
                          <div className="flex items-center gap-2">
                            <span className="truncate font-medium">{user.email}</span>
                            {isSelf ? <Badge tone="cyan">you</Badge> : null}
                          </div>
                          <span className="font-mono text-[10px] text-muted/70">{user.id.slice(0, 8)}…</span>
                        </td>
                        <td className="table-cell">
                          <div className="flex flex-wrap gap-1.5">
                            {user.is_disabled ? (
                              <Badge tone="red">disabled</Badge>
                            ) : (
                              <Badge tone="green">active</Badge>
                            )}
                          </div>
                        </td>
                        <td className="table-cell">
                          <Badge tone={user.is_admin ? "violet" : "slate"}>
                            {user.is_admin ? "admin" : "member"}
                          </Badge>
                        </td>
                        <td className="table-cell whitespace-nowrap text-xs text-muted">
                          {formatDate(user.created_at)}
                        </td>
                        <td className="table-cell">
                          <div className="flex flex-wrap justify-end gap-1.5">
                            <Button
                              size="sm"
                              variant="ghost"
                              disabled={isSelf || busy}
                              title={isSelf ? "You cannot disable your own account" : undefined}
                              onClick={() =>
                                void updateUser(
                                  user,
                                  user.is_disabled
                                    ? { is_disabled: false, is_active: true }
                                    : { is_disabled: true },
                                  `${user.email} ${user.is_disabled ? "enabled" : "disabled"}.`,
                                )
                              }
                              icon={
                                user.is_disabled ? (
                                  <UserCheck className="h-3.5 w-3.5" />
                                ) : (
                                  <UserX className="h-3.5 w-3.5" />
                                )
                              }
                            >
                              {user.is_disabled ? "Enable" : "Disable"}
                            </Button>

                            <Button
                              size="sm"
                              variant="ghost"
                              disabled={isSelf || busy}
                              title={isSelf ? "You cannot change your own role" : undefined}
                              onClick={() =>
                                void updateUser(
                                  user,
                                  { is_admin: !user.is_admin },
                                  `${user.email} is ${user.is_admin ? "no longer" : "now"} an administrator.`,
                                )
                              }
                              icon={
                                user.is_admin ? (
                                  <ShieldOff className="h-3.5 w-3.5" />
                                ) : (
                                  <ShieldCheck className="h-3.5 w-3.5" />
                                )
                              }
                            >
                              {user.is_admin ? "Revoke admin" : "Make admin"}
                            </Button>

                            <Button
                              size="sm"
                              variant="danger"
                              disabled={isSelf || busy}
                              title={isSelf ? "You cannot delete your own account" : undefined}
                              onClick={() => void deleteUser(user)}
                              icon={<Trash2 className="h-3.5 w-3.5" />}
                            >
                              Delete
                            </Button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <div className="grid gap-3 sm:grid-cols-3">
          <Link to="/providers" className="card flex items-center gap-3 p-4 transition hover:border-accent/40">
            <Cpu className="h-5 w-5 text-accent" />
            <div>
              <p className="text-sm font-medium text-ink">Providers &amp; models</p>
              <p className="text-xs text-muted">
                {stats ? `${stats.enabled_providers}/${stats.providers} enabled · ${stats.models} models` : "Manage"}
              </p>
            </div>
          </Link>
          <Link to="/agents" className="card flex items-center gap-3 p-4 transition hover:border-accent/40">
            <Bot className="h-5 w-5 text-accent2" />
            <div>
              <p className="text-sm font-medium text-ink">Agents</p>
              <p className="text-xs text-muted">{stats ? `${stats.agents} registered` : "Manage"}</p>
            </div>
          </Link>
          <Link to="/files" className="card flex items-center gap-3 p-4 transition hover:border-accent/40">
            <Users className="h-5 w-5 text-muted" />
            <div>
              <p className="text-sm font-medium text-ink">Workspace files</p>
              <p className="text-xs text-muted">Shared upload storage</p>
            </div>
          </Link>
        </div>

        <p className="text-xs text-muted/70">
          Usage statistics come from live database counts. Token usage and latency are
          stored with each assistant reply; a historical usage chart is not shown yet.
        </p>
      </div>
    </div>
  );
}
