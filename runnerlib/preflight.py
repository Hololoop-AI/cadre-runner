"""Is this deployment ready to run dialogue turns with `CADRE_ENGINE=only`?

With the engine driving, a broken piece is a turn that simply never starts.
So the checks get run up front, once, and print a table:

    nodes       is there an ACTIVE version for the eval judges and every
                dialogue node (`task`, `implement`, …)? (a seed records a
                changed prompt WITHOUT promoting it — a registry can be seeded
                and still have a node with no active version.)
    actions     does every action file still validate against the closed
                vocabulary, does every spawn_node name an installed node, and
                does the set the DAEMON loads have unique names across files?
    board       can the daemon actually write the board file in the data dir?
    claude      is the agent binary on PATH? Nodes name it in their command.
    surface     is review-surface on PATH, and is its page server answering?

Exit status is the point: nonzero on any FAIL, so this can gate a deploy.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import engine, engine_seam, seed_eval_nodes, tasks
from .blackboard import Board
from .nodes import Nodes, NodeError

ROOT = Path(__file__).resolve().parent.parent
ACTION_FILES = (ROOT / "config" / "actions-eval.json",
                ROOT / "config" / "actions-dialogue.json",
                ROOT / "config" / "actions-handoff.json")


class Check:
    """One row of the table: name, pass/fail, and the detail that explains it."""

    def __init__(self, name: str, ok: bool, detail: str = ""):
        self.name, self.ok, self.detail = name, ok, detail


def check_nodes(data_dir: Path, cfg=None, seed: bool = True) -> list[Check]:
    """Seed (idempotently) and then demand an active version per node.

    Seeding is part of the check on purpose: "run the seed and see" is what a
    deploy does, and a seed that raises is itself a finding.
    """
    out = []
    if seed:
        for name, fn in (("seed_eval_nodes", lambda: seed_eval_nodes.seed(data_dir)),
                         # workflow #3's node is seeded by its own submit, so a
                         # deployment that has never had a task submitted has no
                         # `task` node — and the dialogue actions the engine now
                         # loads would spawn one that does not exist.
                         ("seed_task_node", lambda: tasks.seed(data_dir, cfg))):
            try:
                fn()
                out.append(Check(name, True, "ran"))
            except Exception as e:
                out.append(Check(name, False, f"{type(e).__name__}: {e}"))
    nodes = Nodes(data_dir)
    expected = list(seed_eval_nodes.NODES) + list(tasks.NODES)
    missing, inactive = [], []
    for name in expected:
        try:
            nodes.active(name)
        except NodeError as e:
            (missing if "unknown node" in str(e) else inactive).append(name)
    out.append(Check(f"nodes active ({len(expected)})", not (missing or inactive),
                     "all present" if not (missing or inactive) else
                     "; ".join(filter(None, [
                         f"missing: {', '.join(missing)}" if missing else "",
                         f"no active version: {', '.join(inactive)}" if inactive else ""]))))
    return out


def check_actions(data_dir: Path, paths=ACTION_FILES) -> list[Check]:
    """Both action files load, validate, and only spawn nodes that exist."""
    out = []
    installed = set(Nodes(data_dir).names())
    for path in paths:
        try:
            actions = engine.load_actions(path)
        except engine.ActionError as e:
            out.append(Check(f"actions {Path(path).name}", False, str(e)))
            continue
        names = [a["name"] for a in actions]
        dupes = {n for n in names if names.count(n) > 1}
        # A node named by the event (`{payload[node]}`) is checked when the
        # event is written (tasks.write_handoff), not here: there is no name yet.
        spawned = {a["body"]["node"] for a in actions
                   if (a.get("body") or {}).get("type") == "spawn_node"
                   and "{" not in a["body"]["node"]}
        unknown = sorted(spawned - installed)
        ok = not dupes and not unknown
        out.append(Check(f"actions {Path(path).name}", ok,
                         f"{len(actions)} action(s)" if ok else
                         "; ".join(filter(None, [
                             f"duplicate names: {', '.join(sorted(dupes))}" if dupes else "",
                             f"spawns unknown node(s): {', '.join(unknown)}" if unknown else ""]))))
    out.append(check_action_set())
    return out


def check_action_set(paths=None) -> Check:
    """The files the DAEMON loads, loaded the way it loads them.

    Each file validating on its own is not the same claim: action names are the
    board's consumer cursors, so a name used in two files is a cursor two
    actions share — invisible per file, fatal in a tick.
    """
    paths = engine_seam.ACTIONS_PATHS if paths is None else paths
    names = ", ".join(Path(p).name for p in paths)
    try:
        actions = engine.load_action_set(paths)
    except engine.ActionError as e:
        return Check("engine action set", False, str(e))
    return Check("engine action set", True,
                 f"{len(actions)} action(s) from {names}")


def check_board(data_dir: Path) -> Check:
    """The board file has to be writable by THIS user in THIS data dir — a
    read-only or wrong-owner path is a silent, total failure."""
    path = Path(data_dir) / "board.db"
    try:
        Path(data_dir).mkdir(parents=True, exist_ok=True)
        board = Board(path)
        try:
            board.write("cadre", "runner", "preflight", "heartbeat", {})
        finally:
            board.close()
        return Check("board writable", True, str(path))
    except Exception as e:
        return Check("board writable", False, f"{path}: {type(e).__name__}: {e}")


def check_rust_board() -> Check:
    """With `board = "rust"`: the Rust board answers on its socket and takes
    a write from this user."""
    from . import rboard, rust_board
    c = rust_board.client()
    try:
        rust_board.heartbeat("cadre", "runner", "preflight", c=c)
        return Check("board writable", True, f"Rust board at {c.path}")
    except rboard.BoardError as e:
        return Check("board writable", False, f"Rust board at {c.path}: {e}")


def check_rust_actions() -> Check:
    """With `board = "rust"`: every native action file's actions are saved on
    the board, so the board's engine fires what the runner expects."""
    from . import rboard, rust_board
    names = ", ".join(p.name for p in rust_board.ACTION_FILES)
    try:
        missing = rust_board.missing_actions()
    except rboard.BoardError as e:
        return Check("board actions", False, f"{e} (a board built without the engine?)")
    if missing:
        return Check("board actions", False,
                     f"not saved on the board: {', '.join(missing)} — blackboard actions "
                     f"install {' '.join(str(p) for p in rust_board.ACTION_FILES)} --start head")
    return Check("board actions", True, f"saved on the board: {names}")


def check_claude(cfg=None) -> Check:
    binary = (getattr(cfg, "claude", None) or {}).get("bin", "claude")
    found = shutil.which(binary)
    return Check("claude on PATH", bool(found), found or f"{binary!r} not found")


def check_surface_cli() -> Check:
    """Is the review-surface CLI on PATH?

    This is the check that earns the whole file. `surface.available()` is
    `which("review-surface") is not None`, and every surface operation returns
    early and SILENTLY when it is false — no page is opened, no annotation is
    collected, nothing is logged. Moving the daemon to systemd once gave it a
    PATH without npm's global bin, and twelve annotations sat unread for hours
    while every other sign said healthy. A fresh install hits the same wall
    whenever step 3's symlink lands somewhere not on PATH.
    """
    found = shutil.which("review-surface")
    if not found:
        return Check("review-surface on PATH", False,
                     "not found — the surface bridge disables itself silently "
                     "without it: no pages open, no annotations come back. "
                     "Link dist/cli.mjs into a directory on PATH.")
    # Found is not the same as runs: the tool is a node script, and a PATH
    # with the shim on it but not `node` passes `which` and exits 127 on use.
    try:
        proc = subprocess.run([found, "--help"], capture_output=True, text=True,
                              timeout=5)
    except Exception as e:
        return Check("review-surface on PATH", False,
                     f"{found} does not run: {type(e).__name__}: {e}")
    if proc.returncode != 0:
        lines = [ln for ln in ((proc.stderr or "") + (proc.stdout or "")).splitlines()
                 if ln.strip()]
        return Check("review-surface on PATH", False,
                     f"{found} exits {proc.returncode}"
                     + (f": {lines[-1].strip()}" if lines else ""))
    return Check("review-surface on PATH", True, found)


def check_surface_server() -> Check:
    """Is something answering on the page server's address?

    A reachable server is not proof it is the right one, but an unreachable
    one is proof the loop cannot close: pages are written to disk and never
    become anything a person can open.
    """
    import urllib.error
    import urllib.request

    from . import surface as surface_mod
    url = surface_mod.upstream()
    try:
        urllib.request.urlopen(url, timeout=2).read(1)
        return Check("review-surface server", True, url)
    except urllib.error.HTTPError:
        return Check("review-surface server", True, f"{url} (answering)")
    except Exception as e:
        return Check("review-surface server", False,
                     f"nothing answering at {url} ({type(e).__name__}) — "
                     "start it, or set CADRE_SURFACE_UPSTREAM to where it runs")


def run(data_dir: Path, cfg=None, seed: bool = True, skip_tools: bool = False
        ) -> list[Check]:
    checks = check_nodes(data_dir, cfg, seed=seed)
    checks += check_actions(data_dir)
    from . import rust_board
    if rust_board.enabled(cfg):
        checks += [check_rust_board(), check_rust_actions()]
    else:
        checks.append(check_board(data_dir))
    if not skip_tools:
        checks.append(check_claude(cfg))
        checks.append(check_surface_cli())
        checks.append(check_surface_server())
    return checks


def render(checks: list[Check]) -> str:
    width = max(len(c.name) for c in checks)
    lines = [f"{'PASS' if c.ok else 'FAIL'}  {c.name:<{width}}  {c.detail}"
             for c in checks]
    failed = [c for c in checks if not c.ok]
    lines.append("")
    lines.append(f"{len(checks) - len(failed)}/{len(checks)} passed"
                 + ("" if not failed
                    else " — engine-only is NOT safe to run: "
                         + ", ".join(c.name for c in failed)))
    return "\n".join(lines)


def main(argv=None) -> int:
    import argparse

    from . import config as config_mod

    ap = argparse.ArgumentParser(
        description="check that a deployment is ready for CADRE_ENGINE=only")
    ap.add_argument("--config", default=os.environ.get("CADRE_CONFIG"))
    ap.add_argument("--data-dir", default=os.environ.get("CADRE_DATA_DIR"))
    ap.add_argument("--no-seed", action="store_true",
                    help="check the registry as it stands; do not run the seeds")
    ap.add_argument("--skip-tools", action="store_true",
                    help="skip the claude/surface checks (CI without credentials)")
    ap.add_argument("--no-server", action="store_true",
                    help="skip the page-server check (an install that has not "
                         "started the server yet: `pipeline.py up` starts it)")
    # accepted and ignored: there is no gh check any more, and older install
    # scripts still pass it
    ap.add_argument("--no-gh", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    cfg = None
    if args.data_dir:
        data_dir = Path(os.path.expanduser(args.data_dir))
    else:
        cfg = config_mod.load(args.config)
        data_dir = cfg.data_dir
    checks = run(data_dir, cfg, seed=not args.no_seed, skip_tools=args.skip_tools)
    skipped = {"review-surface server"} if args.no_server else set()
    checks = [c for c in checks if c.name not in skipped]
    if args.json:
        print(json.dumps([{"check": c.name, "ok": c.ok, "detail": c.detail}
                          for c in checks], indent=2))
    else:
        print(render(checks))
    return 0 if all(c.ok for c in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
