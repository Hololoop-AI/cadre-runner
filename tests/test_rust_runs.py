"""The runner takes agent runs from the Rust board (engine_seam.take_runs):
with `[runner] board = "rust"`, the board's engine fires the actions and
queues runs; each pass claims and accepts them, starts each as the same
dialogue turn the Python engine's spawn spec would have, and writes the run's
started, finished and failed events with the trigger as causal parent."""

import time

import pytest

from runnerlib import engine_seam, rust_board, tasks
from tests.test_dialogue_actions import FakeReg
from tests.test_rust_board import rust_cfg

# The shapes of the native actions (config/rust-board/), cut to what is tested.
ACTIONS = [
    {"name": "task-requested",
     "if": {"namespace": "cadre", "topic": "tasks", "kind": "command",
            "where": [{"op": "eq", "field": "command", "value": "task"},
                      {"op": "no_event", "kind": "signal"}]},
     "then": [{"do": "run_agent", "agent": "task", "cwd": "{cwd}",
               "params": {"task": "{data.task}", "task_text": "{data.task_text}"}}]},
    {"name": "page-notes-resume-the-agent",
     "if": {"namespace": "hitl", "topic": "annotations", "kind": "answer",
            "where": [{"op": "eq", "field": "data.verdict", "value": "continue"}]},
     "then": [{"do": "run_agent", "agent": "{data.agent}",
               "params": {"resume": "session", "page": "{data.page}", "round": "{data.round}",
                          "feedback": "{answer}"}}]},
    {"name": "page-handed-to-an-agent",
     "if": {"namespace": "hitl", "topic": "annotations", "kind": "answer",
            "where": [{"op": "eq", "field": "data.verdict", "value": "handoff"}]},
     "then": [{"do": "run_agent", "agent": "{data.next}",
               "params": {"page": "{data.page}", "feedback": "{answer}", "from": "{data.agent}"}}]},
]


@pytest.fixture(autouse=True)
def no_wake(monkeypatch):
    monkeypatch.setattr(tasks.wake, "notify", lambda *a, **k: None)
    engine_seam._seeded.clear()


class Turns:
    """run_turn as the daemon's: records the action and marks the turn running."""

    def __init__(self):
        self.actions = []

    def __call__(self, cfg, reg, task_id, action):
        self.actions.append(action)
        tasks.record(reg, task_id)["cwd"] = action["cwd"]      # as _run_task does
        tasks.record(reg, task_id).setdefault("active_runs", {})[f"r{len(self.actions)}"] = {
            "action": action, "task": task_id, "stage": action["stage"]}

    def end(self, reg, task_id, ok=True, result="page written"):
        rec = tasks.record(reg, task_id)
        rid, run = rec["active_runs"].popitem()
        engine_seam.run_ended(run, ok, result, print)


def wait_for_run(board):
    for _ in range(100):
        if board.runs(state="waiting"):
            return
        time.sleep(0.05)
    raise AssertionError("no run was queued")


def signals(board, **filt):
    return [e for e in board.read(kind="signal", **filt)]


def test_an_ask_becomes_a_task_turn_and_its_run_reports_its_life(engine_board, tmp_path):
    cfg, reg, turns = rust_cfg(tmp_path), FakeReg(), Turns()
    engine_board.install_actions(ACTIONS, start="head")
    task_id = tasks.submit_task(cfg, "compare two clinics", cwd=str(tmp_path))
    wait_for_run(engine_board)

    out = engine_seam.tick_pass(cfg, reg, print, turns)
    assert len(out["spawns"]) == 1 and engine_board.runs(state="waiting") == []
    [action] = turns.actions
    assert (action["stage"], action["task"], action["cwd"], action["resume"]) == \
        ("task", task_id, str(tmp_path), False)
    assert action["extra_vars"]["task_text"] == "compare two clinics"
    ask = rust_board.task_events(task_id, "command")[0]
    [started] = signals(engine_board, key=f"task:{task_id}")
    assert started["state"] == "started" and started["causal_parent"] == ask["seq"]
    assert started["data"]["run"] == action["rust_run"]["id"]

    turns.end(reg, task_id)
    finished = signals(engine_board, key=f"task:{task_id}")[-1]
    assert finished["state"] == "finished" and finished["causal_parent"] == ask["seq"]
    assert not (tmp_path / "board.db").exists()


def test_page_notes_resume_the_session_of_the_node_that_built_the_page(engine_board, tmp_path):
    cfg, reg, turns = rust_cfg(tmp_path), FakeReg(), Turns()
    engine_board.install_actions(ACTIONS, start="head")
    task_id = tasks.submit_task(cfg, "x", cwd=str(tmp_path))
    wait_for_run(engine_board)
    engine_seam.tick_pass(cfg, reg, print, turns)
    turns.end(reg, task_id)
    first_session = tasks.record(reg, task_id)["session_id"]

    page = tmp_path / f"task-{task_id}.html"
    page.write_text("<html><body>round 1</body></html>")
    tasks.write_feedback(cfg, reg, task_id, str(tmp_path), [{"text": "say more"}], page=page)
    wait_for_run(engine_board)
    engine_seam.tick_pass(cfg, reg, print, turns)
    second = turns.actions[-1]
    assert second["stage"] == "task" and second["resume"] is True
    assert second["session_id"] == first_session
    assert second["extra_vars"]["feedback"] == "say more"
    assert second["extra_vars"]["iteration"] == "2"
    assert second["extra_vars"]["surface_prev"].endswith("-r1.html")
    [started] = signals(engine_board, namespace="hitl")
    assert started["key"] == page.stem and started["state"] == "started"


def test_a_page_handed_to_implement_starts_implement_with_the_notes(engine_board, tmp_path):
    cfg, reg, turns = rust_cfg(tmp_path), FakeReg(), Turns()
    engine_board.install_actions(ACTIONS, start="head")
    task_id = tasks.submit_task(cfg, "x", cwd=str(tmp_path))
    wait_for_run(engine_board)
    engine_seam.tick_pass(cfg, reg, print, turns)
    turns.end(reg, task_id)

    page = str(tmp_path / f"task-{task_id}.html")
    tasks.write_handoff(cfg, reg, task_id, "implement", page, [{"text": "build it"}])
    wait_for_run(engine_board)
    engine_seam.tick_pass(cfg, reg, print, turns)
    h = turns.actions[-1]
    assert h["stage"] == "implement" and h["resume"] is False and h["cwd"] == str(tmp_path)
    assert h["extra_vars"]["feedback"] == "build it"
    assert h["extra_vars"]["surface_prev"] == page
    assert tasks.record(reg, task_id)["page"].endswith(f"task-{task_id}-implement.html")


def test_a_turn_that_must_wait_writes_started_only_when_it_starts(engine_board, tmp_path):
    cfg, reg, turns = rust_cfg(tmp_path), FakeReg(), Turns()
    engine_board.install_actions(ACTIONS, start="head")
    task_id = tasks.submit_task(cfg, "x", cwd=str(tmp_path))
    tasks.record(reg, task_id)["active_runs"] = {"busy": {"action": {}, "task": task_id}}
    wait_for_run(engine_board)
    engine_seam.tick_pass(cfg, reg, print, turns)
    assert turns.actions == [] and len(tasks.record(reg, task_id)["deferred"]) == 1
    assert signals(engine_board, key=f"task:{task_id}") == []

    tasks.record(reg, task_id)["active_runs"] = {}
    engine_seam.tick_pass(cfg, reg, print, turns)
    assert [a["stage"] for a in turns.actions] == ["task"]
    assert [s["state"] for s in signals(engine_board, key=f"task:{task_id}")] == ["started"]


def test_a_run_for_an_unknown_agent_fails_loudly_on_its_route(engine_board, tmp_path):
    cfg, reg, turns = rust_cfg(tmp_path), FakeReg(), Turns()
    engine_board.install_actions(ACTIONS, start="head")
    page = str(tmp_path / "p.html")
    rust_board.page_answer(page, rust_board.CONTINUE, "notes",
                           {"agent": "nobody-registered", "task": "t9", "round": "1"})
    wait_for_run(engine_board)
    engine_seam.tick_pass(cfg, reg, print, turns)
    assert turns.actions == [] and engine_board.runs(state="waiting") == []
    [failed] = signals(engine_board, namespace="hitl")
    assert failed["state"] == "failed" and "nobody-registered" in failed["detail"]


def test_the_python_engine_does_not_run_with_the_rust_board(engine_board, tmp_path, monkeypatch):
    cfg = rust_cfg(tmp_path)
    monkeypatch.setattr(engine_seam.engine, "tick",
                        lambda *a: (_ for _ in ()).throw(AssertionError("python engine ran")))
    engine_seam.tick_pass(cfg, FakeReg(), print, Turns())
    assert not (tmp_path / "board.db").exists()


def test_the_native_action_files_load_and_preflight_sees_them_installed(engine_board, tmp_path):
    import json
    from runnerlib import preflight
    assert [p.name for p in rust_board.ACTION_FILES] == \
        ["actions-dialogue.json", "actions-eval.json", "actions-handoff.json"]
    assert preflight.check_rust_actions().ok is False
    for f in rust_board.ACTION_FILES:
        engine_board.install_actions(json.loads(f.read_text())["actions"], start="head")
    assert rust_board.missing_actions() == []
    assert preflight.check_rust_actions().ok and preflight.check_rust_board().ok


def test_a_whole_dialogue_on_the_native_actions(engine_board, tmp_path):
    """Ask, notes, approve-and-hand-to, through the shipped native files."""
    import json
    for f in rust_board.ACTION_FILES:
        engine_board.install_actions(json.loads(f.read_text())["actions"], start="head")
    cfg, reg, turns = rust_cfg(tmp_path), FakeReg(), Turns()
    task_id = tasks.submit_task(cfg, "x", cwd=str(tmp_path))
    wait_for_run(engine_board)
    engine_seam.tick_pass(cfg, reg, print, turns)
    turns.end(reg, task_id)
    page = tmp_path / f"task-{task_id}.html"
    page.write_text("<html><body>r1</body></html>")
    tasks.write_feedback(cfg, reg, task_id, str(tmp_path), [{"text": "more"}], page=page)
    wait_for_run(engine_board)
    engine_seam.tick_pass(cfg, reg, print, turns)
    turns.end(reg, task_id)
    tasks.write_handoff(cfg, reg, task_id, "implement", str(page), [])
    wait_for_run(engine_board)
    engine_seam.tick_pass(cfg, reg, print, turns)
    assert [a["stage"] for a in turns.actions] == ["task", "task", "implement"]
    fired = [f["action"] for f in engine_board.firings()]
    assert fired == ["task-requested", "page-notes-resume-the-agent", "page-handed-to-an-agent"]
    assert all(f["outcome"] == "fired" for f in engine_board.firings())


# --------------------------------------------------------------------------- a stop mid-pass
#
# A run is accepted only once its turn is saved (engine_seam.take_runs). These
# stop the runner at each point of a pass and start a fresh one on the same
# board after the run's lease ran out.

class Stopped(BaseException):
    """The runner process ending mid-pass: nothing after it runs."""


def short_lease(monkeypatch):
    monkeypatch.setattr(rust_board, "RUN_LEASE_MS", 300)


def test_a_runner_stopped_before_the_turn_is_saved_starts_it_after_the_restart(
        engine_board, tmp_path, monkeypatch):
    short_lease(monkeypatch)
    cfg = rust_cfg(tmp_path)
    engine_board.install_actions(ACTIONS, start="head")
    task_id = tasks.submit_task(cfg, "x", cwd=str(tmp_path))
    wait_for_run(engine_board)

    def dies(*a):
        raise Stopped()
    with pytest.raises(Stopped):
        engine_seam.tick_pass(cfg, FakeReg(), print, dies)
    # Not accepted: the board still holds it for whoever claims it next.
    assert engine_board.runs(state="accepted") == []

    time.sleep(0.4)                                   # the lease runs out
    reg, turns = FakeReg(), Turns()                   # a fresh runner: nothing was saved
    engine_seam.tick_pass(cfg, reg, print, turns)
    assert [a["stage"] for a in turns.actions] == ["task"]
    assert len(engine_board.runs(state="accepted")) == 1
    assert [s["state"] for s in signals(engine_board, key=f"task:{task_id}")] == ["started"]


def test_a_runner_stopped_after_the_turn_is_saved_does_not_start_it_twice(
        engine_board, tmp_path, monkeypatch):
    short_lease(monkeypatch)
    cfg, reg, turns = rust_cfg(tmp_path), FakeReg(), Turns()
    engine_board.install_actions(ACTIONS, start="head")
    tasks.submit_task(cfg, "x", cwd=str(tmp_path))
    wait_for_run(engine_board)
    from runnerlib import rboard
    real = rboard.Client.accept_run

    def stops(self, *a):
        raise Stopped()
    monkeypatch.setattr(rboard.Client, "accept_run", stops)
    with pytest.raises(Stopped):
        engine_seam.tick_pass(cfg, reg, print, turns)
    assert len(turns.actions) == 1 and reg.saves >= 1  # saved before the accept

    monkeypatch.setattr(rboard.Client, "accept_run", real)
    time.sleep(0.4)
    engine_seam.tick_pass(cfg, reg, print, turns)     # the same saved registry
    assert len(turns.actions) == 1                     # not started again
    assert len(engine_board.runs(state="accepted")) == 1


def test_a_run_whose_events_are_on_the_board_is_not_started_again(
        engine_board, tmp_path, monkeypatch):
    """The registry lost (or the turn already reaped): its started event on
    the board is enough to know the run was taken."""
    short_lease(monkeypatch)
    cfg, turns = rust_cfg(tmp_path), Turns()
    engine_board.install_actions(ACTIONS, start="head")
    tasks.submit_task(cfg, "x", cwd=str(tmp_path))
    wait_for_run(engine_board)
    from runnerlib import rboard
    real = rboard.Client.accept_run

    def stops(self, *a):
        raise Stopped()
    monkeypatch.setattr(rboard.Client, "accept_run", stops)
    with pytest.raises(Stopped):
        engine_seam.tick_pass(cfg, FakeReg(), print, turns)

    monkeypatch.setattr(rboard.Client, "accept_run", real)
    time.sleep(0.4)
    engine_seam.tick_pass(cfg, FakeReg(), print, turns)
    assert len(turns.actions) == 1
    assert len(engine_board.runs(state="accepted")) == 1
