"""The model server's config file as the hub changes it: as text, comments kept, checked before it is written."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from abel_core import hub_config as cfg
from abel_core.hub_config import ConfigError

TEXT = """{
  // The local model server: "models" below, started unloaded.
  "version": 2,
  "models": [
    {
      "model": "models/First-NVFP4.basalt",
      "alias": "first",
      "gpu": 0,
      "kv": "int8",
      "max-context": 262144,
      // room for the desktop [see the notes] {really}
      "vram-reserve-mib": 3072
    },
    {
      // a second one, with a // in a string below
      "model": "models/Second.basalt",
      "alias": "second",
      "note": "see http://example.org/x, it has ] and }",
      "gpu": 0
    }
  ],
  "server": { "host": "127.0.0.1", "port": 8080, "models": ["not this list"] }
}
"""


def test_comments_are_ignored_and_strings_are_not() -> None:
    assert [m["alias"] for m in cfg.models(TEXT)] == ["first", "second"]
    assert cfg.models(TEXT)[1]["note"] == "see http://example.org/x, it has ] and }"
    assert len(cfg.bare(TEXT)) == len(TEXT) and "//" not in cfg.bare(TEXT).replace("http://", "")


def test_a_new_entry_takes_the_first_model_s_limits_and_goes_last() -> None:
    entry = cfg.entry_for(TEXT, "models/New-NVFP4.basalt", "new")
    assert entry == {"model": "models/New-NVFP4.basalt", "alias": "new", "gpu": 0, "kv": "int8", "max-context": 262144, "vram-reserve-mib": 3072}
    new = cfg.added(TEXT, entry)
    assert [m["alias"] for m in cfg.models(new)] == ["first", "second", "new"] and cfg.models(new)[2] == entry
    for kept in ("// The local model server", "// room for the desktop [see the notes] {really}", "// a second one", '"models": ["not this list"]'):
        assert kept in new
    assert new.startswith(TEXT[: TEXT.index('"gpu": 0\n    }') + 14])  # everything before is untouched
    assert '    {\n      "model": "models/New-NVFP4.basalt",' in new  # in the file's own indentation


def test_a_name_or_file_already_listed_is_refused() -> None:
    with pytest.raises(ConfigError, match="already has a model named first"):
        cfg.added(TEXT, cfg.entry_for(TEXT, "models/Other.basalt", "first"))
    with pytest.raises(ConfigError, match="already lists that file"):
        cfg.added(TEXT, cfg.entry_for(TEXT, "models/Second.basalt", "other"))
    for bad in ("", "Has Space", "UPPER", "a" * 41, "-x", "x/y", 'x"y'):
        with pytest.raises(ConfigError):
            cfg.entry_for(TEXT, "models/X.basalt", bad)


@pytest.mark.parametrize("alias, left", [("first", ["second"]), ("second", ["first"])])
def test_an_entry_is_taken_out_with_its_comma_and_its_comments(alias: str, left: list[str]) -> None:
    new, gone = cfg.removed(TEXT, alias)
    assert [m["alias"] for m in cfg.models(new)] == left and gone["alias"] == alias
    assert "// The local model server" in new and '"server": {' in new
    assert ("// a second one" in new) == (alias == "first") and ("// room for the desktop" in new) == (alias == "second")
    with pytest.raises(ConfigError, match="no model named nobody"):
        cfg.removed(TEXT, "nobody")


def test_the_last_entry_can_go_and_one_can_be_added_to_an_empty_list() -> None:
    one, _ = cfg.removed(TEXT, "second")
    none, _ = cfg.removed(one, "first")
    assert cfg.models(none) == []
    back = cfg.added(none, {"model": "models/A.basalt", "alias": "a"})
    assert cfg.models(back) == [{"model": "models/A.basalt", "alias": "a"}]
    again, _ = cfg.removed(cfg.added(TEXT, cfg.entry_for(TEXT, "models/N.basalt", "n")), "n")
    assert again == TEXT  # added and removed: the file is as it was, byte for byte


@pytest.mark.parametrize("broken", ["", "not json", '{"version": 2}', '{"models": "x"}', '{"models": [1]}', '{"models": [{"alias": "a"}'])
def test_a_file_that_cannot_be_read_is_left_alone(broken: str) -> None:
    with pytest.raises(ConfigError, match="left alone"):
        cfg.added(broken, {"model": "m.basalt", "alias": "a"})
    with pytest.raises(ConfigError, match="left alone"):
        cfg.removed(broken, "a")


def test_names_proposed_and_units_checked() -> None:
    assert cfg.alias_for("Qwen4-35B-A3B-NVFP4.basalt") == "qwen4-35b-a3b-nvfp4" and cfg.alias_for("A B__c!.basalt") == "a-b__c"
    assert cfg.alias_for("x" * 60 + ".basalt") == "x" * 40 and cfg.alias_for("!!!.basalt") == "model"
    assert cfg.check_unit("basalt.service") == "basalt.service"
    for bad in ("basalt", "basalt.timer", "../x.service", "a b.service", "-x.service", "x.service; rm", 5, ""):
        with pytest.raises(ValueError):
            cfg.check_unit(bad)


def test_writing_keeps_a_backup_and_refuses_a_file_that_changed(tmp_path: Path) -> None:
    path = tmp_path / "server.json"
    path.write_text(TEXT)
    path.chmod(0o600)
    new = cfg.added(TEXT, cfg.entry_for(TEXT, "models/N.basalt", "n"))
    backup = cfg.write(path, TEXT, new)
    assert backup.read_text() == TEXT and path.read_text() == new and path.stat().st_mode & 0o777 == 0o600
    assert backup.name.startswith("server.json.bak-") and cfg.backup_name(path).name.endswith("-hub-2")
    with pytest.raises(ConfigError, match="changed while you were asked"):
        cfg.write(path, TEXT, new)
    with pytest.raises(ConfigError, match="left alone"):
        cfg.write(path, new, "{ broken")
    assert path.read_text() == new
    link = tmp_path / "link.json"
    link.symlink_to(path)
    with pytest.raises(ConfigError, match="not where the settings say"):
        cfg.read(link)
    with pytest.raises(ConfigError):
        cfg.read(tmp_path / "missing.json")


def test_paths_are_written_from_the_config_s_folder(tmp_path: Path) -> None:
    config = tmp_path / "server.json"
    (tmp_path / "models").mkdir()
    assert cfg.written_as(config, tmp_path / "models" / "A.basalt") == "models/A.basalt"
    assert cfg.model_path(config, "models/A.basalt") == tmp_path / "models" / "A.basalt" and cfg.model_path(config, "/x/A.basalt") == Path("/x/A.basalt")
    assert cfg.written_as(config, Path("/elsewhere/A.basalt")) == "/elsewhere/A.basalt"


def test_the_restart_is_one_fixed_command_on_the_named_unit() -> None:
    ran = []

    def run(argv, **kwargs):
        ran.append((argv, kwargs))
        return SimpleNamespace(returncode=0 if argv[-1] != "bad.service" else 1)

    cfg.restart("basalt.service", run)
    assert ran[0][0] == ["systemctl", "--user", "restart", "basalt.service"] and "shell" not in ran[0][1]
    with pytest.raises(ConfigError, match="could not be restarted"):
        cfg.restart("bad.service", run)
    with pytest.raises(ConfigError):
        cfg.restart("x; reboot", run)
    assert len(ran) == 2  # a name that is no unit never reaches systemctl
    assert cfg.trash(Path("/tmp/x.basalt"), run) and ran[-1][0] == ["gio", "trash", "--", "/tmp/x.basalt"]


# --- after the review


def test_a_comment_after_an_entry_stays_with_that_entry() -> None:
    text = '''{
  "models": [
    { "model": "a.basalt", "alias": "a" }, // the daily one
    { "model": "b.basalt", "alias": "b" } // the other
  ],
  "port": 1
}
'''
    less, _ = cfg.removed(text, "b")
    assert "// the daily one" in less and "// the other" not in less and cfg.models(less) == [{"model": "a.basalt", "alias": "a"}]
    more = cfg.added(text, {"model": "c.basalt", "alias": "c"})
    assert '"b" }, // the other\n' in more and cfg.removed(more, "c")[0] == text
    first, _ = cfg.removed(text, "a")
    assert "// the daily one" not in first and "// the other" in first and [m["alias"] for m in cfg.models(first)] == ["b"]


@pytest.mark.parametrize("alias", ["a", "b", "c"])
def test_a_list_on_one_line_can_be_edited(alias: str) -> None:
    text = '{"models": [{"model": "a.basalt", "alias": "a"}, {"model": "b.basalt", "alias": "b"}, {"model": "c.basalt", "alias": "c"}], "port": 1}'
    new, _ = cfg.removed(text, alias)
    assert [m["alias"] for m in cfg.models(new)] == [x for x in "abc" if x != alias] and cfg.parsed(new)["port"] == 1
    opened = '{\n  "models": [{ "model": "a.basalt", "alias": "a" },\n    { "model": "b.basalt", "alias": "b" }\n  ]\n}'
    assert [m["alias"] for m in cfg.models(cfg.removed(opened, "a")[0])] == ["b"]


def test_line_ends_stay_as_they_are_and_links_are_not_written_through(tmp_path: Path) -> None:
    path = tmp_path / "server.json"
    crlf = TEXT.replace("\n", "\r\n")
    path.write_bytes(crlf.encode())
    old = cfg.read(path)
    assert old == crlf
    backup = cfg.write(path, old, cfg.added(old, cfg.entry_for(old, "models/N.basalt", "n")))
    assert backup.read_bytes() == crlf.encode() and path.read_bytes().count(b"\r\n") >= crlf.count("\r\n")
    assert not list(tmp_path.glob("*.tmp"))
    victim = tmp_path / "victim"
    victim.write_text("precious")
    cfg.backup_name(path).symlink_to(victim)  # a link where the next backup would go
    now = cfg.read(path)
    cfg.write(path, now, cfg.removed(now, "n")[0])
    assert victim.read_text() == "precious"


def test_a_models_context_is_changed_in_place_or_added() -> None:
    new, old = cfg.with_context(TEXT, "first", 131072)
    assert old == 262144 and cfg.models(new)[0]["max-context"] == 131072
    assert new == TEXT.replace('"max-context": 262144', '"max-context": 131072'), "only the number changes: comments and layout stay"
    new, old = cfg.with_context(TEXT, "second", 65536)
    assert old is None and cfg.models(new)[1]["max-context"] == 65536 and cfg.models(new)[0] == cfg.models(TEXT)[0]
    assert "a second one, with a // in a string below" in new
    with pytest.raises(ConfigError):
        cfg.with_context(TEXT, "third", 65536)
    with pytest.raises(ConfigError):  # a number the server may not take is left for the owner's own hand
        cfg.with_context('{"models": [{"model": "a", "alias": "q", "max-context": 8192.0}]}', "q", 65536)
    for bad in (0, 1000, 10_000_000, True):
        with pytest.raises(ConfigError):
            cfg.with_context(TEXT, "first", bad)
