"""
R2: measures how well the R1 pages are read. Scans every page through the ROG the way the
app does (scan_pages.py, with the app's Python), then scores each reading against its right
answer and writes runs/<date>-homr-<version>/report.md and report.json.

    ../homr/.venv/bin/python bench/r1/measure.py run          # scan and score
    ../homr/.venv/bin/python bench/r1/measure.py score <run>  # score an earlier run again
    ../homr/.venv/bin/python bench/r1/measure.py run --set h1 --reader handwritten

--set picks the pages (r1, or h1 for the handwritten pages in bench/h1) and where runs go.
--reader rog scans through the ROG the way the app does; --reader handwritten reads each page
here with the homr fork's handwriting reader (python -m homr.handwritten) and also counts the
staves it found against the staves drawn.

Per page: wrong or missed notes, extra notes (pitch, length and accidental must all match),
OMR-NED and its pitch and rhythm parts (homr's scoring, notes and rests only), bars that
don't add up in the reading, parts found, and seconds.
"""

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parents[1]
BENCH = HERE.parent
DEFAULT_HOMR = APP.parent / "homr"
ROG = os.environ.get("ROG_AI_URL", "http://rog-ai:8090")


def _group(page: Path) -> str:
    source = page / "source.json"
    if page.name.startswith("h1-") and source.exists():
        return json.loads(source.read_text(encoding="utf-8"))["kind"]
    number = int(page.name.split("-")[1])
    return "engraved" if number <= 10 else "engraved, look added" if number <= 14 else "real"


def _staves(page: Path, run: Path) -> dict:
    """Staves drawn (source.json) and found (the handwriting reader's .staves.json), for H1."""
    source, found = page / "source.json", run / f"{page.name}.staves.json"
    if not page.name.startswith("h1-") or not source.exists():
        return {}
    row = {"staves": json.loads(source.read_text(encoding="utf-8"))["staves"]}
    if found.exists():
        row["staves_found"] = json.loads(found.read_text(encoding="utf-8"))["staves"]
    return row


def _homr_on_rog() -> str:
    found = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "rog-ai",
         "ls -d ~/sheet-piano-rog/.venv/lib/python3*/site-packages/homr-*.dist-info"],
        capture_output=True, text=True, timeout=30,
    ).stdout.strip()
    return found.rsplit("+", 1)[-1].split(".")[0] if "+" in found else "unknown"


def _score_page(answer: str, reading: str) -> dict:
    from homr.transformer.vocabulary import nonote
    from validation.ned_score import _events_for_parts, _ned_from_parts, _parse_output

    expected, actual = _parse_output(answer, reading, notes_and_rests_only=True)
    ned = _ned_from_parts(expected, actual)
    events = _events_for_parts(expected, actual)
    notes = sum(1 for e in events if e["exp_pitch"] not in (None, nonote))
    wrong = sum(1 for e in events if e["event_type"] != "match" and e["exp_pitch"] not in (None, nonote))
    extra = sum(1 for e in events if e["event_type"] == "insert" and e["act_pitch"] not in (None, nonote))
    return {
        "notes": notes, "wrong_or_missed": wrong, "extra": extra,
        "ned": round(100 * ned.ned, 1), "pitch_ned": round(100 * ned.pitch_ned, 1),
        "rhythm_ned": round(100 * ned.rhythm_ned, 1),
        "parts": [len(expected), len(actual)],
    }


def _unread_page(answer: str) -> dict:
    """What a page with no reading scores: every answer note missed, nothing right."""
    from homr.transformer.vocabulary import nonote
    from validation.ned_score import _events_for_parts, _parse_output

    expected, actual = _parse_output(answer, answer, notes_and_rests_only=True)
    notes = sum(1 for e in _events_for_parts(expected, actual) if e["exp_pitch"] not in (None, nonote))
    return {"notes": notes, "wrong_or_missed": notes, "extra": 0, "ned": 100.0, "pitch_ned": 100.0,
            "rhythm_ned": 100.0, "bars_off": None, "parts": [len(expected), 0]}


def _stem_flags(pages: Path, run: Path, names: list[str]) -> dict:
    """How many H1 pages with stemless notes (source.json mistakes) have a reading carrying a
    `stem: none` comment, and how many pages without that mistake have one anyway."""
    stemless = flagged = without = 0
    for name in names:
        mistakes = json.loads((pages / name / "source.json").read_text(encoding="utf-8")).get("mistakes", [])
        reading = run / f"{name}.musicxml"
        has = reading.exists() and "stem: none" in reading.read_text(encoding="utf-8")
        if "notes without stems" in mistakes:
            stemless += 1
            flagged += has
        else:
            without += has
    return {"flagged": flagged, "stemless_pages": stemless, "flagged_without": without}


def score(run: Path, pages: Path) -> dict:
    sys.path.insert(0, str(HERE))
    from build import _bars_add_up

    timings = json.loads((run / "timings.json").read_text(encoding="utf-8"))
    rows = []
    for page in sorted(p for p in pages.iterdir() if p.is_dir()):
        row = {"page": page.name, "group": _group(page), **timings.get(page.name, {}), **_staves(page, run)}
        reading = run / f"{page.name}.musicxml"
        if reading.exists():
            row.update(_score_page((page / "answer.musicxml").read_text(encoding="utf-8"),
                                   reading.read_text(encoding="utf-8")))
            try:
                row["bars_off"] = len({p.split(":")[0].split("bar ")[1] for p in _bars_add_up(reading)})
            except Exception as exc:  # a reading music21 can't parse
                row["bars_off"] = None
                row["bars_error"] = str(exc)
        else:
            # A page that wasn't read misses every note of its answer, so failures can't flatter a reader.
            row.update(_unread_page((page / "answer.musicxml").read_text(encoding="utf-8")))
            row["read"] = False
        rows.append(row)

    read = [r for r in rows if r.get("read", True)]
    summary = {
        "pages": len(rows), "read": len(read),
        "wrong_or_missed_per_page": round(statistics.mean(r["wrong_or_missed"] for r in rows), 1) if rows else None,
        "extra_per_page": round(statistics.mean(r["extra"] for r in rows), 1) if rows else None,
        "note_accuracy": round(100 * (1 - sum(r["wrong_or_missed"] for r in rows) / sum(r["notes"] for r in rows)), 1) if rows else None,
        "by_group": {
            g: {
                "pages": len(rs),
                "wrong_or_missed_per_page": round(statistics.mean(r["wrong_or_missed"] for r in rs), 1),
                "ned": round(statistics.mean(r["ned"] for r in rs), 1),
            }
            for g in dict.fromkeys(r["group"] for r in rows)
            if (rs := [r for r in rows if r["group"] == g])
        },
    }
    if len(read) < len(rows):
        summary["failed_pages"] = [r["page"] for r in rows if not r.get("read", True)]
    if drawn := [r for r in rows if "staves" in r]:
        summary["staves"] = sum(r["staves"] for r in drawn)
        summary["staves_found"] = sum(r.get("staves_found", 0) for r in drawn)
    if drawn:
        summary["stem_flags"] = _stem_flags(pages, run, [r["page"] for r in drawn])
    meta = json.loads((run / "run.json").read_text(encoding="utf-8")) if (run / "run.json").exists() else {}
    report = {**meta, "summary": summary, "pages": rows}
    (run / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (run / "report.md").write_text(_markdown(report), encoding="utf-8")
    return report


def _markdown(report: dict) -> str:
    s = report["summary"]
    lines = [
        f"# {'H1' if report.get('set') == 'h1' else 'R2'} measure, {report.get('date', '?')}, "
        f"homr {report.get('homr', '?')}" + (f", reader {report['reader']}" if report.get("reader") else ""), "",
        f"{s['read']} of {s['pages']} pages read. Notes right: {s['note_accuracy']} %. "
        f"Wrong or missed notes a page: {s['wrong_or_missed_per_page']}; extra notes a page: {s['extra_per_page']}"
        + (f"; staves found: {s['staves_found']} of {s['staves']}." if "staves" in s else "."), "",
        "| Group | Pages | Wrong or missed a page | OMR-NED % |", "|---|---|---|---|",
    ]
    if s.get("failed_pages"):
        lines[4:4] = [f"Pages not read (counted as all notes missed): {', '.join(s['failed_pages'])}.", ""]
    if "stem_flags" in s:
        f = s["stem_flags"]
        lines[4:4] = [(f"Stem flags: {f['flagged']} of {f['stemless_pages']} pages with stemless notes flagged, "
                       f"{f['flagged_without']} pages flagged without any."), ""]
    lines += [f"| {g} | {v['pages']} | {v['wrong_or_missed_per_page']} | {v['ned']} |" for g, v in s["by_group"].items()]
    lines += ["", "| Page | Notes | Wrong or missed | Extra | NED % | Pitch % | Rhythm % | Bars off | Parts (answer/read) | s |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for r in report["pages"]:
        if not r.get("read", True):
            lines.append(f"| {r['page']} | {r['notes']} | {r['wrong_or_missed']} (not read: {r.get('error', '?')}) | 0 | 100.0 | "
                         f"100.0 | 100.0 | | {r['parts'][0]}/0 | {r.get('seconds', '')} |")
            continue
        lines.append(f"| {r['page']} | {r['notes']} | {r['wrong_or_missed']} | {r['extra']} | {r['ned']} | "
                     f"{r['pitch_ned']} | {r['rhythm_ned']} | {r['bars_off']} | {r['parts'][0]}/{r['parts'][1]} | {r.get('seconds', '')} |")
    return "\n".join(lines) + "\n"


def _read_handwritten(pages: Path, folder: Path, homr: Path) -> None:
    """Reads every page here with the homr fork's handwriting reader and keeps its .musicxml
    and .staves.json in the run folder."""
    import shutil
    import tempfile

    timings = {}
    for page in sorted(p for p in pages.iterdir() if p.is_dir()):
        image = next(page.glob("page.*"))
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / f"{page.name}{image.suffix}"
            shutil.copy(image, copy)
            started = time.monotonic()
            done = subprocess.run([str(homr / ".venv/bin/python"), "-m", "homr.handwritten", str(copy)],
                                  cwd=homr, capture_output=True, text=True)
            seconds = round(time.monotonic() - started, 1)
            for suffix in (".musicxml", ".staves.json"):
                made = copy.with_suffix(suffix)
                if made.exists():
                    shutil.copy(made, folder / f"{page.name}{suffix}")
        timings[page.name] = {"seconds": seconds}
        if done.returncode != 0:
            timings[page.name]["error"] = (done.stderr.strip().splitlines() or ["failed"])[-1]
        print(f"{page.name}: {seconds} s {timings[page.name].get('error', '')}", flush=True)
    (folder / "timings.json").write_text(json.dumps(timings, indent=2) + "\n", encoding="utf-8")


def run(set_name: str, reader: str, homr: Path) -> Path:
    pages, runs = BENCH / set_name / "pages", BENCH / set_name / "runs"
    version = _homr_on_rog() if reader == "rog" else _local_homr(homr)
    stamp = time.strftime("%Y-%m-%d-%H%M")
    folder = runs / f"{stamp}-{reader}-homr-{version}"
    folder.mkdir(parents=True)
    meta = {"date": stamp, "set": set_name, "reader": reader, "homr": version, "rog": ROG if reader == "rog" else None}
    (folder / "run.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    if reader == "rog":
        subprocess.run([str(APP / ".venv/bin/python"), str(HERE / "scan_pages.py"), str(folder), str(pages)],
                       cwd=APP, env={**os.environ, "ROG_AI_URL": ROG}, check=True)
    else:
        _read_handwritten(pages, folder, homr)
    return folder


def _local_homr(homr: Path) -> str:
    head = subprocess.run(["git", "-C", str(homr), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    dirty = subprocess.run(["git", "-C", str(homr), "status", "--porcelain"], capture_output=True, text=True).stdout
    return head.stdout.strip() + ("+changes" if dirty.strip() else "")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["run", "score"])
    parser.add_argument("folder", nargs="?", type=Path, help="an earlier run, for score")
    parser.add_argument("--homr", type=Path, default=DEFAULT_HOMR, help="checkout of the homr fork")
    parser.add_argument("--set", default="r1", choices=["r1", "h1"], help="which pages to measure")
    parser.add_argument("--reader", default="rog", choices=["rog", "handwritten"], help="who reads the pages")
    args = parser.parse_args()
    sys.path.insert(0, str(args.homr.resolve()))
    folder = run(args.set, args.reader, args.homr.resolve()) if args.command == "run" else args.folder
    report = score(folder, BENCH / args.set / "pages")
    print((folder / "report.md").read_text(encoding="utf-8"))
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
