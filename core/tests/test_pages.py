"""The panel's pages, as the core describes them: reading only, plain text, capped."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fakes import FakeLLM

from abel_core import commands, pages, settings
from abel_core.agent import Agent, build_registry
from abel_core.audit import AuditLog
from abel_core.chats import Chats
from abel_core.memory import Memory
from abel_core.models import ModelInfo
from abel_core.permissions import Policy


class Models:
    def __init__(self, found=None, fail: bool = False) -> None:
        self.found, self.fail = found or [], fail

    def list(self):
        if self.fail:
            raise RuntimeError("no server")
        return self.found


@pytest.fixture
def world(tmp_path: Path):
    home = tmp_path / "home"
    (home / "Notes").mkdir(parents=True)
    config = tmp_path / "config"
    config.mkdir()
    files = settings.Files(policy=config / "policy.toml", cloud=config / "cloud.toml", brains=config / "brains.toml",
                           voice=config / "voice.toml", keys=config / "keys")  # fmt: skip
    files.policy.write_text('[assistant]\naddress = "sir"\n')
    files.brains.write_text('[brains.local]\nkind = "tools"\nurl = "http://127.0.0.1:8080/v1"\n')
    policy = Policy.load(home=home, etc=tmp_path / "etc", config_path=files.policy)
    agent = Agent(FakeLLM(), build_registry(policy, assistant=True), AuditLog(tmp_path / "audit.jsonl"), policy=policy)
    agent.memory = Memory(tmp_path / "state" / "memory.db")
    agent.chats = Chats(tmp_path / "state" / "chats.db")
    agent.models = Models([ModelInfo("inkling", "Inkling 2 Mini", "loaded", current=True, context=32000, vram_gb=(9.0, 12.5)),
                           ModelInfo("other", "other", "unloaded")])  # fmt: skip
    return agent, files, home, tmp_path


def block(blocks, title):
    return next(b for b in blocks if b.title == title)


def test_clean_makes_one_plain_cut_line() -> None:
    assert pages.clean("lab\udcff") == "lab"  # a file name that is no text: JSON the avatar could not read
    assert pages.clean("a\x1b[31mb\nc\t d") == "a[31mb c d"
    assert pages.clean("x" * 1000) == "x" * 299 + "…"
    assert pages.clean(None) == "" and pages.clean(12) == "12"


def test_a_message_caps_its_rows_and_says_how_many_are_left() -> None:
    rows = pages.as_message("log", [pages.Block("rows", rows=tuple(pages.Row(f"r{n}") for n in range(450)))])["blocks"][0]["rows"]
    assert len(rows) == pages.MAX_ROWS + 1 and rows[-1]["text"] == "… 250 more"
    assert json.dumps(pages.as_message("log", []))  # plain data


def test_the_memory_page_lists_facts_and_notes_with_their_own_forget_commands(world) -> None:
    agent, files, home, _ = world
    first = agent.memory.add("likes tea")
    agent.memory.add("works nights")
    note = agent.memory.add_chat_note("We planned the home server move for the weekend.")
    blocks = pages.build(agent, files, home, "memory")
    facts = block(blocks, "Facts")
    assert [r.text for r in facts.rows] == ["likes tea", "works nights"]
    assert facts.rows[0].actions == (pages.Action("Forget", f"/memory forget {first.id}", sure=True),)
    assert facts.entry == pages.Action("Add a fact", "/memory add ")
    notes = block(blocks, "Conversation notes")
    assert notes.rows[0].actions == (pages.Action("Forget", f"/memory forget c{note.id}", sure=True),)


def test_the_memory_filter_matches_text_and_ignores_case(world) -> None:
    agent, files, home, _ = world
    agent.memory.add("likes tea")
    agent.memory.add("works nights")
    assert [r.text for r in block(pages.build(agent, files, home, "memory", filter="TEA"), "Facts").rows] == ["likes tea"]


def test_the_chats_page_groups_by_folder_with_each_folders_brain_and_instructions(world) -> None:
    agent, files, home, _ = world
    agent.chats.add_folder("school")
    agent.chats.set_folder("school", instructions="Answer like a teacher.", brain=None)
    one = agent.chats.create("Subnetting", "school", [("q", "a")], False)
    two = agent.chats.create("<b>x</b>\x07" + "y" * 5000, None, [("q", "a"), ("q2", "a2")], False)
    blocks = pages.build(agent, files, home, "chats")
    school = block(blocks, "school")
    assert "Answer like a teacher." in school.text
    assert school.rows[0].text == "Subnetting" and "1 turn" in school.rows[0].note
    assert school.rows[0].press == pages.Action("Open", f"/chats open {one.id}") and (school.icon, school.summary) == ("folder", "1")
    assert [a.run for a in school.rows[0].actions] == [f"/chats move {one.id} unsorted", f"/chats delete {one.id} sure"] and school.rows[0].actions[1].sure
    assert [a.run for a in school.menu] == ["/chats new school", "/folder instructions school ", "/folder brain school ", "/folder delete school"] and school.menu[3].sure
    loose = block(blocks, "Unsorted")
    assert loose.rows[0].press.run == f"/chats open {two.id}" and loose.rows[0].result == "Today" and "2 turns" in loose.rows[0].note
    assert len(loose.rows[0].text) <= pages.MAX_TEXT and "\x07" not in loose.rows[0].text
    assert loose.rows[0].actions[0] == pages.Action("Move to school", f"/chats move {two.id} school")
    assert [a.run for a in blocks[0].rows[0].actions] == ["/folder add ", "/save"] and blocks[0].look == "tools"
    sent = pages.as_message("chats", blocks)["blocks"]
    assert (sent[1]["icon"], sent[1]["menu"][0]["run"], sent[1]["rows"][0]["press"]["run"]) == ("folder", "/chats new school", f"/chats open {one.id}")


def test_chats_are_found_by_their_title(world) -> None:
    agent, files, home, _ = world
    agent.chats.add_folder("school")
    agent.chats.create("Subnetting", "school", [("q", "a")], False)
    agent.chats.create("Regex for logs", None, [("q", "a")], False)
    found = pages.build(agent, files, home, "chats", filter="SUB")
    assert [(b.title, [r.text for r in b.rows]) for b in found if b.look != "tools"] == [("school", ["Subnetting"])]
    assert "No chat" in pages.build(agent, files, home, "chats", filter="nothing like it")[-1].text


def test_the_activity_page_has_only_what_she_did(world) -> None:
    agent, files, home, _ = world
    assert "Nothing yet" in pages.build(agent, files, home, "activity")[0].text
    agent.audit.log("tool_call", tool="read_file", outcome="ok", arguments={"path": "~/secret-plan.md"})
    agent.audit.log("setting_changed", field="deny.paths", asked=True)
    agent.audit.log("tool_call", tool="git_commit", outcome="error", error_code="declined")
    built = pages.build(agent, files, home, "activity")
    assert [(b.title, b.look) for b in built] == [("Today", "timeline")]
    assert [(r.text, r.icon, r.result) for r in built[0].rows] == [("Made a commit", "pen", "failed: declined"), ("Read a file", "file", "")]
    assert "secret-plan" not in json.dumps(pages.as_message("activity", built))


def test_every_tool_has_words_for_the_log(world) -> None:
    import re

    names = {name for path in Path(pages.__file__).parent.glob("tools/*.py") for name in re.findall(r'^    name = "(\w+)"', path.read_text(), re.M)}
    assert len(names) >= 30 and names <= set(pages._DID)
    assert {icon for _, icon in pages._DID.values()} | set(pages._LOG_ICONS.values()) <= set(pages.ICONS)


def test_a_store_that_is_not_there_still_gives_a_page(world) -> None:
    agent, files, home, _ = world
    agent.memory = agent.chats = None
    for page in ("memory", "chats"):
        blocks = pages.build(agent, files, home, page)
        assert blocks and blocks[0].kind == "text" and "not set up" in blocks[0].text


def test_an_unknown_page_is_a_key_error(world) -> None:
    agent, files, home, _ = world
    with pytest.raises(KeyError):
        pages.build(agent, files, home, "nope")


def test_the_settings_pages_show_their_sections_and_never_a_key(world) -> None:
    agent, files, home, _ = world
    shown = {page: pages.build(agent, files, home, page) for page in ("brains", "voice", "privacy", "behaviour")}
    ids = {page: {f.id for b in blocks for f in b.fields} for page, blocks in shown.items()}
    assert "assistant.address" in ids["behaviour"] and "deny.paths" in ids["privacy"] and "dont_ask.open_app" in ids["privacy"]
    assert any(i.startswith("brains.local.") for i in ids["brains"]) and any(i.startswith("voice.") for i in ids["voice"])
    everything = {f.id for s in settings.snapshot(files, home) for f in s.fields}
    assert set().union(*ids.values()) == everything  # every setting is on exactly some page
    assert sum(len(v) for v in ids.values()) == len(everything)
    for blocks in shown.values():
        for field in (f for b in blocks for f in b.fields if f.kind == "secret"):
            assert field.value in ("stored, sealed", "stored, not sealed", "none")
    brains = shown["brains"]
    assert any(a.run == "/brain add" for b in brains for r in b.rows for a in r.actions)
    assert any(a.run == "/brain key local" for b in brains for r in b.rows for a in r.actions)


def test_settings_pages_without_settings_files_say_so(world) -> None:
    agent, _, home, _ = world
    assert "cannot be read" in pages.build(agent, None, home, "privacy")[0].text


def test_the_models_page_lists_models_and_survives_a_dead_server(world) -> None:
    agent, files, home, _ = world
    rows = block(pages.build(agent, files, home, "models"), "Installed").rows
    assert rows[0].text == "Inkling 2 Mini" and "loaded" in rows[0].note and [a.run for a in rows[0].actions] == ["/unload"]
    assert [a.run for a in rows[1].actions] == ["/load other"]
    from types import SimpleNamespace

    policy, agent.policy = agent.policy, SimpleNamespace(model_config=home / "server.json")  # with the server's config file named
    rows = block(pages.build(agent, files, home, "models"), "Installed").rows
    assert [a.run for a in rows[1].actions] == ["/load other", "/hub context other "], "its context is changed from its row"
    agent.policy = policy
    agent.models = Models([ModelInfo("x" * 500, "long", "unloaded"), ModelInfo("two words\n/reset", "odd", "unloaded")])
    assert all(r.actions == () for r in block(pages.build(agent, files, home, "models"), "Installed").rows)  # no button that could not name it
    agent.models = Models(fail=True)
    dead = pages.build(agent, files, home, "models")
    assert dead[0].kind == "text" and "not answering" in dead[0].text
    agent.models = None
    assert "no model server" in pages.build(agent, files, home, "models")[0].text.lower()


def test_the_log_shows_only_allowed_fields_newest_first(world) -> None:
    agent, files, home, tmp = world
    agent.audit.log("tool_call", tool="read_file", params={"path": "~/Vault/secret-plan.md"}, outcome="ok", secret="x")
    agent.audit.log("cloud_run", brain="claude", mode="read_only", cost_usd=0.02, asked=True, task="private words")
    agent.audit.log("setting_changed", field="deny.paths", asked=True, old=["~/a"], new=[])
    built = pages.build(agent, files, home, "log")
    rows = block(built, "Today").rows
    assert block(built, "Today").look == "timeline"
    assert (rows[0].text, rows[0].note, rows[0].result, rows[0].mark) == ("Setting changed", "deny.paths", "you said yes", "violet")
    assert (rows[1].text, rows[1].note, rows[1].result) == ("Sent to a cloud brain", "claude · read only", "about $0.0200")
    assert (rows[2].text, rows[2].result) == ("Read a file", "ok") and rows[2].more == "tool: read_file · outcome: ok"
    assert all(len(r.when) == 5 and r.when[2] == ":" for r in rows)
    sent = json.dumps(pages.as_message("log", built))
    for hidden in ("secret-plan", "private words", "~/a", "'x'", "params"):
        assert hidden not in sent
    agent.audit.log("setting_refused", field="deny.paths", code="declined")
    agent.audit.log("cloud_run", brain="claude", mode="read_only", ok=False, error_code="over_budget")
    newest = block(pages.build(agent, files, home, "log"), "Today").rows
    assert (newest[0].result, newest[0].mark, newest[0].tone) == ("failed: over_budget", "amber", "warn")  # why it failed is shown
    assert (newest[1].text, newest[1].result, newest[1].mark) == ("Setting not changed", "declined", "amber")
    only = block(pages.build(agent, files, home, "log", filter="cloud"), "Today").rows
    assert len(only) == 2 and all(r.text == "Sent to a cloud brain" for r in only)
    bad = block(pages.build(agent, files, home, "log", filter="failed"), "Today").rows
    assert [r.text for r in bad] == ["Sent to a cloud brain", "Setting not changed"]
    assert not any(a.run for b in built for r in b.rows for a in r.actions)  # read-only: nothing on it is a command


def test_the_log_has_todays_figures_and_filters_to_press(world) -> None:
    agent, files, home, _ = world
    agent.audit.log("tool_call", tool="list_dir", outcome="ok")
    agent.audit.log("tool_call", tool="open_path", outcome="error", error_code="not_found")
    agent.audit.log("confirm_response", approved=False)
    agent.audit.log("cloud_run", brain="claude", mode="read_only", cost_usd=0.01)
    old = json.dumps({"ts": "2020-01-05T10:00:00.000+00:00", "event": "tool_call", "tool": "list_dir", "outcome": "ok"})
    agent.audit.path.write_text(old + "\n" + agent.audit.path.read_text())
    built = pages.build(agent, files, home, "log", filter="tools")
    stats, chips = built[0], built[1]
    assert stats.look == "stats" and [(c.title, c.sub, c.badges[0]) for c in stats.cards if c.title != "Cloud today"] == [
        ("Tool calls today", "2", "1 failed"), ("Questions to you", "1", "1 declined"), ("Sent off the machine", "1", "request")]
    assert chips.look == "filters" and [(a.label, a.show, a.on, a.run) for a in chips.rows[0].actions][:2] == [("All", "", False, ""), ("Tools", "tools", True, "")]
    assert [b.title for b in built if b.look == "timeline"] == ["Today", "5 January 2020"]  # grouped by day, newest first
    assert not any(a.on for a in pages.build(agent, files, home, "log", filter="nonsense")[1].rows[0].actions[1:])  # an unknown filter is "All"


def test_the_log_page_survives_a_missing_and_a_huge_log(world) -> None:
    import time

    agent, files, home, tmp = world
    assert pages.build(agent, files, home, "log")  # no file yet
    line = json.dumps({"event": "tool_call", "tool": "list_dir", "outcome": "ok", "time": "2026-11-30T10:00:00"}) + "\n"
    agent.audit.path.write_text(line * 60_000 + '{"event": "broken')
    began = time.monotonic()
    newest = agent.audit.newest(50)
    assert len(newest) == 50 and time.monotonic() - began < 0.5
    assert len(agent.audit.newest(10**9, max_bytes=10_000)) < 200  # never more than the cap reads
    agent.audit.path.write_text("[" * 100_000 + "\n" + line)
    assert len(agent.audit.newest(5)) == 1  # a line nested absurdly deep is skipped, not fatal


def test_about_lists_the_guide_and_starts_no_program(world, monkeypatch) -> None:
    import subprocess

    from abel_core import guide

    agent, files, home, _ = world
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("a page must not start a program"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("a page must not start a program"))
    blocks = pages.build(agent, files, home, "about")
    assert block(blocks, "Guide").look == "chips"
    assert [a.run for a in block(blocks, "Guide").rows[0].actions] == [f"/guide {name}" for name in guide.topics()]
    assert [(r.text, r.mark) for r in block(blocks, "Services").rows][0] == ("Core", "green")
    assert str(home) not in json.dumps(pages.as_message("about", blocks))  # paths are shown with ~


def test_no_page_changes_anything(world) -> None:
    agent, files, home, tmp = world
    agent.memory.add("likes tea")
    agent.chats.create("A chat", None, [("q", "a")], False)
    agent.audit.log("tool_call", tool="list_dir", outcome="ok")

    def state() -> dict:
        return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(tmp.rglob("*")) if p.is_file() and "-wal" not in p.name and "-shm" not in p.name}

    before = state()
    for page in pages.PAGES:
        assert pages.as_message(page, pages.build(agent, files, home, page))["page"] == page
    assert state() == before


def test_every_button_is_a_command_he_knows(world) -> None:
    agent, files, home, _ = world
    agent.memory.add("likes tea")
    agent.chats.add_folder("school")
    agent.chats.create("A chat", "school", [("q", "a")], False)
    known = {name for name, _, _ in commands.COMMANDS}
    seen = set()
    for page in pages.PAGES:
        for b in pages.build(agent, files, home, page):
            for action in [a for r in b.rows for a in r.actions] + ([b.entry] if b.entry else []):
                if action.show is None:  # a filter chip is not a command: it asks for the page again
                    seen.add(action.run.split()[0])
                else:
                    assert action.run == ""
    assert seen and seen <= known, seen - known


def test_a_fact_can_be_added_by_hand_and_a_secret_cannot(world) -> None:
    agent, _, _, _ = world
    assert "Remembered" in commands.run_text_command(agent, "/memory add I drink tea, not coffee")
    assert [f.text for f in agent.memory.facts()] == ["I drink tea, not coffee"]
    refused = commands.run_text_command(agent, "/memory add my password is hunter2hunter2 token ghp_" + "a" * 36)
    assert len(agent.memory.facts()) == 1 and "secret" in refused.lower()
    logged = agent.audit.path.read_text()
    assert "memory_add" in logged and "tea" not in logged


def test_the_settings_pages_are_tiles_and_nothing_on_them_shows_a_key(world) -> None:
    agent, files, home, _ = world
    privacy = [b for b in pages.build(agent, files, home, "privacy") if b.fields]
    assert [b.layout for b in privacy] == ["major", "minor", "major", "minor", "wide"] and not any(b.folded for b in privacy)
    assert [b.fields[0].id.split(".")[0] for b in privacy] == ["deny", "local_only", "assistant", "dont_ask", "cloud"]
    behaviour = pages.build(agent, files, home, "behaviour")
    assert behaviour[0].title == "With you" and behaviour[0].layout == "major"
    for page in ("brains", "voice", "privacy", "behaviour"):
        for b in pages.build(agent, files, home, page):
            assert "sk-" not in b.summary + b.help + "".join(c.title + c.sub + "".join(c.badges) for c in b.cards)


TWO_BRAINS = ('[brains.local]\nkind = "tools"\nurl = "http://127.0.0.1:8080/v1"\n'
              '[brains.haiku]\nkind = "tools"\nlocation = "remote"\nurl = "https://api.example.org/v1/"\nmodel = "small-one"\n'
              'key = "haiku"\nask = "never"\ncolour = "red"\n')


def test_the_voice_page_is_four_tiles_and_the_online_voice(world) -> None:
    agent, files, home, _ = world
    blocks = pages.build(agent, files, home, "voice")
    assert [b.title for b in blocks] == ["How she talks", "Listening", "Words she should know", "Hearing model", "Online voice"]
    assert [b.layout for b in blocks] == ["major", "minor", "major", "minor", "wide"]
    ids = [f.id for b in blocks for f in b.fields]
    everything = [f.id for s in settings.snapshot(files, home) for f in s.fields if f.id.startswith("voice.")]
    assert sorted(ids) == sorted(everything) and len(set(ids)) == len(ids)
    assert [f.id for f in blocks[0].fields][:2] == ["voice.sound", "voice.volume"]
    assert [r.text for r in blocks[1].rows] == ['"Abel, appear"', '"Abel, disappear"', '"Abel, listen"']


def test_the_brains_page_has_a_card_per_brain_and_its_fields_belong_to_it(world) -> None:
    agent, files, home, _ = world
    files.brains.write_text(TWO_BRAINS)
    blocks = pages.build(agent, files, home, "brains")
    cards = next(b for b in blocks if b.kind == "cards" and b.title == "Brains").cards
    assert [b.of or b.title for b in blocks][:4] == ["Brains", "local", "haiku", "Which brain does what"]
    assert [c.id for c in cards] == ["local", "haiku"] and [c.colour for c in cards] == ["green", "red"]
    assert not any("model" in b for c in cards for b in c.badges)  # the model is the card's second line already
    assert cards[1].sub == "small-one" and "never asks" in cards[1].badges and "on another machine" in cards[1].badges
    for card in cards:
        own = [b for b in blocks if b.of == card.id]
        assert len(own) == 1 and own[0].fields and all(f.id.startswith(f"brains.{card.id}.") for f in own[0].fields)
        assert any(a.run == f"/brain key {card.id}" for r in own[0].rows for a in r.actions)
        assert card.actions == (() if card.current else (pages.Action("Use this brain", f"/brain {card.id}", kind="primary"),))
    assert sum(c.current for c in cards) <= 1
    assert all(b.of in ("", "local", "haiku") for b in blocks)
    assert any(a.run == "/brain add" for b in blocks for r in b.rows for a in r.actions)


def test_a_card_never_carries_a_key(world) -> None:
    from abel_core import keys

    agent, files, home, _ = world
    files.brains.write_text(TWO_BRAINS)
    made_up = "made" + "-up-" + "value"  # assembled: a stand-in for an API key, not one
    keys.save_key("haiku", made_up, files.keys)
    sent = json.dumps(pages.as_message("brains", pages.build(agent, files, home, "brains")))
    assert made_up not in sent and "key stored" in sent


def test_as_message_sends_the_new_parts() -> None:
    card = pages.Card("x", "Title", "sub", "blue", tuple(f"badge number {n} that is much longer than it may be" for n in range(9)), ("of the daily budget", 140),
                      (pages.Action("Use", "/brain x"),), True)  # fmt: skip
    sent = pages.as_message("brains", [pages.Block("cards", "Brains", layout="minor", of="x", help="h", cards=(card,)), pages.Block("text", text="t")])
    first, second = sent["blocks"]
    assert (first["layout"], first["of"], first["help"]) == ("minor", "x", "h") and (second["layout"], second["of"], second["cards"]) == ("wide", "", [])
    one = first["cards"][0]
    assert one["stat"] == {"label": "of the daily budget", "percent": 100} and one["current"] is True and one["colour"] == "blue"
    assert len(one["badges"]) == 6 and all(len(b) <= pages.MAX_BADGE_CHARS for b in one["badges"]) and one["actions"][0]["run"] == "/brain x"
    assert pages.as_message("x", [pages.Block("cards", cards=(pages.Card("y", "T"),))])["blocks"][0]["cards"][0]["stat"] is None
    json.dumps(sent)


def test_the_voice_page_shows_the_online_voices_state_and_never_its_key(world) -> None:
    from abel_core import keys, speech

    agent, files, home, tmp = world
    made_up = "made" + "-up-" + "value"  # assembled: a stand-in for an API key, not one
    keys.save_key(speech.KEY_NAME, made_up, files.keys)
    speech.Usage(agent.audit.path.parent / "speech-usage.json").add(321)
    online = block(pages.build(agent, files, home, "voice"), "Online voice")
    assert "key: stored" in online.rows[0].note and online.rows[0].actions[0].run == "/brain key elevenlabs"
    assert online.rows[1].note == "321 of 20000 characters sent"
    assert made_up not in json.dumps(pages.as_message("voice", pages.build(agent, files, home, "voice")))


# --- how each field is shown ------------------------------------------------------------------------


def _field(**keys):
    return settings.Field(**{"id": "x.y", "label": "L", "kind": "text", "value": "", **keys})


def test_each_kind_of_field_gets_its_control() -> None:
    assert pages.shown_as(_field(kind="switch", value=True))["control"] == "switch"
    assert pages.shown_as(_field(kind="choice", value="a", choices=("a", "b", "c")))["control"] == "segment"
    assert pages.shown_as(_field(kind="choice", value="a", choices=tuple("abcde")))["control"] == "list"
    assert pages.shown_as(_field(kind="choice", value="a", choices=("a" * 30, "b" * 30)))["control"] == "list"
    assert pages.shown_as(_field(kind="list", value=["a"]))["control"] == "chips"
    assert pages.shown_as(_field(kind="folders", value=[]))["control"] == "chips"
    assert pages.shown_as(_field(kind="secret", value="stored"))["control"] == "secret"
    assert pages.shown_as(_field(kind="text", value="x"))["control"] == "text"
    assert pages.shown_as(_field(kind="hologram", value="x"))["control"] == "text"


def test_a_number_with_limits_is_a_slider_with_its_range() -> None:
    shown = pages.shown_as(settings.Field("voice.volume", "How loud she is", "number", 0.4, limits=(0.05, 1.0)))
    assert (shown["control"], shown["min"], shown["max"]) == ("slider", 0.05, 1.0) and 0 < shown["step"] <= 0.01
    pitch = pages.shown_as(settings.Field("voice.blip_pitch", "L", "number", 300.0, limits=(150, 800)))
    assert pitch["control"] == "slider" and pitch["unit"] == "Hz" and pitch["step"] == 5
    assert shown["step"] == 0.01 and pages._step(0.7, 1.5) == 0.01 and pages._step(0.2, 1.2) == 0.01 and pages._step(0, 30) == 0.2


def test_a_number_outside_its_limits_is_not_a_slider() -> None:
    for value in (7.0, None, "abc", True):
        assert pages.shown_as(settings.Field("voice.volume", "L", "number", value, limits=(0.05, 1.0)))["control"] == "number"
    assert pages.shown_as(settings.Field("cloud.budget_per_day", "L", "number", 2.0))["control"] == "number"
    # A range too wide to drag through (characters a month) stays a number to type.
    assert pages.shown_as(settings.Field("voice.eleven_monthly_chars", "L", "number", 20000, limits=(0, 2_000_000)))["control"] == "number"


def test_the_way_she_talks_is_picked_from_cards_and_the_online_one_is_marked() -> None:
    shown = pages.shown_as(settings.Field("voice.sound", "How she talks", "choice", "blips", choices=("blips", "voice", "elevenlabs")))
    assert shown["control"] == "pick" and [o["value"] for o in shown["options"]] == ["blips", "voice", "elevenlabs"]
    assert [o["tone"] for o in shown["options"]] == ["plain", "plain", "out"]
    assert all(o["title"] and o["help"] for o in shown["options"])


def test_badges_say_what_asks_first_and_what_needs_a_restart() -> None:
    assert pages.shown_as(settings.Field("a.b", "L", "switch", False, asks="when switched on", restart=True))["badges"] == ["asks_first", "restart"]
    assert pages.shown_as(_field())["badges"] == []


def test_a_page_message_carries_how_each_field_is_shown() -> None:
    block = pages.Block("fields", "T", fields=(settings.Field("voice.volume", "L", "number", 0.4, limits=(0.05, 1.0)),))
    sent = pages.as_message("voice", [block])["blocks"][0]["fields"][0]
    assert sent["control"] == "slider" and sent["id"] == "voice.volume" and sent["value"] == 0.4
    json.dumps(sent)


def test_the_about_page_names_the_keys_as_they_are_now(world) -> None:
    agent, files, home, _ = world
    keys = {r.text: r.keys for r in block(pages.build(agent, files, home, "about"), "Keys").rows}
    assert keys["Show or hide her"] == ("abel show",) and keys["Open the chat"] == ("abel chat",) and keys["Talk to her"] == ("abel listen",)
    assert keys["Sections"] == ("Ctrl", "1 … 6") and keys["Text size"] == ("Ctrl", "+", "-", "0") and keys["Close the chat box"] == ("Esc",)
    assert "abel panel" not in json.dumps(pages.as_message("about", pages.build(agent, files, home, "about")))


def test_the_microphone_sensitivity_is_drawn_as_a_mark_on_a_meter() -> None:
    field = settings.Field("voice.sensitivity", "Microphone sensitivity", "number", 0.3, limits=(0, 0.95))
    assert pages.shown_as(field) == {"control": "meter", "badges": [], "min": 0, "max": 0.95, "step": 0.01}


# --- the model server's own figures --------------------------------------------------------------------


class _Figures:
    def __init__(self, figures) -> None:
        self._figures = figures

    def figures(self):
        if isinstance(self._figures, Exception):
            raise self._figures
        return self._figures


@pytest.mark.parametrize(("build", "engine", "version"), [
    ({}, {"version": "0.7.3"}, "0.7.3"),
    ({"build": {"version": "0.11.0", "commit": "14a54d7236"}}, {"engine": "0.11.0"}, "0.11.0"),
])
def test_the_server_page_shows_the_servers_figures_and_never_more_than_figures(world, build, engine, version) -> None:
    import time as _time

    agent, files, home, _ = world
    now = _time.time()
    agent.models = _Figures({
        **build,
        "engine": {**engine, "model": "qwen4", "quant": "NVFP4", "context": 32768, "expert_slots": 4124, "expert_total": 10240},
        "live": {"state": "idle", "queued": 0, "slots": {"total": 1, "active": 0}, "tok_s": None},
        "requests": [{"time": now - 400, "duration_s": 5.7, "finish": "stop", "prompt_tokens": 490, "reused": 0, "output_tokens": 378, "decode_tok_s": 104.5},
                     {"time": now - 40, "duration_s": 1.0, "finish": "length", "prompt_tokens": 7000, "reused": 6300, "output_tokens": 53, "decode_tok_s": 112.8, "ttft_s": 0.3,
                      "prompt": "what the user asked \u001b[31m"}, "junk"],
        "totals": {"since": now - 7200, "requests": 250, "prompt": 1000, "reused": 900, "written": 39862, "decode_ms": 313400.0},
        "hardware": {"gpus": [{"util": 14, "temp": 52, "power": 35.0, "power_limit": 180.0, "mem_used": 12 * 2**30, "mem_total": 16 * 2**30, "vram_parts": {"experts": 7 * 2**30, "kv": 2**30}}],
                     "cpu": 5.0, "ram_used": 27 * 2**30, "ram_total": 32 * 2**30, "ram_parts": {"experts": 14 * 2**30}},
        "hardware_static": {"gpus": [{"name": "A graphics card"}]},
    })  # fmt: skip
    blocks = pages.build(agent, files, home, "server")
    cards = {card.title: card for card in blocks[0].cards}
    assert blocks[0].look == "stats" and cards["State"].sub == "Ready" and cards["State"].badges[0] == "qwen4"
    assert cards["Speed"].sub == "112.8 tok/s" and "average 127.2 tok/s" in cards["Speed"].badges[0]  # the newest request's
    assert cards["Requests"].sub == "250" and "2.0 h" in cards["Requests"].badges[0]
    assert cards["Tokens"].sub == "39,862" and cards["Tokens"].stat == ("", 90)
    recent = block(blocks, "Recent requests")
    assert recent.look == "timeline" and [row.result for row in recent.rows] == ["1.0 s", "5.7 s"]  # newest first, junk left out
    assert recent.rows[0].mark == "amber" and "ended: length" in recent.rows[0].more and "6,300 of them from the cache" in recent.rows[0].more
    assert recent.rows[1].mark == "green"
    card = {row.text: row.result for row in block(blocks, "Graphics card").rows}
    assert card == {"Load": "14%", "Temperature": "52 °C", "Power": "35 of 180 W", "Video memory": "12.0 GB of 16.0 GB", "of it the model": "8.0 GB"}
    assert block(blocks, "Graphics card").help == "A graphics card"
    assert {row.text: row.result for row in block(blocks, "This PC").rows}["of it the model"] == "14.0 GB"
    assert {row.text: row.result for row in block(blocks, "Engine").rows} == {
        "Basalt": version, "Precision": "NVFP4", "Context": "32,768 tokens", "Experts on the card": "4,124 of 10,240",
    }
    assert "what the user asked" not in str(pages.as_message("server", blocks))  # sizes and times, never a request's text
    assert "server" in pages.PAGES


@pytest.mark.parametrize(("build", "engine", "expected"), [
    ({"version": "0.11.0"}, {"version": "0.7.3", "engine": "0.9.0"}, "0.11.0"),
    ({"version": ["0.11.0"]}, {"version": "0.7.3", "engine": "0.9.0"}, "0.7.3"),
    ({"version": "  "}, {"version": None, "engine": "0.11.0"}, "0.11.0"),
    (None, {"version": False, "engine": "v0.11.0-rc.1"}, "v0.11.0-rc.1"),
    ({"version": "\n0.11.0+1234567890123456\t"}, {}, "0.11.0+123456789012…"),
])
def test_server_page_uses_the_first_valid_basalt_version(world, build, engine, expected) -> None:
    agent, files, home, _ = world
    agent.models = _Figures({"totals": {}, "build": build, "engine": engine})
    rows = block(pages.build(agent, files, home, "server"), "Engine").rows
    assert [row.result for row in rows if row.text == "Basalt"] == [expected]


@pytest.mark.parametrize("engine", ["cuda", "qwen4", "Basalt 0.11.0", "0.11.0 unrelated", "123", 11, {}, [], None])
def test_server_page_ignores_non_versions(world, engine) -> None:
    agent, files, home, _ = world
    agent.models = _Figures({"totals": {}, "build": {"version": "unknown"}, "engine": {"version": {}, "engine": engine}})
    blocks = pages.build(agent, files, home, "server")
    assert blocks[0].look == "stats" and all(b.title != "Engine" for b in blocks)


@pytest.mark.parametrize("engine", [None, [], {}, {"model": None, "context": 0, "expert_slots": 0, "expert_total": 0}])
def test_server_page_shows_the_build_without_a_loaded_model(world, engine) -> None:
    agent, files, home, _ = world
    agent.models = _Figures({"totals": {}, "live": {"state": "unloaded"}, "build": {"version": "0.11.0"}, "engine": engine})
    blocks = pages.build(agent, files, home, "server")
    assert blocks[0].cards[0].sub == "Unloaded"
    info = block(blocks, "Engine")
    assert [(row.text, row.result) for row in info.rows] == [("Basalt", "0.11.0")]
    assert "loaded model" not in info.help


@pytest.mark.parametrize(("engine", "expected"), [
    ({"quant": "NVFP4", "context": 262144, "expert_slots": 0, "expert_total": 10240},
     {"Precision": "NVFP4", "Context": "262,144 tokens", "Experts on the card": "0 of 10,240"}),
    ({"quant": "\x1bNVFP4\n" + "x" * 30, "context": False}, {"Precision": "NVFP4 xxxxxxxxxxxxx…"}),
    ({"quant": ["NVFP4"], "context": 8192, "expert_slots": -1, "expert_total": None}, {"Context": "8,192 tokens"}),
    ({"quant": "NVFP4", "context": 10**400, "expert_slots": 2.5, "expert_total": float("inf")}, {"Precision": "NVFP4"}),
    ({"quant": {}, "context": float("nan"), "expert_slots": True, "expert_total": 32}, {"Experts on the card": "– of 32"}),
    ({"quant": None, "context": -5, "expert_slots": 8, "expert_total": "32"}, {"Experts on the card": "8 of –"}),
])
def test_server_page_keeps_available_engine_figures_without_a_version(world, engine, expected) -> None:
    agent, files, home, _ = world
    agent.models = _Figures({"totals": {}, "build": [], "engine": engine})
    blocks = pages.build(agent, files, home, "server")
    assert {row.text: row.result for row in block(blocks, "Engine").rows} == expected


def test_the_server_page_survives_a_server_that_is_away_bare_or_strange(world) -> None:
    from abel_core.models import ModelError

    agent, files, home, _ = world
    agent.models = _Figures(ModelError("server_unavailable", "away"))
    assert "not answering" in pages.build(agent, files, home, "server")[0].text
    agent.models = _Figures(None)
    assert "no figures" in pages.build(agent, files, home, "server")[0].text
    agent.models = _Figures({"totals": {}, "live": "x", "requests": None, "hardware": {"gpus": [7, {"util": "many", "mem_used": float("nan")}]}, "engine": []})
    blocks = pages.build(agent, files, home, "server")
    assert blocks[0].look == "stats" and {row.text: row.result for row in block(blocks, "Graphics card").rows}["Load"] == "–%"
    agent.models = None
    assert "no model server" in pages.build(agent, files, home, "server")[0].text.lower()


def test_the_server_page_draws_the_experts_and_the_tokens_per_request(world) -> None:
    import time as _time

    agent, files, home, _ = world
    now = _time.time()
    agent.models = _Figures({
        "totals": {"requests": 2}, "live": {"state": "idle"},
        "requests": [{"time": now - 5, "prompt_tokens": 1000, "reused": 900, "output_tokens": 40}, {"time": now - 50, "prompt_tokens": 300, "reused": 500, "output_tokens": 700}],
        "experts_map": {"total": 10240, "tier": [0, 2, 9, 0], "recent": [10.0, 40.0, 0.0, "x"], "routed": [0.0, 3.0, 0.0, 0.0]},
    })  # fmt: skip
    blocks = pages.build(agent, files, home, "server")
    experts, chart = block(blocks, "Experts"), block(blocks, "Tokens per request")
    assert experts.look == "map" and experts.numbers == ((0.0, 2.0, 3.0, 0.0), (0.25, 1.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0))
    assert "4 of the model's 10,240 experts" in experts.help and "(2 of these)" in experts.help
    assert chart.look == "chart" and chart.numbers == ((0.0, 100.0), (700.0, 40.0))  # oldest first; read = what the cache did not have
    sent = pages.as_message("server", blocks)["blocks"]
    assert [b["numbers"] for b in sent if b["look"] == "map"] == [[[0.0, 2.0, 3.0, 0.0], [0.25, 1.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0]]]
    agent.models = _Figures({"totals": {}, "experts_map": {"tier": [0, 1], "recent": [1.0], "routed": []}})
    assert all(b.look != "map" for b in pages.build(agent, files, home, "server"))  # lists that do not match: no map
    long = pages.Block("rows", "x", look="map", numbers=(tuple(float(n) for n in range(5000)), (float("nan"), 1.0)))
    numbers = pages.as_message("server", [long])["blocks"][0]["numbers"]
    assert len(numbers[0]) == pages.MAX_NUMBERS and numbers[1] == [1.0]


def test_every_setting_the_model_server_takes_from_her_is_explained() -> None:
    from abel_core import direct, llm

    assert set(llm.SAMPLING) <= set(pages._SERVER_SHOWN) and set(pages._SERVER_SHOWN) <= set(pages._EXPLAINED)
    listed = [direct.ServerSetting(key, "not set", "", None) for key in llm.SAMPLING]
    tiles = pages._server_tiles(listed)
    assert [tile.title for tile in tiles] == ["Sampling", "Thinking", "Repetition"]
    assert not {"sampling.tfs", "sampling.typical", "sampling.top_a", "sampling.xtc_probability"} & set(llm.SAMPLING)  # the server refuses these as it is started
    sent = pages.as_message("models", tiles)["blocks"]
    fields = {f["id"]: f for tile in sent for f in tile["fields"]}
    assert len(fields) == len(llm.SAMPLING) and all(len(f["explain"]) > 60 and f["unset"] for f in fields.values())
    assert fields["server.sampling.repetition_penalty"]["control"] == "slider" and fields["server.sampling.seed"]["control"] == "number"
    for key, (_, _, _, limits, _, _, _) in pages._SERVER_SHOWN.items():
        if key in llm.SAMPLING and limits is not None:
            assert (llm.SAMPLING[key][2], llm.SAMPLING[key][3])[0] <= limits[0] and limits[1] <= llm.SAMPLING[key][3]  # a slider never offers what is refused


def test_the_log_words_the_desk(world) -> None:
    agent, files, home, _ = world
    agent.audit.log("project_new", project=1, folder="~/lab")
    agent.audit.log("terminal_start", terminal="t7", kind="shell", command="private words")
    agent.audit.log("terminal_typed", terminal="t7", bytes=412)
    agent.audit.log("terminal_end", terminal="t7", code=3)
    agent.audit.log("terminal_end", terminal="t8", code=None)
    agent.audit.log("project_forget", project=1)
    built = pages.build(agent, files, home, "log")
    rows = block(built, "Today").rows
    assert [(r.text, r.note, r.result) for r in rows] == [
        ("Project forgotten", "", ""), ("Terminal ended", "t8", ""), ("Terminal ended", "t7", "code 3"),
        ("You typed in a terminal", "t7", "412 bytes"), ("Terminal started", "t7", ""), ("Project added", "", "")]  # fmt: skip
    assert all((r.mark, r.tone) == ("white", "") for r in rows)
    sent = json.dumps(pages.as_message("log", built))
    assert "private words" not in sent and "~/lab" not in sent
