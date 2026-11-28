# IPC protocol: avatar ↔ core

Version 1. The core (Python) owns every decision; the avatar (Rust) shows things and passes on what the
user typed or clicked. They talk over a Unix socket.

- **Socket:** `$XDG_RUNTIME_DIR/kiri.sock`, created by the core with mode 600. Start the core with
  `uv run python -m kiri_core --serve`.
- **Framing:** one JSON object per line (UTF-8, `\n` at the end). A line may be at most 64 KB.
- **One avatar at a time.** A second connection gets `{"type":"error","code":"busy",...}` and is closed.
- **Text is data.** Message texts can contain anything, including newlines and control characters (they are
  escaped by JSON on the wire). The avatar must draw them as plain text and never interpret them.

## Core → avatar

| Message | Fields | Meaning |
|---|---|---|
| `hello` | `protocol` (number), `state` | first message after connecting |
| `state` | `value`: `idle`, `thinking`, `confirm_request`, `offline` | what Mr. Kiri is doing; drives the animation |
| `assistant_message` | `text`, `request_id`, `source` (`local`, `cloud`, ...), `actions`, `cost_usd` (number or null) | the answer |
| `confirm_request` | `id`, `action` (tool name), `level` (`change` or `cloud`), `summary`, `details` (list of `[label, value]`) | the user must say yes or no |
| `error` | `code`, `message`, sometimes `request_id` | a request failed, or a message was not accepted |
| `reset_done` | | the conversation was forgotten |

`actions` lists the tool calls that really ran, from the core's own record:
`[{"tool": "read_file", "outcome": "ok" | "error" | "skipped", "error_code": null | "..."}]`.

After every answer or error the core sends a `state`: `idle`, or `offline` when the model server could not be
reached.

## Avatar → core

| Message | Fields | Meaning |
|---|---|---|
| `user_message` | `text` (1 to 4000 characters) | what the user typed |
| `confirm_response` | `id`, `approved` | the answer to the open `confirm_request` |
| `reset` | | forget the conversation |

Messages are validated strictly: an unknown type, a missing or extra field or a wrong value type gets
`error` with code `bad_message`, and nothing else happens.

## Confirmations

```json
{"type": "state", "value": "confirm_request"}
{"type": "confirm_request", "id": "72b3a3cacfd9", "action": "add_note", "level": "change",
 "summary": "Save this note?", "details": [["File", "~/Notes/notes.md"], ["Note", "dentist on Monday"]]}
```

The avatar shows `summary` and every `details` pair exactly as sent, then answers:

```json
{"type": "confirm_response", "id": "72b3a3cacfd9", "approved": true}
```

Only this is a yes: the `id` of the open request and `approved` being the JSON value `true`. Everything else
is a no: `false`, any other value, another id, no answer within 5 minutes, a closed connection. While a
confirmation is open, other messages are answered with an error (`waiting_for_confirmation`,
`nothing_to_confirm` or `bad_message`) and dropped; they are not queued. With no avatar connected, nothing
can be confirmed.

## Example

```json
← {"type": "hello", "protocol": 1, "state": "idle"}
→ {"type": "user_message", "text": "How much RAM is free?"}
← {"type": "state", "value": "thinking"}
← {"type": "assistant_message", "text": "About 16 GB of 30 GB.", "request_id": "61ff…", "source": "local",
   "actions": [{"tool": "system_status", "outcome": "ok", "error_code": null}], "cost_usd": null}
← {"type": "state", "value": "idle"}
```

## Not in version 1 yet

The dev terminal's commands (`/brain`, `/cloud`, `/model`, `/cd`, `/guide`), cancelling a running request, and
the `listening` / `speaking` states (voice).
