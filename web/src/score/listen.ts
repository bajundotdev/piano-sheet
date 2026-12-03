// The microphone, listened to for the notes a game waits for: a piano's, or a voice's. The sound stays in this page:
// nothing is recorded or sent.

import { audioCtx } from "./audition";
import { Detector, FRAME, type Detection } from "./detector";
import { VOICE_FRAME, VoiceEar, detectPitch } from "./voice";

const EVERY_MS = 25;
const VOICE_EVERY_MS = 40;

export interface Heard extends Detection {
  /** What a voice sings, as a MIDI number with cents; null when nothing is sung or a piano is heard. */
  pitch: number | null;
}

export interface Listener {
  stop: () => void;
  /** Hear nothing for a while, e.g. while the page itself sounds. */
  deafen: (ms: number) => void;
}

/** Why the microphone can't be used, for the user. */
export function reason(e: unknown): string {
  if (!navigator.mediaDevices?.getUserMedia) return "Browsers allow the microphone only on localhost or over https. Play on the on-screen keys here.";
  const name = e instanceof DOMException ? e.name : "";
  if (name === "NotAllowedError") return "The microphone isn't allowed for this page. Allow it in the browser and try again, or play on the on-screen keys.";
  if (name === "NotFoundError") return "No microphone was found. Play on the on-screen keys.";
  return "The microphone couldn't be opened. Play on the on-screen keys.";
}

/**
 * Asks for the microphone (the browser shows its own question) and listens for a piano or a voice. `expected` are the
 * notes to strike now, `holding` those struck that have to go on sounding.
 */
export async function listen(
  what: "piano" | "voice",
  expected: () => readonly number[],
  holding: () => readonly number[],
  hear: (d: Heard) => void,
  ended: () => void,
): Promise<Listener> {
  if (!navigator.mediaDevices?.getUserMedia) throw new Error("no microphone here");
  const stream = await navigator.mediaDevices.getUserMedia({
    // Made for speech: they would take a piano for noise, and change a voice's loudness as it holds a note
    audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
  });
  const ac = audioCtx();
  if (ac.state === "suspended") await ac.resume().catch(() => undefined);
  const source = ac.createMediaStreamSource(stream);
  const analyser = ac.createAnalyser();
  const size = what === "piano" ? FRAME : VOICE_FRAME;
  analyser.fftSize = size;
  source.connect(analyser);
  const samples = new Float32Array(size);
  const piano = what === "piano" ? new Detector(ac.sampleRate) : null;
  const voice = what === "voice" ? new VoiceEar() : null;
  let deafUntil = 0;
  const timer = setInterval(() => {
    const now = performance.now();
    if (now < deafUntil) {
      // Whatever has to sound is taken to: the page plays it
      hear({ right: [], wrong: null, level: 0, sounding: [...holding()], pitch: null });
      return;
    }
    analyser.getFloatTimeDomainData(samples);
    if (piano) hear({ ...piano.hear(samples, expected(), now, holding()), pitch: null });
    else if (voice) {
      let rms = 0;
      for (const x of samples) rms += x * x;
      hear(voice.hear(detectPitch(samples, ac.sampleRate), Math.min(1, Math.sqrt(rms / size) * 6), expected(), holding(), now));
    }
  }, what === "piano" ? EVERY_MS : VOICE_EVERY_MS);
  let stopped = false;
  const stop = () => {
    if (stopped) return;
    stopped = true;
    clearInterval(timer);
    source.disconnect();
    analyser.disconnect();
    stream.getTracks().forEach((t) => t.stop());
  };
  for (const track of stream.getTracks()) {
    track.addEventListener("ended", () => {
      if (stopped) return;
      stop();
      ended();
    }, { once: true });
  }
  return {
    stop,
    deafen: (ms) => {
      deafUntil = performance.now() + ms;
      piano?.reset();
      voice?.reset();
    },
  };
}
