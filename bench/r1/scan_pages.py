"""
Reads every R1 page the way the app reads a scan: the ROG worker (homr on the GPU, with the
annotations), then the app's mending of silent bars. Run with the app's Python; measure.py
calls it.

    ROG_AI_URL=http://rog-ai:8090 .venv/bin/python bench/r1/scan_pages.py <out dir> [<pages dir>]
"""

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from app import rog_client, silent  # noqa: E402


def main() -> None:
    out = Path(sys.argv[1])
    pages = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / "pages"
    out.mkdir(parents=True, exist_ok=True)
    timings = {}
    for page in sorted(p for p in pages.iterdir() if p.is_dir()):
        image = next(page.glob("page.*"))
        with tempfile.TemporaryDirectory() as tmp:
            scan = Path(tmp) / f"{page.name}{image.suffix}"
            shutil.copy(image, scan)
            started = time.monotonic()
            try:
                xml, _summary = rog_client.omr_and_annotate(scan)
            except Exception as exc:  # one failing page shouldn't stop the run
                timings[page.name] = {"seconds": round(time.monotonic() - started, 1), "error": str(exc)}
                print(f"{page.name}: FAILED {exc}", flush=True)
                continue
            seconds = time.monotonic() - started
            target = out / f"{page.name}.musicxml"
            target.write_bytes(xml)
            mended = silent.mend(target)
        timings[page.name] = {"seconds": round(seconds, 1), "silent_bars_mended": mended}
        print(f"{page.name}: {seconds:.1f} s", flush=True)
    (out / "timings.json").write_text(json.dumps(timings, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
