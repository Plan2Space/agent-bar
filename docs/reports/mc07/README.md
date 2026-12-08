# MC-07 — capturas dos cenários de demonstração A–F

Capturas dos seis cenários da MC-07 (SPEC `agent-bar/P2S-AGENT-BAR-MISSION-CONTROL-002.md` §5, engineering-specs @ `109d0118baf359b952de34aadb9c9a475320f30a`).

São **fixtures sintéticas**, não execução real: todo painel tem "DEMONSTRAÇÃO" no título e toda barra tem "DEMO" à direita. Os números de CPU, RAM, disco, filas e GPU são valores fixos dos cenários, não medidas desta máquina.

**Isto não é a certificação visual.** A comparação com `REFERENCE-UI.png`, as capturas reais do Windows e o veredito do Felipe são a MC-09 ([#305](https://github.com/Plan2Space/agent-bar/issues/305)).

## Como foram geradas

- Código: as barras (`A.png` a `F.png`) são do commit `4b5a9469f79987138bcc8e54c5845cd6a0916565` (PR [#302](https://github.com/Plan2Space/agent-bar/pull/302)). Os painéis (`*_panel.png`) foram regenerados no commit `ad62fc68b50b4940764588c591a8b3823dd0f2c4`, que corrige os dois cortes da [#308](https://github.com/Plan2Space/agent-bar/issues/308).
- Comando, na raiz do repositório:

  ```powershell
  $env:QT_QPA_FONTDIR = 'C:/Windows/Fonts'; python -m agent_bar.demo_scenarios --out docs/reports/mc07
  ```

- A variável `QT_QPA_FONTDIR` só é necessária em máquina onde o Qt offscreen não encontra fontes (sem ela o texto sai como quadrados). Com ela, a fonte das capturas é a Arial. O tema do app usa a Segoe UI, que é um pouco mais estreita.
- Ambiente: Windows 11, Python 3.12, Qt offscreen, tela simulada de 2560×1440 para a barra, configurações em pasta temporária (MC-R22).
- O painel sai com 720 px de largura: ele se mede pela tela do Qt offscreen, que tem 800 px. Num monitor com 980 px ou mais de largura útil o painel tem 900 px.
- Os seis painéis saíram idênticos byte a byte em três execuções seguidas no commit dos painéis. As barras não foram regeneradas: são as do commit original. As de C e D têm o logo animado de agente trabalhando (um quadro a cada 90 ms) e, em duas dessas três execuções, com a máquina ocupada por outra suíte de testes, saíram num quadro diferente do registrado aqui.

## Cenários

| Cenário | Barra | Painel | O que mostra |
|---|---|---|---|
| A | [A.png](A.png) | [A_panel.png](A_panel.png) | ociosa: nenhum chip, agentes ociosos |
| B | [B.png](B.png) | [B_panel.png](B_panel.png) | Claude em 3 sessões, Codex revisando em segundo plano, testes com unidade declarada, GitHub |
| C | [C.png](C.png) | [C_panel.png](C_panel.png) | SketchUp ocupado (lock e executor), 2 sessões aguardando recurso com motivo e tempo, fila de GPU com espera |
| D | [D.png](D.png) | [D_panel.png](D_panel.png) | Layout Customization (workflow de fixture, MC-R15), Claude e Ollama, Quality Harness aguardando dependência |
| E | [E.png](E.png) | [E_panel.png](E_panel.png) | render V-Ray com progresso por câmera, lido de um `spans.jsonl` sintético pelo leitor real ("Render 5/8") |
| F | [F.png](F.png) | [F_panel.png](F_panel.png) | rate limit, recurso indisponível (FALHOU), telemetria vencida, recuperação, DLQ e árbitro de GPU indisponível |

## Defeitos visuais vistos nas capturas

Os dois foram vistos nas capturas do commit original e corrigidos na [#308](https://github.com/Plan2Space/agent-bar/issues/308). Os painéis desta pasta já são os corrigidos. O veredito visual continua sendo da MC-09.

- **A, B, E e F, card "Uso de recursos":** o valor do disco aparecia cortado à esquerda ("00,4 / 976,6 GB (41%)" em vez de "400,4 / 976,6 GB (41%)"). O valor ficava numa coluna fixa de 52% da largura do medidor: pedia 127 px e tinha 120. Em D a coluna era ainda menor (109 px), mas a linha do disco fica fora da área visível da captura. Em C o valor aparecia inteiro. Agora a coluna do valor cresce até o texto caber e a barra encolhe; se nem assim couber, o valor sai com reticências.
- **C, coluna direita inteira:** o detalhe do lock do SketchUp ficava na mesma linha do selo, sem quebra, e deixava a coluna mais larga que a área visível (772 px para 706 px). A borda direita cortava o detalhe do lock ("Build SKP (DEMONSTRAÇÃO) ·" e o resto sumia), o rodapé do card "Agentes & papéis" e a borda direita de todos os cards da coluna. Agora o detalhe fica na linha de baixo, com quebra, como no card "Filas".

Com os dados destes cenários, os dois cortes só apareciam com o painel mais estreito que os 900 px normais: medido no código anterior, com os seis cenários e o painel em 900 px, nenhum texto era cortado. O corte da coluna dependia também do tamanho do nome do dono do lock: com um nome de 56 caracteres no lugar do de 24 do cenário C, a coluna passava da área visível também no painel de 900 px (42 px com a Segoe UI, 90 px com a Arial).

## Hashes (SHA-256)

| Arquivo | SHA-256 |
|---|---|
| `A.png` | `5c9e023762349f1d675ee8a6d18191587edbb6838c2faf04f8ee18fb67dbf1ce` |
| `A_panel.png` | `ad6ee25c99411356c6490e5c0d5ca55ed3b47c56d7a317bb2d4fcb5f4d525fa2` |
| `B.png` | `c096ae98e3e4ef49d4001a8b6c9d4be049c025551ac638a36a563e0a69eeae17` |
| `B_panel.png` | `bee50637c9d29d66b6df5b675b452be982b153d3b999015ab62c8016c4708113` |
| `C.png` | `f991f02c5560b25a6ef10ba1003822268992a71a4ca06108ee3b4e1e82eed895` |
| `C_panel.png` | `464c69c477d46265f090515d689a4d6727efd5978be558df37ee5ace32425843` |
| `D.png` | `ce527b299386ce45f55d348c2e3f08e6ec4de2a930ad425c12df1b4d583d9ddf` |
| `D_panel.png` | `06ae2ba39e4884b9d57881df5e709ed06ccd2415da1e7c5814a5ac6faccc899b` |
| `E.png` | `c5e8826be26fdb1f787bd4b959fbc5dbfd5414a641318e4763fbe55a13ef8268` |
| `E_panel.png` | `bbfa2d9a2b1d970ed636788b8a5bab76cbae55433be8649931d7f6e7a6a9de55` |
| `F.png` | `9ad6c336959f4f5caf52169825935c485e868a5dbe0820d8369b0fc73f25d740` |
| `F_panel.png` | `5ba0408cac21ed15a452f753ae57125938df10c0ada729fe5bfb46633a5a5ea8` |
