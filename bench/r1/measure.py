"""
R2: measures how well the R1 pages are read. Scans every page through the ROG the way the
app does (scan_pages.py, with the app's Python), then scores each reading against its right
answer and writes runs/<date>-homr-<version>/report.md and report.json.

    ../homr/.venv/bin/python bench/r1/measure.py run          # scan and score
    ../homr/.venv/bin/python bench/r1/measure.py score <run>  # score an earlier run again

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
RUNS = HERE / "runs"
DEFAULT_HOMR = APP.parent / "homr"
ROG = os.environ.get("ROG_AI_URL", "http://rog-ai:8090")


def _group(page: str) -> str:
    number = int(page.split("-")[1])
    return "engraved" if number <= 10 else "engraved, look added" if number <= 14 else "real"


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


def score(run: Path) -> dict:
    sys.path.insert(0, str(HERE))
    from build import _bars_add_up

    timings = json.loads((run / "timings.json").read_text(encoding="utf-8"))
    rows = []
    for page in sorted(p for p in (HERE / "pages").iterdir() if p.is_dir()):
        row = {"page": page.name, "group": _group(page.name), **timings.get(page.name, {})}
        reading = run / f"{page.name}.musicxml"
        if reading.exists():
            row.update(_score_page((page / "answer.musicxml").read_text(encoding="utf-8"),
                                   reading.read_text(encoding="utf-8")))
            try:
                row["bars_off"] = len({p.split(":")[0].split("bar ")[1] for p in _bars_add_up(reading)})
            except Exception as exc:  # a reading music21 can't parse
                row["bars_off"] = None
                row["bars_error"] = str(exc)
        rows.append(row)

    read = [r for r in rows if "notes" in r]
    summary = {
        "pages": len(rows), "read": len(read),
        "wrong_or_missed_per_page": round(statistics.mean(r["wrong_or_missed"] for r in read), 1) if read else None,
        "extra_per_page": round(statistics.mean(r["extra"] for r in read), 1) if read else None,
        "note_accuracy": round(100 * (1 - sum(r["wrong_or_missed"] for r in read) / sum(r["notes"] for r in read)), 1) if read else None,
        "by_group": {
            g: {
                "pages": len(rs),
                "wrong_or_missed_per_page": round(statistics.mean(r["wrong_or_missed"] for r in rs), 1),
                "ned": round(statistics.mean(r["ned"] for r in rs), 1),
            }
            for g in ("engraved", "engraved, look added", "real")
            if (rs := [r for r in read if r["group"] == g])
        },
    }
    meta = json.loads((run / "run.json").read_text(encoding="utf-8")) if (run / "run.json").exists() else {}
    report = {**meta, "summary": summary, "pages": rows}
    (run / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (run / "report.md").write_text(_markdown(report), encoding="utf-8")
    return report


def _markdown(report: dict) -> str:
    s = report["summary"]
    lines = [
        f"# R2 measure, {report.get('date', '?')}, homr {report.get('homr', '?')}", "",
        f"{s['read']} of {s['pages']} pages read. Notes right: {s['note_accuracy']} %. "
        f"Wrong or missed notes a page: {s['wrong_or_missed_per_page']}; extra notes a page: {s['extra_per_page']}.", "",
        "| Group | Pages | Wrong or missed a page | OMR-NED % |", "|---|---|---|---|",
    ]
    lines += [f"| {g} | {v['pages']} | {v['wrong_or_missed_per_page']} | {v['ned']} |" for g, v in s["by_group"].items()]
    lines += ["", "| Page | Notes | Wrong or missed | Extra | NED % | Pitch % | Rhythm % | Bars off | Parts (answer/read) | s |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for r in report["pages"]:
        if "notes" not in r:
            lines.append(f"| {r['page']} | not read: {r.get('error', '?')} | | | | | | | | {r.get('seconds', '')} |")
            continue
        lines.append(f"| {r['page']} | {r['notes']} | {r['wrong_or_missed']} | {r['extra']} | {r['ned']} | "
                     f"{r['pitch_ned']} | {r['rhythm_ned']} | {r['bars_off']} | {r['parts'][0]}/{r['parts'][1]} | {r.get('seconds', '')} |")
    return "\n".join(lines) + "\n"


def run() -> Path:
    homr = _homr_on_rog()
    stamp = time.strftime("%Y-%m-%d-%H%M")
    folder = RUNS / f"{stamp}-homr-{homr}"
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps({"date": stamp, "homr": homr, "rog": ROG}, indent=2) + "\n", encoding="utf-8")
    subprocess.run([str(APP / ".venv/bin/python"), str(HERE / "scan_pages.py"), str(folder)],
                   cwd=APP, env={**os.environ, "ROG_AI_URL": ROG}, check=True)
    return folder


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["run", "score"])
    parser.add_argument("folder", nargs="?", type=Path, help="an earlier run, for score")
    parser.add_argument("--homr", type=Path, default=DEFAULT_HOMR, help="checkout of the homr fork")
    args = parser.parse_args()
    sys.path.insert(0, str(args.homr.resolve()))
    folder = run() if args.command == "run" else args.folder
    report = score(folder)
    print((folder / "report.md").read_text(encoding="utf-8"))
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
