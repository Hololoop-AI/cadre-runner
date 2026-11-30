"""The runner on the Rust board: one setting, and every board read and write
the runner makes when it is on.

    [runner]
    board = "rust"        # default "python": runnerlib/blackboard.py, board.db

With `board = "rust"` the runner never opens board.db. Its events go to the
Rust board (`blackboard serve`, found by runnerlib/rboard.py) in the board's
own shape, the Rust engine fires the actions installed on that board
(config/rust-board/*.json), and the runner takes the agent runs those actions
queue (engine_seam.tick_pass -> `take_runs`). The Python engine does not run.

What the runner writes, native (blackboard/tests/fixtures/actions/*.json):

    the ask           cadre/tasks/task:<id>  command "task" | "task:start", cwd,
                      data: task, story, title, task_text, iteration, cadre,
                      project, parent, run, invoke, agent (task:start)
    an agent's handoff cadre/tasks/task:<id> command "handoff", cwd,
                      data: agent (the node), task, page, from, by, feedback,
                      surface_prev, iteration
    a page response   hitl/annotations/<page id>  answer (the driver's words),
                      in HITL's outbox shape: data page, file, round, owner, agent,
                      submission, verdict (continue | approve | handoff), plus
                      next (handoff), task, cwd, iteration, surface_prev, closing
    a run's life      signal started | finished | failed on the run's route
                      (the trigger's), causal_parent = the trigger, data: run,
                      agent, task
    preflight         cadre/runner/preflight heartbeat

What it reads back is converted to the Python board's shape (`as_python`) by
the importer's inverse rules (blackboard src/import.rs), so the fleet's
readers keep one shape: command -> {target, cwd}, signal -> {status, note},
notified -> notify {message}, every data field beside them.
"""

import json
import os
import socket
import uuid
from pathlib import Path

from . import rboard

#: The runner's action files in the board's own shape, installed on the Rust
#: board with `blackboard actions install <these> --start head` (copied from
#: blackboard tests/fixtures/actions/, where they are checked).
ACTION_FILES = tuple(sorted((Path(__file__).resolve().parent.parent / "config"
                             / "rust-board").glob("actions-*.json")))

NAMESPACE = "cadre"
TASKS_TOPIC = "tasks"
PAGES_NAMESPACE = "hitl"
PAGES_TOPIC = "annotations"
SOURCE = "cadre-runner"
NOTIFIED = "notified"

#: Who takes runs off the board: one consumer name per data dir, so two
#: runners on one board (never the plan, but a mistake) are told apart.
CONSUMER = "cadre-runner"
RUN_LEASE_MS = 120_000

# Verdicts a page answer carries (data.verdict), as the native actions read them.
CONTINUE, APPROVE, HANDOFF = "continue", "approve", "handoff"


def enabled(cfg) -> bool:
    """The one setting: `[runner] board = "rust"`."""
    return str((getattr(cfg, "runner", None) or {}).get("board") or "python").lower() == "rust"


def client() -> rboard.Client:
    return rboard.Client()


def who() -> dict:
    """The writer, from the session environment the daemon injects, as the
    importer names a carried Python writer: cadre-runner[/<stage>]."""
    stage = os.environ.get("CADRE_STAGE")
    return rboard.who(f"{SOURCE}/{stage}" if stage else SOURCE,
                      os.environ.get("CADRE_MACHINE") or socket.gethostname(),
                      os.environ.get("CADRE_SESSION_ID") or "")


def _text(data: dict) -> dict:
    """data as the board keeps it: no empty values, everything else as given."""
    return {k: v for k, v in data.items() if v not in (None, "")}


# --------------------------------------------------------------------------- writes


def task_command(task_id: str, command: str, cwd: str, data: dict, *, c=None) -> dict:
    fields = {"command": command, **({"cwd": cwd} if cwd else {})}
    return (c or client()).emit(NAMESPACE, TASKS_TOPIC, f"task:{task_id}", "command",
                                fields, who=who(), data=_text(data))


def page_answer(page: str, verdict: str, answer: str, data: dict, *, c=None,
                cfg=None, log=None) -> dict:
    """A page response, as HITL's outbox writes one: keyed by the page's id
    (the one hitl's silent copy uses, runnerlib/hitl_copy.page_id), with the
    file itself in data.file. `answer` is the driver's words; the board
    refuses an empty one, so a verdict with no notes says so.

    With `cfg` and hitl carrying answers (`[hitl] enabled` too), it goes
    through hitl instead (hitl_copy.send_answer), which writes it here."""
    from . import hitl_copy
    through_hitl = cfg is not None and hitl_copy.carries_answers(cfg)
    submission = hitl_copy.submission_id() if through_hitl else uuid.uuid4().hex
    pid = hitl_copy.page_id(page)
    words = answer.strip() or f"({verdict}, with no notes)"
    body = _text({"page": pid, "file": str(page), "owner": "cadre",
                  "submission": submission, "verdict": verdict, **data})
    if through_hitl:
        return hitl_copy.send_answer(cfg, page, words, body, log or _log, c=c)
    return (c or client()).emit(PAGES_NAMESPACE, PAGES_TOPIC, pid, "answer",
                                {"answer": words}, who=who(), data=body,
                                idempotency_key=f"page:{submission}")


def _log(msg: str) -> None:
    import time
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def run_signal(run: dict, state: str, detail: str = "", data=None, *, c=None) -> dict:
    """One event of an agent run's life, on the run's route and thread, with
    the trigger as its causal parent. Idempotent per run and state, so a
    retried write is the same event."""
    ev = {"namespace": run["namespace"], "topic": run["topic"], "key": run["key"],
          "who": who(), "kind": "signal", "state": state,
          "causal_parent": int(run["trigger_seq"]),
          "idempotency_key": f"run:{run['id']}:{state}",
          "data": _text({"run": int(run["id"]), "agent": run.get("agent"), **(data or {})})}
    if detail:
        ev["detail"] = detail[:1000]
    if run.get("correlation_id"):
        ev["correlation_id"] = run["correlation_id"]
    return (c or client())._call("POST", "/v1/events", ev)


def heartbeat(namespace: str, topic: str, key: str, *, c=None) -> dict:
    return (c or client()).emit(namespace, topic, key, "heartbeat", {}, who=who())


# --------------------------------------------------------------------------- reads


def missing_actions(*, c=None) -> list[str]:
    """Actions in ACTION_FILES that the board does not have saved."""
    want = [a["name"] for f in ACTION_FILES for a in json.loads(f.read_text())["actions"]]
    have = {a["name"] for a in (c or client()).actions()}
    return [n for n in want if n not in have]


def task_events(task_id: str, kind: str = "", *, c=None) -> list[dict]:
    return (c or client()).read(namespace=NAMESPACE, topic=TASKS_TOPIC,
                                key=f"task:{task_id}", kind=kind)


def agent_handoffs(task_id: str, *, c=None) -> int:
    """How many times agents handed this task on (the per-task budget)."""
    return sum(1 for e in task_events(task_id, "command", c=c)
               if e.get("command") == HANDOFF and (e.get("data") or {}).get("by") == "agent")


#: The Python board's verdict command (runnerlib/tasks.TARGET_VERDICT), as
#: the importer carries it: command "task:verdict" on the task's own key,
#: data.verdict beside it. Only approvals made before a board switched.
CARRIED_VERDICT = "task:verdict"


def approved(task_ids, *, c=None) -> set:
    """Which of these tasks the driver approved: an approve answer on a page,
    or, for a board carried over from board.db, the approve verdict command
    the Python board recorded on the task itself."""
    want = set(task_ids)
    if not want:
        return set()
    cl = c or client()
    out = set()
    for e in cl.read(namespace=PAGES_NAMESPACE, topic=PAGES_TOPIC, kind="answer"):
        d = e.get("data") or {}
        if d.get("verdict") == APPROVE and d.get("task") in want:
            out.add(d["task"])
    for t in want - out:
        if any(e.get("command") == CARRIED_VERDICT
               and (e.get("data") or {}).get("verdict") == APPROVE
               for e in task_events(t, "command", c=cl)):
            out.add(t)
    return out


def event_at(seq: int, namespace: str, topic: str, key: str, *, c=None) -> dict | None:
    """The event at `seq` on this route, or None."""
    for e in (c or client()).read(after=max(0, int(seq) - 1), namespace=namespace,
                                  topic=topic, key=key):
        if e["seq"] == int(seq):
            return e
        if e["seq"] > int(seq):
            break
    return None


def event_id(e: dict) -> str:
    """The id the Python board would have: a carried event's old id, else
    `rust:<seq>`."""
    k = e.get("idempotency_key") or ""
    return k[3:] if k.startswith("py:") else f"rust:{e['seq']}"


def as_python(e: dict) -> dict:
    """A native event in the Python board's shape (blackboard src/import.rs,
    the inverse rules), so display code reads one shape."""
    data = dict(e.get("data") or {})
    kind = e["kind"]
    if kind == "command":
        payload = {"target": e.get("command"), **({"cwd": e["cwd"]} if e.get("cwd") else {})}
    elif kind == "signal" and e.get("state") == NOTIFIED:
        kind, payload = "notify", {"message": e.get("detail") or ""}
    elif kind == "signal":
        payload = {"status": e.get("state"), **({"note": e["detail"]} if e.get("detail") else {})}
    elif kind == "report":
        payload = {"pointer": e.get("location")}
    else:
        payload = {f: e[f] for f in ("question", "expects", "answer", "ask_seq", "message",
                                     "title", "detail") if f in e}
    w = e.get("who") or {}
    prov = {"machine": w.get("machine") or ""}
    if w.get("session_id"):
        prov["session_id"] = w["session_id"]
    src = str(w.get("source") or "")
    if src.startswith(SOURCE + "/"):
        prov["stage"] = src[len(SOURCE) + 1:]
    elif src and src != SOURCE:
        prov["agent"] = src
    return {"seq": e["seq"], "id": event_id(e), "ts": e["ts"] / 1000.0,
            "namespace": e["namespace"], "topic": e["topic"], "key": e["key"],
            "kind": kind, "provenance": prov, "payload": {**data, **payload},
            "correlation_id": e.get("correlation_id"),
            "visible_after": (e["visible_after"] / 1000.0) if e.get("visible_after") else None}


def recent(limit: int = 100, *, c=None) -> list[dict]:
    """The newest `limit` events, newest first, in the Python shape: the
    fleet's Blackboard screen. No board is no events, never an error."""
    try:
        evs = (c or client()).newest(max(1, min(int(limit), 500)))
    except rboard.BoardError:
        return []
    return [as_python(e) for e in evs]


def task_requests(*, c=None) -> tuple[list[dict], dict]:
    """(every ask on cadre/tasks in the Python shape, oldest first;
    {event id: why} for asks whose action failed). Best-effort like the
    fleet's other board reads: no board is no requests."""
    try:
        cl = c or client()
        evs = cl.read(namespace=NAMESPACE, topic=TASKS_TOPIC, kind="command")
        fired = cl.firings(limit=1000)
    except rboard.BoardError:
        return [], {}
    by_seq = {e["seq"]: e for e in evs}
    failed = {event_id(by_seq[f["trigger_seq"]]): f.get("detail") or ""
              for f in fired if f.get("outcome") == "failed" and f.get("trigger_seq") in by_seq}
    return [as_python(e) for e in evs], failed
