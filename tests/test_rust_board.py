"""The runner on the Rust board (runnerlib/rust_board.py): with
`[runner] board = "rust"`, the ask, page responses and handoffs are written
to the Rust board in its own shape, and what the runner reads back comes from
there. Against a real `blackboard serve` with the engine (BLACKBOARD_BIN)."""

from pathlib import Path

import pytest

from runnerlib import rust_board, tasks
from tests.test_dialogue_actions import FakeCfg, FakeReg, scratch


def rust_cfg(d=None):
    cfg = FakeCfg(d or scratch())
    cfg.runner = {**cfg.runner, "board": "rust"}
    return cfg


@pytest.fixture(autouse=True)
def no_wake(monkeypatch):
    monkeypatch.setattr(tasks.wake, "notify", lambda *a, **k: None)


def test_the_setting_defaults_to_the_python_board():
    assert rust_board.enabled(FakeCfg(scratch())) is False
    assert rust_board.enabled(rust_cfg()) is True


def test_the_ask_is_a_native_command_and_board_db_is_never_made(engine_board, tmp_path):
    cfg = rust_cfg(tmp_path)
    task_id = tasks.submit_task(cfg, "find a doctor\nwho takes my insurance", cwd=str(tmp_path))
    [ev] = rust_board.task_events(task_id)
    assert (ev["namespace"], ev["topic"], ev["key"], ev["kind"]) == \
        ("cadre", "tasks", f"task:{task_id}", "command")
    assert ev["command"] == "task" and ev["cwd"] == str(tmp_path)
    assert ev["data"]["task"] == task_id and ev["data"]["task_text"].startswith("find a doctor")
    assert ev["who"]["source"] == "cadre-runner"
    assert not (tmp_path / "board.db").exists()


def test_a_task_started_on_a_node_names_it_as_agent(engine_board, tmp_path):
    task_id = tasks.submit_task(rust_cfg(tmp_path), "study leases", cwd=str(tmp_path), node="tutor")
    [ev] = rust_board.task_events(task_id)
    assert ev["command"] == "task:start" and ev["data"]["agent"] == "tutor"


def test_page_notes_are_an_answer_in_hitls_outbox_shape(engine_board, tmp_path):
    cfg, reg = rust_cfg(tmp_path), FakeReg()
    page = tmp_path / "task-t1.html"
    page.write_text("<html><body>round 1</body></html>")
    tasks.record(reg, "t1").update(node="implement", cwd=str(tmp_path))
    tasks.write_feedback(cfg, reg, "t1", str(tmp_path),
                         [{"anchor": "Option B", "text": "go with B"}], page=page)
    [ev] = engine_board.read(namespace="hitl", topic="annotations", kind="answer")
    assert ev["key"] == "task-t1" and "go with B" in ev["answer"]
    d = ev["data"]
    assert (d["verdict"], d["agent"], d["task"], d["round"], d["iteration"]) == \
        ("continue", "implement", "t1", "1", "2")
    assert d["page"] == "task-t1" and d["file"] == str(page)
    assert d["owner"] == "cadre" and d["submission"]
    assert d["surface_prev"].endswith("task-t1-r1.html")


def test_approve_is_an_answer_and_is_what_approved_reads(engine_board, tmp_path):
    cfg = rust_cfg(tmp_path)
    tasks.write_verdict(cfg, "t1", "approve", page="/p/task-t1.html", node="task")
    [ev] = engine_board.read(namespace="hitl", kind="answer")
    assert ev["data"]["verdict"] == "approve" and ev["data"]["page"] == "task-t1"
    assert ev["data"]["file"] == "/p/task-t1.html"
    assert rust_board.approved(["t1", "t2"]) == {"t1"}


def test_the_drivers_handoff_is_an_answer_and_an_agents_is_a_command(engine_board, tmp_path, monkeypatch):
    cfg, reg = rust_cfg(tmp_path), FakeReg()
    tasks.seed(cfg.data_dir, cfg)
    tasks.record(reg, "t1").update(cwd=str(tmp_path))
    tasks.write_handoff(cfg, reg, "t1", "implement", "/p/task-t1.html", [])
    [ans] = engine_board.read(namespace="hitl", kind="answer")
    assert ans["data"]["verdict"] == "handoff" and ans["data"]["next"] == "implement"
    assert ans["answer"] == "(handoff, with no notes)"
    tasks.write_handoff(cfg, reg, "t1", "implement", "/p/task-t1.html",
                        [{"text": "do it"}], by="agent")
    [cmd] = rust_board.task_events("t1", "command")
    assert cmd["command"] == "handoff" and cmd["data"]["agent"] == "implement"
    assert cmd["data"]["feedback"] == "do it" and cmd["cwd"] == str(tmp_path)
    assert tasks.agent_handoffs(cfg, "t1") == 1


def test_reads_come_back_in_the_python_shape(engine_board, tmp_path):
    task_id = tasks.submit_task(rust_cfg(tmp_path), "x", cwd=str(tmp_path))
    rust_board.heartbeat("cadre", "runner", "preflight")
    newest, ask = rust_board.recent(10)
    assert newest["kind"] == "heartbeat"
    assert ask["payload"]["target"] == "task" and ask["payload"]["task"] == task_id
    assert ask["id"] == f"rust:{ask['seq']}" and ask["ts"] < 1e11
    reqs, failed = rust_board.task_requests()
    assert [r["payload"]["task"] for r in reqs] == [task_id] and failed == {}


def test_a_carried_event_keeps_its_python_id_and_shape():
    native = {"seq": 7, "ts": 1_700_000_000_000, "namespace": "cadre", "topic": "tasks",
              "key": "task:a", "kind": "signal", "state": "started", "detail": "round 1",
              "who": {"source": "cadre-runner/task", "machine": "m", "session_id": "s"},
              "idempotency_key": "py:abc", "data": {"task": "a"}}
    py = rust_board.as_python(native)
    assert py["id"] == "abc" and py["ts"] == 1_700_000_000.0
    assert py["payload"] == {"task": "a", "status": "started", "note": "round 1"}
    assert py["provenance"] == {"machine": "m", "session_id": "s", "stage": "task"}
    notified = rust_board.as_python({**native, "state": "notified", "detail": "done"})
    assert notified["kind"] == "notify" and notified["payload"]["message"] == "done"


def test_no_board_is_no_requests_and_no_events(tmp_path, monkeypatch):
    monkeypatch.setenv("BLACKBOARD_SOCKET", str(tmp_path / "none.sock"))
    assert rust_board.recent() == [] and rust_board.task_requests() == ([], {})


def test_the_writes_return_the_event_in_the_python_shape(engine_board, tmp_path):
    cfg, reg = rust_cfg(tmp_path), FakeReg()
    tasks.seed(cfg.data_dir, cfg)
    ev = tasks.write_feedback(cfg, reg, "t1", str(tmp_path), [{"text": "more"}])
    assert ev["payload"]["iteration"] == "2" and ev["payload"]["verdict"] == "continue"
    assert tasks.write_verdict(cfg, "t1", "approve")["payload"]["verdict"] == "approve"
    tasks.record(reg, "t1")["cwd"] = str(tmp_path)
    ev = tasks.write_handoff(cfg, reg, "t1", "implement", "/p/x.html", [], by="agent")
    assert ev["payload"]["target"] == "handoff" and ev["payload"]["agent"] == "implement"


def test_recent_asks_the_board_for_one_page_newest_first(engine_board, tmp_path):
    for i in range(5):
        rust_board.heartbeat("cadre", "runner", f"beat-{i}")
    page = rust_board.recent(3)
    assert [e["key"] for e in page] == ["beat-4", "beat-3", "beat-2"]
    older = engine_board.newest(3, before=page[-1]["seq"])
    assert [e["key"] for e in older] == ["beat-1", "beat-0"]


def test_newest_slices_an_older_board_that_answers_with_everything(monkeypatch):
    from runnerlib import rboard
    asked = []
    everything = [{"seq": s} for s in range(1, 8)]          # oldest first, as before `newest`
    monkeypatch.setattr(rboard.Client, "_call", lambda self, m, url, body=None: asked.append(url) or everything)
    c = rboard.Client("/nowhere.sock")
    assert [e["seq"] for e in c.newest(3)] == [7, 6, 5]
    assert [e["seq"] for e in c.newest(3, before=5)] == [4, 3, 2]
    assert "newest=3" in asked[0] and "before=5" in asked[1]


def test_an_approval_carried_from_board_db_counts(engine_board):
    # What the importer makes of the Python board's verdict: the task's own
    # command, target -> command, the payload's verdict in data.
    rust_board.task_command("old", rust_board.CARRIED_VERDICT, "", {"verdict": "approve", "task": "old"})
    rust_board.task_command("kept", rust_board.CARRIED_VERDICT, "", {"verdict": "continue", "task": "kept"})
    assert rust_board.approved(["old", "kept", "none"]) == {"old"}
