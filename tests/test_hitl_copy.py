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


def test_with_no_hitl_server_nothing_is_copied_and_nothing_breaks():
    d = scratch()
    page = d / "task-task-demo.html"
    page.write_text("<p>hi</p>")
    said = []

    hitl_copy.publish(FakeCfg(d), page, said.append, owner="cadre")
    hitl_copy.annotate(FakeCfg(d), page, [{"prompt": "x"}], said.append)
    hitl_copy.wait()

    assert said == []


def test_a_hitl_that_is_installed_but_stopped_is_a_log_line_per_miss():
    d = scratch()
    (d / "hitl").mkdir()
    (d / "hitl" / "hitl").write_text("")
    page = d / "task-task-demo.html"
    page.write_text("<p>hi</p>")
    said = []

    hitl_copy.publish(FakeCfg(d), page, said.append, owner="cadre")
    hitl_copy.annotate(FakeCfg(d), page, [{"prompt": "x"}], said.append)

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

    hitl_copy.publish(FakeCfg(d), page, said.append, owner="cadre")
    hitl_copy.wait()

    assert said == ["hitl copy: round of task-task-demo not stored (exit 7): broken"]
    s.close()


@pytest.mark.skipif(not HITL.is_file(), reason="no hitl build")
def test_a_round_and_the_notes_on_it_are_stored_in_hitl():
    d, work = scratch(), scratch()
    proc = hitl_server(d)
    try:
        cfg, reg = FakeCfg(d), FakeReg()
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
