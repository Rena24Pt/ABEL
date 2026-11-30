"""Tests for the settings model: described fields, the table that says which change widens, one change at a time."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from kiri_core import settings, toml_out
from kiri_core.permissions import DONT_ASK_TOOLS, Policy
from kiri_core.settings import Files, SettingsError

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
    assert by_id["deny.paths"].value == [] and by_id["dont_ask.open_app"].value is False and by_id["assistant.address"].value is None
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
    files.policy.write_text('[assistant]\naddress = "sir"\nnotes_file = "~/n.md"\n\n[dont_ask]\nopen_app = true\n')
    settings.write(settings.plan(files, home, "assistant.notes_file", None))
    settings.write(settings.plan(files, home, "dont_ask.open_app", False))
    assert tomllib.loads(files.policy.read_text()) == {"assistant": {"address": "sir"}, "dont_ask": {}}
