"""A second handoff to the same node gets a page of its own.

Reusing task-<id>-<node>.html put the new turn on a session the page server
already records as replaced, so the live page read "This is an older page"
and linked to an ended one."""
from runnerlib import engine_seam, surface
from tests.test_dialogue_actions import FakeCfg, scratch


def test_the_first_handoff_keeps_the_plain_name():
    cfg = FakeCfg(scratch())
    assert engine_seam.node_page(cfg, "t1", "implement").name == "task-t1-implement.html"


def test_a_later_handoff_to_the_same_node_gets_the_next_number():
    d = scratch()
    cfg = FakeCfg(d)
    first = d / "surfaces" / "task-t1-implement.html"
    surface._save_sessions(cfg, {str(first): {"key": "k1", "task": "t1"}})
    assert engine_seam.node_page(cfg, "t1", "implement").name == "task-t1-implement-2.html"
    second = d / "surfaces" / "task-t1-implement-2.html"
    second.parent.mkdir(parents=True, exist_ok=True)
    second.write_text("<p>placeholder</p>")
    assert engine_seam.node_page(cfg, "t1", "implement").name == "task-t1-implement-3.html"


def test_another_node_or_task_is_not_counted():
    d = scratch()
    cfg = FakeCfg(d)
    surface._save_sessions(cfg, {str(d / "surfaces" / "task-t1-implement.html"): {"key": "k1"}})
    assert engine_seam.node_page(cfg, "t1", "task").name == "task-t1-task.html"
    assert engine_seam.node_page(cfg, "t2", "implement").name == "task-t2-implement.html"
