"""The driver's answers through hitl (decided 29 Nov 2026, call 2 and call A
on the page about the hitl silent copy): with the Rust board and `[hitl]
enabled`, a page answer is one hitl submission whose data is the runner's,
and hitl's outbox puts it on the board. If hitl cannot take it, the runner
writes the same answer to the board under `hitl:submission:<id>`, keeps it,
and sends it to hitl again with the same id once hitl answers.

Runs a real `blackboard serve` with the engine and a real `hitl serve`
pointed at it; skipped without either build."""
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from runnerlib import engine_seam, hitl_copy, rust_board, tasks
from tests.test_dialogue_actions import FakeReg, scratch
from tests.test_hitl_copy import HITL, OnCfg
from tests.test_rust_runs import ACTIONS, Turns, wait_for_run

pytestmark = pytest.mark.skipif(not HITL.is_file(), reason="no hitl build")


@pytest.fixture(autouse=True)
def no_wake(monkeypatch):
    monkeypatch.setattr(tasks.wake, "notify", lambda *a, **k: None)
    engine_seam._seeded.clear()


class Cfg(OnCfg):
    def __init__(self, d):
        super().__init__(d)
        self.runner = {**self.runner, "board": "rust"}


def start_hitl(d: Path, board_sock: str):
    home = d / "hitl"
    home.mkdir(exist_ok=True)
    if not (home / "hitl").exists():
        os.symlink(HITL, home / "hitl")
    proc = subprocess.Popen([str(HITL), "serve", "--db", str(home / "hitl.db"),
                             "--socket", str(home / "hitl.sock"), "--board", board_sock],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(200):
        if (home / "hitl.sock").is_socket():
            return proc
        time.sleep(0.05)
    proc.terminate()
    pytest.fail("hitl serve did not open its socket")


def stop(proc):
    proc.terminate()
    proc.wait(timeout=5)


def hitl(d: Path, *args) -> str:
    return subprocess.run([str(HITL), *args], capture_output=True, text=True, check=True,
                          env={**os.environ, "HITL_SOCKET": str(d / "hitl" / "hitl.sock")}).stdout


def answers(board, pid):
    return board.read(namespace="hitl", topic="annotations", key=pid, kind="answer")


def a_dialogue(d, work):
    cfg, reg = Cfg(d), FakeReg()
    task_id = "task-demo"
    rec = tasks.record(reg, task_id)
    rec.update(node="task", cwd=str(work), iteration=1, session_id="s-1")
    page = d / "surfaces" / f"task-{task_id}.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text("<main><h1>Round one</h1></main>")
    return cfg, reg, task_id, page


def test_notes_reach_the_board_through_hitl_and_resume_the_agent(engine_board):
    d, work = scratch(), scratch()
    proc = start_hitl(d, engine_board.path)
    try:
        cfg, reg, task_id, page = a_dialogue(d, work)
        engine_board.install_actions(ACTIONS, start="head")
        said = []
        hitl_copy.publish(cfg, page, said.append, owner="cadre", agent="task", title="Demo")
        hitl_copy.wait()
        notes = [{"anchor": "Round one", "text": "tighten this"}, {"text": "and add a test"}]

        ev = tasks.write_feedback(cfg, reg, task_id, str(work), notes, page=page)

        [answer] = answers(engine_board, "task-task-demo")
        stored = hitl(d, "annotations", "task-task-demo", "--round", "1")
        wait_for_run(engine_board)
        turns = Turns()
        engine_seam.tick_pass(cfg, reg, print, turns)
    finally:
        stop(proc)
    data = answer["data"]
    assert answer["who"]["source"] == "hitl"            # hitl wrote it, not the runner
    assert answer["idempotency_key"] == f"hitl:submission:{data['submission']}"
    assert data["submission"].startswith("cadre-")      # the runner's id
    assert {k: data[k] for k in ("verdict", "task", "agent", "page", "iteration")} == {
        "verdict": "continue", "task": task_id, "agent": "task", "page": "task-task-demo",
        "iteration": "2"}
    assert data["file"] == str(page)
    # The words the agent reads are exactly what the runner wrote before.
    assert answer["answer"] == tasks.format_feedback(notes)
    assert ev["payload"]["iteration"] == "2"
    assert "tighten this" in stored and data["submission"] in stored
    [action] = turns.actions
    assert action["resume"] and "tighten this" in action["extra_vars"]["feedback"]


def test_with_hitl_down_the_runner_writes_the_answer_and_hitl_gets_it_later(engine_board):
    d, work = scratch(), scratch()
    cfg, reg, task_id, page = a_dialogue(d, work)
    engine_board.install_actions(ACTIONS, start="head")
    said = []

    tasks.write_verdict(cfg, task_id, "approve", page=str(page), node="task")
    [kept] = hitl_copy.pending(cfg)
    [answer] = answers(engine_board, "task-task-demo")
    assert answer["who"]["source"].startswith("cadre-runner")
    assert answer["idempotency_key"] == f"hitl:submission:{kept['id']}"
    assert answer["data"]["verdict"] == "approve" and answer["data"]["task"] == task_id

    assert hitl_copy.resend_pending(cfg, said.append) == 0     # still down: kept
    assert len(hitl_copy.pending(cfg)) == 1

    proc = start_hitl(d, engine_board.path)
    try:
        assert hitl_copy.resend_pending(cfg, said.append) == 1
        stored = hitl(d, "annotations", "task-task-demo", "--round", "1")
        time.sleep(0.5)                                        # hitl's outbox drains
        on_board = answers(engine_board, "task-task-demo")
    finally:
        stop(proc)
    assert hitl_copy.pending(cfg) == []
    assert kept["id"] in stored                                # hitl has it, same id
    assert [e["seq"] for e in on_board] == [answer["seq"]]     # and the board has one


def test_a_refusal_that_does_not_change_is_set_aside_after_a_few_tries(engine_board):
    d, work = scratch(), scratch()
    cfg, reg, task_id, page = a_dialogue(d, work)
    tasks.write_verdict(cfg, task_id, "approve", page=str(page), node="task")
    page.unlink()                              # hitl has no round of it and nothing to bring
    proc = start_hitl(d, engine_board.path)
    try:
        for _ in range(hitl_copy.MAX_REFUSALS):
            hitl_copy.resend_pending(cfg, lambda m: None)
    finally:
        stop(proc)
    assert hitl_copy.pending(cfg) == []
    assert len((d / "hitl" / "pending-answers.failed.jsonl").read_text().splitlines()) == 1


def test_the_separate_silent_copy_of_notes_is_off_when_hitl_carries_answers(tmp_path):
    said = []
    hitl_copy.annotate(Cfg(tmp_path), tmp_path / "p.html", [{"prompt": "x"}], said.append)
    hitl_copy.wait()
    assert said == []


def test_with_hitl_off_the_runner_writes_its_own_answer_as_before(engine_board):
    d, work = scratch(), scratch()
    cfg, reg, task_id, page = a_dialogue(d, work)
    cfg.hitl = {"enabled": False}
    tasks.write_verdict(cfg, task_id, "approve", page=str(page), node="task")
    [answer] = answers(engine_board, "task-task-demo")
    assert answer["idempotency_key"].startswith("page:")
    assert not (d / "hitl" / "pending-answers.jsonl").exists()
