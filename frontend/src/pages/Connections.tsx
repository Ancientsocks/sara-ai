import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  Cloud,
  Eye,
  EyeOff,
  KeyRound,
  Lock,
  Plus,
  RefreshCw,
  Server,
  ShieldAlert,
  Sparkles,
  Trash2,
  WifiOff,
  X,
  Zap,
} from "lucide-react";
import { useMemo, useState } from "react";

import { SettingsNav } from "../components/SettingsNav";
import {
  Alert,
  Badge,
  Button,
  EmptyState,
  Field,
  Input,
  Modal,
  SectionHeader,
  Select,
  Toggle,
  cn,
} from "../components/ui";
import { api } from "../lib/api";
import { formatRelative } from "../lib/format";
import type {
  Provider,
  ProviderCatalogItem,
  ProviderModelRow,
} from "../lib/types";
import { useAuth } from "../stores/auth";

type Category = "local" | "external";
type AuthMethod = "bearer" | "header" | "none";

interface HeaderRow {
  key: string;
  name: string;
  value: string;
}

interface ConnectionForm {
  displayName: string;
  slug: string;
  slugTouched: boolean;
  providerType: string;
  category: Category;
  baseUrl: string;
  authMethod: AuthMethod;
  apiKeyHeader: string;
  apiKey: string;
  isEnabled: boolean;
  isDefault: boolean;
  headers: HeaderRow[];
  timeoutSeconds: string;
  connectTimeoutSeconds: string;
  maxRetries: string;
  modelsPath: string;
  verifyTls: boolean;
}

interface Notice {
  tone: "error" | "success" | "info" | "warning";
  text: string;
}

const LOCAL_TYPES = new Set(["ollama", "custom"]);

const emptyHeader = (): HeaderRow => ({
  key: `${Date.now()}-${Math.random().toString(16).slice(2)}`,
  name: "",
  value: "",
});

function slugify(value: string): string {
  return value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 64);
}

function uniqueSlug(base: string, taken: Set<string>): string {
  const start = slugify(base) || "connection";
  if (!taken.has(start)) return start;
  let index = 2;
  while (taken.has(`${start}-${index}`) && index < 50) index += 1;
  return `${start}-${index}`;
}

function headersToObject(rows: HeaderRow[]): Record<string, string> {
  const result: Record<string, string> = {};
  for (const row of rows) {
    const name = row.name.trim();
    const value = row.value.trim();
    if (name && value) result[name] = value;
  }
  return result;
}

function emptyForm(
  catalog: ProviderCatalogItem[],
  taken: Set<string>,
  category: Category,
): ConnectionForm {
  const preferred = catalog.find((item) => item.type === "ollama");
  const spec =
    category === "local"
      ? preferred ?? catalog[0]
      : catalog.find((i) => i.type === "nvidia") ??
        catalog.find((i) => i.type === "openai") ??
        catalog[0];
  return {
    displayName: "",
    slug: uniqueSlug("", taken),
    slugTouched: false,
    providerType: spec?.type ?? "nvidia",
    category,
    baseUrl: spec?.default_base_url ?? "",
    authMethod: spec?.requires_api_key ? "bearer" : "none",
    apiKeyHeader: "x-api-key",
    apiKey: "",
    isEnabled: true,
    isDefault: false,
    headers: [],
    timeoutSeconds: "60",
    connectTimeoutSeconds: "15",
    maxRetries: "3",
    modelsPath: "",
    verifyTls: true,
  };
}

function formFromProvider(provider: Provider): ConnectionForm {
  const advanced = provider.advanced;
  return {
    displayName: provider.display_name ?? provider.name,
    slug: provider.name,
    slugTouched: true,
    providerType: provider.provider_type,
    category: provider.category,
    baseUrl: provider.base_url ?? "",
    authMethod: (advanced?.auth_method as AuthMethod) ?? "bearer",
    apiKeyHeader: advanced?.api_key_header ?? "x-api-key",
    apiKey: "",
    isEnabled: provider.is_enabled,
    isDefault: provider.is_default,
    headers: (advanced?.header_names ?? []).map((name) => ({
      key: `${name}-${Math.random().toString(16).slice(2)}`,
      name,
      value: "",
    })),
    timeoutSeconds: String(advanced?.timeout_seconds ?? 60),
    connectTimeoutSeconds: String(advanced?.connect_timeout_seconds ?? 15),
    maxRetries: String(advanced?.max_retries ?? 3),
    modelsPath: advanced?.models_path ?? "",
    verifyTls: advanced?.verify_tls ?? true,
  };
}

function healthOf(provider: Provider) {
  if (provider.last_test_ok === true) return { tone: "ok" as const, label: "Healthy" };
  if (provider.last_test_ok === false) return { tone: "down" as const, label: "Unreachable" };
  return { tone: "unknown" as const, label: "Not tested" };
}

export default function Connections() {
  const queryClient = useQueryClient();
  const user = useAuth((state) => state.user);
  const isAdmin = Boolean(user?.is_admin);

  const providersQuery = useQuery({
    queryKey: ["providers"],
    queryFn: () => api<{ providers: Provider[] }>("/api/providers"),
  });
  const catalogQuery = useQuery({
    queryKey: ["provider-catalog"],
    queryFn: () =>
      api<{ providers: ProviderCatalogItem[] }>("/api/providers/catalog"),
    staleTime: Infinity,
  });

  const providers = providersQuery.data?.providers ?? [];
  const catalog = catalogQuery.data?.providers ?? [];

  const [form, setForm] = useState<ConnectionForm | null>(null);
  const [editing, setEditing] = useState<Provider | null>(null);
  const [showKey, setShowKey] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [saving, setSaving] = useState(false);
  const [actionKey, setActionKey] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<Provider | null>(null);

  const [discoverTarget, setDiscoverTarget] = useState<Provider | null>(null);
  const [models, setModels] = useState<ProviderModelRow[] | null>(null);
  const [modelsError, setModelsError] = useState<string | null>(null);
  const [modelsLoading, setModelsLoading] = useState(false);
  const [togglingModel, setTogglingModel] = useState<string | null>(null);
  const [modelFilter, setModelFilter] = useState<
    "all" | "available" | "unverified" | "unavailable"
  >("all");
  const [verifyingModels, setVerifyingModels] = useState(false);

  const localConnections = providers.filter((provider) => provider.category === "local");
  const externalConnections = providers.filter((provider) => provider.category !== "local");
  const healthyCount = providers.filter((provider) => provider.last_test_ok === true).length;

  const catalogByType = useMemo(
    () => new Map(catalog.map((item) => [item.type, item])),
    [catalog],
  );

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["providers"] });
    void queryClient.invalidateQueries({ queryKey: ["models"] });
    void queryClient.invalidateQueries({ queryKey: ["admin-stats"] });
  };

  const openCreate = (category: Category) => {
    const taken = new Set(providers.map((provider) => provider.name));
    setEditing(null);
    setForm(emptyForm(catalog, taken, category));
    setShowKey(false);
    setShowAdvanced(false);
    setNotice(null);
  };

  const openEdit = (provider: Provider) => {
    setEditing(provider);
    setForm(formFromProvider(provider));
    setShowKey(false);
    setShowAdvanced(false);
    setNotice(null);
  };

  const updateForm = <K extends keyof ConnectionForm>(key: K, value: ConnectionForm[K]) =>
    setForm((current) => (current ? { ...current, [key]: value } : current));

  const applyProviderPreset = (type: string) => {
    const spec = catalogByType.get(type);
    setForm((current) => {
      if (!current) return current;
      const nextCategory: Category =
        spec?.default_category === "local"
          ? "local"
          : spec?.default_category === "auto"
            ? current.category
            : "external";
      return {
        ...current,
        providerType: type,
        baseUrl: spec?.default_base_url || current.baseUrl,
        category: nextCategory,
        authMethod: spec?.requires_api_key
          ? current.authMethod === "none"
            ? "bearer"
            : current.authMethod
          : "none",
        apiKeyHeader: type === "anthropic" ? "x-api-key" : current.apiKeyHeader,
      };
    });
  };

  const buildPayload = (current: ConnectionForm) => {
    const extra: Record<string, unknown> = {
      timeout_seconds: Number(current.timeoutSeconds) || 60,
      connect_timeout_seconds: Number(current.connectTimeoutSeconds) || 15,
      max_retries: Number(current.maxRetries),
      verify_tls: current.verifyTls,
      auth_method: current.authMethod,
    };
    if (current.authMethod === "header" && current.apiKeyHeader.trim()) {
      extra.api_key_header = current.apiKeyHeader.trim();
    }
    if (current.modelsPath.trim()) extra.models_path = current.modelsPath.trim();
    const headers = headersToObject(current.headers);
    if (Object.keys(headers).length > 0) extra.headers = headers;
    return extra;
  };

  const createConnection = async (current: ConnectionForm) => {
    if (!isAdmin) return;
    setSaving(true);
    setNotice(null);
    try {
      const taken = new Set(providers.map((provider) => provider.name));
      const name = current.slugTouched
        ? slugify(current.slug)
        : uniqueSlug(current.displayName, taken);
      const payload: Record<string, unknown> = {
        name: name || uniqueSlug(current.displayName, taken),
        provider_type: current.providerType,
        display_name: current.displayName.trim() || undefined,
        base_url: current.baseUrl.trim() || undefined,
        is_enabled: current.isEnabled,
        is_default: current.isDefault,
        category: current.category,
        extra_config: buildPayload(current),
      };
      if (current.apiKey.trim()) payload.api_key = current.apiKey.trim();
      const data = await api<{ provider: Provider }>("/api/providers", {
        method: "POST",
        body: payload,
      });
      setNotice({
        tone: "success",
        text: `Connection “${data.provider.display_name || data.provider.name}” saved. Run Discover models to load its model list.`,
      });
      setForm(null);
      setEditing(null);
      invalidate();
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "Could not save the connection.",
      });
    } finally {
      setSaving(false);
    }
  };

  const saveConnection = async (current: ConnectionForm) => {
    if (!isAdmin) return;
    if (!editing) {
      await createConnection(current);
      return;
    }
    setSaving(true);
    setNotice(null);
    try {
      const payload: Record<string, unknown> = {
        provider_type: current.providerType,
        display_name: current.displayName.trim() || null,
        base_url: current.baseUrl.trim() || null,
        is_enabled: current.isEnabled,
        category: current.category,
        extra_config: buildPayload(current),
      };
      if (current.isDefault) payload.is_default = true;
      if (current.apiKey.trim()) payload.api_key = current.apiKey.trim();
      await api(`/api/providers/${encodeURIComponent(editing.name)}`, {
        method: "PATCH",
        body: payload,
      });
      setNotice({ tone: "success", text: `Updated “${editing.display_name || editing.name}”.` });
      setForm(null);
      setEditing(null);
      invalidate();
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "Could not update the connection.",
      });
    } finally {
      setSaving(false);
    }
  };

  const testConnection = async (provider: Provider, checkChat = false) => {
    if (!isAdmin) return;
    setActionKey(`test:${provider.name}:${checkChat ? "chat" : "plain"}`);
    setNotice(null);
    try {
      const data = await api<{ result: { ok: boolean; message: string; latency_ms: number; models_discovered: number } }>(
        `/api/providers/${encodeURIComponent(provider.name)}/test${checkChat ? "?check_chat=true" : ""}`,
        { method: "POST" },
      );
      setNotice({
        tone: data.result.ok ? "success" : "error",
        text: `${provider.display_name || provider.name}: ${data.result.message}${
          data.result.latency_ms ? ` · ${data.result.latency_ms} ms` : ""
        }`,
      });
      invalidate();
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "Connection test failed.",
      });
    } finally {
      setActionKey(null);
    }
  };

  const patchProvider = async (provider: Provider, payload: Record<string, unknown>, label: string) => {
    if (!isAdmin) return;
    setActionKey(`patch:${provider.name}`);
    setNotice(null);
    try {
      await api(`/api/providers/${encodeURIComponent(provider.name)}`, {
        method: "PATCH",
        body: payload,
      });
      setNotice({ tone: "success", text: label });
      invalidate();
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "Update failed.",
      });
    } finally {
      setActionKey(null);
    }
  };

  const loadModels = async (provider: Provider) => {
    setModelsLoading(true);
    setModelsError(null);
    try {
      const data = await api<{ models: ProviderModelRow[] }>(
        `/api/providers/${encodeURIComponent(provider.name)}/models`,
      );
      setModels(data.models);
    } catch (error) {
      setModelsError(error instanceof Error ? error.message : "Could not load models.");
    } finally {
      setModelsLoading(false);
    }
  };

  const openDiscover = (provider: Provider) => {
    setDiscoverTarget(provider);
    setModels(null);
    setModelsError(null);
    setModelFilter("all");
    setNotice(null);
    void loadModels(provider);
  };

  const runDiscovery = async () => {
    if (!discoverTarget) return;
    setActionKey(`discover:${discoverTarget.name}`);
    setModelsError(null);
    try {
      const data = await api<{ model_count: number; models: ProviderModelRow[] }>(
        `/api/providers/${encodeURIComponent(discoverTarget.name)}/discover`,
        { method: "POST" },
      );
      setModels(data.models);
      setNotice({
        tone: "success",
        text: `${discoverTarget.display_name || discoverTarget.name}: ${data.model_count} model${
          data.model_count === 1 ? "" : "s"
        } discovered and added to the SARA registry.`,
      });
      invalidate();
    } catch (error) {
      setModelsError(error instanceof Error ? error.message : "Model discovery failed.");
    } finally {
      setActionKey(null);
    }
  };

  const verifyModelAvailability = async () => {
    if (!discoverTarget || !isAdmin) return;
    setVerifyingModels(true);
    setModelsError(null);
    try {
      const data = await api<{
        model_count: number;
        available: number;
        unavailable: number;
        models: ProviderModelRow[];
      }>(`/api/providers/${encodeURIComponent(discoverTarget.name)}/verify-models`, {
        method: "POST",
      });
      setModels(data.models);
      setNotice({
        tone: data.available > 0 ? "success" : "error",
        text: `${discoverTarget.display_name || discoverTarget.name}: ${data.available} of ${data.model_count} model(s) answered a real completion${
          data.unavailable ? `, ${data.unavailable} unavailable` : ""
        }.`,
      });
      invalidate();
    } catch (error) {
      setModelsError(
        error instanceof Error ? error.message : "Could not verify model availability.",
      );
    } finally {
      setVerifyingModels(false);
    }
  };

  const toggleModel = async (model: ProviderModelRow) => {
    if (!discoverTarget || !isAdmin) return;
    setTogglingModel(model.id);
    setModelsError(null);
    try {
      await api(
        `/api/providers/${encodeURIComponent(discoverTarget.name)}/models/${encodeURIComponent(model.id)}`,
        { method: "PATCH", body: { is_enabled: !model.is_enabled } },
      );
      setModels((current) =>
        (current ?? []).map((row) =>
          row.id === model.id ? { ...row, is_enabled: !model.is_enabled } : row,
        ),
      );
      invalidate();
    } catch (error) {
      setModelsError(error instanceof Error ? error.message : "Could not update the model.");
    } finally {
      setTogglingModel(null);
    }
  };

  const removeConnection = async () => {
    if (!deleteTarget) return;
    setActionKey(`delete:${deleteTarget.name}`);
    try {
      await api(`/api/providers/${encodeURIComponent(deleteTarget.name)}`, { method: "DELETE" });
      setNotice({ tone: "success", text: `Deleted “${deleteTarget.display_name || deleteTarget.name}”.` });
      setDeleteTarget(null);
      invalidate();
    } catch (error) {
      setNotice({
        tone: "error",
        text: error instanceof Error ? error.message : "Delete failed.",
      });
    } finally {
      setActionKey(null);
    }
  };

  const availableCount = (models ?? []).filter(
    (model) => model.verification_status === "available",
  ).length;
  const unverifiedCount = (models ?? []).filter(
    (model) => model.verification_status === "unverified" || !model.verification_status,
  ).length;
  const unavailableCount = (models ?? []).filter(
    (model) => model.verification_status === "unavailable",
  ).length;
  const visibleModels = (models ?? []).filter(
    (model) => modelFilter === "all" || model.verification_status === modelFilter,
  );

  const catalogSpec = form ? catalogByType.get(form.providerType) : undefined;
  const urlError =
    form && form.baseUrl.trim() && !/^https?:\/\/[^\s]+$/i.test(form.baseUrl.trim())
      ? "Enter a full http:// or https:// URL."
      : null;
  const canSave =
    Boolean(form) &&
    Boolean(form?.displayName.trim()) &&
    !urlError &&
    (!catalogSpec || !catalogSpec.requires_api_key || form?.authMethod === "none" || Boolean(form?.apiKey) || Boolean(editing?.api_key_set)) &&
    (form?.providerType !== "custom" || Boolean(form?.baseUrl.trim()));

  return (
    <div className="h-full overflow-y-auto px-4 py-6 sm:px-6 lg:px-8">
      <div className="mx-auto max-w-5xl space-y-6">
        <SectionHeader
          title="Connections"
          description="Manage your AI providers and model endpoints."
          actions={
            <>
              <Button
                variant="outline"
                onClick={() => {
                  void providersQuery.refetch();
                  invalidate();
                }}
                icon={
                  <RefreshCw
                    className={cn("h-4 w-4", providersQuery.isFetching && "animate-spin")}
                  />
                }
              >
                Refresh
              </Button>
              {isAdmin ? (
                <Button
                  onClick={() => openCreate("external")}
                  icon={<Plus className="h-4 w-4" />}
                  disabled={catalog.length === 0}
                >
                  Add connection
                </Button>
              ) : null}
            </>
          }
        />

        <SettingsNav active="connections" />

        {!isAdmin ? (
          <Alert tone="info" title="Read-only view">
            Connections are shared across the workspace and only administrators can add,
            edit, test or remove them.
          </Alert>
        ) : null}

        {notice ? <Alert tone={notice.tone}>{notice.text}</Alert> : null}

        {providersQuery.isError ? (
          <Alert tone="error" title="Could not load connections">
            {providersQuery.error instanceof Error
              ? providersQuery.error.message
              : "The request failed."}
          </Alert>
        ) : null}

        {providersQuery.isPending ? (
          <div className="grid gap-3 sm:grid-cols-2">
            {[0, 1, 2, 3].map((index) => (
              <div
                key={index}
                className="h-44 animate-pulse rounded-2xl border border-line/60 bg-surface/40"
              />
            ))}
          </div>
        ) : providers.length === 0 ? (
          <EmptyState
            icon={<Sparkles className="h-5 w-5" />}
            title="No connections yet"
            description="Connect NVIDIA NIM or any hosted OpenAI-compatible API. Ollama is optional and is never installed or downloaded for you. Models are always discovered from the endpoint — never hardcoded."
            action={
              isAdmin ? (
                <Button onClick={() => openCreate("external")} icon={<Plus className="h-4 w-4" />}>
                  Add your first connection
                </Button>
              ) : undefined
            }
          />
        ) : (
          <>
            <div className="grid gap-3 sm:grid-cols-3">
              <div className="card flex items-center gap-3 px-4 py-3">
                <Server className="h-4 w-4 text-accent" />
                <div>
                  <p className="text-lg font-semibold leading-none text-ink">{providers.length}</p>
                  <p className="mt-1 text-[11px] uppercase tracking-wider text-muted">connections</p>
                </div>
              </div>
              <div className="card flex items-center gap-3 px-4 py-3">
                <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                <div>
                  <p className="text-lg font-semibold leading-none text-ink">{healthyCount}</p>
                  <p className="mt-1 text-[11px] uppercase tracking-wider text-muted">healthy</p>
                </div>
              </div>
              <div className="card flex items-center gap-3 px-4 py-3">
                <Sparkles className="h-4 w-4 text-accent2" />
                <div>
                  <p className="text-lg font-semibold leading-none text-ink">
                    {providers.reduce((total, provider) => total + (provider.model_count ?? 0), 0)}
                  </p>
                  <p className="mt-1 text-[11px] uppercase tracking-wider text-muted">models in registry</p>
                </div>
              </div>
            </div>

            <ConnectionSection
              title="Local connections"
              description="Models running on this machine or your local network."
              providers={localConnections}
              isAdmin={isAdmin}
              busyKey={actionKey}
              onAdd={() => openCreate("local")}
              onTest={(provider) => void testConnection(provider)}
              onDiscover={openDiscover}
              onEdit={openEdit}
              onDelete={setDeleteTarget}
              onToggle={(provider) =>
                void patchProvider(
                  provider,
                  { is_enabled: !provider.is_enabled },
                  `${provider.display_name || provider.name} ${provider.is_enabled ? "disabled" : "enabled"}.`,
                )
              }
            />

            <ConnectionSection
              title="External connections"
              description="Hosted APIs reached over the internet."
              providers={externalConnections}
              isAdmin={isAdmin}
              busyKey={actionKey}
              onAdd={() => openCreate("external")}
              onTest={(provider) => void testConnection(provider)}
              onDiscover={openDiscover}
              onEdit={openEdit}
              onDelete={setDeleteTarget}
              onToggle={(provider) =>
                void patchProvider(
                  provider,
                  { is_enabled: !provider.is_enabled },
                  `${provider.display_name || provider.name} ${provider.is_enabled ? "disabled" : "enabled"}.`,
                )
              }
            />

            <p className="text-xs text-muted/70">
              API keys are encrypted at rest, masked in every response and never written to
              logs. Deleting a connection removes its stored credential and discovered models.
            </p>
          </>
        )}
      </div>

      {/* Add / edit dialog */}
      <Modal
        open={form !== null}
        onClose={() => {
          setForm(null);
          setEditing(null);
        }}
        title={editing ? "Edit connection" : "Add connection"}
        description={
          editing
            ? "Credentials stay encrypted. Leave the API key blank to keep the stored one."
            : "Connect any supported provider. Endpoint presets can be edited."
        }
        wide
        footer={
          <>
            <Button
              variant="ghost"
              onClick={() => {
                setForm(null);
                setEditing(null);
              }}
            >
              Cancel
            </Button>
            <Button
              loading={saving}
              disabled={!canSave}
              onClick={() => form && void saveConnection(form)}
            >
              {editing ? "Save changes" : "Add connection"}
            </Button>
          </>
        }
      >
        {form ? (
          <div className="space-y-5">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field
                label="Connection name"
                htmlFor="connection-name"
                hint={
                  editing
                    ? `Stored as “${editing.name}”.`
                    : `Saved as “${
                        form.slugTouched
                          ? slugify(form.slug) || "connection"
                          : uniqueSlug(
                              form.displayName,
                              new Set(providers.map((provider) => provider.name)),
                            )
                      }”.`
                }
              >
                <Input
                  id="connection-name"
                  value={form.displayName}
                  onChange={(event) => updateForm("displayName", event.target.value)}
                  placeholder="NVIDIA NIM"
                  autoComplete="off"
                />
              </Field>

              <Field label="Connection type">
                <div className="grid grid-cols-2 gap-2 rounded-xl border border-line/60 bg-bg/40 p-1">
                  {(["local", "external"] as Category[]).map((value) => (
                    <button
                      key={value}
                      type="button"
                      onClick={() => {
                        updateForm("category", value);
                        const allowed = catalog.filter((item) =>
                          value === "local"
                            ? item.default_category === "local" ||
                              item.default_category === "auto" ||
                              item.type === "ollama"
                            : item.default_category !== "local",
                        );
                        const preferredType =
                          value === "local"
                            ? allowed.find((item) => item.type === "ollama")?.type
                            : allowed.find((item) => item.type === "openai")?.type;
                        if (allowed.length && !allowed.some((item) => item.type === form.providerType)) {
                          applyProviderPreset(preferredType ?? allowed[0].type);
                        }
                      }}
                      className={cn(
                        "flex items-center justify-center gap-2 rounded-lg px-3 py-2 text-xs font-medium transition",
                        form.category === value
                          ? "bg-elevated text-ink shadow-sm"
                          : "text-muted hover:text-ink",
                      )}
                    >
                      {value === "local" ? (
                        <Server className="h-3.5 w-3.5" />
                      ) : (
                        <Cloud className="h-3.5 w-3.5" />
                      )}
                      {value === "local" ? "Local" : "External"}
                    </button>
                  ))}
                </div>
              </Field>

              <Field
                label="Provider"
                htmlFor="connection-provider"
                hint={catalogSpec ? catalogSpec.api_format ?? undefined : undefined}
              >
                <Select
                  id="connection-provider"
                  value={form.providerType}
                  onChange={(event) => applyProviderPreset(event.target.value)}
                >
                  <optgroup label="Local / self-hosted">
                    {catalog
                      .filter(
                        (item) =>
                          item.type === "ollama" ||
                          item.default_category === "auto" ||
                          item.default_category === "local",
                      )
                      .map((item) => (
                        <option key={`local-${item.type}`} value={item.type}>
                          {item.display_name}
                        </option>
                      ))}
                  </optgroup>
                  <optgroup label="External APIs">
                    {catalog
                      .filter((item) => item.default_category !== "local")
                      .map((item) => (
                        <option key={`external-${item.type}`} value={item.type}>
                          {item.display_name}
                        </option>
                      ))}
                  </optgroup>
                </Select>
              </Field>

              <Field
                label="Base URL"
                htmlFor="connection-url"
                error={urlError}
                hint={catalogSpec?.default_base_url ? "Preset applied — editable." : "Full endpoint URL."}
              >
                <Input
                  id="connection-url"
                  value={form.baseUrl}
                  onChange={(event) => updateForm("baseUrl", event.target.value)}
                  placeholder="http://127.0.0.1:11434"
                  className="font-mono text-xs"
                  spellCheck={false}
                />
              </Field>

              <Field label="Authentication method" htmlFor="connection-auth">
                <Select
                  id="connection-auth"
                  value={form.authMethod}
                  onChange={(event) => updateForm("authMethod", event.target.value as AuthMethod)}
                >
                  <option value="bearer">API key — Bearer token</option>
                  <option value="header">API key — custom header</option>
                  <option value="none">No authentication</option>
                </Select>
              </Field>

              <Field label="API format">
                <div className="input flex items-center justify-between gap-2 bg-elevated/30">
                  <span className="truncate text-xs text-muted">
                    {catalogSpec?.api_format ?? "Determined by the provider adapter"}
                  </span>
                  <Lock className="h-3.5 w-3.5 shrink-0 text-muted/70" />
                </div>
              </Field>

              {form.authMethod === "header" ? (
                <Field label="API key header" htmlFor="connection-key-header" hint="Header name used to send the credential.">
                  <Input
                    id="connection-key-header"
                    value={form.apiKeyHeader}
                    onChange={(event) => updateForm("apiKeyHeader", event.target.value)}
                    placeholder="x-api-key"
                    className="font-mono text-xs"
                  />
                </Field>
              ) : null}

              {form.authMethod !== "none" ? (
                <div className={cn(form.authMethod === "header" ? "sm:col-span-2" : "")}>
                  <Field
                    label="API key"
                    htmlFor="connection-key"
                    hint={
                      editing
                        ? editing.api_key_set
                          ? `A key is stored (${editing.api_key_preview ?? "hidden"}). Leave blank to keep it, or type a new key to replace it.`
                          : "No key stored yet."
                        : "Encrypted at rest with the workspace key; never returned to the browser."
                    }
                  >
                    <div className="relative">
                      <Input
                        id="connection-key"
                        type={showKey ? "text" : "password"}
                        value={form.apiKey}
                        onChange={(event) => updateForm("apiKey", event.target.value)}
                        placeholder={editing?.api_key_set ? "Leave blank to keep the stored key" : "sk-…"}
                        autoComplete="off"
                        className="pr-11 font-mono text-xs"
                      />
                      <button
                        type="button"
                        onClick={() => setShowKey((current) => !current)}
                        className="absolute right-2 top-1/2 -translate-y-1/2 rounded-md p-1.5 text-muted hover:text-ink"
                        aria-label={showKey ? "Hide key" : "Show key"}
                      >
                        {showKey ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                      </button>
                    </div>
                  </Field>
                </div>
              ) : null}
            </div>

            <div className="space-y-2">
              <Toggle
                checked={form.isEnabled}
                onChange={(value) => updateForm("isEnabled", value)}
                label="Enable this connection"
                description="Disabled connections and their models are hidden from chat."
              />
              <Toggle
                checked={form.isDefault}
                onChange={(value) => updateForm("isDefault", value)}
                label="Use as default provider"
                description="Fallback when a model ID is not found in the registry."
              />
            </div>

            <div className="overflow-hidden rounded-xl border border-line/60">
              <button
                type="button"
                onClick={() => setShowAdvanced((current) => !current)}
                className="flex w-full items-center justify-between gap-3 bg-bg/40 px-4 py-3 text-left"
                aria-expanded={showAdvanced}
              >
                <span>
                  <span className="block text-sm font-medium text-ink">Advanced settings</span>
                  <span className="mt-0.5 block text-xs text-muted">
                    {form.timeoutSeconds}s timeout · {form.maxRetries} retries · TLS{" "}
                    {form.verifyTls ? "verification on" : "verification off"}
                  </span>
                </span>
                <ChevronDown
                  className={cn("h-4 w-4 shrink-0 text-muted transition", showAdvanced && "rotate-180")}
                />
              </button>

              {showAdvanced ? (
                <div className="space-y-4 border-t border-line/60 px-4 py-4">
                  <div className="grid gap-4 sm:grid-cols-3">
                    <Field label="Request timeout (s)" htmlFor="connection-timeout" hint="5–300">
                      <Input
                        id="connection-timeout"
                        type="number"
                        min={5}
                        max={300}
                        value={form.timeoutSeconds}
                        onChange={(event) => updateForm("timeoutSeconds", event.target.value)}
                      />
                    </Field>
                    <Field label="Connection timeout (s)" htmlFor="connection-connect-timeout" hint="1–60">
                      <Input
                        id="connection-connect-timeout"
                        type="number"
                        min={1}
                        max={60}
                        value={form.connectTimeoutSeconds}
                        onChange={(event) => updateForm("connectTimeoutSeconds", event.target.value)}
                      />
                    </Field>
                    <Field label="Maximum retries" htmlFor="connection-retries" hint="0–5">
                      <Input
                        id="connection-retries"
                        type="number"
                        min={0}
                        max={5}
                        value={form.maxRetries}
                        onChange={(event) => updateForm("maxRetries", event.target.value)}
                      />
                    </Field>
                  </div>

                  {catalogSpec?.supports_custom_paths ? (
                    <Field
                      label="Model discovery path"
                      htmlFor="connection-models-path"
                      hint="Defaults to /models. Must be a path, not a full URL."
                    >
                      <Input
                        id="connection-models-path"
                        value={form.modelsPath}
                        onChange={(event) => updateForm("modelsPath", event.target.value)}
                        placeholder="/models"
                        className="font-mono text-xs"
                      />
                    </Field>
                  ) : null}

                  <div>
                    <div className="mb-2 flex items-center justify-between">
                      <span className="label !mb-0">Custom HTTP headers</span>
                      <Button
                        size="sm"
                        variant="ghost"
                        icon={<Plus className="h-3.5 w-3.5" />}
                        disabled={form.headers.length >= 10}
                        onClick={() => updateForm("headers", [...form.headers, emptyHeader()])}
                      >
                        Add header
                      </Button>
                    </div>
                    {form.headers.length === 0 ? (
                      <p className="rounded-lg border border-dashed border-line/60 px-3 py-3 text-xs text-muted">
                        No custom headers. Add them for gateways that require extra routing or
                        attribution headers.
                      </p>
                    ) : (
                      <div className="space-y-2">
                        {form.headers.map((header, index) => (
                          <div key={header.key} className="flex items-center gap-2">
                            <Input
                              aria-label={`Header ${index + 1} name`}
                              value={header.name}
                              onChange={(event) =>
                                updateForm(
                                  "headers",
                                  form.headers.map((row) =>
                                    row.key === header.key ? { ...row, name: event.target.value } : row,
                                  ),
                                )
                              }
                              placeholder="Header name"
                              className="font-mono text-xs"
                            />
                            <Input
                              aria-label={`Header ${index + 1} value`}
                              value={header.value}
                              onChange={(event) =>
                                updateForm(
                                  "headers",
                                  form.headers.map((row) =>
                                    row.key === header.key ? { ...row, value: event.target.value } : row,
                                  ),
                                )
                              }
                              placeholder={editing ? "Value hidden — re-enter" : "Value"}
                              className="font-mono text-xs"
                            />
                            <button
                              type="button"
                              onClick={() =>
                                updateForm(
                                  "headers",
                                  form.headers.filter((row) => row.key !== header.key),
                                )
                              }
                              className="rounded-lg p-2 text-muted transition hover:bg-rose-500/10 hover:text-rose-400"
                              aria-label={`Remove header ${index + 1}`}
                            >
                              <X className="h-4 w-4" />
                            </button>
                          </div>
                        ))}
                      </div>
                    )}
                    {editing && form.headers.length > 0 ? (
                      <p className="mt-2 text-[11px] text-amber-400/90">
                        Stored header values are never returned by the API. Re-enter a value to
                        keep a header; headers left empty are removed on save.
                      </p>
                    ) : null}
                  </div>

                  <Toggle
                    checked={form.verifyTls}
                    onChange={(value) => updateForm("verifyTls", value)}
                    label="Verify TLS certificates"
                    description="Keep this on. Disable only for a local endpoint with a self-signed certificate."
                  />

                  {!form.verifyTls ? (
                    <Alert tone="warning" title="TLS verification disabled">
                      Requests to this endpoint will not validate certificates. Only use this for
                      a trusted local server.
                    </Alert>
                  ) : null}
                </div>
              ) : null}
            </div>
          </div>
        ) : null}
      </Modal>

      {/* Discovery dialog */}
      <Modal
        open={discoverTarget !== null}
        onClose={() => {
          setDiscoverTarget(null);
          setModels(null);
        }}
        title={`Models · ${discoverTarget?.display_name || discoverTarget?.name || ""}`}
        description="Exact model IDs reported by the provider. Toggling a model updates the unified SARA registry immediately."
        wide
        footer={
          <>
            <Button variant="ghost" onClick={() => setDiscoverTarget(null)}>
              Close
            </Button>
            {isAdmin && models && models.length > 0 ? (
              <Button
                variant="outline"
                loading={verifyingModels}
                disabled={actionKey === `discover:${discoverTarget?.name}`}
                onClick={() => void verifyModelAvailability()}
                icon={<Zap className="h-4 w-4" />}
              >
                Verify availability
              </Button>
            ) : null}
            {isAdmin ? (
              <Button
                loading={actionKey === `discover:${discoverTarget?.name}`}
                onClick={() => void runDiscovery()}
                icon={<RefreshCw className="h-4 w-4" />}
              >
                Discover models
              </Button>
            ) : null}
          </>
        }
      >
        {modelsError ? (
          <Alert tone="error" title="Model request failed">
            {modelsError}
          </Alert>
        ) : null}

        {modelsLoading ? (
          <div className="space-y-2">
            {[0, 1, 2].map((index) => (
              <div key={index} className="h-14 animate-pulse rounded-xl border border-line/60 bg-surface/40" />
            ))}
          </div>
        ) : models && models.length > 0 ? (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
              <Badge tone="cyan">{discoverTarget?.provider_type}</Badge>
              <span>
                {models.filter((model) => model.is_enabled).length} of {models.length} enabled
              </span>
              <span>·</span>
              <span className="text-emerald-400">{availableCount} available</span>
              <span className="text-amber-400">{unverifiedCount} unverified</span>
              {unavailableCount ? (
                <span className="text-rose-400">{unavailableCount} unavailable</span>
              ) : null}
              {discoverTarget?.last_success_at ? (
                <span>· last success {formatRelative(discoverTarget.last_success_at)}</span>
              ) : null}
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              {(["all", "available", "unverified", "unavailable"] as const).map((value) => (
                <button
                  key={value}
                  type="button"
                  onClick={() => setModelFilter(value)}
                  className={cn(
                    "rounded-full border px-2.5 py-1 text-[11px] capitalize transition",
                    modelFilter === value
                      ? "border-accent/50 bg-accent/15 text-ink"
                      : "border-line/60 text-muted hover:text-ink",
                  )}
                >
                  {value}
                </button>
              ))}
            </div>
            <div className="max-h-[50vh] divide-y divide-line/50 overflow-y-auto rounded-xl border border-line/60">
              {visibleModels.length === 0 ? (
                <p className="px-4 py-6 text-center text-xs text-muted">
                  No {modelFilter} models. Switch the filter to see the rest.
                </p>
              ) : null}
              {visibleModels.map((model) => {
                const capabilities = model.capabilities ?? {};
                const verified = capabilities.source === "provider";
                return (
                  <div key={model.id} className="flex items-start justify-between gap-3 px-4 py-3">
                    <div className="min-w-0">
                      <p className="truncate font-mono text-xs text-ink" title={model.model_id}>
                        {model.model_id}
                      </p>
                      <p className="mt-0.5 truncate text-[11px] text-muted">
                        {model.display_name}
                        {model.context_length ? ` · ${model.context_length.toLocaleString()} ctx` : ""}
                      </p>
                      <div className="mt-1.5 flex flex-wrap items-center gap-1">
                        <Badge
                          tone={
                            model.verification_status === "available"
                              ? "green"
                              : model.verification_status === "unavailable"
                                ? "red"
                                : "amber"
                          }
                        >
                          {model.verification_status || "unverified"}
                        </Badge>
                        {verified && capabilities.vision ? <span className="chip">vision</span> : null}
                        {verified && capabilities.tools ? <span className="chip">tools</span> : null}
                        {verified && capabilities.reasoning ? <span className="chip">reasoning</span> : null}
                        {verified && capabilities.embeddings ? <span className="chip">embeddings</span> : null}
                        {model.is_enabled ? null : (
                          <span className="chip !border-amber-500/30 !text-amber-400">disabled</span>
                        )}
                        {model.verification_status === "unavailable" && model.is_enabled ? (
                          <span className="chip !border-rose-500/30 !text-rose-400">hidden from chat</span>
                        ) : null}
                      </div>
                      {model.verification_message ? (
                        <p className="mt-1 line-clamp-2 text-[10px] text-muted/80">
                          {model.verification_message}
                        </p>
                      ) : null}
                    </div>
                    {isAdmin ? (
                      <button
                        type="button"
                        role="switch"
                        aria-checked={model.is_enabled}
                        aria-label={`Enable ${model.model_id}`}
                        disabled={togglingModel === model.id}
                        onClick={() => void toggleModel(model)}
                        className={cn(
                          "relative mt-1 h-5 w-9 shrink-0 rounded-full border transition disabled:opacity-50",
                          model.is_enabled ? "border-accent/60 bg-accent/80" : "border-line/80 bg-elevated",
                        )}
                      >
                        <span
                          className={cn(
                            "absolute top-0.5 h-3.5 w-3.5 rounded-full bg-white shadow transition-all",
                            model.is_enabled ? "left-[18px]" : "left-0.5",
                          )}
                        />
                      </button>
                    ) : null}
                  </div>
                );
              })}
            </div>
            <p className="text-[11px] text-muted/80">
              “Available” means this key completed a real request, not merely that the endpoint
              listed the model. NVIDIA's API exposes no price or free-tier data, so availability is
              the only truthful filter; unavailable models are kept for reference but hidden from
              chat. Capability chips appear only when the provider declares them.
            </p>
          </div>
        ) : models ? (
          <EmptyState
            icon={<Sparkles className="h-5 w-5" />}
            title="No models discovered yet"
            description="Run discovery to ask the provider for its current model list. Model IDs are stored exactly as returned."
            action={
              isAdmin ? (
                <Button
                  loading={actionKey === `discover:${discoverTarget?.name}`}
                  onClick={() => void runDiscovery()}
                  icon={<RefreshCw className="h-4 w-4" />}
                >
                  Discover models
                </Button>
              ) : undefined
            }
          />
        ) : null}
      </Modal>

      {/* Delete dialog */}
      <Modal
        open={deleteTarget !== null}
        onClose={() => setDeleteTarget(null)}
        title="Delete connection"
        description={`Remove “${deleteTarget?.display_name || deleteTarget?.name || ""}” from SARA?`}
        footer={
          <>
            <Button variant="ghost" onClick={() => setDeleteTarget(null)}>
              Cancel
            </Button>
            <Button
              variant="danger"
              loading={actionKey === `delete:${deleteTarget?.name}`}
              onClick={() => void removeConnection()}
            >
              Delete connection
            </Button>
          </>
        }
      >
        <div className="space-y-3 text-sm text-muted">
          <p>
            The encrypted credential and every model discovered from this endpoint are deleted.
            Chats already in this browser are not affected.
          </p>
          <div className="flex items-start gap-2 rounded-xl border border-rose-500/20 bg-rose-500/5 px-3 py-2 text-xs text-rose-300">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
            Models served only by this connection will disappear from the chat model selector.
          </div>
        </div>
      </Modal>
    </div>
  );
}

function ConnectionSection({
  title,
  description,
  providers,
  isAdmin,
  busyKey,
  onAdd,
  onTest,
  onDiscover,
  onEdit,
  onDelete,
  onToggle,
}: {
  title: string;
  description: string;
  providers: Provider[];
  isAdmin: boolean;
  busyKey: string | null;
  onAdd: () => void;
  onTest: (provider: Provider) => void;
  onDiscover: (provider: Provider) => void;
  onEdit: (provider: Provider) => void;
  onDelete: (provider: Provider) => void;
  onToggle: (provider: Provider) => void;
}) {
  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 className="flex items-center gap-2 text-sm font-semibold text-ink">
            {title === "Local connections" ? (
              <Server className="h-4 w-4 text-accent2" />
            ) : (
              <Cloud className="h-4 w-4 text-accent" />
            )}
            {title}
            <span className="rounded-full border border-line/60 px-2 py-0.5 text-[10px] text-muted">
              {providers.length}
            </span>
          </h2>
          <p className="mt-0.5 text-xs text-muted">{description}</p>
        </div>
        {isAdmin ? (
          <Button size="sm" variant="ghost" icon={<Plus className="h-3.5 w-3.5" />} onClick={onAdd}>
            Add
          </Button>
        ) : null}
      </div>

      {providers.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-line/60 px-4 py-6 text-center text-xs text-muted">
          No {title === "Local connections" ? "local" : "external"} connections configured.
        </div>
      ) : (
        <div className="grid gap-3 lg:grid-cols-2">
          {providers.map((provider) => (
            <ConnectionCard
              key={provider.id}
              provider={provider}
              isAdmin={isAdmin}
              busyKey={busyKey}
              onTest={onTest}
              onDiscover={onDiscover}
              onEdit={onEdit}
              onDelete={onDelete}
              onToggle={onToggle}
            />
          ))}
        </div>
      )}
    </section>
  );
}

function ConnectionCard({
  provider,
  isAdmin,
  busyKey,
  onTest,
  onDiscover,
  onEdit,
  onDelete,
  onToggle,
}: {
  provider: Provider;
  isAdmin: boolean;
  busyKey: string | null;
  onTest: (provider: Provider) => void;
  onDiscover: (provider: Provider) => void;
  onEdit: (provider: Provider) => void;
  onDelete: (provider: Provider) => void;
  onToggle: (provider: Provider) => void;
}) {
  const health = healthOf(provider);
  const busy = busyKey?.endsWith(`:${provider.name}`) ?? false;
  const testing = busyKey === `test:${provider.name}:plain`;
  const discoveryBusy = busyKey === `discover:${provider.name}`;

  return (
    <article
      className={cn(
        "card flex flex-col gap-4 p-4 transition sm:p-5",
        !provider.is_enabled && "opacity-80",
      )}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <div
            className={cn(
              "flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border",
              provider.category === "local"
                ? "border-accent2/25 bg-accent2/10 text-accent2"
                : "border-accent/25 bg-accent/10 text-accent",
            )}
          >
            {provider.category === "local" ? (
              <Server className="h-4 w-4" />
            ) : (
              <Cloud className="h-4 w-4" />
            )}
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5">
              <h3 className="truncate text-sm font-semibold text-ink">
                {provider.display_name || provider.name}
              </h3>
              <Badge tone={provider.is_enabled ? "green" : "slate"}>
                {provider.is_enabled ? "enabled" : "disabled"}
              </Badge>
              {provider.is_default ? <Badge tone="violet">default</Badge> : null}
            </div>
            <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-muted">
              <span className="uppercase tracking-wider">{provider.provider_type}</span>
              <span>·</span>
              <span>{provider.category === "local" ? "Local" : "External"}</span>
              <span>·</span>
              <span>{provider.api_format || "adapter"}</span>
            </p>
          </div>
        </div>

        <span
          className={cn(
            "inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2 py-1 text-[10px] font-medium",
            health.tone === "ok"
              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-400"
              : health.tone === "down"
                ? "border-rose-500/30 bg-rose-500/10 text-rose-400"
                : "border-line/60 bg-elevated/60 text-muted",
          )}
          title={provider.last_test_message ?? "No test recorded"}
        >
          <span
            className={cn(
              "h-1.5 w-1.5 rounded-full",
              health.tone === "ok"
                ? "bg-emerald-400"
                : health.tone === "down"
                  ? "bg-rose-400"
                  : "bg-muted",
            )}
          />
          {health.label}
        </span>
      </div>

      <div className="min-w-0 rounded-xl border border-line/50 bg-bg/40 px-3 py-2">
        <p className="truncate font-mono text-[11px] text-muted" title={provider.base_url ?? ""}>
          {provider.base_url ?? "adapter default endpoint"}
        </p>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-muted/90">
          <span className="inline-flex items-center gap-1">
            <Sparkles className="h-3 w-3" />
            {provider.model_count ?? 0} models
          </span>
          <span className="inline-flex items-center gap-1">
            <KeyRound className="h-3 w-3" />
            {provider.api_key_set
              ? `key ${provider.api_key_preview ?? "stored"}`
              : provider.requires_api_key
                ? "no key"
                : "no key needed"}
          </span>
          <span className="inline-flex items-center gap-1">
            <CheckCircle2 className="h-3 w-3" />
            {provider.last_success_at
              ? `last success ${formatRelative(provider.last_success_at)}`
              : "no successful test yet"}
          </span>
          {provider.last_tested_at ? (
            <span className="inline-flex items-center gap-1">
              <Zap className="h-3 w-3" />
              tested {formatRelative(provider.last_tested_at)}
            </span>
          ) : null}
        </div>
      </div>

      {provider.last_test_ok === false && provider.last_test_message ? (
        <div className="flex items-start gap-2 rounded-lg border border-rose-500/20 bg-rose-500/5 px-3 py-2 text-[11px] leading-relaxed text-rose-300">
          <WifiOff className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span className="line-clamp-3">{provider.last_test_message}</span>
        </div>
      ) : null}

      {provider.credential_error ? (
        <div className="flex items-start gap-2 rounded-lg border border-amber-500/25 bg-amber-500/5 px-3 py-2 text-[11px] text-amber-300">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>{provider.credential_error}</span>
        </div>
      ) : null}

      {isAdmin ? (
        <div className="mt-auto flex flex-wrap items-center gap-1.5">
          <Button
            size="sm"
            variant="outline"
            loading={testing}
            disabled={busy}
            onClick={() => onTest(provider)}
            icon={<Zap className="h-3.5 w-3.5" />}
          >
            Test
          </Button>
          <Button
            size="sm"
            variant="outline"
            loading={discoveryBusy}
            disabled={busy || !provider.supports_model_discovery}
            onClick={() => onDiscover(provider)}
            icon={<RefreshCw className="h-3.5 w-3.5" />}
          >
            Discover models
          </Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => onEdit(provider)}>
            Edit
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={busy}
            onClick={() => onToggle(provider)}
            title={provider.is_enabled ? "Disable connection" : "Enable connection"}
          >
            {provider.is_enabled ? "Disable" : "Enable"}
          </Button>
          <button
            type="button"
            disabled={busy}
            onClick={() => onDelete(provider)}
            className="ml-auto rounded-lg p-2 text-muted/80 transition hover:bg-rose-500/10 hover:text-rose-400 disabled:opacity-40"
            aria-label={`Delete ${provider.display_name || provider.name}`}
            title="Delete connection"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        </div>
      ) : (
        <div className="mt-auto flex items-center gap-1 text-[11px] text-muted/70">
          <Lock className="h-3 w-3" />
          Managed by an administrator
        </div>
      )}
    </article>
  );
}
