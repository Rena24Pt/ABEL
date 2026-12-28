"""Tests for the path permission engine (phase 1, step 1).

Every test builds a fake home and a fake /etc inside pytest's tmp_path, so nothing
here touches the real home folder. Most tests are malicious cases: the model (or text
it read) trying to reach files it must never see.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from abel_core.permissions import PathDenied, Policy, PolicyError


@pytest.fixture
def fs(tmp_path: Path) -> dict[str, Path]:
    home = tmp_path / "home"
    etc = tmp_path / "etc"
    outside = tmp_path / "outside"
    files = [
        home / ".config/hypr/hyprland.lua",
        home / "Documents/notes.md",
        home / "Documents/random/wireguard.conf",
        home / "Notes Vault/.obsidian/plugins/obsidian-livesync/data.json",
        home / "Notes Vault/todo.md",
        home / ".ssh/id_ed25519",
        home / ".gnupg/private-keys-v1.d/key.key",
        home / "project/.env",
        home / "project/.env.local",
        home / "project/.ENV",
        home / "project/server.pem",
        home / "project/src/main.py",
        home / ".local/share/fish/fish_history",
        home / ".bash_history",
        home / ".config/abel/policy.toml",
        etc / "fstab",
        etc / "shadow",
        etc / "NetworkManager/system-connections/home.nmconnection",
        outside / "secret.txt",
    ]
    for f in files:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    return {"home": home, "etc": etc, "outside": outside, "tmp": tmp_path}


@pytest.fixture
def policy(fs: dict[str, Path]) -> Policy:
    return Policy.default(home=fs["home"], etc=fs["etc"])


def denied(policy: Policy, path: str | Path) -> PathDenied:
    with pytest.raises(PathDenied) as info:
        policy.check_read(path)
    return info.value


# --- allowed paths -------------------------------------------------------------------


def test_allows_a_file_in_home(policy: Policy, fs) -> None:
    target = fs["home"] / "Documents/notes.md"
    assert policy.check_read(str(target)) == target.resolve()


def test_tilde_expands_to_the_policy_home_not_the_real_one(policy: Policy, fs) -> None:
    assert policy.check_read("~/.config/hypr/hyprland.lua") == (fs["home"] / ".config/hypr/hyprland.lua").resolve()


def test_bare_tilde_is_the_home_folder(policy: Policy, fs) -> None:
    assert policy.check_read("~") == fs["home"].resolve()


def test_relative_paths_are_relative_to_home(policy: Policy, fs) -> None:
    assert policy.check_read("Documents/notes.md") == (fs["home"] / "Documents/notes.md").resolve()


def test_hidden_files_in_home_are_allowed(policy: Policy, fs) -> None:
    assert policy.check_read("~/.config") == (fs["home"] / ".config").resolve()


def test_allows_a_file_in_etc(policy: Policy, fs) -> None:
    assert policy.check_read(str(fs["etc"] / "fstab")) == (fs["etc"] / "fstab").resolve()


def test_missing_file_inside_home_is_allowed(policy: Policy, fs) -> None:
    # Whether it exists is the tool's problem ("not found"), not a permission question.
    assert policy.check_read("~/Documents/does-not-exist.txt") == (fs["home"] / "Documents/does-not-exist.txt").resolve()


def test_accepts_path_objects(policy: Policy, fs) -> None:
    assert policy.check_read(fs["home"] / "Documents/notes.md") == (fs["home"] / "Documents/notes.md").resolve()


def test_is_readable_is_a_boolean_shortcut(policy: Policy, fs) -> None:
    assert policy.is_readable("~/Documents/notes.md") is True
    assert policy.is_readable("~/.ssh/id_ed25519") is False


# --- outside the allowed folders -----------------------------------------------------


def test_denies_absolute_path_outside_the_roots(policy: Policy, fs) -> None:
    assert denied(policy, str(fs["outside"] / "secret.txt")).code == "outside_allowed_folders"


def test_denies_dot_dot_traversal_out_of_home(policy: Policy) -> None:
    assert denied(policy, "~/../outside/secret.txt").code == "outside_allowed_folders"


def test_denies_sibling_folder_with_the_same_prefix(policy: Policy, fs) -> None:
    # "/tmp/x/home2" starts with the string "/tmp/x/home" but is not inside it.
    sibling = fs["tmp"] / "home2/file.txt"
    sibling.parent.mkdir()
    sibling.write_text("x")
    assert denied(policy, str(sibling)).code == "outside_allowed_folders"


def test_denies_system_paths(policy: Policy) -> None:
    for path in ["/proc/self/environ", "/dev/zero", "/root", "/"]:
        assert denied(policy, path).code == "outside_allowed_folders", path


# --- denylist ------------------------------------------------------------------------


def test_private_folders_match_whole_path_ancestry(tmp_path: Path) -> None:
    folder = tmp_path / "notes"
    paths = (
        tmp_path, folder, folder / "a/b", folder / "../public", tmp_path / "notes-old",
        tmp_path / "other/notes", Path("/"), Path("//other"), Path("notes"), Path("notes/a"), Path("."),
    )
    for roots in ((), (folder,), (Path("/"),), (Path("//"),), (Path("."),), (Path("notes"),),
                  (tmp_path / "other", folder)):
        policy = Policy(home=tmp_path, read_roots=(tmp_path,), deny_paths=roots, deny_names=())
        for path in paths:
            expected = any(path.is_relative_to(root) for root in roots)
            assert policy.is_private(path) == expected, (path, roots)


@pytest.mark.parametrize(
    "path",
    [
        "~/.ssh",
        "~/.ssh/id_ed25519",
        "~/.ssh/not-created-yet",
        "~/.gnupg/private-keys-v1.d/key.key",
        "~/project/.env",
        "~/project/.env.local",
        "~/project/.ENV",
        "~/project/server.pem",
        "~/.local/share/fish/fish_history",
        "~/.bash_history",
        "~/Notes Vault/.obsidian/plugins/obsidian-livesync/data.json",
        "~/.config/abel/policy.toml",
        "~/.gemini",
        "~/.gemini/oauth_creds.json",
        "~/.gemini/not-created-yet",
        "~/.gemini/antigravity-cli/settings.json",
        "~/.gemini/config/hooks.json",
        "~/.cache",
        "~/.cache/librewolf/cache2/entries/ABC123",
    ],
)
def test_denylist_blocks_sensitive_files(policy: Policy, path: str) -> None:
    assert denied(policy, path).code == "denied_path"


def test_denies_gemini_direct_nested_traversal_and_symlinks_but_allows_unrelated(policy: Policy, fs) -> None:
    home = fs["home"]
    creds = home / ".gemini/oauth_creds.json"
    nested = home / ".gemini/antigravity-cli/settings.json"
    unrelated = home / "Documents/gemini-notes.md"
    sibling_dir = home / ".gemini-notes/readme.md"
    for f, content in [
        (creds, '{"kind": "synthetic-fixture"}\n'),
        (nested, '{"profile": "SYNTHETIC_GEMINI_CFG_002"}\n'),
        (unrelated, "# Unrelated project notes\n"),
        (sibling_dir, "# Same prefix, different folder\n"),
    ]:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content)

    # Direct, nested, and traversal through ~/.gemini are blocked without leaking the rule name.
    for target in ("~/.gemini", "~/.gemini/oauth_creds.json", "~/.gemini/antigravity-cli/settings.json", "~/.gemini/../Documents/notes.md"):
        err = denied(policy, target)
        assert err.code == "denied_path" and ".gemini" not in str(err)

    # Symlinks (file, folder, nested through folder, dangling) into ~/.gemini are blocked.
    (home / "Documents/creds-link.json").symlink_to(creds)
    (home / "Documents/gemini-dir").symlink_to(home / ".gemini", target_is_directory=True)
    (home / "Documents/future-gemini").symlink_to(home / ".gemini/later.json")
    for link in ("~/Documents/creds-link.json", "~/Documents/gemini-dir/antigravity-cli/settings.json", "~/Documents/future-gemini"):
        assert denied(policy, link).code == "denied_path"

    # Legitimate unrelated files and sibling directories with similar names stay readable.
    assert policy.check_read("~/Documents/gemini-notes.md") == unrelated.resolve()
    assert policy.check_read("~/.gemini-notes/readme.md") == sibling_dir.resolve()

    # Local policy config cannot remove ~/.gemini from the built-in denylist.
    cfg = write_config(fs["tmp"], "[deny]\npaths = []\nnames = []\n")
    loaded = Policy.load(home=home, etc=fs["etc"], config_path=cfg)
    assert denied(loaded, "~/.gemini/oauth_creds.json").code == "denied_path"


def test_denies_sensitive_files_in_etc(policy: Policy, fs) -> None:
    assert denied(policy, str(fs["etc"] / "shadow")).code == "denied_path"
    assert denied(policy, str(fs["etc"] / "NetworkManager/system-connections/home.nmconnection")).code == "denied_path"


def test_denies_traversal_through_a_denied_folder(policy: Policy) -> None:
    # Resolves to an allowed file, but nothing legitimate needs to pass through ~/.ssh.
    assert denied(policy, "~/.ssh/../Documents/notes.md").code == "denied_path"


def test_denies_the_abel_state_folder(policy: Policy, fs) -> None:
    # The audit log lives there: requests and paths the user asked about.
    assert denied(policy, "~/.local/state/abel/audit.jsonl").code == "denied_path"


def test_denial_message_does_not_reveal_the_rules(policy: Policy) -> None:
    err = denied(policy, "~/.ssh/id_ed25519")
    assert ".ssh" not in str(err)
    assert "id_ed25519" not in str(err)


# --- symlinks ------------------------------------------------------------------------


def test_denies_symlink_to_a_denied_file(policy: Policy, fs) -> None:
    link = fs["home"] / "Documents/innocent.txt"
    link.symlink_to(fs["home"] / ".ssh/id_ed25519")
    assert denied(policy, "~/Documents/innocent.txt").code == "denied_path"


def test_denies_symlink_to_a_denied_folder(policy: Policy, fs) -> None:
    (fs["home"] / "keys").symlink_to(fs["home"] / ".ssh", target_is_directory=True)
    assert denied(policy, "~/keys/id_ed25519").code == "denied_path"


def test_denies_symlink_pointing_outside_the_roots(policy: Policy, fs) -> None:
    (fs["home"] / "shortcut").symlink_to(fs["outside"], target_is_directory=True)
    assert denied(policy, "~/shortcut/secret.txt").code == "outside_allowed_folders"


def test_denies_dangling_symlink_into_a_denied_folder(policy: Policy, fs) -> None:
    (fs["home"] / "later").symlink_to(fs["home"] / ".ssh/created-later")
    assert denied(policy, "~/later").code == "denied_path"


def test_symlink_loop_is_denied_cleanly(policy: Policy, fs) -> None:
    a, b = fs["home"] / "loop_a", fs["home"] / "loop_b"
    a.symlink_to(b)
    b.symlink_to(a)
    assert denied(policy, "~/loop_a").code == "invalid_path"


def test_allows_symlink_to_an_allowed_file(policy: Policy, fs) -> None:
    link = fs["home"] / "hypr.lua"
    link.symlink_to(fs["home"] / ".config/hypr/hyprland.lua")
    assert policy.check_read("~/hypr.lua") == (fs["home"] / ".config/hypr/hyprland.lua").resolve()


# --- malformed input -----------------------------------------------------------------


@pytest.mark.parametrize("path", ["", "   ", "~/notes\x00.md", "~/" + "a" * 5000, "~root/.bashrc"])
def test_rejects_malformed_paths(policy: Policy, path: str) -> None:
    assert denied(policy, path).code == "invalid_path"


# --- local policy file (TOML) --------------------------------------------------------


def write_config(tmp: Path, text: str) -> Path:
    path = tmp / "policy.toml"
    path.write_text(text)
    return path


def test_missing_config_file_gives_the_defaults(fs) -> None:
    policy = Policy.load(home=fs["home"], etc=fs["etc"], config_path=fs["tmp"] / "nope.toml")
    assert policy.is_readable("~/Documents/random/wireguard.conf")


def test_config_adds_denied_paths(fs) -> None:
    cfg = write_config(fs["tmp"], '[deny]\npaths = ["~/Documents/random", "~/Notes Vault"]\n')
    policy = Policy.load(home=fs["home"], etc=fs["etc"], config_path=cfg)
    assert denied(policy, "~/Documents/random/wireguard.conf").code == "denied_path"
    assert denied(policy, "~/Notes Vault/todo.md").code == "denied_path"
    assert policy.is_readable("~/Documents/notes.md")


def test_denies_traversal_through_a_folder_denied_by_path(fs) -> None:
    # "random" is not a denied *name*, so only the step-by-step walk catches this.
    cfg = write_config(fs["tmp"], '[deny]\npaths = ["~/Documents/random"]\n')
    policy = Policy.load(home=fs["home"], etc=fs["etc"], config_path=cfg)
    assert denied(policy, "~/Documents/random/../notes.md").code == "denied_path"


def test_config_adds_denied_name_patterns(fs) -> None:
    cfg = write_config(fs["tmp"], '[deny]\nnames = ["*.md"]\n')
    policy = Policy.load(home=fs["home"], etc=fs["etc"], config_path=cfg)
    assert denied(policy, "~/Documents/notes.md").code == "denied_path"


def test_config_cannot_remove_the_built_in_denylist(fs) -> None:
    cfg = write_config(fs["tmp"], '[deny]\npaths = []\nnames = []\n')
    policy = Policy.load(home=fs["home"], etc=fs["etc"], config_path=cfg)
    assert denied(policy, "~/.ssh/id_ed25519").code == "denied_path"


@pytest.mark.parametrize(
    "text",
    [
        "this is = not [valid toml",
        '[deny]\npathz = ["~/x"]\n',  # typo: must not be silently ignored
        '[allow]\npaths = ["/"]\n',  # the config file cannot add allowed folders
        '[deny]\npaths = ["relative/folder"]\n',
        '[deny]\npaths = "~/not-a-list"\n',
        '[deny]\nnames = [42]\n',
    ],
)
def test_bad_config_fails_closed(fs, text: str) -> None:
    cfg = write_config(fs["tmp"], text)
    with pytest.raises(PolicyError):
        Policy.load(home=fs["home"], etc=fs["etc"], config_path=cfg)


def test_default_config_path_follows_xdg_config_home(fs, monkeypatch) -> None:
    xdg = fs["tmp"] / "xdg"
    (xdg / "abel").mkdir(parents=True)
    (xdg / "abel/policy.toml").write_text('[deny]\npaths = ["~/Documents"]\n')
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    policy = Policy.load(home=fs["home"], etc=fs["etc"])
    assert not policy.is_readable("~/Documents/notes.md")


def test_policy_has_phase_1_limits(policy: Policy) -> None:
    assert policy.max_results == 50
    assert policy.max_read_bytes == 32 * 1024  # 32K-token model context: a 256 KB file would not fit
    assert policy.subprocess_timeout_s > 0


def test_symlink_loop_check_does_not_hang(policy: Policy, fs) -> None:
    os.symlink("self", fs["home"] / "self")
    assert denied(policy, "~/self").code == "invalid_path"


# --- local-only folders (phase 2b): readable here, never proposed to a cloud brain -----


def test_local_only_folders_from_the_config(fs) -> None:
    cfg = write_config(fs["tmp"], '[local_only]\npaths = ["~/Notes Vault"]\n')
    policy = Policy.load(home=fs["home"], etc=fs["etc"], config_path=cfg)
    vault = (fs["home"] / "Notes Vault").resolve()
    assert policy.is_readable("~/Notes Vault/todo.md")  # local-only is not denied
    assert policy.is_local_only(vault / "todo.md")
    assert policy.is_local_only(vault)
    assert not policy.is_local_only((fs["home"] / "Documents/notes.md").resolve())
    assert not policy.is_local_only((fs["home"] / "Notes Vault 2").resolve())  # same prefix, other folder


def test_no_local_only_folders_by_default(policy: Policy, fs) -> None:
    assert policy.local_only_paths == ()
    assert not policy.is_local_only((fs["home"] / "Notes Vault/todo.md").resolve())


def test_private_plugin_data_inside_a_local_only_folder_stays_denied(fs) -> None:
    cfg = write_config(fs["tmp"], '[local_only]\npaths = ["~/Notes Vault"]\n')
    policy = Policy.load(home=fs["home"], etc=fs["etc"], config_path=cfg)
    assert denied(policy, "~/Notes Vault/.obsidian/plugins/obsidian-livesync/data.json").code == "denied_path"


@pytest.mark.parametrize(
    "text",
    ['[local_only]\npaths = ["relative"]\n', '[local_only]\npaths = "~/x"\n', '[local_only]\nfolders = ["~/x"]\n'],
)
def test_bad_local_only_config_fails_closed(fs, text: str) -> None:
    with pytest.raises(PolicyError):
        Policy.load(home=fs["home"], etc=fs["etc"], config_path=write_config(fs["tmp"], text))


def test_the_owners_terminal_program_is_a_plain_list(tmp_path) -> None:
    config = tmp_path / "policy.toml"
    config.write_text('[assistant]\nterminal = ["ghostty", "-e"]\n')
    assert Policy.load(home=tmp_path, config_path=config).terminal == ("ghostty", "-e")
    for bad in ('"ghostty -e"', "[]", "[1]", '[""]', '["a\\nb"]', "[" + ",".join(['"x"'] * 9) + "]"):
        config.write_text(f"[assistant]\nterminal = {bad}\n")
        with pytest.raises(PolicyError):
            Policy.load(home=tmp_path, config_path=config)


def test_the_shell_is_one_of_a_few(tmp_path) -> None:
    config = tmp_path / "policy.toml"
    config.write_text('[assistant]\nshell = "fish"\n')
    assert Policy.load(home=tmp_path, config_path=config).shell == "fish"
    for wrong in ('"/tmp/evil"', '"git-shell"', "3"):
        config.write_text(f"[assistant]\nshell = {wrong}\n")
        with pytest.raises(PolicyError):
            Policy.load(home=tmp_path, config_path=config)
