"""
H1: Bajun's handwritten pages with their right answers, to measure the handwriting reader.
The answer is what was meant (the page corrected); the mistakes the page has as written are
listed in its source.json. Kept out of git like R1; MANIFEST.sha256 is in git.

    ../homr/.venv/bin/python bench/h1/h1.py add <image> <answer.musicxml> --kind freeform \\
        --staves 1 [--blocks 1] [--mistake "notes without stems" ...]
    ../homr/.venv/bin/python bench/h1/h1.py check     # bars add up; the manifest, once frozen
    ../homr/.venv/bin/python bench/h1/h1.py freeze    # writes MANIFEST.sha256; add then refuses

H1_ROOT moves the set elsewhere (the tests use it).
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "r1"))

from build import _bars_add_up  # noqa: E402

ROOT = Path(os.environ.get("H1_ROOT", HERE))
PAGES = ROOT / "pages"
MANIFEST = ROOT / "MANIFEST.sha256"
KINDS = ("freeform", "freeform-board", "photo")


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "page"


def _files() -> list[Path]:
    return sorted(p for p in PAGES.rglob("*") if p.is_file()) if PAGES.exists() else []


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def add(image: Path, answer: Path, kind: str, staves: int, blocks: int, mistakes: list[str]) -> Path:
    if MANIFEST.exists():
        raise SystemExit("The set is frozen (MANIFEST.sha256); pages can't be added any more.")
    PAGES.mkdir(parents=True, exist_ok=True)
    number = len([p for p in PAGES.iterdir() if p.is_dir()]) + 1
    folder = PAGES / f"h1-{number:02d}-{_slug(image.stem)}"
    folder.mkdir()
    shutil.copy(image, folder / f"page{image.suffix.lower()}")
    shutil.copy(answer, folder / "answer.musicxml")
    source = {"kind": kind, "staves": staves, "blocks": blocks, "mistakes": mistakes,
              "drawn": datetime.date.today().isoformat(), "from": image.name}
    (folder / "source.json").write_text(json.dumps(source, indent=2) + "\n", encoding="utf-8")
    print(f"added {folder.name}")
    return folder


def check() -> bool:
    ok = True
    if MANIFEST.exists():
        expected = dict(line.split("  ", 1)[::-1] for line in MANIFEST.read_text(encoding="utf-8").splitlines())
        found = {str(p.relative_to(ROOT)): _sha256(p) for p in _files()}
        for path in sorted(set(expected) | set(found)):
            if expected.get(path) != found.get(path):
                print(f"CHANGED {path}")
                ok = False
    for page in sorted(p for p in PAGES.iterdir() if p.is_dir()) if PAGES.exists() else []:
        problems = _bars_add_up(page / "answer.musicxml")
        for problem in problems:
            print(f"BARS    {page.name}: {problem}")
        ok = ok and not problems
        if not problems:
            print(f"ok      {page.name}")
    return ok


def freeze() -> None:
    if not check():
        raise SystemExit("Not frozen: fix the problems above first.")
    MANIFEST.write_text("".join(f"{_sha256(p)}  {p.relative_to(ROOT)}\n" for p in _files()), encoding="utf-8")
    print(f"frozen: {len(_files())} files")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    a = sub.add_parser("add")
    a.add_argument("image", type=Path)
    a.add_argument("answer", type=Path)
    a.add_argument("--kind", choices=KINDS, required=True)
    a.add_argument("--staves", type=int, required=True)
    a.add_argument("--blocks", type=int, default=1)
    a.add_argument("--mistake", action="append", default=[])
    sub.add_parser("check")
    sub.add_parser("freeze")
    args = parser.parse_args()
    if args.command == "add":
        add(args.image, args.answer, args.kind, args.staves, args.blocks, args.mistake)
    elif args.command == "check":
        sys.exit(0 if check() else 1)
    else:
        freeze()


if __name__ == "__main__":
    main()
