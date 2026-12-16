/**
 * Hands-free voice conversation on top of the Web Speech API.
 *
 * Flow: SARA greets out loud → the mic opens → whatever the user says is sent
 * automatically when they pause (no send button) → the reply is spoken → the
 * mic reopens. The actual chat turns are persisted by the caller's `ask`
 * callback, so the transcript stays in the conversation.
 */

import { useEffect, useRef, useState } from "react";

import {
  speak,
  speechRecognitionSupported,
  speechSynthesisSupported,
  startListening,
  stopSpeaking,
  type ListeningSession,
} from "./speech";

export type VoicePhase = "off" | "greeting" | "listening" | "thinking" | "speaking";

const GREETING = "Hi, I'm SARA. How can I help you?";
/** How long the user must stay quiet before their turn is sent. */
const SILENCE_MS = 1_700;
/** Delay before reopening the mic when the browser closed it on its own. */
const RESTART_MS = 350;

interface VoiceChatOptions {
  /** Send one spoken turn to the model and resolve with the reply text. */
  ask: (text: string) => Promise<string>;
  onNotice: (message: string, title?: string) => void;
}

export interface VoiceChat {
  phase: VoicePhase;
  active: boolean;
  /** Live transcript of what the user is saying right now. */
  transcript: string;
  start: () => void;
  stop: () => void;
  interrupt: () => void;
}

export function useVoiceChat({ ask, onNotice }: VoiceChatOptions): VoiceChat {
  const [phase, setPhaseState] = useState<VoicePhase>("off");
  const [transcript, setTranscript] = useState("");

  const phaseRef = useRef<VoicePhase>("off");
  const askRef = useRef(ask);
  askRef.current = ask;
  const noticeRef = useRef(onNotice);
  noticeRef.current = onNotice;

  const sessionRef = useRef<ListeningSession | null>(null);
  const finalsRef = useRef("");
  const interimRef = useRef("");
  const silenceRef = useRef<number | null>(null);
  const restartRef = useRef<number | null>(null);
  const askingRef = useRef(false);
  /** Every spoken reply gets a number so stale `onend` callbacks are ignored. */
  const utteranceSeq = useRef(0);

  function setPhase(next: VoicePhase) {
    phaseRef.current = next;
    setPhaseState(next);
  }

  function clearSilence() {
    if (silenceRef.current !== null) {
      window.clearTimeout(silenceRef.current);
      silenceRef.current = null;
    }
  }

  function clearRestart() {
    if (restartRef.current !== null) {
      window.clearTimeout(restartRef.current);
      restartRef.current = null;
    }
  }

  function stopMic() {
    sessionRef.current?.stop();
    sessionRef.current = null;
  }

  function currentText() {
    return `${finalsRef.current} ${interimRef.current}`.replace(/\s+/g, " ").trim();
  }

  function beginListening() {
    if (phaseRef.current === "off") return;
    if (!speechRecognitionSupported()) {
      noticeRef.current(
        "Voice chat needs speech-to-text, which Chrome and Edge provide in the browser.",
        "Voice chat unavailable",
      );
      stop();
      return;
    }
    clearSilence();
    clearRestart();
    finalsRef.current = "";
    interimRef.current = "";
    setTranscript("");
    setPhase("listening");

    const session = startListening({
      onInterim: (text) => {
        interimRef.current = text;
        setTranscript(currentText());
        scheduleSilence();
      },
      onFinal: (chunk) => {
        const merged = `${finalsRef.current}${chunk}`.replace(/\s+/g, " ").trim();
        finalsRef.current = merged ? `${merged} ` : "";
        interimRef.current = "";
        setTranscript(merged);
        scheduleSilence();
      },
      onError: (message) => {
        if (message) noticeRef.current(message, "Voice chat");
      },
      onEnd: () => {
        if (sessionRef.current !== session) return;
        sessionRef.current = null;
        if (phaseRef.current !== "listening") return;
        const text = currentText();
        if (text) void submit(text);
        else scheduleRestart();
      },
    });

    if (!session) {
      noticeRef.current(
        "Speech recognition could not start in this browser.",
        "Voice chat unavailable",
      );
      stop();
      return;
    }
    sessionRef.current = session;
  }

  function scheduleSilence() {
    clearSilence();
    silenceRef.current = window.setTimeout(() => {
      silenceRef.current = null;
      if (phaseRef.current !== "listening") return;
      const text = currentText();
      if (text) void submit(text);
    }, SILENCE_MS);
  }

  function scheduleRestart() {
    clearRestart();
    restartRef.current = window.setTimeout(() => {
      restartRef.current = null;
      if (phaseRef.current === "listening") beginListening();
    }, RESTART_MS);
  }

  /**
   * Speak `text`, then continue. Falls back to a duration timer because some
   * embedded Chromium builds never fire `onend`, which would stall the loop.
   */
  function speakAndContinue(text: string, after: () => void): boolean {
    const seq = ++utteranceSeq.current;
    let finished = false;
    let timer: number | null = null;
    const finish = () => {
      if (finished) return;
      finished = true;
      if (timer !== null) window.clearTimeout(timer);
      if (seq !== utteranceSeq.current) return;
      after();
    };
    const spoken = speak(text, { onEnd: finish, onError: finish });
    if (!spoken) return false;
    const words = text.split(/\s+/).length;
    timer = window.setTimeout(finish, Math.min(60_000, 4_000 + words * 350));
    if (finished && timer !== null) window.clearTimeout(timer);
    return true;
  }

  async function submit(text: string) {
    const clean = text.replace(/\s+/g, " ").trim();
    if (!clean || askingRef.current) return;
    askingRef.current = true;
    clearSilence();
    clearRestart();
    stopMic();
    finalsRef.current = "";
    interimRef.current = "";
    setTranscript(clean);
    setPhase("thinking");

    try {
      const reply = await askRef.current(clean);
      if (phaseRef.current !== "thinking") return;
      if (!reply.trim()) {
        beginListening();
        return;
      }
      setPhase("speaking");
      const spoken = speakAndContinue(reply, () => {
        if (phaseRef.current !== "speaking") return;
        setTranscript("");
        beginListening();
      });
      if (!spoken) {
        setTranscript("");
        beginListening();
      }
    } catch (error) {
      noticeRef.current(
        error instanceof Error ? error.message : "The request failed.",
        "Voice chat",
      );
      if (phaseRef.current === "thinking") {
        setTranscript("");
        beginListening();
      }
    } finally {
      askingRef.current = false;
    }
  }

  function start() {
    if (phaseRef.current !== "off") return;
    if (!speechRecognitionSupported() || !speechSynthesisSupported()) {
      noticeRef.current(
        "Voice chat needs a browser with speech-to-text and speech output — Chrome or Edge.",
        "Voice chat unavailable",
      );
      return;
    }
    utteranceSeq.current += 1;
    clearSilence();
    clearRestart();
    setTranscript("");
    setPhase("greeting");

    const spoken = speakAndContinue(GREETING, () => {
      if (phaseRef.current === "greeting") beginListening();
    });
    if (!spoken) beginListening();
  }

  function stop() {
    utteranceSeq.current += 1;
    setPhase("off");
    clearSilence();
    clearRestart();
    stopMic();
    stopSpeaking();
    finalsRef.current = "";
    interimRef.current = "";
    setTranscript("");
  }

  function interrupt() {
    if (phaseRef.current === "speaking") {
      utteranceSeq.current += 1;
      stopSpeaking();
      beginListening();
      return;
    }
    if (phaseRef.current === "listening") {
      const text = currentText();
      if (text) void submit(text);
    }
  }

  useEffect(() => {
    return () => {
      utteranceSeq.current += 1;
      if (silenceRef.current !== null) window.clearTimeout(silenceRef.current);
      if (restartRef.current !== null) window.clearTimeout(restartRef.current);
      sessionRef.current?.stop();
      sessionRef.current = null;
      stopSpeaking();
    };
  }, []);

  return {
    phase,
    active: phase !== "off",
    transcript,
    start,
    stop,
    interrupt,
  };
}
