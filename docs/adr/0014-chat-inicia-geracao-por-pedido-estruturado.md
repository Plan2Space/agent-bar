# ADR 0014: O Chat inicia geração, só por pedido estruturado e política explícita

- **Status:** Proposto (vale só após `APROVADO HIGH <sha40>` do Felipe na SPEC P2S-STUDIO-CHAT-FIRST-001, engineering-specs#108)
- **Data:** 2026-11-28
- **Relação:** emenda a [ADR 0001](0001-somente-observacao-com-uma-unica-acao.md) para o fluxo de design; não a revoga para o resto do Agent Bar.

## Contexto
A ADR 0001 fixou: o Agent Bar observa e tem uma única ação viva (o passo do Claude), sem merge, push, commit nem `--execute`. O produto evoluiu (cockpit ACP, Chat com provedores e executor local) e a SPEC P2S-STUDIO-CHAT-FIRST-001 pede que o Chat **inicie** geração de projetos (SKP, render, refinamento). Sem um limite novo e explícito, isso viraria exatamente o "segundo orquestrador" que a ADR 0001 quis evitar.

## Decisão
1. O Chat pode iniciar uma execução de design **somente** por um `design_request` validado (contrato versionado) com `execution_policy` explícita.
2. Quem decide *qual executor* roda é o roteador do `agent-runtime` (P2S-LOCAL-FIRST-EXECUTION-001). O Agent Bar **não cria novos** fila, lease, roteador nem runtime; ele envia o pedido e **observa** os fatos do EventStore. O executor local que já existe no agent-bar (`platform/local_job.py`, `local_tools.py`, `ollama.py`) é reconhecido como erosão prévia da ADR 0001, **fica como está** (adaptador do Studio chamado pelo roteador, conforme LF-05/LF-06) e não é ampliado por esta ADR; migrá-lo ao runtime exige decisão própria.
3. Cada execução exige permissão pelo broker existente, tem botão de cancelar e é um job persistente com eventos reais.
4. Continuam proibidos no Agent Bar: merge, push, commit, criar ou fechar PR, alterar proteção de branch e `--execute` do orquestrador. A ação nova é só "gerar design", nunca operação de repositório.
5. Em `LOCAL_ONLY` e `DETERMINISTIC_ONLY`, sem candidato o pedido é recusado (`ROUTING_REFUSED`) e termina em `EXECUTION_FAILED`; nunca há chamada externa sem opt-in **por pedido**: `cloud_authorized`, `cloud_token_budget` e `auto_escalation` não são persistidos entre pedidos, voltam a `false`, `0` e `false` a cada `design_request`, e só o Felipe os liga.
6. `AGENT_BAR_OBSERVE_ONLY=1` desativa também o início de geração pelo Chat.
7. Políticas (decisão do Felipe, mensagem de 2026-11-28 no chat da sessão do autor; relato a confirmar no PR), sem criar segunda política de roteamento: `DETERMINISTIC_ONLY` (só motor, nenhuma
   LLM; valor novo de `strategy`, por emenda ao contrato do Task Router), `LOCAL_ONLY` (determinístico + Ollama, sem inferência
   externa) e `LOCAL_FIRST` (padrão proposto para produção). `EXTERNAL_ALLOWED` é uma **autorização** (`cloud_authorized` com
   orçamento e, sob `LOCAL_FIRST`, `auto_escalation`), não uma preferência por nuvem, e **não** equivale a `CLOUD_FIRST`.
8. Papéis: Claude e Codex evoluem as capacidades; ferramentas determinísticas assumem geometria, posicionamento, circulação,
   colisões e validação; modelos locais interpretam intenção, imagem e problemas não determinísticos.

## Alternativas consideradas
- **Manter a ADR 0001 intacta:** impede o objetivo do produto (Chat como interface principal).
- **Chat com executor próprio dentro do Agent Bar:** descartada; duplica o runtime e cria o caminho paralelo de execução que a ADR 0001 proibiu.
- **Texto livre da LLM disparando ferramentas:** descartada; só o contrato validado inicia execução.

## Consequências
- ✅ O limite de poder segue pequeno e auditável: um único caminho (pedido → roteador → motor), com fatos observáveis.
- ✅ O teste existente da ADR 0001 (`tests/test_agent_bar.py`, que varre só o pacote `ctl`) continua verde. Ele **não** cobre o agent-bar inteiro: `agent_bar/cockpit/merge_guard.py` contém as strings `gh pr merge` e `git push` como detecção, não execução.
- ⚠️ Exige testes novos: o Chat não inicia nada sem `design_request` válido; `OBSERVE_ONLY` bloqueia; zero externo em `LOCAL_ONLY`.
- ⚠️ Depende do `design_request` v1 e de P2S-LOCAL-FIRST-EXECUTION-001 estarem aprovados.

## Evidência (a produzir com a implementação)
- teste: sem `design_request` válido o Chat não chama o runtime;
- teste: `AGENT_BAR_OBSERVE_ONLY=1` bloqueia a geração;
- teste: o caminho novo de geração (módulos adicionados por esta frente) não invoca `git` nem `gh`; escopo e allowlist explícitos, com `merge_guard` declarado como detector e não executor;
- teste: reabrir o Agent Bar e criar um novo `design_request` volta `cloud_authorized=false`, `cloud_token_budget=0`, `auto_escalation=false`;
- teste: em `LOCAL_ONLY` e `DETERMINISTIC_ONLY`, fatos do EventStore sem `executed_by_kind=cloud`.
