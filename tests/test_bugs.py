"""Bug reports (runnerlib/bugs.py, POST /bugs): a note about something wrong in
Cadre becomes a card on the board, in Backlog, or in Doing with a session."""

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from runnerlib import bugs, kanban


WHERE = {"cadre": "Kitchen", "tab": "Home", "screen": "/c/kitchen", "width": "390", "height": "844"}


def test_a_report_to_the_backlog_is_a_card_with_the_words_and_where_they_came_from(tmp_path):
    done = bugs.report(tmp_path, "Start button hidden under the bar\nOn a phone, in Chrome.", "backlog", WHERE)
    (card,) = kanban.load(tmp_path)["cards"]
    assert done["card"] == card["id"] and done["column"] == "backlog" and done["task"] == ""
    assert card["column"] == "backlog"
    assert card["title"] == "Start button hidden under the bar"
    assert card["note"].startswith("Start button hidden under the bar\nOn a phone, in Chrome.")
    assert "from Kitchen · bug report" in card["note"]
    assert "screen: /c/kitchen" in card["note"] and "window: 390×844" in card["note"]


def test_fix_now_starts_a_session_on_the_card(tmp_path):
    started = []

    def start(text, card):
        started.append((text, card))
        return "task-fix-1"

    done = bugs.report(tmp_path, "Undo bar restarts", "fix", WHERE, start)
    (card,) = kanban.load(tmp_path)["cards"]
    assert started and started[0][1] == card["id"]
    assert "Undo bar restarts" in started[0][0] and "Fix it" in started[0][0]
    assert done == {**done, "task": "task-fix-1", "column": "doing"}


def test_a_session_that_will_not_start_leaves_the_card_in_the_backlog_and_says_so(tmp_path):
    def start(text, card):
        raise RuntimeError("no runner")

    done = bugs.report(tmp_path, "Broken", "fix", WHERE, start)
    assert done["column"] == "backlog" and "did not start: no runner" in done["notice"]
    assert done["start_failed"] is True
    assert len(kanban.load(tmp_path)["cards"]) == 1


def test_a_report_needs_words_and_a_known_action(tmp_path):
    with pytest.raises(ValueError):
        bugs.report(tmp_path, "   ", "backlog", WHERE)
    with pytest.raises(ValueError):
        bugs.report(tmp_path, "Broken", "later", WHERE)
    assert kanban.load(tmp_path)["cards"] == []


def test_a_long_first_line_is_cut_for_the_title_and_kept_whole_in_the_note(tmp_path):
    words = "x" * 200
    bugs.report(tmp_path, words, "backlog", {})
    (card,) = kanban.load(tmp_path)["cards"]
    assert len(card["title"]) <= bugs.TITLE_MAX and card["title"].endswith("…")
    assert card["note"].startswith(words)


@pytest.fixture
def server(monkeypatch, tmp_path):
    import statusd
    monkeypatch.setattr(statusd, "DATA_DIR", tmp_path)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), statusd.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", tmp_path
    srv.shutdown()
    srv.server_close()


def _post(url, fields):
    req = urllib.request.Request(url + "/bugs", data=urllib.parse.urlencode(fields).encode(),
                                 method="POST", headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def test_the_page_server_files_a_report_and_lands_on_the_owner_s_board(server):
    url, tmp = server
    kanban.own(tmp, "dev")
    landed = _post(url, {"text": "Menu covers the page", "action": "backlog", **WHERE})
    assert landed["location"].startswith("/c/dev/kanban?notice=")
    assert "Backlog" in landed["notice"]
    (card,) = kanban.load(tmp)["cards"]
    assert card["column"] == "backlog" and "from Kitchen" in card["note"]
    refused = _post(url, {"text": "", "action": "backlog"})
    assert "Refused" in refused["notice"] and refused["refused"] is True


# the smallest real JPEG header the check looks for, and a PNG one
JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64


def _data_url(raw, kind="jpeg"):
    import base64
    return f"data:image/{kind};base64," + base64.b64encode(raw).decode()


def test_a_picture_is_kept_beside_the_board_named_on_the_card_and_given_to_the_fix_session(tmp_path):
    briefs = []
    done = bugs.report(tmp_path, "Tiles overlap", "fix", WHERE, lambda text, card: briefs.append(text) or "t-1",
                       picture=_data_url(JPEG))
    kept = tmp_path / "bugs" / f"{done['card']}.jpg"
    assert kept.read_bytes() == JPEG
    (card,) = kanban.load(tmp_path)["cards"]
    assert card["note"].endswith(f"picture: /bugs/{done['card']}.jpg")
    assert str(kept) in briefs[0]
    assert bugs.picture_path(tmp_path, f"{done['card']}.jpg") == kept


def test_a_picture_that_is_not_one_is_refused_before_anything_is_written(tmp_path):
    for bad in ("data:text/html;base64,PGgxPg==", _data_url(b"GIF89a" + b"\0" * 10), _data_url(JPEG, "png"), "nonsense"):
        with pytest.raises(ValueError):
            bugs.report(tmp_path, "Tiles overlap", "backlog", WHERE, picture=bad)
    assert kanban.load(tmp_path)["cards"] == []
    assert not (tmp_path / "bugs").exists()


def test_only_a_kept_picture_s_own_name_is_served(tmp_path):
    (tmp_path / "bugs").mkdir()
    (tmp_path / "bugs" / "abc123.png").write_bytes(PNG)
    assert bugs.picture_path(tmp_path, "abc123.png") == tmp_path / "bugs" / "abc123.png"
    for name in ("../kanban.json", "abc123.png/..", "ABC123.png", "abc123.gif", "missin.jpg", ""):
        assert bugs.picture_path(tmp_path, name) is None


def test_the_page_server_takes_a_report_with_its_picture_and_serves_the_picture_back(server):
    url, tmp = server
    kanban.own(tmp, "dev")
    big = JPEG + b"\0" * 200_000  # far past the 64 KB a form may usually be
    landed = _post(url, {"text": "Menu covers the page", "action": "backlog", "picture": _data_url(big), **WHERE})
    assert "Backlog" in landed["notice"]
    (card,) = kanban.load(tmp)["cards"]
    with urllib.request.urlopen(f"{url}/bugs/{card['id']}.jpg", timeout=5) as r:
        assert r.headers["Content-Type"] == "image/jpeg" and r.read() == big
    with pytest.raises(urllib.error.HTTPError) as missing:
        urllib.request.urlopen(f"{url}/bugs/..%2Fkanban.json", timeout=5)
    assert missing.value.code == 404


def test_a_report_from_a_review_page_names_the_page_file_and_the_element(tmp_path):
    where = {"tab": "review page", "screen": "/view/k1", "width": "1280", "height": "800",
             "page": "/home/dev/pages/costs.html", "element": "<td> “42” under “Costs” (table > tr > td)"}
    bugs.report(tmp_path, "Total is wrong", "backlog", where)
    (card,) = kanban.load(tmp_path)["cards"]
    assert "page: /home/dev/pages/costs.html" in card["note"]
    assert "element: <td> “42” under “Costs” (table > tr > td)" in card["note"]


def test_a_review_page_is_copied_as_it_was_with_its_pictures_still_reachable(tmp_path):
    pages = tmp_path / "pages"
    pages.mkdir()
    (pages / "costs.html").write_text("<!doctype html><html><head><title>Costs</title></head>"
                                      "<body><img src='costs-media/a.png'></body></html>")
    briefs = []
    done = bugs.report(tmp_path, "Total is wrong", "fix", {**WHERE, "page": str(pages / "costs.html")},
                       lambda text, card: briefs.append(text) or "t-1", page_file=str(pages / "costs.html"))
    copy = tmp_path / "bugs" / f"{done['card']}-page.html"
    (pages / "costs.html").write_text("rewritten next round")
    html = copy.read_text()
    assert "<head><base href=\"" + pages.as_uri() + "/\">" in html and "costs-media/a.png" in html
    (card,) = kanban.load(tmp_path)["cards"]
    assert f"page copy: {copy}" in card["note"] and str(copy) in briefs[0]
    assert bugs.page_copy(str(pages / "missing.html"), tmp_path / "x.html") is None
    assert bugs.page_copy("relative.html", tmp_path / "x.html") is None


def test_the_server_copies_only_the_page_a_session_shows_never_a_file_the_client_names(server, monkeypatch, tmp_path):
    import statusd
    url, tmp = server
    kanban.own(tmp, "dev")
    page = tmp / "shown.html"
    page.write_text("<html><head></head><body>shown</body></html>")
    state = tmp / "surface-state"
    state.mkdir()
    (state / "state.json").write_text(json.dumps({"sessions": {"k1": {"key": "k1", "file": str(page)}}}))
    monkeypatch.setattr(statusd, "surface_state_dir", lambda: state)
    _post(url, {"text": "From the page", "action": "backlog", "page_key": "k1", "page": "/etc/passwd", **WHERE})
    _post(url, {"text": "Unknown page", "action": "backlog", "page_key": "nope", "page": "/etc/passwd", **WHERE})
    first, second = kanban.load(tmp)["cards"]
    assert f"page: {page}" in first["note"] and "page copy: " in first["note"]
    assert "/etc/passwd" not in first["note"] + second["note"]
    assert "page copy" not in second["note"]


def test_the_server_answers_with_the_card_and_its_column_as_data_not_only_words(server):
    url, tmp = server
    kanban.own(tmp, "dev")
    # a title that looks like the words a reader of the notice would look for
    landed = _post(url, {"text": "Totals wrong (card 000000) and the session started", "action": "backlog", **WHERE})
    (card,) = kanban.load(tmp)["cards"]
    assert landed["card"] == card["id"] and landed["column"] == "backlog"


def test_past_the_storage_ceiling_room_is_made_from_finished_reports_and_the_new_one_keeps_its_picture(tmp_path, monkeypatch):
    import os
    first = bugs.report(tmp_path, "Old and fixed", "backlog", WHERE, picture=_data_url(JPEG))
    open_one = bugs.report(tmp_path, "Old and still open", "backlog", WHERE, picture=_data_url(JPEG))
    kanban.apply(tmp_path, "move", card=first["card"], column="done")
    for i, d in enumerate((first, open_one)):
        os.utime(tmp_path / "bugs" / f"{d['card']}.jpg", (1000 + i, 1000 + i))
    monkeypatch.setattr(bugs, "KEPT_MAX", 2 * len(JPEG))  # full: one more picture does not fit
    new = bugs.report(tmp_path, "New", "backlog", WHERE, picture=_data_url(JPEG))
    assert (tmp_path / "bugs" / f"{new['card']}.jpg").exists(), "the new report keeps its picture"
    assert not (tmp_path / "bugs" / f"{first['card']}.jpg").exists(), "the done report's picture made room"
    assert (tmp_path / "bugs" / f"{open_one['card']}.jpg").exists(), "an open report's picture is never cleared"


def test_room_is_made_for_the_page_copy_as_well_as_the_picture(tmp_path, monkeypatch):
    import os
    page = tmp_path / "pages" / "plan.html"
    page.parent.mkdir()
    page.write_text("<html><head></head><body>" + "x" * 5000 + "</body></html>")
    data = tmp_path / "data"
    old = bugs.report(data, "Old and fixed", "backlog", WHERE, picture=_data_url(JPEG))
    kanban.apply(data, "move", card=old["card"], column="done")
    os.utime(data / "bugs" / f"{old['card']}.jpg", (1000, 1000))
    # the picture alone would fit beside the old one; with the page copy it does not
    monkeypatch.setattr(bugs, "KEPT_MAX", 2 * len(JPEG) + 100)
    new = bugs.report(data, "New", "backlog", WHERE, picture=_data_url(JPEG), page_file=str(page))
    assert (data / "bugs" / f"{new['card']}-page.html").exists()
    assert not (data / "bugs" / f"{old['card']}.jpg").exists(), "the done report's picture made room for both"


def test_a_picture_that_cannot_be_kept_files_nothing_and_says_so(tmp_path, monkeypatch):
    from pathlib import Path

    def full(self, data):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(Path, "write_bytes", full)
    with pytest.raises(ValueError, match="could not be kept"):
        bugs.report(tmp_path, "Tiles overlap", "backlog", WHERE, picture=_data_url(JPEG))
    assert kanban.load(tmp_path)["cards"] == []


def test_a_negative_length_is_refused_rather_than_read_forever(server):
    url, _ = server
    req = urllib.request.Request(url + "/bugs", data=b"", method="POST", headers={"Content-Length": "-1"})
    with pytest.raises(urllib.error.HTTPError) as refused:
        urllib.request.urlopen(req, timeout=5)
    assert refused.value.code == 400
