"""
Measures H1 on the ROG in one command: copies the pages over, reads each with
`python -m homr.handwritten` (the worker's Python and CUDA libraries, the homr checkout in
~/handwritten/homr), copies the readings back to bench/h1/runs/<stamp>-handwritten-homr-<hash>-<reader>/
and scores them (report.md, report.json).

    ../homr/.venv/bin/python bench/h1/rog_run.py [--reader NAME] [--host rog-ai]

Without --reader the stock reader (model 617) reads the pages; with it, ~/handwritten/readers/NAME.
Pages and runs stay out of git. Never start this while a long job is using the ROG's GPU.
"""

import argparse
import json
import shlex
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "r1"))

import measure  # noqa: E402

WORKDIR = "$HOME/h1-run"
VENV = "$HOME/sheet-piano-rog/.venv"
HOMR = "$HOME/handwritten/homr"
LIBS = f"{VENV}/lib/python3.12/site-packages/nvidia"
LD_LIBRARY_PATH = f"{LIBS}/cu13/lib:{LIBS}/cudnn/lib"
STOCK = "stock-617"
PAGE_TIMEOUT = 600  # seconds one page may take to read


def run_remote(host: str, command: str, timeout: int | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host, command],
                          capture_output=True, text=True, timeout=timeout)


def copy(src: str, dst: str) -> None:
    """scp one file; either side may be host:path."""
    subprocess.run(["scp", "-q", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", src, dst], check=True)


def _read_command(image: str, reader: str | None) -> str:
    command = (f"cd {HOMR} && PYTHONDONTWRITEBYTECODE=1 LD_LIBRARY_PATH={LD_LIBRARY_PATH} PYTHONPATH={HOMR} "
               f"{VENV}/bin/python -m homr.handwritten {WORKDIR}/{shlex.quote(image)}")
    return command + (f" --reader $HOME/handwritten/readers/{shlex.quote(reader)}" if reader else "")


def _fetch(host: str, page: str, folder: Path, name: str) -> str | None:
    """Copies a page's readings back; returns an error when they are missing or by another reader."""
    try:
        for suffix in (".musicxml", ".staves.json"):
            copy(f"{host}:h1-run/{page}{suffix}", str(folder / f"{page}{suffix}"))
        got = json.loads((folder / f"{page}.staves.json").read_text(encoding="utf-8")).get("reader")
    except (subprocess.CalledProcessError, OSError, ValueError) as exc:
        return f"readings not copied back: {exc}"
    if got != name:
        (folder / f"{page}.musicxml").unlink(missing_ok=True)
        return f"reader mismatch: asked for {name}, the page was read by {got}"
    return None


def run(reader: str | None, host: str, pages: Path, runs: Path) -> Path:
    head = run_remote(host, f"git -C {HOMR} rev-parse --short HEAD")
    if head.returncode != 0 or not head.stdout.strip():
        raise SystemExit(f"Can't read the homr checkout on {host}: {head.stderr.strip()}")
    homr, name = head.stdout.strip(), reader or STOCK
    stamp = time.strftime("%Y%m%d-%H%M")
    folder = runs / f"{stamp}-handwritten-homr-{homr}-{name}"
    folder.mkdir(parents=True)
    meta = {"date": stamp, "set": "h1", "reader": name, "homr": homr, "host": host}
    (folder / "run.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    run_remote(host, f"rm -rf {WORKDIR} && mkdir -p {WORKDIR}")
    timings = {}
    for page in sorted(p for p in pages.iterdir() if p.is_dir()):
        image = next(page.glob("page.*"))
        remote = f"{page.name}{image.suffix}"
        copy(str(image), f"{host}:h1-run/{remote}")
        started = time.monotonic()
        error = None
        try:
            done = run_remote(host, _read_command(remote, reader), timeout=PAGE_TIMEOUT)
        except subprocess.TimeoutExpired:
            done, error = None, f"timed out after {PAGE_TIMEOUT} s"
        timings[page.name] = {"seconds": round(time.monotonic() - started, 1)}
        if done is not None:
            (folder / f"{page.name}.log").write_text(done.stdout + done.stderr, encoding="utf-8")
            if done.returncode == 0:
                error = _fetch(host, page.name, folder, name)
            else:
                lines = done.stderr.strip().splitlines()
                error = lines[-1] if lines else f"exit {done.returncode}"
        if error:
            timings[page.name]["error"] = error
        print(f"{page.name}: {timings[page.name]}", flush=True)
    (folder / "timings.json").write_text(json.dumps(timings, indent=2) + "\n", encoding="utf-8")
    measure.score(folder, pages)
    return folder


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reader", help="a reader in ~/handwritten/readers on the host; stock reader if left out")
    parser.add_argument("--host", default="rog-ai")
    args = parser.parse_args()
    folder = run(args.reader, args.host, HERE / "pages", HERE / "runs")
    print((folder / "report.md").read_text(encoding="utf-8"))
    print(f"run: {folder}")


if __name__ == "__main__":
    main()
