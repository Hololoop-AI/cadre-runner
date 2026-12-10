"""Surface feedback parsing: `poll --json` emits one JSON line; tokens are
authoritative, everything else is driver feedback. The old TOON parsing lost
real feedback twice (digit-only uid assumption, unquoted bare cells) — JSON
exists so that class of bug cannot recur."""

import pytest
import json
import unittest
from pathlib import Path

from runnerlib import surface
from runnerlib.surface import _classify_prompts, _parse_feedback


def poll_line(status, prompts):
    return json.dumps({"file": "/x/a.html", "status": status,
                       "prompts": prompts}) + "\n"


class ParseTest(unittest.TestCase):
    def test_decision_and_free_text(self):
        raw = poll_line("feedback", [
            {"uid": "1", "prompt": "CADRE_DECISION gate=task story=t-1 task=t-1 "
                                   "verdict=approve", "tag": "choice"},
            {"uid": "2", "prompt": "this section worries me a little", "tag": "div"},
        ])
        payload, structured, free = _parse_feedback(raw)
        self.assertEqual(payload["status"], "feedback")
        self.assertEqual(structured, [{"type": "task_decision", "gate": "task",
                                       "story": "t-1", "task": "t-1",
                                       "verdict": "approve", "text": "", "uid": "1",
                                       "selector": "", "tag": "choice",
                                       "anchor": ""}])
        self.assertEqual(free, [{"text": "this section worries me a little",
                                 "uid": "2", "selector": "", "tag": "div",
                                 "anchor": ""}])

    def test_answer_multiline_and_commas(self):
        raw = poll_line("feedback", [
            {"uid": "", "prompt": "CADRE_ANSWER ticket=nex-151-ab12cd34 :: "
                                  "go with the flow registry shape,\nsecond line"},
        ])
        _, structured, free = _parse_feedback(raw)
        self.assertEqual(structured[0]["ticket"], "nex-151-ab12cd34")
        self.assertIn("second line", structured[0]["text"])
        self.assertEqual(free, [])

    def test_non_json_raw_is_none(self):
        payload, structured, free = _parse_feedback("session:\n  status: opened\n")
        self.assertIsNone(payload)
        self.assertEqual((structured, free), ([], []))

    def test_classify_only_nonempty(self):
        structured, free = _classify_prompts([{"prompt": ""}, {"prompt": "  "},
                                              {"prompt": "real note"}])
        self.assertEqual(structured, [])
        self.assertEqual([f["text"] for f in free], ["real note"])

    def test_attached_images_reach_the_agent_as_paths(self):
        """Attach images used to vanish here: only `prompt` and the anchor were
        kept, so the agent never learned an image existed."""
        img = {"id": "ab.png", "type": "image", "path": "/state/attachments/k/ab.png",
               "mime": "image/png", "width": 20, "height": 10, "name": "shot.png"}
        _, structured, free = _parse_feedback(poll_line("feedback", [
            {"uid": "1", "prompt": "this looks off", "text": "Hello", "attachments": [img]},
            {"uid": "2", "prompt": "", "attachments": [img]},
            {"uid": "3", "prompt": "CADRE_DECISION gate=task story=t-1 task=t-1 "
                                   "verdict=continue", "attachments": [img]},
        ]))
        line = "[attached image shot.png, 20x10: /state/attachments/k/ab.png]"
        self.assertEqual(free[0]["text"], "this looks off\n\n" + line)
        self.assertEqual(free[1]["text"], line, "an image with no words is still feedback")
        self.assertEqual(structured[0]["text"], line)
        from runnerlib.tasks import format_feedback
        self.assertIn(line, format_feedback(free))

    def test_an_attached_file_is_named_as_a_file(self):
        """Any file can be attached now (driver, round 23): a PDF reaches the
        agent as a file, by its name and path, not as an image."""
        doc = {"id": "cd.pdf", "type": "file", "path": "/state/attachments/k/cd.pdf",
               "mime": "application/pdf", "name": "plan.pdf"}
        _, _, free = _parse_feedback(poll_line("feedback", [
            {"uid": "1", "prompt": "see this", "attachments": [doc]}]))
        self.assertEqual(free[0]["text"],
                         "see this\n\n[attached file plan.pdf: /state/attachments/k/cd.pdf]")

    def test_annotation_anchor_survives(self):
        """The audit's finding: the payload carries uid/selector/tag/text and
        only `prompt` was kept, so the agent got a floating sentence."""
        raw = poll_line("feedback", [
            {"uid": "7", "prompt": "this contract is too loose", "tag": "li",
             "selector": "section:nth-of-type(3) li:nth-child(2)",
             "text": "the parser accepts any well-formed row"},
        ])
        _, _, free = _parse_feedback(raw)
        self.assertEqual(free, [{
            "text": "this contract is too loose", "uid": "7", "tag": "li",
            "selector": "section:nth-of-type(3) li:nth-child(2)",
            "anchor": "the parser accepts any well-formed row"}])

    def test_answer_carries_its_anchor(self):
        raw = poll_line("feedback", [
            {"uid": "3", "prompt": "CADRE_ANSWER ticket=nex-1-ab :: go with B",
             "tag": "choice", "selector": "form", "text": "Which storage shape?"},
        ])
        _, structured, _ = _parse_feedback(raw)
        self.assertEqual(structured[0]["anchor"], "Which storage shape?")
        self.assertEqual(structured[0]["selector"], "form")


class MirrorTest(unittest.TestCase):
    """What actually reaches the board for one annotated note."""

    def _consume(self, prompts, meta):
        import tempfile
        import types
        from pathlib import Path
        events, comments = [], []

        class FakeGH:
            def comment(self, repo, pr, body):
                comments.append((repo, pr, body))

        with tempfile.TemporaryDirectory() as td:
            cfg = types.SimpleNamespace(data_dir=Path(td))
            orig_emit, orig_cli = surface.board_events.emit, surface._run_cli
            surface.board_events.emit = lambda kind, **kw: events.append((kind, kw))
            surface._run_cli = lambda *a, **kw: poll_line("feedback", prompts)
            try:
                surface._consume(cfg, None, lambda m: None,
                                 str(Path(td) / "a.html"), meta)
            finally:
                surface.board_events.emit = orig_emit
                surface._run_cli = orig_cli
        return events, comments

    def test_board_event_carries_the_anchor_and_nothing_reaches_github(self):
        events, comments = self._consume(
            [{"uid": "9", "prompt": "narrow this", "tag": "p", "selector": "p#x",
              "text": "any well-formed row is accepted"}],
            {"story": "nex-1", "pr": 12, "repo": "o/r"})
        kinds = dict((k, v) for k, v in events)
        self.assertEqual(kinds["surface_feedback"]["anchor"],
                         "any well-formed row is accepted")
        self.assertEqual(kinds["surface_feedback"]["selector"], "p#x")
        # a page that still names a PR is not mirrored to it any more
        self.assertEqual(comments, [])


class AgentReplyTest(unittest.TestCase):
    """Replies go back onto the surface, and the poll they ride must not eat
    feedback the driver had already queued."""

    def _cfg(self, td, open_session=True):
        import types
        from pathlib import Path
        cfg = types.SimpleNamespace(data_dir=Path(td))
        art = surface._dir(cfg) / "notice-nex-1.html"
        art.write_text("<html></html>")
        surface._save_sessions(cfg, {str(art): {"kind": "notice",
                                                "open": open_session,
                                                "story": "nex-1"}})
        return cfg, art

    def test_posts_the_reply_and_drains_queued_feedback(self):
        import tempfile
        calls, events = [], []

        def fake_cli(args, timeout=25):
            calls.append(args)
            return poll_line("feedback", [{"uid": "1", "prompt": "one more thing",
                                           "tag": "p"}])

        with tempfile.TemporaryDirectory() as td:
            cfg, art = self._cfg(td)
            orig_cli, orig_avail = surface._run_cli, surface.available
            orig_emit = surface.board_events.emit
            surface._run_cli = fake_cli
            surface.available = lambda: True
            surface.board_events.emit = lambda kind, **kw: events.append((kind, kw))
            try:
                sent = surface.agent_reply(cfg, None, lambda m: None,
                                           art, "round 2 done")
            finally:
                surface._run_cli, surface.available = orig_cli, orig_avail
                surface.board_events.emit = orig_emit

        self.assertTrue(sent)
        self.assertIn("--agent-reply", calls[0])
        self.assertIn("round 2 done", calls[0])
        self.assertIn("--timeout-ms", calls[0])  # must never block the daemon
        self.assertIn("surface_feedback", [k for k, _ in events])

    def test_closed_session_and_missing_cli_are_no_ops(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            cfg, art = self._cfg(td, open_session=False)
            orig_avail = surface.available
            surface.available = lambda: True
            try:
                self.assertFalse(surface.agent_reply(cfg, None,
                                                     lambda m: None, art, "hi"))
                surface.available = lambda: False
                self.assertFalse(surface.agent_reply(cfg, None,
                                                     lambda m: None, art, "hi"))
            finally:
                surface.available = orig_avail

    def test_cli_failure_never_raises(self):
        import tempfile

        def boom(args, timeout=25):
            raise OSError("no such session")

        with tempfile.TemporaryDirectory() as td:
            cfg, art = self._cfg(td)
            orig_cli, orig_avail = surface._run_cli, surface.available
            surface._run_cli, surface.available = boom, lambda: True
            try:
                self.assertFalse(surface.agent_reply(cfg, None,
                                                     lambda m: None, art, "hi"))
            finally:
                surface._run_cli, surface.available = orig_cli, orig_avail


class TemplateTest(unittest.TestCase):
    """The onsubmit attribute is double-quoted HTML: any double quote inside
    it truncates the handler and the form falls back to a GET navigation —
    the real form did exactly that on a shared backend while curl tests passed."""

    def _artifacts(self, tmp):
        import types
        from runnerlib import surface
        cfg = types.SimpleNamespace(data_dir=tmp)
        ask = surface.author_question(cfg, {"ticket": "nex-1-abc", "story": "nex-1",
                                            "question": "q?", "recommendation": "r"})
        return (ask.read_text(),)

    def test_onsubmit_attributes_have_no_double_quotes(self):
        import re
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            for html in self._artifacts(Path(td)):
                for m in re.finditer(r'onsubmit="([^"]*)"', html):
                    handler = m.group(1)
                    self.assertIn("queuePrompt", handler,
                                  "handler truncated by an embedded double quote")
                    self.assertIn("event.preventDefault()", handler)


if __name__ == "__main__":
    unittest.main()


def test_open_session_prefers_the_quiet_http_path(tmp_path, monkeypatch):
    """The daemon must not pop a browser tab for every surface it opens: the
    running server gets a plain POST, and the CLI (which opens a tab) is only
    the cold-start fallback."""
    from runnerlib import surface as sf
    calls = {"cli": 0, "http": 0}
    monkeypatch.setattr(sf, "_create_session_quietly",
                        lambda p, delivery="push": (calls.__setitem__("http", calls["http"] + 1)
                                   or "/session/abc123"))
    monkeypatch.setattr(sf, "_run_cli",
                        lambda a, timeout=25: (calls.__setitem__("cli", calls["cli"] + 1)
                                               or 'url: "http://x/session/zzz"'))
    monkeypatch.setattr(sf.board_events, "emit", lambda *a, **k: None)

    class Cfg:
        data_dir = tmp_path
    art = tmp_path / "page.html"
    art.write_text("<!doctype html>")
    sf.open_session(Cfg(), art, "task", lambda *a: None)
    assert calls == {"http": 1, "cli": 0}
    sess = sf.sessions(Cfg())
    assert sess[str(art)]["key"] == "abc123"


# ------------------------------------------------------------ stranded guard

def _strand_consume(tmp_path, monkeypatch, meta, prompts, status="feedback"):
    """One consume pass on a registered session; returns (events, cfg)."""
    from runnerlib import surface as sf
    events = []
    monkeypatch.setattr(sf.board_events, "emit",
                        lambda kind, **kw: events.append((kind, kw)))
    monkeypatch.setattr(sf, "_run_cli",
                        lambda *a, **kw: poll_line(status, prompts))

    class Cfg:
        data_dir = tmp_path
    art = tmp_path / "hitl-d7-workspace.html"
    art.write_text("<!doctype html>")
    sf._save_sessions(Cfg(), {str(art): {"open": True, **meta}})
    sf._consume(Cfg(), None, lambda m: None, str(art), meta)
    return events, Cfg(), str(art)


def test_feedback_with_no_task_and_no_pr_is_dead_lettered_verbatim(tmp_path, monkeypatch):
    """The black-hole page (three discussion pages, 2026-09): an external
    session with no task and no PR had its feedback consumed into board events
    nobody reads. The whole batch must land verbatim in a dead-letter file and
    a board event must name that file."""
    prompts = [{"uid": "4", "prompt": "Option B, but keep the fold per project",
                "tag": "p", "text": "Which grouping?"},
               {"uid": "", "prompt": "and a second, longer answer " + "x" * 3000}]
    events, cfg, art = _strand_consume(
        tmp_path, monkeypatch, {"kind": "external", "project": "hitl",
                                "title": "d7 — workspace"}, prompts)
    from runnerlib import surface as sf
    stranded = [kw for k, kw in events if k == "surface_stranded"]
    assert len(stranded) == 1
    dead = Path(stranded[0]["dead_letter"])
    assert dead.parent == sf.stranded_dir(cfg) and dead.exists()
    rec = json.loads(dead.read_text())
    assert rec["prompts"] == prompts          # verbatim — the 3000-char tail too
    assert rec["artifact"] == art and "no task id" in rec["reason"]
    assert rec["raw"].startswith("{")
    # the existing board record still fires; the guard adds, never replaces
    assert "surface_feedback" in [k for k, _ in events]
    # and the fleet can see it
    row = sf.status_list(cfg)[0]
    assert row["stranded"] == [dead.name]


def test_routed_feedback_is_not_stranded():
    """A task page and a token-only batch both have an owner; a page that
    only names a PR does not any more — nothing mirrors to GitHub."""
    from runnerlib import surface as sf
    assert sf._strand_reason({"kind": "task", "task": "t-1"}, [{"text": "x"}]) == ""
    # decision/answer tokens carry their own routing, so no strand either
    assert sf._strand_reason({"kind": "ask"}, []) == ""
    assert sf._strand_reason({"kind": "external"}, [{"text": "  "}]) == ""
    assert sf._strand_reason({"kind": "notice", "pr": 3, "repo": "o/r"},
                             [{"text": "narrow this"}])


def test_task_pages_strand_only_without_a_task_id():
    from runnerlib import surface as sf
    assert sf._strand_reason({"kind": "task", "task": "t-1"}, [{"text": "x"}]) == ""
    assert "no task id" in sf._strand_reason({"kind": "task"}, [])
    # a notice has a story but nothing routes its notes — no task id, so
    # stranded too
    assert sf._strand_reason({"kind": "notice", "story": "s"}, [{"text": "x"}])


def test_strand_outlives_the_session_until_the_file_is_removed(tmp_path, monkeypatch):
    """'Send & End' is how a final batch gets stranded: the session closes in
    the same poll. The badge must survive that, and deleting the dead letter
    (the driver has routed it) is what clears it — no new state anywhere."""
    events, cfg, art = _strand_consume(
        tmp_path, monkeypatch, {"kind": "external", "project": "hitl"},
        [{"prompt": "last word"}], status="ended")
    from runnerlib import surface as sf
    assert sf.sessions(cfg)[art]["open"] is False
    rows = sf.status_list(cfg)
    assert len(rows) == 1 and rows[0]["stranded"]
    (sf.stranded_dir(cfg) / rows[0]["stranded"][0]).unlink()
    assert sf.status_list(cfg) == []


def test_dead_letter_write_failure_never_raises(tmp_path, monkeypatch):
    from runnerlib import surface as sf
    monkeypatch.setattr(sf, "stranded_dir", lambda cfg: (_ for _ in ()).throw(OSError("ro")))
    logs = []

    class Cfg:
        data_dir = tmp_path
    assert sf._dead_letter(Cfg(), logs.append, "/x/a.html", {}, "{}", {}, "r") is None
    assert "dead-letter write failed" in logs[0]


# ------------------------------------------------------- adoption of orphans

def _adopt_run(tmp_path, monkeypatch, meta, status, prompts, submit=None):
    """One tick-time adoption pass over a single registered session."""
    from runnerlib import surface as sf
    from runnerlib import tasks as tasks_mod
    events, submitted = [], []
    monkeypatch.setattr(sf.board_events, "emit",
                        lambda kind, **kw: events.append((kind, kw)))
    monkeypatch.setattr(sf, "agent_status", lambda key: status)
    monkeypatch.setattr(sf, "_run_cli", lambda *a, **kw: poll_line("feedback", prompts))
    monkeypatch.setattr(tasks_mod, "submit_task", submit or (
        lambda cfg, text, cwd=None, title=None:
        (submitted.append({"text": text, "cwd": cwd}) or "task-adopted-1")))

    class Reg:
        data = {"stories": {}}
        saved = False

        def save(self):
            Reg.saved = True

    class Cfg:
        data_dir = tmp_path
    art = tmp_path / "hitl-d1-topology.html"
    art.write_text("<!doctype html>")
    sf._save_sessions(Cfg(), {str(art): {"open": True, "key": "abc", **meta}})
    sf._adopt_unowned(Cfg(), Reg(), lambda m: None, sf.sessions(Cfg()))
    return events, submitted, Cfg(), str(art), Reg


def test_queued_feedback_with_no_listener_gets_a_dialogue_automatically(tmp_path, monkeypatch):
    """The driver's rule: the system recognises this itself. A page registered
    presence-only collects answers no loop is waiting for — 'queued, no agent
    listening'. The daemon must consume that batch once and dispatch a
    dialogue that owns the page from then on, with no human routing it."""
    events, submitted, cfg, art, Reg = _adopt_run(
        tmp_path, monkeypatch,
        {"kind": "external", "project": "hitl", "title": "d1 — topology"},
        {"status": "open", "presence": "waiting", "pending_prompts": 2},
        [{"uid": "1", "prompt": "Option B — own store", "tag": "choice",
          "text": "Where does state live?"},
         {"uid": "2", "prompt": "and ship the thin signals first"}])
    from runnerlib import surface as sf

    assert len(submitted) == 1
    ask = submitted[0]["text"]
    assert art in ask                       # the page it must rewrite in place
    assert "Option B — own store" in ask    # the driver's words travel with it
    assert "ship the thin signals first" in ask
    assert "Where does state live?" in ask  # ...under what they were attached to
    assert submitted[0]["cwd"] == str(tmp_path)

    row = sf.sessions(cfg)[art]
    assert row["kind"] == "task" and row["task"] == "task-adopted-1"
    assert Reg.saved                        # page ownership survives a restart
    assert [kw for k, kw in events if k == "surface_adopted"]


def test_adoption_leaves_owned_and_quiet_sessions_alone(tmp_path, monkeypatch):
    """Polling consumes, so adoption must fire ONLY on the stranded state: a
    page someone owns, or one with nothing queued, must never be touched."""
    for meta, status in (
            ({"kind": "task", "task": "t-1"},
             {"status": "open", "presence": "waiting", "pending_prompts": 3}),
            ({"kind": "external"},
             {"status": "open", "presence": "working", "pending_prompts": 1}),
            ({"kind": "external"},
             {"status": "open", "presence": "waiting", "pending_prompts": 0}),
            ({"kind": "external"}, {"status": "ended", "pending_prompts": 4}),
            ({"kind": "external"}, None)):          # server unreachable
        _, submitted, _, _, _ = _adopt_run(
            tmp_path, monkeypatch, meta, status, [{"prompt": "hi"}])
        assert submitted == [], (meta, status)


def test_a_consumed_batch_is_never_lost_when_dispatch_fails(tmp_path, monkeypatch):
    """Adoption consumes before it dispatches. If the dispatch then fails, the
    driver's words must land in the dead-letter file rather than evaporate."""
    def boom(*a, **kw):
        raise RuntimeError("board down")

    events, submitted, cfg, art, _ = _adopt_run(
        tmp_path, monkeypatch, {"kind": "external"},
        {"status": "open", "presence": "waiting", "pending_prompts": 1},
        [{"prompt": "my answer"}], submit=boom)
    strand = [kw for k, kw in events if k == "surface_stranded"]
    assert strand and "adoption dispatch failed" in strand[0]["reason"]
    assert "my answer" in Path(strand[0]["dead_letter"]).read_text()


def _attach_env(tmp_path, monkeypatch, meta, status=None, submit=None):
    """A registered page plus stubs for everything the attach path reaches."""
    from runnerlib import surface as sf
    from runnerlib import tasks as tasks_mod
    events, submitted = [], []
    monkeypatch.setattr(sf.board_events, "emit",
                        lambda kind, **kw: events.append((kind, kw)))
    monkeypatch.setattr(sf, "agent_status", lambda key, timeout=8: status)
    monkeypatch.setattr(tasks_mod, "submit_task", submit or (
        lambda cfg, text, cwd=None, title=None:
        (submitted.append({"text": text, "cwd": cwd, "title": title})
         or "task-attached-1")))

    class Reg:
        data = {"stories": {}}
        saved = False

        def save(self):
            Reg.saved = True

    class Cfg:
        data_dir = tmp_path
    art = tmp_path / "hitl-d4-quiet.html"
    art.write_text("<!doctype html>")
    sf._save_sessions(Cfg(), {str(art): {"open": True, "key": "q1", **meta}})
    return sf, Cfg(), Reg(), str(art), events, submitted


def test_attach_puts_an_owner_on_a_quiet_unowned_page(tmp_path, monkeypatch):
    """Driver ask 2026-09-22: adoption only fires when feedback is queued, so
    a page with no owner and nothing queued just sits. Attach is the driver
    saying 'start an agent here now' — and it must wire ownership exactly as
    adoption does: task submitted, its record pointed at the page, the
    session flipped to kind=task."""
    sf, cfg, reg, art, events, submitted = _attach_env(
        tmp_path, monkeypatch, {"kind": "external", "cwd": "/repo/x"},
        {"status": "open", "presence": "waiting", "pending_prompts": 0})
    assert sf.ownership(cfg, art)["state"] == "none"
    sf.request_attach(cfg, art, "summarise the open questions")
    assert sf.ownership(cfg, art)["state"] == "pending"
    with __import__("pytest").raises(ValueError, match="already queued"):
        sf.request_attach(cfg, art)                 # no double request

    sf._attach_requested(cfg, reg, lambda m: None, sf.sessions(cfg))
    assert len(submitted) == 1
    assert art in submitted[0]["text"]
    assert "summarise the open questions" in submitted[0]["text"]
    assert submitted[0]["cwd"] == "/repo/x"         # the page's checkout, not its folder
    row = sf.sessions(cfg)[art]
    assert row["kind"] == "task" and row["task"] == "task-attached-1"
    rec = reg.data["tasks"]["task-attached-1"]
    assert rec["page"] == art and type(reg).saved
    assert [kw for k, kw in events if k == "surface_attached"]
    assert not list(sf._attach_dir(cfg).glob("*.json"))   # request served once
    assert sf.ownership(cfg, art) == {"state": "task", "task": "task-attached-1"}


def test_attach_with_no_instruction_asks_the_agent_to_continue_the_page(tmp_path, monkeypatch):
    sf, cfg, reg, art, _, submitted = _attach_env(
        tmp_path, monkeypatch, {"kind": "external"})
    sf.request_attach(cfg, art, "   ")
    sf._attach_requested(cfg, reg, lambda m: None, sf.sessions(cfg))
    assert "Read this page and continue it" in submitted[0]["text"]
    assert submitted[0]["cwd"] == str(tmp_path)     # no cwd: the page's folder


def test_attach_refuses_a_page_that_already_has_an_owner(tmp_path, monkeypatch):
    """Never a second owner: a dialogue, a pipeline session, or a loop outside
    the runner that is working on the page right now each refuse by name."""
    import pytest
    for meta, status, why in (
            ({"kind": "task", "task": "t-9"}, None, "dialogue t-9"),
            ({"kind": "notice"}, None, "pipeline"),
            ({"kind": "external"}, {"status": "open", "presence": "working"},
             "outside the runner")):
        sf, cfg, _, art, _, _ = _attach_env(tmp_path, monkeypatch, meta, status)
        with pytest.raises(ValueError, match=why):
            sf.request_attach(cfg, art)


def test_attach_request_is_dropped_if_an_owner_appeared_meanwhile(tmp_path, monkeypatch):
    """Adoption runs first in the tick; a request filed before it must not
    spawn a second dialogue on the page adoption just took."""
    sf, cfg, reg, art, events, submitted = _attach_env(
        tmp_path, monkeypatch, {"kind": "external"})
    sf.request_attach(cfg, art)
    s = sf.sessions(cfg)
    s[art].update(kind="task", task="task-adopted-1")
    sf._save_sessions(cfg, s)
    sf._attach_requested(cfg, reg, lambda m: None, sf.sessions(cfg))
    assert submitted == []
    assert [kw for k, kw in events if k == "surface_attach_skipped"]
    assert not list(sf._attach_dir(cfg).glob("*.json"))


def test_attach_dispatch_failure_is_shown_not_retried(tmp_path, monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError("board down")
    sf, cfg, reg, art, _, _ = _attach_env(
        tmp_path, monkeypatch, {"kind": "external"}, submit=boom)
    sf.request_attach(cfg, art)
    sf._attach_requested(cfg, reg, lambda m: None, sf.sessions(cfg))
    own = sf.ownership(cfg, art)
    assert own["state"] == "none" and "board down" in own["error"]
    assert sf.sessions(cfg)[art]["kind"] == "external"   # nothing half-flipped


def test_reopening_a_page_keeps_where_it_belongs(tmp_path, monkeypatch):
    """A page's project, title and role outlive the turn that opens it. An
    adopted discussion used to fall out of its project group and render as a
    bare task id the moment its new dialogue wrote a round."""
    from runnerlib import surface as sf
    monkeypatch.setattr(sf, "_create_session_quietly", lambda p, delivery="push": "/session/k1")
    monkeypatch.setattr(sf.board_events, "emit", lambda *a, **kw: None)

    class Cfg:
        data_dir = tmp_path
    art = tmp_path / "hitl-d1-topology.html"
    art.write_text("<!doctype html>")
    sf._save_sessions(Cfg(), {str(art): {
        "kind": "external", "open": True, "project": "hitl",
        "title": "d1 — topology", "role": "discussion"}})

    sf.open_session(Cfg(), art, "task", lambda m: None, task="task-1")
    row = sf.sessions(Cfg())[str(art)]
    assert row["project"] == "hitl" and row["title"] == "d1 — topology"
    assert row["role"] == "discussion"
    assert row["kind"] == "task" and row["task"] == "task-1"

    # an explicit new title still wins — carrying is a fallback, not a lock
    sf.open_session(Cfg(), art, "task", lambda m: None, title="d1 (DECIDED)")
    assert sf.sessions(Cfg())[str(art)]["title"] == "d1 (DECIDED)"


# ------------------------------------------------------------ a failing tool

def _fake_cli(tmp_path, monkeypatch, body):
    from runnerlib import surface as sf
    tool = tmp_path / "review-surface"
    tool.write_text("#!/bin/sh\n" + body + "\n")
    tool.chmod(0o755)
    monkeypatch.setattr(sf, "CLI", str(tool))
    monkeypatch.setattr(sf.board_events, "emit", lambda *a, **k: None)

    class Cfg:
        data_dir = tmp_path
    return Cfg()


@pytest.mark.own_page_server_fakes
def test_a_tool_that_cannot_start_is_logged_not_read_as_an_empty_reply(tmp_path, monkeypatch):
    """The daemon's PATH without `node` on it: the tool's shim exits 127. That
    used to come back as the error text, which a poll read as "no feedback"."""
    from runnerlib import surface as sf
    cfg = _fake_cli(tmp_path, monkeypatch,
                    "echo \"/usr/bin/env: 'node': No such file or directory\" >&2; exit 127")
    art = tmp_path / "page.html"
    art.write_text("<!doctype html>")
    sf._save_sessions(cfg, {str(art): {"open": True}})
    logs = []

    sf._consume(cfg, None, logs.append, str(art), {"open": True})
    sf.end_session(cfg, str(art), logs.append)

    assert any("consume poll failed for page.html" in m and "exited 127" in m
               and "'node': No such file or directory" in m for m in logs), logs
    assert any(m.startswith("surface: end failed for page.html") for m in logs), logs


@pytest.mark.own_page_server_fakes
def test_a_session_that_is_over_is_an_answer_even_on_a_non_zero_exit(tmp_path, monkeypatch):
    """`poll` on an ended session exits 1 and says so. That reply closes the
    session record; raising on it would leave the record open forever."""
    from runnerlib import surface as sf
    cfg = _fake_cli(tmp_path, monkeypatch,
                    "echo 'error: No active Review Surface session for this file'; exit 1")
    art = tmp_path / "page.html"
    art.write_text("<!doctype html>")
    sf._save_sessions(cfg, {str(art): {"open": True}})

    assert "No active Review Surface session" in sf._run_cli(["poll", str(art)])
    sf._consume(cfg, None, lambda m: None, str(art), {"open": True})
    assert sf.sessions(cfg)[str(art)]["open"] is False


def test_pages_the_daemon_collects_open_as_push(tmp_path, monkeypatch):
    """A page the daemon collects from the outbox is opened as push delivery,
    so the page server stops telling the driver "your agent is not
    listening" while the loop is running. An external page belongs to
    whoever registered it, who may hold a real poll, so its mode is left to
    the session it already has."""
    from runnerlib import surface as sf
    seen = {}
    monkeypatch.setattr(sf, "_create_session_quietly",
                        lambda p, delivery="push": seen.__setitem__(Path(p).name, delivery)
                        or "/session/" + Path(p).stem)
    monkeypatch.setattr(sf.board_events, "emit", lambda *a, **kw: None)

    class Cfg:
        data_dir = tmp_path
    for name, kind in (("task.html", "task"), ("ext.html", "external")):
        (tmp_path / name).write_text("<!doctype html>")
        sf.open_session(Cfg(), tmp_path / name, kind, lambda m: None)
    assert seen == {"task.html": "push", "ext.html": None}


def test_a_cold_start_still_opens_a_collected_page_as_push(tmp_path, monkeypatch):
    """The CLI that starts the page server has no delivery option, so once it
    has, the daemon re-opens the page over HTTP to make it push."""
    from runnerlib import surface as sf
    server = {"up": False}
    opens = []

    def quiet(p, delivery="push"):
        if not server["up"]:
            raise ConnectionRefusedError
        opens.append(delivery)
        return "/session/k1"

    def cli(args, timeout=25):
        server["up"] = True
        return 'url: "http://127.0.0.1:4387/session/k1"'
    monkeypatch.setattr(sf, "_create_session_quietly", quiet)
    monkeypatch.setattr(sf, "_run_cli", cli)
    monkeypatch.setattr(sf.board_events, "emit", lambda *a, **kw: None)

    class Cfg:
        data_dir = tmp_path
    for name, kind in (("task.html", "task"), ("ext.html", "external")):
        server["up"] = False
        (tmp_path / name).write_text("<!doctype html>")
        sf.open_session(Cfg(), tmp_path / name, kind, lambda m: None)
    assert opens == ["push"]
    assert sf.sessions(Cfg())[str(tmp_path / "task.html")]["path"] == "/session/k1"


@pytest.mark.own_page_server_fakes
def test_the_quiet_open_asks_the_server_for_the_delivery_mode(monkeypatch):
    from runnerlib import surface as sf
    import urllib.request
    sent = {}

    class Resp:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self):
            return b'{"url": "http://127.0.0.1:4387/session/abc"}'

    def fake_urlopen(req, timeout=10):
        sent.update(json.loads(req.data))
        return Resp()
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert sf._create_session_quietly(Path("/tmp/x.html")) == "/session/abc"
    assert sent == {"file": "/tmp/x.html", "delivery": "push"}
    sent.clear()
    sf._create_session_quietly(Path("/tmp/x.html"), None)
    assert sent == {"file": "/tmp/x.html"}


def test_a_new_page_for_a_task_tells_the_page_server_which_page_it_replaces(tmp_path, monkeypatch):
    """A handoff writes a second page for the same task. The page server is
    told it supersedes the task's newest earlier page, so that page can point
    to the new one; reopening an existing page, or a page with no task,
    claims nothing."""
    from runnerlib import surface as sf
    sent = []
    monkeypatch.setattr(sf, "_create_session_quietly",
                        lambda p, delivery="push", **kw: (sent.append((p.name, kw))
                                                          or f"/session/{p.stem}"))
    monkeypatch.setattr(sf.board_events, "emit", lambda *a, **k: None)

    class Cfg:
        data_dir = tmp_path
    pages = {n: tmp_path / f"{n}.html" for n in ("r1", "impl", "other")}
    for p in pages.values():
        p.write_text("<!doctype html>")
    sf.open_session(Cfg(), pages["r1"], "task", lambda m: None, task="t1")
    sf.open_session(Cfg(), pages["impl"], "task", lambda m: None, task="t1", node="implement")
    sf.open_session(Cfg(), pages["r1"], "task", lambda m: None, task="t1")       # a reopen
    sf.open_session(Cfg(), pages["other"], "task", lambda m: None)                # no task
    assert sent == [("r1.html", {}), ("impl.html", {"supersedes": "r1"}),
                    ("r1.html", {}), ("other.html", {})]
