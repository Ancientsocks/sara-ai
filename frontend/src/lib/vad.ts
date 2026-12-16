/**
 * Microphone capture and level metering.
 *
 * One MediaStream + AudioContext is opened per voice session and reused for the
 * whole conversation: it drives the waveform, the visual level, and the
 * barge-in detector. `dispose` stops every track and closes the context, so the
 * microphone indicator cannot stay on after a session ends.
 */

export interface MicrophoneSession {
  stream: MediaStream;
  /** Smoothed RMS in 0..1, refreshed on every animation frame. */
  level: number;
  dispose: () => void;
}

export function microphoneErrorMessage(error: unknown): string {
  const name = (error as DOMException)?.name ?? "";
  if (name === "NotAllowedError" || name === "SecurityError") {
    return "Microphone access was blocked. Allow it for this site in your browser settings, then start voice mode again.";
  }
  if (name === "NotFoundError" || name === "DevicesNotFoundError") {
    return "No microphone was found. Connect one and try again.";
  }
  if (name === "NotReadableError" || name === "TrackStartError") {
    return "The microphone is already in use by another application.";
  }
  return "The microphone could not be opened.";
}

export async function openMicrophone(): Promise<MicrophoneSession> {
  if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
    throw new Error("This browser does not expose microphone capture.");
  }

  const stream = await navigator.mediaDevices.getUserMedia({
    audio: {
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
    },
  });

  const AudioContextCtor =
    window.AudioContext ??
    (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  const context = AudioContextCtor ? new AudioContextCtor() : null;

  const session: MicrophoneSession = {
    stream,
    level: 0,
    dispose: () => undefined,
  };

  if (!context) {
    // Level metering is optional; capture itself still works for recognition.
    session.dispose = () => {
      stream.getTracks().forEach((track) => track.stop());
    };
    return session;
  }

  if (context.state === "suspended") {
    void context.resume().catch(() => undefined);
  }

  const source = context.createMediaStreamSource(stream);
  const analyser = context.createAnalyser();
  analyser.fftSize = 512;
  analyser.smoothingTimeConstant = 0.6;
  source.connect(analyser);

  const samples = new Uint8Array(analyser.fftSize);
  let frame = 0;
  let disposed = false;

  const tick = () => {
    if (disposed) return;
    analyser.getByteTimeDomainData(samples);
    let sum = 0;
    for (let index = 0; index < samples.length; index += 1) {
      const deviation = (samples[index] - 128) / 128;
      sum += deviation * deviation;
    }
    const rms = Math.sqrt(sum / samples.length);
    // Ease the value so the orb moves smoothly instead of jittering.
    session.level = session.level * 0.7 + Math.min(1, rms * 4) * 0.3;
    frame = window.requestAnimationFrame(tick);
  };
  frame = window.requestAnimationFrame(tick);

  session.dispose = () => {
    disposed = true;
    window.cancelAnimationFrame(frame);
    try {
      source.disconnect();
      analyser.disconnect();
    } catch {
      /* already disconnected */
    }
    stream.getTracks().forEach((track) => track.stop());
    void context.close().catch(() => undefined);
  };

  return session;
}
