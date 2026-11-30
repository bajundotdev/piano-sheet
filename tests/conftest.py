"""Shared fixtures. app.config reads the environment at import time, so it is set up here first."""

import os
import shutil
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"

# Scores written by the API go to a throwaway folder, never /data or the compose volume.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="sheet-piano-test-")
os.environ["SAMPLES_DIR"] = str(SAMPLES)
# The test client comes in by port 80 as "testserver": it is the admin, if not said otherwise
os.environ["ADMIN_PORT"] = "80"
os.environ["ADMIN_HOSTS"] = "testserver,localhost"
# Outside Docker, use the SoundFont the soundfont service downloaded into ./soundfonts.
if not Path(os.environ.get("SOUNDFONT_DIR", "/soundfonts")).is_dir():
    os.environ["SOUNDFONT_DIR"] = str(ROOT / "soundfonts")

from app import synth  # noqa: E402  (after the environment is set)

HAS_SYNTH = synth.soundfont_ready() and shutil.which("fluidsynth") is not None


def pytest_collection_modifyitems(config, items):
    if HAS_SYNTH:
        return
    skip = pytest.mark.skip(reason="needs FluidSynth and the SoundFont; run the suite in Docker")
    for item in items:
        if "synth" in item.keywords:
            item.add_marker(skip)


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(os.environ["DATA_DIR"], ignore_errors=True)


SATB = """X:1
T:Test Chorale
C:Tester
M:4/4
L:1/4
Q:1/4=90
%%score [ S A ] { R | L }
K:C
V:S clef=treble name="Soprano" sname="S."
V:A clef=alto name="Alto" sname="A."
V:R clef=treble name="Piano"
V:L clef=bass
[V:S] E F G2 | c4 |]
w: Hal-le-lu-jah
[V:A] C D E2 | G4 |]
w: Glo-ry, praise
[V:R] [CEG]4 | [CEG]4 |]
[V:L] C,4 | C,4 |]
"""


@pytest.fixture
def satb_abc(tmp_path: Path) -> Path:
    p = tmp_path / "satb.abc"
    p.write_text(SATB)
    return p


@pytest.fixture
def satb_xml(tmp_path: Path, satb_abc: Path) -> Path:
    from app import abc

    return abc.to_musicxml(satb_abc, tmp_path / "satb.musicxml")
