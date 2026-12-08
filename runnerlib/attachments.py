"""Files attached to New work: kept beside the runner's data, and named in the
ask so the agent opens them.

The New work dialog sends each file as a form field `file`, a JSON object
{"name": ..., "data": "data:<type>;base64,..."} (statusd._new_task). They are
written under <data>/attachments/<one folder per ask>/ with their own names
made safe, and the ask gets a short list of their paths at its end. Any kind of
file is taken; only the sizes are bounded.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import secrets
import shutil
import time
from pathlib import Path

ATTACH_DIR = "attachments"
FILE_MAX = 10 * 1024 * 1024
TOTAL_MAX = 20 * 1024 * 1024
FILES_MAX = 10
# what the form post may weigh with them: base64 is 4/3 of the bytes, and url-encoding
# its + / = and the JSON around it adds a little more
POST_MAX = TOTAL_MAX * 3 // 2 + 1024 * 1024

_DATA_URL = re.compile(r"data:([\w.+/-]*)(?:;[\w=.+-]+)*;base64,(.*)", re.DOTALL)


def safe_name(name: str) -> str:
    """A file name that stays inside its folder: no path, no leading dot, no odd characters."""
    base = Path(str(name or "").replace("\\", "/")).name
    base = re.sub(r"[^\w.\- ()]+", "_", base).strip(" .")
    # at most 120 bytes, cut on a whole character: a file system allows 255 bytes, not letters
    base = base.encode("utf-8")[:120].decode("utf-8", "ignore").strip(" .")
    return base or "file"


def decode(fields: list[str]) -> list[tuple[str, bytes]]:
    """[(safe name, bytes)] from the form's `file` fields. Raises ValueError for
    one that cannot be read, or sizes past the limits, before anything is written."""
    files: list[tuple[str, bytes]] = []
    if len(fields) > FILES_MAX:
        raise ValueError(f"at most {FILES_MAX} files can be attached")
    total = 0
    for field in fields:
        try:
            item = json.loads(field)
            name, data = str(item.get("name") or ""), str(item.get("data") or "")
        except (ValueError, AttributeError):
            raise ValueError("an attached file could not be read") from None
        m = _DATA_URL.fullmatch(data.strip())
        if not m:
            raise ValueError(f"the attached file {safe_name(name)} could not be read")
        try:
            raw = base64.b64decode(re.sub(r"\s+", "", m.group(2)), validate=True)
        except (binascii.Error, ValueError):
            raise ValueError(f"the attached file {safe_name(name)} could not be read") from None
        if len(raw) > FILE_MAX:
            raise ValueError(f"{safe_name(name)} is larger than {FILE_MAX // (1024 * 1024)} MB")
        total += len(raw)
        if total > TOTAL_MAX:
            raise ValueError(f"the attached files come to more than {TOTAL_MAX // (1024 * 1024)} MB")
        files.append((safe_name(name), raw))
    return files


def keep(data_dir, files: list[tuple[str, bytes]]) -> list[Path]:
    """Write `files` into a new folder of their own; their paths, in order. Two files
    with one name are kept apart. A write that fails removes the folder and raises OSError."""
    if not files:
        return []
    folder = Path(data_dir) / ATTACH_DIR / f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    folder.mkdir(parents=True, exist_ok=False)
    paths: list[Path] = []
    try:
        for name, raw in files:
            path = folder / name
            n = 1
            while path.exists():
                n += 1
                path = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
            path.write_bytes(raw)
            paths.append(path)
    except OSError:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return paths


def drop(paths: list[Path]) -> None:
    """Remove the folder `keep` made, when the ask they belonged to was not taken."""
    if paths:
        shutil.rmtree(paths[0].parent, ignore_errors=True)


def with_files(text: str, paths: list[Path]) -> str:
    """The ask with its attached files named at the end, for the agent to open."""
    if not paths:
        return text
    listed = "\n".join(f"- {p}" for p in paths)
    return f"{text}\n\nFiles attached to this ask (open and read them):\n{listed}"
