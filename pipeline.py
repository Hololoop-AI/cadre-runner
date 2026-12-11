#!/usr/bin/env python3
"""Cadre local runner: dialogue tasks (ask, read the answer on a page).
`pipeline.py <command> --help` for any command's options.
"""

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from string import Template

sys.path.insert(0, str(Path(__file__).resolve().parent))

from runnerlib import claude_run, config as config_mod
from runnerlib import cadres as cadres_mod
from runnerlib import codestamp
from runnerlib import records as records_mod
from runnerlib import conversations
from runnerlib import hitl_copy
from runnerlib import engine_seam
from runnerlib import library as library_mod
from runnerlib import skillstore as skillstore_mod
from runnerlib import node_cli
from runnerlib import cards as cards_mod
from runnerlib import chat as chat_mod
from runnerlib import kanban as kanban_mod
from runnerlib import projects as projects_mod
from runnerlib import surface as surface_mod
from runnerlib import messages
from runnerlib import runs as runs_mod
from runnerlib import status as status_mod
from runnerlib import tasks as tasks_mod
from runnerlib import threads as threads_mod
from runnerlib import wake as wake_mod
from runnerlib.nodes import NodeError, Nodes
from runnerlib.registry import Registry

def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# --------------------------------------------------------------------------- daemon


# How long startup waits for the page server before giving up on it. `up`
# starts the server and the daemon together, so the first look can land before
# the server is listening.
SURFACE_WAIT_SECONDS = 30


def _preflight_or_exit(cfg):
    """Refuse to run without review-surface.

    Without the tool or its server the daemon still starts agents, but no page
    they write ever opens and no annotation comes back — a loop that looks
    alive and never closes. Every other failed check is printed and tolerated."""
    from runnerlib import preflight
    checks = preflight.run(cfg.data_dir, cfg, seed=False)
    server = next(i for i, c in enumerate(checks) if c.name == "review-surface server")
    deadline = time.time() + SURFACE_WAIT_SECONDS
    while not checks[server].ok and time.time() < deadline:
        time.sleep(1)
        checks[server] = preflight.check_surface_server()
    if all(c.ok for c in checks):
        return
    table = preflight.render(checks)
    fatal = [c.name for c in checks if not c.ok
             and c.name in ("review-surface on PATH", "review-surface server")]
    if fatal:
        sys.exit(f"{table}\n\nrefusing to start: {', '.join(fatal)} failed")
    log("preflight:\n" + table)


# --------------------------------------------------------------------------- up

# What `up` tolerates failing: the page server, which `up` starts.
UP_TOLERATED = ("review-surface server",)


def _up_children(cfg, args, start_server: bool) -> list[tuple[str, list[str]]]:
    """(name, argv) for each piece `up` runs, in start order. Every piece uses
    this interpreter and this config, so none of them can disagree about
    either."""
    here = Path(__file__).resolve().parent
    conf = ["--config", args.config] if args.config else []
    out = []
    if start_server:
        from urllib.parse import urlparse
        port = urlparse(surface_mod.upstream()).port or 4387
        out.append(("surface", [shutil.which(surface_mod.CLI) or surface_mod.CLI,
                                "server", "--port", str(port)]))
    out.append(("backend", [sys.executable, str(here / "pipeline.py"), *conf, "serve"]))
    return out


def _supervise(children, env=None, grace=10) -> int:
    """Run the children, each output line prefixed with its name, until Ctrl-C
    or until any one exits; then stop the rest. Returns the exit status: 0 for
    Ctrl-C, 1 when a child ended on its own (nothing here is meant to end)."""
    import threading
    width = max(len(name) for name, _ in children)
    procs = []
    # A closed terminal is a Ctrl-C: stop the children in order rather than
    # die and leave them running.
    signal.signal(signal.SIGHUP, signal.default_int_handler)

    def pump(name, stream):
        for line in stream:
            print(f"{name:<{width}} | {line.rstrip()}", flush=True)

    try:
        for name, argv in children:
            # A session of its own: Ctrl-C reaches `up` alone, and `up` decides
            # the order things stop in.
            p = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True,
                                 stdin=subprocess.DEVNULL, start_new_session=True)
            threading.Thread(target=pump, args=(name, p.stdout), daemon=True).start()
            procs.append((name, p))
        status = 0
        while True:
            ended = [(n, p) for n, p in procs if p.poll() is not None]
            if ended:
                n, p = ended[0]
                log(f"up: {n} exited ({p.returncode}) — stopping the rest")
                status = 1
                break
            time.sleep(0.5)
    except KeyboardInterrupt:
        log("up: stopping")
        status = 0
    for n, p in procs:
        if p.poll() is None:
            p.terminate()
    deadline = time.time() + grace
    for n, p in procs:
        try:
            p.wait(timeout=max(0.1, deadline - time.time()))
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
    return status


def _allowed_hosts_env(cfg, server_running: bool) -> dict:
    """REVIEW_SURFACE_ALLOWED_HOSTS for a page server `up` starts, when the
    fleet page is reachable from the tailnet: without it the server answers
    every proxied page another machine opens with "forbidden host". An operator's
    own value wins. A server that is already running keeps the list it
    started with, so that case is said out loud instead of half-working."""
    from runnerlib import backends as backends_mod
    if os.environ.get("REVIEW_SURFACE_ALLOWED_HOSTS"):
        return {}
    names = " ".join(backends_mod.reachable_names(getattr(cfg, "runner", None) or {}))
    if not names:
        return {}
    if server_running:
        log("up: WARNING other machines will get 'forbidden host' unless the running page "
            f"server was started with REVIEW_SURFACE_ALLOWED_HOSTS=\"{names}\"")
    else:
        log(f"up: page server will accept these host names: {names}")
    return {"REVIEW_SURFACE_ALLOWED_HOSTS": names}


def cmd_up(cfg, args):
    """Everything Cadre needs, in the foreground of one terminal: the page
    server, the fleet page and the daemon. Ctrl-C stops all three.

    Starting them from the shell preflight just checked is the point: a
    service manager gives each piece its own environment, and a PATH that
    differs from the one that was checked is how the surface bridge went
    quiet before."""
    from runnerlib import preflight
    server_running = preflight.check_surface_server().ok
    checks = preflight.run(cfg.data_dir, cfg)
    blocking = [c.name for c in checks if not c.ok and c.name not in UP_TOLERATED]
    if not all(c.ok for c in checks):
        print(preflight.render(checks), flush=True)
    if blocking:
        sys.exit(f"\nrefusing to start: {', '.join(blocking)} failed")
    if server_running:
        log(f"up: a page server is already answering at {surface_mod.upstream()} — using it")
    env = {**os.environ, "REVIEW_SURFACE_NO_OPEN": "1",
           # the dialogue daemon, as the service unit runs it
           "CADRE_ENGINE": os.environ.get("CADRE_ENGINE") or "only",
           # the Thread button on the annotation popup; an operator's own value wins
           "REVIEW_SURFACE_ANNOTATION_ACTIONS": (os.environ.get("REVIEW_SURFACE_ANNOTATION_ACTIONS")
                                                 or surface_mod.ANNOTATION_ACTIONS),
           # the ⋮ menu items Cadre hides and disables; an operator's own value wins
           "REVIEW_SURFACE_MENU_HIDE": os.environ.get("REVIEW_SURFACE_MENU_HIDE") or surface_mod.MENU_HIDE,
           "REVIEW_SURFACE_MENU_DISABLE": (os.environ.get("REVIEW_SURFACE_MENU_DISABLE")
                                           or surface_mod.MENU_DISABLE),
           **({"CADRE_CONFIG": args.config} if args.config else {}),
           **_allowed_hosts_env(cfg, server_running)}
    sys.exit(_supervise(_up_children(cfg, args, start_server=not server_running), env))


def _run_pids(reg) -> list[int]:
    """The wrapper pid of every dialogue turn in flight."""
    runs = [r for rec in tasks_mod.records(reg).values()
            for r in (rec.get("active_runs") or {}).values()]
    return [r["pid"] for r in runs if r.get("pid")]


def _wait_for_work(listener, until: float, stopping) -> bool:
    """The gap between passes. True as soon as work is pushed
    (runnerlib/wake.py: the API or CLI rang, a run exited, a stop signal
    landed); False when `until` arrives with nothing pushed. Without a
    listener (the socket could not be bound) it is the plain timed sleep."""
    if listener is None:
        while not stopping and time.time() < until:
            time.sleep(min(1.0, max(0.0, until - time.time())))
        return False
    while not stopping and time.time() < until:
        if listener.wait(until - time.time()):
            return True
    return False


def cmd_serve(cfg, args):
    """The backend as one process: the API's request threads (statusd.py)
    beside the engine loop on the main thread. A request that hands over
    work rings the loop through the same socket an outside process would,
    so the loop needs no second way in; it just no longer waits on a
    separate service to exist.

    The loop keeps the main thread because Python delivers signals only
    there: a stop still finishes the pass in hand. The API threads are
    daemon threads and end with it."""
    if args.config:
        # statusd reads its config once, at import
        os.environ["CADRE_CONFIG"] = str(Path(args.config).resolve())
    import statusd
    statusd.start_servers()
    try:
        cmd_run(cfg, args)
    except SystemExit as e:
        if e.code in (None, 0):
            raise
        # The API has always come up whatever state the engine is in, so the
        # fleet can still be read (and show what is wrong) from another
        # machine. An engine that refuses to start leaves it serving.
        log(f"engine not running ({e.code}) — the API stays up; fix and restart")
        threading.Event().wait()


def cmd_run(cfg, args, single_pass=False):
    _preflight_or_exit(cfg)
    log(f"runner up — pass every {cfg.runner['poll_interval']}s at the latest"
        f" · max {cfg.runner['max_concurrent_runs']} concurrent runs")
    status_mod.install_page(cfg)
    status_mod.CODE = codestamp.Stamp()
    _log_stale_nodes(cfg)
    # SIGCHLD stays at default ON PURPOSE. Ignoring it auto-reaps children,
    # which makes CPython's waitpid hit ECHILD and report returncode 0 for
    # EVERY subprocess — measured 20/20 failing commands reading as success.
    # That was the root cause of "git worktree add succeeded but the tree is
    # empty" (NEX-160): the add failed and nothing could see it. Wrapper
    # zombies are reaped explicitly in runs.finished() instead.
    #
    # A stop (systemctl stop/restart, `up` shutting down, a closed terminal)
    # finishes the pass in hand: killed mid-pass, a turn's reap or a registry
    # save is lost. The handler only raises a flag; the loop reads it at the
    # top of the next pass; the wait between passes ends on the signal itself.
    stopping = []

    def _stop(signum, _frame):
        stopping.append(signum)

    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, _stop)
    listener = None
    if not single_pass:
        try:
            listener = wake_mod.Listener(cfg)
        except OSError as e:
            log(f"wake socket unavailable ({e}) — timed passes only")
    # Work is pushed (runnerlib/wake.py); the timer is only the fallback that
    # still enforces turn deadlines when nothing rings.
    next_due = 0.0
    while True:
        if stopping:
            log(f"stopped ({signal.Signals(stopping[0]).name}) — the last pass finished")
            listener and listener.close()
            return
        # reload each pass so tasks registered by another process mid-run are
        # picked up (and never clobbered by this process's saves)
        reg = Registry(cfg.data_dir / "registry.json")
        next_due = time.time() + cfg.runner["poll_interval"]
        # The reap comes before the surface tick, so a turn that finished this
        # pass has its page open in the same pass the driver could reply on.
        try:
            _reap_tasks(cfg, reg)
            reg.save()
        except Exception as e:
            log(f"ERROR reaping task turns: {e}")
        surface_mod.tick(cfg, reg, log)
        # Learn on this machine: study asks taken, answers sent and delivered
        # over the Rust board (runnerlib/learn.py). No board, nothing happens.
        try:
            from runnerlib import learn
            learn.tick(cfg, log)
        except Exception as e:
            log(f"ERROR learn tick: {e}")
        # Answers hitl missed while it was down: the board has them (the
        # runner wrote them itself); hitl gets them with their own ids.
        try:
            hitl_copy.resend_pending(cfg, log)
        except Exception as e:
            log(f"ERROR hitl resend: {e}")
        # ---- ENGINE SEAM (CADRE_ENGINE=1 | only) ----------------------------
        # engine.tick, and spawns executed through THIS module's _run_task.
        # Unset the flag: none of it runs, and nothing starts a turn.
        if engine_seam.enabled():
            try:
                engine_seam.tick_pass(cfg, reg, log, _run_task)
            except Exception as e:      # the engine must not take the daemon down
                log(f"ERROR engine tick: {e}")
            reg.save()
        # ---- end engine seam -------------------------------------------------
        status_mod.write_status(cfg)
        if single_pass:
            return
        try:
            if listener:
                # Rings from during the pass stay queued on purpose: the pass
                # may have read the board before that work landed.
                listener.watch(_run_pids(reg))
            _wait_for_work(listener, next_due, stopping)
        except KeyboardInterrupt:
            log("stopped")
            listener and listener.close()
            return


def _log_unfilled(cfg, node, template, variables, active):
    """Say so when a prompt reaches its session with a `$name` nobody filled.

    `safe_substitute` leaves an unknown placeholder in place without a word,
    which is how an unpromoted prompt version lost its handoff lines after the
    rename: the session read a literal `$route_options` and the driver's form
    had nothing in it."""
    missing = claude_run.unfilled(template, variables)
    if not missing:
        return
    try:
        latest = Nodes(cfg.data_dir).latest(node)
    except NodeError:
        latest = ""
    for name in missing:
        log(f"prompt for {node} left ${name} unfilled — active version "
            f"{(active or '?')[:12]}, latest {(latest or '?')[:12]}")


def _log_stale_nodes(cfg):
    """At startup: every node running an older prompt than the one recorded,
    with the command that puts the new one in front of traffic."""
    for n in Nodes(cfg.data_dir).stale():
        log(f"node {n['name']}: active version {n['active'][:12]} is not the latest "
            f"recorded {n['latest'][:12]} — run `pipeline.py promote {n['name']}`")


def task_page(cfg, task_id, page=None) -> Path:
    """Where a dialogue turn writes the driver's page: one page per task,
    rewritten in place every round. An adopted dialogue takes over the page it
    adopted: that page is the driver's bookmark, and authoring a second one
    for the same conversation would put two rows on the fleet for one thread."""
    return Path(page) if page else surface_mod._dir(cfg) / f"task-{task_id}.html"


def _page_meta(cfg, rec, task_id, stage, page) -> dict:
    """What a task page's session records when it opens: the task, its
    directory, the node when it is not the default, and its project."""
    return {"task": task_id, "cwd": rec.get("cwd", ""),
            **({"node": stage} if stage != tasks_mod.NODE else {}),
            **(_inherited(cfg, rec, page) or _project_of(cfg, rec, page))}


def _open_page_now(cfg, rec, task_id, stage, page: Path | None) -> None:
    """Open the turn's page before the turn runs, with a placeholder when it
    has none yet (a first round, or the first turn of a node it was handed
    to), so the driver can talk with the agent while it works."""
    if not page or not surface_mod.available():
        return
    surface_mod.open_early(
        cfg, page, log, f"Working on it: {rec.get('title') or task_id}",
        f"Round {rec.get('iteration') or 1} is under way, and this page is "
        "replaced when it finishes. You can talk with the agent now: type in "
        "This page in the footer, and it reads your message at its next step "
        "and answers there.",
        **_page_meta(cfg, rec, task_id, stage, page))


def _run_task(cfg, reg, task_id, action, skip_cap=False):
    """Spawn one turn of a dialogue (workflow #3), in the driver's own tree.
    The one spawn door: engine_seam hands every spawn spec here.

      cwd        the ask's directory IS the working directory. No checkout, no
                 branch, no worktree — so also nothing to tear down, and no
                 branch guard, because two turns of one dialogue are serialised
                 by the board (one command, one turn) rather than by a ref.
      session    `action["session_id"]` was minted or recovered by the spawn
                 seam. resume=True turns it into `--resume`, which is how the
                 driver's annotation reaches the session that wrote the page.
      record     the run lands in the task's record in the registry's `tasks`
                 section.
    """
    stage = action["stage"]
    rec = tasks_mod.record(reg, task_id)
    rec["cwd"] = action["cwd"]
    active = rec.setdefault("active_runs", {})
    if active:
        # One turn at a time: a dialogue where the driver's last two messages
        # are being answered concurrently is two dialogues.
        log(f"{task_id}: a turn is already running — skipped")
        return
    cwd = Path(action["cwd"])
    if not cwd.is_dir():
        raise RuntimeError(f"{task_id}: working directory {cwd} does not exist")
    if not skip_cap and tasks_mod.active_count(reg) >= cfg.runner["max_concurrent_runs"]:
        raise runs_mod.RunsBusy(f"{cfg.runner['max_concurrent_runs']} concurrent runs")

    rid = f"{time.strftime('%Y%m%d-%H%M%S')}-{stage}"
    v = {"task": task_id, "story": task_id, "cwd": str(cwd),
         "iteration": "1", "max_rounds": cfg.limits["max_rounds_per_stage"],
         "task_text": "", "feedback": "", "surface_prev": "", "closing": "",
         "routes": tasks_mod.describe_nodes([]), "handoff_options": "",
         "nodes": tasks_mod.describe_nodes([]), "handoff": "", "pipeline": "",
         "project": projects_mod.NO_PROJECT}
    v |= action.get("extra_vars", {})
    rec["iteration"] = int(str(v["iteration"]) or 1)
    prompt = Template(action["prompt_template"]).safe_substitute(v)
    _log_unfilled(cfg, stage, action["prompt_template"], v,
                  action.get("node_version", ""))
    if action.get("invoke"):
        # A skill, workflow or agent the ask picked: a slash or @agent-
        # prefix at the very front of the prompt is how `claude -p` launches
        # it (runnerlib/library.py) — there is no flag for it.
        prompt = f"{action['invoke']} {prompt}"
    run_dir = cfg.data_dir / "runs" / task_id / rid
    session_id = action["session_id"]
    model = action.get("model") or cfg.model_for(stage)
    effort = action.get("effort") or cfg.effort_for(stage)
    page = task_page(cfg, task_id, rec.get("page"))
    # what the page looked like before the turn: the reap compares, so a turn
    # that ends without rewriting it is caught (`_page_rewritten`)
    page_mtime = _mtime(page)
    if not rec.get("title") and (v.get("title") or v.get("task_text")):
        # what the placeholder calls the page until the session names it
        rec["title"] = str(v.get("title") or v["task_text"]).strip().splitlines()[0][:100]
    try:
        _open_page_now(cfg, rec, task_id, stage, page)
    except Exception as e:      # a page that cannot open early still opens at the reap
        log(f"{task_id}: could not open the page before the turn: {e}")
    if rec.get("plugin_dir") and action.get("argv") and "{dirs}" not in action["argv"]:
        log(f"{task_id}: node {stage}'s command has no {{dirs}}, so this turn gets no "
            f"skills plugin — add {{dirs}} to it (pipeline.py node show {stage})")
    pid = runs_mod.spawn(cfg.claude["bin"], prompt, cwd, model, effort,
                         cfg.claude["permission_mode"], cfg.claude["timeout_seconds"],
                         run_dir, session_id=session_id,
                         resume=bool(action.get("resume")),
                         argv=action.get("argv"),
                         # the page shows the session's thinking while it works;
                         # a first round's page is not open yet and answers 404
                         thinking_url=(chat_mod.api(surface_mod.page_key(page), "agent-thinking")
                                       if page else None),
                         # only when a project gives some: absent, the
                         # spawn is exactly what it was before projects
                         **({"add_dirs": action["add_dirs"]} if action.get("add_dirs") else {}),
                         plugin_dirs=[rec["plugin_dir"]] if rec.get("plugin_dir") else None,
                         extra_env={"CADRE_STORY": task_id, "CADRE_TASK": task_id,
                                    "CADRE_STAGE": stage, "CADRE_SESSION_ID": session_id,
                                    "CADRE_RUN_ID": rid,
                                    # the task's page, whichever node a handoff
                                    # handed it to
                                    "CADRE_SURFACE_OUT": str(task_page(cfg, task_id,
                                                                       rec.get("page")))})
    active[rid] = {
        "stage": stage, "task": task_id, "slice": None, "pr": None, "pid": pid,
        "repo": "", "branch": "", "model": model, "effort": effort,
        "worktree": str(cwd), "run_dir": str(run_dir), "started": time.time(),
        "deadline": runs_mod.deadline(cfg.claude["timeout_seconds"]),
        "session_id": session_id, "resumed": bool(action.get("resume")),
        "iteration": rec["iteration"], "action": action,
        "page_mtime": page_mtime,
    }
    reg.save()
    log(f"{task_id}: spawned turn {rec['iteration']} in {cwd} — pid {pid} "
        f"({'resumed' if action.get('resume') else 'new'} session {session_id[:8]})")


def _reap_tasks(cfg, reg):
    """Collect finished dialogue turns.

    A stage reap tears down a worktree and applies registry effects; there is
    neither here. What a turn ending MEANS in this workflow is that the page is
    ready, so the reap's one real job is opening the surface session — without
    it the driver is never shown the answer and the feedback bridge has nothing
    to poll. A chat turn's ending means its answer goes into the chat.
    """
    for task_id, rec in list(tasks_mod.records(reg).items()):
        for rid, run in list((rec.get("active_runs") or {}).items()):
            if note := runs_mod.enforce_deadline(run):
                log(f"{task_id}: turn {run.get('iteration')} {note}")
            if not runs_mod.finished(run):
                continue
            ok, result, usage, record = runs_mod.outcome(run)
            log_path = cfg.data_dir / "logs" / task_id / f"{rid}.json"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(json.dumps(record, indent=2))
            status_mod.append_history(cfg, {
                "ended": time.time(), "story": task_id, "stage": run["stage"],
                "slice": None, "pr": None, "ok": ok,
                "seconds": round(time.time() - run["started"], 1),
                "model": run.get("model"),
                "cost_usd": (usage or {}).get("total_cost_usd"),
            })
            del rec["active_runs"][rid]
            page = task_page(cfg, task_id, rec.get("page"))
            if run.get("kind") != chat_mod.STAGE and ok and not _page_rewritten(run, page):
                if not run["action"].get("page_nudge"):
                    _nudge_for_page(cfg, reg, task_id, run, page)
                    continue
                log(f"{task_id}: turn {run.get('iteration')} was asked again and "
                    f"still did not rewrite {page.name if page else 'its page'}")
            engine_seam.run_ended(run, ok, result, log)
            chat_mod.requeue_unread(cfg, reg, log, task_id, run, str(page or ""))
            if run.get("kind") == chat_mod.STAGE:
                # A direct chat: its answer goes into the chat it was asked
                # in, and nothing else — no page opens, no round is counted.
                chat_mod.finish(reg, log, task_id, run, ok, result)
            else:
                _reap_round(cfg, rec, task_id, run, ok, result, page)
                # The round's thinking went to its page's chat; say it is over, so
                # "Thinking…" clears there now (a chat turn ends with its reply).
                if page and surface_mod.available():
                    chat_mod.post_turn_ended(surface_mod.page_key(page))
            if page and surface_mod.available():
                # Questions the agent asked in message threads and the driver
                # answered while this turn ran, or after it stopped reading
                # them: nothing was polling them for it until now.
                try:
                    threads_mod.watch_threads(cfg, reg, log, task_id, page)
                except Exception as e:
                    log(f"{task_id}: watching its message threads failed: {e}")
    for task_id, rec in list(tasks_mod.records(reg).items()):
        if rec.get("replies"):
            try:
                chat_mod.send_kept(reg, log, task_id)
            except Exception as e:
                log(f"{task_id}: sending kept answers failed: {e}")
        # A chat that waited for a turn starts once the task is free —
        # before any deferred round, because the driver is waiting on it.
        if rec.get("chats") and not rec.get("active_runs"):
            try:
                chat_mod.start_next(cfg, reg, log, task_id)
            except Exception as e:
                log(f"{task_id}: chat turn could not start: {e}")


def _mtime(path) -> float | None:
    try:
        return Path(path).stat().st_mtime
    except OSError:
        return None


def _page_rewritten(run, art) -> bool:
    """Did the turn write its page? Existing is not enough: from round 2 on
    the previous round's page is still at that path, so a turn that ended
    before writing reopened the old page as if it were the answer. A run
    from before runs recorded `page_mtime` is taken at its word."""
    if not art or not art.exists() or surface_mod.is_placeholder(art):
        return False    # no page, or only the placeholder the turn opened with
    if "page_mtime" not in run:
        return True
    return _mtime(art) != run["page_mtime"]


# The one follow-up a turn gets when it ends without its page. The usual
# cause: the agent started work in the background, said "I'll write the page
# once it finishes" and ended its turn — and `claude -p` exits when the turn
# ends, killing that background work (the React fleet parity round 2,
# 2026-11-05: a 15-minute screenshot pass cut off at "[killed]", no page).
PAGE_NUDGE = """Your turn ended without rewriting the page at $$CADRE_SURFACE_OUT.
This is a headless run: when your turn ends the process exits, and anything you
left running in the background was stopped — check its output before trusting
it. Finish what the page needs in the foreground (no background commands, no
"I'll write it once X finishes"), then write the full page to $$CADRE_SURFACE_OUT
before you end this turn. If the work cannot finish, write the page anyway and
say on it what did not finish and why."""


def _nudge_for_page(cfg, reg, task_id, run, art) -> None:
    """Resume the same session once, asking for the page. Bounded: the nudged
    turn carries `page_nudge`, and a second miss falls through to the reap's
    normal path rather than asking again."""
    log(f"{task_id}: turn {run.get('iteration')} ended without rewriting "
        f"{art.name} — resuming its session once to ask for the page")
    action = {**run["action"], "resume": True, "invoke": "",
              "prompt_template": PAGE_NUDGE, "page_nudge": True}
    try:
        _run_task(cfg, reg, task_id, action, skip_cap=True)
    except Exception as e:
        log(f"{task_id}: could not resume the session for its page: {e}")


def _reap_round(cfg, rec, task_id, run, ok, result, art):
    """A page round ended: open the page it wrote, or say on its placeholder
    that it wrote none."""
    rec["last_result"] = (result or "")[:500]
    log(f"{task_id}: turn {run.get('iteration')} "
        f"{'done' if ok else 'FAILED'} — {(result or '')[:200]}")
    if ok and art and art.exists() and not surface_mod.is_placeholder(art):
        # The silent copy: hitl stores the round too. Background, never raises.
        hitl_copy.publish(cfg, art, log, owner="cadre",
                          agent=rec.get("node") or "task", title=rec.get("title"))
    if rec.pop("closing", False):
        # The driver approved AND annotated: this turn existed only to
        # act on those last words and write the decision onto the page.
        # The approval was always final, so it lands now rather than
        # asking again — the page is reopened either way, because it is
        # the record of what was settled and the driver may want to
        # read what his own notes produced.
        tasks_mod.write_verdict(cfg, task_id, "approve", page=str(art) if art else None,
                                node=rec.get("node"))
        log(f"{task_id}: closing turn done — approved, dialogue closed")
        if ok and art and art.exists() and surface_mod.available():
            surface_mod.end_session(cfg, str(art), log)
        return
    if art and surface_mod.is_placeholder(art):
        # The turn ended without writing its page: say so on the page
        # the driver may already be watching, instead of "working".
        surface_mod.write_placeholder(
            art, f"No page from this round: {rec.get('title') or task_id}",
            f"Round {run.get('iteration') or 1} "
            f"{'finished without writing its page' if ok else 'failed'}"
            f": {(result or 'no result')[:300]}")
        log(f"{task_id}: turn ended but wrote no page at {art} — the "
            f"placeholder now says so")
    elif ok and art and art.exists() and not surface_mod.available():
        log(f"{task_id}: page {art.name} written but not opened — "
            f"review-surface is not on the daemon's PATH")
    elif ok and art and art.exists():
        # `task` is the meta the feedback bridge scopes on: only a
        # session opened here is a dialogue turn's page.
        surface_mod.open_session(cfg, art, "task", log,
                                 **_page_meta(cfg, rec, task_id, run["stage"], art))
        _link_handoff_page(cfg, rec, art, task_id)
    elif ok and art and not art.exists():
        log(f"{task_id}: turn finished but wrote no page at {art} — "
            f"nothing for the driver to rule on")


def _inherited(cfg, rec, art) -> dict:
    """A handed-off page belongs where the page it came from belongs: its
    project is copied onto the new page's session the first time it opens.
    The fleet's own fallback (the working directory's project) would usually
    agree, but a page the driver filed somewhere else by hand must not fall
    out of that project the moment its work is handed on."""
    src = rec.get("handoff_from") or rec.get("routed_from")
    if not src or str(art) == str(src):
        return {}
    sess = surface_mod.sessions(cfg)
    if (sess.get(str(art)) or {}).get("project"):
        return {}
    project = (sess.get(str(src)) or {}).get("project")
    return {"project": project} if project else {}


def _project_of(cfg, rec, art) -> dict:
    """A page launched in a project files under it the first time it opens,
    so the fleet shows it in that project's section rather than under
    whatever its directory happens to be called. A project the page already
    has (a move made by hand) is kept."""
    pid = rec.get("project")
    if not pid or (surface_mod.sessions(cfg).get(str(art)) or {}).get("project"):
        return {}
    proj = projects_mod.load(cfg.data_dir).get(pid)
    return {"project": proj["name"]} if proj else {}


def _link_handoff_page(cfg, rec, art, task_id):
    """A page built by a node a handoff started is `derived-from` the page the
    driver handed off from — written once, to the link log the fleet
    already reads, so the chain of pages shows which node each came from."""
    src = rec.get("handoff_from") or rec.get("routed_from")
    if not src:
        return
    sess = surface_mod.sessions(cfg)
    new, old = ((sess.get(str(p)) or {}).get("key") for p in (art, src))
    if not (new and old):
        return
    log_path = surface_mod._dir(cfg) / "panel-links.jsonl"
    records, _ = conversations.load_links([log_path])
    if conversations.check_link(records, "derived-from", new, old) == "new":
        conversations.append_link(log_path, "derived-from", new, old, by="cadre-route")
        log(f"{task_id}: {Path(art).name} linked derived-from {Path(src).name}")
    rec.pop("handoff_from", None)
    rec.pop("routed_from", None)


# --------------------------------------------------------------------------- misc


def cmd_status(cfg, args):
    reg = Registry(cfg.data_dir / "registry.json")
    tasks = tasks_mod.records(reg)
    if not tasks:
        print("nothing registered: no dialogue tasks")
        return
    for tid, t in sorted(tasks.items(), key=lambda kv: kv[1].get("since") or 0):
        state = "running" if t.get("active_runs") else "idle"
        print(f"{tid}  [round {t.get('iteration') or 1}, {state}]  {t.get('cwd') or ''}")


def cmd_ask(cfg, args):
    """Agent-side: record a question and keep working. Prints the ticket.
    Stage sessions carry CADRE_SESSION_ID etc. in their env, so the ticket is
    linked to the asking session — the agent may then finish and EXIT; the
    daemon revives the session with the answer when it arrives (parked_runs)."""
    ticket = messages.ask(cfg.data_dir, args.story, args.question,
                          recommendation=args.recommendation or "",
                          stage=args.stage or "", slice_name=args.slice or "", pr=args.pr)
    session_id = os.environ.get("CADRE_SESSION_ID")
    if session_id:
        m = messages.get(cfg.data_dir, ticket)
        if m is not None:
            m["session_id"] = session_id
            m["run_id"] = os.environ.get("CADRE_RUN_ID")
            messages._write(messages._dir(cfg.data_dir) / f"{ticket}.json", m)
    print(ticket)


def cmd_wait(cfg, args):
    """Agent-side: pick up an answer. Exits 0 with the answer on stdout, or 2
    with 'pending' — a distinct code so a script can branch without parsing."""
    m = messages.wait(cfg.data_dir, args.ticket, args.timeout)
    if m is None:
        print(f"no such ticket: {args.ticket}", file=sys.stderr)
        raise SystemExit(3)
    if m.get("answer") is None:
        print("pending")
        raise SystemExit(2)
    print(m["answer"])


def cmd_answer(cfg, args):
    """Driver-side: answer a waiting agent."""
    m = messages.answer(cfg.data_dir, args.ticket, args.text)
    if m is None:
        raise SystemExit(f"no such ticket: {args.ticket}")
    waited = round((time.time() - m["asked_at"]) / 60, 1)
    print(f"answered {args.ticket} (asked {waited} min ago, story {m['story']})")


def cmd_surface(cfg, args):
    """Driver channel controls: list open sessions, register an outside page,
    publish an outbound notice, or run one collect pass."""
    if not surface_mod.available():
        print("review-surface CLI not on PATH")
        return
    if args.action == "list":
        for s in surface_mod.status_list(cfg):
            print(f"{s['kind']:10} {s.get('story') or '':10} "
                  f"{('PR #' + str(s['pr'])) if s.get('pr') else (s.get('ticket') or '')}  {s.get('path')}")
        return
    if args.action == "register":
        if not (args.project and args.s_title):
            print("register needs --project and --title"); return
        path = Path(args.file).expanduser().resolve() if args.file else None
        if path is not None and not path.exists():
            print(f"no such artifact: {path}"); return
        surface_mod.register_external(cfg, path, args.project, args.s_title,
                                      role=args.role, cwd=args.s_cwd, log=log)
        return
    if args.action == "notify":
        if not (args.story and args.text):
            print("notify needs --story and --text"); return
        from html import escape as _esc
        art = surface_mod.author_notice(cfg, args.story,
                                        args.s_title or f"Update on {args.story}",
                                        f"<p>{_esc(args.text)}</p>")
        surface_mod.open_session(cfg, art, "notice", log, story=args.story)
        return
    if args.action == "collect":
        reg = Registry(cfg.data_dir / "registry.json")
        surface_mod.tick(cfg, reg, log)
        print("collected one pass; sessions:")
        for s in surface_mod.status_list(cfg):
            print(f"  {s['kind']} {s.get('story')} {s.get('path')}")


def cmd_handoff(cfg, args):
    """Hand a task to a node: write the node event, the same `task:handoff` the
    verdict form's hand-off lines write, through the same `write_handoff`.

    Two callers. An AGENT, mid-turn, handing its own work to the next
    specialist with no person in the loop — it runs inside a session, so
    CADRE_RUN_ID is set and the task id defaults to CADRE_TASK; its turn is
    still running when this writes, and the seam starts the next node once
    that turn ends. And a PERSON rescuing a page whose form cannot offer the
    handoff (written before it existed, or already closed): for them the
    notes a plain approve kept in `closing-annotations.json` ride along by
    default, since nothing else will ever read them.

    An unregistered node is refused before anything is written, with the
    nodes that DO take a handoff named, and a non-zero exit."""
    agent = bool(os.environ.get("CADRE_RUN_ID"))
    task_id = args.task_id or os.environ.get("CADRE_TASK") or ""
    if not task_id:
        sys.exit("which task? pass a task id (inside a session, CADRE_TASK is used)")
    reg = Registry(cfg.data_dir / "registry.json")
    rec = tasks_mod.records(reg).get(task_id)
    if rec is None:
        sys.exit(f"no dialogue task {task_id!r} in {cfg.data_dir}")
    page = Path(args.page or rec.get("page")
                or surface_mod._dir(cfg) / f"task-{task_id}.html")
    if not page.is_file():
        sys.exit(f"no page at {page}: write the page first — it IS what the "
                 f"next node reads")
    if agent:
        # A headless chain of agents handing to each other has no person to
        # stop it, so agents get a budget per task; the driver's own
        # handoffs do not count against it.
        cap = cfg.limits["max_rounds_per_stage"]
        done = tasks_mod.agent_handoffs(cfg, task_id)
        if done >= cap:
            sys.exit(f"refused: this task has already been handed on {done} times "
                     f"by agents (cap {cap}) — say on your page who should take it "
                     f"next and let the driver choose")
    kept = cfg.data_dir / "logs" / task_id / "closing-annotations.json"
    notes = ([] if agent or args.no_kept or not kept.is_file()
             else json.loads(kept.read_text()))
    notes += [{"text": n} for n in args.note or []]
    try:
        ev = tasks_mod.write_handoff(cfg, reg, task_id, args.node, str(page), notes,
                                   by="agent" if agent else "driver")
    except tasks_mod.UnknownNode as e:
        sys.exit(f"refused, nothing written: {e}")
    print(f"{task_id}: handed to {args.node} — board event {ev.get('id')}; "
          f"{len(notes)} note(s) ride along; it reads {page}")
    print(f"{args.node} starts on the daemon's next pass"
          + (" after this turn ends" if agent else ""))


def cmd_node(cfg, args):
    """Cadre's node CLI (runnerlib/node_cli.py) under the runner's own entry
    point, reading the same config: `pipeline.py node list|show|add|record|promote`."""
    sys.exit(node_cli.main(args.argv, cfg=cfg))


def cmd_chat_reply(cfg, args):
    """A session's answer to a chat message pushed into its turn (runnerlib/chat.py).
    Posting it is the session's own act, so the answer is exactly what it chose
    to say — a model mid-round may write no text at all between tool calls."""
    if not chat_mod.answer(args.key, args.text, args.id or ""):
        sys.exit(f"could not post the answer to {args.key}: is the page server up?")
    print(f"answered in the chat ({args.key})")


def cmd_promote(cfg, args):
    """Put a dialogue node's prompt, as it is on disk now, in front of traffic.

    Seeding records an edited prompt as a new version and deliberately does
    not activate it (nodes.py: an agent that rewrites a prompt must not be
    able to promote it in the same act). This is the separate, explicit act —
    run by a person — and it promotes exactly the text in `prompts/<node>.md`,
    not "whatever was recorded last". The running daemon re-reads the node
    registry every pass, so no restart is needed for the prompt itself."""
    from runnerlib.nodes import Nodes, version_id
    tasks_mod.seed(cfg.data_dir, cfg)
    nodes = Nodes(cfg.data_dir)
    was = nodes.active(args.node)["version"]
    now = version_id(tasks_mod.prompt_text(node=args.node))
    if was == now:
        print(f"{args.node}: already active ({now[:12]})")
        return
    nodes.promote(args.node, now)
    print(f"{args.node}: promoted {was[:12]} -> {now[:12]} (prompts/{args.node}.md)")


def cmd_task(cfg, args):
    """Workflow #3's entry point: ask for a task, read the answer on a surface.

    This writes ONE board event and returns. The daemon's engine pass spawns the
    task node (config/actions-dialogue.json), the session authors its result as
    a review surface, and the driver's annotations come back as the next turn —
    so there is nothing here to wait on, and nothing GitHub-shaped anywhere.
    """
    if len(args.text.split()) < 2 and not args.yes:
        # One word is a command someone meant to run, not a request to hand an
        # agent: `pipeline.py task list` started a real agent session (2026-09-22).
        print(f"refusing a one-word task ({args.text.strip()!r}): that reads like a "
              f"command, not a request.\n"
              f"  tasks:              python3 pipeline.py status\n"
              f"  open pages:         python3 pipeline.py surface list\n"
              f"  send it anyway:     add --yes", file=sys.stderr)
        sys.exit(2)
    try:
        task_id = tasks_mod.submit_task(cfg, args.text, cwd=args.cwd, title=args.title,
                                        project=getattr(args, "project", None),
                                        run=getattr(args, "run", None),
                                        cadre=getattr(args, "cadre", None),
                                        card=getattr(args, "card", None))
    except (ValueError, projects_mod.ProjectError) as e:
        sys.exit(f"task refused: {e}")
    print(task_id)
    print(f"surface: {surface_mod._dir(cfg) / f'task-{task_id}.html'}"
          f"  (open now; the session replaces its placeholder when the round finishes)")
    print(f"board:   {tasks_mod.key_for(task_id)} on cadre/tasks")
    if engine_seam.mode() == "off":
        print("NOTE: CADRE_ENGINE is off — the daemon will not pick this up "
              "until it runs with CADRE_ENGINE=only")


def cmd_study_thread(cfg, args):
    """Threads: side chats beside a page, with an agent kept awake.
    `start` opens a learning one from a task; `promote` is how a thread's
    agent carries a settled note to its page's next round; `run` is the
    engine itself, which `start` launches detached; `list` shows them."""
    from runnerlib import study_thread
    if args.action == "run":
        if not args.rest:
            sys.exit("study-thread run: give the thread id")
        print(study_thread.run(cfg, args.rest[0]))
        return
    if args.action == "promote":
        if len(args.rest) < 2:
            sys.exit('study-thread promote <thread id> "the note for the page"')
        try:
            note = study_thread.promote(cfg, args.rest[0], " ".join(args.rest[1:]))
        except (OSError, ValueError) as e:
            sys.exit(f"promote refused: {e}")
        print(f"queued for {note['task']}'s next round: {note['text'][:200]}")
        return
    if args.action == "list":
        for t in study_thread.listing(cfg):
            state = "awake" if study_thread.alive(t.get("pid") or 0) else t.get("status")
            print(f"{t['id']}  [{state}]  {t['topic'][:60]}  ← {t.get('task')}")
        return
    # start
    if not args.from_task or not args.rest:
        sys.exit('study-thread start: --from <task> "what you want to understand"')
    reg = Registry(cfg.data_dir / "registry.json")
    rec = tasks_mod.records(reg).get(args.from_task)
    if rec is None:
        sys.exit(f"no task {args.from_task!r}")
    page = task_page(cfg, args.from_task, rec.get("page"))
    try:
        t = study_thread.start(cfg, reg, " ".join(args.rest), args.from_task, str(page or ""),
                               model=args.model)
    except ValueError as e:
        sys.exit(f"refused: {e}")
    print(t["id"])
    print(t["page"])


def cmd_study(cfg, args):
    """Ask Learn for a study session on a topic — an ask on the study board
    that Learn takes at once, starting a session on the `tutor` node (or
    joining one already open on the same topic). The session's end answers
    on the board, and the answer shows on the asking page and thread.

    `--from` is the dialogue that needed it: the driver could not rule on a
    page without knowing the topic, so the study starts NOW, beside that
    dialogue, instead of waiting for it to end (driver's call 2026-10-22). The
    session runs in that dialogue's directory and links back to its page."""
    from runnerlib import learn
    cwd, page = args.cwd, None
    if args.from_task:
        rec = tasks_mod.records(Registry(cfg.data_dir / "registry.json")).get(args.from_task)
        if rec is None:
            sys.exit(f"study: no task {args.from_task!r} — `pipeline.py status` lists them")
        cwd = cwd or rec.get("cwd") or None
        page = task_page(cfg, args.from_task, rec.get("page"))
    try:
        got = learn.request(cfg, " ".join(args.topic), from_task=args.from_task or "",
                            cwd=cwd or "", page=str(page or ""),
                            thread=getattr(args, "thread", "") or "",
                            purpose=getattr(args, "purpose", "") or "",
                            asker=getattr(args, "asker", "") or "", log=log)
    except (ValueError, projects_mod.ProjectError) as e:
        sys.exit(f"study refused: {e}")
    if got.note:
        print(f"NOTE: {got.note}", file=sys.stderr)
    if not got.session:
        print(f"ask {got.seq} is on the board; another Learn took it, and its session answers there")
        return
    print(got.session)
    how = "joined the open session" if got.folded else "written by the tutor, opened when its first round finishes"
    page_path = learn.session_page(cfg, got.session)
    print(f"surface: {page_path}  ({how})")


def cmd_study_ready(cfg, args):
    from runnerlib import learn
    try:
        learn.mark_ready(cfg, args.session, args.ready == "yes")
    except ValueError as e:
        sys.exit(f"study-ready: {e}")
    print(f"{args.session}: {'ready' if args.ready == 'yes' else 'not ready yet'} — said in its answer when it ends")


def cmd_project(cfg, args):
    """Projects: durable records on the fleet, kept until archived."""
    projs = projects_mod.load(cfg.data_dir)
    try:
        if args.action == "create":
            if args.run:
                library_mod.parse_run(args.run)
            rec = projects_mod.create(cfg.data_dir, args.name, dirs=args.dir or (),
                                      group=args.group, context=args.context or "",
                                      skills=args.skill or (), launch=args.run or "")
            print(f"created {rec['id']}: {rec['name']}  dirs={rec['dirs']}"
                  + (f"  group={rec['group']}" if rec["group"] else ""))
            return
        if args.action == "list":
            if not projs:
                print("no projects — create one: pipeline.py project create NAME --dir PATH")
            for p in sorted(projs.values(), key=lambda p: p["name"].lower()):
                flags = " [archived]" if p.get("archived") else ""
                grp = f"  in {p['group']}" if p.get("group") else ""
                print(f"{p['id']:24} {p['name']}{flags}{grp}  {' '.join(p.get('dirs') or [])}")
            return
        rec = projects_mod.resolve(projs, args.name)
        if rec is None:
            sys.exit(f"no project {args.name!r}")
        if args.action in ("archive", "restore"):
            rec = projects_mod.archive(cfg.data_dir, rec["id"], args.action == "archive")
            print(f"{rec['id']}: {'archived' if rec['archived'] else 'restored'}")
            return
        if args.action == "set":
            if args.run:
                library_mod.parse_run(args.run)
            rec = projects_mod.update(cfg.data_dir, rec["id"], dirs=args.dir, group=args.group,
                                      context=args.context, skills=args.skill,
                                      launch=args.run)
        print(json.dumps(rec, indent=2))
        print("\n$project block a turn launched here reads:\n")
        print(projects_mod.prompt_block(projects_mod.load(cfg.data_dir), rec["id"]))
    except (projects_mod.ProjectError, ValueError) as e:
        sys.exit(f"project {args.action} refused: {e}")


def cmd_cards(cfg, args):
    """Cards: what the driver keeps from learning their code, on a spaced
    schedule. Agents propose; the driver accepts, discards and reviews. The
    deck is `cfg.cards_dir`: a personal directory, or a team backend's data."""
    deck = cfg.cards_dir
    scope = "team" if cfg.learning.get("cards") == "team" else "personal"
    def show(c):
        due = f"  due {c['fsrs_due'][:16]}" if c["status"] == "accepted" else ""
        print(f"{c['id']}  [{c['status']}] {c['source']}"
              + (f" @ {c['anchor']}" if c["anchor"] else "") + f"{due}\n    {c['front']}")
    def read_input():
        return sys.stdin.read() if args.file in (None, "-") else Path(args.file).read_text()
    try:
        if args.action == "propose":
            out = cards_mod.propose(deck, cards_mod.parse_proposal(read_input()),
                                    args.source, args.anchor or "", scope=scope)
        elif args.action == "revise":
            if len(args.ids) != 1:
                sys.exit("cards revise: one card id, and the new fields as JSON on stdin")
            out = [cards_mod.revise(deck, args.ids[0],
                                    **cards_mod.parse_revision(read_input()))]
        elif args.action == "sync":
            if scope == "team":
                sys.exit("cards sync: this is a team backend — its deck is the "
                         "team's; teammates' machines sync FROM it")
            for url in cfg.learning.get("team_cards_from") or []:
                url = str(url).rstrip("/")
                try:
                    got = cards_mod.fetch_team(url)
                    print(f"{url}: {cards_mod.merge_team(deck, url, got)}")
                except (OSError, ValueError) as e:
                    print(f"{url}: unreachable — {e}")
            return
        elif args.action in ("accept", "discard"):
            if not args.ids:
                sys.exit(f"cards {args.action}: name at least one card id")
            fn = cards_mod.accept if args.action == "accept" else cards_mod.discard
            out = [fn(deck, i) for i in args.ids]
        elif args.action == "review":
            if len(args.ids) != 1 or args.grade is None:
                sys.exit("cards review: one card id and --grade 1-4")
            out = [cards_mod.review(deck, args.ids[0], args.answer or "", args.grade,
                                    model_grade=args.model_grade,
                                    reasoning=args.reasoning or "")]
        elif args.action == "due":
            out = cards_mod.due(deck, source=args.source, limit=args.limit)
        else:
            out = cards_mod.listing(deck, status=args.status, source=args.source)
    except cards_mod.CardError as e:
        sys.exit(f"cards {args.action} refused: {e}")
    if args.json:
        print(json.dumps(out, indent=2))
        return
    if not out:
        print("no cards due" if args.action == "due" else "no cards")
    for c in out:
        show(c)


def cmd_cadres(cfg, args):
    """Cadres (runnerlib/cadres.py): list them with their runs, give runs
    launched before cadres existed one (migrate), or move a run (set)."""
    projs = projects_mod.load(cfg.data_dir)
    if args.action == "migrate":
        print(f"gave {cadres_mod.migrate_dir(cfg.data_dir)} runs a cadre")
        return
    if args.action == "set":
        if len(args.rest) != 2:
            sys.exit("usage: pipeline.py cadres set <task id> <cadre>")
        cadre = cadres_mod.resolve(projs, args.rest[1])
        if cadre is None:
            sys.exit(f"no cadre {args.rest[1]!r}")
        cadres_mod.assign(cfg.data_dir, args.rest[0], cadre)
        print(f"{args.rest[0]} -> {cadre}")
        return
    owned = cadres_mod.load(cfg.data_dir)
    for c in [{"id": cadres_mod.HOLO, "name": cadres_mod.HOLO_NAME}, *cadres_mod.cadre_list(projs),
              {"id": cadres_mod.OTHER, "name": cadres_mod.OTHER_NAME}]:
        n = sum(1 for v in owned.values() if v == c["id"])
        print(f"{c['id']:24} {c['name']}  {n} runs")


def cmd_records(cfg, args):
    """Records (runnerlib/records.py): HTML pages a cadre keeps. Agents save them
    with `add`, to a cadre (--cadre) and a type within it (--type), and read
    them back with `list` and `show`."""
    projs = projects_mod.load(cfg.data_dir)
    cadre = None
    if args.cadre is not None:
        cadre = cadres_mod.resolve(projs, args.cadre) if args.cadre else ""
        if cadre is None:
            sys.exit(f"no cadre {args.cadre!r} — `pipeline.py cadres list`")
    try:
        if args.action == "add":
            if not args.ref and args.text is None:
                sys.exit("records add needs an .html page (or - for stdin) or --text")
            if args.text is not None:
                src = {"data": args.text.encode()}
            elif args.ref == "-":
                src = {"data": sys.stdin.buffer.read()}
            else:
                src = {"source": args.ref}
            rec = records_mod.add(cfg.data_dir, **src, name=args.name or "",
                                  cadre=cadre or "", rtype=args.type or "", note=args.note or "",
                                  by=os.environ.get("CADRE_TASK") or "")
            print(json.dumps(rec, indent=2) if args.json else f"{rec['id']}  {rec['path']}")
            return
        if args.action == "show":
            rec = records_mod.get(cfg.data_dir, args.ref)
            if rec is None:
                sys.exit(f"no record {args.ref!r}")
            print(json.dumps(rec, indent=2))
            return
        rtype = records_mod.check_type(args.type) if args.type is not None else None
        recs = records_mod.query(cfg.data_dir, cadre=cadre, rtype=rtype)
        if args.json:
            print(json.dumps(recs, indent=2))
            return
        if not recs:
            print("no records")
        for r in recs:
            where = (r["cadre"] or "general") + (f"/{r['type']}" if r["type"] else "")
            print(f"{r['id']}  {where:24} {r['name']:32} {r['bytes']:>9} B  {r['path']}")
    except records_mod.RecordError as e:
        sys.exit(f"records {args.action} refused: {e}")


def cmd_kanban(cfg, args):
    """The kanban board the driver plans on (runnerlib/kanban.py): list it,
    or add, move, edit and remove cards. The fleet's Board screen shows each
    change within a few seconds, pushed, not polled."""
    if args.action == "list":
        board = kanban_mod.load(cfg.data_dir)
        print(json.dumps(board, indent=2) if args.json else kanban_mod.listing(board))
        return
    if args.action == "own":
        projs = projects_mod.load(cfg.data_dir)
        cadre = cadres_mod.resolve(projs, args.ref)
        if cadre is None:
            sys.exit(f"kanban own: no cadre {args.ref!r} — `pipeline.py cadres list`")
        print(kanban_mod.own(cfg.data_dir, cadre))
        return
    if not args.ref:
        sys.exit(f"kanban {args.action}: "
                 + ("give the card a title" if args.action == "add" else "name the card by its id"))
    if args.action in ("attach", "detach"):
        if not args.run:
            sys.exit(f"kanban {args.action}: name the run with --run <task id>")
        try:
            msg, _ = kanban_mod.apply(cfg.data_dir, args.action, card=args.ref, item=args.run)
        except ValueError as e:
            sys.exit(f"kanban {args.action} refused: {e}")
        print(msg)
        return
    if args.action == "move" and not args.column:
        sys.exit("kanban move: name the column it goes to")
    if args.action != "move" and args.column:
        sys.exit(f"kanban {args.action}: unexpected {args.column!r}"
                 + (" (the column goes in --column)" if args.action == "add" else ""))
    if args.action == "edit" and args.title is None and args.note is None:
        sys.exit("kanban edit: say what changes, --title and/or --note")
    stray = [flag for flag, v, used in (("--before", args.before, ("move",)),
                                        ("--title", args.title, ("edit",)),
                                        ("--note", args.note, ("add", "edit")),
                                        ("--item", args.item, ("add",)),
                                        ("--column", args.add_column, ("add",)))
             if v is not None and args.action not in used]
    if stray:
        sys.exit(f"kanban {args.action}: {', '.join(stray)} does not apply here")
    if args.action == "add":
        fields = {"title": args.ref, "column": args.add_column or "", "note": args.note,
                  "item": args.item or "", "by": os.environ.get("CADRE_TASK") or kanban_mod.DRIVER}
    else:
        fields = {"card": args.ref, "column": args.column, "before": args.before or "",
                  "title": args.title, "note": args.note}
    try:
        msg, card = kanban_mod.apply(cfg.data_dir, args.action, **fields)
    except ValueError as e:
        sys.exit(f"kanban {args.action} refused: {e}")
    print(card["id"] if args.action == "add" else msg)


def cmd_skills(cfg, args):
    """Skills Cadre holds: `list` every one it can hand a run and where it
    comes from; `add <folder>` copies a skill into this machine's own store
    (it then wins over every source); `remove <name>` takes one out."""
    try:
        if args.action == "add":
            if not args.rest:
                sys.exit("skills add <folder with a SKILL.md> [--name <name>]")
            got = skillstore_mod.add(cfg, args.rest[0], args.name or "")
            print(f"{got['name']}: in this machine's store ({got['path']})")
            return
        if args.action == "remove":
            if not args.rest:
                sys.exit("skills remove <name>")
            skillstore_mod.remove(cfg, args.rest[0])
            print(f"{args.rest[0]}: removed from this machine's store")
            return
    except skillstore_mod.SkillError as e:
        sys.exit(f"skills {args.action} refused: {e}")
    print("looked up in this order:")
    for label, p in skillstore_mod.sources(cfg):
        print(f"  {label:7} {p}{'' if p.is_dir() else '  (missing)'}")
    for s in skillstore_mod.listing(cfg):
        hidden = f"  (hides {len(s['shadowed'])} other copy)" if s["shadowed"] else ""
        print(f"{s['name']:28} {s['where']:7} {s['path']}{hidden}")


def cmd_library(cfg, args):
    """Every agent, skill and workflow installed here, and how to launch it."""
    entries = library_mod.scan(dirs=args.dir or [str(Path.cwd())],
                               skills_source=skillstore_mod.paths(cfg))
    if args.kind:
        entries = [e for e in entries if e["kind"] == args.kind]
    if args.json:
        print(json.dumps(entries, indent=2))
        return
    for e in entries:
        flag = "  BROKEN LINK" if e["broken"] else ""
        print(f"{e['kind']:8} {e['invoke'] or e['name']:34} {e['scope']:14}"
              f" {e['description'][:70]}{flag}")
    print(f"\n{len(entries)} entries · launch one: pipeline.py task \"...\" --run kind:name")


def cmd_messages(cfg, args):
    """Driver-side: what the pipeline is waiting on."""
    items = messages.pending(cfg.data_dir, args.story or "")
    if not items:
        print("nothing pending")
        return
    for m in items:
        waited = round((time.time() - m["asked_at"]) / 60)
        where = f"{m['stage']}" + (f"/{m['slice']}" if m.get("slice") else "")
        print(f"\n{m['ticket']}  [{m['story']} {where}] waiting {waited} min")
        print(f"  Q: {m['question']}")
        if m.get("recommendation"):
            print(f"  recommends: {m['recommendation']}")
    print(f"\nanswer with: pipeline.py answer --ticket <id> --text \"...\"")


def main():
    ap = argparse.ArgumentParser(prog="pipeline", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    from runnerlib.version import version as _version
    ap.add_argument("--version", action="version", version=f"cadre-runner {_version()}")
    # CADRE_CONFIG fallback matches preflight: without it, a harness that sets
    # the env var but not the flag silently runs against the repo's config.toml
    # and writes into the LIVE state dir (it happened twice).
    ap.add_argument("--config", default=os.environ.get("CADRE_CONFIG"),
                    help="path to config.toml (default: $CADRE_CONFIG)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("up", help="start the page server, the fleet page and the daemon "
                              "in this terminal; Ctrl-C stops all three")
    sub.add_parser("run", help="the engine loop alone, without the API (see `serve`)")
    sub.add_parser("serve", help="the backend: the API and fleet page plus the engine "
                                 "loop, in one process")
    sub.add_parser("once", help="one daemon pass, then exit — it dispatches for real")
    sub.add_parser("status", help="print registered dialogue tasks")

    p = sub.add_parser("ask", help="agent: record a driver question without blocking")
    p.add_argument("--story", required=True)
    p.add_argument("--question", required=True)
    p.add_argument("--recommendation", help="what you'd do absent an answer")
    p.add_argument("--stage")
    p.add_argument("--slice")
    p.add_argument("--pr", type=int)
    p = sub.add_parser("wait", help="agent: pick up an answer (exit 2 = still pending)")
    p.add_argument("--ticket", required=True)
    p.add_argument("--timeout", type=float, default=0.0, help="seconds to wait; 0 = check once")
    p = sub.add_parser("answer", help="driver: answer a waiting agent")
    p.add_argument("--ticket", required=True)
    p.add_argument("--text", required=True)
    p = sub.add_parser("messages", help="driver: list unanswered questions")
    p.add_argument("--story")
    p = sub.add_parser("task", help="dialogue: ask an agent for something; read its answer on a page")
    p.add_argument("text", help="the ask, in your own words")
    p.add_argument("--cwd", help="working directory the task targets (default: here)")
    p.add_argument("--title", help="short title (default: the ask's first line)")
    p.add_argument("--project", help="launch from this project (id or name): its "
                                     "directory, context and defaults")
    p.add_argument("--run", help="what to launch, kind:name from `pipeline.py library` "
                                 "(skill:investigating, workflow:naming-forge, agent:refactor)")
    p.add_argument("--cadre", help="the cadre that owns this run (id or name, or other); "
                                   "default: the parent task's, else the project's group")
    p.add_argument("--card", help="the kanban card this run is done for (its id): the card "
                                  "shows the run until the card is done")
    p.add_argument("--yes", action="store_true",
                   help="send a one-word ask anyway (refused by default: it is "
                        "almost always a command typed in the wrong place)")
    p = sub.add_parser("study", help="start a study session on a topic now — from "
                                     "inside a dialogue with --from, or on its own")
    p.add_argument("topic", nargs="+", help="what you need to understand")
    p.add_argument("--from", dest="from_task", help="the task whose page needs it; the "
                                                    "session runs in its directory")
    p.add_argument("--cwd", help="the folder holding the material (default: the --from "
                                 "task's directory, else here)")
    p.add_argument("--thread", default="", help="the thread asking, if one is: the answer "
                                                "comes back into it too")
    p.add_argument("--purpose", default="", choices=["", "decision", "skill", "course"],
                   help="why: to rule on a page (decision, the default with --from), to "
                        "keep a skill (skill, the default otherwise) or a whole subject (course)")
    p.add_argument("--asker", default="", help="the cadre asking (default: the --from task's)")
    p = sub.add_parser("skills", help="skills Cadre holds: list them and where each comes "
                                      "from, add one to this machine's store, remove one")
    p.add_argument("action", choices=["list", "add", "remove"])
    p.add_argument("rest", nargs="*", help="add: the skill's folder · remove: its name")
    p.add_argument("--name", default="", help="add: store it under this name")
    p = sub.add_parser("study-ready", help="a study session's tutor records whether the "
                                           "driver now has what they asked for")
    p.add_argument("session", help="the study session's task id")
    p.add_argument("ready", choices=["yes", "no"])
    p = sub.add_parser("study-thread", help="threads: a side chat beside a page "
                                            "whose agent stays awake (start, list, run, promote)")
    p.add_argument("action", choices=["start", "list", "run", "promote"])
    p.add_argument("rest", nargs="*", help="start: what to understand · run: the thread id · "
                                           "promote: the thread id, then the note for its page")
    p.add_argument("--from", dest="from_task", help="start: the task whose page it sits beside")
    p.add_argument("--model", default="", help="start: who answers (default: [learning] "
                                               "thread_model); `/model <name>` in the chat switches it later")
    p = sub.add_parser("project", help="projects: durable records you launch work from")
    p.add_argument("action", choices=["create", "list", "show", "set", "archive", "restore"])
    p.add_argument("name", nargs="?", default="", help="project name (create) or id/name")
    p.add_argument("--dir", action="append", help="a directory (repeatable; the first "
                                                   "is where launched work runs)")
    p.add_argument("--group", help="the project this one belongs to")
    p.add_argument("--context", help="path to the context store (brief.md + decisions/)")
    p.add_argument("--skill", action="append", help="a default skill (repeatable)")
    p.add_argument("--run", help="default launch choice, kind:name")
    p = sub.add_parser("cards", help="cards: spaced review of what you learned about "
                                     "your code (agents propose, you accept and review)")
    p.add_argument("action", choices=["propose", "list", "due", "accept", "discard",
                                      "review", "revise", "sync"])
    p.add_argument("ids", nargs="*", help="card ids (accept, discard, review, revise)")
    p.add_argument("--source", help="the repo or topic a card is about (propose: "
                                    "required; list/due: filter)")
    p.add_argument("--anchor", help="propose: where the cards came from — a file, "
                                    "PR, commit, page or task id")
    p.add_argument("--file", help='propose: JSON {"cards":[{"front":...,"kind":...,'
                                  '"reference":{"answer":...,"points":[...]}}]}; - or '
                                  "omitted reads stdin. revise: JSON with any of front, kind, reference")
    p.add_argument("--status", choices=list(cards_mod.STATUSES), help="list: filter")
    p.add_argument("--limit", type=int, help="due: at most this many")
    p.add_argument("--grade", type=int, choices=[1, 2, 3, 4],
                   help="review: the grade you settle on (1 wrong, 2 partial, "
                        "3 correct, 4 precise)")
    p.add_argument("--answer", help="review: what you answered")
    p.add_argument("--model-grade", type=int, choices=[1, 2, 3, 4],
                   help="review: the grader's grade, kept beside yours")
    p.add_argument("--reasoning", help="review: the grader's one-line reason")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("cadres", help="cadres: which owns each run (list, migrate, "
                                      "set <task> <cadre>)")
    p.add_argument("action", choices=["list", "migrate", "set"])
    p.add_argument("rest", nargs="*", help="set: the task id, then the cadre")
    p = sub.add_parser("records", help="records: HTML pages a cadre keeps (add a page, "
                                       "list, show); agents save them here")
    p.add_argument("action", choices=["add", "list", "show"])
    p.add_argument("ref", nargs="?", default="",
                   help="add: the .html page to save (- reads stdin); show: the record id")
    p.add_argument("--cadre", help="add: the cadre it belongs to (id or name; default: none, "
                                   "a record in general); list: only that cadre's ('' for general)")
    p.add_argument("--type", help="add: its type within the cadre (adr, pantry, recipe…); "
                                  "list: only that type")
    p.add_argument("--name", help="add: its file name, .html (default: the file's own)")
    p.add_argument("--note", help="add: one line on what it is")
    p.add_argument("--text", help="add: save this HTML document instead of a file")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("kanban", help="the kanban board: list it, or add, move, edit "
                                      "and remove cards (the fleet's Board screen)")
    p.add_argument("action", choices=["list", "own", *kanban_mod.ACTIONS])
    p.add_argument("ref", nargs="?", default="",
                   help="add: the card's title; move, edit, remove, attach, detach: the "
                        "card's id; own: the cadre the board belongs to")
    p.add_argument("column", nargs="?", default="",
                   help="move: the column it goes to (" + ", ".join(kanban_mod.COLUMNS) + ")")
    p.add_argument("--column", dest="add_column", choices=list(kanban_mod.COLUMNS),
                   help="add: the column it starts in (default: backlog)")
    p.add_argument("--before", help="move: the card it goes in front of (default: the end)")
    p.add_argument("--title", help="edit: the new title")
    p.add_argument("--note", help="add, edit: the card's note")
    p.add_argument("--item", help="add: the fleet item it came from (a task id, or page:<key>)")
    p.add_argument("--run", help="attach, detach: the run (a task id) done for the card")
    p.add_argument("--json", action="store_true", help="list: the board as JSON")
    p = sub.add_parser("library", help="list the agents, skills and workflows installed here")
    p.add_argument("--kind", choices=list(library_mod.KINDS))
    p.add_argument("--dir", action="append", help="also scan <dir>/.claude (default: here)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("handoff", help="hand a task to a node (the node event): an "
                                       "agent handing on, or a page whose form "
                                       "has no hand-off line")
    p.add_argument("task_id", nargs="?", default="",
                   help="default: $CADRE_TASK, set inside a session")
    p.add_argument("--node", "--route", dest="node", default=tasks_mod.IMPLEMENT,
                   help="the registered node that takes the work next")
    p.add_argument("--page", help="the page the next node reads (default: the task's page)")
    p.add_argument("--note", action="append",
                   help="a last instruction for the agent (repeatable)")
    p.add_argument("--no-kept", action="store_true",
                   help="do not replay the notes kept from an earlier plain approve")
    p = sub.add_parser("chat-reply", help="inside a session: answer the driver's chat "
                                          "message in the chat it came from")
    p.add_argument("key", help="the page-server session the answer goes to (the "
                               "pushed message names it)")
    p.add_argument("--id", help="the message being answered (the pushed message names it)")
    p.add_argument("text", help="the answer")
    p = sub.add_parser("promote", help="activate a dialogue node's prompt as it is "
                                       "on disk (seeding records edits, never activates them)")
    p.add_argument("node", choices=list(tasks_mod.NODES))
    p = sub.add_parser("node", add_help=False,
                       help="nodes: list, show, add (any harness), record and promote "
                            "prompt versions (`pipeline.py node` alone lists them)")
    p.add_argument("argv", nargs=argparse.REMAINDER)
    p = sub.add_parser("surface", help="driver channel: list sessions / force a test artifact")
    p.add_argument("action", choices=["list", "notify", "collect", "register"])
    p.add_argument("--story")
    p.add_argument("--title", dest="s_title")
    p.add_argument("--text")
    p.add_argument("--file", help="register: artifact to open/link (omit for a "
                                  "page-less row, e.g. a terminal session)")
    p.add_argument("--project", help="register: hierarchy group on the fleet page")
    p.add_argument("--role", default="", help="register: e.g. orchestrator, discussion")
    p.add_argument("--cwd", dest="s_cwd", default="",
                   help="register: make the row a dispatch target — clicking it "
                        "on the fleet prefills the task box with this directory")

    args = ap.parse_args()
    cfg = config_mod.load(args.config)
    {"status": cmd_status,
     "ask": cmd_ask, "wait": cmd_wait, "answer": cmd_answer, "messages": cmd_messages,
     "surface": cmd_surface, "task": cmd_task,
     "promote": cmd_promote, "handoff": cmd_handoff, "node": cmd_node,
     "chat-reply": cmd_chat_reply,
     "project": cmd_project, "cards": cmd_cards, "kanban": cmd_kanban, "cadres": cmd_cadres, "records": cmd_records, "study": cmd_study, "skills": cmd_skills, "study-ready": cmd_study_ready, "study-thread": cmd_study_thread, "library": cmd_library, "up": cmd_up,
     "run": lambda c, a: cmd_run(c, a, single_pass=False),
     "serve": cmd_serve,
     "once": lambda c, a: cmd_run(c, a, single_pass=True)}[args.cmd](cfg, args)


if __name__ == "__main__":
    main()
