import { useEffect, useState } from "react";
import { Mic, MicOff, PhoneOff, Send, Square } from "lucide-react";

import type { LiveStatus, LiveVoice } from "../lib/liveVoice";
import type { LiveVoiceModel } from "../lib/types";

interface LiveVoiceModeProps {
  live: LiveVoice;
  onClose: () => void;
  voiceModels?: LiveVoiceModel[];
  voiceModel?: string;
  onVoiceModelChange?: (model: string) => void;
  voiceBusy?: boolean;
}

const LABELS: Record<LiveStatus, string> = {
  idle: "Ready",
  connecting: "Connecting…",
  listening: "Listening",
  thinking: "Thinking…",
  speaking: "Speaking",
  interrupted: "Interrupted",
  reconnecting: "Reconnecting…",
  error: "Connection problem",
  disconnected: "Disconnected",
};

const HINTS: Record<LiveStatus, string> = {
  idle: "",
  connecting: "Opening the microphone and the voice model.",
  listening: "Speak naturally. SARA answers when you pause.",
  thinking: "SARA is working on an answer.",
  speaking: "Start talking at any time to interrupt her.",
  interrupted: "Go ahead — SARA is listening again.",
  reconnecting: "The connection dropped. Trying again…",
  error: "Read the message below, then start a new session.",
  disconnected: "The session ended. Start a new one.",
};

const DOT: Record<LiveStatus, string> = {
  idle: "bg-white/40",
  connecting: "bg-amber-400",
  listening: "bg-emerald-400",
  thinking: "bg-sky-400",
  speaking: "bg-fuchsia-400",
  interrupted: "bg-emerald-400",
  reconnecting: "bg-amber-400",
  error: "bg-rose-400",
  disconnected: "bg-white/40",
};

export function LiveVoiceMode({
  live,
  onClose,
  voiceModels = [],
  voiceModel = "",
  onVoiceModelChange,
  voiceBusy = false,
}: LiveVoiceModeProps) {
  const [draft, setDraft] = useState("");
  const level = live.status === "speaking" ? live.outputLevel : live.inputLevel;
  const speaking = live.status === "speaking";
  const listening = live.status === "listening" || live.status === "interrupted";

  useEffect(() => {
    if (!live.active) onClose();
  }, [live.active, onClose]);

  const send = () => {
    const text = draft.trim();
    if (!text) return;
    live.sendText(text);
    setDraft("");
  };

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-[radial-gradient(circle_at_50%_35%,#1a1033_0%,#0b0b12_65%)] text-white">
      <header className="flex items-center justify-between px-6 py-4">
        <div className="flex items-center gap-2">
          <span className={`h-2 w-2 rounded-full ${DOT[live.status]}`} />
          <span className="text-xs uppercase tracking-[0.2em] text-white/50">
            SARA voice
          </span>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded-full px-3 py-1.5 text-sm text-white/70 transition hover:bg-white/10"
        >
          Close
        </button>
      </header>

      <main className="flex flex-1 flex-col items-center justify-center gap-6 overflow-y-auto px-6 py-4">
        <div className="relative flex h-60 w-60 shrink-0 items-center justify-center">
          <div
            className={`absolute inset-0 rounded-full blur-2xl transition-transform duration-200 ${
              speaking ? "bg-fuchsia-500/30" : listening ? "bg-emerald-500/20" : "bg-white/10"
            }`}
            style={{ transform: `scale(${1 + level * 0.6})` }}
          />
          <div
            className={`absolute inset-6 rounded-full border transition-transform duration-150 ${
              listening ? "border-emerald-300/30" : "border-white/10"
            }`}
            style={{ transform: `scale(${1 + level * 0.35})` }}
          />
          <div
            className="relative flex h-40 w-40 items-center justify-center rounded-full bg-gradient-to-br from-fuchsia-500 to-violet-600 shadow-[0_0_60px_rgba(168,85,247,0.45)]"
            style={{ transform: `scale(${1 + level * 0.18})` }}
          >
            <span className="text-2xl font-semibold tracking-wide">SARA</span>
          </div>
        </div>

        <div className="flex flex-col items-center gap-1 text-center">
          <span className="text-lg font-medium">{LABELS[live.status]}</span>
          <span className="max-w-md text-sm text-white/50">{HINTS[live.status]}</span>
          {live.error ? (
            <span className="mt-1 max-w-md rounded-lg bg-rose-500/15 px-3 py-2 text-sm text-rose-200">
              {live.error}
            </span>
          ) : null}
        </div>

        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={live.toggleMute}
            aria-label={live.muted ? "Unmute microphone" : "Mute microphone"}
            title={live.muted ? "Unmute microphone" : "Mute microphone"}
            className={`rounded-full p-4 transition ${
              live.muted ? "bg-rose-500/80" : "bg-white/10 hover:bg-white/20"
            }`}
          >
            {live.muted ? <MicOff className="h-6 w-6" /> : <Mic className="h-6 w-6" />}
          </button>
          {speaking ? (
            <button
              type="button"
              onClick={live.stopAudio}
              className="flex items-center gap-2 rounded-full bg-white/15 px-5 py-3 text-sm font-medium transition hover:bg-white/25"
            >
              <Square className="h-4 w-4 fill-current" />
              Stop audio
            </button>
          ) : null}
          <button
            type="button"
            onClick={live.stop}
            className="flex items-center gap-2 rounded-full bg-rose-600 px-6 py-3 text-sm font-medium transition hover:bg-rose-500"
          >
            <PhoneOff className="h-4 w-4" />
            End
          </button>
        </div>

        <div className="w-full max-w-2xl space-y-2">
          {live.userText ? (
            <div className="rounded-2xl bg-white/5 px-4 py-3 text-sm text-white/80">
              <span className="text-white/40">You: </span>
              {live.userText}
            </div>
          ) : null}
          {live.assistantText ? (
            <div className="rounded-2xl bg-white/5 px-4 py-3 text-sm text-white/80">
              <span className="text-white/40">SARA: </span>
              {live.assistantText}
            </div>
          ) : null}
          {!live.userText && !live.assistantText && live.lastTurn ? (
            <>
              {live.lastTurn.user ? (
                <div className="rounded-2xl bg-white/5 px-4 py-3 text-sm text-white/60">
                  <span className="text-white/40">You: </span>
                  {live.lastTurn.user}
                </div>
              ) : null}
              {live.lastTurn.assistant ? (
                <div className="rounded-2xl bg-white/5 px-4 py-3 text-sm text-white/60">
                  <span className="text-white/40">SARA: </span>
                  {live.lastTurn.assistant}
                </div>
              ) : null}
            </>
          ) : null}
        </div>

        <div className="flex w-full max-w-2xl items-center gap-2 rounded-2xl border border-white/10 bg-white/5 px-3 py-2">
          <input
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                send();
              }
            }}
            placeholder="Type instead of speaking…"
            className="min-w-0 flex-1 bg-transparent px-1 py-1 text-sm text-white placeholder:text-white/30 focus:outline-none"
          />
          <button
            type="button"
            onClick={send}
            disabled={!draft.trim()}
            aria-label="Send typed message"
            className="rounded-full bg-white/10 p-2 transition hover:bg-white/20 disabled:opacity-30"
          >
            <Send className="h-4 w-4" />
          </button>
        </div>

        {voiceModels.length > 0 && onVoiceModelChange ? (
          <div className="flex w-full max-w-2xl flex-col gap-1.5">
            <label
              htmlFor="voice-model-select"
              className="text-[11px] uppercase tracking-wider text-white/40"
            >
              Voice model
            </label>
            <select
              id="voice-model-select"
              value={voiceModel}
              disabled={voiceBusy}
              onChange={(event) => {
                const next = event.target.value;
                if (next && next !== voiceModel) onVoiceModelChange(next);
              }}
              className="w-full rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-white focus:outline-none disabled:opacity-50"
            >
              {voiceModels.map((item) => (
                <option key={item.id} value={item.id} className="bg-[#0b0b12]">
                  {item.label}
                  {item.recommended ? " (Best)" : ""}
                </option>
              ))}
            </select>
          </div>
        ) : null}

        <p className="text-[11px] text-white/30">
          {live.model ? `${live.model} · voice ${live.voice || "auto"}` : "Gemini Live"}
        </p>
      </main>
    </div>
  );
}
