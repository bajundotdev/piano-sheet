"""bench/h1/rog_run.py: reads the H1 pages on the ROG and scores them, with the remote calls faked.
Needs homr's scoring (editdistance), so run with the homr fork's Python:
    ../homr/.venv/bin/python -m pytest tests/test_bench_h1_rog.py
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO.parent / "homr"))
pytest.importorskip("validation.ned_score", reason="needs a homr checkout beside this repo")
sys.path.insert(0, str(REPO / "bench" / "h1"))
sys.path.insert(0, str(REPO / "bench" / "r1"))

import rog_run  # noqa: E402
from test_bench_measure import _page  # noqa: E402

SOURCE = {"kind": "freeform", "staves": 1, "blocks": 1, "mistakes": []}
NAMES = ["h1-01-scale", "h1-02-melody"]


class Remote:
    """Stands in for ssh and scp: the 'remote' is a dict of file name -> bytes."""

    def __init__(self, fail: str | None = None) -> None:
        self.fail, self.commands, self.files, self.answers = fail, [], {}, {}
        self.reader = "h-1"

    def run_remote(self, host: str, command: str, timeout: int | None = None) -> subprocess.CompletedProcess:
        self.commands.append(command)
        if "rev-parse" in command:
            return subprocess.CompletedProcess(command, 0, "ed573bc\n", "")
        if "homr.handwritten" in command:
            stem = re.search(r"h1-\d\d-[a-z]+", command).group(0)
            if stem == self.fail:
                return subprocess.CompletedProcess(command, 1, "", "Traceback\nNo staff found on this picture.\n")
            self.files[f"{stem}.musicxml"] = self.answers[stem]
            self.files[f"{stem}.staves.json"] = json.dumps({"staves": 1, "reader": self.reader}).encode()
        return subprocess.CompletedProcess(command, 0, "", "")

    def copy(self, src: str, dst: str) -> None:
        if src.startswith("rog-ai:"):
            name = src.rsplit("/", 1)[-1]
            Path(dst).write_bytes(self.files[name])
        # copying to the host: nothing to keep


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    pages, runs = tmp_path / "pages", tmp_path / "runs"
    remote = Remote()
    for name in NAMES:
        folder = _page(pages, name, SOURCE)
        (folder / "page.jpg").write_bytes(b"jpg")
        remote.answers[name] = (folder / "answer.musicxml").read_bytes()
    monkeypatch.setattr(rog_run, "run_remote", remote.run_remote)
    monkeypatch.setattr(rog_run, "copy", remote.copy)
    return pages, runs, remote


def test_runs_every_page_and_scores(setup) -> None:
    pages, runs, remote = setup
    folder = rog_run.run("h-1", "rog-ai", pages, runs)
    assert folder.name.endswith("-handwritten-homr-ed573bc-h-1")
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    assert report["reader"] == "h-1"
    assert [r["page"] for r in report["pages"]] == NAMES
    assert all(r["wrong_or_missed"] == 0 for r in report["pages"])
    handwritten = [c for c in remote.commands if "homr.handwritten" in c]
    assert len(handwritten) == 2
    assert all("--reader $HOME/handwritten/readers/h-1" in c and "PYTHONPATH=" in c and "LD_LIBRARY_PATH=" in c
               for c in handwritten)


def test_report_header_names_set_date_homr_reader(setup) -> None:
    pages, runs, _ = setup
    folder = rog_run.run("h-1", "rog-ai", pages, runs)
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    first = (folder / "report.md").read_text(encoding="utf-8").splitlines()[0]
    assert first == f"# H1 measure, {report['date']}, homr ed573bc, reader h-1"


def test_a_failed_page_is_reported_not_fatal(setup) -> None:
    pages, runs, remote = setup
    remote.reader = "stock-617"
    remote.fail = NAMES[0]
    folder = rog_run.run(None, "rog-ai", pages, runs)
    assert folder.name.endswith("-handwritten-homr-ed573bc-stock-617")
    timings = json.loads((folder / "timings.json").read_text(encoding="utf-8"))
    assert "No staff found" in timings[NAMES[0]]["error"]
    assert "error" not in timings[NAMES[1]]
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    assert report["summary"]["read"] == 1
    assert "--reader" not in [c for c in remote.commands if NAMES[1] in c][0]


def test_a_reader_name_mismatch_is_a_page_error(setup) -> None:
    pages, runs, _ = setup
    folder = rog_run.run("other-reader", "rog-ai", pages, runs)  # the fake writes reader "h-1"
    timings = json.loads((folder / "timings.json").read_text(encoding="utf-8"))
    assert all("reader" in t["error"] and "other-reader" in t["error"] for t in timings.values())
    assert json.loads((folder / "report.json").read_text(encoding="utf-8"))["summary"]["read"] == 0


def test_stock_run_expects_the_stock_reader_name(setup) -> None:
    pages, runs, _ = setup
    folder = rog_run.run(None, "rog-ai", pages, runs)  # the fake says "h-1", not "stock-617"
    timings = json.loads((folder / "timings.json").read_text(encoding="utf-8"))
    assert all("stock-617" in t["error"] for t in timings.values())


def test_remote_command_writes_no_bytecode_into_the_worker_venv() -> None:
    assert "PYTHONDONTWRITEBYTECODE=1" in rog_run._read_command("p.jpg", None)


def test_ssh_and_scp_have_a_connect_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: seen.append((args, kw)) or subprocess.CompletedProcess(args, 0, "", ""))
    rog_run.run_remote("rog-ai", "true", timeout=rog_run.PAGE_TIMEOUT)
    rog_run.copy("a", "rog-ai:b")
    assert all("ConnectTimeout=15" in args for args, _ in seen)
    assert seen[0][1]["timeout"] == rog_run.PAGE_TIMEOUT == 600  # the page read passes it


def test_a_page_that_times_out_is_a_page_error(setup, monkeypatch: pytest.MonkeyPatch) -> None:
    pages, runs, remote = setup
    real = remote.run_remote

    def slow(host: str, command: str, timeout: int | None = None):
        if "homr.handwritten" in command and NAMES[0] in command:
            raise subprocess.TimeoutExpired(command, 600)
        return real(host, command)

    monkeypatch.setattr(rog_run, "run_remote", slow)
    folder = rog_run.run("h-1", "rog-ai", pages, runs)
    timings = json.loads((folder / "timings.json").read_text(encoding="utf-8"))
    assert "timed out" in timings[NAMES[0]]["error"]
    assert "error" not in timings[NAMES[1]]


def _onnx_section() -> str:
    """The part of rog/handwritten-env.sh's remote script that links the worker's ONNX models."""
    text = (REPO / "rog" / "handwritten-env.sh").read_text(encoding="utf-8")
    return text[text.index('echo "-- worker ONNX'):text.index("\nREMOTE\n")]


def _link(tmp_path: Path, models: list[str]) -> subprocess.CompletedProcess:
    worker, repo = tmp_path / "worker", tmp_path / "repo"
    worker.mkdir()
    for m in models:
        (worker / m).parent.mkdir(parents=True, exist_ok=True)
        (worker / m).write_bytes(b"onnx")
    script = f'set -euo pipefail\nWORKER_HOMR={worker}\nREPO={repo}\nVENV=v\n{_onnx_section()}'
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True)


def test_env_script_links_the_worker_models(tmp_path: Path) -> None:
    done = _link(tmp_path, ["a/b.onnx"])
    assert done.returncode == 0 and "linked 1 ONNX" in done.stdout
    assert (tmp_path / "repo" / "homr" / "a" / "b.onnx").is_symlink()


def test_env_script_fails_when_no_worker_models_are_found(tmp_path: Path) -> None:
    done = _link(tmp_path, [])
    assert done.returncode != 0
    assert "no ONNX" in done.stderr
