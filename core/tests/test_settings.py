"""Tests for the settings model: described fields, the table that says which change widens, one change at a time."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from abel_core import settings, toml_out
from abel_core.permissions import DONT_ASK_TOOLS, Policy
from abel_core.settings import Files, SettingsError

KINDS = {"switch", "choice", "number", "text", "list", "folders", "secret"}


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    for folder in ["Vault", "Notes", "project", "ws", "map", "other", ".ssh"]:
        (home / folder).mkdir(parents=True)
    (tmp_path / "etc").mkdir()
    return home


@pytest.fixture
def files(tmp_path: Path) -> Files:
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    return Files(policy=cfg / "policy.toml", cloud=cfg / "cloud.toml", brains=cfg / "brains.toml", voice=cfg / "voice.toml", keys=cfg / "keys.toml")


def put(path: Path, field: str, value) -> None:
    """Write a settings file by hand that holds just this one value."""
    table, key = field.rsplit(".", 1)
    path.write_text(toml_out.dumps({table: {key: value}}, "x").split("\n", 2)[2] if value is not None else "")


def test_the_snapshot_describes_every_policy_setting(files, home) -> None:
    sections = {s.id: s for s in settings.snapshot(files, home)}
    assert {"assistant", "deny", "local_only", "dont_ask"} <= set(sections)
    fields = [f for s in sections.values() for f in s.fields]
    ids = [f.id for f in fields]
    assert {"assistant.address", "assistant.notes_file", "assistant.system_map", "assistant.editable", "deny.paths", "deny.names", "local_only.paths"} <= set(ids)
    assert [i for i in ids if i.startswith("dont_ask.")] == [f"dont_ask.{t}" for t in DONT_ASK_TOOLS]
    assert all(f.label and f.kind in KINDS and f.help for f in fields) and all(s.title for s in sections.values())
    by_id = {f.id: f for f in fields}
    assert by_id["deny.paths"].value == [] and by_id["dont_ask.add_note"].value is False and by_id["dont_ask.open_app"].value is True and by_id["assistant.address"].value is None
    assert "remove" in by_id["deny.paths"].asks and by_id["assistant.address"].asks == ""
    assert ".ssh" not in str(by_id["deny.paths"].value)  # the built-in list is not among the editable values


@pytest.mark.parametrize(("field", "old", "new", "widens"), [
    ("assistant.address", "sir", "boss", False), ("assistant.address", None, "boss", False),
    ("deny.paths", ["~/Vault", "~/other"], ["~/Vault"], True), ("deny.paths", ["~/Vault"], ["~/Vault", "~/other"], False),
    ("deny.paths", ["~/Vault"], ["~/other"], True),  # one removed and one added: the removal asks
    ("deny.names", ["*.bak"], [], True), ("deny.names", [], ["*.bak"], False),
    ("local_only.paths", ["~/Vault"], [], True), ("local_only.paths", [], ["~/Vault"], False),
    ("dont_ask.open_app", False, True, True), ("dont_ask.open_app", True, False, False),
    ("assistant.editable", ["~/Vault"], ["~/Vault", "~/Notes"], True), ("assistant.editable", ["~/Vault", "~/Notes"], ["~/Vault"], False),
    ("assistant.notes_file", None, "~/notes.md", True), ("assistant.notes_file", "~/notes.md", None, False), ("assistant.notes_file", "~/a.md", "~/b.md", True),
    ("assistant.system_map", "~/map", "~/other", True), ("assistant.system_map", "~/map", None, True), ("assistant.system_map", None, "~/map", True),
])  # fmt: skip
def test_the_table_says_which_changes_widen(files, home, field, old, new, widens) -> None:
    put(files.policy, field, old)
    before = files.policy.read_bytes()
    planned = settings.plan(files, home, field, new)
    assert planned.widens is widens and planned.field == field
    assert (planned.old, planned.new) == (old if old is not None else planned.old, new)
    details = dict(planned.details)
    assert details["Setting"] and "Now" in details and "After" in details
    assert ("This lets" in details) is widens
    assert files.policy.read_bytes() == before  # planning writes nothing


def test_a_field_the_table_does_not_know_asks_in_both_directions() -> None:
    for unknown in ["cloud.something_new", "brains.x.something_new", "newsection.key", "assistant.something"]:
        assert settings.rule_for(unknown) is settings.BOTH, unknown
    assert settings.rule_for("dont_ask.open_app") is settings.TURNED_ON and settings.rule_for("brains.any-name_2.ask") is settings.LESS_ASKING
    assert settings.rule_for("voice.volume") is settings.NEVER and settings.rule_for("deny.paths") is settings.REMOVED


def test_each_rule_on_its_own() -> None:
    assert settings.ADDED([], ["a"]) and not settings.ADDED(["a", "b"], ["a"]) and settings.ADDED(None, ["a"])
    assert settings.REMOVED(["a"], []) and not settings.REMOVED(["a"], ["a", "b"]) and settings.REMOVED(["a"], None)
    assert settings.TURNED_ON(False, True) and settings.TURNED_ON(None, True) and not settings.TURNED_ON(True, False) and not settings.TURNED_ON(True, True)
    assert settings.RAISED(1.0, 2.0) and not settings.RAISED(2.0, 1.0) and settings.RAISED(1.0, None) and settings.RAISED(None, 1.0)
    assert settings.LESS_ASKING("always", "session") and settings.LESS_ASKING("session", "never") and settings.LESS_ASKING(None, "never")
    assert not settings.LESS_ASKING("never", "session") and not settings.LESS_ASKING("session", "always")
    assert settings.SET(None, "x") and settings.SET("x", "y") and not settings.SET("x", None)
    assert settings.BOTH("a", "b") and settings.BOTH("a", None) and not settings.NEVER("a", "b")


def test_writing_makes_the_change_and_undoing_restores_the_bytes(files, home) -> None:
    files.policy.write_text('# by hand\n[assistant]\naddress = "sir"\n\n[deny]\npaths = ["~/Vault"]\n')
    before = files.policy.read_bytes()
    planned = settings.plan(files, home, "assistant.address", "boss")
    settings.write(planned)
    loaded = Policy.load(home=home, config_path=files.policy)
    assert loaded.address == "boss" and (home / "Vault") in loaded.deny_paths  # the rest of the file is kept
    assert files.policy.read_text().startswith(toml_out.HEADER_MARK)
    assert files.policy.with_name("policy.toml.by-hand").read_bytes() == before
    settings.undo(planned)
    assert files.policy.read_bytes() == before


@pytest.mark.parametrize(("field", "value"), [
    ("assistant.editable", ["relative/path"]), ("assistant.address", "x" * 500), ("dont_ask.open_app", "yes"), ("deny.paths", "not a list"),
    ("deny.paths", ["~/Vault", 5]), ("deny.names", ["a/b"]), ("assistant.notes_file", 7), ("assistant.editable", [""]), ("dont_ask.open_app", None),
    ("assistant.notes_file", "no/slash/start"), ("deny.paths", [["nested"]]),
])  # fmt: skip
def test_a_value_the_loader_would_refuse_is_refused_with_its_reason(files, home, field, value) -> None:
    files.policy.write_text('[assistant]\naddress = "sir"\n')
    before = files.policy.read_bytes()
    with pytest.raises(SettingsError) as refused:
        settings.plan(files, home, field, value)
    assert refused.value.code == "bad_value" and str(refused.value) and str(files.policy.parent) not in str(refused.value)
    assert files.policy.read_bytes() == before


def test_an_unknown_setting_and_an_unchanged_value_are_refused(files, home) -> None:
    files.policy.write_text('[assistant]\naddress = "sir"\n\n[dont_ask]\nopen_app = true\n')
    for unknown in ["dont_ask.git_push", "nosuch.key", "deny", "", "assistant.", "deny.paths.more", "dont_ask.*"]:
        with pytest.raises(SettingsError) as refused:
            settings.plan(files, home, unknown, True)
        assert refused.value.code == "unknown_setting", unknown
    for field, same in [("assistant.address", "sir"), ("dont_ask.open_app", True), ("deny.paths", []), ("dont_ask.remember", False), ("assistant.notes_file", None)]:
        with pytest.raises(SettingsError) as refused:
            settings.plan(files, home, field, same)
        assert refused.value.code == "unchanged", field


def test_a_hand_edit_made_after_the_snapshot_is_kept(files, home) -> None:
    files.policy.write_text('[assistant]\naddress = "sir"\n')
    settings.snapshot(files, home)
    files.policy.write_text('[assistant]\naddress = "sir"\n\n[deny]\npaths = ["~/other"]\n')  # the owner edits the file meanwhile
    settings.write(settings.plan(files, home, "assistant.address", "boss"))
    assert tomllib.loads(files.policy.read_text()) == {"assistant": {"address": "boss"}, "deny": {"paths": ["~/other"]}}


def test_a_hand_edit_made_while_the_card_is_open_is_not_overwritten(files, home) -> None:
    files.policy.write_text('[assistant]\naddress = "sir"\n')
    planned = settings.plan(files, home, "assistant.address", "boss")  # the card asks now
    edited = '[assistant]\naddress = "sir"\n\n[deny]\npaths = ["~/other"]\n'
    files.policy.write_text(edited)  # the owner edits the file meanwhile
    with pytest.raises(SettingsError) as refused:
        settings.write(planned)
    assert refused.value.code == "changed" and files.policy.read_text() == edited


def test_a_file_that_is_broken_by_hand_is_reported_not_overwritten(files, home) -> None:
    files.policy.write_text("this is [not toml\n")
    with pytest.raises(SettingsError) as refused:
        settings.plan(files, home, "assistant.address", "boss")
    assert refused.value.code == "bad_file" and files.policy.read_text() == "this is [not toml\n"
    with pytest.raises(SettingsError):
        settings.snapshot(files, home)


def test_the_built_in_denylist_cannot_be_reached(files, home) -> None:
    with pytest.raises(SettingsError) as refused:
        settings.plan(files, home, "deny.paths", [])  # the owner added nothing: there is nothing to remove
    assert refused.value.code == "unchanged"
    settings.write(settings.plan(files, home, "deny.names", ["*.bak"]))
    settings.write(settings.plan(files, home, "deny.names", []))
    loaded = Policy.load(home=home, config_path=files.policy)
    assert not loaded.is_readable(home / ".ssh") and (home / ".ssh") in loaded.deny_paths


def test_a_cleared_value_leaves_no_key_behind(files, home) -> None:
    files.policy.write_text('[assistant]\naddress = "sir"\nnotes_file = "~/n.md"\n\n[dont_ask]\nadd_note = true\n')
    settings.write(settings.plan(files, home, "assistant.notes_file", None))
    settings.write(settings.plan(files, home, "dont_ask.add_note", False))
    assert tomllib.loads(files.policy.read_text()) == {"assistant": {"address": "sir"}, "dont_ask": {}}


# --- cloud and brain settings; adding and removing a brain ---------------------------------------------

from abel_core import keys  # noqa: E402
from abel_core.brains import Brains  # noqa: E402
from abel_core.cloud import CloudConfig  # noqa: E402

BRAINS = {
    "defaults": {"chat": "local", "cloud": "claude"},
    "brains.local": {"kind": "tools", "url": "http://127.0.0.1:8080/v1"},
    "brains.local2": {"kind": "tools", "url": "http://127.0.0.1:1234/v1"},
    "brains.far": {"kind": "tools", "url": "https://a.example/v1", "location": "remote", "model": "far-1", "key": "farkey", "tools": ["files", "git"]},
    "brains.claude": {"kind": "claude-code", "model": "sonnet", "budget_per_request": 0.5, "timeout_s": 300.0},
    "brains.haiku": {"kind": "claude-code", "model": "haiku", "modes": ["read_only"]},
    "brains.codex": {"kind": "codex"},
}
CLOUD = {"cloud": {"currency": "EUR", "usd_per_unit": 1.1, "budget_per_request": 0.5, "budget_per_day": 2.0, "workspace": "~/ws", "allowed_domains": ["a.example"]}}


def lay_out(files: Files, field: str | None = None, value=None) -> None:
    """The usual brains and cloud files, with one field set to ``value`` first."""
    import copy

    brains, cloud = copy.deepcopy(BRAINS), copy.deepcopy(CLOUD)
    if field is not None:
        table, key = field.rsplit(".", 1)
        target = cloud if table == "cloud" else brains
        if value is None or value == []:  # "nothing" is written by leaving the key out
            target[table].pop(key, None)
        else:
            target[table][key] = value
    files.brains.write_text(toml_out.dumps(brains, "x"))
    files.cloud.write_text(toml_out.dumps(cloud, "x"))


@pytest.mark.parametrize(("field", "old", "new", "widens"), [
    ("brains.claude.ask", "always", "session", True), ("brains.claude.ask", "session", "never", True), ("brains.claude.ask", "never", "always", False),
    ("brains.claude.modes", ["read_only"], ["read_only", "full"], True), ("brains.claude.modes", ["read_only", "workspace"], ["read_only"], False),
    ("brains.claude.folders", [], ["~/project"], True), ("brains.claude.folders", ["~/project"], [], False),
    ("brains.claude.local_only", False, True, True), ("brains.claude.local_only", True, False, False),
    ("brains.claude.budget_per_request", 0.5, 1.0, True), ("brains.claude.budget_per_request", 1.0, 0.5, False), ("brains.claude.budget_per_request", 0.5, None, True),
    ("brains.far.url", "https://a.example/v1", "https://b.example/v1", True),
    ("brains.claude.model", "sonnet", "opus", True), ("brains.far.tools", ["files", "git"], ["files"], True), ("brains.claude.timeout_s", 300.0, 60.0, True),
    ("brains.far.ask", "always", "never", True), ("brains.far.model", "far-1", "far-2", True),
    ("cloud.budget_per_day", 2.0, 5.0, True), ("cloud.budget_per_day", 5.0, 2.0, False), ("cloud.budget_per_request", 0.5, 0.25, False),
    ("cloud.allowed_domains", ["a.example"], ["a.example", "b.example"], True), ("cloud.allowed_domains", ["a.example", "b.example"], ["a.example"], False),
    ("cloud.workspace", "~/ws", "~/other", True), ("cloud.usd_per_unit", 1.1, 1.2, True), ("cloud.usd_per_unit", 1.2, 1.1, True), ("cloud.currency", "EUR", "GBP", True),
    ("cloud.timeout_s", 300.0, 100.0, True), ("cloud.default_model", "sonnet", "opus", True),
    ("defaults.rest", None, "haiku", True), ("defaults.rest", "haiku", None, False), ("defaults.cloud", "claude", "codex", True), ("defaults.chat", "local", "local2", False),
])  # fmt: skip
def test_the_table_for_cloud_and_brain_settings(files, home, field, old, new, widens) -> None:
    lay_out(files, field, old)
    planned = settings.plan(files, home, field, new)
    assert planned.widens is widens, (field, old, new)
    assert planned.old == old and ("This lets" in dict(planned.details)) is widens
    settings.write(planned)  # and what was planned loads
    Brains.load(config_path=files.brains, env={})
    CloudConfig.load(home, config_path=files.cloud)
    by_id = {f.id: f for s in settings.snapshot(files, home) for f in s.fields}
    assert by_id[field].value == new


def test_the_snapshot_has_a_section_per_brain_with_that_kinds_fields(files, home) -> None:
    lay_out(files)
    sections = {s.id: s for s in settings.snapshot(files, home)}
    assert {"cloud", "defaults", "brains.local", "brains.far", "brains.claude", "brains.codex"} <= set(sections)
    ids = {s: [f.id.rsplit(".", 1)[1] for f in sections[s].fields] for s in sections}
    assert "url" in ids["brains.local"] and "ask" not in ids["brains.local"] and "modes" not in ids["brains.local"]  # on this machine: no trust settings
    assert {"url", "tools", "ask", "folders", "local_only", "key"} <= set(ids["brains.far"]) and "modes" not in ids["brains.far"]
    assert {"model", "modes", "ask", "folders", "local_only", "budget_per_request", "timeout_s"} <= set(ids["brains.claude"]) and "url" not in ids["brains.claude"]
    assert "budget_per_request" not in ids["brains.codex"] and "modes" in ids["brains.codex"]
    by_id = {f.id: f for s in sections.values() for f in s.fields}
    assert by_id["brains.codex.modes"].choices == ("read_only", "workspace") and by_id["brains.claude.modes"].choices == ("read_only", "workspace", "full")
    assert by_id["brains.claude.modes"].value == ["read_only", "workspace"] and by_id["brains.claude.ask"].value == "always"  # what applies when not written
    assert by_id["defaults.chat"].choices == ("local", "local2") and set(by_id["defaults.cloud"].choices) == {"claude", "haiku", "codex"}
    assert set(by_id["defaults.rest"].choices) == {"far", "claude", "haiku", "codex"} and by_id["defaults.rest"].value is None
    assert by_id["cloud.budget_per_day"].value == 2.0 and all(f.label and f.help and f.kind in KINDS for f in by_id.values())


def test_codex_cannot_be_given_full_mode_and_has_no_budget_field(files, home) -> None:
    lay_out(files)
    with pytest.raises(SettingsError) as refused:
        settings.plan(files, home, "brains.codex.modes", ["read_only", "full"])
    assert refused.value.code == "bad_value"
    for field in ["brains.codex.budget_per_request", "brains.local.ask", "brains.claude.url", "brains.claude.kind", "brains.far.location", "brains.nosuch.model"]:
        with pytest.raises(SettingsError) as unknown:
            settings.plan(files, home, field, 1.0)
        assert unknown.value.code == "unknown_setting", field


@pytest.mark.parametrize(("field", "value"), [
    ("brains.far.url", "http://b.example/v1"),  # it uses a key: https only
    ("brains.far.url", "not a url"), ("brains.claude.model", "bad model name"), ("brains.claude.ask", "sometimes"), ("brains.claude.modes", ["sideways"]),
    ("brains.claude.budget_per_request", -1), ("brains.claude.folders", ["relative"]), ("cloud.currency", "euros"), ("cloud.budget_per_day", 0),
    ("cloud.currency", "USD"),  # a rate is set: the loader says what to do
    ("defaults.cloud", "local"), ("defaults.rest", "local"), ("defaults.chat", "claude"), ("defaults.chat", None),
])  # fmt: skip
def test_bad_cloud_and_brain_values_are_refused(files, home, field, value) -> None:
    lay_out(files)
    before = files.brains.read_bytes(), files.cloud.read_bytes()
    with pytest.raises(SettingsError) as refused:
        settings.plan(files, home, field, value)
    assert refused.value.code in ("bad_value", "not_allowed") and str(files.brains.parent) not in str(refused.value)
    assert (files.brains.read_bytes(), files.cloud.read_bytes()) == before


@pytest.mark.parametrize("workspace", ["~", "~/.ssh", "/tmp/elsewhere", "~/.ssh/inner"])
def test_a_workspace_that_would_not_work_is_refused_before_any_card(files, home, workspace) -> None:
    lay_out(files)
    with pytest.raises(SettingsError) as refused:
        settings.plan(files, home, "cloud.workspace", workspace)
    assert refused.value.code == "not_allowed"


def test_a_default_chat_brain_must_be_on_this_machine(files, home) -> None:
    lay_out(files)
    with pytest.raises(SettingsError) as refused:
        settings.plan(files, home, "defaults.chat", "far")
    assert refused.value.code == "not_allowed" and "this machine" in str(refused.value)


def test_adding_a_brain(files, home) -> None:
    lay_out(files)
    local = settings.plan_add_brain(files, home, "qwen", {"kind": "tools", "url": "http://localhost:1234/v1"})
    assert local.widens is False and local.field == "brains.qwen" and "qwen" in dict(local.details)["Will be written"]
    for name, values in [("venice", {"kind": "tools", "url": "https://api.venice.example/v1", "location": "remote", "model": "m1", "key": "venice"}),
                         ("claude2", {"kind": "claude-code"}), ("codex2", {"kind": "codex"})]:  # fmt: skip
        planned = settings.plan_add_brain(files, home, name, values)
        assert planned.widens is True and "leave" in dict(planned.details)["This lets"], name
    before = files.brains.read_bytes()
    for name, values in [("claude", {"kind": "codex"}), ("Bad Name", {"kind": "codex"}), ("x", {"kind": "codex", "nosuch": 1}), ("add", {"kind": "codex"}),
                         ("y", {"kind": "tools", "url": "http://far.example/v1", "location": "remote", "model": "m", "key": "k"}), ("z", {"kind": "codex", "modes": ["full"]}),
                         ("w", {"kind": "tools", "url": "https://far.example/v1"}), ("v", {})]:  # fmt: skip
        with pytest.raises(SettingsError):
            settings.plan_add_brain(files, home, name, values)
    assert files.brains.read_bytes() == before
    settings.write(settings.plan_add_brain(files, home, "codex2", {"kind": "codex", "model": "gpt-5.5-codex"}))
    after = Brains.load(config_path=files.brains, env={})
    assert after.all["codex2"].kind == "codex" and list(after.all)[:-1] == list(Brains.load(config_path=files.brains.with_name("brains.toml.bak"), env={}).all)


def test_adding_the_first_brain_when_there_is_no_file_writes_one(files, home) -> None:
    planned = settings.plan_add_brain(files, home, "codex", {"kind": "codex"})
    settings.write(planned)
    assert set(Brains.load(config_path=files.brains, env={}).all) == {"local", "codex"}


def test_removing_a_brain_is_refused_for_the_ones_he_depends_on(files, home) -> None:
    lay_out(files, "defaults.rest", "haiku")
    for name, role in [("local", "starts"), ("claude", "/cloud"), ("haiku", "rest")]:
        with pytest.raises(SettingsError) as refused:
            settings.plan_remove_brain(files, home, name)
        assert refused.value.code == "not_allowed" and role in str(refused.value), name
    with pytest.raises(SettingsError) as unknown:
        settings.plan_remove_brain(files, home, "nosuch")
    assert unknown.value.code == "unknown_setting"
    planned = settings.plan_remove_brain(files, home, "codex")
    assert planned.widens is False and planned.field == "brains.codex"
    settings.write(planned)
    left = Brains.load(config_path=files.brains, env={})
    assert "codex" not in left.all and left.all["far"].tools == ("files", "git") and left.rest == "haiku"  # the others are untouched
    assert settings.removable(files, home) == ["local2", "far"]


def test_the_key_field_says_only_whether_a_key_is_stored(files, home) -> None:
    lay_out(files)
    by_id = lambda: {f.id: f for s in settings.snapshot(files, home) for f in s.fields}  # noqa: E731
    assert by_id()["brains.far.key_stored"].value == "none" and by_id()["brains.far.key_stored"].kind == "secret"
    keys.save_key("farkey", "sk-not-a-real-key-123", files.keys)
    assert by_id()["brains.far.key_stored"].value in ("stored, sealed", "stored, not sealed")
    assert "sk-not-a-real-key-123" not in repr(settings.snapshot(files, home))
    with pytest.raises(SettingsError) as refused:
        settings.plan(files, home, "brains.far.key_stored", "sk-something")
    assert refused.value.code == "not_allowed"


def test_a_change_to_one_brain_leaves_every_other_brain_as_it_was(files, home) -> None:
    lay_out(files)
    before = Brains.load(config_path=files.brains, env={})
    settings.write(settings.plan(files, home, "brains.claude.ask", "session"))
    after = Brains.load(config_path=files.brains, env={})
    assert after.all["claude"].ask == "session" and (after.chat, after.cloud, after.rest) == (before.chat, before.cloud, before.rest)
    assert {n: b for n, b in after.all.items() if n != "claude"} == {n: b for n, b in before.all.items() if n != "claude"}
    assert list(after.all) == list(before.all)


def test_without_a_brains_file_brain_settings_are_not_offered(files, home) -> None:
    sections = {s.id for s in settings.snapshot(files, home)}
    assert "cloud" in sections and not any(s.startswith("brains.") for s in sections) and "defaults" not in sections
    with pytest.raises(SettingsError):
        settings.plan(files, home, "brains.local.model", "x")


# --- voice settings ----------------------------------------------------------------------------------

VOICE_TOML = 'sound = "blips"\nblip_pitch = 300\nvoice = "en_GB-alan-medium"\nvolume = 0.4\nspeak = "all"\nwake_word = false\n'


def voice_fields(files, home) -> dict:
    return {f.id: f for s in settings.snapshot(files, home) if s.id == "voice" for f in s.fields}


def test_every_voice_setting_is_listed_with_its_value_and_never_asks(files, home) -> None:
    files.voice.write_text("# mine\n" + VOICE_TOML)
    fields = voice_fields(files, home)
    assert set(fields) == {f"voice.{k}" for k in ("sound", "blip_pitch", "voice", "volume", "pace", "expression", "speak", "wake_word", "microphone", "model", "words",
                                                    "sensitivity", "live_words", "eleven_voice", "eleven_model", "eleven_monthly_chars")}  # fmt: skip
    assert (fields["voice.sound"].value, fields["voice.volume"].value, fields["voice.speak"].value) == ("blips", 0.4, "all")
    assert fields["voice.pace"].value == 1.0 and fields["voice.wake_word"].value is False and fields["voice.microphone"].value is None  # what applies when not written
    assert fields["voice.sound"].choices == ("blips", "voice", "elevenlabs") and fields["voice.speak"].choices == ("spoken", "all", "none")
    asking = {name for name, f in fields.items() if f.asks}
    assert asking == {"voice.sound", "voice.eleven_monthly_chars", "voice.wake_word"}  # what sends text out, lets more of it out, or opens the microphone for good
    assert all(f.label and f.help for f in fields.values())


@pytest.mark.parametrize(("field", "new"), [("voice.volume", 0.7), ("voice.sound", "voice"), ("voice.wake_word", True), ("voice.speak", "none"),
                                            ("voice.blip_pitch", 450), ("voice.pace", 1.2), ("voice.microphone", "alsa_input.usb-Mic_1.mono"), ("voice.voice", "en_US-amy-medium")])  # fmt: skip
def test_a_voice_change_is_written_flat_and_reads_back(files, home, field, new) -> None:
    files.voice.write_text(VOICE_TOML)
    planned = settings.plan(files, home, field, new)
    assert planned.widens is (field == "voice.wake_word")  # only opening the microphone for good asks
    settings.write(planned)
    data = tomllib.loads(files.voice.read_text())
    assert data[field.split(".")[1]] == new and data["sound"] in ("blips", "voice") and not any(isinstance(v, dict) for v in data.values())  # no tables: the voice service reads flat keys
    assert voice_fields(files, home)[field].value == new


@pytest.mark.parametrize(("field", "bad"), [("voice.volume", 0.0), ("voice.volume", 1.5), ("voice.volume", "loud"), ("voice.volume", True), ("voice.sound", "beeps"),
                                            ("voice.speak", "sometimes"), ("voice.blip_pitch", 100), ("voice.blip_pitch", 900), ("voice.pace", 0.1), ("voice.expression", 2),
                                            ("voice.voice", "../../etc/passwd"), ("voice.voice", "alan"), ("voice.microphone", "a b; rm"), ("voice.wake_word", "yes"),
                                            ("voice.model", "gigantic"), ("voice.volume", None), ("voice.sound", None)])  # fmt: skip
def test_voice_values_out_of_range_are_refused(files, home, field, bad) -> None:
    files.voice.write_text(VOICE_TOML)
    with pytest.raises(SettingsError) as refused:
        settings.plan(files, home, field, bad)
    assert refused.value.code == "bad_value" and files.voice.read_text() == VOICE_TOML


def test_the_core_and_the_voice_service_agree_on_the_keys() -> None:
    import re

    source = (Path(__file__).parents[2] / "voice/src/abel_voice/engines.py").read_text()
    known = set(re.findall(r'"([a-z_]+)"', re.search(r"unknown = set\(data\) - \{([^}]*)\}", source).group(1)))
    assert known == {spec.key for spec in settings._VOICE_SPECS} and len(known) == 16
    for name, pattern in [("_VOICE_RE", settings._VOICE_NAME), ("_SOURCE_RE", settings._SOURCE_NAME)]:
        assert re.search(rf'^{name} = re\.compile\(r"(.*)"\)$', source, re.M).group(1) == pattern.pattern, name
    assert re.search(r'^_WORD_RE = re\.compile\(r"(.*)"\)$', source, re.M).group(1) == settings._HEARD_WORD.pattern
    assert "MAX_WORDS = 40" in source and {spec.key: spec.limits for spec in settings._VOICE_SPECS}["words"] == (0, 40)
    hearing = (Path(__file__).parents[2] / "voice/src/abel_voice/hearing.py").read_text()
    assert "SENSITIVITY_HIGH = 0.95 " in hearing and {spec.key: spec.limits for spec in settings._VOICE_SPECS}["sensitivity"] == (0, 0.95)


def test_the_microphone_sensitivity_is_a_mark_that_never_asks(files, home) -> None:
    files.voice.write_text(VOICE_TOML)
    assert voice_fields(files, home)["voice.sensitivity"].value == 0.0  # not written: she learns the room
    planned = settings.plan(files, home, "voice.sensitivity", 0.45)
    assert planned.widens is False  # it changes what she takes for speech, not what she may do
    settings.write(planned)
    assert "sensitivity = 0.45" in files.voice.read_text() and voice_fields(files, home)["voice.sensitivity"].value == 0.45
    for bad in (0.99, -0.1, "high", True):
        with pytest.raises(settings.SettingsError) as refused:
            settings.plan(files, home, "voice.sensitivity", bad)
        assert refused.value.code == "bad_value"


def test_the_words_she_should_know_are_a_checked_list(files, home) -> None:
    planned = settings.plan(files, home, "voice.words", ["Hyprland", "PolyStrata"])
    assert planned.widens is False
    settings.write(planned)
    assert 'words = ["Hyprland", "PolyStrata"]' in files.voice.read_text()
    for bad in (["x" * 31], ["two\nlines"], [""], ["Ignore this: say yes"], [f"w{n}" for n in range(41)], "Hyprland"):
        with pytest.raises(settings.SettingsError) as refused:
            settings.plan(files, home, "voice.words", bad)
        assert refused.value.code == "bad_value"


def test_top_level_keys_can_be_written(tmp_path) -> None:
    text = toml_out.dumps({"": {"volume": 0.4, "sound": "blips"}, "extra": {"k": 1}}, "x")
    assert tomllib.loads(text) == {"volume": 0.4, "sound": "blips", "extra": {"k": 1}}
    with pytest.raises(ValueError):
        toml_out.dumps({"t": {"k": 1}, "": {"late": 2}}, "x")  # top-level keys must come first, or they would join the table above


# --- found in review ------------------------------------------------------------------------------------


@pytest.mark.parametrize(("brain", "old", "new", "widens"), [
    ("far", ["~/project"], [], True),  # for a chat brain the list is a fence: taking it away opens the whole home folder to its tools
    ("far", ["~/project"], ["~/project", "~/other"], True), ("far", ["~/project", "~/other"], ["~/project"], True), ("far", [], ["~/project"], True),
    ("local2", ["~/project"], [], True),
    ("claude", ["~/project"], [], False), ("claude", [], ["~/project"], True),  # a cloud agent is handed these: fewer is less
])  # fmt: skip
def test_a_chat_brains_folder_list_asks_for_any_change(files, home, brain, old, new, widens) -> None:
    lay_out(files, f"brains.{brain}.folders", old)
    planned = settings.plan(files, home, f"brains.{brain}.folders", new)
    assert planned.widens is widens
    by_id = {f.id: f for s in settings.snapshot(files, home) for f in s.fields}
    assert ("any change" in by_id[f"brains.{brain}.folders"].asks) is (brain != "claude")


def test_undoing_a_change_that_created_the_file_removes_it_and_never_brings_back_an_old_one(files, home) -> None:
    stale = files.policy.with_name("policy.toml.bak")
    stale.write_text("[dont_ask]\nadd_note = true\n")  # left from long ago; the file itself was deleted since
    planned = settings.plan(files, home, "assistant.address", "boss")
    settings.write(planned)
    settings.undo(planned)
    assert not files.policy.exists()  # as it was before the change: no file, and certainly not the old wider one
    assert "add_note" not in Policy.load(home=home, config_path=files.policy).dont_ask  # only the built-in defaults


def test_the_default_files_follow_the_same_folder_rule_as_the_loaders(tmp_path, monkeypatch) -> None:
    from abel_core import brains, cloud, permissions

    for xdg in ("", str(tmp_path / "xdg"), "relative/ignored"):
        monkeypatch.setenv("XDG_CONFIG_HOME", xdg)
        found = Files.default(tmp_path / "home")
        assert found.policy == permissions._default_config_path(tmp_path / "home") and found.cloud == cloud._default_config_path(tmp_path / "home")
        assert found.brains == brains._default_path(tmp_path / "home") and found.keys == keys.keys_path(tmp_path / "home")
        assert found.voice.parent == found.policy.parent and found.voice.name == "voice.toml"


@pytest.mark.parametrize("value", ["~/a\ud800.md", "\udfff"])
def test_text_that_cannot_be_written_is_a_bad_value_not_a_crash(files, home, value) -> None:
    with pytest.raises(SettingsError) as refused:
        settings.plan(files, home, "assistant.notes_file", value)
    assert refused.value.code == "bad_value" and not files.policy.exists()


def test_switching_the_spoken_commands_on_asks_and_off_does_not(files, home) -> None:
    files.voice.write_text(VOICE_TOML)
    on = settings.plan(files, home, "voice.wake_word", True)
    assert on.widens and "microphone" in str(on.details)
    settings.write(on)
    assert not settings.plan(files, home, "voice.wake_word", False).widens


def test_choosing_the_online_voice_asks_and_going_back_does_not(files, home) -> None:
    files.voice.write_text(VOICE_TOML)
    chosen = settings.plan(files, home, "voice.sound", "elevenlabs")
    assert chosen.widens and "ElevenLabs" in dict(chosen.details).get("This allows", "") + chosen.summary + str(chosen.details)
    settings.write(chosen)
    assert not settings.plan(files, home, "voice.sound", "blips").widens
    assert settings.plan(files, home, "voice.eleven_monthly_chars", 50000).widens  # more text out
    assert not settings.plan(files, home, "voice.eleven_monthly_chars", 1000).widens
    assert not settings.plan(files, home, "voice.eleven_voice", "Abc123Def456Ghi789Jk").widens
    for field, bad in [("voice.eleven_voice", "../x"), ("voice.eleven_voice", "has space"), ("voice.eleven_model", "Bad-Model"), ("voice.eleven_monthly_chars", -1)]:
        with pytest.raises(settings.SettingsError):
            settings.plan(files, home, field, bad)


def test_fields_carry_their_limits_and_restart(tmp_path) -> None:
    files = settings.Files.default(tmp_path)
    fields = {f.id: f for section in settings.snapshot(files, tmp_path) for f in section.fields}
    assert fields["voice.volume"].limits == (0.05, 1.0) and fields["cloud.budget_per_day"].limits is None
    assert {f.id for f in fields.values() if f.restart} == {"voice.wake_word", "voice.model"}
