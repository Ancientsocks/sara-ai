import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import {
  AlertTriangle,
  ChevronDown,
  Cpu,
  RefreshCw,
  Search,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../lib/api";
import { formatTokens, truncate } from "../lib/format";
import type { ModelInfo, ModelListResponse } from "../lib/types";
import { cn } from "./ui";

interface ModelPickerProps {
  value: string | null;
  onChange: (model: ModelInfo | null) => void;
  disabled?: boolean;
  align?: "left" | "right";
}

export function ModelPicker({ value, onChange, disabled, align = "left" }: ModelPickerProps) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const containerRef = useRef<HTMLDivElement>(null);

  const modelsQuery = useQuery({
    queryKey: ["models"],
    queryFn: () => api<ModelListResponse>("/api/models"),
    staleTime: 15_000,
  });

  const models = modelsQuery.data?.models ?? [];
  const selected = models.find((model) => model.id === value) ?? null;

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      if (!containerRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const grouped = useMemo(() => {
    const term = search.trim().toLowerCase();
    const filtered = term
      ? models.filter(
          (model) =>
            model.id.toLowerCase().includes(term) ||
            model.display_name.toLowerCase().includes(term) ||
            model.provider.toLowerCase().includes(term),
        )
      : models;
    const groups = new Map<string, ModelInfo[]>();
    for (const model of filtered) {
      const list = groups.get(model.provider) ?? [];
      list.push(model);
      groups.set(model.provider, list);
    }
    // Keep the server order: the best model comes first inside its provider.
    return Array.from(groups.entries());
  }, [models, search]);

  const unavailable = Boolean(value) && modelsQuery.isSuccess && !selected;
  const label = selected
    ? selected.display_name || selected.id
    : value
      ? value
      : "Select model";

  return (
    <div className="relative" ref={containerRef}>
      <button
        type="button"
        disabled={disabled}
        onClick={() => setOpen((current) => !current)}
        className={cn(
          "flex w-full min-w-0 max-w-full items-center gap-2 rounded-xl border border-line/70 bg-surface/70 px-2.5 py-2 text-left text-sm transition hover:bg-elevated/70 disabled:opacity-50 sm:w-auto sm:max-w-[20rem] sm:px-3",
          unavailable && "border-amber-500/50",
        )}
        aria-haspopup="listbox"
        aria-expanded={open}
      >
        <Cpu className="h-4 w-4 shrink-0 text-accent" />
        <span className="min-w-0">
          <span className="block truncate font-medium text-ink">{label}</span>
          <span className="block truncate text-[11px] text-muted">
            {selected ? selected.provider : unavailable ? "unavailable" : "choose a model"}
          </span>
        </span>
        <ChevronDown className={cn("ml-auto h-4 w-4 shrink-0 text-muted transition", open && "rotate-180")} />
      </button>

      {open ? (
        <div
          className={cn(
            "absolute z-40 mt-2 w-[22rem] max-w-[calc(100vw-2rem)] overflow-hidden rounded-2xl border border-line/70 bg-surface shadow-panel animate-rise",
            align === "right" ? "right-0" : "left-0",
          )}
          role="listbox"
        >
          <div className="flex items-center gap-2 border-b border-line/60 p-2">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted" />
              <input
                autoFocus
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Search models or providers"
                className="input !py-2 pl-8 text-xs"
              />
            </div>
            <button
              type="button"
              onClick={() => void modelsQuery.refetch()}
              className="rounded-lg border border-line/70 p-2 text-muted transition hover:bg-elevated hover:text-ink"
              aria-label="Refresh model list"
              title="Refresh model list"
            >
              <RefreshCw className={cn("h-3.5 w-3.5", modelsQuery.isFetching && "animate-spin")} />
            </button>
          </div>

          <div className="max-h-80 overflow-y-auto p-1.5">
            {modelsQuery.isPending ? (
              <p className="px-3 py-6 text-center text-xs text-muted">Loading models…</p>
            ) : modelsQuery.isError ? (
              <div className="px-3 py-5 text-center text-xs text-rose-400">
                Could not load models.
                <button
                  type="button"
                  className="ml-1 underline"
                  onClick={() => void modelsQuery.refetch()}
                >
                  Retry
                </button>
              </div>
            ) : grouped.length === 0 ? (
              <div className="px-3 py-6 text-center text-xs text-muted">
                {models.length === 0 ? (
                  <>
                    No models discovered yet.{" "}
                    <Link
                      to="/providers"
                      onClick={() => setOpen(false)}
                      className="text-accent2 underline"
                    >
                      Discover models
                    </Link>
                  </>
                ) : (
                  "No models match your search."
                )}
              </div>
            ) : (
              grouped.map(([provider, items]) => (
                <div key={provider} className="mb-1">
                  <p className="px-2.5 py-1.5 text-[10px] font-semibold uppercase tracking-widest text-muted/80">
                    {provider}
                  </p>
                  {items.map((model) => (
                    <button
                      key={`${model.provider}:${model.id}`}
                      type="button"
                      role="option"
                      aria-selected={model.id === value}
                      onClick={() => {
                        onChange(model);
                        setOpen(false);
                      }}
                      className={clsx(
                        "flex w-full items-center justify-between gap-3 rounded-lg px-2.5 py-2 text-left transition hover:bg-elevated/80",
                        model.id === value && "bg-elevated",
                      )}
                    >
                      <span className="min-w-0">
                        <span className="block truncate text-sm text-ink">
                          {model.display_name || model.id}
                        </span>
                        <span className="block truncate font-mono text-[10px] text-muted">
                          {model.id}
                        </span>
                      </span>
                      <span className="flex shrink-0 items-center gap-1">
                        {model.is_recommended ? (
                          <span className="chip !border-accent/40 !px-1.5 !py-0 text-[10px] !text-accent">
                            Best
                          </span>
                        ) : null}
                        {model.verification_status === "unverified" ? (
                          <span className="chip !px-1.5 !py-0 text-[10px] !border-amber-500/30 !text-amber-400">
                            unverified
                          </span>
                        ) : null}
                        {model.capabilities?.vision ? (
                          <span className="chip !px-1.5 !py-0 text-[10px]">vision</span>
                        ) : null}
                        {model.context_length ? (
                          <span className="text-[10px] text-muted">
                            {formatTokens(model.context_length)}
                          </span>
                        ) : null}
                      </span>
                    </button>
                  ))}
                </div>
              ))
            )}
          </div>

          {unavailable ? (
            <div className="flex items-start gap-2 border-t border-amber-500/20 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-300">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>
                “{truncate(value ?? "", 40)}” is no longer offered by any provider. Pick
                another model before sending.
              </span>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
