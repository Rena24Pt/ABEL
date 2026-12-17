"""Choosing the local model: list what the model server has, switch, unload.

Works with PolyStrata's or Basalt's own API when it is there, and with any plain
OpenAI-compatible server otherwise:

- ``GET /api/models`` (PolyStrata): every installed model with its status, context size and
  memory needs; ``POST /api/models/load {"model": id}`` switches; ``POST /api/models/unload``
  frees the memory until the next request. Checked against the real server on 2026-11-28:
  the POSTs must be JSON and must not carry a foreign ``Origin`` header.
- Basalt (a ``GET /v1/models`` whose rows are ``owned_by`` "basalt"): the same list with each
  model's state and context size; ``POST /v1/load {"model": id}`` loads, ``POST /v1/unload``
  frees the memory. Checked against Basalt 0.7.3 on 2026-12-11.
- ``GET /v1/models`` (everything else, e.g. LM Studio): the list only. "Switching" then just
  means naming that model in the next request; the server loads it on demand.

Only the user switches models (``/model`` in the dev terminal); this is not a tool the model
can call. A name is only ever sent to the server if the server listed it first.
"""

from __future__ import annotations

import dataclasses
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

DEFAULT_TIMEOUT_S = 10.0
HUNG_S = 15.0  # after a server did not answer in time, ask again only after this: a menu and its command would wait twice
DEFAULT_LOAD_TIMEOUT_S = 300.0  # loading a large model can take a while
_BUSY_STATUSES = {409, 423, 429, 503}
_POLYSTRATA = ("/api/models/load", "/api/models/unload")
_BASALT = ("/v1/load", "/v1/unload")


class ModelError(Exception):
    """Listing or switching models failed. ``code`` is for the audit log, the message for the user."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ModelInfo:
    id: str
    name: str  # a display name, or the id again
    status: str  # "loaded", "unloaded", "unavailable" or "unknown"
    current: bool = False
    context: int | None = None  # tokens
    ram_gb: float | None = None
    vram_gb: tuple[float, float] | None = None  # (least, with everything on the GPU)
    problem: str | None = None  # why it cannot be loaded


class ModelManager:
    def __init__(
        self, base_url: str, *, timeout_s: float = DEFAULT_TIMEOUT_S, load_timeout_s: float = DEFAULT_LOAD_TIMEOUT_S
    ) -> None:
        parts = urlsplit(base_url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ModelError("bad_url", "The model server address must be an http(s) URL.")
        root = base_url.rstrip("/")
        self._root = root[: -len("/v1")] if root.endswith("/v1") else root
        self._timeout = timeout_s
        self._load_timeout = load_timeout_s
        self.can_load: bool | None = None  # does the server have load/unload routes? Known after list()
        self._hung_until = 0.0  # a server that did not answer in time is not waited for again until then
        self._routes = _POLYSTRATA  # where a load and an unload go; known after list()

    def list(self) -> list[ModelInfo]:
        status, data = self._request("GET", "/api/models")
        if status == 200 and isinstance(data.get("models"), list):
            self.can_load, self._routes = True, _POLYSTRATA
            return [_from_polystrata(m) for m in data["models"] if isinstance(m, dict) and m.get("id")]
        self.can_load = False
        status, data = self._request("GET", "/v1/models")
        if status != 200 or not isinstance(data.get("data"), list):
            raise ModelError("server_error", "The model server did not return a list of models.")
        if any(isinstance(m, dict) and m.get("owned_by") == "basalt" for m in data["data"]):
            self.can_load, self._routes = True, _BASALT
        return [_from_openai(m) for m in data["data"] if isinstance(m, dict) and m.get("id")]

    def switch(self, name: str) -> ModelInfo:
        """Make ``name`` the model that answers. Raises ``ModelError`` (not_found, unavailable, busy, ...)."""
        models = self.list()
        wanted = name.strip().casefold()
        target = next((m for m in models if m.id.casefold() == wanted), None) or next(
            (m for m in models if m.name.casefold() == wanted), None
        )
        if target is None:
            installed = ", ".join(m.id for m in models) or "none"
            raise ModelError("not_found", f"There is no model called {name!r}. Installed: {installed}.")
        if target.status == "unavailable":
            raise ModelError("unavailable", f"{target.id} cannot be loaded: {target.problem or 'no reason given'}.")
        if not self.can_load:  # a plain server: the next request simply names this model
            return dataclasses.replace(target, current=True)
        status, data = self._request("POST", self._routes[0], {"model": target.id}, timeout=self._load_timeout)
        if status != 200:
            raise _error(status, data)
        return dataclasses.replace(target, status="loaded", current=True)

    def unload(self) -> None:
        """Free the model's memory. The server loads it again on the next request."""
        if self.can_load is None:
            self.list()
        if not self.can_load:
            raise ModelError("unsupported", "This model server cannot unload a model on request.")
        status, data = self._request("POST", self._routes[1], {})
        if status != 200:
            raise _error(status, data)

    def figures(self) -> dict | None:
        """The server's own figures about itself (Basalt's ``GET /metrics``: state, requests, speeds,
        hardware), or None for a server that has none. Numbers and names only: no request's text."""
        status, data = self._request("GET", "/metrics")
        return data if status == 200 and isinstance(data.get("totals"), dict) else None

    def _request(self, method: str, path: str, body: dict | None = None, timeout: float | None = None) -> tuple[int, dict]:
        request = urllib.request.Request(self._root + path, method=method)
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            request.add_header("Content-Type", "application/json")  # required by PolyStrata; never an Origin header
        unreachable = ModelError("server_unavailable", f"Could not reach the model server at {self._root}.")
        if time.monotonic() < self._hung_until:
            left = max(1, round(self._hung_until - time.monotonic()))
            raise ModelError("server_unavailable", f"The model server did not answer a moment ago (it may be busy loading a model): try again in {left} s.")
        try:
            with urllib.request.urlopen(request, data=payload, timeout=timeout or self._timeout) as response:
                return response.status, _json(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, _json(exc.read())
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
                self._hung_until = time.monotonic() + HUNG_S
            raise unreachable from None


def _json(raw: bytes) -> dict:
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _error(status: int, data: dict) -> ModelError:
    error = data.get("error")
    message = str(error.get("message")) if isinstance(error, dict) and error.get("message") else f"HTTP {status}"
    if status == 404:
        return ModelError("not_found", f"The model server says: {message}.")
    if status in _BUSY_STATUSES or "running or queued" in message or "busy" in message.casefold():
        return ModelError("busy", "The model server is busy with a request. Try again in a moment.")
    return ModelError("server_error", f"The model server refused: {message}.")


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _from_polystrata(m: dict) -> ModelInfo:
    vram = m.get("vram_gb")
    least, most = (_number(vram.get("least")), _number(vram.get("all"))) if isinstance(vram, dict) else (None, None)
    context = m.get("context")
    return ModelInfo(
        id=str(m["id"]),
        name=str(m.get("display_name") or m["id"]),
        status=str(m.get("status") or "unknown"),
        current=bool(m.get("current")),
        context=context if isinstance(context, int) and not isinstance(context, bool) else None,
        ram_gb=_number(m.get("ram_gb")),
        vram_gb=(least, most) if least is not None and most is not None else None,
        problem=str(m["problem"]) if m.get("problem") else None,
    )


def _from_openai(m: dict) -> ModelInfo:
    status = m.get("status")
    value = status.get("value") if isinstance(status, dict) else status
    value = str(value) if value else "unknown"
    context = m.get("context_length")
    context = context if isinstance(context, int) and not isinstance(context, bool) and context > 0 else None
    return ModelInfo(id=str(m["id"]), name=str(m["id"]), status=value, current=value == "loaded", context=context)
