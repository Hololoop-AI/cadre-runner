"""The hitl silent copy: every page round and every batch of the driver's notes
is also stored in hitl, the Rust page store that will take over from
review-surface.

Decided 28 Nov 2026 on the page comparing hitl and review-surface
(~/.local/state/cadre-shared/surfaces/task-task-brandon-hitl-rust-as-the-20261123-234600-278004.html):
hitl goes in behind review-surface, first as a copy nobody sees. So:

- Nothing the driver sees changes. review-surface still serves the page and
  hands over the notes; this module only sends hitl the same things.
- A hitl failure never blocks the runner. Calls run on one background worker,
  each with a timeout, and every failure is a log line and nothing else.
- It is on only where the config says so: `[hitl] enabled = true` (driver,
  29 Nov: a setting you can read, not a socket you have to look for). The
  server it talks to is at `[hitl] socket`, by default
  `<data_dir>/hitl/hitl.sock` (amber's `cadre-amber-hitl` unit). Switched on
  but not serving, each miss is logged; switched off, nothing happens at all.

A page's hitl id is its file name without `.html`; hitl numbers the rounds
itself, and a batch of notes lands on the page's newest round there
(`hitl annotate --round latest`).

With the Rust board as well (`[runner] board = "rust"`), hitl stops being a
copy for the driver's answers: `send_answer` hands the answer to hitl as one
submission carrying the runner's data, and hitl's outbox is what puts it on
the board (decided 29 Nov 2026, call 2 on the page about the silent copy).
The runner picks the submission id. When hitl cannot take it, the runner
writes the same answer to the board itself under the key hitl's outbox would
use (`hitl:submission:<id>`, so the board keeps one of the two), keeps the
submission, and sends it to hitl again with the same id once hitl answers
(`resend_pending`; call A, agreed by the driver).
"""
from __future__ import annotations

import fcntl
import json
import os
import queue
import re
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

TIMEOUT = 20

# hitl's id rules: 1 to 200 of letters, digits and `.` `_` `:` `-`.
_NOT_ID = re.compile(r"[^A-Za-z0-9._:-]")

_jobs: queue.Queue = queue.Queue()
_worker: threading.Thread | None = None
_worker_lock = threading.Lock()


def home(cfg) -> Path:
    return Path(cfg.data_dir) / "hitl"


def _setting(cfg, key: str):
    return (getattr(cfg, "hitl", None) or {}).get(key)


def socket(cfg) -> Path:
    own = _setting(cfg, "socket")
    return Path(os.path.expanduser(own)) if own else home(cfg) / "hitl.sock"


def enabled(cfg) -> bool:
    return bool(_setting(cfg, "enabled"))


def _skip(cfg, what: str, log) -> bool:
    """True when there is no copy to make. Switched on but not serving (its
    socket goes when the unit stops), the miss is logged, so an outage shows
    which rounds and notes hitl does not have."""
    if not enabled(cfg):
        return True
    if socket(cfg).is_socket():
        return False
    log(f"hitl copy: {what} not stored: hitl is not running ({socket(cfg)} is missing)")
    return True


def page_id(path) -> str:
    return _NOT_ID.sub("-", Path(path).stem)[:200] or "page"


def _bin(cfg) -> str:
    own_bin = _setting(cfg, "bin")
    if own_bin:
        return os.path.expanduser(own_bin)
    own = home(cfg) / "hitl"
    return str(own) if own.is_file() else "hitl"


# hitl's exit code for "no such page" (axi NOT_FOUND).
NOT_FOUND = 3


def _call(cfg, args: list[str], stdin: bytes, what: str, log, quiet: tuple = ()) -> int:
    """Run one hitl command; log what happened. Never raises. Returns the
    exit code (0 stored, -1 could not run); a code in `quiet` is not logged,
    for a caller that handles it."""
    try:
        r = subprocess.run([_bin(cfg), *args], input=stdin, capture_output=True,
                           timeout=TIMEOUT,
                           env={**os.environ, "HITL_SOCKET": str(socket(cfg))})
    except Exception as e:
        log(f"hitl copy: {what} not stored: {e}")
        return -1
    if r.returncode in quiet:
        return r.returncode
    if r.returncode != 0:
        said = (r.stderr or r.stdout or b"").decode(errors="replace").strip().splitlines()
        log(f"hitl copy: {what} not stored (exit {r.returncode})"
            + (f": {said[0]}" if said else ""))
        return r.returncode
    log(f"hitl copy: {what} stored")
    return 0


def _run_jobs() -> None:
    while True:
        job = _jobs.get()
        try:
            job()
        except Exception:
            pass                    # _call logs; nothing here may kill the worker
        finally:
            _jobs.task_done()


def _submit(job) -> None:
    """One worker, so a page's round is always stored before notes on it."""
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_run_jobs, name="hitl-copy", daemon=True)
            _worker.start()
    _jobs.put(job)


def wait() -> None:
    """Block until every queued copy is done (tests, and one-shot commands)."""
    _jobs.join()


def publish(cfg, page, log, *, owner: str, agent: str | None = None,
            title: str | None = None) -> None:
    """Copy the page file as its next round in hitl, in the background."""
    try:
        pid = page_id(page)
        if _skip(cfg, f"round of {pid}", log):
            return
        html = Path(page).read_bytes()      # now: the file is rewritten next round
        args = ["publish", pid, "-", "--owner", owner or "cadre"]
        if agent:
            args += ["--agent", agent]
        if title:
            args += ["--title", title]
        _submit(lambda: _call(cfg, args, html, f"round of {pid}", log))
    except Exception as e:
        log(f"hitl copy: round of {Path(str(page)).name} not stored: {e}")


def to_annotations(prompts: list) -> list[dict]:
    """review-surface's prompts as hitl annotations. The words are hitl's
    `prompt`; what the note is on, its selector and tag keep their names; the
    whole prompt as review-surface sent it rides in `data`, so nothing is
    lost. A prompt with no words and no image has nothing to store."""
    out = []
    for p in prompts or []:
        if not isinstance(p, dict):
            p = {"prompt": str(p)}
        words = str(p.get("prompt") or "").strip()
        if not words and (p.get("attachments") or p.get("pictured")):
            words = "(an image with no words)"
        if not words:
            continue
        out.append({"prompt": words,
                    **{k: str(p[k]) for k in ("text", "selector", "tag") if p.get(k)},
                    "data": p})
    return out


def annotate(cfg, page, prompts: list, log) -> None:
    """Copy one batch of the driver's notes onto the page's newest round in
    hitl, in the background. Not when hitl carries the answers: the batch
    reaches hitl as the answer itself (`send_answer`)."""
    if carries_answers(cfg):
        return
    try:
        notes = to_annotations(prompts)
        pid = page_id(page)
        if not notes or _skip(cfg, f"{len(notes)} note(s) on {pid}", log):
            return
        body = json.dumps(notes).encode()
        # A page hitl has no round of (one adopted, or opened before the copy
        # was on) gets the file as it is now as its first round, so its notes
        # have somewhere to land instead of failing every batch.
        html = Path(page).read_bytes() if Path(page).is_file() else None
        what = f"{len(notes)} note(s) on {pid}"
        args = ["annotate", pid, "-", "--round", "latest"]

        def job():
            code = _call(cfg, args, body, what, log, quiet=(NOT_FOUND,) if html else ())
            if code != NOT_FOUND or html is None:
                return
            if _call(cfg, ["publish", pid, "-", "--owner", "cadre"], html,
                     f"first round of {pid}", log) == 0:
                _call(cfg, args, body, what, log)

        _submit(job)
    except Exception as e:
        log(f"hitl copy: notes on {Path(str(page)).name} not stored: {e}")


# --------------------------------------------------------------------------- answers through hitl

#: How long the runner waits for hitl's outbox to put an answer on the board
#: before writing it there itself (hitl drains right after every write).
DELIVERY_WAIT = 3.0
#: Resends hitl refuses while it is running, before the submission is set
#: aside in pending-answers.failed.jsonl (a refusal that will not change).
MAX_REFUSALS = 5


def carries_answers(cfg) -> bool:
    """hitl puts the driver's answers on the board: both switches on."""
    from . import rust_board
    return enabled(cfg) and rust_board.enabled(cfg)


def submission_id() -> str:
    import uuid
    return f"cadre-{uuid.uuid4().hex}"


def send_answer(cfg, page, answer: str, data: dict, log, *, c=None) -> dict:
    """The driver's answer on `page`, through hitl: one submission whose one
    annotation is the answer's words (exactly what the agent reads) and whose
    data is the runner's (verdict, task, agent, file, and what the actions
    pass on: next, cwd, iteration, surface_prev, closing). hitl's own values
    win on the board event (page, owner, agent, round, submission).

    Returns the board event. Waits for hitl's outbox to write it; if hitl is
    not running, refuses, or its event does not show up, writes the same
    answer straight to the board under `hitl:submission:<id>`, so a later
    send from hitl is the same event and fires nothing twice."""
    job = {"page": str(page), "pid": data["page"], "id": data["submission"],
           "annotations": [{"prompt": answer}], "data": data, "refused": 0}
    code = _deliver(cfg, job, log)
    if code == 0:
        ev = _on_board(job, c)
        if ev:
            return ev
        log(f"hitl answer: hitl took {job['id']} on {job['pid']} but it is not on the "
            f"board after {DELIVERY_WAIT:.0f}s — written there by the runner, same key")
    else:
        _keep(cfg, job)
        log(f"hitl answer: {job['id']} on {job['pid']} written straight to the board; "
            f"kept, and sent to hitl with the same id once hitl answers")
    return _board_write(job, c)


def _deliver(cfg, job: dict, log) -> int:
    """`hitl annotate --round latest --data --id`; a page hitl has no round
    of gets its file as its first round first. 0 when hitl stored it; -2 when
    hitl is not running."""
    what = f"answer {job['id']} on {job['pid']}"
    if not socket(cfg).is_socket():
        log(f"hitl answer: {what} not sent: hitl is not running ({socket(cfg)} is missing)")
        return -2
    args = ["annotate", job["pid"], "-", "--round", "latest",
            "--data", json.dumps(job["data"]), "--id", job["id"]]
    body = json.dumps(job["annotations"]).encode()
    page = Path(job["page"])
    code = _call(cfg, args, body, what, log, quiet=(NOT_FOUND,) if page.is_file() else ())
    if code == NOT_FOUND and page.is_file():
        if _call(cfg, ["publish", job["pid"], "-", "--owner", "cadre"], page.read_bytes(),
                 f"first round of {job['pid']}", log) == 0:
            code = _call(cfg, args, body, what, log)
    return code


def _on_board(job: dict, c=None) -> dict | None:
    """hitl's event for this submission, once its outbox has written it."""
    from . import rboard, rust_board
    cl = c or rust_board.client()
    until = time.monotonic() + DELIVERY_WAIT
    while True:
        try:
            for e in cl.read(namespace=rust_board.PAGES_NAMESPACE, topic=rust_board.PAGES_TOPIC,
                             key=job["pid"], kind="answer"):
                if e.get("idempotency_key") == f"hitl:submission:{job['id']}":
                    return e
        except rboard.BoardError:
            pass
        if time.monotonic() >= until:
            return None
        time.sleep(0.1)


def _board_write(job: dict, c=None) -> dict:
    """The answer as hitl's outbox would write it, written by the runner."""
    from . import rust_board
    return (c or rust_board.client()).emit(
        rust_board.PAGES_NAMESPACE, rust_board.PAGES_TOPIC, job["pid"], "answer",
        {"answer": job["annotations"][0]["prompt"]}, who=rust_board.who(),
        data=job["data"], idempotency_key=f"hitl:submission:{job['id']}")


def _pending(cfg) -> Path:
    return home(cfg) / "pending-answers.jsonl"


@contextmanager
def _locked(cfg):
    """The pending file is appended to by any process that writes an answer
    (the daemon, `pipeline.py handoff`) and rewritten by the daemon."""
    home(cfg).mkdir(parents=True, exist_ok=True)
    with open(home(cfg) / "pending-answers.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _keep(cfg, job: dict) -> None:
    with _locked(cfg), open(_pending(cfg), "a") as f:
        f.write(json.dumps(job) + "\n")


def pending(cfg) -> list[dict]:
    """Answers the board has that hitl does not yet, oldest first."""
    try:
        lines = _pending(cfg).read_text().splitlines()
    except OSError:
        return []
    return [json.loads(line) for line in lines if line.strip()]


def resend_pending(cfg, log) -> int:
    """Send hitl, with their own ids, the answers it missed; once a pass, from
    the daemon. Nothing happens while hitl is not running. Returns how many
    hitl took."""
    if not carries_answers(cfg) or not _pending(cfg).is_file() or not socket(cfg).is_socket():
        return 0
    with _locked(cfg):
        jobs, kept, failed, sent = pending(cfg), [], [], 0
        for job in jobs:
            code = _deliver(cfg, job, log)
            if code == 0:
                sent += 1
                continue
            if code not in (-1, -2):
                job["refused"] = int(job.get("refused") or 0) + 1
            (failed if job.get("refused", 0) >= MAX_REFUSALS else kept).append(job)
        if failed:
            with open(home(cfg) / "pending-answers.failed.jsonl", "a") as f:
                f.writelines(json.dumps(j) + "\n" for j in failed)
            log(f"hitl answer: {len(failed)} answer(s) hitl refused {MAX_REFUSALS} times set "
                f"aside in {home(cfg) / 'pending-answers.failed.jsonl'} (they are on the board)")
        tmp = _pending(cfg).with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(j) + "\n" for j in kept))
        tmp.replace(_pending(cfg))
    if sent:
        log(f"hitl answer: {sent} answer(s) hitl had missed sent with their own ids")
    return sent
