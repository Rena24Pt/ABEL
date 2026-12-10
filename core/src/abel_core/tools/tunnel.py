"""The owner's one VPN tunnel: is it on, and turning it on or off when asked.

The tunnel is a NetworkManager connection of type WireGuard, named once by the owner in the
settings (``[assistant] tunnel``). Nothing else can be reached from here:

- only that one connection, addressed by ``id NAME`` (never an option, never a path), and only if
  NetworkManager itself says its type is ``wireguard``;
- only three fixed commands (show, up, down) of ``nmcli``, as the ordinary user: NetworkManager
  lets the logged-in user switch their connections, so there is no root, no sudo and no helper;
- switching asks first, every time (it is not on the "don't ask" list), and what is reported
  afterwards is what NetworkManager says the state is, not what was asked for.

A brain on another machine is not given these tools.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from abel_core.tools.base import PermissionLevel, Tool, ToolError, ToolResult

SAFE_PATH = "/usr/bin:/bin"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,62}$")
_SHOW_S, _SWITCH_S = 5, 30


def check_name(name: object) -> str:
    """A connection's name as the settings may hold it. Raises ``ValueError``."""
    if not isinstance(name, str) or not NAME_RE.fullmatch(name) or name != name.strip():
        raise ValueError("must be the name of a NetworkManager connection (letters, digits, spaces, . _ -)")
    return name


class Tunnel:
    """The one connection, and the three things done with it."""

    def __init__(self, name: str, nmcli: Path | str | None = None,
                 run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> None:  # fmt: skip
        self.name = check_name(name)
        self._nmcli, self._run = nmcli, run

    def _call(self, arguments: list[str], timeout: int) -> subprocess.CompletedProcess:
        binary = str(self._nmcli) if self._nmcli else shutil.which("nmcli", path=SAFE_PATH)
        if not binary:
            raise ToolError("tool_unavailable", "NetworkManager's nmcli is not installed.")
        try:
            return self._run([binary, *arguments], env={"PATH": SAFE_PATH, "LANG": "C.UTF-8"}, capture_output=True, text=True,
                             timeout=timeout, stdin=subprocess.DEVNULL)  # fmt: skip
        except subprocess.TimeoutExpired:
            raise ToolError("timeout", "NetworkManager did not answer in time.") from None
        except OSError:
            raise ToolError("tool_unavailable", "NetworkManager's nmcli could not be run.") from None

    def connected(self) -> bool:
        """Is the tunnel up? Raises ``ToolError`` when there is no such connection, or it is not a tunnel."""
        done = self._call(["--terse", "--fields", "connection.type,GENERAL.STATE", "connection", "show", "id", self.name], _SHOW_S)
        if done.returncode != 0:
            raise ToolError("not_found", "NetworkManager has no connection with the name that is set as your tunnel.")
        fields = dict(line.split(":", 1) for line in done.stdout.splitlines() if ":" in line)
        if fields.get("connection.type") != "wireguard":
            raise ToolError("not_a_tunnel", "The connection set as your tunnel is not a WireGuard tunnel, so I leave it alone.")
        return fields.get("GENERAL.STATE") == "activated"

    def switch(self, on: bool) -> bool:
        """Turn it on or off; returns the state NetworkManager reports afterwards."""
        done = self._call(["--wait", "20", "connection", "up" if on else "down", "id", self.name], _SWITCH_S)
        now = self.connected()
        if now != on:
            reason = " ".join((done.stderr or done.stdout or "").split())[:200]
            raise ToolError("not_switched", f"The tunnel is still {'off' if on else 'on'}. NetworkManager said: {reason or 'nothing'}")
        return now


class NoParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class TunnelStatus(Tool):
    """Say whether the user's VPN tunnel (WireGuard) is on or off right now."""

    gives_content = False  # on or off: nothing read from a file or a page

    name = "tunnel_status"
    level = PermissionLevel.READ
    Params = NoParams

    def __init__(self, tunnel: Tunnel) -> None:
        self.tunnel = tunnel

    def run(self, params: NoParams) -> ToolResult:
        on = self.tunnel.connected()
        return ToolResult(data={"tunnel": self.tunnel.name, "connected": on}, audit={"connected": on})


class TunnelSwitchParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    on: bool = Field(description="true to turn the VPN tunnel on (connect), false to turn it off (disconnect).")


class TunnelSwitch(Tool):
    """Turn the user's VPN tunnel (WireGuard) on or off, when they ask for it: "turn on the VPN",
    "disconnect the tunnel". The user is asked first. Report what the result says: the tunnel is on
    only when the result says connected is true.
    """

    gives_content = False

    name = "tunnel_switch"
    level = PermissionLevel.CHANGE
    Params = TunnelSwitchParams
    sends_out: ClassVar[bool] = False

    def __init__(self, tunnel: Tunnel) -> None:
        self.tunnel = tunnel

    def describe(self, params: TunnelSwitchParams) -> tuple[str, list[tuple[str, str]]]:
        now = self.tunnel.connected()
        if now == params.on:
            raise ToolError("unchanged", f"The tunnel is already {'on' if now else 'off'}.")
        effect = "your traffic goes through the tunnel" if params.on else "your traffic goes out directly again"
        return f"Turn your VPN tunnel {'on' if params.on else 'off'}?", [("Tunnel", self.tunnel.name), ("Now", "on" if now else "off"), ("Then", effect)]

    def run(self, params: TunnelSwitchParams) -> ToolResult:
        now = self.tunnel.switch(params.on)
        return ToolResult(data={"tunnel": self.tunnel.name, "connected": now}, audit={"connected": now})
