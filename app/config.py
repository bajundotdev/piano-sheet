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
# Who comes in by the admin port may change everything; on any other port the app is for looking, listening and playing
ADMIN_PORT = int(os.environ.get("ADMIN_PORT", "8000"))
GUEST_PORT = int(os.environ.get("GUEST_PORT", "8080"))  # 0: no guests


def _addresses(name: str) -> list[str]:
    return [a.strip() for a in os.environ.get(name, "").split(",") if a.strip()] or ["0.0.0.0"]  # noqa: S104


# Which addresses to listen on. In a container of its own that is all of them, and what is published decides who can
# come in; sharing the host's network, name them.
ADMIN_LISTEN = _addresses("ADMIN_LISTEN")
GUEST_LISTEN = _addresses("GUEST_LISTEN")
# The names the admin port answers to, against other sites in the same browser
ADMIN_HOSTS = frozenset(
    h.strip().lower() for h in os.environ.get("ADMIN_HOSTS", "localhost,127.0.0.1,::1").split(",") if h.strip()
)
GUEST_JOBS = max(1, int(os.environ.get("GUEST_JOBS", "2")))
# FluidSynth runs at once when the staves of a score are rendered one by one, for the parts mixer
STEM_JOBS = max(1, int(os.environ.get("STEM_JOBS", "3")))
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "40"))
OMR_TIMEOUT_S = int(os.environ.get("OMR_TIMEOUT_S", "900"))
# Render the sound of every piano key after starting, so that none is late on its first press
WARM_NOTES = os.environ.get("WARM_NOTES", "0").strip().lower() in {"1", "true", "yes", "on"}
ANNOTATE_SCANS = os.environ.get("ANNOTATE_SCANS", "1").strip().lower() not in {"0", "false", "no", "off"}
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "").strip()

NOTATION_EXT = {".abc": "abc", ".musicxml": "musicxml", ".xml": "musicxml", ".mxl": "mxl", ".mei": "mei", ".krn": "humdrum"}
SCAN_EXT = {".png", ".jpg", ".jpeg", ".pdf"}
