"""Study threads: a side chat beside a page, with an agent that stays awake.

What this guards (driver's calls 2026-10-23, on the page "Keeping up with
AI-written code"):

- pressing Study opens a thread instead of a slow dialogue round: "it would be
  better if it started up an agent that then polled back to the study session
  so it stayed awake and ready" — and the thread keeps a review page of its own;
- the thread's agent is "a copy of the page agent's own session" (forked), may
  read the repo and write only its own page;
- the daemon never consumes a thread's messages (the engine is the loop
  waiting on them), and wakes a thread whose engine has gone when a message
  is waiting.

No claude, no network, no review-surface CLI: the agent and the CLI are fakes.

Run directly: python3 -m pytest -q tests/test_study_thread.py
"""

import json
import re

import pytest

from runnerlib import study_thread, surface, tasks
from tests.test_dialogue_actions import FakeCfg, FakeReg, scratch


@pytest.fixture
def quiet(monkeypatch):
    """No review-surface: opening records the session, linking is captured."""
    calls = []
    monkeypatch.setattr(surface, "_create_session_quietly",
                        lambda path, delivery=None: (_ for _ in ()).throw(OSError("no server")))
    monkeypatch.setattr(surface, "_run_cli",
                        lambda args, timeout=25: calls.append(args) or "")
    monkeypatch.setattr(surface.board_events, "emit", lambda *a, **k: None)
    # no page server: the opening message is not posted (tests that need it say so)
    monkeypatch.setattr(study_thread, "_post_as_driver", lambda key, text: False)
    return calls


def parent(work, session="sess-parent"):
    cfg, reg = FakeCfg(scratch()), FakeReg()
    rec = tasks.record(reg, "task-parent")
    rec.update(cwd=str(work), session_id=session)
    return cfg, reg


def test_study_opens_a_thread_page_beside_the_dialogue_and_starts_its_engine(quiet):
    work = scratch()
    cfg, reg = parent(work)
    t = study_thread.start(cfg, reg, "why the lock", "task-parent", "/pages/task-parent.html",
                           passage="with reg.lock(): reg.save()", spawn=lambda cfg, tid: 4242)

    assert t["pid"] == 4242 and t["fork_from"] == "sess-parent" and t["cwd"] == str(work)
    page = study_thread.thread_dir(cfg, t["id"]) / "page.html"
    assert "/surface-theme.css" in page.read_text() and "with reg.lock()" in page.read_text()
    meta = surface.sessions(cfg)[str(page)]
    assert meta["kind"] == study_thread.KIND and meta["thread"] == t["id"]
    assert ["link", "child-of", str(page), "/pages/task-parent.html"] in quiet
    assert ["link", "thread-of", str(page), "/pages/task-parent.html"] in quiet, \
        "the parent page's bell lists its threads"
    assert t["model"] == "opus", "Opus at medium effort by default (driver, 8 Nov 2026)"
    assert study_thread.load(cfg, t["id"])["pid"] == 4242

    with pytest.raises(ValueError, match="no working directory"):
        study_thread.start(FakeCfg(scratch()), FakeReg(), "x", "task-gone", "", spawn=lambda *a: 1)


def test_the_agent_is_a_fork_that_reads_anything_and_writes_only_its_page():
    cfg = FakeCfg(scratch())
    rec = {"id": "thread-20261023-000000-abcdef", "page": "/t/page.html", "cwd": "/repo",
           "model": "sonnet", "topic": "why", "fork_from": "sess-parent", "session_id": ""}
    argv = study_thread.claude_argv(cfg, rec)
    assert argv[argv.index("--resume") + 1] == "sess-parent" and "--fork-session" in argv
    allowed = argv[argv.index("--allowedTools") + 1: argv.index("--append-system-prompt")]
    assert "Edit(//t/page.html)" in allowed and "Write(//t/page.html)" in allowed
    assert not any(a in ("Edit", "Write", "Bash") for a in allowed), "no blanket writes"
    assert [a for a in allowed if a.startswith("Bash(")][0].endswith(" cards propose:*)")
    prompt = argv[argv.index("--append-system-prompt") + 1]
    assert "edits nothing in that folder" in prompt and "/t/page.html" in prompt

    # once it has its own session, a restart resumes THAT, not a new fork
    argv = study_thread.claude_argv(cfg, {**rec, "session_id": "sess-thread"})
    assert argv[argv.index("--resume") + 1] == "sess-thread" and "--fork-session" not in argv


def test_who_answers_is_a_setting_a_start_flag_and_a_chat_command(quiet):
    # "can I choose the models for this? ... For parts I may want opus" (2026-10-23)
    work = scratch()
    cfg, reg = parent(work)
    cfg.learning = {"thread_model": "haiku"}
    assert study_thread.start(cfg, reg, "q", "task-parent", "", spawn=lambda *a: 1)["model"] == "haiku"
    t = study_thread.start(cfg, reg, "q", "task-parent", "", spawn=lambda *a: 1, model="opus")
    assert t["model"] == "opus"

    started = []

    def factory(argv, cwd):
        started.append(argv[argv.index("--model") + 1])
        return agents.pop(0)
    agents = [FakeAgent(["first"]), FakeAgent(["deep answer", "bye"])]
    cli = scripted_cli([
        {"status": "feedback", "prompts": [{"prompt": "/model sonnet", "tag": "message"},
                                           {"prompt": "and the second lock?", "tag": "message"}]},
        {"status": "ended", "prompts": []},
    ], [])
    study_thread.run(cfg, t["id"], cli=cli, agent_factory=factory, log=lambda *a: None)

    assert started == ["opus", "sonnet"], "a switch restarts the process on the new model"
    rec = study_thread.load(cfg, t["id"])
    assert rec["model"] == "sonnet"
    assert study_thread.claude_argv(cfg, rec)[study_thread.claude_argv(cfg, rec).index("--resume") + 1] \
        == "sess-thread", "the restart resumes the thread's own session"


def test_a_model_that_will_not_start_falls_back_to_the_one_that_worked(quiet):
    cfg, t = make_thread(quiet)

    class Broken(FakeAgent):
        def ask(self, text):
            raise RuntimeError("the agent process exited mid-answer")
    agents = [FakeAgent(["first"]), Broken([]), FakeAgent(["still here", "bye"])]
    calls = []
    cli = scripted_cli([
        {"status": "feedback", "prompts": [{"prompt": "/model opus-9", "tag": "message"}]},
        {"status": "feedback", "prompts": [{"prompt": "go on", "tag": "message"}]},
        {"status": "ended", "prompts": []},
    ], calls)
    study_thread.run(cfg, t["id"], cli=cli, agent_factory=lambda a, c: agents.pop(0),
                     log=lambda *a: None)

    assert calls[1][calls[1].index("--agent-reply") + 1].startswith("Now answering with opus-9")
    told = calls[2][calls[2].index("--agent-reply") + 1]
    assert told.startswith("opus-9 would not start, so this is opus again") and told.endswith("still here")
    assert study_thread.load(cfg, t["id"])["model"] == "opus"


class FakeAgent:
    def __init__(self, answers):
        self.asked, self.answers, self.session_id, self.closed = [], list(answers), "", False

    def ask(self, text):
        self.asked.append(text)
        self.session_id = "sess-thread"
        return self.answers.pop(0)

    def close(self):
        self.closed = True


def scripted_cli(responses, calls):
    def cli(args, timeout=25):
        calls.append(args)
        return json.dumps(responses.pop(0))
    return cli


def make_thread(quiet_calls):
    work = scratch()
    cfg, reg = parent(work)
    t = study_thread.start(cfg, reg, "why the lock", "task-parent", "/pages/p.html",
                           passage="with reg.lock(): reg.save()", spawn=lambda *a: 1)
    return cfg, t


def test_the_engine_answers_listens_and_answers_again_until_the_page_ends(quiet):
    cfg, t = make_thread(quiet)
    agent, calls = FakeAgent(["first answer", "second answer", "proposed 1 card"]), []
    cli = scripted_cli([
        {"status": "feedback", "prompts": [{"prompt": "so who takes it?", "tag": "text",
                                            "text": "reg.lock()"}]},
        {"status": "ended", "prompts": []},
    ], calls)

    assert study_thread.run(cfg, t["id"], cli=cli, agent_factory=lambda argv, cwd: agent,
                            log=lambda *a: None) == "ended"

    # the question from the Study button first, with its passage
    assert agent.asked[0].startswith("# Thread"), "the brief rides the first message"
    assert agent.asked[0].endswith("Their first message:\n\n> with reg.lock(): reg.save()"
                                   "\n\nwhy the lock")
    assert t["page"] in agent.asked[0]
    # each answer rides the next poll, which then waits for the driver
    assert calls[0][calls[0].index("--agent-reply") + 1] == "first answer"
    assert agent.asked[1] == "> reg.lock()\n\nso who takes it?"
    assert calls[1][calls[1].index("--agent-reply") + 1] == "second answer"
    # ending the page gets the cards pass, then the engine stops
    assert agent.asked[2].startswith("THREAD ENDED") and agent.closed
    rec = study_thread.load(cfg, t["id"])
    assert (rec["status"], rec["pid"], rec["session_id"]) == ("ended", 0, "sess-thread")


def test_an_idle_engine_goes_to_sleep_and_keeps_its_session(quiet, monkeypatch):
    cfg, t = make_thread(quiet)
    now = [1000.0]
    monkeypatch.setattr(study_thread, "IDLE_LIMIT_S", 60)

    def cli(args, timeout=25):
        now[0] += 61                         # a poll chunk passes with nothing sent
        return json.dumps({"status": "timeout", "prompts": []})

    agent = FakeAgent(["first answer"])
    assert study_thread.run(cfg, t["id"], cli=cli, agent_factory=lambda a, c: agent,
                            clock=lambda: now[0], log=lambda *a: None) == "idle"
    rec = study_thread.load(cfg, t["id"])
    assert rec["status"] == "asleep" and rec["session_id"] == "sess-thread" and rec["pid"] == 0


def test_an_archived_thread_stops_its_agent_and_keeps_its_session(quiet):
    """Archive, not end (driver, round 24): the page answers the poll with
    "archived", the agent stops to free the machine, and the thread is left
    asleep, not ended, so a later message wakes the same conversation."""
    cfg, t = make_thread(quiet)

    def cli(args, timeout=25):
        return json.dumps({"status": "archived"})

    agent = FakeAgent(["first answer"])
    assert study_thread.run(cfg, t["id"], cli=cli, agent_factory=lambda a, c: agent,
                            log=lambda *a: None) == "archived"
    rec = study_thread.load(cfg, t["id"])
    assert agent.closed
    assert rec["status"] == "asleep" and rec["session_id"] == "sess-thread" and rec["pid"] == 0


def test_the_daemon_wakes_a_sleeping_thread_only_when_a_message_waits(quiet):
    cfg, t = make_thread(quiet)
    page = t["page"]
    sess = {page: {**surface.sessions(cfg)[page], "key": "k1"}}
    woke = []
    spawn = lambda cfg, tid: woke.append(tid) or 777

    rec = study_thread.load(cfg, t["id"])
    rec.update(pid=0, status="asleep")
    study_thread.save(cfg, rec)
    assert study_thread.wake(cfg, lambda *a: None, sess,
                             status=lambda k: {"status": "open", "pending_prompts": 0},
                             spawn=spawn) == []
    assert study_thread.wake(cfg, lambda *a: None, sess,
                             status=lambda k: {"status": "open", "pending_prompts": 1},
                             spawn=spawn) == [t["id"]]
    assert study_thread.load(cfg, t["id"])["pid"] == 777

    # a live engine, or an ended thread, is left alone
    import os
    rec = study_thread.load(cfg, t["id"])
    rec["pid"] = os.getpid()
    study_thread.save(cfg, rec)
    assert study_thread.wake(cfg, lambda *a: None, sess,
                             status=lambda k: {"status": "open", "pending_prompts": 1},
                             spawn=spawn) == []
    rec.update(pid=0, status="ended")
    study_thread.save(cfg, rec)
    assert study_thread.wake(cfg, lambda *a: None, sess,
                             status=lambda k: {"status": "open", "pending_prompts": 1},
                             spawn=spawn) == []


def test_the_daemon_never_consumes_a_thread_page(quiet, monkeypatch):
    cfg, t = make_thread(quiet)
    s = surface.sessions(cfg)
    s[t["page"]]["key"] = "k1"
    # beside it, an ordinary dialogue page with a send waiting: that one IS consumed
    s["/pages/task-other.html"] = {"kind": "task", "task": "task-other", "key": "k2",
                                   "open": True}
    surface._save_sessions(cfg, s)
    monkeypatch.setattr(surface, "_read_outbox", lambda cfg: [{"key": "k1"}, {"key": "k2"}])
    monkeypatch.setattr(surface, "_sweep_stale", lambda *a: None)
    monkeypatch.setattr(surface, "_ensure_server", lambda *a: None)
    monkeypatch.setattr(surface, "_adopt_unowned", lambda *a: None)
    monkeypatch.setattr(surface, "_attach_requested", lambda *a: None)
    monkeypatch.setattr(study_thread, "wake", lambda *a, **k: [])
    consumed = []
    monkeypatch.setattr(surface, "_consume", lambda *a: consumed.append(a[3]))
    try:
        surface._tick(cfg, FakeReg(), lambda *a: None)
    except Exception:
        pass                                # later tick stages need more world than this
    assert consumed == ["/pages/task-other.html"]


def test_the_driver_talking_about_an_ended_session_does_not_end_the_thread(quiet):
    cfg, t = make_thread(quiet)
    agent = FakeAgent(["first", "it stops polling", "bye"])
    cli = scripted_cli([
        {"status": "feedback", "prompts": [{"prompt": "what happens after the session has ended?",
                                            "tag": "message"}]},
        {"status": "ended", "prompts": []},
    ], [])
    study_thread.run(cfg, t["id"], cli=cli, agent_factory=lambda a, c: agent, log=lambda *a: None)
    assert agent.asked[1] == "what happens after the session has ended?"
    assert agent.asked[2].startswith("THREAD ENDED")

    # the CLI's own session-over line, outside the JSON, still ends it
    agent = FakeAgent(["first", "bye"])
    cfg, t = make_thread(quiet)
    assert study_thread.run(cfg, t["id"], cli=lambda args, timeout=25: "The driver ended the session.",
                            agent_factory=lambda a, c: agent, log=lambda *a: None) == "ended"


class Broken(FakeAgent):
    def ask(self, text):
        self.asked.append(text)
        raise BrokenPipeError("the agent process is gone")


def test_a_bad_model_left_by_an_earlier_engine_still_falls_back(quiet):
    cfg, t = make_thread(quiet)
    rec = study_thread.load(cfg, t["id"])
    rec.update(model="opsu", good_model="sonnet", session_id="sess-thread")
    study_thread.save(cfg, rec)
    started, calls = [], []

    def factory(argv, cwd):
        started.append(argv[argv.index("--model") + 1])
        return agents.pop(0)
    agents = [Broken([]), FakeAgent(["the answer", "bye"])]
    cli = scripted_cli([
        {"status": "feedback", "prompts": [{"prompt": "go on", "tag": "message"}]},
        {"status": "ended", "prompts": []},
    ], calls)
    study_thread.run(cfg, t["id"], cli=cli, agent_factory=factory, log=lambda *a: None)

    assert started == ["opsu", "sonnet"]
    told = calls[1][calls[1].index("--agent-reply") + 1]
    assert told == "opsu would not start, so this is sonnet again.\n\nthe answer"
    assert study_thread.load(cfg, t["id"])["model"] == "sonnet"


class DiesSecond(FakeAgent):
    """Answers the first question, then its process dies."""
    def ask(self, text):
        if self.asked:
            self.asked.append(text)
            raise RuntimeError("the agent process exited mid-answer")
        return super().ask(text)


def test_an_agent_that_dies_mid_answer_is_restarted_once_then_the_driver_is_told(quiet):
    for after_restart, told in ((FakeAgent(["recovered", "bye"]), "recovered"),
                                (Broken([]), "BROKEN")):
        cfg, t = make_thread(quiet)
        agents = [DiesSecond(["first"]), after_restart, FakeAgent(["bye"])]
        calls = []
        cli = scripted_cli([
            {"status": "feedback", "prompts": [{"prompt": "why?", "tag": "message"}]},
            {"status": "ended", "prompts": []},
        ], calls)
        assert study_thread.run(cfg, t["id"], cli=cli, agent_factory=lambda a, c: agents.pop(0),
                                log=lambda *a: None) == "ended"
        said = calls[1][calls[1].index("--agent-reply") + 1]
        if told == "BROKEN":
            # the driver is told what went wrong, not only that it did (7 Dec 2026)
            assert said.startswith("The reply could not be completed: ") and said.endswith("start a new thread from Threads."), "it ends with what to do"
            assert said != study_thread.RETRY_LATER
            assert "stopped running" in said, "in words a person can act on"
        else:
            assert said == told


def test_an_error_result_from_the_cli_is_a_failure_not_an_answer():
    import sys
    script = ("import sys, json; sys.stdin.readline(); print(json.dumps({'type': 'result', "
              "'is_error': True, 'result': 'model not found', 'session_id': 's1'}), flush=True)")
    agent = study_thread.Agent([sys.executable, "-c", script], cwd=str(scratch()))
    try:
        with pytest.raises(RuntimeError, match="model not found"):
            agent.ask("hello")
    finally:
        agent.close()


# --------------------------------------------------------------------------- talk, then study


def test_a_thread_started_to_talk_opens_on_the_passage_and_offers_study(quiet):
    """"select a passage, start a message thread about it ... Study is an option
    inside the thread: I just tell it I'd like to study, or it offers me some
    options to pick from" (driver, 7 Nov 2026)."""
    work = scratch()
    cfg, reg = parent(work)
    t = study_thread.start(cfg, reg, "this passage", "task-parent", "/pages/p.html",
                           passage="Three clinics quote a price that includes aftercare.",
                           spawn=lambda *a: 1)
    # nothing typed: the thread is named by the passage, not by the fallback
    assert "mode" not in t, "one kind of thread (driver, 5 Dec 2026)"
    assert t["title"] == "Thread: Three clinics quote a price that includes aftercare."
    page = study_thread.thread_dir(cfg, t["id"]) / "page.html"
    assert "<h1>Thread: Three clinics" in page.read_text()
    assert "teach you" in page.read_text() and "add an annotation" in page.read_text(), \
        "the page says what else the thread does"
    assert surface.sessions(cfg)[str(page)]["title"].startswith("Thread: Three clinics")

    argv = study_thread.claude_argv(cfg, t)
    allowed = argv[argv.index("--allowedTools") + 1: argv.index("--append-system-prompt")]
    assert any(a.endswith(" study:*)") for a in allowed), "it can start a study session"
    assert any(a.endswith(f" study-thread promote {t['id']}:*)") for a in allowed), \
        "it can send a note to its own page, and no other"
    assert not any(a in ("Edit", "Write", "Bash") for a in allowed), "still no blanket writes"
    prompt = argv[argv.index("--append-system-prompt") + 1]
    assert study_thread.OPENING in prompt
    assert "edits nothing in that folder" in prompt
    assert "study \"<the topic, in their words>\" --from task-parent" in prompt
    assert "numbered options" in prompt and "One of them is always to learn about" in prompt
    assert f"study-thread promote {t['id']}" in prompt and "Never send one they have not seen" in prompt

    # a long passage is cut for the title; a typed note names it as typed
    long = study_thread.thread_title("this passage", "word " * 40)
    assert long.startswith("Thread: word word") and long.endswith("…") and len(long) <= 70
    assert study_thread.thread_title("why aftercare", "x") == "Thread: why aftercare"
    # attached files ride in the text as lines; the title keeps only the words, on one line
    with_file = "why aftercare\nand when\n\n[attached file plan.pdf: /state/att/abc.pdf]"
    assert study_thread.thread_title(with_file, "x") == "Thread: why aftercare and when"


def test_one_kind_of_thread_teaches_when_asked_and_old_mode_records_still_run(quiet):
    """"Predefined modes are an unnecessary pigeon hole at this point" (driver,
    5 Dec 2026): one kind of thread; it teaches, explanation first, when asked.
    Records that still carry a `mode` run the same."""
    cfg, t = make_thread(quiet)
    assert t["title"] == "Thread: why the lock" and "mode" not in t
    prompt = study_thread.system_prompt(cfg, t)
    assert study_thread.OPENING in prompt
    flat = " ".join(prompt.split())
    assert "Explain first" in flat and "do not quiz them on it cold" in flat
    for old in ("learn", "study", "talk"):
        assert study_thread.OPENING in study_thread.system_prompt(cfg, {**t, "mode": old})


def test_a_settled_note_lands_in_the_pages_own_queue(quiet, monkeypatch):
    """Bug report, 3 Dec 2026: "the note is stated to be queued, but doesn't
    appear in the 'queued' panel for the user to see/delete/edit". The note
    goes into the page's queue on the page server, attached to the passage,
    and nothing is kept on the runner's side (it would arrive twice)."""
    posted, queued = [], []
    monkeypatch.setattr(study_thread, "_post", lambda url, text: posted.append((url, text)) or True)
    monkeypatch.setattr(study_thread, "_queue", lambda key, prompt: queued.append((key, prompt)) or True)
    work = scratch()
    cfg, reg = parent(work)
    _record(cfg, "/pages/p.html", "pagekey")
    t = study_thread.start(cfg, reg, "this passage", "task-parent", "/pages/p.html",
                           passage="Clinic B includes aftercare", spawn=lambda *a: 1)

    note = study_thread.promote(cfg, t["id"], "Make clinic B the pick.")
    assert note["queued"] is True and note["task"] == "task-parent"
    key, prompt = queued[-1]
    assert key == "pagekey"
    assert prompt["prompt"].startswith("From the thread “Clinic B includes aftercare”: ")
    assert prompt["prompt"].endswith("Make clinic B the pick.")
    assert prompt["text"] == "Clinic B includes aftercare"
    assert prompt["thread_title"] == t["title"], "the thread's window lists the notes it sent"
    assert posted == [], "no reply on the page: the note itself is in the queue"
    assert tasks.carried(cfg, "task-parent") == [], "not also carried: it would arrive twice"


def test_the_queue_write_is_a_push_to_the_pages_queued_notes(monkeypatch):
    seen = {}

    class Resp:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake(req, timeout=0):
        seen.update(url=req.full_url, origin=req.get_header("Origin"),
                    body=json.loads(req.data))
        return Resp()
    monkeypatch.setattr("urllib.request.urlopen", fake)
    monkeypatch.setattr(surface, "upstream", lambda: "http://127.0.0.1:4000/")
    assert study_thread._queue("abc", {"prompt": "x"})
    assert seen["url"] == "http://127.0.0.1:4000/api/abc/queued-notes"
    assert seen["origin"] is None, "an agent call, not a browser one"
    assert seen["body"] == {"prompt": {"prompt": "x"}}


def test_a_threads_first_page_leaves_what_a_thread_is_to_the_page_server(quiet):
    """The page server's chat window says what every thread is, in one text
    for all of them (driver, round 18: an older thread still showed the old
    line its own page carried)."""
    work = scratch()
    cfg, reg = parent(work)
    t = study_thread.start(cfg, reg, "q", "task-parent", "", spawn=lambda *a: 1)
    html = (study_thread.thread_dir(cfg, t["id"]) / "page.html").read_text()
    assert "review-surface:about" not in html
    assert "review-surface:…" in study_thread.PROMPT.read_text(), "the agent keeps the other lines"

def test_a_settled_note_is_carried_to_the_page_when_the_page_server_will_not_queue_it(quiet, monkeypatch):
    """"We will need a way to promote a conversation conclusion to the main
    agent, possibly adding something to the queue" (driver, 8 Nov 2026)."""
    posted = []
    monkeypatch.setattr(study_thread, "_post", lambda url, text: posted.append((url, text)) or True)
    monkeypatch.setattr(study_thread, "_queue", lambda key, prompt: False)
    work = scratch()
    cfg, reg = parent(work)
    _record(cfg, "/pages/p.html", "pagekey")
    t = study_thread.start(cfg, reg, "this passage", "task-parent", "/pages/p.html",
                           passage="Clinic B includes aftercare", spawn=lambda *a: 1)

    note = study_thread.promote(cfg, t["id"], "Make clinic B the pick: aftercare is included.")
    assert note["task"] == "task-parent"
    assert posted[-1][0].endswith("/api/pagekey/agent-reply")
    assert posted[-1][1].startswith("Kept for this page's next round, from the thread")
    assert "not in this page's queue panel" in posted[-1][1], "it does not claim to be queued"
    with pytest.raises(ValueError):
        study_thread.promote(cfg, t["id"], "   ")

    # it rides the driver's next round, after their own words, then is gone
    tasks.record(reg, "task-parent")["iteration"] = 2
    ev = tasks.write_feedback(cfg, reg, "task-parent", str(work),
                              [{"text": "tighten the table", "anchor": ""}])
    fb = ev["payload"]["feedback"]
    assert fb.index("tighten the table") < fb.index("Make clinic B the pick")
    assert "> Clinic B includes aftercare" in fb and "From the side thread" in fb
    assert tasks.carried(cfg, "task-parent") == []


def _record(cfg, path, key):
    sess = surface.sessions(cfg)
    sess[path] = {"key": key, "open": True, "kind": "task", "task": "task-parent"}
    surface._save_sessions(cfg, sess)


def test_the_chat_window_shows_what_the_agent_is_doing_while_it_answers(quiet, monkeypatch):
    """"It is quite slow though isn't it. Does it show thinking? Or some kind of
    you're waiting indicator?" (driver, 8 Nov 2026)."""
    ev = {"type": "assistant", "message": {"content": [
        {"type": "thinking", "thinking": "They want the trade-off, not the history."},
        {"type": "tool_use", "name": "Read", "input": {"file_path": "/w/notes/clinics.md"}},
        {"type": "tool_use", "name": "Grep", "input": {"pattern": "aftercare"}},
        {"type": "text", "text": "the answer itself is not progress"}]}}
    assert study_thread.progress_lines(ev) == [
        "They want the trade-off, not the history.", "Reading clinics.md…",
        "Searching for aftercare…"]
    assert study_thread.progress_lines({"type": "result"}) == []

    # the engine hands each agent a relay to the thread page's thinking route
    cfg, t = make_thread(quiet)
    sess = surface.sessions(cfg)
    sess[t["page"]]["key"] = "threadkey"
    surface._save_sessions(cfg, sess)
    posted = []
    monkeypatch.setattr(study_thread, "_post", lambda url, text: posted.append((url, text)) or True)
    agent = FakeAgent(["first", "closing"])
    study_thread.run(cfg, t["id"], cli=scripted_cli([{"status": "ended", "prompts": []}], []),
                     agent_factory=lambda a, c: agent, log=lambda *a: None)
    agent.progress("Reading clinics.md…")
    url = f"{surface.upstream()}/api/threadkey/agent-thinking"
    assert posted == [(url, "Opening a copy of the page's own session to answer from…"),
                      (url, "Reading clinics.md…")], "the first start says so at once"


def test_a_thread_page_never_replaces_its_dialogue_page():
    """A thread's page carries its task id, but it sits beside the dialogue's
    page: marking it a replacement made the dialogue read "This is an older
    page. The newest in this line of work is Thread: …" (seen 8 Nov 2026)."""
    store = {"/s/task-a.html": {"task": "task-a", "key": "dialogue", "kind": "task", "opened": 1},
             "/t/page.html": {"task": "task-a", "key": "thread", "kind": "study", "opened": 2}}
    assert surface._replaced_page(store, "/t/other.html", "task-a", "study") == ""
    # ...and a real next page of the task (a handoff) replaces the dialogue, not the thread
    assert surface._replaced_page(store, "/s/task-a-implement.html", "task-a", "task") == "dialogue"


def test_thinking_streams_into_the_chat_a_sentence_at_a_time_and_only_once():
    """"It really does need better indicators (and ideally some level of
    thinking tokens actually being streamed)" (driver, 8 Nov 2026). The agent
    runs with summarized thinking streamed in pieces; the window gets whole
    sentences as they finish, and the full thinking block that follows is not
    posted a second time."""
    import sys
    argv = study_thread.claude_argv(FakeCfg(scratch()), {
        "id": "thread-20261108-000000-abcdef", "page": "/t/page.html", "cwd": "/w",
        "model": "sonnet", "topic": "t", "fork_from": "", "session_id": ""})
    assert "--include-partial-messages" in argv
    assert argv[argv.index("--thinking-display") + 1] == "summarized"
    assert argv[argv.index("--effort") + 1] == "medium"

    def delta(text):
        return {"type": "stream_event", "event": {"type": "content_block_delta",
                "delta": {"type": "thinking_delta", "thinking": text}}}
    events = [delta("They want the trade-off"), delta(", not the history. Then I"),
              delta(" check the page"), {"type": "stream_event", "event": {"type": "content_block_stop"}},
              {"type": "assistant", "message": {"content": [
                  {"type": "thinking", "thinking": "They want the trade-off, not the history. "
                                                   "Then I check the page"},
                  {"type": "tool_use", "name": "Read", "input": {"file_path": "/w/page.html"}}]}},
              {"type": "result", "result": "the answer", "session_id": "s1"}]
    script = ("import sys, json; sys.stdin.readline()\n"
              f"for e in {events!r}: print(json.dumps(e), flush=True)")
    agent = study_thread.Agent([sys.executable, "-c", script], cwd=str(scratch()))
    lines = []
    agent.progress = lines.append
    try:
        assert agent.ask("hello") == "the answer"
    finally:
        agent.close()
    assert lines == ["They want the trade-off, not the history.", "Then I check the page",
                     "Reading page.html…"]


def test_an_image_in_a_study_thread_reaches_the_tutor():
    img = {"type": "image", "path": "/att/k/b.png", "name": "b.png"}
    text = study_thread.message_text([{"prompt": "what is this?", "attachments": [img]},
                                      {"prompt": "", "attachments": [img]}])
    assert text.count("[attached image b.png: /att/k/b.png]") == 2


def test_a_thread_can_search_the_web_load_skills_and_read_the_projects_dirs(monkeypatch):
    """Bug report, 3 Dec 2026: "no web access (worst one); not able to load
    skills (pretty bad); limited read access compared to main session". It
    still writes only its own page."""
    from runnerlib import projects
    cfg = FakeCfg(scratch())
    other = scratch()
    monkeypatch.setattr(projects, "load", lambda d: {"proj": {"dirs": ["/repo", str(other)]}})
    rec = {"id": "thread-20261203-000000-abcdef", "page": "/t/page.html", "cwd": "/repo",
           "model": "opus", "topic": "why", "fork_from": "s", "session_id": "",
           "project": "proj"}
    argv = study_thread.claude_argv(cfg, rec)
    allowed = argv[argv.index("--allowedTools") + 1: argv.index("--append-system-prompt")]
    assert {"WebSearch", "WebFetch", "Skill"} <= set(allowed)
    assert not any(a in ("Edit", "Write", "Bash") for a in allowed), "still no blanket writes"
    dirs = argv[argv.index("--add-dir") + 1: argv.index("--allowedTools")]
    assert dirs == [str(other)], "the project's other directories; its cwd is already readable"

    cfg.learning = {"thread_tools": ["mcp__search"]}
    argv = study_thread.claude_argv(cfg, {**rec, "project": ""})
    assert "mcp__search" in argv and "--add-dir" not in argv
    # one name written without brackets is one tool, not one per letter
    cfg.learning = {"thread_tools": "mcp__search"}
    argv = study_thread.claude_argv(cfg, {**rec, "project": ""})
    assert "mcp__search" in argv and "m" not in argv


class RefusingAgent(FakeAgent):
    """Refuses every message on the models in `refuse`, as the API does when a
    model's safeguards flag it."""

    def __init__(self, answers, model, refuse):
        super().__init__(answers)
        self.model, self.refuse = model, refuse

    def ask(self, text):
        if self.model in self.refuse:
            self.asked.append(text)
            raise RuntimeError("the agent answered with an error: API Error: Opus 5.5's "
                               "safeguards flagged this message. Claude Code can't respond "
                               "to this message with Opus")
        return super().ask(text)


def test_a_refused_message_says_why_and_the_thread_carries_on_with_another_model(quiet):
    """A deployment, 5 Dec 2026: "all my requests except the first one kept failing with
    'That answer failed'". The API refused on Opus, and every retry carried the
    refused message."""
    cfg, t = make_thread(quiet)
    started = []

    def factory(argv, cwd):
        model = argv[argv.index("--model") + 1]
        started.append(model)
        return RefusingAgent(["on sonnet", "and again", "bye"], model, {"opus"})
    cli = scripted_cli([
        {"status": "feedback", "prompts": [{"prompt": "simulate a chain of thought", "tag": "message"}]},
        {"status": "feedback", "prompts": [{"prompt": "and now?", "tag": "message"}]},
        {"status": "ended", "prompts": []},
    ], calls := [])
    rec = study_thread.load(cfg, t["id"])
    rec["session_id"] = "sess-thread"
    study_thread.save(cfg, rec)
    study_thread.run(cfg, t["id"], cli=cli, agent_factory=factory, log=lambda *a: None)
    replies = [c[c.index("--agent-reply") + 1] for c in calls if "--agent-reply" in c]
    assert started[:2] == ["opus", "sonnet"]
    assert replies[0].startswith("opus declined to answer this message because Anthropic's safety check flagged it")
    assert replies[0].endswith("on sonnet") and "That answer failed" not in replies[0]
    assert replies[1] == "and again", "later messages are answered, not failed"
    assert study_thread.load(cfg, t["id"])["model"] == "sonnet"


def test_a_poll_that_overruns_does_not_end_the_engine(quiet):
    import subprocess
    cfg, t = make_thread(quiet)
    rec = study_thread.load(cfg, t["id"])
    rec["session_id"] = "sess-thread"
    study_thread.save(cfg, rec)
    responses = [None, {"status": "feedback", "prompts": [{"prompt": "hi", "tag": "message"}]},
                 {"status": "ended", "prompts": []}]
    calls = []

    def cli(args, timeout=25):
        calls.append(args)
        r = responses.pop(0)
        if r is None:
            raise subprocess.TimeoutExpired(args, timeout)
        return json.dumps(r)
    agent = FakeAgent(["hello", "bye"])
    assert study_thread.run(cfg, t["id"], cli=cli, agent_factory=lambda a, c: agent,
                            log=lambda *a: None) == "ended"
    assert agent.asked[0] == "hi", "it listened again and answered"


def test_the_opening_message_is_in_the_chat_and_answered_from_the_first_poll(quiet, monkeypatch):
    """"The opening user message does not go in the chat box, like any
    consequent ones do" (driver, 6 Dec 2026)."""
    posted = []
    monkeypatch.setattr(study_thread, "_post_as_driver",
                        lambda key, text: posted.append((key, text)) or True)

    class Known(dict):  # the page server knows every page: each has a key
        def get(self, path, default=None):
            return {"key": "threadkey00000001"}
    monkeypatch.setattr(surface, "sessions", lambda cfg: Known())
    work = scratch()
    cfg, reg = parent(work)
    t = study_thread.start(cfg, reg, "why the lock", "task-parent", "/pages/p.html",
                           passage="with reg.lock(): reg.save()", spawn=lambda *a: 1)
    assert [text for _, text in posted] == ["why the lock"]
    assert study_thread.load(cfg, t["id"])["opened_in_chat"] is True
    agent, calls = FakeAgent(["first answer", "bye"]), []
    cli = scripted_cli([
        {"status": "feedback", "prompts": [{"prompt": "why the lock", "tag": "message"}]},
        {"status": "ended", "prompts": []},
    ], calls)
    study_thread.run(cfg, t["id"], cli=cli, agent_factory=lambda a, c: agent, log=lambda *a: None)
    assert "--agent-reply" not in calls[0], "nothing is answered before the chat's message arrives"
    assert agent.asked[0].endswith("Their first message:\n\nwhy the lock")
    assert study_thread.OPENING in agent.asked[0], "the brief rides that first answer"
    # nothing typed (the card's fallback): the chat shows the passage it is about
    assert study_thread.opening_words("this passage", "Clinic B includes aftercare") == \
        "About this passage: “Clinic B includes aftercare”"


def test_the_step_the_chat_shows_reads_as_words():
    """The chat window shows the latest step as one phrase (driver, 6 Dec 2026)."""
    def ev(name, args):
        return {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": name, "input": args}]}}
    assert study_thread.progress_lines(ev("Grep", {"pattern": "aftercare"})) == ["Searching for aftercare…"]
    assert study_thread.progress_lines(ev("Grep", {"pattern": "CHIMES|freq"})) == ["Searching the project…"]
    assert study_thread.progress_lines(ev("WebSearch", {"query": "x"})) == ["Searching the web…"]
    assert study_thread.progress_lines(ev("Skill", {})) == ["Loading a skill…"]



def test_a_thread_started_on_a_passage_says_where_on_its_page(quiet):
    """Threads started from the annotation box show as a card at their element
    (driver, 8 Dec 2026); the page server reads where from the thread's page."""
    work = scratch()
    cfg, reg = parent(work)
    t = study_thread.start(cfg, reg, "why?", "task-parent", "/pages/p.html",
                           passage="Clinic B includes aftercare", spawn=lambda *a: 1,
                           selector="main > p:nth-of-type(2)")
    html = (study_thread.thread_dir(cfg, t["id"]) / "page.html").read_text()
    assert '<meta name="review-surface:anchor" content="main &gt; p:nth-of-type(2)">' in html
    assert '<meta name="review-surface:anchor-text" content="Clinic B includes aftercare">' in html
    assert t["anchor"] == "main > p:nth-of-type(2)"
    # the page as a whole, with no click, has nowhere to hang it
    t2 = study_thread.start(cfg, reg, "why?", "task-parent", "/pages/p.html", spawn=lambda *a: 1,
                            selector="body")
    assert t2["anchor"] == "" and "review-surface:anchor" not in (
        study_thread.thread_dir(cfg, t2["id"]) / "page.html").read_text()
    # with the click (driver, 8 Dec 2026: it "defaults to a top left corner"), it opens at the click
    t3 = study_thread.start(cfg, reg, "why?", "task-parent", "/pages/p.html", spawn=lambda *a: 1,
                            selector="body", point={"x": 640, "y": 1210}, center={"x": 700, "y": 1290})
    assert t3["anchor"] == "body" and t3["anchor_point"] == [640, 1210]
    # the page names its body "html > body" too: the same whole page
    t4 = study_thread.start(cfg, reg, "why?", "task-parent", "/pages/p.html", spawn=lambda *a: 1,
                            selector="html > body")
    assert t4["anchor"] == "", "no click, the whole page: nowhere to hang it"
    head = (study_thread.thread_dir(cfg, t3["id"]) / "page.html").read_text()
    assert '<meta name="review-surface:anchor-point" content="640,1210">' in head
    assert '<meta name="review-surface:anchor-center" content="700,1290">' in head, \
        "where the annotation box was: the card takes its place (9 Dec 2026)"
