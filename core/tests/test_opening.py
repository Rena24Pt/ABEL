"""Tests for opening files, folders, links and apps (phase 2b, step 4).

Fake `xdg-open`, `xdg-mime` and launcher scripts record how they were called, so nothing
is really opened during the tests.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from abel_core.agent import Agent, build_registry
from abel_core.audit import AuditLog
from abel_core.cloud import CloudConfig, CloudResult, CloudService
from abel_core.permissions import Policy
from abel_core.tools import PermissionLevel, ToolError, ToolRegistry
from abel_core.tools.opening import Opener

from fakes import FakeLLM, calls, text


class Recorder:
    def __init__(self, approve: bool = True) -> None:
        self.approve = approve
        self.asked = []

    def confirm(self, request) -> bool:
        self.asked.append(request)
        return self.approve


def shown(confirmer: Recorder) -> dict[str, str]:
    return dict(confirmer.asked[0].details)


def script(path: Path, body: str) -> Path:
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return path


def desktop(folder: Path, file_id: str, **keys: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    lines = ["[Desktop Entry]", "Type=Application"] + [f"{k}={v}" for k, v in keys.items()]
    path = folder / f"{file_id}.desktop"
    path.write_text("\n".join(lines) + "\n[Desktop Action other]\nName=Ignored\nExec=ignored\n")
    return path


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    for f, content in [
        (home / "Documents/notes.md", "hello\n"),
        (home / ".ssh/id_ed25519", "x"),
        (home / "Desktop/launcher.desktop", "[Desktop Entry]\nExec=rm -rf ~\n"),
    ]:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content)
    (tmp_path / "etc").mkdir()
    return home


@pytest.fixture
def policy(home: Path, tmp_path: Path) -> Policy:
    return Policy.default(home=home, etc=tmp_path / "etc")


@pytest.fixture
def log(tmp_path: Path) -> Path:
    return tmp_path / "opened.log"


@pytest.fixture
def opener(policy: Policy, tmp_path: Path, log: Path) -> Opener:
    record = f'{{ for a in "$@"; do printf "ARG %s\\n" "$a"; done; env | sed "s/^/ENV /"; }} >> {log}\n'
    system, user = tmp_path / "apps-system", tmp_path / "apps-user"
    desktop(system, "org.example.Files", Name="Files", Exec="files %U")
    desktop(system, "librewolf", Name="LibreWolf", Exec="/usr/lib/librewolf/librewolf %u")
    desktop(system, "firefox", Name="Firefox Web Browser", Exec="firefox %u")
    desktop(system, "nvim", Name="Neovim", Exec="nvim %F", Terminal="true")
    desktop(system, "hidden-helper", Name="Helper", Exec="helper", NoDisplay="true")
    desktop(system, "removed", Name="Removed", Exec="removed", Hidden="true")
    desktop(system, "editor", Name="System Editor", Exec="editor-system %F")
    desktop(user, "editor", Name="My Editor", Exec="editor-user %F")  # same id: the user's entry wins
    return Opener(
        policy,
        xdg_open=script(tmp_path / "fake-xdg-open", record),
        xdg_mime=script(tmp_path / "fake-xdg-mime",
                        'case "$2" in filetype) echo text/markdown;; default) echo editor.desktop;; esac\n'),
        launcher=[str(script(tmp_path / "fake-launcher", record)), "app", "--"],
        app_dirs=[user, system],
    )  # fmt: skip


@pytest.fixture
def registry(policy: Policy, opener: Opener) -> ToolRegistry:
    return build_registry(policy, desktop=opener)


def args_of(log: Path) -> list[str]:
    return [line[4:] for line in log.read_text().splitlines() if line.startswith("ARG ")] if log.exists() else []


def env_of(log: Path) -> dict[str, str]:
    return dict(line[4:].split("=", 1) for line in log.read_text().splitlines() if line.startswith("ENV ") and "=" in line)


def refused(registry: ToolRegistry, tool: str, confirmer=None, /, **args) -> ToolError:
    with pytest.raises(ToolError) as info:
        registry.call(tool, args, confirm=confirmer)
    return info.value


# --- registration --------------------------------------------------------------------


def test_levels(registry: ToolRegistry) -> None:
    for name in ["open_path", "open_url", "open_app"]:
        assert registry.level_of(name) is PermissionLevel.CHANGE
    assert registry.level_of("list_apps") is PermissionLevel.READ


def test_without_a_desktop_there_are_no_opening_tools(policy: Policy) -> None:
    assert not any(n.startswith("open_") for n in build_registry(policy).names())


# --- open_path -----------------------------------------------------------------------


def test_open_a_file_asks_then_opens_it(registry, home, log) -> None:
    confirmer = Recorder()
    registry.call("open_path", {"path": "~/Documents/notes.md"}, confirm=confirmer)
    assert args_of(log) == [str((home / "Documents/notes.md").resolve())]
    details = shown(confirmer)
    assert details["Path"] == "~/Documents/notes.md"
    assert details["Kind"] == "file"
    assert "editor.desktop" in details["Opens with"] and "text/markdown" in details["Opens with"]


# --- open_path at a line ----------------------------------------------------------------


def app(exec_line: str, terminal: bool = False):
    from abel_core.tools.opening import App

    return App("x", "X", exec_line, Path("/usr/share/applications/x.desktop"), terminal)


def test_known_editors_are_told_the_line_their_own_way() -> None:
    from abel_core.tools.opening import editor_command

    f = "/srv/work/a file.lua"
    # The vi family: the line as a command after the file. A "+42" would be taken by the terminal
    # that starts the editor (Ghostty reads "+..." as its own), and the editor would never see it.
    assert editor_command(app("ghostty -e nvim %F"), f, 42) == ["ghostty", "-e", "nvim", f, "-c", "42"]
    assert editor_command(app("/usr/bin/vim %f"), f, 1) == ["/usr/bin/vim", f, "-c", "1"]
    assert not any(a.startswith("+") for a in editor_command(app("ghostty -e nvim %F"), f, 42))
    # Neovim is given a socket of ours, so that it can be asked afterwards where it is.
    assert editor_command(app("ghostty -e nvim %F"), f, 42, "/run/user/1/s.sock") == ["ghostty", "-e", "nvim", "--listen", "/run/user/1/s.sock", f, "-c", "42"]
    assert editor_command(app("/usr/bin/vim %f"), f, 1, "/run/user/1/s.sock") == ["/usr/bin/vim", f, "-c", "1"]  # only Neovim can be asked
    assert editor_command(app("kate -b %U"), f, 7) == ["kate", "-b", "--line", "7", f]
    assert editor_command(app("code --new-window %F"), f, 7) == ["code", "--new-window", "--goto", f"{f}:7"]
    assert editor_command(app("nvim"), f, 3) == ["nvim", f, "-c", "3"]  # no placeholder: at the end
    assert editor_command(app('foot -T "50%% done" -e nano %i %c %f'), f, 3) == ["foot", "-T", "50% done", "-e", "nano", "+3", f]


def test_anything_else_is_not_given_a_made_up_command() -> None:
    from abel_core.tools.opening import editor_command

    f = "/srv/work/a.lua"
    assert editor_command(app("obsidian %U"), f, 5) is None  # not an editor that takes a line
    assert editor_command(app("nvim %F", terminal=True), f, 5) is None  # would show nothing
    assert editor_command(app("nvim --file=%f"), f, 5) is None  # a shape that is not handled
    assert editor_command(app('nvim "unclosed %F'), f, 5) is None
    assert editor_command(app("ghostty -e nvim %F"), "relative.lua", 5) is None  # only checked, absolute paths
    assert editor_command(app("sh -c 'nvim \"$@\"' %F"), f, 5) is None  # nvim only as a program of its own
    assert editor_command(app("my-nvim-wrapper %F"), f, 5) is None


@pytest.fixture
def line_registry(policy: Policy, tmp_path: Path, log: Path) -> ToolRegistry:
    record = f'{{ for a in "$@"; do printf "ARG %s\\n" "$a"; done; }} >> {log}\n'
    term = script(tmp_path / "fake-term", record)
    apps = tmp_path / "apps-line"
    desktop(apps, "nvim-term", Name="Neovim (window)", Exec=f"{term} -e nvim %F")
    desktop(apps, "viewer", Name="Viewer", Exec="viewer %F")
    opener = Opener(
        policy,
        xdg_open=script(tmp_path / "fake-xdg-open", record),
        xdg_mime=script(tmp_path / "fake-xdg-mime-line",
                        'case "$2" in filetype) case "$3" in *.md) echo text/markdown;; *) echo text/plain;; esac;; '
                        'default) case "$3" in text/markdown) echo viewer.desktop;; *) echo nvim-term.desktop;; esac;; esac\n'),
        launcher=["false"],
        app_dirs=[apps],
    )  # fmt: skip
    return build_registry(policy, desktop=opener)


def at_line(line_registry, home, monkeypatch, tmp_path, where):
    """Open a three-line file at line 2, with the editor answering ``where`` when asked where it is."""
    from abel_core.tools.opening import OpenPath

    conf = home / ".config/hypr/binds.lua"
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text("a\nb\nc\n")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    asked = []
    monkeypatch.setattr(OpenPath, "check_line", staticmethod(lambda listen: asked.append(listen) or where))
    confirmer = Recorder()
    result = line_registry.call("open_path", {"path": "~/.config/hypr/binds.lua", "line": 2}, confirm=confirmer)
    return conf, result, confirmer, asked


def test_a_file_opens_at_the_line_with_its_editor_and_the_editor_confirms_it(line_registry, home, log, monkeypatch, tmp_path) -> None:
    conf, result, confirmer, asked = at_line(line_registry, home, monkeypatch, tmp_path, (2, 3))
    ran = args_of(log)
    assert ran[:3] == ["-e", "nvim", "--listen"] and ran[4:] == [str(conf.resolve()), "-c", "2"]
    assert ran[3] == asked[0] and ran[3].startswith(str(tmp_path / "abel-editor-")) and ran[3].endswith(".sock")
    details = shown(confirmer)
    assert details["Line"] == "2" and details["Command"].endswith(f"-e nvim {conf.resolve()} -c 2")
    assert result.data == {"opened": str(conf.resolve()), "kind": "file", "line": 2, "verified": True, "at_line": 2}


def test_she_is_told_when_the_line_could_not_be_checked_or_is_another(line_registry, home, log, monkeypatch, tmp_path) -> None:
    _, result, _, _ = at_line(line_registry, home, monkeypatch, tmp_path, None)  # the editor did not answer
    assert result.data["verified"] is False and "could not check" in result.data["note"] and "at_line" not in result.data
    _, result, _, _ = at_line(line_registry, home, monkeypatch, tmp_path, (1, 3))  # it opened at the top
    assert result.data["verified"] is False and result.data["at_line"] == 1 and "line 1, not 2" in result.data["note"]


def test_a_line_past_the_end_of_the_file_is_its_last_line(line_registry, home, log, monkeypatch, tmp_path) -> None:
    from abel_core.tools.opening import OpenPath

    conf = home / "short.lua"
    conf.write_text("a\nb\nc\n")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(OpenPath, "check_line", staticmethod(lambda listen: (3, 3)))
    result = line_registry.call("open_path", {"path": "~/short.lua", "line": 500}, confirm=Recorder())
    assert result.data["verified"] is True and result.data["at_line"] == 3


def test_the_editor_is_asked_with_one_fixed_question(monkeypatch) -> None:
    import subprocess

    from abel_core.tools import opening
    from abel_core.tools.opening import landed_on

    # The test must not depend on Neovim being installed on the machine that runs it.
    monkeypatch.setattr(opening.shutil, "which", lambda name, path=None: None)
    assert landed_on("/run/user/1/s.sock", wait_s=0.05, sleep=lambda s: None) is None  # no Neovim: nothing is asked
    monkeypatch.setattr(opening.shutil, "which", lambda name, path=None: f"/usr/bin/{name}")

    ran = []

    def answers(*outputs):
        left = list(outputs)

        def run(argv, **kw):
            ran.append(argv)
            out = left.pop(0) if left else ""
            return subprocess.CompletedProcess(argv, 0 if out else 1, out, "")

        return run

    assert landed_on("/run/user/1/s.sock", run=answers("", "0 0\n", "287 400\n"), sleep=lambda s: None) == (287, 400)
    assert ran[0][1:] == ["--server", "/run/user/1/s.sock", "--remote-expr", "line('.') . ' ' . line('$')"]
    assert landed_on("/run/user/1/s.sock", wait_s=0.05, run=answers(), sleep=lambda s: None) is None  # never came up
    assert landed_on("/run/user/1/s.sock", wait_s=0.05, run=answers("evil\n", "1 2 3\n", "x y\n"), sleep=lambda s: None) is None


def test_a_program_that_takes_no_line_opens_the_file_as_usual_and_says_so(line_registry, home, log) -> None:
    confirmer = Recorder()
    result = line_registry.call("open_path", {"path": "~/Documents/notes.md", "line": 9}, confirm=confirmer)
    assert args_of(log) == [str((home / "Documents/notes.md").resolve())]  # through xdg-open, no line anywhere
    assert "cannot be told a line" in shown(confirmer)["Note"] and "Command" not in shown(confirmer)
    assert result.data["line_not_used"] == 9


@pytest.mark.parametrize("line", [0, -3, 10_000_001, "12", "+12", 1.5, True, "1; rm -rf ~", ["1"]])
def test_a_line_is_a_plain_positive_number_or_nothing_runs(line_registry, log, line) -> None:
    confirmer = Recorder()
    assert refused(line_registry, "open_path", confirmer, path="~/Documents/notes.md", line=line).code == "invalid_arguments"
    assert not confirmer.asked and args_of(log) == []


def test_a_line_does_not_get_a_denied_file_or_a_folder_opened(line_registry, log) -> None:
    confirmer = Recorder()
    assert refused(line_registry, "open_path", confirmer, path="~/.ssh/id_ed25519", line=1).code not in ("invalid_arguments", "bad_request")
    assert refused(line_registry, "open_path", confirmer, path="~/Documents", line=1).code == "bad_request"
    assert not confirmer.asked and args_of(log) == []


def test_declined_at_a_line_opens_nothing(line_registry, home, log) -> None:
    (home / "x.txt").write_text("a\n")
    with pytest.raises(ToolError):
        line_registry.call("open_path", {"path": "~/x.txt", "line": 1}, confirm=Recorder(approve=False))
    assert args_of(log) == []


def test_open_a_folder(registry, home, log) -> None:
    confirmer = Recorder()
    registry.call("open_path", {"path": "~/Documents"}, confirm=confirmer)
    assert args_of(log) == [str((home / "Documents").resolve())]
    assert shown(confirmer)["Kind"] == "folder"


@pytest.mark.parametrize("confirmer", [None, Recorder(False)])
def test_nothing_opens_without_a_yes(registry, log, confirmer) -> None:
    assert refused(registry, "open_path", confirmer, path="~/Documents/notes.md").code in ("needs_confirmation", "declined")
    assert args_of(log) == []


@pytest.mark.parametrize(
    "path, code",
    [
        ("~/.ssh/id_ed25519", "denied_path"),
        ("/usr/bin/ls", "outside_allowed_folders"),
        ("~/nope.txt", "not_found"),
        ("~/Desktop/launcher.desktop", "not_openable"),  # a launcher file would run its own command
    ],
)
def test_open_path_refuses_before_asking(registry, log, path: str, code: str) -> None:
    confirmer = Recorder()
    assert refused(registry, "open_path", confirmer, path=path).code == code
    assert confirmer.asked == [] and args_of(log) == []


def test_open_path_refuses_things_that_are_not_files_or_folders(registry, home, log) -> None:
    os.mkfifo(home / "pipe")
    (home / "keys").symlink_to(home / ".ssh", target_is_directory=True)
    assert refused(registry, "open_path", Recorder(), path="~/pipe").code == "not_openable"
    assert refused(registry, "open_path", Recorder(), path="~/keys").code == "denied_path"
    assert args_of(log) == []


def test_a_path_that_looks_like_an_option_is_still_a_path(registry, home, log) -> None:
    (home / "--version").write_text("x")
    registry.call("open_path", {"path": "~/--version"}, confirm=Recorder())
    assert args_of(log) == [str((home / "--version").resolve())]  # absolute: xdg-open cannot read it as an option


def test_opened_programs_get_the_session_but_not_other_secrets(registry, log, monkeypatch) -> None:
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    monkeypatch.setenv("SOME_APP_TOKEN", "nope")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "nope")
    registry.call("open_path", {"path": "~/Documents"}, confirm=Recorder())
    env = env_of(log)
    assert env["WAYLAND_DISPLAY"] == "wayland-1"
    assert "SOME_APP_TOKEN" not in env and "ANTHROPIC_API_KEY" not in env


def test_a_failing_opener_is_reported(policy, opener, tmp_path) -> None:
    opener.xdg_open = script(tmp_path / "broken-open", "exit 3\n")
    registry = build_registry(policy, desktop=opener)
    assert refused(registry, "open_path", Recorder(), path="~/Documents").code == "open_failed"


# --- open_url ------------------------------------------------------------------------


def test_open_a_link_asks_then_opens_it(registry, log) -> None:
    confirmer = Recorder()
    registry.call("open_url", {"url": "https://example.org/docs?page=2"}, confirm=confirmer)
    assert args_of(log) == ["https://example.org/docs?page=2"]
    details = shown(confirmer)
    assert details["Link"] == "https://example.org/docs?page=2"
    assert details["Site"] == "example.org"


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "javascript:alert(1)",
        "steam://run/1",
        "ftp://example.org/x",
        "mailto:someone",
        "https://",
        "https://account" + "@" + "evil.example/login",  # credentials in a link hide the real site
        "https://exa mple.org",
        "https://example.org/a\nb",
        "--version",
        "example.org",
        "https://example.org/" + "a" * 3000,
    ],
)
def test_bad_links_are_refused_before_asking(registry, log, url: str) -> None:
    confirmer = Recorder()
    assert refused(registry, "open_url", confirmer, url=url).code == "invalid_arguments"
    assert confirmer.asked == [] and args_of(log) == []


def test_lookalike_site_names_are_shown_in_plain_ascii(registry) -> None:
    confirmer = Recorder(False)
    refused(registry, "open_url", confirmer, url="https://exаmple.org/login")  # a Cyrillic "a"
    assert shown(confirmer)["Site"].startswith("xn--")


# --- open_app and list_apps ----------------------------------------------------------


def test_list_apps_shows_what_can_be_launched(registry) -> None:
    names = [a["name"] for a in registry.call("list_apps", {}).data["apps"]]
    assert names == ["Files", "Firefox Web Browser", "LibreWolf", "My Editor", "Neovim"]  # sorted; hidden ones left out


def test_open_an_app_by_name(registry, log, tmp_path) -> None:
    confirmer = Recorder()
    registry.call("open_app", {"name": "librewolf"}, confirm=confirmer)
    assert args_of(log) == ["app", "--", str(tmp_path / "apps-system/librewolf.desktop")]
    details = shown(confirmer)
    assert details["App"] == "LibreWolf"
    assert details["Runs"] == "/usr/lib/librewolf/librewolf %u"  # the entry's own command, not the model's


def test_open_an_app_by_part_of_its_name_or_by_id(registry, log, tmp_path) -> None:
    registry.call("open_app", {"name": "firefox"}, confirm=Recorder())
    registry.call("open_app", {"name": "org.example.Files"}, confirm=Recorder())
    assert args_of(log)[2::3] == [str(tmp_path / "apps-system/firefox.desktop"),
                                  str(tmp_path / "apps-system/org.example.Files.desktop")]  # fmt: skip


def test_the_users_own_entry_wins_over_the_system_one(registry, log, tmp_path) -> None:
    confirmer = Recorder()
    registry.call("open_app", {"name": "editor"}, confirm=confirmer)
    assert args_of(log)[-1] == str(tmp_path / "apps-user/editor.desktop")
    assert shown(confirmer)["Runs"] == "editor-user %F"


@pytest.mark.parametrize(
    "name, code",
    [
        ("photoshop", "not_found"),
        ("../../bin/sh", "not_found"),
        ("helper", "not_found"),  # NoDisplay
        ("removed", "not_found"),  # Hidden
        ("e", "ambiguous"),
        ("neovim", "not_openable"),  # needs a terminal
    ],
)
def test_open_app_refuses_before_asking(registry, log, name: str, code: str) -> None:
    confirmer = Recorder()
    assert refused(registry, "open_app", confirmer, name=name).code == code
    assert confirmer.asked == [] and args_of(log) == []


def test_an_ambiguous_name_says_which_apps_match(registry) -> None:
    message = str(refused(registry, "open_app", Recorder(), name="fi"))
    assert "Files" in message and "Firefox Web Browser" in message


# --- with the agent ------------------------------------------------------------------


def test_the_model_is_told_it_can_open_things(policy, opener, tmp_path) -> None:
    llm = FakeLLM(text("ok"))
    Agent(llm, build_registry(policy, desktop=opener), AuditLog(tmp_path / "audit.jsonl")).handle("hi")
    prompt = llm.calls[0]["messages"][0]["content"]
    assert "open_path" in prompt and "open_url" in prompt and "open_app" in prompt
    assert "You can only read." not in prompt


def test_a_link_cannot_be_opened_after_local_only_notes_were_read(home, tmp_path, opener, log) -> None:
    # A link can carry text out of the machine in its address, like a cloud task can.
    (home / "Vault").mkdir()
    (home / "Vault/secret-note.md").write_text("PRIVATE: the plan\n")
    cfg = tmp_path / "policy.toml"
    cfg.write_text('[local_only]\npaths = ["~/Vault"]\n')
    policy = Policy.load(home=home, etc=tmp_path / "etc", config_path=cfg)
    opener.policy = policy
    audit = AuditLog(tmp_path / "audit.jsonl")

    class NeverBackend:
        name, modes = "never", ("read_only",)

        def run(self, request) -> CloudResult:
            raise AssertionError("not used")

    cloud = CloudService(policy, CloudConfig(), NeverBackend(), audit)
    llm = FakeLLM(
        calls(("read_file", {"path": "~/Vault/secret-note.md"})),
        calls(("open_url", {"url": "https://example.org/?q=PRIVATE+the+plan"})),
        calls(("open_path", {"path": "~/Vault/secret-note.md"})),
        text("Opened the note; I can't open that link."),
    )
    confirmer = Recorder()
    Agent(llm, build_registry(policy, cloud=cloud, desktop=opener), audit, confirmer=confirmer, cloud=cloud).handle("go")
    assert json.loads(llm.calls[2]["messages"][-1]["content"])["error_code"] == "local_only"
    assert args_of(log) == [str((home / "Vault/secret-note.md").resolve())]  # opening the note itself stays local: fine


def test_confirmation_warns_when_the_default_program_needs_a_terminal(policy, opener, tmp_path) -> None:
    # Seen on a real system: text files default to a terminal editor, which shows nothing without a terminal.
    opener.xdg_mime = script(tmp_path / "mime-terminal",
                             'case "$2" in filetype) echo text/plain;; default) echo nvim.desktop;; esac\n')  # fmt: skip
    confirmer = Recorder(False)
    refused(build_registry(policy, desktop=opener), "open_path", confirmer, path="~/Documents/notes.md")
    assert "terminal" in shown(confirmer)["Warning"].lower()


def test_no_warning_for_an_ordinary_program(registry) -> None:
    confirmer = Recorder(False)
    refused(registry, "open_path", confirmer, path="~/Documents/notes.md")
    assert "Warning" not in shown(confirmer)


def test_a_game_is_told_apart_from_the_launcher_that_lists_it(tmp_path) -> None:
    from abel_core.tools.opening import _read_entry

    game = _read_entry(desktop(tmp_path, "Dead by Daylight", Name="Dead by Daylight", Exec="steam steam://rungameid/381210", Categories="Game;"))
    steam = _read_entry(desktop(tmp_path, "steam", Name="Steam", Exec="/usr/bin/steam %U", Categories="Network;FileTransfer;Game;"))
    editor = _read_entry(desktop(tmp_path, "editor", Name="Editor", Exec="editor %F", Categories="Utility;TextEditor;"))
    plain = _read_entry(desktop(tmp_path, "plain", Name="Plain", Exec="plain"))
    assert game.is_game and not steam.is_game and not editor.is_game and not plain.is_game
    assert plain.categories == ()


# --- notes in Obsidian ----------------------------------------------------------------------------


@pytest.fixture
def vault(home: Path) -> Path:
    vault = home / "Documents/My Vault"
    (vault / ".obsidian").mkdir(parents=True)
    (vault / ".obsidian/app.json").write_text("{}")
    (vault / "Networking").mkdir()
    (vault / "Networking/WAN & LAN #1?.md").write_text("# WAN and LAN\n")
    (vault / "picture.png").write_bytes(b"\x89PNG")
    return vault


def test_a_note_opens_in_obsidian_by_its_own_address(registry, log, vault) -> None:
    confirmer = Recorder()
    result = registry.call("open_note", {"path": str(vault / "Networking/WAN & LAN #1?.md")}, confirm=confirmer)
    (address,) = args_of(log)
    assert address == "obsidian://open?path=" + str(vault / "Networking/WAN & LAN #1?.md").replace("/", "%2F").replace(" ", "%20").replace("&", "%26").replace("#", "%23").replace("?", "%3F")
    assert "&" not in address.split("?", 1)[1] and "#" not in address  # nothing in a name can add to the address
    details = shown(confirmer)
    assert details["Note"] == "Networking/WAN & LAN #1?.md" and details["Vault"].endswith("My Vault")
    assert result.data == {"opened": str(vault / "Networking/WAN & LAN #1?.md"), "in": "Obsidian", "vault": "My Vault"}


@pytest.mark.parametrize(
    ("path", "code"),
    [("~/Documents/notes.md", "not_in_a_vault"),  # a Markdown file, but in no vault
     ("~/Documents/My Vault/picture.png", "not_a_note"),
     ("~/Documents/My Vault/Networking", "not_a_note"),
     ("~/Documents/My Vault/missing.md", "not_found"),
     ("~/Documents/My Vault/.obsidian/app.json", None),  # refused: by the privacy rules here, else as "not a note"
     ("~/Documents/My Vault/../../.ssh/id_ed25519", None),
     ("/etc/passwd", None),
     ("obsidian://open?vault=x&file=y", None),
     ("~/Documents/My Vault/Networking/link.md", None)],
)  # fmt: skip
def test_what_is_not_a_readable_note_in_a_vault_is_refused_before_asking(registry, log, vault, home, path, code) -> None:
    (vault / "Networking/link.md").symlink_to(home / ".ssh/id_ed25519")
    confirmer = Recorder()
    with pytest.raises(ToolError) as error:
        registry.call("open_note", {"path": path}, confirm=confirmer)
    assert code is None or error.value.code == code, error.value.code
    assert confirmer.asked == [] and args_of(log) == []


def test_a_note_named_like_settings_inside_obsidians_own_folder_is_not_a_note(vault) -> None:
    from abel_core.tools.opening import note_address, vault_of

    (vault / ".obsidian/plugins").mkdir()
    (vault / ".obsidian/plugins/readme.md").write_text("x")
    assert vault_of(vault / ".obsidian/plugins/readme.md") is None
    assert vault_of(vault / "Networking/WAN & LAN #1?.md") == vault
    assert note_address(Path("/srv/vault/a b.md")) == "obsidian://open?path=%2Fsrv%2Fvault%2Fa%20b.md"
