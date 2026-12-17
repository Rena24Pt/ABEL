"""The mark a coding agent carries in its environment, so that the windows it opens go to the agents' workspace.

``ABEL_AGENT=t<N>`` is the agent ABEL started in terminal t<N>; ``ABEL_AGENT=pid:<N>`` one started through the shell
functions in ``contrib/shell``, ``<N>`` being its own process id. Every program an agent starts inherits it.
"""

from __future__ import annotations

import re

NAME = "ABEL_AGENT"
MARKER = re.compile(r"t[1-9][0-9]{0,8}|pid:(?:[2-9]|[1-9][0-9]{1,9})")  # pid 1 is init: never an agent
ALIVE_FILE = "agents"  # beside tmux's socket, in ABEL's private folder: the t<N> of every agent that has not ended


def valid(value: str) -> bool:
    return MARKER.fullmatch(value) is not None
