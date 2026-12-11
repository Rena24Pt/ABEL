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

    assert PROTOCOL == 11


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
