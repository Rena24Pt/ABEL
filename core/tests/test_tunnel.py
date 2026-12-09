"""The owner's VPN tunnel: one named connection, three fixed commands, asked first, reported truthfully."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from kiri_core.agent import build_registry
from kiri_core.permissions import Policy, PolicyError
from kiri_core.tools.base import ToolError
from kiri_core.tools.tunnel import Tunnel, TunnelStatus, TunnelSwitch, TunnelSwitchParams, check_name


class Network:
    """A stand-in for nmcli: one connection, what kind it is, whether it is up, and what was run."""

    def __init__(self, kind: str = "wireguard", up: bool = False, exists: bool = True, stuck: bool = False) -> None:
        self.kind, self.up, self.exists, self.stuck, self.ran = kind, up, exists, stuck, []

    def __call__(self, argv, **kw):
        self.ran.append(argv[1:])
        assert kw["env"] == {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"} and kw["stdin"] is subprocess.DEVNULL and kw["timeout"] <= 30
        if "show" in argv:
            if not self.exists:
                return subprocess.CompletedProcess(argv, 10, "", "Error: no such connection profile.")
            return subprocess.CompletedProcess(argv, 0, f"connection.type:{self.kind}\n" + ("GENERAL.STATE:activated\n" if self.up else ""), "")
        if not self.stuck:
            self.up = "up" in argv
        return subprocess.CompletedProcess(argv, 4 if self.stuck else 0, "", "Error: Connection activation failed." if self.stuck else "")


class Yes:
    def __init__(self, answer=True) -> None:
        self.answer, self.asked = answer, []

    def confirm(self, request):
        self.asked.append(request)
        return self.answer


def tools(network: Network, name: str = "Home VPN"):
    tunnel = Tunnel(name, nmcli="/usr/bin/nmcli", run=network)
    return TunnelStatus(tunnel), TunnelSwitch(tunnel)


def call(tool, arguments: dict, confirm=None):
    from kiri_core.tools.base import ToolRegistry

    registry = ToolRegistry()
    registry.register(tool)
    return registry.call(tool.name, arguments, confirm=confirm)


def test_status_says_what_networkmanager_says() -> None:
    network = Network(up=True)
    status, _ = tools(network)
    assert call(status, {}).data == {"tunnel": "Home VPN", "connected": True}
    assert network.ran == [["--terse", "--fields", "connection.type,GENERAL.STATE", "connection", "show", "id", "Home VPN"]]
    network.up = False
    assert call(status, {}).data["connected"] is False


def test_switching_asks_first_runs_one_fixed_command_and_reports_the_real_state() -> None:
    network = Network()
    _, switch = tools(network)
    asked = Yes()
    result = call(switch, {"on": True}, confirm=asked)
    assert result.data == {"tunnel": "Home VPN", "connected": True}
    (request,) = asked.asked
    assert request.summary == "Turn your VPN tunnel on?" and dict(request.details) == {"Tunnel": "Home VPN", "Now": "off", "Then": "your traffic goes through the tunnel"}
    assert ["--wait", "20", "connection", "up", "id", "Home VPN"] in network.ran
    assert call(switch, {"on": False}, confirm=asked).data["connected"] is False
    assert ["--wait", "20", "connection", "down", "id", "Home VPN"] in network.ran
    assert all(ran[-2:] == ["id", "Home VPN"] for ran in network.ran)  # never anything but that one connection


def test_without_a_yes_nothing_is_switched() -> None:
    network = Network()
    _, switch = tools(network)
    with pytest.raises(ToolError) as error:
        call(switch, {"on": True}, confirm=Yes(False))
    assert error.value.code == "declined" and not network.up and not any("up" in ran for ran in network.ran)
    with pytest.raises(ToolError) as nobody:
        call(switch, {"on": True})
    assert nobody.value.code == "needs_confirmation"


def test_she_does_not_say_it_is_on_when_it_is_not() -> None:
    network = Network(stuck=True)
    _, switch = tools(network)
    with pytest.raises(ToolError) as error:
        call(switch, {"on": True}, confirm=Yes())
    assert error.value.code == "not_switched" and "still off" in str(error.value) and "activation failed" in str(error.value)


def test_what_cannot_be_done_is_refused_before_asking() -> None:
    asked = Yes()
    for network, on, code in [(Network(up=True), True, "unchanged"), (Network(up=False), False, "unchanged"), (Network(kind="802-3-ethernet"), True, "not_a_tunnel"),
                              (Network(kind="wifi", up=True), False, "not_a_tunnel"), (Network(exists=False), True, "not_found")]:  # fmt: skip
        _, switch = tools(network)
        with pytest.raises(ToolError) as error:
            call(switch, {"on": on}, confirm=asked)
        assert error.value.code == code and not any(word in ran for ran in network.ran for word in ("up", "down"))
    assert asked.asked == []


@pytest.mark.parametrize("bad", ["", " vpn", "vpn ", "-h", "--help", "a/b", "x" * 80, "vpn;reboot", "vpn\nup", "$(id)", 5, None])
def test_only_a_plain_connection_name_is_a_tunnel(bad) -> None:
    with pytest.raises(ValueError):
        check_name(bad)
    with pytest.raises(ValueError):
        Tunnel(bad)


def test_a_name_with_spaces_is_one_argument_after_id_and_nothing_more() -> None:
    network = Network()
    status, _ = tools(network, "id other up")  # words that mean something to nmcli elsewhere: here only a name
    call(status, {})
    assert network.ran[0][-2:] == ["id", "id other up"]


def test_the_only_parameter_is_on_or_off() -> None:
    for bad in [{}, {"on": "yes"}, {"on": 1}, {"on": True, "name": "other"}, {"connection": "x"}]:
        with pytest.raises(ValidationError):
            TunnelSwitchParams(**bad)


def test_the_tools_exist_only_when_a_tunnel_is_set_and_never_for_a_brain_elsewhere(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    cfg = tmp_path / "policy.toml"
    cfg.write_text('[assistant]\ntunnel = "Home VPN"\n')
    policy = Policy.load(home=home, etc=tmp_path / "etc", config_path=cfg)
    assert policy.tunnel == "Home VPN"
    assert {"tunnel_status", "tunnel_switch"} <= set(build_registry(policy, assistant=True).names())
    assert not {"tunnel_status", "tunnel_switch"} & set(build_registry(policy.off_machine(), assistant=True).names())
    assert not {"tunnel_status", "tunnel_switch"} & set(build_registry(Policy.default(home=home, etc=tmp_path / "etc"), assistant=True).names())
    assert "tunnel_switch" not in policy.dont_ask  # it always asks
    cfg.write_text('[assistant]\ntunnel = "--help"\n')
    with pytest.raises(PolicyError):
        Policy.load(home=home, etc=tmp_path / "etc", config_path=cfg)


def test_the_tunnel_cannot_be_put_on_the_dont_ask_list(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    cfg = tmp_path / "policy.toml"
    cfg.write_text("[dont_ask]\ntunnel_switch = true\n")
    with pytest.raises(PolicyError):
        Policy.load(home=home, etc=tmp_path / "etc", config_path=cfg)
