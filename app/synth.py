"""FluidSynth offline rendering of MIDI to a grand-piano WAV."""

import shutil
import subprocess
from pathlib import Path

from .config import SAMPLE_RATE, SOUNDFONT, SYNTH_GAIN


class SynthError(RuntimeError):
    pass


def soundfont_ready() -> bool:
    return SOUNDFONT.is_file() and SOUNDFONT.stat().st_size > 1_000_000


def render_wav(midi_path: Path, wav_path: Path) -> Path:
    if not soundfont_ready():
        raise SynthError(
            f"No SoundFont at {SOUNDFONT}. Run `docker compose up soundfont` or drop an .sf2 into ./soundfonts."
        )
    if shutil.which("fluidsynth") is None:
        raise SynthError("fluidsynth is not installed in this container.")
    tmp = wav_path.with_suffix(".part.wav")
    cmd = [
        "fluidsynth", "-ni", "-q",
        "-g", str(SYNTH_GAIN),
        "-r", str(SAMPLE_RATE),
        "-T", "wav",
        "-F", str(tmp),
        str(SOUNDFONT),
        str(midi_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0 or not tmp.exists():
        raise SynthError(f"FluidSynth failed: {(proc.stderr or proc.stdout).strip()[-500:]}")
    tmp.replace(wav_path)
    return wav_path
