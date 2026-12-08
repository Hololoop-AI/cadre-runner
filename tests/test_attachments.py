"""Files attached to New work (runnerlib/attachments.py, statusd POST /tasks)."""
import base64
import json
import sys
import tempfile
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runnerlib import attachments as attach  # noqa: E402


def field(name, raw, kind="text/plain"):
    return json.dumps({"name": name, "data": f"data:{kind};base64,{base64.b64encode(raw).decode()}"})


def test_files_are_kept_in_a_folder_of_their_own_and_named_in_the_ask(tmp_path):
    files = attach.decode([field("notes.txt", b"hello"), field("shot.png", b"\x89PNG..", "image/png")])
    paths = attach.keep(tmp_path, files)
    assert [p.name for p in paths] == ["notes.txt", "shot.png"]
    assert paths[0].read_bytes() == b"hello" and paths[0].parent == paths[1].parent
    assert paths[0].parent.parent == tmp_path / "attachments"
    ask = attach.with_files("Read these", paths)
    assert ask.startswith("Read these\n\nFiles attached to this ask") and str(paths[1]) in ask


def test_a_name_cannot_leave_its_folder_and_two_alike_are_kept_apart(tmp_path):
    files = attach.decode([field("../../etc/passwd", b"a"), field("..\\x\\.hidden", b"b"), field("passwd", b"c")])
    paths = attach.keep(tmp_path, files)
    assert [p.name for p in paths] == ["passwd", "hidden", "passwd (2)"]
    assert all(p.parent.parent == tmp_path / "attachments" for p in paths)


def test_a_long_name_is_cut_on_a_whole_character_within_its_bytes():
    name = attach.safe_name("é" * 200 + ".txt")
    assert len(name.encode("utf-8")) <= 120 and name.startswith("é")


def test_a_file_that_is_not_base64_is_refused():
    with pytest.raises(ValueError, match="could not be read"):
        attach.decode([json.dumps({"name": "x", "data": "data:text/plain;base64,@@@not base64@@@"})])


def test_sizes_are_bounded_before_anything_is_written(tmp_path, monkeypatch):
    monkeypatch.setattr(attach, "FILE_MAX", 4)
    with pytest.raises(ValueError, match="larger than"):
        attach.decode([field("big.bin", b"12345")])
    monkeypatch.setattr(attach, "FILE_MAX", 10)
    monkeypatch.setattr(attach, "TOTAL_MAX", 6)
    with pytest.raises(ValueError, match="more than"):
        attach.decode([field("a", b"1234"), field("b", b"1234")])
    with pytest.raises(ValueError, match="could not be read"):
        attach.decode(["not json"])
    assert not (tmp_path / "attachments").exists()


def test_new_work_with_files_keeps_them_and_names_them_in_the_ask():
    import test_status
    calls = []

    def fake_submit(cfg, text, cwd, **kw):
        calls.append(text)
        return "task-new"
    mod = types.ModuleType("runnerlib.tasks")
    mod.submit_task = fake_submit
    import runnerlib
    keep = getattr(runnerlib, "tasks", None)
    sys.modules["runnerlib.tasks"] = mod
    runnerlib.tasks = mod
    with tempfile.TemporaryDirectory() as root:
        (Path(root) / "status").mkdir()
        srv = test_status._Server(Path(root) / "status")
        try:
            code, loc = srv.post("/tasks", [("text", "Plan the trip"), ("file", field("itinerary.txt", b"day 1")),
                                            ("file", field("map.png", b"\x89PNG", "image/png"))])
            assert code == 303 and "2+files+attached" in loc
            (ask,) = calls
            kept = [Path(line[2:]) for line in ask.splitlines() if line.startswith("- ")]
            assert [p.name for p in kept] == ["itinerary.txt", "map.png"]
            assert kept[0].read_bytes() == b"day 1"
            # a file that cannot be read refuses the ask, and nothing is kept
            code, loc = srv.post("/tasks", [("text", "x"), ("file", "garbage")])
            assert "Task+rejected" in loc and len(calls) == 1
        finally:
            srv.close()
            sys.modules.pop("runnerlib.tasks", None)
            if keep is not None:
                runnerlib.tasks = keep
                sys.modules["runnerlib.tasks"] = keep
            else:
                del runnerlib.tasks
