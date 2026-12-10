"""Tests for the store of saved chats and their folders."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from abel_core import chats as chats_module
from abel_core import outgoing
from abel_core.chats import MAX_ANSWER, MAX_INSTRUCTIONS, MAX_QUESTION, MAX_SUMMARY, MAX_TITLE, Chats, ChatsError

FAKE = "sk-ant-" + "a" * 40  # shaped like a key, and not one
TURNS = [("what is a subnet?", "A range of addresses, sir."), ("and a mask?", "It marks the range.")]


@pytest.fixture
def store(tmp_path: Path) -> Chats:
    return Chats(tmp_path / "state" / "chats.db")


def code(call) -> str:
    with pytest.raises(ChatsError) as error:
        call()
    return error.value.code


def test_a_saved_chat_comes_back_as_it_was(store) -> None:
    chat = store.create("Networking basics", None, TURNS, local_only=False)
    assert (chat.title, chat.folder, chat.turns, chat.local_only, chat.summary, chat.summarised) == ("Networking basics", None, 2, False, "", 0)
    assert [(t.question, t.answer) for t in store.turns(chat.id)] == TURNS and all(t.at for t in store.turns(chat.id))
    store.add_turn(chat.id, "thanks", "My pleasure, sir.", local_only=False)
    assert store.get(chat.id).turns == 3 and Chats(store.path).get(chat.id).turns == 3  # a new process sees it
    assert [t.question for t in store.turns(chat.id)] == ["what is a subnet?", "and a mask?", "thanks"]


def test_blank_secrets_blanks_only_the_secret() -> None:
    assert outgoing.blank_secrets(f"my key is {FAKE} ok") == f"my key is {outgoing.BLANK} ok"
    assert outgoing.blank_secrets("nothing secret here: password required") == "nothing secret here: password required"
    assert outgoing.blank_secrets(f"{FAKE} and {FAKE}").count(outgoing.BLANK) == 2 and outgoing.find_secrets(outgoing.blank_secrets(f"a {FAKE}")) == []


def test_secret_shaped_text_never_reaches_the_file(store) -> None:
    chat = store.create(f"my key {FAKE}", None, [(f"my key is {FAKE}", f"Noted: {FAKE}")], local_only=False)
    store.add_turn(chat.id, f"again {FAKE}", f"ok {FAKE}", local_only=False)
    store.set_summary(chat.id, f"They shared {FAKE}.", 1)
    store.rename(chat.id, f"renamed {FAKE}")
    assert FAKE.encode() not in store.path.read_bytes()
    assert outgoing.BLANK in store.turns(chat.id)[0].question and outgoing.BLANK in store.turns(chat.id)[1].answer and outgoing.BLANK in store.get(chat.id).summary
    store.add_folder("keys")
    assert code(lambda: store.set_folder("keys", instructions=f"use {FAKE}")) == "secret"
    assert store.folders()[0].instructions == "" and FAKE.encode() not in store.path.read_bytes()


def test_the_file_is_private_and_not_created_through_a_link(tmp_path: Path) -> None:
    store = Chats(tmp_path / "state" / "chats.db")
    store.add_folder("a")
    assert (store.path.stat().st_mode & 0o777) == 0o600 and (store.path.parent.stat().st_mode & 0o777) == 0o700
    target = tmp_path / "elsewhere.db"
    target.write_bytes(b"")
    (tmp_path / "linked").mkdir()
    (tmp_path / "linked" / "chats.db").symlink_to(target)
    assert code(lambda: Chats(tmp_path / "linked" / "chats.db").add_folder("a")) == "io_error" and target.read_bytes() == b""


def test_local_only_only_ever_turns_on(store) -> None:
    chat = store.create("t", None, TURNS, local_only=False)
    store.add_turn(chat.id, "q", "a", local_only=True)
    assert store.get(chat.id).local_only is True
    store.add_turn(chat.id, "q", "a", local_only=False)
    assert store.get(chat.id).local_only is True
    assert store.create("u", None, TURNS, local_only=True).local_only is True


def test_folders(store) -> None:
    assert store.add_folder("networking").name == "networking" and code(lambda: store.add_folder("networking")) == "exists"
    for bad in ["", "two words", "../x", "a" * 41, "-x", "a/b", "unsorted", "none", "Unsorted", "x\n"]:
        assert code(lambda bad=bad: store.add_folder(bad)) == "bad_name", bad
    store.add_folder("note-writing")
    assert code(lambda: store.rename_folder("networking", "note-writing")) == "exists" and code(lambda: store.rename_folder("nosuch", "x")) == "not_found"
    assert store.rename_folder("networking", "net_2").name == "net_2"
    folder = store.set_folder("net_2", instructions="You are my networking teacher.\nQuiz me after each topic.", brain="haiku-daily")
    assert (folder.instructions, folder.brain) == ("You are my networking teacher.\nQuiz me after each topic.", "haiku-daily")
    assert store.set_folder("net_2", brain=None).instructions.startswith("You are my")  # what is not named stays
    assert store.set_folder("net_2", instructions="").instructions == "" and store.set_folder("net_2", brain="").brain is None
    assert code(lambda: store.set_folder("net_2", instructions="x" * (MAX_INSTRUCTIONS + 1))) == "bad_text"  # refused, not cut
    assert len(store.set_folder("net_2", instructions="x" * MAX_INSTRUCTIONS).instructions) == MAX_INSTRUCTIONS
    assert code(lambda: store.set_folder("net_2", brain="Bad Brain!")) == "bad_name"
    a = store.create("a", "net_2", TURNS, local_only=False)
    store.create("b", "net_2", TURNS, local_only=False)
    assert {f.name: f.chats for f in store.folders()} == {"net_2": 2, "note-writing": 0}
    assert store.delete_folder("net_2") == 2 and store.get(a.id).folder is None and [f.name for f in store.folders()] == ["note-writing"]
    assert code(lambda: store.delete_folder("net_2")) == "not_found"


def test_listing_sorting_moving_renaming_deleting(store) -> None:
    store.add_folder("work")
    first = store.create("first", None, TURNS, local_only=False)
    second = store.create("second", "work", TURNS, local_only=False)
    third = store.create("third", None, TURNS, local_only=False)
    assert [c.title for c in store.chats()] == ["third", "second", "first"]
    store.add_turn(first.id, "more", "yes", local_only=False)
    assert [c.title for c in store.chats()] == ["first", "third", "second"]  # the one just used comes first
    assert [c.title for c in store.chats("work")] == ["second"] and [c.title for c in store.chats(unsorted=True)] == ["first", "third"]
    assert store.move(first.id, "work").folder == "work" and store.move(first.id, None).folder is None
    assert code(lambda: store.move(first.id, "nosuch")) == "not_found" and code(lambda: store.create("x", "nosuch", TURNS, False)) == "not_found"
    assert store.rename(third.id, "  a\tnew\nname\x1b[31m  ").title == "a new name[31m"
    assert code(lambda: store.rename(third.id, "   ")) == "bad_text" and code(lambda: store.rename(999, "x")) == "not_found"
    gone = store.delete(second.id)
    assert gone.title == "second" and code(lambda: store.get(second.id)) == "not_found" and code(lambda: store.turns(second.id)) == "not_found"
    assert code(lambda: store.add_turn(second.id, "q", "a", False)) == "not_found" and code(lambda: store.delete(second.id)) == "not_found"
    assert b"what is a subnet" in store.path.read_bytes()  # the others are still there


def test_a_deleted_chats_text_is_gone_from_the_file(store) -> None:
    chat = store.create("t", None, [("the walnut plan is secret-ish", "understood, the walnut plan")], local_only=False)
    assert b"walnut" in store.path.read_bytes()
    store.delete(chat.id)
    assert b"walnut" not in store.path.read_bytes()


def test_limits(store, monkeypatch) -> None:
    chat = store.create("x" * 500, None, [("q" * 10_000, "a" * 20_000)], local_only=False)
    turn = store.turns(chat.id)[0]
    assert (len(chat.title), len(turn.question), len(turn.answer)) == (MAX_TITLE, MAX_QUESTION, MAX_ANSWER)
    store.set_summary(chat.id, "s" * 5000, 3)
    assert len(store.get(chat.id).summary) == MAX_SUMMARY and store.get(chat.id).summarised == 3
    assert code(lambda: store.create("   ", None, TURNS, False)) == "bad_text" and code(lambda: store.create("t", None, [], False)) == "bad_text"
    monkeypatch.setattr(chats_module, "MAX_TURNS", 3)
    store.add_turn(chat.id, "q", "a", False)
    store.add_turn(chat.id, "q", "a", False)
    assert code(lambda: store.add_turn(chat.id, "q", "a", False)) == "full"
    monkeypatch.setattr(chats_module, "MAX_CHATS", 2)
    store.create("second", None, TURNS, False)
    assert code(lambda: store.create("third", None, TURNS, False)) == "full"
    monkeypatch.setattr(chats_module, "MAX_FOLDERS", 1)
    store.add_folder("one")
    assert code(lambda: store.add_folder("two")) == "full"


def test_a_broken_or_unwritable_store_is_an_error_not_a_crash(tmp_path: Path) -> None:
    broken = tmp_path / "state" / "chats.db"
    broken.parent.mkdir()
    broken.write_bytes(b"this is not a database at all" * 50)
    store = Chats(broken)
    for call in (store.folders, store.chats, lambda: store.get(1), lambda: store.create("t", None, TURNS, False), lambda: store.add_folder("a"), lambda: store.turns(1)):
        assert code(call) == "io_error"
    good = Chats(tmp_path / "ro" / "chats.db")
    chat = good.create("t", None, TURNS, False)
    os.chmod(good.path, 0o400)
    os.chmod(good.path.parent, 0o500)
    try:
        assert code(lambda: good.add_turn(chat.id, "q", "a", False)) == "io_error"
    finally:
        os.chmod(good.path.parent, 0o700)
        os.chmod(good.path, 0o600)
    assert good.get(chat.id).turns == 2  # nothing was half written


@pytest.mark.parametrize("nasty", ["'; DROP TABLE chats; --", "\x00null", "line\nbreak", "\x1b[31mred", "🙂 ünï", "%s %d {x}", '"quoted"', "\\"])
def test_text_is_stored_as_data(store, nasty) -> None:
    store.add_folder("f")
    chat = store.create(nasty + " title", "f", [(nasty, nasty)], local_only=False)
    store.set_folder("f", instructions=nasty + " instructions")
    store.rename(chat.id, "again " + nasty)
    turn = store.turns(chat.id)[0]
    expected = "".join(c for c in nasty if c == "\n" or (ord(c) >= 0x20 and ord(c) != 0x7F))  # line breaks stay, other control characters go
    assert turn.question == expected and turn.answer == expected
    assert "\n" not in store.get(chat.id).title and "\x00" not in store.get(chat.id).title and "\x1b" not in store.get(chat.id).title
    with sqlite3.connect(store.path) as db:
        assert {row[0] for row in db.execute("select name from sqlite_master where type = 'table'")} >= {"folders", "chats", "turns"}
    assert len(store.chats()) == 1 and store.folders()[0].chats == 1


# --- found in review ------------------------------------------------------------------------------------

KEY_BEGIN, KEY_END = "-----" + "BEGIN OPENSSH " + "PRIVATE" + " KEY-----", "-----" + "END OPENSSH " + "PRIVATE" + " KEY-----"
KEY_BODY = "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQ" + "Zm9v" * 12  # the shape of a key's body; not a key


def test_a_private_key_is_blanked_whole_not_only_its_first_line(store) -> None:
    pasted = f"here is my key:\n{KEY_BEGIN}\n{KEY_BODY}\n{KEY_BODY}\n{KEY_END}\nplease remember it"
    blanked = outgoing.blank_secrets(pasted)
    assert KEY_BODY not in blanked and "END OPENSSH" not in blanked and blanked.startswith("here is my key:") and blanked.endswith("please remember it")
    cut_off = outgoing.blank_secrets(f"{KEY_BEGIN}\n{KEY_BODY}\n{KEY_BODY}")  # pasted without its last line
    assert KEY_BODY not in cut_off and cut_off == outgoing.BLANK
    chat = store.create("a chat", None, [(pasted, f"I see {KEY_BEGIN}\n{KEY_BODY}\n{KEY_END}")], local_only=False)
    store.add_turn(chat.id, pasted, "noted", local_only=False)
    assert KEY_BODY.encode() not in store.path.read_bytes() and KEY_BODY[:20].encode() not in store.path.read_bytes()


def test_folder_names_are_found_whatever_their_case(store) -> None:
    store.add_folder("Work")
    chat = store.create("t", None, TURNS, local_only=False)
    assert store.folder("work").name == "Work" and store.move(chat.id, "WORK").folder == "Work" and len(store.chats("work")) == 1
    assert store.set_folder("work", instructions="x").name == "Work" and store.rename_folder("work", "work").name == "work"
