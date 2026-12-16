/**
 * Real-time voice conversation orchestrator.
 *
 * One microphone stays open for the whole session. The model reply is spoken
 * sentence by sentence, starting with the first sentence that arrives, so SARA
 * talks while the rest of the answer is still being generated.
 *
 * Echo control: the recogniser is stopped while SARA speaks, so her own voice
 * can never be transcribed as a user turn. Barge-in still works: the microphone
 * level is watched during speech, and a sustained loud voice stops SARA and
 * hands the turn back to the user. Each turn carries a generation number, so
 * late deltas or late speech callbacks can never touch a newer turn.
 */

import { useEffect, useRef, useState } from "react";

import { openMicrophone, microphoneErrorMessage } from "./vad";
import {
  availableVoices,
  getPreferredVoiceName,
  setPreferredVoiceName,
  speak,
  speechRecognitionSupported,
  speechSynthesisSupported,
  startListening,
  stopSpeaking,
  type ListeningSession,
} from "./speech";

export type VoicePhase = "idle" | "listening" | "thinking" | "speaking" | "muted";

export interface VoiceSessionHooks {
  onStart?: () => void;
  onStop?: () => void;
}

export interface RealtimeVoice {
  phase: VoicePhase;
  active: boolean;
  transcript: string;
  replyText: string;
  level: number;
  muted: boolean;
  voiceName: string;
  voices: ReturnType<typeof availableVoices>;
  start: () => void;
  stop: () => void;
  interrupt: () => void;
  toggleMute: () => void;
  setVoiceName: (name: string) => void;
}

/** Silence after the last word before the turn is sent. */
const SILENCE_MS = 700;
/** Delay before the recogniser restarts after it ends on its own. */
const RESTART_MS = 250;
/** Microphone text is ignored for this long after SARA stops talking. */
const DEAF_MS = 350;
/** Quietest voice that can stop SARA. */
const BARGE_MIN_LEVEL = 0.14;
/** A clearly loud voice stops SARA faster. */
const BARGE_STRONG_LEVEL = 0.42;
/** A quiet voice still stops SARA, but it must hold longer. */
const BARGE_SOFT_LEVEL = 0.09;
/** How much louder than the room and SARA's echo a voice must be. */
const BARGE_RATIO = 1.7;
const BARGE_SOFT_RATIO = 1.35;
/** How long a voice must hold before SARA stops. */
const BARGE_HOLD_MS = 220;
const BARGE_STRONG_HOLD_MS = 120;
const BARGE_SOFT_HOLD_MS = 800;
/** Ignore the first moments of SARA's own speech. */
const BARGE_GRACE_MS = 500;
/** A clause longer than this is spoken before its sentence ends. */
const CLAUSE_CHARS = 90;
const SENTENCE_BREAK = /([.!?…]+["')\]]*|\n)\s+/;

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

function normalizeWords(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9\s]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

export function useRealtimeVoice(options: {
  ask: (text: string, onDelta: (delta: string) => void) => Promise<string>;
  cancelResponse: () => void;
  onNotice: (message: string, title?: string) => void;
  session?: VoiceSessionHooks;
}): RealtimeVoice {
  const { ask, cancelResponse, onNotice, session } = options;

  const [phase, setPhaseState] = useState<VoicePhase>("idle");
  const [transcript, setTranscript] = useState("");
  const [replyText, setReplyText] = useState("");
  const [level, setLevel] = useState(0);
  const [muted, setMuted] = useState(false);
  const [voiceName, setVoiceNameState] = useState(getPreferredVoiceName());

  const phaseRef = useRef<VoicePhase>("idle");
  const activeRef = useRef(false);
  const mutedRef = useRef(false);
  const voiceNameRef = useRef(voiceName);
  voiceNameRef.current = voiceName;
  const generationRef = useRef(0);
  const deafUntilRef = useRef(0);
  const askRef = useRef(ask);
  askRef.current = ask;
  const cancelRef = useRef(cancelResponse);
  cancelRef.current = cancelResponse;
  const noticeRef = useRef(onNotice);
  noticeRef.current = onNotice;
  const sessionRef = useRef(session);
  sessionRef.current = session;

  const micRef = useRef<Awaited<ReturnType<typeof openMicrophone>> | null>(null);
  const speakingStartedAtRef = useRef(0);
  const loudSinceRef = useRef(0);
  /** Slow baseline of the room plus SARA's own echo, learned while she talks. */
  const echoFloorRef = useRef(0);
  const startFailuresRef = useRef(0);
  const recognitionRef = useRef<ListeningSession | null>(null);
  const finalsRef = useRef("");
  const interimRef = useRef("");
  const askingRef = useRef(false);
  const queueRef = useRef<string[]>([]);
  const enqueuedRef = useRef(0);
  const replyBufferRef = useRef("");
  const spokenRef = useRef("");
  const pendingResolveRef = useRef<(() => void) | null>(null);
  const silenceTimerRef = useRef<number | null>(null);
  const restartTimerRef = useRef<number | null>(null);
  const levelLoopRef = useRef<number | null>(null);

  function setPhase(next: VoicePhase) {
    phaseRef.current = next;
    setPhaseState(next);
  }

  function clearSilence() {
    if (silenceTimerRef.current !== null) {
      window.clearTimeout(silenceTimerRef.current);
      silenceTimerRef.current = null;
    }
  }

  function clearRestart() {
    if (restartTimerRef.current !== null) {
      window.clearTimeout(restartTimerRef.current);
      restartTimerRef.current = null;
    }
  }

  function currentText() {
    return `${finalsRef.current} ${interimRef.current}`.replace(/\s+/g, " ").trim();
  }

  function stopRecognition() {
    recognitionRef.current?.stop();
    recognitionRef.current = null;
  }

  function resolvePending() {
    const resolve = pendingResolveRef.current;
    if (resolve) {
      pendingResolveRef.current = null;
      resolve();
    }
  }

  /** True when heard text is (mostly) words SARA just spoke. */
  function looksLikeEcho(text: string): boolean {
    const spoken = normalizeWords(spokenRef.current);
    if (!spoken) return false;
    const heard = normalizeWords(text);
    const words = heard.split(" ").filter((word) => word.length > 2);
    if (words.length < 3) return false;
    if (spoken.includes(heard)) return true;
    const hits = words.filter((word) => spoken.includes(word)).length;
    return hits / words.length >= 0.7;
  }

  function startRecognition() {
    if (!speechRecognitionSupported()) {
      noticeRef.current(
        "Voice chat needs speech-to-text, which Chrome and Edge provide in the browser.",
        "Voice chat unavailable",
      );
      stop();
      return;
    }
    if (recognitionRef.current) return;
    clearSilence();
    clearRestart();
    const session = startListening({
      onInterim: (text) => {
        if (phaseRef.current === "listening") {
          if (Date.now() < deafUntilRef.current) return;
          interimRef.current = text;
          setTranscript(currentText());
          scheduleSilence();
          return;
        }
        // Barge-in while SARA thinks: only a loud, real voice counts.
        if (phaseRef.current === "thinking") {
          if (text.trim().length >= 4 && (micRef.current?.level ?? 0) > 0.5) {
            interrupt();
            seedTurn(text);
          }
        }
      },
      onFinal: (chunk) => {
        if (phaseRef.current === "listening") {
          if (Date.now() < deafUntilRef.current || looksLikeEcho(chunk)) {
            finalsRef.current = "";
            interimRef.current = "";
            setTranscript("");
            return;
          }
          const merged = `${finalsRef.current}${chunk}`.replace(/\s+/g, " ").trim();
          finalsRef.current = merged ? `${merged} ` : "";
          interimRef.current = "";
          setTranscript(merged);
          scheduleSilence();
          return;
        }
        // Barge-in while SARA thinks: only a loud, real voice counts.
        if (
          phaseRef.current === "thinking" &&
          chunk.trim().length >= 4 &&
          (micRef.current?.level ?? 0) > 0.5
        ) {
          interrupt();
          seedTurn(chunk);
        }
      },
      onError: (message) => {
        if (message) noticeRef.current(message, "Voice chat");
      },
      onEnd: () => {
        if (recognitionRef.current !== session) return;
        recognitionRef.current = null;
        if (phaseRef.current === "muted" || !activeRef.current) return;
        if (phaseRef.current === "listening") {
          if (Date.now() < deafUntilRef.current) {
            finalsRef.current = "";
            interimRef.current = "";
            setTranscript("");
            scheduleRestart();
            return;
          }
          const text = currentText();
          if (text) void submit(text);
          else scheduleRestart();
        }
      },
    });
    if (!session) {
      // The browser can refuse a start while the old session is still closing.
      // Retry a few times before giving up on voice mode.
      startFailuresRef.current += 1;
      if (startFailuresRef.current < 4) {
        scheduleRestart();
        return;
      }
      noticeRef.current("Speech recognition could not start in this browser.", "Voice chat unavailable");
      stop();
      return;
    }
    startFailuresRef.current = 0;
    recognitionRef.current = session;
  }

  /** Keep words heard during a barge-in as the start of the next turn. */
  function seedTurn(text: string) {
    const clean = text.replace(/\s+/g, " ").trim();
    if (!clean) return;
    finalsRef.current = `${clean} `;
    interimRef.current = "";
    setTranscript(clean);
    scheduleSilence();
  }

  function scheduleSilence() {
    clearSilence();
    silenceTimerRef.current = window.setTimeout(() => {
      silenceTimerRef.current = null;
      if (phaseRef.current !== "listening") return;
      const text = currentText();
      if (text) void submit(text);
    }, SILENCE_MS);
  }

  function scheduleRestart() {
    clearRestart();
    restartTimerRef.current = window.setTimeout(() => {
      restartTimerRef.current = null;
      if (activeRef.current && phaseRef.current === "listening" && !mutedRef.current) {
        startRecognition();
      }
    }, RESTART_MS);
  }

  /**
   * Move finished sentences from the reply buffer into the speech queue. A long
   * clause without a full stop is spoken early so the reply starts sooner.
   */
  function enqueueSentences(buffer: string) {
    let cursor = enqueuedRef.current;
    while (cursor < buffer.length) {
      const rest = buffer.slice(cursor);
      const regex = new RegExp(SENTENCE_BREAK.source, "g");
      let match: RegExpExecArray | null;
      let cut = -1;
      while ((match = regex.exec(rest)) !== null) {
        const end = match.index + match[0].length;
        if (end >= 8) {
          cut = end;
          break;
        }
      }
      if (cut > 0) {
        const sentence = rest.slice(0, cut).trim();
        if (sentence) queueRef.current.push(sentence);
        cursor += cut;
        enqueuedRef.current = cursor;
        continue;
      }
      if (rest.length > CLAUSE_CHARS) {
        const space = rest.lastIndexOf(" ", CLAUSE_CHARS);
        if (space > 40) {
          const sentence = rest.slice(0, space).trim();
          if (sentence) queueRef.current.push(sentence);
          cursor += space;
          enqueuedRef.current = cursor;
          continue;
        }
      }
      break;
    }
  }

  async function submit(text: string) {
    const clean = text.replace(/\s+/g, " ").trim();
    if (!clean || askingRef.current) return;
    askingRef.current = true;
    clearSilence();
    clearRestart();
    finalsRef.current = "";
    interimRef.current = "";
    setTranscript(clean);
    setPhase("thinking");

    const gen = generationRef.current;
    replyBufferRef.current = "";
    enqueuedRef.current = 0;
    queueRef.current = [];
    spokenRef.current = "";
    loudSinceRef.current = 0;
    setReplyText("");

    let askDone = false;
    let failure: unknown = null;

    const onDelta = (delta: string) => {
      if (generationRef.current !== gen) return;
      replyBufferRef.current += delta;
      setReplyText((prev) => prev + delta);
      enqueueSentences(replyBufferRef.current);
    };

    const askPromise = askRef.current(clean, onDelta).catch((error: unknown) => {
      failure = error;
      return "";
    });

    // Speak each sentence as soon as it arrives, in parallel with generation.
    const speakLoop = (async () => {
      while (generationRef.current === gen) {
        if (queueRef.current.length === 0) {
          if (askDone) return;
          await sleep(50);
          continue;
        }
        const sentence = queueRef.current.shift()!;
        if (phaseRef.current !== "speaking") {
          // SARA is about to talk: stop listening so her voice is never
          // transcribed as the user's turn.
          stopRecognition();
          speakingStartedAtRef.current = Date.now();
          loudSinceRef.current = 0;
          echoFloorRef.current = micRef.current?.level ?? 0;
          setPhase("speaking");
        }
        await speakSentence(sentence, gen);
      }
    })();

    const reply = await askPromise;
    if (generationRef.current !== gen) {
      askingRef.current = false;
      return;
    }

    if (failure) {
      askDone = true;
      queueRef.current = [];
      resolvePending();
      stopSpeaking();
      const error = failure as { name?: string; message?: string };
      if (error?.name !== "AbortError") {
        noticeRef.current(
          error?.message ?? "The request failed.",
          "Voice chat",
        );
      }
      setTranscript("");
      setPhase("listening");
      if (!recognitionRef.current) startRecognition();
      askingRef.current = false;
      return;
    }

    // Queue whatever the stream left behind (a last sentence without a break).
    const tail = replyBufferRef.current.slice(enqueuedRef.current).trim();
    if (tail) {
      queueRef.current.push(tail);
      enqueuedRef.current = replyBufferRef.current.length;
    } else if (queueRef.current.length === 0 && reply.trim()) {
      queueRef.current.push(reply.trim());
      enqueuedRef.current = replyBufferRef.current.length;
    }
    askDone = true;

    await speakLoop;
    if (generationRef.current !== gen) {
      askingRef.current = false;
      return;
    }

    setTranscript("");
    deafUntilRef.current = Date.now() + DEAF_MS;
    finalsRef.current = "";
    interimRef.current = "";
    setPhase("listening");
    if (!recognitionRef.current) startRecognition();
    askingRef.current = false;
  }

  function speakSentence(text: string, gen: number): Promise<void> {
    return new Promise((resolve) => {
      if (generationRef.current !== gen) {
        resolve();
        return;
      }
      if (!speechSynthesisSupported()) {
        resolve();
        return;
      }
      spokenRef.current = `${spokenRef.current} ${text}`.slice(-2000);
      let finished = false;
      const finish = () => {
        if (finished) return;
        finished = true;
        window.clearTimeout(timer);
        if (pendingResolveRef.current === resolve) pendingResolveRef.current = null;
        resolve();
      };
      pendingResolveRef.current = resolve;
      const timer = window.setTimeout(finish, Math.min(60_000, 2_500 + text.split(/\s+/).length * 300));
      const ok = speak(text, {
        onEnd: finish,
        onError: finish,
        voiceName: voiceNameRef.current,
        preserveQueue: true,
      });
      if (!ok) finish();
    });
  }

  function interrupt() {
    generationRef.current += 1;
    deafUntilRef.current = 0;
    cancelRef.current?.();
    stopSpeaking();
    resolvePending();
    queueRef.current = [];
    askingRef.current = false;
    replyBufferRef.current = "";
    enqueuedRef.current = 0;
    loudSinceRef.current = 0;
    setPhase("listening");
    if (activeRef.current && !mutedRef.current && !recognitionRef.current) startRecognition();
  }

  function toggleMute() {
    const next = !mutedRef.current;
    mutedRef.current = next;
    setMuted(next);
    if (next) {
      clearSilence();
      clearRestart();
      stopRecognition();
      setPhase("muted");
    } else if (activeRef.current) {
      setPhase("listening");
      startRecognition();
    }
  }

  function start() {
    if (activeRef.current) return;
    if (!speechRecognitionSupported() || !speechSynthesisSupported()) {
      noticeRef.current(
        "Voice chat needs a browser with speech-to-text and speech output — Chrome or Edge.",
        "Voice chat unavailable",
      );
      return;
    }
    activeRef.current = true;
    mutedRef.current = false;
    setMuted(false);
    generationRef.current += 1;
    deafUntilRef.current = 0;
    finalsRef.current = "";
    interimRef.current = "";
    spokenRef.current = "";
    setTranscript("");
    setReplyText("");

    openMicrophone()
      .then((mic) => {
        if (!activeRef.current) {
          mic.dispose();
          return;
        }
        micRef.current = mic;
        sessionRef.current?.onStart?.();
        setPhase("listening");
        startRecognition();

        // Keep the waveform level fresh without re-rendering every frame, and
        // use it for barge-in while SARA speaks.
        const tickLevel = () => {
          if (!activeRef.current) return;
          const value = mic.level;
          setLevel(value);
          if (phaseRef.current === "speaking" && !mutedRef.current) {
            const now = Date.now();
            const settled = now - speakingStartedAtRef.current > BARGE_GRACE_MS;
            const floor = Math.min(0.45, echoFloorRef.current);
            const strong = value > Math.max(BARGE_STRONG_LEVEL, floor * 2);
            const loud = value > Math.max(BARGE_MIN_LEVEL, floor * BARGE_RATIO);
            const soft = value > Math.max(BARGE_SOFT_LEVEL, floor * BARGE_SOFT_RATIO);
            if (!settled) {
              // Learn how loud SARA's own voice comes back through the mic.
              echoFloorRef.current = Math.max(echoFloorRef.current, value);
            } else if (!loud) {
              echoFloorRef.current = echoFloorRef.current * 0.98 + value * 0.02;
            }
            if (settled && (strong || loud || soft)) {
              if (!loudSinceRef.current) loudSinceRef.current = now;
              const held = now - loudSinceRef.current;
              const stopNow =
                (strong && held >= BARGE_STRONG_HOLD_MS) ||
                (loud && held >= BARGE_HOLD_MS) ||
                (soft && held >= BARGE_SOFT_HOLD_MS);
              if (stopNow) {
                loudSinceRef.current = 0;
                interrupt();
              }
            } else {
              loudSinceRef.current = 0;
            }
          } else {
            loudSinceRef.current = 0;
          }
          levelLoopRef.current = window.requestAnimationFrame(tickLevel);
        };
        levelLoopRef.current = window.requestAnimationFrame(tickLevel);
      })
      .catch((error) => {
        activeRef.current = false;
        noticeRef.current(microphoneErrorMessage(error), "Voice chat unavailable");
        setPhase("idle");
      });
  }

  function stop() {
    if (!activeRef.current) return;
    activeRef.current = false;
    generationRef.current += 1;
    deafUntilRef.current = 0;
    clearSilence();
    clearRestart();
    stopRecognition();
    micRef.current?.dispose();
    micRef.current = null;
    if (levelLoopRef.current !== null) {
      window.cancelAnimationFrame(levelLoopRef.current);
      levelLoopRef.current = null;
    }
    stopSpeaking();
    resolvePending();
    queueRef.current = [];
    askingRef.current = false;
    finalsRef.current = "";
    interimRef.current = "";
    enqueuedRef.current = 0;
    replyBufferRef.current = "";
    spokenRef.current = "";
    loudSinceRef.current = 0;
    setTranscript("");
    setReplyText("");
    setLevel(0);
    setPhase("idle");
    sessionRef.current?.onStop?.();
  }

  function setVoiceName(name: string) {
    setPreferredVoiceName(name);
    setVoiceNameState(name);
  }

  useEffect(() => {
    return () => {
      activeRef.current = false;
      generationRef.current += 1;
      clearSilence();
      clearRestart();
      stopRecognition();
      micRef.current?.dispose();
      micRef.current = null;
      if (levelLoopRef.current !== null) window.cancelAnimationFrame(levelLoopRef.current);
      stopSpeaking();
      resolvePending();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const voices = availableVoices();

  return {
    phase,
    active: phase !== "idle",
    transcript,
    replyText,
    level,
    muted,
    voiceName,
    voices,
    start,
    stop,
    interrupt,
    toggleMute,
    setVoiceName,
  };
}
