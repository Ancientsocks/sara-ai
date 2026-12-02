import { create } from "zustand";
import { persist } from "zustand/middleware";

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

export const usePrefs = create<PrefsState>()(
  persist(
    (set) => ({
      systemPrompt: DEFAULT_SYSTEM_PROMPT,
      temperature: 0.7,
      maxTokens: null,
      streaming: true,
      setSystemPrompt: (systemPrompt) => set({ systemPrompt }),
      setTemperature: (temperature) => set({ temperature }),
      setMaxTokens: (maxTokens) => set({ maxTokens }),
      setStreaming: (streaming) => set({ streaming }),
    }),
    { name: "sara.prefs.v1" },
  ),
);
