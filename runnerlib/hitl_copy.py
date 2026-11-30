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
"""
from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import threading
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
    hitl, in the background."""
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
