"""Bug reports: a note about something wrong in Cadre itself becomes a card on
the board's owner's board (Dev, on a usual install), whatever screen it was
sent from. "Add to backlog" leaves the card in Backlog for later; "Start fixing"
starts a session on it straight away, which moves the card to the working
column (runnerlib.tasks.submit_task with card=).

The card carries where the report came from, quietly, under the person's own
words: the screen's address, the cadre and tab, and the window's size. A
report from a review page (once review pages can send them) adds the element
it is on. A picture of the screen, taken in the browser without the report panel,
is kept beside the board (`<data_dir>/bugs/<card>.jpg`) and named on the card;
the session a "Fix now" starts is told where the file is. A report from a review
page keeps a copy of that page as it was (`<data_dir>/bugs/<card>-page.html`,
reading its pictures from where the page keeps them), since review pages are
rewritten round after round.
"""

from __future__ import annotations

import base64
import binascii
import re
import threading
from pathlib import Path
from typing import Callable

from . import kanban as kanban_mod

ACTIONS = ("backlog", "fix")
TITLE_MAX = 80
WHERE_FIELDS = ("cadre", "tab", "screen", "width", "height", "element", "page")
# a picture arrives as a data: URL, a JPEG or PNG of at most this many bytes
PICTURE_MAX = 3 * 1024 * 1024
PICTURE_DIR = "bugs"
# what all kept pictures and page copies together should take. Past it, room is made by clearing
# what was kept for reports that are done or gone, oldest first; a new report always keeps what
# it was sent with
KEPT_MAX = 500 * 1024 * 1024
# the largest review page copied
PAGE_COPY_MAX = 4 * 1024 * 1024
_PICTURE = re.compile(r"data:image/(jpeg|png);base64,([A-Za-z0-9+/=\s]+)")
_PICTURE_NAME = re.compile(r"[0-9a-f]{6}\.(?:jpg|png)")


def picture_bytes(data_url: str) -> tuple[bytes, str]:
    """(bytes, ".jpg" | ".png") from a picture's data: URL. Raises ValueError
    for anything that is not a JPEG or PNG under PICTURE_MAX."""
    m = _PICTURE.fullmatch(str(data_url or "").strip())
    if not m:
        raise ValueError("a bug report's picture must be a JPEG or PNG data: URL")
    try:
        raw = base64.b64decode(m.group(2), validate=False)
    except (binascii.Error, ValueError):
        raise ValueError("a bug report's picture could not be read") from None
    if len(raw) > PICTURE_MAX:
        raise ValueError("a bug report's picture is larger than 3 MB")
    ext = ".jpg" if m.group(1) == "jpeg" else ".png"
    magic = b"\xff\xd8" if ext == ".jpg" else b"\x89PNG"
    if not raw.startswith(magic):
        raise ValueError("a bug report's picture is not the image it says it is")
    return raw, ext


def picture_path(data_dir, name: str) -> Path | None:
    """The kept picture called `name` (`<card>.jpg`), or None for any other name."""
    if not _PICTURE_NAME.fullmatch(str(name or "")):
        return None
    path = Path(data_dir) / PICTURE_DIR / name
    return path if path.is_file() else None


def _clean(value) -> str:
    return " ".join(str(value or "").split())[:300]


def card_text(text: str, where: dict) -> tuple[str, str]:
    """(title, note) for a report: the first line of the words as the title,
    the whole of them as the note, then one provenance block."""
    words = str(text or "").strip()
    first = words.splitlines()[0].strip() if words else ""
    title = first if len(first) <= TITLE_MAX else first[: TITLE_MAX - 1].rstrip() + "…"
    w = {k: _clean(where.get(k)) for k in WHERE_FIELDS}
    origin = " · ".join(p for p in (w["cadre"] and f"from {w['cadre']}", "bug report") if p)
    lines = [origin]
    if w["tab"]:
        lines.append(f"tab: {w['tab']}")
    if w["screen"]:
        lines.append(f"screen: {w['screen']}")
    if w["page"]:
        lines.append(f"page: {w['page']}")
    if w["element"]:
        lines.append(f"element: {w['element']}")
    if w["width"] and w["height"]:
        lines.append(f"window: {w['width']}×{w['height']}")
    return title, words + "\n\n— " + "\n".join(lines)


def _kept_bytes(data_dir) -> int:
    """How much the kept pictures and page copies take now."""
    folder = Path(data_dir) / PICTURE_DIR
    try:
        return sum(f.stat().st_size for f in folder.iterdir() if f.is_file())
    except OSError:
        return 0


def _make_room(data_dir, need: int) -> None:
    """Keep what is kept beside the board under KEPT_MAX, with room for `need` more bytes: clear
    the pictures and page copies of reports that are done or no longer on the board, oldest
    first. What belongs to a report still open is never cleared, even past the ceiling."""
    folder = Path(data_dir) / PICTURE_DIR
    if not folder.is_dir() or _kept_bytes(data_dir) + need <= KEPT_MAX:
        return
    cards = {c["id"]: c.get("column") for c in kanban_mod.load(data_dir).get("cards") or []}
    finished = [f for f in folder.iterdir() if f.is_file() and cards.get(f.name[:6], "done") == "done"]
    total = _kept_bytes(data_dir)
    for f in sorted(finished, key=lambda f: f.stat().st_mtime):
        if total + need <= KEPT_MAX:
            break
        total -= f.stat().st_size
        f.unlink(missing_ok=True)


def page_copy(page_file, dest: Path) -> Path | None:
    """Copy a review page's HTML to `dest` as it is now, with a <base> so its
    pictures and other files still load from beside the original. None when
    there is no such page."""
    src = Path(str(page_file or ""))
    if not src.is_absolute() or src.suffix.lower() not in (".html", ".htm") or not src.is_file():
        return None
    if src.stat().st_size > PAGE_COPY_MAX:
        return None
    html = src.read_text(encoding="utf-8", errors="replace")
    base = f'<base href="{src.parent.as_uri()}/">'
    m = re.search(r"<head[^>]*>", html, re.I)
    html = html[:m.end()] + base + html[m.end():] if m else base + html
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(html, encoding="utf-8")
    return dest


def _page_bytes(page_file) -> int:
    """How much a copy of `page_file` would keep: its size, or 0 when none would be made."""
    try:
        size = Path(str(page_file or "")).stat().st_size
    except OSError:
        return 0
    return size if size <= PAGE_COPY_MAX else 0


# reports arrive on a threading server: one at a time makes room and writes, so two cannot both
# count the same free space
_KEEP_LOCK = threading.Lock()


def report(data_dir, text: str, action: str, where: dict,
           start: Callable[[str, str], str] | None = None, picture: str = "",
           page_file: str = "") -> dict:
    """File a report: {card, column, task, start_failed, notice}. `start(task_text, card_id)`
    starts the session for "fix" and returns its task id. `picture`, when
    given, is the screen as a data: URL; it is kept beside the board.
    `page_file`, a review page the report is about (the caller has checked it
    is one), is copied beside the board as it is now. Raises
    ValueError for empty words, an unknown action or a picture that is not one,
    before anything is written."""
    if action not in ACTIONS:
        raise ValueError(f"unknown bug report action {action!r}")
    if not str(text or "").strip():
        raise ValueError("a bug report needs a few words about what is wrong")
    shot = picture_bytes(picture) if picture else None
    title, note = card_text(text, where)
    with _KEEP_LOCK:
        _make_room(data_dir, (len(shot[0]) if shot else 0) + (_page_bytes(page_file) if page_file else 0))
        _, card = kanban_mod.apply(data_dir, "add", title=title, note=note, column="backlog")
        kept = copied = None
        # what the reporter sent goes with the report, or the report is not filed: a picture that
        # cannot be kept (a full disk) takes its card back out and says why
        try:
            if shot:
                kept = Path(data_dir) / PICTURE_DIR / (card["id"] + shot[1])
                kept.parent.mkdir(parents=True, exist_ok=True)
                kept.write_bytes(shot[0])
                note += f"\npicture: /{PICTURE_DIR}/{kept.name}"
            if page_file:
                copied = page_copy(page_file, Path(data_dir) / PICTURE_DIR / f"{card['id']}-page.html")
                if copied:
                    note += f"\npage copy: {copied}"
        except OSError as e:
            for f in (kept, copied):
                if f is not None:
                    f.unlink(missing_ok=True)
            kanban_mod.apply(data_dir, "remove", card=card["id"])
            raise ValueError(f"the report's picture could not be kept ({e.strerror or e}); nothing was filed") from None
        if kept or copied:
            kanban_mod.apply(data_dir, "edit", card=card["id"], note=note)
    out = {"card": card["id"], "column": "backlog", "task": "", "start_failed": False,
           "notice": f"Bug report added to the Backlog: “{card['title']}”."}
    if action == "fix" and start is not None:
        brief = ("A bug report, sent from Cadre's own screens. Fix it, then say on your page "
                 "what was wrong and what you changed.\n\n" + note
                 + (f"\n\nThe picture of the screen as it was sent is the file {kept}; look at it."
                    if kept else "")
                 + (f"\n\nThe review page as it was when this was reported is the file {copied}: open it "
                    "in a browser at the window size above to see what was reported, and the element named."
                    if copied else ""))
        try:
            out["task"] = start(brief, card["id"])
            out["column"] = "doing"
            out["notice"] = (f"A new session was started for this report: “{card['title']}”. "
                             "You will be notified when the agent is back with a review page.")
        except Exception as e:  # noqa: BLE001 - the card stays; only the start failed
            out["start_failed"] = True
            out["notice"] = (f"Bug report added to the Backlog: “{card['title']}”, "
                             f"but the session did not start: {e}")
    return out
