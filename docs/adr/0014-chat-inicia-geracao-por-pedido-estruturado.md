# ADR 0014: O Chat inicia geração, só por pedido estruturado e política explícita

- **Status:** Proposto. Só vale com `APROVADO HIGH <sha40>` do Felipe na SPEC [P2S-STUDIO-CHAT-FIRST-001, na versão do PR de fechamento do M0](https://github.com/Plan2Space/engineering-specs/blob/65c810bcea1da90db62a7702e01ada9519a94696/agent-bar/P2S-STUDIO-CHAT-FIRST-001.md) e nesta ADR. Nenhum agente aprova.
- **Data:** 2026-11-29
- **Relação:** emenda a [ADR 0001](0001-somente-observacao-com-uma-unica-acao.md) **apenas** para o fluxo de design. A 0001 segue valendo para o resto do Agent Bar. Se esta ADR for aceita, a 0001 ganha a nota "emendada pela 0014"; até lá ela continua **Aceito** sem alteração.

## Contexto

A ADR 0001 fixou: o Agent Bar observa e tem uma única ação viva (o passo do Claude), sem merge, push, commit nem `--execute`.
Na prática o produto já foi além disso: o cockpit ACP, o Chat com vários provedores (inclusive o Ollama) e um executor local
(`agent_bar/platform/local_job.py`, `local_tools.py`, `ollama.py`) já rodam trabalho dentro do Agent Bar. Esta ADR **reconhece**
essa erosão, não a esconde, e define o limite do que o Chat pode iniciar a partir de agora. A SPEC P2S-STUDIO-CHAT-FIRST-001 pede
que o Chat **inicie** geração de projetos (SKP, render, refinamento).

## Decisão

1. O Chat só inicia uma execução de design por um `design_request/1.x` **validado**, com política de execução explícita. O contrato
   é do `agent-runtime` ([PR do contrato](https://github.com/Plan2Space/agent-runtime/pull/88)); o Agent Bar o consome.
2. Quem decide *qual executor* roda é o roteador do `agent-runtime`. O Agent Bar **não cria novos** fila, lease, roteador nem
   runtime: envia o pedido e observa os fatos do EventStore. O executor local que já existe no agent-bar fica como está
   (adaptador do Studio chamado pelo roteador, LF-05 e LF-06) e **não é ampliado** por esta ADR; migrá-lo exige decisão própria.
3. Continuam proibidos no Agent Bar: merge, push, commit, criar ou fechar PR, alterar proteção de branch e `--execute` do
   orquestrador. A ação nova é só "gerar design", nunca operação de repositório.
   **Exceção que já existe (F4, "Mergear prontos"):** a pedido do Felipe, a tela de PRs aprova e manda mergear uma lista de
   PRs prontos que ele **confirma** num diálogo (`agent_bar/merge_ready.py`). Para LOW/MEDIUM ela posta
   `APROVADO <RISCO> <sha40>` no PR e quem mergeia é o `merge_gate` do agent-runtime (`run_gate(execute=True)`, que confere
   o HEAD de novo); para HIGH ela só posta a aprovação, e o runtime nunca mergeia HIGH. O F4 não faz push, commit nem
   cria ou fecha PR. **O Chat não herda essa exceção:** nada do fluxo de design aprova nem mergeia.
4. Políticas oferecidas no Chat: `DETERMINISTIC_ONLY`, `LOCAL_ONLY` e `LOCAL_FIRST` (padrão proposto). `EXTERNAL_ALLOWED` é
   **autorização** (`cloud_authorized` com orçamento e, sob `LOCAL_FIRST`, `auto_escalation`), não preferência por nuvem, e não
   equivale a `CLOUD_FIRST`. Essa autorização vale **só para o pedido** e nunca é herdada.
5. Papéis: Claude e Codex evoluem as capacidades; ferramentas determinísticas assumem geometria, posicionamento, circulação,
   colisões e validação; modelos locais interpretam intenção, imagem e problemas não determinísticos.

## O que existe hoje e o que esta ADR exige construir

Esta tabela é o limite honesto da ADR: nada abaixo é prometido como já existente se a coluna "Hoje" diz o contrário.

| Mecanismo | Hoje | Onde / o que falta |
|---|---|---|
| Teste que proíbe `git push`, `git commit`, `gh pr merge`, `--execute` | **Parcial**: o teste varre só os módulos de nível superior de `agent_bar/` (como `controls`, importado como `ctl`); `cockpit/` e `platform/`, onde vivem o Chat e o executor local, ficam de fora | `tests/test_agent_bar.py::test_no_module_of_the_bar_can_commit_push_merge_or_kill_by_image_name`. `cockpit/merge_guard.py` contém essas strings só como detecção, e `cockpit/workflows.py` contém `git commit` apenas dentro de um texto de prompt (não executa). Falta um teste para o caminho novo de geração, com escopo e allowlist explícitos |
| F4 "Mergear prontos" (exceção ao item 3) | **Existe**: lista confirmada pelo Felipe; LOW/MEDIUM aprovados e mergeados pelo `merge_gate` do runtime; HIGH só aprovação | `agent_bar/merge_ready.py` (`execute` posta o `APROVADO`; `runtime_gate` chama `run_gate(execute=True)`). Fora do Chat; o Chat não herda |
| `AGENT_BAR_OBSERVE_ONLY=1` | **Existe, mas não cobre geração**: bloqueia aprovações e ações legadas | `cockpit/ui/approval_panel.py`, `window.py`. Falta fazer o início de geração respeitá-lo |
| Broker de permissão | **Existe** para pedidos de permissão dos agentes (ACP) | `cockpit/permission_broker.py`. Falta ligar a geração do Chat a ele |
| Cancelamento | **Existe** no executor local | `platform/local_job.py` (`CANCELLED`). Falta o botão no fluxo de design |
| Validação do `design_request` | **Não existe no agent-bar** | Contrato e validador no agent-runtime (PR aberto, sem aprovação) |
| Estratégia `DETERMINISTIC_ONLY` e autorização por pedido | **Não existe no `main`** | agent-runtime [PR da estratégia](https://github.com/Plan2Space/agent-runtime/pull/87), aberto, sem aprovação |
| Prova de zero chamada externa em `LOCAL_ONLY` e `DETERMINISTIC_ONLY` | **Não existe de ponta a ponta**; o runtime registra e testa por espião | Falta a prova integrada com o Chat (SPEC M3) |
| Autorização não persistida entre pedidos | **Não existe no agent-bar** | Falta teste de reabertura do Agent Bar |

Sem esses itens a geração pelo Chat **não deve ser habilitada**. Esta ADR não os promete como feitos.

## AS-IS (main do agent-bar, 2026-11-29)

```mermaid
flowchart LR
  U["Usuário"] --> CH["Chat do cockpit: texto e sessões"]
  CH --> PV["Provedores: ACP Claude, CLI, Ollama"]
  PV --> LT["Executor local: local_job, local_tools, ollama"]
  LT --> MCP["Motor via MCP"]
  CH -. "contexto de Design como texto" .-> DV["Aba Design"]
  PB["Broker de permissão ACP"] -.-> PV
  OO["OBSERVE_ONLY: aprovações e ações legadas"] -.-> PB
  T1["teste de comandos proibidos: só pacote ctl"] -.-> CH
  PR["Tela de PRs: F4 Mergear prontos, lista confirmada"] -->|"APROVADO no PR"| GH["GitHub"]
  PR -->|"LOW/MEDIUM: run_gate execute"| MG["merge_gate do agent-runtime"]
  MG --> GH
```

## TO-BE (proposto)

```mermaid
flowchart LR
  U["Usuário"] --> CH["Chat: anexos, tags, comandos"]
  CH --> DR["design_request validado no agent-runtime"]
  DR -->|"Policy: DETERMINISTIC_ONLY, LOCAL_ONLY, LOCAL_FIRST"| RR["Task Router do agent-runtime"]
  RR --> ENG["Motor"]
  RR -. "autorização só deste pedido" .-> EXT["Provedor externo"]
  CH -->|"permissão, cancelar, OBSERVE_ONLY"| G["Guardas a construir"]
  RR --> EV["EventStore: fatos reais"]
  EV --> DV["Aba Design e notificações"]
```

## Sequência proposta

```mermaid
sequenceDiagram
  actor U as Usuário
  participant C as Chat
  participant G as Guardas
  participant R as Agent Runtime
  participant E as Motor
  U->>C: pedido
  C->>R: design_request, para validar
  R-->>C: erros tipados, ou pedido válido
  C->>G: OBSERVE_ONLY, permissão, política
  G-->>C: permitido, ou recusado
  C->>R: executar com Policy e autorização do pedido
  R->>E: operação por ferramenta do motor
  E-->>R: artefatos
  R-->>C: fatos do EventStore
  C-->>U: progresso real e resultado
```

## Alternativas consideradas

- **Manter a ADR 0001 intacta:** impede o objetivo do produto e finge um limite que o código já não tem.
- **Chat com executor próprio dentro do Agent Bar:** descartada; duplica o runtime e cria o caminho paralelo que a 0001 proibiu.
- **Texto livre da LLM disparando ferramentas:** descartada; só o contrato validado inicia execução.
- **Revogar a ADR 0001:** descartada; o resto do Agent Bar continua observador.

## Consequências

- ✅ Um único caminho (pedido → roteador → motor), com fatos observáveis e autorização por pedido.
- ⚠️ As quatro últimas linhas da tabela (validação do pedido, estratégia `DETERMINISTIC_ONLY` e autorização por pedido, prova de zero chamada externa, autorização não persistida) não existem hoje, e faltam ainda a ligação do broker de permissão e o botão de cancelar no fluxo de design e a cobertura de geração pelo `OBSERVE_ONLY`. A geração fica desligada até existirem.
- ⚠️ Depende do contrato `design_request` e da estratégia `DETERMINISTIC_ONLY` serem aprovados no agent-runtime.
- ⚠️ A ADR 0001 e a 0014 convivem até a decisão: uma descreve o limite histórico, a outra o limite proposto.

## Rollback

Não aceitar esta ADR mantém o estado atual. Se aceita e depois revertida, a geração pelo Chat volta a ficar desligada e a 0001 volta a valer inteira; nenhum dado migra.
O desligamento por `AGENT_BAR_OBSERVE_ONLY=1` só será uma proteção de rollback **depois** que o início de geração passar a respeitá-lo
(hoje ele não cobre geração, ver a tabela); até lá o rollback é remover o caminho de geração.

## Evidência exigida na implementação

- sem `design_request` válido o Chat não chama o runtime;
- `AGENT_BAR_OBSERVE_ONLY=1` bloqueia o início de geração;
- o caminho novo de geração não invoca `git` nem `gh` (escopo e allowlist explícitos; `merge_guard` é detector);
- reabrir o Agent Bar e criar novo pedido volta `cloud_authorized=false`, `cloud_token_budget=0`, `auto_escalation=false`;
- em `LOCAL_ONLY` e `DETERMINISTIC_ONLY`, fatos do EventStore sem `executed_by_kind=cloud` e, em `DETERMINISTIC_ONLY`, com `inference_calls=0`.
