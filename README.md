# Mr. Kiri

A desktop assistant that runs on a local AI model, with an animated avatar and security by design.

> Work in progress: phase 0 (connecting to the local model) is done; phase 1 (read-only tools) is next. Full context for AI agents in [`AGENTS.md`](AGENTS.md).

## Phase 0: test the connection to the local model server

Requirements: [uv](https://docs.astral.sh/uv/) and a local OpenAI-compatible server with a model loaded (PolyStrata at `http://127.0.0.1:8080/v1`, or LM Studio).

```bash
cd core
uv sync
uv run pytest                                   # tests (no model server needed)
KIRI_LLM_BASE_URL=http://127.0.0.1:8080/v1 \
  uv run python -m kiri_core "Hi, who are you?"   # ask the local model
```

Optional environment variables: `KIRI_LLM_BASE_URL` (default `http://localhost:1234/v1`, LM Studio; for PolyStrata use `http://127.0.0.1:8080/v1`), `KIRI_LLM_MODEL`, `KIRI_LLM_TIMEOUT_S`.
