"""The hitl silent copy (decided 28 Nov 2026, the page comparing hitl and
review-surface): every page round and every batch of notes is also stored in
hitl, nothing the driver sees changes, and a hitl failure never blocks.

The end-to-end test runs a real `hitl serve` (HITL_BIN, else the build in
~/Projects/hitl) and is skipped when there is none. No claude, no network.
"""
import os
import socket as so
import subprocess
import time
from pathlib import Path

import pytest

from runnerlib import hitl_copy, surface
from tests.test_dialogue_actions import FakeCfg, FakeReg, jsonl_board, note, poll_json, scratch

class OnCfg(FakeCfg):
    """A config with `[hitl] enabled = true` and the default paths."""

    def __init__(self, d, **hitl):
        super().__init__(d)
        self.hitl = {"enabled": True, "socket": "", "bin": "", **hitl}


HITL = Path(os.environ.get("HITL_BIN") or Path.home() / "Projects/hitl/target/release/hitl")


def hitl_server(d: Path):
    home = d / "hitl"
    home.mkdir()
    os.symlink(HITL, home / "hitl")
    proc = subprocess.Popen([str(HITL), "serve", "--db", str(home / "hitl.db"),
                             "--socket", str(home / "hitl.sock"),
                             "--board", str(d / "no-board.sock")],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(200):
        if (home / "hitl.sock").is_socket():
            break
        time.sleep(0.05)
    return proc


def hitl(d: Path, *args) -> str:
    return subprocess.run([str(HITL), *args], capture_output=True, text=True, check=True,
                          env={**os.environ, "HITL_SOCKET": str(d / "hitl" / "hitl.sock")}).stdout


def test_review_surface_prompts_become_hitl_annotations_and_keep_everything():
    sent = [{"prompt": "tighter", "text": "Round one", "selector": "h1", "tag": "h1",
             "uid": "u1", "section": "Intro"},
            {"prompt": "", "attachments": [{"path": "/x.png"}]},
            {"prompt": "  "},
            "plain words"]

    got = hitl_copy.to_annotations(sent)

    assert [a["prompt"] for a in got] == ["tighter", "(an image with no words)", "plain words"]
    assert got[0]["text"] == "Round one" and got[0]["selector"] == "h1"
    assert got[0]["data"]["section"] == "Intro"


def test_switched_off_nothing_is_copied_even_with_hitl_running():
    d = scratch()
    proc = hitl_server(d) if HITL.is_file() else None
    try:
        page = d / "task-task-demo.html"
        page.write_text("<p>hi</p>")
        said = []

        for cfg in (FakeCfg(d), OnCfg(d, enabled=False)):
            hitl_copy.publish(cfg, page, said.append, owner="cadre")
            hitl_copy.annotate(cfg, page, [{"prompt": "x"}], said.append)
        hitl_copy.wait()
    finally:
        if proc:
            proc.terminate()
            proc.wait()

    assert said == []


def test_the_socket_and_binary_can_be_named_in_the_config():
    d = scratch()
    cfg = OnCfg(d, socket="/elsewhere/h.sock", bin="/opt/hitl")

    assert hitl_copy.socket(cfg) == Path("/elsewhere/h.sock")
    assert hitl_copy._bin(cfg) == "/opt/hitl"


def test_switched_on_but_stopped_is_a_log_line_per_miss():
    d = scratch()
    page = d / "task-task-demo.html"
    page.write_text("<p>hi</p>")
    said = []

    hitl_copy.publish(OnCfg(d), page, said.append, owner="cadre")
    hitl_copy.annotate(OnCfg(d), page, [{"prompt": "x"}], said.append)

    assert [s.split(": hitl")[0] for s in said] == [
        "hitl copy: round of task-task-demo not stored",
        "hitl copy: 1 note(s) on task-task-demo not stored"]
    assert all("hitl is not running" in s for s in said)


def test_a_hitl_that_fails_is_a_log_line_not_an_error():
    d = scratch()
    home = d / "hitl"
    home.mkdir()
    s = so.socket(so.AF_UNIX)
    s.bind(str(home / "hitl.sock"))          # a socket nothing serves
    (home / "hitl").write_text("#!/bin/sh\necho broken >&2\nexit 7\n")
    (home / "hitl").chmod(0o755)
    page = d / "task-task-demo.html"
    page.write_text("<p>hi</p>")
    said = []

    hitl_copy.publish(OnCfg(d), page, said.append, owner="cadre")
    hitl_copy.wait()

    assert said == ["hitl copy: round of task-task-demo not stored (exit 7): broken"]
    s.close()


@pytest.mark.skipif(not HITL.is_file(), reason="no hitl build")
def test_a_round_and_the_notes_on_it_are_stored_in_hitl():
    d, work = scratch(), scratch()
    proc = hitl_server(d)
    try:
        cfg, reg = OnCfg(d), FakeReg()
        page = d / "task-task-demo.html"
        page.write_text("<main><h1>Round one</h1></main>")
        meta = {"kind": "task", "task": "task-demo", "cwd": str(work), "open": True}
        said = []
        hitl_copy.publish(cfg, page, said.append, owner="cadre", agent="task", title="Demo")

        with jsonl_board(cfg.data_dir):
            surface._handle_poll(cfg, reg, said.append, str(page), meta,
                                 poll_json(note("tighten this", "Round one")))
        hitl_copy.wait()

        stored = hitl(d, "page", "task-task-demo")
        notes = hitl(d, "annotations", "task-task-demo", "--round", "1")
    finally:
        proc.terminate()
        proc.wait()
    assert "latest_round: 1" in stored and "agent: task" in stored
    assert "tighten this" in notes
    assert "hitl copy: round of task-task-demo stored" in said
    assert "hitl copy: 1 note(s) on task-task-demo stored" in said


@pytest.mark.skipif(not HITL.is_file(), reason="no hitl build")
def test_notes_on_a_page_hitl_has_no_round_of_bring_the_page_with_them():
    d = scratch()
    proc = hitl_server(d)
    try:
        page = d / "task-task-adopted.html"
        page.write_text("<main><h1>Opened before the copy</h1></main>")
        said = []

        hitl_copy.annotate(OnCfg(d), page, [{"prompt": "is this right?"}], said.append)
        hitl_copy.wait()

        stored = hitl(d, "page", "task-task-adopted")
        notes = hitl(d, "annotations", "task-task-adopted", "--round", "1")
    finally:
        proc.terminate()
        proc.wait()
    assert said == ["hitl copy: first round of task-task-adopted stored",
                    "hitl copy: 1 note(s) on task-task-adopted stored"]
    assert "latest_round: 1" in stored and "is this right?" in notes
