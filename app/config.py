import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
SCORES_DIR = DATA_DIR / "scores"
SAMPLES_DIR = Path(os.environ.get("SAMPLES_DIR", Path(__file__).resolve().parent.parent / "samples"))
# The built UI (web/ → `npm run build` → web/dist); the Docker image builds it in a node stage.
WEB_DIR = Path(os.environ.get("WEB_DIR", Path(__file__).resolve().parent.parent / "web" / "dist"))
SOUNDFONT_DIR = Path(os.environ.get("SOUNDFONT_DIR", "/soundfonts"))
SOUNDFONT = Path(os.environ.get("SOUNDFONT", SOUNDFONT_DIR / "SalamanderGrandPiano.sf2"))
SOUNDFONT_URL = os.environ.get(
    "SOUNDFONT_URL",
    "https://freepats.zenvoid.org/Piano/SalamanderGrandPiano/SalamanderGrandPiano-SF2-V3+20200602.tar.xz",
)
SYNTH_GAIN = float(os.environ.get("SYNTH_GAIN", "1.2"))
SAMPLE_RATE = int(os.environ.get("SAMPLE_RATE", "44100"))
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "40"))
OMR_TIMEOUT_S = int(os.environ.get("OMR_TIMEOUT_S", "900"))
# Render the sound of every piano key after starting, so that none is late on its first press
WARM_NOTES = os.environ.get("WARM_NOTES", "0").strip().lower() in {"1", "true", "yes", "on"}
ANNOTATE_SCANS = os.environ.get("ANNOTATE_SCANS", "1").strip().lower() not in {"0", "false", "no", "off"}
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "").strip()

NOTATION_EXT = {".abc": "abc", ".musicxml": "musicxml", ".xml": "musicxml", ".mxl": "mxl", ".mei": "mei", ".krn": "humdrum"}
SCAN_EXT = {".png", ".jpg", ".jpeg", ".pdf"}
