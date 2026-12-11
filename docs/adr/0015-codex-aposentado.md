# ADR 0015: Codex aposentado do escopo operacional

- **Status:** Aceito (2026-12-11).
- **Origem:** decisão do proprietário de 2026-12-11 (Plan2Space Fase 1, §2 "Retirada do Codex"). Par no
  `Plan2Space/agent-runtime`: ADR 0005 (`agent_identity`: `AgentRetired`).

## Contexto
O Codex aparecia em seis lugares operacionais: descoberta (`codex-cli`, `codex-acp`), health (status de login),
seletor do Chat (`codex-acp` no PATH), coleta da barra (`collect_codex`), ícone e cor na barra, e cenários de
demonstração. A Fase 1 tira o Codex do escopo ativo sem apagar o histórico nem especializar o código para
Claude/Ollama.

## Decisão
1. **Registro genérico de aposentados** em `agent_bar/platform/retired.py` (`Retirement`: família, data, motivo,
   ids de provedor, executáveis). Aposentar outro provedor é uma entrada nova; nenhum módulo tem `if codex`.
2. **Fora da seleção e da descoberta.** `discover()` pula candidato aposentado (mesmo passado à mão); o seletor do
   Chat não oferece o Codex nem com `codex-acp` instalado.
3. **Fora dos indicadores.** A barra não coleta, não desenha logo nem cor e não reserva caixa para o Codex
   (`LOCAL_AGENTS = ("Ollama",)`); os cenários de demonstração usam Ollama no lugar.
4. **Lançar recusa com o motivo.** `AcpClient._resolve_argv` recusa executável aposentado (nome, shim ou caminho)
   com `AcpError("RETIRED", motivo)` antes de procurar no PATH; `classify` devolve `retired`. Nenhum processo nasce.
   Vale também para `AGENT_BAR_COCKPIT_AGENT=codex-acp`.
5. **Dependências exclusivas removidas** só onde nada mais usa: `collect_codex`, `codex_auth` e as entradas de
   login do Codex no health, `_logo_codex`, a cor e o campo `Snapshot.codex`.
6. **Histórico preservado.** Heartbeats com `agents=["codex"]` e execuções antigas de governança gravadas pelo
   Codex continuam lidos e projetados (testes em `tests/platform/test_retired_providers.py`).

## Consequências
- Com um só agente local, a ordem "o parado sai antes" do corte de largura não tem mais par para comparar; o
  código continua genérico e volta a valer com um segundo agente local.
- As cores `LOGO_CODEX_*` em `cockpit/ui/theme/drawing.py` ficaram sem uso (arquivo do cockpit, em edição pela
  frente B do Chat); saem num passo de limpeza.
- Documentos e ADRs anteriores que citam o Codex registram o que era verdade então e não mudam.

## Evidência
`tests/platform/test_retired_providers.py`, `tests/platform/test_discovery_health.py`,
`tests/cockpit/test_chat_agent_picker.py`, `tests/test_local_agents.py`, `tests/test_agent_bar_observability.py`.
