"""Pages over the socket: asked for by the avatar only, answered even while a card is open."""

from __future__ import annotations

import json
import socket

from abel_core import pages

from test_ipc import ADD_NOTE
from test_settings_ipc import world  # noqa: F401  (the fixture)


def test_a_page_is_sent_when_asked_for(world) -> None:  # noqa: F811
    w = world()
    w.her.send({"type": "page_get", "page": "privacy"})
    page = w.her.until("page")
    assert page["page"] == "privacy" and any(f["id"] == "deny.paths" for b in page["blocks"] for f in b["fields"])
    for name in pages.PAGES:
        w.her.send({"type": "page_get", "page": name})
        assert w.her.until("page")["page"] == name


def test_an_unknown_page_and_a_bad_request_are_refused(world) -> None:  # noqa: F811
    w = world()
    w.her.send({"type": "page_get", "page": "../../etc"})
    assert w.her.until("error")["code"] == "unknown_page"
    w.her.send({"type": "page_get", "page": "log", "filter": "x" * 500})
    assert w.her.until("error")["code"] == "bad_message"
    w.her.send({"type": "page_get", "page": "log", "extra": 1})
    assert w.her.until("error")["code"] == "bad_message"


def test_pages_are_not_given_over_the_notice_socket(world) -> None:  # noqa: F811
    w = world()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(str(w.tmp / "abel-notify.sock"))
        sock.sendall(json.dumps({"type": "page_get", "page": "memory"}).encode() + b"\n")
        answer = json.loads(sock.recv(65536).split(b"\n")[0])
    assert answer["type"] == "error" and "blocks" not in answer


def test_a_page_can_be_read_while_a_card_is_open_and_the_card_stays(world) -> None:  # noqa: F811
    w = world(*ADD_NOTE)
    w.her.send({"type": "user_message", "text": "note that the dentist is on Monday"})
    request = w.her.until("confirm_request")
    w.her.send({"type": "page_get", "page": "about"})
    assert w.her.until("page")["page"] == "about"
    w.her.send({"type": "confirm_response", "id": request["id"], "approved": False})
    assert w.her.until("assistant_message")
    assert w.events("confirm_response")[-1]["approved"] is False


def test_a_hostile_chat_title_arrives_plain_and_cut(world) -> None:  # noqa: F811
    w = world()
    w.store.create("<b>x</b>\x07\x1b[2J" + "y" * 5000, None, [("q", "a")], False)
    w.her.send({"type": "page_get", "page": "chats"})
    rows = [r for b in w.her.until("page")["blocks"] for r in b["rows"]]
    title = next(r["text"] for r in rows if r["text"].startswith("<b>x</b>"))
    assert len(title) <= pages.MAX_TEXT and not any(ord(c) < 0x20 for c in title)


def test_hello_says_protocol_11(world) -> None:  # noqa: F811
    from abel_core.ipc import PROTOCOL

    assert PROTOCOL == 28


def test_a_refused_change_says_which_setting_it_was(world) -> None:  # noqa: F811
    w = world(*ADD_NOTE)
    seen = w.set("dont_ask.add_reminder", True, answer=False)  # a widening change, declined on its card
    assert seen[-1]["code"] == "declined" and seen[-1]["field"] == "dont_ask.add_reminder"
    seen = w.set("voice.volume", "loud")  # not a value of that kind
    assert seen[-1]["type"] == "error" and seen[-1]["field"] == "voice.volume"
    # A change that arrives while another question's card is open is dropped, and says so by name;
    # the quick actions can still be read (reading only), and the card stays.
    w.her.send({"type": "user_message", "text": "note that the dentist is on Monday"})
    request = w.her.until("confirm_request")
    w.her.send({"type": "settings_set", "field": "voice.volume", "value": 0.5})
    dropped = w.her.until("error")
    assert dropped["code"] == "waiting_for_confirmation" and dropped["field"] == "voice.volume"
    w.her.send({"type": "quick_get"})
    assert w.her.until("quick")["items"]
    w.her.send({"type": "complete", "text": "/"})
    assert "field" not in w.her.until("error")  # an error that is not about a setting names none
    w.her.send({"type": "confirm_response", "id": request["id"], "approved": False})
    assert w.her.until("assistant_message")


def test_while_a_page_s_command_waits_on_its_card_other_refusals_carry_no_number(world) -> None:  # noqa: F811
    w = world()
    w.her.send({"type": "teach_new", "title": "Algorithms", "goal": "Pass", "language": "en", "paths": [], "plan": False})
    course = w.her.until("teach")["open"]
    w.her.send({"type": "command", "text": f"/course delete {course['id']}", "ask": 5})
    card = w.her.until("confirm_request")
    w.her.send({"type": "command", "text": "/help"})  # typed meanwhile
    refused = w.her.until("error")
    assert refused["code"] == "waiting_for_confirmation" and "ask" not in refused, "the page's number is for its own answer only"
    w.her.send({"type": "command", "text": "/hub cancel", "ask": 6})
    assert w.her.until("error")["ask"] == 6
    w.her.send({"type": "confirm_response", "id": card["id"], "approved": False})
    assert w.her.until("command_result")["ask"] == 5


# --- the teaching workspace ----------------------------------------------------------------------------


def test_the_workspace_is_described_and_a_course_is_made_from_the_dialog(world) -> None:  # noqa: F811
    w = world()
    w.her.send({"type": "teach_get"})
    empty = w.her.until("teach")
    assert empty["courses"] == [] and empty["open"] is None
    notes = w.home / "notes"
    notes.mkdir(exist_ok=True)
    (notes / "week1.md").write_text("# Sorting\n\n## Merge sort\n\nSplit, sort the halves, merge them.\n")
    w.her.send({"type": "teach_new", "title": "Algorithms", "goal": "Pass the exam", "language": "pt", "paths": [str(notes)], "plan": False})
    made = w.her.until("teach")
    course = made["open"]
    assert course["title"] == "Algorithms" and course["language"] == "pt" and course["files_count"] == 1
    assert course["counted"] == "steps" and course["total"] == 0 and course["draft"] is None and not course["working"]
    assert made["said"].startswith("1 file added") and made["courses"][0]["id"] == course["id"]
    # A command of the workspace is answered, and the workspace follows it.
    w.her.send({"type": "command", "text": "/course close"})
    assert w.her.until("teach")["open"] is None


def test_the_dialog_cannot_reach_a_private_place_and_bad_requests_are_refused(world) -> None:  # noqa: F811
    w = world()
    secret = w.home / ".ssh"
    secret.mkdir(exist_ok=True)
    (secret / "notes.md").write_text("# Keys\n\nnot for a course\n")
    w.her.send({"type": "teach_new", "title": "Keys", "paths": [str(secret)], "plan": False})
    made = w.her.until("teach")
    assert made["open"]["files_count"] == 0 and "left out" in made["said"]
    for bad in ({"type": "teach_new", "title": ""}, {"type": "teach_new", "title": "x", "language": "de"},
                {"type": "teach_new", "title": "x", "paths": ["a"] * 41}, {"type": "teach_get", "extra": 1}):  # fmt: skip
        w.her.send(bad)
        assert w.her.until("error")["code"] == "bad_message"


def test_the_workspace_is_not_given_over_the_notice_socket(world) -> None:  # noqa: F811
    w = world()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(str(w.tmp / "abel-notify.sock"))
        sock.sendall(json.dumps({"type": "teach_new", "title": "x"}).encode() + b"\n")
        answer = json.loads(sock.recv(65536).split(b"\n")[0])
    assert answer["type"] == "error"


def test_the_map_is_sent_a_course_to_a_message_and_only_on_the_main_socket(world) -> None:  # noqa: F811
    from abel_core import ipc

    w = world()
    w.her.send({"type": "map_get"})
    assert (lambda got: (got["of"], got["course"]))(w.her.until("map")) == (0, None)
    w.her.send({"type": "teach_new", "title": "Algorithms", "goal": "Sort things", "paths": [], "plan": False})
    w.her.until("teach")
    w.her.send({"type": "map_get"})
    got = w.her.until("map")
    assert (got["at"], got["of"], got["course"]["title"], got["course"]["steps"]) == (1, 1, "Algorithms", [])
    assert ipc._MapGet in ipc._MAIN_ONLY


def test_a_lesson_runs_over_the_socket_with_its_text_arriving_live(world) -> None:  # noqa: F811
    from abel_core import course_plans, teaching
    from abel_core.courses import Place, Step
    from test_teaching import Scripted

    w = world()
    notes = w.home / "notes"
    notes.mkdir(exist_ok=True)
    (notes / "week1.md").write_text("# Sorting\n\n## Merge sort\n\nSplit, sort the halves, merge them.\n")
    w.her.send({"type": "teach_new", "title": "Algorithms", "goal": "Sort things", "paths": [str(notes)], "plan": False})
    course = w.her.until("teach")["open"]
    agent = w.server.agent
    desk = course_plans.for_agent(agent)
    desk.courses.keep_plan(course["id"], [Step("merge", "Merge sort", "the goal", (), (Place("week1.md", "Merge sort"),))])
    agent.llm = Scripted(["What would you guess merging means?", "Merging takes two sorted halves...", "Explain merge sort."],
                         [{"outcome": "understood", "say": "Exactly.", "records": ["Merge sort splits, sorts and merges."]}])  # fmt: skip
    w.her.send({"type": "command", "text": "/course lesson"})
    piece = w.her.until("teach_piece")
    assert piece["text"] == "What would you guess merging means?" and piece["session"] == 1
    teaching.for_desk(desk).wait()

    def lesson(awaiting: str) -> dict:
        """The workspace once the session waits for this (the core takes a message when it gets to it)."""
        import time

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            w.her.send({"type": "teach_get"})
            got = w.her.until("teach")["open"]
            if got["lesson"] and not got["lesson"]["working"] and got["lesson"]["awaiting"] == awaiting:
                return got
            time.sleep(0.02)
        raise AssertionError(f"the session never waited for {awaiting!r}")

    now = lesson("answer")["lesson"]
    assert (now["kind"], now["step_title"], now["phase"], now["awaiting"], now["places"]) == ("lesson", "Merge sort", "predict", "answer", [{"file": "week1.md", "heading": "Merge sort", "open": 1}])
    assert [t["kind"] for t in now["turns"]] == ["step", "question"]
    w.her.send({"type": "teach_answer", "text": "Joining two lists?"})
    lesson("go")
    w.her.send({"type": "command", "text": "/course go"})
    assert lesson("answer")["lesson"]["phase"] == "check"
    w.her.send({"type": "teach_answer", "dont_know": False, "text": "Split, sort the halves, merge."})
    done = lesson("next")
    assert done["lesson"]["can_disagree"] and done["units"][0]["state"] == "checked"
    assert done["units"][0]["records"] == [{"id": 1, "kind": "proposition", "text": "Merge sort splits, sorts and merges.", "repaired": False}]
    assert done["sessions"][0]["status"] == "Checked: Merge sort" and done["can_practise"] and done["next"]["kind"] == "done"
    # An answer is never taken from the notice socket, and one sent when nothing waits is said on the page.
    w.her.send({"type": "teach_answer", "text": "more"})
    while "not waiting" not in (got := w.her.until("teach"))["problem"]:
        assert got["problem"] == ""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(str(w.tmp / "abel-notify.sock"))
        sock.sendall(json.dumps({"type": "teach_answer", "text": "x"}).encode() + b"\n")
        assert json.loads(sock.recv(65536).split(b"\n")[0])["type"] == "error"
    log = (w.tmp / "audit.jsonl").read_text() if (w.tmp / "audit.jsonl").exists() else ""
    assert "Joining two lists" not in log and "Merging takes" not in log
