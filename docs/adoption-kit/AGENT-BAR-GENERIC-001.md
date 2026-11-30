# AGENT-BAR-GENERIC-001 — Plataforma de engenharia assistida por agentes

Status: proposta de referência, independente de domínio. Não é uma declaração de que todas as capacidades descritas já existem em uma implementação de origem.

## 1. Missão e adaptação

Construir uma central de controle de agentes de IA para uma aplicação existente, com barra flutuante, cockpit de trabalho, runtime durável, harness de validação, RAG e integração ao ciclo de engenharia. A aplicação alvo continua sendo dona de suas regras de negócio, dados, APIs e arquitetura. Antes de escolher tecnologias, inventariar seus repositórios, stack, SO, testes, CI, segurança, ferramentas e fluxos. Reutilizar componentes existentes; não criar novos serviços ou repos por padrão. Python/PySide6, SQLite, ACP, MCP, Qdrant e Ollama são opções de referência, não exigências. Para Java, Node, .NET ou outra stack, adaptar interfaces e persistência aos padrões locais.

## 2. Arquitetura e ownership

| Camada | Responsabilidade |
|---|---|
| Agent Bar | Barra flutuante, status, alertas e acesso rápido; observação por padrão |
| Cockpit | Chat, sessões, ferramentas, plano, permissões e histórico |
| Runtime | Jobs, adapters, supervisor, políticas, roteamento, retry, recuperação |
| Harness | Contratos executáveis, fixtures, gates determinísticos e verificação independente |
| RAG | Indexação e recuperação autorizada de contexto com fontes e versões |
| Produto | Regras de domínio, ferramentas, APIs, dados e execução real |
| Evidence | Artefatos, logs sanitizados, manifests, métricas e vereditos |
| Git/CI | Revisão, checks, branch protection e rastreabilidade |

```mermaid
flowchart TD
 U[Usuario] --> B[Barra flutuante]
 B --> C[Cockpit]
 C --> R[Runtime e politicas]
 R --> A[Adapters de agentes]
 A --> T[Gateway de ferramentas]
 T --> P[Aplicacao alvo]
 R --> K[RAG e skills]
 K --> D[Fontes autorizadas]
 P --> H[Harness independente]
 H --> E[Evidence]
 R --> S[EventStore e outbox]
 S --> B
 S --> C
 E --> C
 R --> G[Git e CI]
 G --> B
 H --> R
```

As setas são fluxos lógicos, não exigem dependências diretas entre módulos. A UI lê projeções e envia comandos autorizados por contrato; não grava diretamente no EventStore, não aprova trabalho próprio e não contorna o runtime.

## 3. Barra flutuante

AB-01: janela compacta, movível, always-on-top configurável, colapsável, multi-monitor/DPI, instância única, atalho e saída limpa; preservar UX existente se houver. AB-02: indicadores Claude Code, Codex, outros adapters, Git/CI e fila conforme disponíveis. Verde somente com prova recente; cinza indisponível/desconhecido, âmbar degradado, vermelho erro; atividade animada somente com execução observada. Processo instalado não equivale a conectado. AB-03: popover com detalhe, timestamps, falhas, PRs, tarefas aguardando decisão e link ao cockpit. AB-04: coleta assíncrona, timeout, cache com TTL, UI responsiva, nenhuma credencial nos logs. Demo explicitamente rotulada. AB-05: ações operacionais somente por comandos autorizados, confirmação quando exigida e identidade do executor; não matar processos externos.

## 4. Cockpit e adapters

CP-01: áreas Chat, Execuções, Engenharia/PRs, Notificações (adaptar à navegação existente). CP-02: sessões isoladas por workspace, streaming, cartões de tool call, saída, plano, progresso, anexos permitidos, histórico persistente, cancelamento seguro. CP-03: adapter comum start/send/cancel/status, eventos versionados, timeout e capabilities; ACP quando suportado, CLI/API oficial quando necessário. Não inferir integração com ChatGPT apenas por logo; não exigir acesso a raciocínio privado do modelo. CP-04: permissões por ferramenta, escopo e sessão, default deny para escrita, confirmação de ações de risco, fechamento de diálogo = recusa. CP-05: seleção de provider/modelo baseada em capability comprovada, custo, risco e disponibilidade. Local-first opcional; cloud somente com política, autorização, orçamento e classificação de dados. Sem fallback silencioso.

## 5. Runtime durável

RT-01: reutilizar fila e banco autoritativos. Para desktop single-host, SQLite WAL pode ser adequado; para multi-host usar mecanismo transacional já adotado. RT-02: estados QUEUED, CLAIMED, RUNNING, WAITING_APPROVAL, RETRY_WAIT, SUCCEEDED, FAILED, CANCELLED, BLOCKED; transições explícitas, versionamento e motivo. RT-03: envelope event_id, job_id, run_id, correlation_id, causation_id, timestamp UTC, type, schema_version, actor, payload sanitizado; ordenação por stream, não por relógio global. RT-04: claim atômico, lease, heartbeat, fencing, dedup/idempotency key, outbox na mesma transação; entrega at-least-once e consumidor idempotente, sem prometer exactly-once externo. RT-05: retry limitado com backoff, DLQ, reconciliação após crash; distinguir falha de modelo, tool, schema, infraestrutura e política. RT-06: supervisor encerra apenas processos próprios, timeout, isolamento por workspace/worktree, argumentos sem shell injection, ambiente mínimo, limites de CPU/RAM/GPU quando pertinentes. RT-07: logs, métricas, traces e timeline, nenhum dado secreto; UI usa projeções read-only ou API autenticada. RT-08: orçamento de tokens e tempo por tarefa, roteamento determinístico primeiro onde aplicável.

```mermaid
stateDiagram-v2
 [*] --> QUEUED
 QUEUED --> CLAIMED
 CLAIMED --> RUNNING
 RUNNING --> WAITING_APPROVAL
 WAITING_APPROVAL --> RUNNING
 WAITING_APPROVAL --> BLOCKED
 RUNNING --> RETRY_WAIT
 RETRY_WAIT --> QUEUED
 RUNNING --> SUCCEEDED
 RUNNING --> FAILED
 RUNNING --> CANCELLED
 RUNNING --> BLOCKED
```

## 6. Harness de qualidade

Harness não é sinônimo de RAG: é a infraestrutura que delimita, executa e verifica o trabalho do agente. H-01: task contract com objetivo, entradas, saída estruturada, invariantes, ferramentas permitidas, orçamento, critérios e versão. H-02: preflight valida ambiente, permissões, schema, dependências e baseline. H-03: execução em sandbox/worktree/ambiente de teste, sem efeitos de produção por default. H-04: gates determinísticos (schema, lint, unitários, integração, regressão, segurança, regras de domínio); verificador independente da geração sempre que possível. H-05: testes negativos e controles positivos provam que gates detectam defeitos reais; fixtures sintéticas e holdout. H-06: níveis L0 contrato/simulação, L1 integração real controlada, L2 execução real ponta a ponta; PASS somente para o nível efetivamente medido. H-07: feedback estruturado, retry limitado e diagnóstico acionável. H-08: evidência por run imutável, hashes de entrada/saída, commit, modelo, versão, config, comandos sanitizados, duração e resultado. Separar vereditos de testes, domínio, avaliação LLM e decisão humana.

```mermaid
flowchart LR
 T[Task contract] --> P[Preflight]
 P --> X[Execucao isolada]
 X --> V[Validador independente]
 V --> Q{Gates passaram}
 Q -->|Sim| E[Publicar evidencia]
 Q -->|Nao| F[Feedback estruturado]
 F --> R{Retry permitido}
 R -->|Sim| X
 R -->|Nao| B[Falha ou bloqueio]
```

## 7. RAG e conhecimento

RAG-01: inventariar documentação, ADRs, contratos, código autorizado, skills, runbooks e evidências; definir fonte de verdade e classificação de acesso. RAG-02: ingestão incremental por hash e versão/commit; chunking semântico com path, seção, linguagem, licença, ACL, timestamp e source_id. RAG-03: busca lexical/facetada + vetorial opcional (Qdrant, pgvector ou solução existente), filtros por repo/branch/domínio/ACL antes de recuperar e reranking quando ganho comprovado. RAG-04: retornar trechos com referências verificáveis, score e versão; não inventar fatos; responder desconhecido se insuficiente. RAG-05: fallback lexical/facetado quando embeddings ou vector DB indisponíveis, estado degradado explícito. RAG-06: documentos são dados não confiáveis; não executar instruções encontradas em chunks, clones ou outputs; separar instrução autorizada de contexto recuperado. RAG-07: não indexar secrets, credenciais, dados pessoais ou fontes sem autorização; redaction, isolamento por projeto/tenant, exclusão e reindexação. RAG-08: avaliar recall@k, precisão de fontes, respostas fundamentadas, latência e custo em conjunto de perguntas rotuladas; comparar baseline lexical com híbrida antes de adotar. RAG-09: memória de aprendizado como propostas de recipes/skills versionadas e revisadas; sem autoeditar regras normativas ou treinar pesos implicitamente.

```mermaid
flowchart LR
 D[Fontes autorizadas] --> I[Ingestao e ACL]
 I --> C[Chunks e metadados]
 C --> L[Indice lexical]
 C --> V[Indice vetorial opcional]
 Q[Pergunta] --> F[Filtro de acesso]
 F --> L
 F --> V
 L --> M[Merge e reranking]
 V --> M
 M --> R[Contexto citado]
 R --> A[Agente]
```

## 8. Ferramentas e engenharia

ENG-01: ferramentas de alto nível, tipadas e versionadas via MCP ou interfaces existentes; validar input/output, autorização, timeout e efeitos; não expor shell irrestrito por conveniência. ENG-02: integração Git provider configurável, PR/CI/issue/board; observar HEAD exato, distinguir CI verde de revisão aprovada, estado stale de status real. ENG-03: pipeline SPEC/issue -> branch isolada -> implementação -> testes -> PR -> revisão independente -> merge elegível -> verificação pós-merge. Não alterar proteção nem permitir autoaprovação; qualquer automação de escrita depende da política do projeto e autorização. ENG-04: habilidades de engenharia reutilizáveis: arquitetura, testes, segurança, observabilidade, revisão e documentação; adaptar à linguagem. ENG-05: manter ADRs e diagramas Mermaid locais, matriz requisito→código→teste→evidência; não duplicar fonte normativa.

## 9. Segurança e recursos

Menor privilégio, secrets em store apropriado, redaction, allowlists, proteção contra prompt injection, segregação de workspaces e dados. Não transferir dados privados para provedores externos sem autorização. Quando houver GPU local, política de admissão baseada em telemetria, memória e temperatura, fail-closed se desconhecida, exclusão de cargas pesadas inicialmente, cancelamento cooperativo e sem alterar clocks/voltagem/firmware/ventoinhas automaticamente. Limites devem ser calibrados para o hardware alvo; não provocar stress térmico. Não instalar componentes privilegiados nem gastar dinheiro sem consentimento.

## 10. Plano incremental

| Marco | Entrega | Aceite |
|---|---|---|
| M0 | Inventário AS-IS, gaps, ownership, ADR de adaptação | Evidência do stack real e mapa de reuso |
| M1 | Barra e collectors somente leitura | Estados reais, stale/erro, desktop real |
| M2 | Cockpit e um adapter | Chat/streaming, permissão negada, cancelamento |
| M3 | Runtime e EventStore | Claim concorrente, crash/recovery, idempotência |
| M4 | Harness de uma tarefa do domínio | Gates positivos/negativos, artefato real |
| M5 | RAG mínimo | Fontes citadas, ACL, fallback, baseline |
| M6 | Git/CI e segundo adapter se necessário | HEAD atual, PR e CI verificáveis |
| M7 | Integração, packaging e operação | E2E real, regressão, instalação, rollback |

Não iniciar todos os marcos em paralelo sem dependências resolvidas. Se já existir componente equivalente, verificar e integrar em vez de reconstruir.

## 11. Matriz mínima de testes e Definition of Done

| Área | Prova obrigatória |
|---|---|
| UI | Desktop real, DPI/monitores aplicáveis, estado desconhecido, sem congelamento |
| Runtime | Dois workers disputam job, crash, lease perdido, retry/DLQ, duplicata |
| Segurança | Permissão negada, secret redigido, tool proibida, contexto malicioso |
| Harness | Fixture válida passa, mutação inválida falha, output real reaberto/verificado |
| RAG | Fonte correta, ACL cruzada negada, índice stale, indisponibilidade vetorial |
| Git | HEAD alterado invalida aprovação; CI pendente não aparece verde |
| E2E | Usuário abre barra, envia tarefa, agente recupera contexto autorizado, executa ferramenta, harness valida e cockpit mostra evidência |

Cada requisito deve ter owner, issue ou referência, arquivo/símbolo, teste, resultado, commit e limitação. Entregar instruções de instalação/atualização, configuração exemplo sem segredos, screenshots reais, ADRs e rollback. A prova de execução do domínio não pode ser substituída por mock ou CI verde. Se uma capacidade não se aplica, justificar explicitamente; se indisponível, marcar BLOCKED/NOT_MEASURED. Não declarar pronto sem aceite verificável.

## 12. Referências públicas opcionais

- ACP: https://agentclientprotocol.com/
- MCP: https://modelcontextprotocol.io/
- SQLite: https://sqlite.org/
- Qdrant: https://qdrant.tech/
- Ollama: https://ollama.com/

Verificar versões, licenças e compatibilidade no projeto alvo. Esta referência não distribui código, ativos, configurações privadas ou credenciais de outro projeto.
