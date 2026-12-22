import os
import pty
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest
from adapter_lab import adapter, peer  # noqa: F401
from conftest import wait_for
from fakes import text as says
from test_agents import desk, home, lab, log, one, refused, rows, started  # noqa: F401
from test_desk import audit, events, open_stream  # noqa: F401

from abel_core import compose, guest
from abel_core.attachments import check
from abel_core.compose import MAX_TEXT, Improver, checked, is_typing
from abel_core.desk_store import DeskError
from abel_core.llm import LLMUnavailableError

START, END = b"\x1b[200~", b"\x1b[201~"


@pytest.fixture
def agent(desk, one):  # noqa: F811
    """One that is done and waits for its next prompt."""
    one("working")
    one("done")
    wait_for(lambda: desk.tmux.takes_a_block(one.name))
    return one


@pytest.fixture
def got(log):  # noqa: F811
    """Every byte the stand-in read."""
    return lambda: b"".join(piece for piece in log() if isinstance(piece, bytes))


# --- what may be sent -------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["!ls", "  \n/clear", "# note", "-p x", "", " \n ", "\x1b!ls", "\x1b", "\ufeff!ls", "\u200b \u2060/clear", "x" * (MAX_TEXT + 1)])
def test_what_is_never_sent(text):
    refused("bad_text", checked, text)


def test_what_is_sent_is_plain_text():
    assert checked(" a\x1b[201~\r\n\tb\x00\x9b\udcff\r!ls \n") == "a[201~\n    b\n!ls"


def test_it_arrives_as_one_block_and_one_enter(desk, agent, got):  # noqa: F811
    assert desk.compose_send(agent.name, "two\nlines; #(touch x) `y`;") == {"type": "compose_sent", "terminal": agent.name, "sent": True, "why": ""}
    wait_for(lambda: got().endswith(b"\r"))
    assert got() == START + b"two\nlines; #(touch x) `y`;" + END + b"\r"


def test_a_long_one_arrives_whole(desk, agent, got):  # noqa: F811
    desk.compose_send(agent.name, "\u65e5" * MAX_TEXT)
    wait_for(lambda: got().endswith(b"\r"))
    assert got() == START + ("\u65e5" * MAX_TEXT).encode() + END + b"\r"


def test_an_escape_cannot_end_the_paste_early(desk, agent, got):  # noqa: F811
    desk.compose_send(agent.name, "a\x1b[201~\r!ls")
    wait_for(lambda: got().endswith(b"\r"))
    assert got() == START + b"a[201~\n!ls" + END + b"\r"


# --- a picture --------------------------------------------------------------------------------------

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 40


def home_of(desk, agent):  # noqa: F811
    home = desk.store.path.parent / "agent-homes" / desk.store.terminal(agent.name).agent
    home.mkdir(parents=True, exist_ok=True)
    return home


def test_a_picture_is_put_in_the_agents_home_and_its_path_in_the_line(desk, agent, got):  # noqa: F811
    home = home_of(desk, agent)
    desk.terminal_image(agent.name, check(PNG, "x"))
    (kept,) = (home / "pasted").iterdir()
    assert kept.read_bytes() == PNG and kept.suffix == ".png" and kept.stat().st_mode & 0o777 == 0o600
    wait_for(lambda: got().endswith(END))
    assert got() == START + f"{guest.GUEST_HOME}/pasted/{kept.name}".encode() + END  # as the sandbox sees it, and no Enter
    refused("half_typed", desk.compose_send, agent.name, "hello")


def test_a_picture_goes_only_into_an_agent_that_takes_it(desk, lab, agent, got, monkeypatch):  # noqa: F811
    home = home_of(desk, agent)
    refused("bad_message", desk.terminal_image, desk.terminal_new(lab).name, check(PNG, "x"))
    monkeypatch.setattr(desk.tmux, "takes_a_block", lambda name: False)
    refused("not_ready", desk.terminal_image, agent.name, check(PNG, "x"))
    assert got() == b"" and not (home / "pasted").exists()


def test_a_link_in_the_agents_home_is_not_followed(desk, agent, got, tmp_path):  # noqa: F811
    (tmp_path / "owners").mkdir()
    (home_of(desk, agent) / "pasted").symlink_to(tmp_path / "owners")
    refused("failed", desk.terminal_image, agent.name, check(PNG, "x"))
    assert got() == b"" and not list((tmp_path / "owners").iterdir())


# --- when it may be sent ----------------------------------------------------------------------------


@pytest.mark.parametrize("state", ["starting", "working", "waiting", "error", "unknown"])
def test_only_an_agent_that_waits_for_its_next_prompt_gets_one(desk, agent, got, state):  # noqa: F811
    {"starting": lambda: agent("gone"), "unknown": lambda: desk.states.lost(agent.name)}.get(state, lambda: agent(state))()
    assert agent.state() == state
    refused("not_ready", desk.compose_send, agent.name, "hello", True)
    time.sleep(0.1)
    assert got() == b""


def test_a_question_that_opens_after_the_paste_gets_no_enter(desk, agent, got, monkeypatch):  # noqa: F811
    paste = desk.tmux.paste
    monkeypatch.setattr(desk.tmux, "paste", lambda *a: (paste(*a), agent("waiting")))
    answer = desk.compose_send(agent.name, "hello")
    assert answer["sent"] is False and "not sent" in answer["why"]
    time.sleep(0.2)
    assert got() == START + b"hello" + END
    agent("done")
    refused("half_typed", desk.compose_send, agent.name, "again")  # the first still stands there


def test_a_second_text_is_not_sent_before_the_first_was_taken(desk, agent):  # noqa: F811
    desk.compose_send(agent.name, "one")
    refused("half_typed", desk.compose_send, agent.name, "two")
    agent("working")
    agent("done")
    assert desk.compose_send(agent.name, "two")["sent"]


def test_a_shell_or_one_that_ended_never_gets_a_text(desk, lab, agent):  # noqa: F811
    refused("bad_message", desk.compose_send, desk.terminal_new(lab).name, "ls")
    refused("not_found", desk.compose_send, "t99", "ls")
    subprocess.run(desk.tmux.argv("send-keys", "-t", f"=abel-{agent.name}:", "q"), check=True)
    wait_for(lambda: rows(desk)[agent.name]["state"] == "ended")
    refused("not_ready", desk.compose_send, agent.name, "hello")


def test_a_half_typed_line_is_asked_about(desk, agent, got):  # noqa: F811
    sock, thread = open_stream(desk, agent.name)
    sock.sendall(b'{"in": "YWI="}\n')
    wait_for(lambda: desk.states.half_typed(agent.name))
    refused("half_typed", desk.compose_send, agent.name, "hello")
    assert desk.compose_send(agent.name, "hello", sure=True)["sent"]
    wait_for(lambda: got().endswith(b"\r"))
    assert got() == b"ab" + START + b"hello" + END + b"\r"
    sock.close()
    thread.join(5)


def test_a_line_typed_in_a_terminal_of_the_owners_is_seen_too(desk, agent):  # noqa: F811
    assert desk.tmux.typed_outside(agent.name) == 0
    ours, theirs = pty.openpty()
    client = subprocess.Popen(desk.tmux.argv("attach-session", "-t", f"=abel-{agent.name}"), stdin=theirs, stdout=theirs, stderr=theirs, env={**os.environ, "TERM": "xterm"}, start_new_session=True)
    threading.Thread(target=lambda: [None for _ in iter(lambda: _read(ours), b"")], daemon=True).start()
    try:
        wait_for(lambda: desk.tmux.typed_outside(agent.name))
        time.sleep(1.1)  # tmux tells the second, and the turn began in this one
        os.write(ours, b"ab")
        wait_for(lambda: desk.states.half_typed(agent.name, desk.tmux.typed_outside(agent.name)))
        refused("half_typed", desk.compose_send, agent.name, "hello")
    finally:
        client.terminate()
        client.wait(5)


def _read(end: int) -> bytes:
    try:
        return os.read(end, 65536)
    except OSError:
        return b""


@pytest.mark.parametrize(("keys", "typing"), [
    (b"\x1b[<64;10;5M", False), (b"\x1b[<0;1;1m\x1b[I\x1b[O", False), (b"a", True), (b"\r", True), (b"\x1b[A", True), (b"\x1b[<64;10;5Ma", True),
])  # fmt: skip
def test_the_wheel_is_not_typing(keys, typing):
    assert is_typing(keys) is typing


def test_a_program_that_takes_no_block_gets_nothing(desk, agent, got, monkeypatch):  # noqa: F811
    monkeypatch.setattr(desk.tmux, "takes_a_block", lambda name: False)
    refused("not_ready", desk.compose_send, agent.name, "one\ntwo")
    assert got() == b""


def test_takes_a_block_is_what_the_program_says(desk, lab, agent):  # noqa: F811
    assert not desk.tmux.takes_a_block("t99")
    subprocess.run(desk.tmux.argv("copy-mode", "-t", f"=abel-{agent.name}:"), check=True)  # somebody scrolls in it
    assert not desk.tmux.takes_a_block(agent.name)


def test_a_paste_that_fails_leaves_no_text_with_tmux(desk, agent):  # noqa: F811
    refused("no_tmux", desk.tmux.paste, "t99", "a secret plan")
    assert subprocess.run(desk.tmux.argv("list-buffers"), capture_output=True, text=True).stdout == ""


def test_a_paste_that_is_answered_too_late_may_have_arrived(desk, agent, monkeypatch):  # noqa: F811
    def late(name, text):
        raise DeskError("no_tmux", "late")

    monkeypatch.setattr(desk.tmux, "paste", late)
    refused("no_tmux", desk.compose_send, agent.name, "one")
    refused("half_typed", desk.compose_send, agent.name, "two")


def test_the_log_has_the_length_and_not_the_text(desk, agent, audit):  # noqa: F811
    desk.compose_send(agent.name, "a secret plan", helped=True)
    sent = [event for event in events(audit) if event["event"] == "compose_send"]
    assert [(event["chars"], event["helped"], event["sent"]) for event in sent] == [(13, True, True)] and "secret" not in audit.path.read_text()


# --- her help with it -------------------------------------------------------------------------------


class Writer:
    """A model that answers with the next of these, when it is let."""

    def __init__(self, *answers):
        self.answers, self.asked, self.let = list(answers), [], threading.Event()
        self.let.set()

    def chat_long(self, messages, tools=None, on_piece=None):
        self.asked.append((messages, tools))
        assert self.let.wait(5)
        on_piece(1)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return says(answer)


@pytest.fixture
def improver():
    told, logged = [], []

    def made(*answers, **agent):
        host = SimpleNamespace(llm=Writer(*answers), **agent)
        made.llm, made.told, made.logged = host.llm, told, logged
        return Improver(lambda: host, lambda event, **more: logged.append((event, more)))

    return made


def test_the_improver_gets_no_tools_and_gives_its_answer_to_the_owner(improver):
    helper = improver("Fix\x1b the login.\n")
    helper.ask(3, "fix teh login", "lab", improver.told.append)
    wait_for(lambda: improver.told)
    assert improver.told == [{"type": "compose_text", "n": 3, "text": "Fix the login.", "problem": ""}]
    (messages, tools), = improver.llm.asked
    assert tools is None and messages[0]["content"] == compose.RULES and "fix teh login" in messages[1]["content"]
    assert "login" not in str(improver.logged)


def test_only_the_brain_on_this_machine_helps(improver):
    for agent in ({"off_machine": True}, {"rest": SimpleNamespace(active=True)}):
        helper = improver("x", **agent)
        refused("not_ready", helper.ask, 1, "hello", "lab", improver.told.append)
        assert not improver.llm.asked
    refused("not_ready", Improver(lambda: None, print).ask, 1, "hello", "lab", print)
    refused("bad_text", improver("x").ask, 1, " ", "lab", print)


@pytest.mark.parametrize(("answer", "word"), [(LLMUnavailableError("The model went silent."), "silent"), (RuntimeError("secret"), "did not work"), (" ", "nothing")])
def test_a_failure_is_told_and_the_text_stays_the_owners(improver, answer, word):
    improver(answer).ask(1, "hello", "lab", improver.told.append)
    wait_for(lambda: improver.told)
    assert improver.told[0]["text"] == "" and word in improver.told[0]["problem"]


def test_one_at_a_time_and_the_newest_counts(improver):
    helper = improver("first", "second")
    improver.llm.let.clear()
    helper.ask(1, "one", "lab", improver.told.append)
    wait_for(lambda: improver.llm.asked)
    helper.ask(2, "two", "lab", improver.told.append)
    time.sleep(0.05)
    assert len(improver.llm.asked) == 1
    improver.llm.let.set()
    wait_for(lambda: improver.told)
    assert [one["n"] for one in improver.told] == [2]


def test_a_stopped_one_says_nothing(improver):
    helper = improver("first")
    improver.llm.let.clear()
    helper.ask(1, "one", "lab", improver.told.append)
    wait_for(lambda: improver.llm.asked)
    helper.stop()
    improver.llm.let.set()
    time.sleep(0.1)
    assert not improver.told


def test_queued_prompt_stops_when_rest_begins():
    host = SimpleNamespace(llm=Writer("unused"), rest=SimpleNamespace(active=False))
    helper = Improver(lambda: host, lambda *args, **kwargs: None)
    told = []
    with helper._one:
        helper.ask(1, "synthetic prompt", "lab", told.append)
        host.rest.active = True
    wait_for(lambda: told)
    assert "rest" in told[0]["problem"] and not host.llm.asked


def test_opaque_followup_preserves_a_manual_draft_without_a_second_send(peer):
    from test_runs import send

    opaque = adapter("terminal")
    fixture = peer(opaque)
    t = send(fixture.d, fixture.start())
    assert opaque.draft("  check\tthis\r\nnext  ") == "check    this\nnext"
    for text in ("\x1b/approve", "a" * (MAX_TEXT + 1), "界" * 4001):
        with pytest.raises(DeskError):
            opaque.draft(text)
    for operation in ("submit", "observe", "reply", "history", "resume", "interrupt", "usage"):
        with pytest.raises(DeskError, match="Inspect"):
            opaque.require(operation)
    assert fixture.d.delivery(t).manual and fixture.calls == [t]
