"""Workflow #3's entry point: put a task on the board and let the engine run it.

`config/actions-dialogue.json` is the workflow; this module is the one write
that starts one. It is deliberately tiny and UI-shaped — `pipeline.py task`
calls it today, and a surface-native inbox page calls the same function
tomorrow, because "the ask enters as a board event" is the whole contract.

The event it writes:

    namespace  cadre
    topic      tasks
    key        task:<id>
    kind       command
    payload    {target: "task", task, story, title, task_text, cwd, iteration}

A fourth, `task:route`, is the node event: it names the node that reacts
next, and the driver's verdict form and an agent's own handoff write it the
same way. See "the node event" below.

`task` and `story` are the SAME id under two names — see the config's comment:
the spawn seam routes on `story` and the node's command substitutes it, while
this workflow's own vocabulary is `task`. The other two commands on this topic
(`task:feedback`, `task:verdict`) are written by whatever bridges the review
surface back to the board; their shapes are documented in the config.

The dialogue nodes are seeded here, each from its own `prompts/<node>.md`
alone — no shared briefing is prepended.
"""

import json
import os
import re
import time
import uuid
from html import escape
from pathlib import Path
from urllib.parse import quote

from . import cadres, engine_seam, kanban, library, projects, rust_board, seed_nodes, skillstore, wake
from .blackboard import Board
from .nodes import Nodes, version_id
from .registry import slugify

NAMESPACE = "cadre"
TOPIC = "tasks"

TARGET_REQUEST = "task"
TARGET_FEEDBACK = "task:feedback"
TARGET_VERDICT = "task:verdict"
TARGET_HANDOFF = "task:handoff"
# A task that starts on a node other than `task` — a study session started
# from inside another dialogue starts on `tutor`. `node` in the payload names
# it, and the one action for this target starts whichever node it names.
TARGET_START = "task:start"
# What the handoff event was called before it was named for what it does. Still
# accepted on read — the action triggers on both, and pages written before the
# rename carry `route:<node>` in their forms. Never written.
TARGET_ROUTE_LEGACY = "task:route"
TARGET_HANDOFFS = (TARGET_HANDOFF, TARGET_ROUTE_LEGACY)

NODE = "task"
IMPLEMENT = "implement"
TUTOR = "tutor"

# What a node lists in its `reads` to say it reacts to the handoff event — and
# so to be offered on every page's verdict form and in every node's prompt.
# Seeding rewrites a seeded node's reads every pass, so changing this migrates
# `task` and `implement` on the next daemon pass; the legacy string stays
# recognised for any node registered by hand before the rename.
HANDOFF = "command:task:handoff"
HANDOFF_LEGACY = "command:task:route"

# The dialogue's own nodes. `about` is what the driver and the other nodes
# read when choosing who takes the work next.
NODES = {
    NODE: {"reads": ["command:task", "command:task:feedback", HANDOFF],
           "about": "the general agent: does what it is asked or handed "
                    "(research, a design, a review, a change) and brings you "
                    "a page to rule on"},
    IMPLEMENT: {"reads": [HANDOFF, "command:task:feedback"],
                "about": "carries out what the page decided: makes the change, "
                         "commits only what the page proposed, and brings you "
                         "a page reporting what it did"},
    # Not on the verdict form: a study session is a dialogue of its own,
    # started beside the one that needed it (`pipeline.py study`), so the
    # original thread keeps going instead of being handed away.
    TUTOR: {"reads": ["command:task:start", "command:task:feedback"],
            "about": "Learn's tutor: teaches the driver any topic in short rounds: "
                     "what is due for review, one idea, a few questions, graded next round"},
}
PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

DEFAULT_MODEL = "opus"
DEFAULT_EFFORT = "high"


def key_for(task_id: str) -> str:
    return f"task:{task_id}"


def new_id(title: str, now: float | None = None) -> str:
    """`task-<slug>-<HHMMSS>-<suffix>`. Readable in a log line and unique even
    when several tasks with the same opening words are submitted in the same
    second — five batch dispatches collided on slug+second once, and the board
    key is what the whole dialogue hangs off, so the id carries real entropy."""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now or time.time()))
    suffix = uuid.uuid4().hex[:6]
    slug = slugify(title)[:24].strip("-")
    base = f"task-{slug}-{stamp}" if slug else f"task-{stamp}"
    return f"{base}-{suffix}"


# --------------------------------------------------------------------------- node


def prompt_text(prompts_dir=None, node: str = NODE) -> str:
    return (Path(prompts_dir or PROMPTS_DIR) / f"{node}.md").read_text()


def seed(data_dir, cfg=None, prompts_dir=None) -> dict:
    """Install the dialogue's nodes: `task` and `implement`. Same
    timid-promotion contract as the other two seeds: register what is missing,
    re-pin the operator dials (and what the node listens for, and its `about`)
    on what exists, record changed prompt text as a version WITHOUT promoting
    it."""
    nodes = Nodes(data_dir)
    out = {}
    for node, spec in NODES.items():
        text = prompt_text(prompts_dir, node)
        model = cfg.model_for(node) if cfg else DEFAULT_MODEL
        effort = cfg.effort_for(node) if cfg else DEFAULT_EFFORT
        command = seed_nodes.command_for(
            effort, cfg.claude["bin"] if cfg else seed_nodes.DEFAULT_BIN)
        meta = {"reads": list(spec["reads"]), "emits": ["signal", "report"],
                "about": spec["about"]}
        if node not in nodes.index["nodes"]:
            nodes.register(node, text, model, command, produced_by="seed", **meta)
            out[node] = "registered"
            continue
        rec = nodes.index["nodes"][node]
        rec.update(model=model, command=command, about=meta["about"],
                   reads=list(meta["reads"]), emits=list(meta["emits"]))
        nodes._save()
        nodes._write_export(node)
        if any(v["id"] == version_id(text) for v in rec["versions"]):
            out[node] = "unchanged"
            continue
        nodes.new_version(node, text, produced_by="seed")
        out[node] = "version-recorded"
    return out


# --------------------------------------------------------------------------- submit


def submit_task(cfg, text: str, cwd=None, title=None, project=None, run=None,
                node: str = NODE, parent=None, cadre=None, card=None,
                task_id: str = "", also_in=()) -> str:
    """Write the task-request event and return the new task id.

    Seeding the node is part of submitting: the action this event triggers
    spawns `task`, and an ask that lands on a board whose registry has no such
    node fails inside the engine minutes later instead of here, in front of
    whoever asked.

    `project` (id or name) launches from a project: its directory is the
    default cwd and its default launch choice the default `run`. Without one,
    a cwd inside a registered project's directory still files under it.
    `run` is what to launch, `kind:name` from the library index; it becomes
    a prefix on the session's first prompt (`library.invocation`), so it is
    checked against what is installed HERE, not discovered missing by the
    session.

    `node` starts the task on another seeded node (`tutor`) instead of `task`.

    `parent` files the task under another task's item on the home page — the
    New work dialog's "part of" field. Given, it wins over CADRE_TASK.

    `cadre` (id or name) is the cadre that owns the run (runnerlib/cadres.py):
    New work passes the rail entry the driver is in. Without one the task
    joins its parent's cadre, else the group rule's. An unknown cadre is
    refused here, before anything is written.

    `card` is the kanban card (runnerlib/kanban.py) the run is done for: it
    is attached to the card, so the card shows it until the card is done,
    and a card not yet being worked on moves to the working column.
    An unknown card is refused before anything is written.

    `task_id` reuses an id chosen beforehand: submitting the same id twice
    starts one session, because the start action fires once per key. A
    caller that must survive a crash between choosing and recording uses it
    (runnerlib/learn.py). `also_in` names cadres that list the run beside its
    owner (cadres.show_also), costs and skills staying the owner's.
    """
    if node != NODE and node not in NODES:
        raise ValueError(f"no dialogue node {node!r} — one of {', '.join(NODES)}")
    text = (text or "").strip()
    if not text:
        raise ValueError("a task needs text — what should the session do?")
    title = (title or text.splitlines()[0]).strip()[:80]
    card = (card or "").strip()
    held = next((c for c in kanban.load(cfg.data_dir)["cards"] if c["id"] == card), None) if card else None
    if card and held is None:
        raise ValueError(f"no card {card!r} on the kanban board — `pipeline.py kanban list`")
    if held:
        text += card_context(cfg, held)
    projs = projects.load(cfg.data_dir)
    proj = None
    if project:
        proj = projects.resolve(projs, project)
        if proj is None:
            raise ValueError(f"no project {project!r} — `pipeline.py project list`")
        if proj.get("archived"):
            raise ValueError(f"project {proj['name']!r} is archived")
        run = run or proj.get("launch") or None
        cwd = cwd or projects.workdir(projs, proj["id"])
    cwd = str(Path(cwd or Path.cwd()).expanduser().resolve())
    proj = proj or projects.for_dir(projs, cwd)
    if proj is None:
        # Running work in a directory IS the act of starting a project there.
        # Without this, a dispatch into an unregistered checkout drew a
        # section that existed only while something was open in it and
        # vanished when the last page was ruled on — the driver's report was
        # that his projects "collapsed off the page". Registering here means
        # every project on the fleet is durable, whether it was created
        # deliberately or by being worked in. A deliberate one is still
        # better: it can carry directories, a group and a context store.
        try:
            proj = projects.create(cfg.data_dir, Path(cwd).name, dirs=[cwd])
            projs = projects.load(cfg.data_dir)
        except Exception:
            proj = None  # never block a task on bookkeeping
    picked = {}
    if run:
        entry = library.resolve(library.scan(dirs=[cwd], skills_source=skillstore.paths(cfg)), run)
        picked = {"run": f"{entry['kind']}:{entry['name']}", "invoke": entry["invoke"]}
    task_id = task_id or new_id(title)
    # Launched from inside a session: that session's task is the parent, which
    # is how the fleet draws an orchestrator's tree (session_tree.py). A
    # parent the caller names (the driver, picking an item) wins.
    parent = (parent or "").strip() or os.environ.get("CADRE_TASK")
    owner = cadres.at_launch(cfg.data_dir, projs, cadre=cadre, parent=parent,
                             project=proj["id"] if proj else None)

    Path(cfg.data_dir).mkdir(parents=True, exist_ok=True)
    cadres.assign(cfg.data_dir, task_id, owner)
    for other in also_in or ():
        if other and other != owner:
            cadres.show_also(cfg.data_dir, task_id, other)
    seed(cfg.data_dir, cfg)
    payload = {"target": TARGET_REQUEST if node == NODE else TARGET_START,
               **({} if node == NODE else {"node": node}),
               "task": task_id, "story": task_id,
               "title": title, "task_text": text, "cwd": cwd,
               "iteration": "1", "cadre": owner,
               **({"project": proj["id"]} if proj else {}),
               **({"parent": parent} if parent else {}),
               **picked}
    if rust_board.enabled(cfg):
        # The native ask: the command is the target, the rest is data; the
        # node a task:start names is `agent`, as the native action reads it.
        data = {k: v for k, v in payload.items() if k not in ("target", "cwd", "node")}
        if node != NODE:
            data["agent"] = node
        rust_board.task_command(task_id, payload["target"], cwd, data)
    else:
        board = Board(engine_seam.board_path(cfg))
        try:
            board.write(NAMESPACE, TOPIC, key_for(task_id), "command", payload)
        finally:
            board.close()
    if card:
        try:
            kanban.apply(cfg.data_dir, "attach", card=card, item=task_id)
            # Starting work on a card is starting the card: one still waiting
            # (Backlog, Ready) moves to the column work happens in, the one
            # before the last. A card already there, or done, stays put.
            board_now = kanban.load(cfg.data_dir)
            cols = board_now["columns"]
            at = next(c["column"] for c in board_now["cards"] if c["id"] == card)
            if len(cols) >= 2 and cols.index(at) < len(cols) - 2:
                kanban.apply(cfg.data_dir, "move", card=card, column=cols[-2])
        except (ValueError, StopIteration):
            pass  # the card went between the check and now; the run still runs
    wake.notify(cfg, "task")
    return task_id


def card_context(cfg, card: dict) -> str:
    """What a run started on a card is told about the card: its title and
    note, and the pages of the work already done for it, to read first. A new
    run starts its own tree (no parent), so this is how it links back to the
    work before it without growing that work's tree."""
    lines = [f"\n\n---\nThis run is for the kanban card “{card['title']}”."]
    if card.get("note"):
        lines.append(f"The card's note: {card['note'].strip()}")
    pages = [p for p in (Path(cfg.data_dir) / "surfaces" / f"task-{r}.html"
                         for r in [*card.get("runs", []), card.get("item", "")] if r and not r.startswith("page:"))
             if p.is_file()]
    if pages:
        lines.append("Work already done for this card — read these pages first for context:")
        lines += [f"- {p}" for p in dict.fromkeys(pages)]
    return "\n".join(lines)


def submit_study(cfg, topic: str, from_task=None, cwd=None, page=None,
                 project=None, passage: str = "", asker: str = "", task_id: str = "") -> str:
    """Start a study session on `topic` — a task on the `tutor` node.

    The session belongs to the cadre that owns the tutor node (a cadre
    record's `owns`: Learn ships owning it, config/cadres.json), and is also
    shown in the cadre that asked (`asker`, else the `from_task`'s owner).
    With no live cadre owning the node it falls back to the usual rule (its
    parent's cadre, else the group rule).

    `from_task` is the dialogue that needed it: the driver could not rule on
    its page without the topic, so the study starts now, beside it, in its
    directory (`cwd`), and is told where that page is (`page`) to link back.
    The CLI looks those up in the registry; the page server reads them off
    the status snapshot, because it never loads the registry itself."""
    topic = (topic or "").strip()
    if not topic:
        raise ValueError("name a topic — what do you need to understand?")
    origin = ""
    if from_task:
        origin = (f"\n\nStarted from task `{from_task}`"
                  + (f", whose page is {page}" if page else "")
                  + ": the driver needs to understand this topic to rule on "
                    "that page. Teach toward that decision, and link back to it.")
    if passage.strip():
        # The driver selected this on the page and wrote `study:` against it —
        # the exact thing they mean, which the topic alone only gestures at.
        origin += ("\n\nThe driver selected this passage on that page:\n\n> "
                   + passage.strip()[:1000].replace("\n", "\n> "))
    owner = cadres.owner_of_node(projects.load(cfg.data_dir), TUTOR)
    asker = asker or (cadres.load(cfg.data_dir).get(from_task) if from_task else "") or ""
    return submit_task(cfg, f"Study session: {topic}{origin}", cwd=cwd,
                       title=f"Study: {topic}"[:80], project=project, node=TUTOR,
                       cadre=owner, task_id=task_id, also_in=[asker] if owner else ())


# --------------------------------------------------------------------------- records
#
# Where a dialogue's operational state lives: `registry.json`, beside the
# stories, under its own `tasks` section.
#
# It is not a story. A story record means a repo, a feature branch, PR caches
# and a phase, and `_poll_story` would take a task for one and start asking
# GitHub about a repo that is the empty string. But the registry IS where run
# records already persist — `active_runs`, `pid`, `session_id`, `run_dir` —
# and a dialogue needs exactly those fields for exactly the same reason (the
# daemon can die between spawn and reap). So it gets the same file and the
# same shape, one level over.
#
# The session id is the part that matters: workflow #3's whole claim is that
# the driver's next annotation continues the SAME conversation, and a session
# id that is not written down before the process starts is a conversation that
# cannot be re-entered after a restart.


def records(reg) -> dict:
    return reg.data.setdefault("tasks", {})


def record(reg, task_id: str) -> dict:
    return records(reg).setdefault(
        task_id, {"task": task_id, "session_id": None, "iteration": 1,
                  "cwd": "", "active_runs": {}, "since": time.time()})


def active_count(reg) -> int:
    return sum(len(r.get("active_runs") or {}) for r in records(reg).values())


def session_for(reg, task_id: str, resume: bool) -> tuple[str, bool]:
    """(session id, resume?) for the turn about to spawn.

    The first turn MINTS an id and records it; every turn after it that asks to
    resume gets that same id back with resume=True, which `runs.session_args`
    turns into `--resume <id>` instead of `--session-id <id>`.

    A resume asked for on a task with nothing recorded (a board replayed into a
    fresh data dir) mints a fresh one rather than failing: a cold new session is
    a worse answer than a continued one, and no answer at all is worse still.
    """
    rec = record(reg, task_id)
    if resume and rec.get("session_id"):
        return rec["session_id"], True
    rec["session_id"] = str(uuid.uuid4())
    return rec["session_id"], False


# --------------------------------------------------------------------------- the driver's turn


def format_feedback(notes: list[dict]) -> str:
    """The driver's words as the node will read them in `$feedback`.

    Each note is quoted under the text it was attached to, because an
    annotation without its anchor is a floating sentence the session has to
    guess the target of (the same finding that put anchors on surface feedback
    in the first place). A note that knows its section says so first, so the
    session can find it in the whole page ($surface_prev).
    """
    out = []
    for note in notes:
        anchor = (note.get("anchor") or "").strip()
        text = (note.get("text") or "").strip()
        if not text:
            continue
        section = (note.get("section") or "").strip()
        where = f"On the page, under the heading \u201c{section}\u201d:\n\n" if section else ""
        quoted = "> " + anchor.replace("\n", "\n> ") + "\n\n" if anchor else ""
        out.append(where + quoted + text)
    return "\n\n---\n\n".join(out)


# --------------------------------------------------------------------------- carried from threads
#
# A side thread (runnerlib/study_thread.py) cannot change its page: only the
# dialogue can. When the driver settles something there, the thread's agent
# carries it here — `pipeline.py study-thread promote` — and it rides the next
# round the driver sends from the page (or the closing turn, or the handoff),
# beside their own annotations. A file per task, not the registry: the promote
# runs in its own process while the daemon owns the registry in memory.

def _carried_path(cfg, task_id: str) -> Path:
    return Path(cfg.data_dir) / "carried" / f"{slugify(task_id)}.jsonl"


def carry_note(cfg, task_id: str, text: str, anchor: str = "", source: str = "") -> dict:
    """Queue one note from a side thread for the dialogue's next round."""
    note = {"text": text.strip(), "anchor": anchor.strip(), "source": source.strip(),
            "at": time.time()}
    if not note["text"]:
        raise ValueError("an empty note carries nothing")
    path = _carried_path(cfg, task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(note) + "\n")
    return note


def carried(cfg, task_id: str) -> list[dict]:
    """The notes waiting for the next round, oldest first."""
    try:
        lines = _carried_path(cfg, task_id).read_text().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def take_carried(cfg, task_id: str) -> list[dict]:
    """Hand over the waiting notes as feedback notes, and clear them. Each says
    which thread it came from, so the session can tell them from what the
    driver wrote on the page itself."""
    notes = carried(cfg, task_id)
    _carried_path(cfg, task_id).unlink(missing_ok=True)
    return [{"text": (f"From the side thread “{n['source']}”, settled there and sent "
                      f"to this page by the driver: " if n.get("source") else
                      "From a side thread, sent to this page by the driver: ") + n["text"],
             "anchor": n.get("anchor") or ""} for n in notes if n.get("text")]


def mark_closing(reg, task_id: str) -> None:
    """Remember that the turn about to run is the last one.

    Kept on the record rather than only in the event, because the thing that
    has to act on it is the REAP — it writes the verdict and ends the session
    when this turn comes back — and the reap sees the record, not the command
    that started it."""
    record(reg, task_id)["closing"] = True
    if hasattr(reg, "save"):
        reg.save()


_VERDICT_FORM = re.compile(
    r"<form[^>]*data-review-surface-question=[\"']verdict[\"'].*?</form>", re.S | re.I)
# Inside the page's column when it has one, else at the top of the body.
_OPENINGS = (re.compile(r"<main\b[^>]*>", re.I), re.compile(r"<body\b[^>]*>", re.I))


def archive_round(page, round_no: int) -> Path | None:
    """Keep the round the driver just read: `<page>-r<N>.html` beside it.

    A dialogue page is one file rewritten in place every round, so a link to
    an earlier round used to land on whatever the page says now. The copy is
    marked as a previous version and links to the latest; its verdict form is
    dropped, because nothing polls a copy and an answer there would go nowhere.
    """
    page = Path(page)
    if not page.is_file():
        return None
    html = _VERDICT_FORM.sub("", page.read_text(encoding="utf-8", errors="replace"))
    banner = (f'<p class="prior-round"><strong>Previous version: round {round_no} '
              f'of this dialogue.</strong> It was replaced when the dialogue moved '
              f'on, and nothing on it can be answered. '
              f'<a href="/open?file={quote(str(page))}">Open the latest round</a></p>')
    m = next((m for m in (rx.search(html) for rx in _OPENINGS) if m), None)
    html = (html[:m.end()] + banner + html[m.end():]) if m else banner + html
    kept = page.with_name(f"{page.stem}-r{round_no}.html")
    kept.write_text(html, encoding="utf-8")
    return kept


def write_feedback(cfg, reg, task_id: str, cwd: str, notes: list[dict],
                   closing: bool = False, page=None) -> dict | None:
    """The driver annotated the page: write the `task:feedback` command.

    This is the board-side half of "a surface annotation is the next turn". The
    payload shape is the config's, not this function's — `target` tells it from
    the other two commands on the topic, `resume` is what the spawn seam reads
    to continue the session rather than start one, and the bumped `iteration`
    is what the node renders as "round N". Notes side threads carried to
    this dialogue ride along after the driver's own.
    """
    text = format_feedback(list(notes) + take_carried(cfg, task_id))
    if not text:
        return None
    rec = record(reg, task_id)
    read = int(rec.get("iteration") or 1)
    kept = archive_round(page, read) if page else None
    rec["iteration"] = read + 1
    if hasattr(reg, "save"):
        # The bumped round has to survive a restart between this write and the
        # spawn it triggers, or the next turn renders as the round before it.
        reg.save()
    if rust_board.enabled(cfg):
        # A page response: the driver's words are the answer, continue is the
        # verdict, and the node that built the page is `agent`, which the
        # native action resumes.
        out = rust_board.page_answer(
            str(page or rec.get("page") or default_page(cfg, task_id)), rust_board.CONTINUE, text,
            {"round": str(read), "agent": rec.get("node") or NODE, "task": task_id,
             "cwd": cwd or rec.get("cwd") or "", "iteration": str(rec["iteration"]),
             "surface_prev": str(kept) if kept else "", "closing": "1" if closing else ""},
            cfg=cfg)
        wake.notify(cfg, "command")
        # Callers read the Python board's shape (ev["payload"]).
        return rust_board.as_python(out)
    # The feedback goes BACK through the node that built the page, whichever
    # one that is: `node` names it, and the one feedback action starts it.
    return _command(cfg, task_id,
                    {"target": TARGET_FEEDBACK, "task": task_id, "story": task_id,
                     "node": rec.get("node") or NODE,
                     "cwd": cwd or rec.get("cwd") or "",
                     "iteration": str(rec["iteration"]),
                     "feedback": text, "resume": "session",
                     # The round the driver read, kept aside: the next turn
                     # reads it as $surface_prev before rewriting the page.
                     **({"surface_prev": str(kept)} if kept else {}),
                     # The closing turn: the driver approved AND said something.
                     # The node is told so, because "act on this and record the
                     # decision" is a different instruction from "here is the
                     # next round of questions". Every other round says so too,
                     # empty, so the prompt never shows a bare `$closing`.
                     "closing": "1" if closing else ""})


def write_verdict(cfg, task_id: str, verdict: str, page=None, node=None) -> dict:
    """The driver ruled on the page: write the `task:verdict` command.

    Only `approve` ends the dialogue (config: `task-approved-done`). A
    `continue` verdict is not written here at all — continuing IS a feedback
    turn, so the bridge writes it as one.

    On the Rust board it is a page answer with verdict approve; `page` and
    `node` name the page ruled on and who built it (default: the task's own
    page and `task`).
    """
    if rust_board.enabled(cfg):
        out = rust_board.page_answer(
            str(page or default_page(cfg, task_id)), verdict, verdict,
            {"agent": node or NODE, "task": task_id}, cfg=cfg)
        wake.notify(cfg, "command")
        # Callers read the Python board's shape (ev["payload"]).
        return rust_board.as_python(out)
    out = _command(cfg, task_id,
                   {"target": TARGET_VERDICT, "task": task_id, "story": task_id,
                    "verdict": verdict})
    return out


# --------------------------------------------------------------------------- the node event
#
# A handoff is one event: `task:handoff` naming the node that reacts next. One
# action (config/actions-handoff.json) starts whichever node it names, so a new
# specialist needs no new action and no restart — registering it with
# HANDOFF in its `reads` is what puts it on every page's form and in every
# node's prompt. What connects to what is which nodes listen, not a list here.
#
# Three writers, one event: the driver's verdict form (surface bridge), an
# agent handing off mid-dialogue (`pipeline.py handoff`), and the same command
# typed by a person. All three go through `write_handoff`, which refuses a node
# that is not registered to hear the event — loudly, before anything is
# written. `by` records which of them wrote it; no action reads it.


class UnknownNode(ValueError):
    """A handoff to a node that is not registered to take one."""


def handoff_nodes(nodes: Nodes, exclude: str | None = None) -> list[dict]:
    """The nodes a page may hand to, live from the registry: every node that
    listens for the node event, minus the one that built the page (Continue
    already sends it back there)."""
    listed = {n["name"]: n for n in nodes.listening(HANDOFF)}
    for n in nodes.listening(HANDOFF_LEGACY):
        listed.setdefault(n["name"], n)
    return [n for n in listed.values() if n["name"] != exclude]


def describe_nodes(listed: list[dict]) -> str:
    """The nodes as a prompt reads them in `$nodes`: who exists, what for."""
    if not listed:
        return ("None. No other registered node takes a handoff, so the form "
                "offers no hand-off lines and there is nobody to hand to.")
    return "\n".join(f"- **{n['name']}** — {n['about'] or '(no description registered)'}"
                     for n in listed)


#: Who approval hands to when the driver does not say otherwise. Approving a
#: page IS handing it on — the driver said "this is settled", and settled work
#: has a next step. Offering "approve" and "hand this to implement" as rival
#: radio buttons made them look like different decisions and let an approved
#: page stop dead. So the second choice is no longer a rival: it is a target,
#: preselected, that the driver can change or clear.
DEFAULT_TAKER = "implement"


def default_taker(listed: list[dict]) -> str:
    """The node the approve line points at before the driver touches it."""
    names = [n["name"] for n in listed]
    if DEFAULT_TAKER in names:
        return DEFAULT_TAKER
    return names[0] if len(names) == 1 else ""


def node_options(listed: list[dict]) -> str:
    """The hand-to selector that rides with Approve (`$handoff_options`).
    Rendered here rather than by the page author, so the choice reads the same
    on every page. Double quotes are stripped: the page contract forbids them
    inside attribute values."""
    if not listed:
        return ""
    chosen = default_taker(listed)
    opts = []
    for n in listed:
        about = escape((n["about"] or "").replace('"', ""), quote=False)
        name = escape(n["name"], quote=False)
        sel = " selected" if n["name"] == chosen else ""
        label = f"{name} — {about}" if about else name
        opts.append(f'<option value="{name}"{sel}>{label}</option>')
    opts.append('<option value=""%s>nobody — just close it here</option>'
                % ("" if chosen else " selected"))
    return ('<label class="handto">…and hand it to '
            '<select name="next">' + "".join(opts) + "</select></label>\n")


def check_handoff(cfg, node: str) -> None:
    """Raise UnknownNode unless `node` is registered AND listens for the node
    event. Read from the registry on disk at call time — no cache to go stale."""
    nodes = Nodes(cfg.data_dir)
    takers = [n["name"] for n in handoff_nodes(nodes)]
    if node in takers:
        return
    if node in nodes.names():
        raise UnknownNode(
            f"node {node!r} is registered but does not take a handoff (its reads "
            f"lack {HANDOFF!r}); nodes that do: {', '.join(takers) or 'none'}")
    raise UnknownNode(f"no node {node!r} is registered; nodes that take a "
                      f"handoff: {', '.join(takers) or 'none'}")


def write_handoff(cfg, reg, task_id: str, node: str, page: str, notes: list[dict],
                  by: str = "driver") -> dict:
    """Write the handoff event: `node` reacts next. The annotations ride along as
    `feedback` and the page the handoff was made from as `surface_prev`, so
    the node starts from what was seen. `from` is the node that built that
    page. Refuses an unregistered node before writing anything."""
    check_handoff(cfg, node)
    rec = record(reg, task_id)
    if rust_board.enabled(cfg):
        feedback = format_feedback(list(notes) + take_carried(cfg, task_id))
        common = {"task": task_id, "cwd": rec.get("cwd") or "", "by": by,
                  "iteration": "1", "surface_prev": page}
        if by == "agent":
            # An agent handing on itself: a command, as the native
            # agent-handed-to-an-agent action reads it.
            out = rust_board.task_command(
                task_id, rust_board.HANDOFF, rec.get("cwd") or "",
                {**common, "agent": node, "page": page, "from": rec.get("node") or NODE,
                 "feedback": feedback})
        else:
            # The driver's approve-and-hand-to on a page: a page answer.
            out = rust_board.page_answer(
                page, rust_board.HANDOFF, feedback,
                {**common, "next": node, "agent": rec.get("node") or NODE}, cfg=cfg)
        wake.notify(cfg, "command")
        # Callers read the Python board's shape (ev["payload"]).
        return rust_board.as_python(out)
    return _command(cfg, task_id,
                    {"target": TARGET_HANDOFF, "node": node,
                     "from": rec.get("node") or NODE, "by": by,
                     "task": task_id, "story": task_id, "cwd": rec.get("cwd") or "",
                     "iteration": "1",
                     "feedback": format_feedback(list(notes) + take_carried(cfg, task_id)),
                     "surface_prev": page})


def default_page(cfg, task_id: str) -> Path:
    """Where a task's page is when no handoff moved it."""
    return Path(cfg.data_dir) / "surfaces" / f"task-{task_id}.html"


def agent_handoffs(cfg, task_id: str) -> int:
    """How many times agents have handed this task on: the per-task budget
    `pipeline.py handoff` keeps for headless chains."""
    if rust_board.enabled(cfg):
        return rust_board.agent_handoffs(task_id)
    board = Board(engine_seam.board_path(cfg))
    try:
        return sum(1 for e in board.peek(namespace=NAMESPACE, topic=TOPIC,
                                         key=key_for(task_id), kind="command", limit=10000)
                   if (e["payload"].get("target"), e["payload"].get("by")) ==
                   (TARGET_HANDOFF, "agent"))
    finally:
        board.close()


def _command(cfg, task_id: str, payload: dict) -> dict:
    board = Board(engine_seam.board_path(cfg))
    try:
        written = board.write(NAMESPACE, TOPIC, key_for(task_id), "command", payload)
    finally:
        board.close()
    wake.notify(cfg, "command")
    return written
