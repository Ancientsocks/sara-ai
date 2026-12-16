/**
 * Browser speech helpers built on the Web Speech API.
 *
 * - `startListening` turns microphone input into text (SpeechRecognition).
 * - `speak` reads an assistant reply aloud (speechSynthesis).
 *
 * Both are optional browser capabilities, so every entry point reports whether it
 * is available instead of assuming it is. No audio leaves the page except through
 * the browser's own speech service.
 */

interface SpeechRecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  start: () => void;
  stop: () => void;
  abort: () => void;
  onresult: ((event: any) => void) | null;
  onerror: ((event: any) => void) | null;
  onend: (() => void) | null;
}

type RecognitionCtor = new () => SpeechRecognitionLike;

function recognitionCtor(): RecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const scope = window as unknown as {
    SpeechRecognition?: RecognitionCtor;
    webkitSpeechRecognition?: RecognitionCtor;
  };
  return scope.SpeechRecognition ?? scope.webkitSpeechRecognition ?? null;
}

export function speechRecognitionSupported(): boolean {
  return recognitionCtor() !== null;
}

export function speechSynthesisSupported(): boolean {
  return typeof window !== "undefined" && "speechSynthesis" in window;
}

export interface ListeningHandlers {
  /** Text the browser is still recognising; replaces the previous interim value. */
  onInterim?: (text: string) => void;
  /** A chunk the browser has finalised. */
  onFinal?: (text: string) => void;
  onError?: (message: string) => void;
  onEnd?: () => void;
}

export interface ListeningSession {
  stop: () => void;
}

const RECOGNITION_ERRORS: Record<string, string> = {
  "not-allowed": "Microphone access was blocked. Allow it for this site in your browser settings.",
  "audio-capture": "No microphone was found.",
  "no-speech": "No speech was detected. Try again and speak a little closer to the mic.",
  aborted: "",
};

/** True inside the desktop app's built-in preview window (Electron). */
function isEmbeddedBrowser(): boolean {
  if (typeof navigator === "undefined") return false;
  return /Electron|Freebuff/i.test(navigator.userAgent);
}

function recognitionErrorMessage(code: string): string {
  // Chrome and Edge turn speech into text through an online service. Embedded
  // Chromium builds ship without one, and the API reports that as "network".
  if (code === "network" || code === "service-not-allowed") {
    if (isEmbeddedBrowser()) {
      const address = typeof window !== "undefined" ? window.location.origin : "this app";
      return `This app's built-in browser has no speech service, so dictation cannot run here. Open ${address} in Chrome or Edge and use the mic there.`;
    }
    return "The browser's speech service could not be reached. Dictation needs Chrome or Edge with internet access.";
  }
  return RECOGNITION_ERRORS[code] ?? `Speech recognition stopped (${code || "unknown error"}).`;
}

/**
 * Start dictation. Returns `null` when the browser has no speech recognition.
 * The session keeps running until `stop()` is called or the browser ends it.
 */
export function startListening(handlers: ListeningHandlers): ListeningSession | null {
  const Ctor = recognitionCtor();
  if (!Ctor) return null;

  const recognition = new Ctor();
  recognition.lang = navigator.language || "en-US";
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.maxAlternatives = 1;

  let finalChunk = "";
  let stopped = false;

  recognition.onresult = (event: any) => {
    let interim = "";
    for (let index = event.resultIndex; index < event.results.length; index += 1) {
      const result = event.results[index];
      const transcript: string = result?.[0]?.transcript ?? "";
      if (result?.isFinal) finalChunk += transcript;
      else interim += transcript;
    }
    if (interim) handlers.onInterim?.(interim);
    if (finalChunk) {
      const chunk = finalChunk;
      finalChunk = "";
      handlers.onFinal?.(chunk);
    }
  };

  recognition.onerror = (event: any) => {
    const message = recognitionErrorMessage(String(event?.error ?? ""));
    if (message) handlers.onError?.(message);
  };

  recognition.onend = () => {
    if (!stopped) stopped = true;
    handlers.onEnd?.();
  };

  try {
    recognition.start();
  } catch {
    handlers.onError?.("Speech recognition could not start. Try again.");
    return null;
  }

  return {
    stop: () => {
      if (stopped) return;
      stopped = true;
      try {
        recognition.stop();
      } catch {
        /* already stopped */
      }
    },
  };
}

/**
 * Voices that read in a female voice. Browsers expose platform voices with
 * wildly different names, so names are matched case-insensitively; a name that
 * looks male is never picked, even as a fallback.
 */
const FEMALE_VOICE_HINTS = [
  "female",
  "aria",
  "jenny",
  "zira",
  "samantha",
  "susan",
  "hazel",
  "libby",
  "sonia",
  "michelle",
  "emma",
  "ava",
  "allison",
  "karen",
  "moira",
  "tessa",
  "fiona",
  "serena",
  "victoria",
  "kate",
  "nicky",
  "veena",
  "salli",
  "joanna",
  "kendra",
  "kimberly",
];

const MALE_VOICE_HINTS = [
  "male",
  "david",
  "mark",
  "george",
  "daniel",
  "alex",
  "fred",
  "guy",
  "ryan",
  "christopher",
  "eric",
  "james",
  "aaron",
  "arthur",
  "oliver",
  "thomas",
  "gordon",
];

let cachedVoice: SpeechSynthesisVoice | null | undefined;
let voicesListenerAttached = false;

const VOICE_PREF_KEY = "sara.voice.name";

export interface VoiceOption {
  name: string;
  lang: string;
  localService: boolean;
}

/** Every voice the platform exposes, with the browser's own labels. */
export function availableVoices(): VoiceOption[] {
  if (!speechSynthesisSupported()) return [];
  try {
    return window.speechSynthesis.getVoices().map((voice) => ({
      name: voice.name,
      lang: voice.lang,
      localService: Boolean(voice.localService),
    }));
  } catch {
    return [];
  }
}

export function getPreferredVoiceName(): string {
  if (typeof window === "undefined") return "";
  try {
    return window.localStorage.getItem(VOICE_PREF_KEY) ?? "";
  } catch {
    return "";
  }
}

export function setPreferredVoiceName(name: string): void {
  if (typeof window === "undefined") return;
  try {
    if (name) window.localStorage.setItem(VOICE_PREF_KEY, name);
    else window.localStorage.removeItem(VOICE_PREF_KEY);
  } catch {
    /* storage can be unavailable in private modes */
  }
  cachedVoice = undefined;
}

function findByExactName(name: string): SpeechSynthesisVoice | null {
  if (!name || !speechSynthesisSupported()) return null;
  try {
    return window.speechSynthesis.getVoices().find((voice) => voice.name === name) ?? null;
  } catch {
    return null;
  }
}

function isFemaleVoice(voice: SpeechSynthesisVoice): boolean {
  const name = (voice.name || "").toLowerCase();
  if (MALE_VOICE_HINTS.some((hint) => name.includes(hint))) return false;
  return FEMALE_VOICE_HINTS.some((hint) => name.includes(hint));
}

/**
 * Pick a female voice for the current page language, falling back to any
 * English female voice and finally to any female voice the platform offers.
 * `getVoices()` starts empty in Chrome until the list loads, so a null result is
 * retried the next time `speak` runs.
 */
export function pickFemaleVoice(): SpeechSynthesisVoice | null {
  if (cachedVoice !== undefined) return cachedVoice;
  if (!speechSynthesisSupported()) return null;

  const preferred = findByExactName(getPreferredVoiceName());
  if (preferred) {
    cachedVoice = preferred;
    return preferred;
  }

  let voices: SpeechSynthesisVoice[] = [];
  try {
    voices = window.speechSynthesis.getVoices() ?? [];
  } catch {
    voices = [];
  }
  if (!voices.length) return null;

  const locale = (navigator.language || "en-US").toLowerCase();
  const base = locale.split("-")[0];
  const candidates = voices.filter(isFemaleVoice);
  if (!candidates.length) {
    cachedVoice = null;
    return null;
  }

  const rank = (voice: SpeechSynthesisVoice): number => {
    const lang = (voice.lang || "").toLowerCase();
    let score = 0;
    if (lang === locale) score += 4;
    else if (lang.split("-")[0] === base) score += 3;
    else if (lang.startsWith("en")) score += 1;
    if (/google|natural|neural|premium|enhanced/i.test(voice.name)) score += 2;
    if (voice.localService) score += 1;
    return score;
  };

  cachedVoice = candidates.slice().sort((a, b) => rank(b) - rank(a))[0] ?? null;
  return cachedVoice;
}

function ensureVoicesListener(): void {
  if (voicesListenerAttached || !speechSynthesisSupported()) return;
  voicesListenerAttached = true;
  // The list is loaded asynchronously, so forget the pick when it changes.
  window.speechSynthesis.addEventListener("voiceschanged", () => {
    cachedVoice = undefined;
  });
}

/** Read text aloud. Returns false when the browser cannot synthesise speech. */
export function speak(
  text: string,
  handlers: {
    onEnd?: () => void;
    onError?: () => void;
    voiceName?: string;
    rate?: number;
    /** Keep the current utterance queue (used for streaming sentences). */
    preserveQueue?: boolean;
  } = {},
): boolean {
  if (!speechSynthesisSupported()) return false;
  const clean = speechText(text);
  if (!clean) return false;

  ensureVoicesListener();
  if (!handlers.preserveQueue) stopSpeaking();
  const utterance = new SpeechSynthesisUtterance(clean);
  const voice = handlers.voiceName
    ? findByExactName(handlers.voiceName) ?? pickFemaleVoice()
    : pickFemaleVoice();
  utterance.lang = voice?.lang || navigator.language || "en-US";
  if (voice) utterance.voice = voice;
  utterance.rate = handlers.rate ?? 1;
  utterance.onend = () => handlers.onEnd?.();
  utterance.onerror = () => handlers.onError?.();
  window.speechSynthesis.speak(utterance);
  return true;
}

export function stopSpeaking(): void {
  if (speechSynthesisSupported()) window.speechSynthesis.cancel();
}

/** Reduce Markdown to something that sounds natural when spoken. */
export function speechText(markdown: string): string {
  return markdown
    .replace(/```[\s\S]*?```/g, " code block ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/^\s*>\s?/gm, "")
    .replace(/^\s*[-*+]\s+/gm, "")
    .replace(/[*_~|]/g, " ")
    .replace(/\n{3,}/g, "\n\n")
    .replace(/[ \t]{2,}/g, " ")
    .trim();
}
