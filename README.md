# Mr. Kiri

Assistente pessoal de desktop que corre com um modelo de IA local, com um avatar animado e segurança por design.

> Em desenvolvimento: fase 0 (ligação ao modelo local). Contexto completo para agentes de IA em [`AGENTS.md`](AGENTS.md).

## Fase 0: testar a ligação ao LM Studio

Requisitos: [uv](https://docs.astral.sh/uv/) e o LM Studio com o servidor local ligado e um modelo carregado.

```bash
cd core
uv sync
uv run pytest                       # testes (não precisam do LM Studio)
uv run python -m kiri_core "Olá!"   # pergunta ao modelo local
```

Variáveis opcionais: `KIRI_LLM_BASE_URL` (por defeito `http://localhost:1234/v1`), `KIRI_LLM_MODEL`, `KIRI_LLM_TIMEOUT_S`.
