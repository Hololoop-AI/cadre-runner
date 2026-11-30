# Switching a deployment's runner onto the Rust board — green's runbook

Rehearsed on amber on 28 Nov 2026 (the steps below, with amber's names, in
this order). Placeholders stand for the machine's own paths and names (this
repo carries no deployment's details); the operator's exact copy for green
sits beside the instance list, in `~/.config/cadre/`. Green and blue switch only with the driver, green first. The
Python board (`board.db`) stays as the rollback until blue has moved
(decided in the Rust action engine dialogue, design round 2).

What changes: the runner stops opening `board.db` and the Python engine stops
running. The runner reads and writes a Rust board (`blackboard serve`, with
the action engine on), the board's engine fires the runner's native actions
(`config/rust-board/*.json`), and the runner takes the agent runs they queue.
The setting is `[runner] board = "rust"` (runnerlib/rust_board.py).

## Before the switch

1. **Green runs part 2.** Green's checkout
   (`~/Projects/cadre/cadre-runner-shared/.worktrees/green`) was detached at
   main `1525c17` on 28 Nov, the commit `trial/rust-board-amber` starts from
   (the instance list still names branch `trial/track-a-on-green`, which is
   elsewhere). Check the part-2 commits out there, for example
   `git -C .worktrees/green checkout --detach trial/rust-board-amber` (this
   also brings the hitl silent-copy commits on that branch; they do nothing
   unless a hitl server runs beside the board). Or merge to main first and
   move green to main: the driver's call.
2. **The engine build of `blackboard`.** The action-engine build (blackboard
   PR #3, `feat/action-engine` at `f8bb105` or later) copied to
   `~/.local/cadre-green-bin/blackboard`, as amber has it in
   `~/.local/cadre-amber-bin/`. The machine's own `blackboard` on PATH has no
   engine (`actions` answers 404 no_actions). A large board also needs the
   build to answer `GET /v1/events?newest=` (blackboard
   `feat/read-newest-page`): without it the fleet's Blackboard screen reads
   every event, and shows an empty board when that takes over 5 seconds.
3. **Green gets its own board socket.** Green's units have no
   `BLACKBOARD_SOCKET` today, so the runner would default to
   `$XDG_RUNTIME_DIR/qadre/blackboard.sock`: the machine's live board, which
   has no engine. Green uses `/run/user/1000/qadre/green/blackboard.sock`.
   Learn on green moves with it: its study asks and answers go to green's
   board, not the machine's (driver's call to confirm; amber does the same).
4. **No turn is running.** `python3 -c "import json;r=json.load(open('$HOME/.local/state/cadre-green/registry.json'));print({k:list(v.get('active_runs') or {}) for k,v in r['tasks'].items() if v.get('active_runs')})"`
   prints `{}`. A turn still running finishes into a runner that is stopped,
   and its reap is lost.
5. **Nobody submits work during the switch** (about a minute): a `pipeline.py
   task` run while the daemon is stopped still writes `board.db`, after the
   import read it.

## The switch

On the deployment's machine, as its user. `G=~/.local/state/cadre-green`,
`B=~/.local/cadre-green-bin/blackboard`,
`SOCK=/run/user/1000/qadre/green/blackboard.sock`,
`R=~/Projects/cadre/cadre-runner-shared/.worktrees/green`.

Green's units are transient (`systemd-run`): `systemctl stop` removes them,
so each is started again with `systemd-run` and every property it had. The
commands below are green's units as they were on 28 Nov plus
`BLACKBOARD_SOCKET`.

```sh
# 1. Stop the runner and the fleet server (the page server keeps running).
systemctl --user stop cadre-green-daemon cadre-green-statusd

# 2. Carry the Python board onto a new Rust board file, and check it.
$B import $G/board.db --db $G/blackboard-rust.db
$B import $G/board.db --db $G/blackboard-rust.db --check
#    must print `check: identical` and `written_since: 0`.
#    A dry run on a snapshot of green's board (28 Nov, 51,313 events) carried
#    identically in 2 seconds: 51,313 events, 25,653 firings, 24 cursors.

# 3. Serve it, with the engine on.
mkdir -p /run/user/1000/qadre/green
systemd-run --user --unit=cadre-green-board \
  --description="Green: its own Rust board (blackboard serve, engine on)" \
  -p TimeoutStopFailureMode=abort \
  -E BLACKBOARD_SOCKET=$SOCK \
  $B serve --db $G/blackboard-rust.db --socket $SOCK
BLACKBOARD_SOCKET=$SOCK $B          # reachable: yes, head_seq: 51313

# 4. Install the runner's native actions, starting at the board's head.
cd $R && BLACKBOARD_SOCKET=$SOCK $B actions install config/rust-board/*.json --start head
#    installed and added: the 9 actions of actions-dialogue, -eval, -handoff.

# 5. Turn the setting on: add under [runner] in ~/.config/cadre/green.toml
#      board = "rust"

# 6. Check, as the daemon will.
cd $R && CADRE_CONFIG=~/.config/cadre/green.toml BLACKBOARD_SOCKET=$SOCK \
  CADRE_SURFACE_UPSTREAM=http://127.0.0.1:4390 PATH=~/.local/cadre-green-bin:$PATH \
  python3 -c "from runnerlib import config, preflight; cfg=config.load('$HOME/.config/cadre/green.toml'); print(preflight.render(preflight.run(cfg.data_dir, cfg, seed=False)))"
#    every row PASS, including `board writable  Rust board at …` and
#    `board actions  saved on the board: …`.

# 7. Start the runner and the fleet server again, now with the socket.
ENV=(-E CADRE_CONFIG=/home/dev/.config/cadre/green.toml
     -E CADRE_SURFACE_UPSTREAM=http://127.0.0.1:4390 -E REVIEW_SURFACE_PORT=4390
     -E REVIEW_SURFACE_STATE_DIR=/home/dev/.review-surface-green -E REVIEW_SURFACE_NO_OPEN=1
     -E "REVIEW_SURFACE_ALLOWED_HOSTS=100.64.0.x box-1.example.ts.net box-1"
     -E BLACKBOARD_SOCKET=$SOCK
     -E "PATH=/home/dev/.cargo/bin:/home/dev/.local/cadre-green-bin:/home/dev/.local/bin:/usr/local/bin:/usr/bin:/bin")
systemd-run --user --unit=cadre-green-daemon -p Restart=on-failure \
  -p TimeoutStopFailureMode=abort -p WorkingDirectory=$R "${ENV[@]}" \
  /home/dev/.config/cadre/run-green-daemon.sh
systemd-run --user --unit=cadre-green-statusd -p Restart=on-failure \
  -p TimeoutStopFailureMode=abort -p WorkingDirectory=$R "${ENV[@]}" \
  /usr/bin/python3 $R/statusd.py
systemctl --user is-active cadre-green-board cadre-green-surface cadre-green-statusd cadre-green-daemon
```

Run `systemd-run` from a plain shell, not from inside a Cadre turn: it does
not pass the caller's environment, but a turn's `CADRE_*` variables in your
own shell would still tag a manual `pipeline.py task` with the turn's
session.

## Prove it

One dialogue on green: ask, a note with Continue, an approve handed to a
node. Then:

```sh
BLACKBOARD_SOCKET=$SOCK $B firings --limit 10   # task-requested, page-notes-resume-the-agent,
                                                # page-handed-to-an-agent: outcome fired
BLACKBOARD_SOCKET=$SOCK $B runs                 # each run: state accepted, consumer cadre-runner
journalctl --user -u cadre-green-daemon --since -10min | grep -i 'error'   # nothing
python3 -c "import sqlite3;print(sqlite3.connect('file:$G/board.db?mode=ro',uri=True).execute('select max(seq) from events').fetchone())"
#    board.db's last seq is the one the import carried: nothing writes it now.
```

On the Rust board each run shows as: the trigger (an ask `command`, or a page
`answer` on `hitl/annotations/<page id>`), the firing that queued the run,
and the runner's `started` and `finished` signals on the trigger's route with
`causal_parent` = the trigger.

## Roll back

Until blue has moved, `board.db` is the rollback, unchanged since step 2:

```sh
systemctl --user stop cadre-green-daemon cadre-green-statusd
# remove `board = "rust"` from ~/.config/cadre/green.toml
# start both units again with the step 7 commands (BLACKBOARD_SOCKET may stay)
```

What the Rust board recorded after the switch does not go back into
`board.db`: dialogues started after the switch keep their pages and registry
records, but a Continue on one of them after the rollback is a Python-board
event the Python engine has no history for (it starts the turn as usual).

## What is not moved

- `evals/judge_*.py --board` still write a Python board file: the eval harness
  runs them against its own data dir, not the daemon.
- The native `eval-requested` action runs `python3 evals/run_fixture.py` from
  the board's working directory; nothing writes an eval command today. An eval
  judge run reaching the runner has no task, so the runner refuses it and
  writes a `failed` signal on its route.
