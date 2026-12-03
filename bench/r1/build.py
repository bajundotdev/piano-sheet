"""
R1: a frozen test set of 20 public-domain pages, each with its right answer, to measure how
well scans are read (R2). See README.md.

Run with the Python of the homr fork (it has music21, Verovio, the degradations and the
OMR-NED scoring); the ABC samples are converted with this app's own converter:

    ../homr/.venv/bin/python bench/r1/build.py build     # makes pages/ and MANIFEST.sha256
    ../homr/.venv/bin/python bench/r1/build.py check     # checksums, bars, scoring of each answer against itself

`build` refuses to touch a frozen set; `--force` makes it again.
"""

import argparse
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parents[1]
PAGES = HERE / "pages"
MANIFEST = HERE / "MANIFEST.sha256"
DEFAULT_HOMR = APP.parent / "homr"
MSCORE = Path("/Applications/MuseScore 4.app/Contents/MacOS/mscore")
PHOTOS_REPO = "https://github.com/liebharc/sheet-music-photos.git"
DPI = 200
A4_PX = (round(210 / 25.4 * DPI), round(297 / 25.4 * DPI))  # 1654 x 2339
SEED = 121

# Engraved pages: (source, renderer). Chorales are taken in Riemenschneider order, the first
# six with four voices that fit on one page in their renderer.
CHORALE_RENDERERS = ["leipzig", "leipzig", "bravura", "bravura", "petaluma", "musescore"]
SAMPLES = [  # (ABC file, keep the piano, renderer)
    ("ave-verum-satb.abc", True, "leipzig"),
    ("jesu-joy-satb.abc", True, "bravura"),
    ("greensleeves-satb.abc", False, "petaluma"),
    ("ode-to-joy-satb.abc", False, "leipzig"),
]
# A printed or photographed look on copies of four engraved pages: (page number, degradation)
LOOKS = [(1, "yellowed_paper"), (3, "old_print_photo"), (7, "phone_on_desk"), (9, "phone_music_stand_dim")]
# Hand-checked real pages of sheet-music-photos: (page, "scan" or "photo", bars to join).
# Each page once. Gallagher p2 is left out: its bar 5 is printed with 2¼ quarters in 2/4.
REAL = [
    # The answer has a barline in bar 4 that isn't printed (before the D that leads into the vamp)
    ("own-mister-gallagher-and-mister-shean-p1", "scan", [4]),
    ("own-mister-gallagher-and-mister-shean-p3", "photo", []),
    ("own-taint-so-honey-taint-so-p1", "photo", []),
    ("own-taint-so-honey-taint-so-p2", "scan", []),
    ("own-taint-so-honey-taint-so-p3", "photo", []),
    ("own-taint-so-honey-taint-so-p4", "scan", []),
]


@dataclass
class Page:
    id: str
    image: Path
    answer: Path
    source: dict


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git_head(repo: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


# ---------- right answers ----------


def _abc_without_piano(text: str) -> str:
    """Drops voices 5 and 6 (the piano) and their score grouping."""
    out, skip = [], False
    for line in text.splitlines():
        if m := re.match(r"\s*V:\s*(\S+)", line):
            skip = m.group(1) in {"5", "6"}
        if line.startswith("%%score"):
            line = "%%score [ 1 2 3 4 ]"
        if line.startswith("T:"):
            line = re.sub(r"\s*\+\s*Grand Piano \w+", "", line)
        if not skip:
            out.append(line)
    return "\n".join(out) + "\n"


def _abc_to_musicxml(abc: Path, keep_piano: bool, out: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / abc.name
        text = abc.read_text(encoding="utf-8")
        src.write_text(text if keep_piano else _abc_without_piano(text), encoding="utf-8")
        code = "import sys; from pathlib import Path; from app.abc import to_musicxml; to_musicxml(Path(sys.argv[1]), Path(sys.argv[2]))"
        subprocess.run([str(APP / ".venv/bin/python"), "-c", code, str(src), str(out)], cwd=APP, check=True)


def _chorales():
    from music21 import corpus

    for path in corpus.chorales.Iterator(numberingSystem="riemenschneider", returnType="filename"):
        score = corpus.parse(path)
        if len(score.parts) == 4:
            yield path, score


def _clean(answer: Path) -> None:
    """Takes out what shouldn't be drawn: metronome marks (the PNG converter can't draw their
    note from Verovio's built-in font, it would show a box) and the copyright line of the
    encoding. Neither is scored."""
    import xml.etree.ElementTree as ET

    text = answer.read_text(encoding="utf-8")
    head = text[: text.index("<score-partwise")]
    root = ET.fromstring(text[len(head):])
    for parent in list(root.iter()):
        for child in list(parent):
            if (child.tag == "direction" and child.find(".//metronome") is not None) or child.tag == "rights" \
                    or (child.tag == "credit" and "©" in "".join(child.itertext())):
                parent.remove(child)
    ET.indent(root)
    answer.write_text(head + ET.tostring(root, encoding="unicode") + "\n", encoding="utf-8")


def _join_bars(answer: Path, bar: int) -> None:
    """Moves bar+1 into bar in every part and numbers the bars after it down by one."""
    import xml.etree.ElementTree as ET

    text = answer.read_text(encoding="utf-8")
    head = text[: text.index("<score-partwise")]
    root = ET.fromstring(text[len(head):])
    for part in root.iter("part"):
        measures = {m.get("number"): m for m in part.findall("measure")}
        first, second = measures[str(bar)], measures[str(bar + 1)]
        for child in list(second):
            if child.tag != "print":
                first.append(child)
        part.remove(second)
        for m in part.findall("measure"):
            if m.get("number", "").isdigit() and int(m.get("number")) > bar + 1:
                m.set("number", str(int(m.get("number")) - 1))
    ET.indent(root)
    answer.write_text(head + ET.tostring(root, encoding="unicode") + "\n", encoding="utf-8")


# ---------- images ----------


def _verovio_png(musicxml: Path, font: str, out: Path) -> bool:
    """One A4 page at 200 dpi; False if the music doesn't fit on one page."""
    import cairosvg
    import verovio

    tk = verovio.toolkit()
    for scale in range(45, 24, -5):
        tk.setOptions({
            "pageWidth": 2100, "pageHeight": 2970, "pageMarginTop": 100, "pageMarginBottom": 100,
            "pageMarginLeft": 100, "pageMarginRight": 100, "scale": scale, "font": font.capitalize(),
            "adjustPageHeight": False, "breaks": "auto", "footer": "none",
        })
        tk.loadFile(str(musicxml))
        if tk.getPageCount() == 1:
            cairosvg.svg2png(bytestring=tk.renderToSVG(1).encode(), write_to=str(out),
                             output_width=A4_PX[0], output_height=A4_PX[1], background_color="white")
            return True
    return False


def _musescore_png(musicxml: Path, out: Path) -> bool:
    from PIL import Image

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "page.png"
        subprocess.run([str(MSCORE), "-r", str(DPI), "-o", str(target), str(musicxml)],
                       check=True, capture_output=True)
        pages = sorted(Path(tmp).glob("page*.png"))
        if len(pages) != 1:
            return False
        image = Image.open(pages[0]).convert("RGBA")
        white = Image.new("RGBA", image.size, "white")
        Image.alpha_composite(white, image).convert("L").save(out)
    return True


def _render(musicxml: Path, renderer: str, out: Path) -> bool:
    return _musescore_png(musicxml, out) if renderer == "musescore" else _verovio_png(musicxml, renderer, out)


def _degrade(src: Path, name: str, out: Path, seed: int) -> None:
    import cv2
    import numpy as np
    from validation.degradations import VARIANTS

    image = cv2.imread(str(src), cv2.IMREAD_COLOR)
    result = VARIANTS[name](image, np.random.default_rng(seed))
    cv2.imwrite(str(out), result, [cv2.IMWRITE_JPEG_QUALITY, 92])


def _rasterize(pdf: Path, out: Path) -> None:
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(pdf)
    document[0].render(scale=DPI / 72, grayscale=True).to_pil().save(out)
    document.close()


# ---------- building ----------


def _new_page(number: int, slug: str) -> Path:
    folder = PAGES / f"r1-{number:02d}-{slug}"
    folder.mkdir(parents=True)
    return folder


def _write_source(folder: Path, source: dict) -> None:
    (folder / "source.json").write_text(json.dumps(source, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def build(homr: Path, photos: Path) -> None:
    from music21 import __version__ as m21_version
    import verovio

    tools = {"music21": m21_version, "verovio": verovio.toolkit().getVersion(), "homr fork": _git_head(homr)}
    number = 0
    engraved: dict[int, Path] = {}

    # 1-6: Bach chorales
    chorales = _chorales()
    for renderer in CHORALE_RENDERERS:
        while True:
            path, score = next(chorales)
            bwv = Path(str(path)).stem
            with tempfile.TemporaryDirectory() as tmp:
                xml = Path(tmp) / "answer.musicxml"
                score.write("musicxml", fp=str(xml))
                _clean(xml)
                png = Path(tmp) / "page.png"
                if not _render(xml, renderer, png):
                    continue
                number += 1
                folder = _new_page(number, f"chorale-{bwv.replace('.', '-')}-{renderer}")
                shutil.copy(xml, folder / "answer.musicxml")
                shutil.copy(png, folder / "page.png")
            _write_source(folder, {
                "kind": "engraved", "music": f"J. S. Bach, chorale {bwv}", "from": f"music21 corpus ({path.name if hasattr(path, 'name') else path})",
                "licence": "Music public domain. Encoding by Margaret Greentree (jsbchorales.net), "
                           "shipped with music21 'used by permission'; keep this set private",
                "renderer": renderer, "tools": tools,
            })
            engraved[number] = folder
            break

    # 7-10: the app's SATB samples
    for abc, keep_piano, renderer in SAMPLES:
        with tempfile.TemporaryDirectory() as tmp:
            xml = Path(tmp) / "answer.musicxml"
            _abc_to_musicxml(APP / "samples" / abc, keep_piano, xml)
            _clean(xml)
            png = Path(tmp) / "page.png"
            if not _render(xml, renderer, png):
                raise SystemExit(f"{abc} doesn't fit on one page with {renderer}")
            number += 1
            folder = _new_page(number, f"{Path(abc).stem}{'-piano' if keep_piano else ''}-{renderer}")
            shutil.copy(xml, folder / "answer.musicxml")
            shutil.copy(png, folder / "page.png")
        _write_source(folder, {
            "kind": "engraved", "music": f"samples/{abc}" + (" with its piano reduction" if keep_piano else ", voices only"),
            "from": "this repository, converted by app.abc", "licence": "Public domain music; own arrangement",
            "renderer": renderer, "tools": tools,
        })
        engraved[number] = folder

    # 11-14: printed or photographed look on copies
    for page, name in LOOKS:
        src = engraved[page]
        number += 1
        folder = _new_page(number, f"{src.name.split('-', 2)[2]}-{name.replace('_', '-')}")
        _degrade(src / "page.png", name, folder / "page.jpg", SEED + number)
        shutil.copy(src / "answer.musicxml", folder / "answer.musicxml")
        _write_source(folder, {
            "kind": "engraved, look added", "copy of": src.name, "degradation": name,
            "seed": SEED + number, "from": "homr fork validation/degradations.py", "tools": tools,
        })

    # 15-20: real scans and phone photos, checked by hand
    if not (photos / "scans").is_dir():
        subprocess.run(["git", "clone", "--depth", "1", PHOTOS_REPO, str(photos)], check=True)
    commit = _git_head(photos)
    for page, kind, joins in REAL:
        scan = photos / "scans" / page
        meta = json.loads((scan / "meta.json").read_text(encoding="utf-8"))
        number += 1
        folder = _new_page(number, f"{page.removeprefix('own-')}-{kind}")
        if kind == "scan":
            _rasterize(scan / "page.pdf", folder / "page.png")
            licence = meta["source"]["license"]
        else:
            entry = json.loads((scan / "photos" / "photos.json").read_text(encoding="utf-8"))["photos"][0]
            shutil.copy(scan / "photos" / entry["file"], folder / "page.jpg")
            licence = entry["license"]
        shutil.copy(scan / "page.musicxml", folder / "answer.musicxml")
        for bar in sorted(joins, reverse=True):
            _join_bars(folder / "answer.musicxml", bar)
        _write_source(folder, {
            "kind": f"real {kind}", "music": f"{meta['source']['title']} ({meta['source']['published']})",
            "from": f"{PHOTOS_REPO} scans/{page} at {commit}", "licence": licence,
            "answer": "page.musicxml, checked by hand by the contributor"
            + (f"; bars {', '.join(f'{b} and {b + 1}' for b in joins)} joined into one, as printed" if joins else ""),
        })

    _write_manifest()
    print(f"Built {number} pages in {PAGES.relative_to(APP)}")


def _files() -> list[Path]:
    return sorted(p for p in PAGES.rglob("*") if p.is_file())


def _write_manifest() -> None:
    lines = [f"{_sha256(p)}  {p.relative_to(HERE)}" for p in _files()]
    MANIFEST.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------- checks ----------


def _bars_add_up(answer: Path) -> list[str]:
    """Bars of a part that don't fill their meter. The first and the last bar may be short, and
    a bar split by a repeat sign (4 and 4a) counts as one."""
    from music21 import converter

    problems = []
    score = converter.parse(str(answer))
    for i, part in enumerate(score.parts, 1):
        bars: list[list] = []  # [number, length, full]
        for measure in part.getElementsByClass("Measure"):
            meter = measure.getContextByClass("TimeSignature")
            full = meter.barDuration.quarterLength if meter else None
            if bars and bars[-1][0] == measure.number and measure.numberSuffix:
                bars[-1][1] += measure.duration.quarterLength
            else:
                bars.append([measure.number, measure.duration.quarterLength, full])
        for j, (number, length, full) in enumerate(bars):
            short_ok = j in (0, len(bars) - 1) and full is not None and length < full
            if full is not None and length != full and not short_ok:
                problems.append(f"part {i} bar {number}: {length} of {full} quarters")
    return problems


def check() -> bool:
    from validation.ned_score import compute_ned

    ok = True
    expected = dict(line.split("  ", 1)[::-1] for line in MANIFEST.read_text(encoding="utf-8").splitlines())
    found = {str(p.relative_to(HERE)): _sha256(p) for p in _files()}
    for path in sorted(set(expected) | set(found)):
        if expected.get(path) != found.get(path):
            ok = False
            print(f"CHANGED  {path}")
    pages = sorted(p for p in PAGES.iterdir() if p.is_dir())
    for page in pages:
        answer = page / "answer.musicxml"
        problems = _bars_add_up(answer)
        text = answer.read_text(encoding="utf-8")
        result = compute_ned(text, text)
        status = "ok" if not problems and result.distance == 0 else "FAIL"
        ok &= status == "ok"
        print(f"{status:4}  {page.name}: {result.kern_len} tokens, self distance {result.distance}"
              + (f", bars: {'; '.join(problems)}" if problems else ""))
    print(f"{len(pages)} pages, manifest {'unchanged' if all(expected.get(k) == v for k, v in found.items()) and expected.keys() == found.keys() else 'CHANGED'}")
    return ok and len(pages) == 20


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["build", "check"])
    parser.add_argument("--homr", type=Path, default=DEFAULT_HOMR, help="checkout of the homr fork")
    parser.add_argument("--photos", type=Path, help="checkout of sheet-music-photos (cloned if missing)")
    parser.add_argument("--force", action="store_true", help="make a frozen set again")
    args = parser.parse_args()
    sys.path.insert(0, str(args.homr.resolve()))

    if args.command == "build":
        if MANIFEST.exists() and not args.force:
            raise SystemExit("The set is frozen (MANIFEST.sha256). Use --force to make it again.")
        shutil.rmtree(PAGES, ignore_errors=True)
        build(args.homr.resolve(), (args.photos or args.homr / "datasets/sheet-music-photos").resolve())
    else:
        sys.exit(0 if check() else 1)


if __name__ == "__main__":
    main()
