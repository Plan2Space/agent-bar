# agent-bar — instruções para agentes

P2S Studio: barra flutuante do Windows (PySide6) e o Cockpit ACP. Pacote `agent_bar`. Visão geral em `README.md`, detalhes em `docs/README.md`.

## Comandos
```
uv sync --locked --extra dev
uv run ruff check .
uv run pytest -q          # telas: QT_QPA_PLATFORM=offscreen; PYTHONUTF8=1
uv lock --check           # mudou dependência no pyproject.toml: rode `uv lock` e commite o uv.lock
```
Os testes marcados `real_agent`, `local_env`, `real_network` e `real_github` ficam fora por padrão (custam tokens ou dependem da máquina).

## Regras
- A UI é só Windows (CIM/PowerShell, Win32) e a suíte é validada nele; no Linux a suíte completa não terminou em 15 min (2026-12-27).
- A barra só observa: não faz merge, push, commit nem abre PR, e não inicia nem para agentes.
- Agentes do cockpit rodam com o ambiente filtrado (sem `ANTHROPIC_*`, `GH_*`, `TOKEN`, `SECRET`, `KEY`). Fechar uma permissão é recusar.
- O Agent Bar nunca grava no EventStore do `agent-runtime` (`docs/contracts/READER_CONTRACT.md`).
- `agent_bar/cockpit/devmode.py` bloqueia comandos irreversíveis: mudança nele é HIGH.
- PR que toca a Revisão visual traz o bloco do gate local (ver `.github/pull_request_template.md`).

## Validação e fluxo
- GitHub Actions desligado: testes no SHA exato, `p2s/local-gate` (agent-runtime `local_gate`) e revisão independente antes do merge.
- Branch curta a partir de `main` e PR. HIGH só com `APROVADO HIGH <sha40>` do dono.
- SPECs em `Plan2Space/engineering-specs` (`agent-bar/`), citadas por SHA.
- Skills: `Plan2Space/claude-engineering-skills` `v0.9.3` (`3f93ccb001d4609527587ddfa1a716ca5a09b38c`); registre skill e SHA na evidência.
