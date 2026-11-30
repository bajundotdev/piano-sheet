// Where the playhead is: at the audio, or where a game has moved it.

import { el } from "./dom";
import { state } from "./state";

export const playhead = (): number => state.at ?? el.audio.currentTime * 1000;
/** Something moves the playhead: the audio or a game. */
export const moving = (): boolean => state.at !== null || !el.audio.paused;
