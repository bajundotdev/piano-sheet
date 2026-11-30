// The microphone, listened to for the notes a game waits for. The sound stays in this page: nothing is recorded or sent.

import { audioCtx } from "./audition";
import { Detector, FRAME, type Detection } from "./detector";

const EVERY_MS = 25;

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

/** Asks for the microphone; the browser shows its own question. */
export async function listen(expected: () => readonly number[], hear: (d: Detection) => void, ended: () => void): Promise<Listener> {
  if (!navigator.mediaDevices?.getUserMedia) throw new Error("no microphone here");
  const stream = await navigator.mediaDevices.getUserMedia({
    // Made for speech: they would take a piano for noise
    audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
  });
  const ac = audioCtx();
  if (ac.state === "suspended") await ac.resume().catch(() => undefined);
  const source = ac.createMediaStreamSource(stream);
  const analyser = ac.createAnalyser();
  analyser.fftSize = FRAME;
  source.connect(analyser);
  const detector = new Detector(ac.sampleRate);
  const samples = new Float32Array(FRAME);
  let deafUntil = 0;
  const timer = setInterval(() => {
    const now = performance.now();
    if (now < deafUntil) return;
    analyser.getFloatTimeDomainData(samples);
    hear(detector.hear(samples, expected(), now));
  }, EVERY_MS);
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
      detector.reset();
    },
  };
}
