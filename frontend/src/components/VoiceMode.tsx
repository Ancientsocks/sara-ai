import { useEffect } from "react";

import type { RealtimeVoice } from "../lib/realtimeVoice";
import { availableVoices } from "../lib/speech";

interface VoiceModeProps {
  voice: RealtimeVoice;
  onClose: () => void;
  onEnd: () => void;
}

const LABELS: Record<string, string> = {
  idle: "Ready",
  listening: "Listening",
  thinking: "Thinking",
  speaking: "Speaking",
  muted: "Muted",
};

export function VoiceMode({ voice, onClose, onEnd }: VoiceModeProps) {
  useEffect(() => {
    if (!voice.active) onEnd();
  }, [voice.active, onEnd]);

  const phase = voice.phase;
  const listening = phase === "listening";
  const thinking = phase === "thinking";
  const speaking = phase === "speaking";

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-[radial-gradient(circle_at_50%_40%,#1a1033_0%,#0b0b12_60%)] text-white">
      <header className="flex items-center justify-between px-6 py-4">
        <span className="text-xs uppercase tracking-[0.2em] text-white/50">SARA voice mode</span>
        <button
          type="button"
          onClick={onClose}
          className="rounded-full px-3 py-1.5 text-sm text-white/70 transition hover:bg-white/10"
        >
          Close
        </button>
      </header>

      <main className="flex flex-1 flex-col items-center justify-center gap-8 px-6">
        <div className="relative flex h-64 w-64 items-center justify-center">
          <div
            className={`absolute inset-0 rounded-full bg-fuchsia-500/20 blur-2xl transition-transform duration-300 ${
              speaking ? "scale-125" : listening ? "scale-100" : "scale-90"
            }`}
          />
          <div
            className={`absolute inset-6 rounded-full border border-white/10 transition-transform duration-150 ${
              listening ? "animate-ping" : ""
            }`}
            style={{ transform: `scale(${1 + voice.level * 0.35})` }}
          />
          <div
            className="relative flex h-40 w-40 items-center justify-center rounded-full bg-gradient-to-br from-fuchsia-500 to-violet-600 shadow-[0_0_60px_rgba(168,85,247,0.45)]"
            style={{ transform: `scale(${1 + voice.level * 0.18})` }}
          >
            <span className="text-2xl font-semibold tracking-wide">SARA</span>
          </div>
        </div>

        <div className="flex flex-col items-center gap-2">
          <span className="text-lg font-medium">{LABELS[phase] ?? "Ready"}</span>
          <span className="text-sm text-white/50">
            {listening && "Speak naturally — SARA will reply when you pause."}
            {thinking && "Working on it…"}
            {speaking && "Start talking to interrupt, or tap Stop."}
            {phase === "muted" && "Microphone muted."}
          </span>
        </div>

        <div className="flex items-center gap-4">
          {speaking ? (
            <button
              type="button"
              onClick={voice.interrupt}
              className="rounded-full bg-white/15 px-5 py-3 text-sm font-medium transition hover:bg-white/25"
            >
              Stop talking
            </button>
          ) : null}
          <button
            type="button"
            onClick={voice.toggleMute}
            className={`rounded-full p-4 transition ${
              voice.muted ? "bg-rose-500/80" : "bg-white/10 hover:bg-white/20"
            }`}
            aria-label={voice.muted ? "Unmute microphone" : "Mute microphone"}
          >
            <svg viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="currentColor" strokeWidth="2">
              {voice.muted ? (
                <path d="M1 1l22 22M9 9v3a3 3 0 0 0 5.12 2.12M15 9.34V4a3 3 0 0 0-5.94-.6M17 16.95A7 7 0 0 1 5 12m14 0a7 7 0 0 1-.11 1.23M12 19v4m-4 0h8" />
              ) : (
                <>
                  <path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z" />
                  <path d="M19 10v2a7 7 0 0 1-14 0v-2M12 19v4M8 23h8" />
                </>
              )}
            </svg>
          </button>
          <button
            type="button"
            onClick={() => {
              voice.stop();
              onEnd();
            }}
            className="rounded-full bg-rose-600 px-6 py-3 text-sm font-medium transition hover:bg-rose-500"
          >
            End conversation
          </button>
        </div>

        <div className="w-full max-w-2xl space-y-3">
          {voice.transcript ? (
            <div className="rounded-2xl bg-white/5 px-4 py-3 text-sm text-white/80">
              <span className="text-white/40">You: </span>
              {voice.transcript}
            </div>
          ) : null}
          {voice.replyText ? (
            <div className="rounded-2xl bg-white/5 px-4 py-3 text-sm text-white/80">
              <span className="text-white/40">SARA: </span>
              {voice.replyText}
            </div>
          ) : null}
        </div>

        <div className="flex items-center gap-2 text-sm text-white/50">
          <span>Voice</span>
          <select
            value={voice.voiceName}
            onChange={(event) => voice.setVoiceName(event.target.value)}
            className="rounded-lg bg-white/10 px-2 py-1 text-white"
          >
            <option value="">Auto (female)</option>
            {availableVoices().map((option) => (
              <option key={option.name} value={option.name}>
                {option.name} ({option.lang})
              </option>
            ))}
          </select>
        </div>
      </main>
    </div>
  );
}
