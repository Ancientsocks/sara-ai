/**
 * Live voice: real-time speech-to-speech with SARA.
 *
 * The browser streams 16 kHz PCM to the backend over a WebSocket. The backend
 * relays it to Gemini Live and relays 24 kHz PCM back. This hook owns the
 * microphone, the playback queue, the connection and the live transcript.
 *
 * Interruption is handled by the provider's voice activity detection: when the
 * user speaks, the server sends `interrupted`, and playback stops at once.
 */

import { useEffect, useRef, useState } from "react";

import { api } from "./api";

/** Worklet source, inlined as a Blob URL (see openCapture). */
const CAPTURE_WORKLET_SOURCE = `
class SaraPcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.chunk = new Float32Array(1600);
    this.offset = 0;
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;
    for (let index = 0; index < channel.length; index += 1) {
      this.chunk[this.offset] = channel[index];
      this.offset += 1;
      if (this.offset === this.chunk.length) {
        this.port.postMessage(this.chunk.slice(0));
        this.offset = 0;
      }
    }
    return true;
  }
}

registerProcessor("sara-pcm-capture", SaraPcmCapture);
`;

function createWorkletUrl(): string {
  const blob = new Blob([CAPTURE_WORKLET_SOURCE], { type: "application/javascript" });
  return URL.createObjectURL(blob);
}

export type LiveStatus =
  | "idle"
  | "connecting"
  | "listening"
  | "thinking"
  | "speaking"
  | "interrupted"
  | "reconnecting"
  | "error"
  | "disconnected";

export interface LiveTurn {
  user: string;
  assistant: string;
}

export interface LiveVoice {
  status: LiveStatus;
  active: boolean;
  userText: string;
  assistantText: string;
  lastTurn: LiveTurn | null;
  inputLevel: number;
  outputLevel: number;
  muted: boolean;
  model: string;
  voice: string;
  error: string | null;
  start: (options?: { model?: string }) => void;
  stop: () => void;
  toggleMute: () => void;
  stopAudio: () => void;
  sendText: (text: string) => void;
}

interface LiveVoiceOptions {
  conversationId: string | null;
  system: string;
  onNotice: (message: string, title?: string) => void;
  onTurn?: () => void;
}

interface Capture {
  context: AudioContext;
  dispose: () => void;
}

interface Playback {
  context: AudioContext;
  gain: GainNode;
  sources: Set<AudioBufferSourceNode>;
  nextTime: number;
}

const INPUT_RATE = 16_000;
const OUTPUT_RATE = 24_000;
const THINKING_DELAY_MS = 900;
const RECONNECT_DELAY_MS = 800;
const MAX_RECONNECTS = 2;

function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  const step = 0x8000;
  for (let index = 0; index < bytes.length; index += step) {
    binary += String.fromCharCode(...bytes.subarray(index, index + step));
  }
  return window.btoa(binary);
}

function floatToBase64Pcm16(samples: Float32Array): string {
  const buffer = new ArrayBuffer(samples.length * 2);
  const view = new DataView(buffer);
  for (let index = 0; index < samples.length; index += 1) {
    const value = Math.max(-1, Math.min(1, samples[index]));
    view.setInt16(index * 2, value < 0 ? value * 0x8000 : value * 0x7fff, true);
  }
  return bytesToBase64(new Uint8Array(buffer));
}

function base64ToInt16(base64: string): Int16Array {
  const binary = window.atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return new Int16Array(bytes.buffer);
}

function rms(samples: Float32Array): number {
  let sum = 0;
  for (let index = 0; index < samples.length; index += 1) {
    sum += samples[index] * samples[index];
  }
  return Math.sqrt(sum / samples.length);
}

async function openCapture(onChunk: (samples: Float32Array) => void): Promise<Capture> {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: {
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
      channelCount: 1,
    },
  });

  const context = new AudioContext({ sampleRate: INPUT_RATE });
  if (context.state === "suspended") await context.resume();
  const workletUrl = createWorkletUrl();
  try {
    await context.audioWorklet.addModule(workletUrl);
  } finally {
    URL.revokeObjectURL(workletUrl);
  }

  const source = context.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(context, "sara-pcm-capture");
  // A worklet only runs while its output is connected; keep it silent.
  const silent = context.createGain();
  silent.gain.value = 0;

  node.port.onmessage = (event: MessageEvent) => {
    if (event.data instanceof Float32Array) onChunk(event.data);
  };
  source.connect(node);
  node.connect(silent);
  silent.connect(context.destination);

  return {
    context,
    dispose: () => {
      try {
        node.port.onmessage = null;
        source.disconnect();
        node.disconnect();
        silent.disconnect();
      } catch {
        /* already disconnected */
      }
      stream.getTracks().forEach((track) => track.stop());
      void context.close().catch(() => undefined);
    },
  };
}

function openPlayback(): Playback {
  const context = new AudioContext({ sampleRate: OUTPUT_RATE });
  const gain = context.createGain();
  gain.gain.value = 1;
  gain.connect(context.destination);
  return { context, gain, sources: new Set(), nextTime: 0 };
}

export function useLiveVoice({
  conversationId,
  system,
  onNotice,
  onTurn,
}: LiveVoiceOptions): LiveVoice {
  const [status, setStatusState] = useState<LiveStatus>("idle");
  const [userText, setUserText] = useState("");
  const [assistantText, setAssistantText] = useState("");
  const [lastTurn, setLastTurn] = useState<LiveTurn | null>(null);
  const [inputLevel, setInputLevel] = useState(0);
  const [outputLevel, setOutputLevel] = useState(0);
  const [muted, setMuted] = useState(false);
  const [model, setModel] = useState("");
  const [voice, setVoice] = useState("");
  const [error, setError] = useState<string | null>(null);

  const statusRef = useRef<LiveStatus>("idle");
  const activeRef = useRef(false);
  const mutedRef = useRef(false);
  const conversationRef = useRef(conversationId);
  conversationRef.current = conversationId;
  const systemRef = useRef(system);
  systemRef.current = system;
  const noticeRef = useRef(onNotice);
  noticeRef.current = onNotice;
  const turnRef = useRef(onTurn);
  turnRef.current = onTurn;

  const wsRef = useRef<WebSocket | null>(null);
  const captureRef = useRef<Capture | null>(null);
  const playbackRef = useRef<Playback | null>(null);
  const thinkingTimerRef = useRef<number | null>(null);
  const reconnectTimerRef = useRef<number | null>(null);
  const reconnectsRef = useRef(0);
  const voiceModelRef = useRef<string | null>(null);

  function setStatus(next: LiveStatus) {
    statusRef.current = next;
    setStatusState(next);
  }

  function clearThinking() {
    if (thinkingTimerRef.current !== null) {
      window.clearTimeout(thinkingTimerRef.current);
      thinkingTimerRef.current = null;
    }
  }

  function scheduleThinking() {
    clearThinking();
    thinkingTimerRef.current = window.setTimeout(() => {
      thinkingTimerRef.current = null;
      if (statusRef.current === "listening") setStatus("thinking");
    }, THINKING_DELAY_MS);
  }

  function stopPlayback() {
    const playback = playbackRef.current;
    if (!playback) return;
    for (const source of playback.sources) {
      try {
        source.stop();
      } catch {
        /* already stopped */
      }
    }
    playback.sources.clear();
    playback.nextTime = 0;
    setOutputLevel(0);
  }

  function playChunk(base64: string) {
    const playback = playbackRef.current;
    if (!playback) return;
    const pcm = base64ToInt16(base64);
    if (!pcm.length) return;

    const { context, gain } = playback;
    if (context.state === "suspended") void context.resume();

    const buffer = context.createBuffer(1, pcm.length, OUTPUT_RATE);
    const channel = buffer.getChannelData(0);
    let sum = 0;
    for (let index = 0; index < pcm.length; index += 1) {
      const value = pcm[index] / 32768;
      channel[index] = value;
      sum += value * value;
    }
    const level = Math.sqrt(sum / pcm.length);
    setOutputLevel((previous) => previous * 0.7 + Math.min(1, level * 6) * 0.3);

    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(gain);
    const startAt = Math.max(context.currentTime + 0.03, playback.nextTime);
    source.start(startAt);
    playback.nextTime = startAt + buffer.duration;
    playback.sources.add(source);
    source.onended = () => playback.sources.delete(source);
  }

  function handleChunk(samples: Float32Array) {
    const level = rms(samples);
    setInputLevel((previous) => previous * 0.7 + Math.min(1, level * 6) * 0.3);
    if (mutedRef.current) return;
    const socket = wsRef.current;
    if (!socket || socket.readyState !== WebSocket.OPEN) return;
    if (statusRef.current === "connecting" || statusRef.current === "reconnecting") return;
    socket.send(JSON.stringify({ type: "audio", data: floatToBase64Pcm16(samples) }));
  }

  function handleMessage(raw: string) {
    let data: Record<string, unknown>;
    try {
      data = JSON.parse(raw) as Record<string, unknown>;
    } catch {
      return;
    }
    switch (data.type) {
      case "ready":
        setModel(String(data.model ?? ""));
        setVoice(String(data.voice ?? ""));
        setStatus("listening");
        break;
      case "audio":
        if (typeof data.data === "string") playChunk(data.data);
        setStatus("speaking");
        break;
      case "user":
        setUserText((previous) => previous + String(data.text ?? ""));
        setStatus("listening");
        scheduleThinking();
        break;
      case "assistant":
        setAssistantText((previous) => previous + String(data.text ?? ""));
        break;
      case "interrupted":
        stopPlayback();
        setStatus("listening");
        break;
      case "turnComplete":
        setStatus("listening");
        break;
      case "turn":
        setLastTurn({
          user: String(data.user ?? ""),
          assistant: String(data.assistant ?? ""),
        });
        setUserText("");
        setAssistantText("");
        turnRef.current?.();
        break;
      case "reconnecting":
        stopPlayback();
        setStatus("reconnecting");
        break;
      case "ended": {
        stopPlayback();
        noticeRef.current("Voice session ended. You are back in chat.", "Voice");
        stop();
        break;
      }
      case "error": {
        // Quota, token limit, time limit and provider failures end voice and
        // return the user to the chat so they can keep working there.
        const message = String(data.message ?? "The voice session failed.");
        setError(message);
        noticeRef.current(message, "Voice");
        stop();
        break;
      }
      default:
        break;
    }
  }

  function handleClose(event: CloseEvent) {
    wsRef.current = null;
    stopPlayback();
    // A socket closed by stop() must not trigger a reconnect after a restart.
    if (event.code === 1000 && event.reason === "client stop") return;
    if (!activeRef.current) return;
    if (event.code === 4401 || event.code === 4403 || event.code === 4429) {
      setError("The voice session could not continue. Start a new session.");
      noticeRef.current("The voice session could not continue.", "Voice");
      stop();
      return;
    }
    if (statusRef.current === "error") return;
    if (reconnectsRef.current < MAX_RECONNECTS) {
      reconnectsRef.current += 1;
      setStatus("reconnecting");
      reconnectTimerRef.current = window.setTimeout(() => {
        reconnectTimerRef.current = null;
        if (activeRef.current) void connect();
      }, RECONNECT_DELAY_MS);
      return;
    }
    noticeRef.current("Voice connection ended. You are back in chat.", "Voice");
    stop();
  }

  async function connect() {
    const target = conversationRef.current;
    if (!target) {
      noticeRef.current("Open a chat before you start voice chat.", "Voice");
      return;
    }
    try {
      if (!captureRef.current) captureRef.current = await openCapture(handleChunk);
      if (!playbackRef.current) playbackRef.current = openPlayback();
      if (playbackRef.current.context.state === "suspended") {
        await playbackRef.current.context.resume();
      }

      // A one-time ticket keeps the access token out of the socket URL and logs.
      const grant = await api<{ ticket: string }>("/api/voice/live/ticket", {
        method: "POST",
        body: { conversation_id: target },
      });
      if (!grant?.ticket) throw new Error("The voice ticket could not be created.");

      const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
      const socket = new WebSocket(
        `${protocol}//${window.location.host}/api/voice/live?ticket=${encodeURIComponent(grant.ticket)}`,
      );
      wsRef.current = socket;

      socket.onopen = () => {
        socket.send(
          JSON.stringify({
            type: "start",
            conversation_id: target,
            system: systemRef.current,
            model: voiceModelRef.current || undefined,
          }),
        );
      };
      socket.onmessage = (event: MessageEvent) => {
        if (typeof event.data === "string") handleMessage(event.data);
      };
      socket.onclose = (event: CloseEvent) => handleClose(event);
      socket.onerror = () => {
        /* onclose reports the failure */
      };
    } catch (caught) {
      const message =
        caught instanceof Error ? caught.message : "The microphone could not be opened.";
      // Release the microphone and the audio context so the browser indicator
      // does not stay on after a failed start.
      captureRef.current?.dispose();
      captureRef.current = null;
      if (playbackRef.current) {
        void playbackRef.current.context.close().catch(() => undefined);
        playbackRef.current = null;
      }
      setError(message);
      noticeRef.current(message, "Voice");
      setStatus("error");
      activeRef.current = false;
    }
  }

  function start(options?: { model?: string }) {
    if (activeRef.current) return;
    if (!conversationRef.current) {
      noticeRef.current("Open a chat before you start voice chat.", "Voice");
      return;
    }
    voiceModelRef.current = options?.model?.trim() || null;
    activeRef.current = true;
    reconnectsRef.current = 0;
    setError(null);
    setUserText("");
    setAssistantText("");
    setLastTurn(null);
    setStatus("connecting");
    void connect();
  }

  function stop() {
    activeRef.current = false;
    clearThinking();
    if (reconnectTimerRef.current !== null) {
      window.clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
    const socket = wsRef.current;
    wsRef.current = null;
    if (socket) {
      try {
        socket.send(JSON.stringify({ type: "stop" }));
      } catch {
        /* already closed */
      }
      socket.close(1000, "client stop");
    }
    captureRef.current?.dispose();
    captureRef.current = null;
    stopPlayback();
    if (playbackRef.current) {
      void playbackRef.current.context.close().catch(() => undefined);
      playbackRef.current = null;
    }
    setStatus("idle");
    setInputLevel(0);
    setOutputLevel(0);
  }

  function toggleMute() {
    const next = !mutedRef.current;
    mutedRef.current = next;
    setMuted(next);
  }

  function sendText(text: string) {
    const clean = text.trim();
    const socket = wsRef.current;
    if (!clean || !socket || socket.readyState !== WebSocket.OPEN) return;
    socket.send(JSON.stringify({ type: "text", text: clean }));
  }

  useEffect(() => {
    return () => {
      activeRef.current = false;
      clearThinking();
      if (reconnectTimerRef.current !== null) window.clearTimeout(reconnectTimerRef.current);
      wsRef.current?.close(1000, "unmount");
      wsRef.current = null;
      captureRef.current?.dispose();
      captureRef.current = null;
      if (playbackRef.current) {
        void playbackRef.current.context.close().catch(() => undefined);
        playbackRef.current = null;
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return {
    status,
    active: status !== "idle",
    userText,
    assistantText,
    lastTurn,
    inputLevel,
    outputLevel,
    muted,
    model,
    voice,
    error,
    start,
    stop,
    toggleMute,
    stopAudio: stopPlayback,
    sendText,
  };
}
