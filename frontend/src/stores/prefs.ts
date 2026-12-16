import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";

interface PrefsState {
  systemPrompt: string;
  temperature: number;
  maxTokens: number | null;
  streaming: boolean;
  setSystemPrompt: (value: string) => void;
  setTemperature: (value: number) => void;
  setMaxTokens: (value: number | null) => void;
  setStreaming: (value: boolean) => void;
}

export const DEFAULT_SYSTEM_PROMPT =
  "You are SARA, a helpful, concise AI assistant. Use Markdown for structure and code blocks with language tags for code.";

const DEFAULTS = {
  systemPrompt: DEFAULT_SYSTEM_PROMPT,
  temperature: 0.7,
  maxTokens: null,
  streaming: true,
};

// Preferences are stored per account. The owner id is switched by App.tsx
// whenever the signed-in account changes, so two accounts in the same browser
// never share settings.
let prefsOwner = "anonymous";

const ownerStorage = createJSONStorage<PrefsState>(() => ({
  getItem: (name: string) => localStorage.getItem(`${name}.${prefsOwner}`),
  setItem: (name: string, value: string) =>
    localStorage.setItem(`${name}.${prefsOwner}`, value),
  removeItem: (name: string) => localStorage.removeItem(`${name}.${prefsOwner}`),
}));

export const usePrefs = create<PrefsState>()(
  persist(
    (set) => ({
      ...DEFAULTS,
      setSystemPrompt: (systemPrompt) => set({ systemPrompt }),
      setTemperature: (temperature) => set({ temperature }),
      setMaxTokens: (maxTokens) => set({ maxTokens }),
      setStreaming: (streaming) => set({ streaming }),
    }),
    { name: "sara.prefs.v1", storage: ownerStorage },
  ),
);

function loadOwnerPrefs(owner: string) {
  try {
    const raw = localStorage.getItem(`sara.prefs.v1.${owner}`);
    if (!raw) return { ...DEFAULTS };
    const saved = JSON.parse(raw)?.state ?? {};
    return {
      systemPrompt:
        typeof saved.systemPrompt === "string" ? saved.systemPrompt : DEFAULT_SYSTEM_PROMPT,
      temperature: typeof saved.temperature === "number" ? saved.temperature : 0.7,
      maxTokens: typeof saved.maxTokens === "number" ? saved.maxTokens : null,
      streaming: typeof saved.streaming === "boolean" ? saved.streaming : true,
    };
  } catch {
    return { ...DEFAULTS };
  }
}

export function setPrefsOwner(userId: string | null) {
  const next = userId ?? "anonymous";
  if (next === prefsOwner) return;
  prefsOwner = next;
  // Load the new account's saved values before writing anything, so switching
  // accounts never overwrites saved preferences with defaults.
  usePrefs.setState(loadOwnerPrefs(next));
}
