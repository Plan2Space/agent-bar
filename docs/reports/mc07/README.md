# MC-07 — capturas dos cenários de demonstração A–F

Capturas dos seis cenários da MC-07 (SPEC `agent-bar/P2S-AGENT-BAR-MISSION-CONTROL-002.md` §5, engineering-specs @ `109d0118baf359b952de34aadb9c9a475320f30a`).

São **fixtures sintéticas**, não execução real: todo painel tem "DEMONSTRAÇÃO" no título e toda barra tem "DEMO" à direita. Os números de CPU, RAM, disco, filas e GPU são valores fixos dos cenários, não medidas desta máquina.

**Isto não é a certificação visual.** A comparação com `REFERENCE-UI.png`, as capturas reais do Windows e o veredito do Felipe são a MC-09 ([#305](https://github.com/Plan2Space/agent-bar/issues/305)).

## Como foram geradas

- Código: as doze capturas são do commit `15a0fd6a28ddd20e10ed10a8ea423b235d2c88de` (`main` em 2026-12-13), geradas em 2026-12-13. Substituem as anteriores (barras do commit `4b5a9469`, painéis do `ad62fc68`), que já não mostravam o app: depois delas a barra e o painel mudaram (logo, estado de cada agente, recursos em grade, GPU °C, rodapé).
- Comando, na raiz do repositório:

  ```powershell
  $env:QT_QPA_FONTDIR = 'C:/Windows/Fonts'; python -m agent_bar.demo_scenarios --out docs/reports/mc07
  ```

- A variável `QT_QPA_FONTDIR` só é necessária em máquina onde o Qt offscreen não encontra fontes (sem ela o texto sai como quadrados). Com ela, a fonte das capturas é a Arial. O tema do app usa a Segoe UI, que é um pouco mais estreita.
- Ambiente: Windows 11, Python 3.12.10, PySide6 6.12.0, Qt offscreen, tela simulada de 2560×1440 para a barra, configurações em pasta temporária (MC-R22).
- O painel sai com 720 px de largura: ele se mede pela tela do Qt offscreen, que tem 800 px. Num monitor com 980 px ou mais de largura útil o painel tem 900 px.
- As doze saíram idênticas byte a byte em quatro execuções seguidas no mesmo commit e na mesma máquina. Entre máquinas os bytes não se repetem: o código de `ad62fc68` gerado nesta máquina difere dos arquivos que estavam aqui (0,3% a 0,6% dos pixels nas barras), então o hash prova o arquivo, não o desenho.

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

Histórico das capturas anteriores. Os dois foram vistos nas capturas do commit original e corrigidos na [#308](https://github.com/Plan2Space/agent-bar/issues/308). Os painéis desta pasta já são os corrigidos. O veredito visual continua sendo da MC-09.

- **A, B, E e F, card "Uso de recursos":** o valor do disco aparecia cortado à esquerda ("00,4 / 976,6 GB (41%)" em vez de "400,4 / 976,6 GB (41%)"). O valor ficava numa coluna fixa de 52% da largura do medidor: pedia 127 px e tinha 120. Em D a coluna era ainda menor (109 px), mas a linha do disco fica fora da área visível da captura. Em C o valor aparecia inteiro. Agora a coluna do valor cresce até o texto caber e a barra encolhe; se nem assim couber, o valor sai com reticências.
- **C, coluna direita inteira:** o detalhe do lock do SketchUp ficava na mesma linha do selo, sem quebra, e deixava a coluna mais larga que a área visível (772 px para 706 px). A borda direita cortava o detalhe do lock ("Build SKP (DEMONSTRAÇÃO) ·" e o resto sumia), o rodapé do card "Agentes & papéis" e a borda direita de todos os cards da coluna. Agora o detalhe fica na linha de baixo, com quebra, como no card "Filas".

Com os dados destes cenários, os dois cortes só apareciam com o painel mais estreito que os 900 px normais: medido no código anterior, com os seis cenários e o painel em 900 px, nenhum texto era cortado. O corte da coluna dependia também do tamanho do nome do dono do lock: com um nome de 56 caracteres no lugar do de 24 do cenário C, a coluna passava da área visível também no painel de 900 px (42 px com a Segoe UI, 90 px com a Arial).

## Hashes (SHA-256)

| Arquivo | SHA-256 |
|---|---|
| `A.png` | `cf396104c5067743c55233e07cd671b36f027a2f536eb12fa52ff97789b1e467` |
| `A_panel.png` | `0d95f05c1a674e327a322d16b44e21e429b1b4d2f78fbb9cc161916c753915b2` |
| `B.png` | `315c9c464baa3c2ca91702d978e8d7eace7b60d34cccd5e37bb32239926fc3ea` |
| `B_panel.png` | `e2317e3a13eeef212e931f379c6e5da0317bcd148a78e16590b7a81f083b28bf` |
| `C.png` | `0d1a1c4ec5f5e2e13ecafecd7a7e5a546792e3821b7fea6912c0cb171c2c424b` |
| `C_panel.png` | `206a4832de2852c84a6a8974a45fe47519f1ec34f898318d4150f49788f5fc50` |
| `D.png` | `bac6cdc86e85bf00a378ca1fd078def2f18160d629688b3d62e248367390439d` |
| `D_panel.png` | `6bd5e4e4380df7fb08a7ca4f63982733a692c016ba0fc9073b82e7f0d6063907` |
| `E.png` | `c32bdbdebc479ab23abf1430cfb66404bfdc6aa29b8d484480fa64bf2faec393` |
| `E_panel.png` | `4a36181491d3ceceef1810329236ab021b663bb5007ac33907e8bf3378ed9933` |
| `F.png` | `3d289364a6cc1ef22053d612da2b8b470d1083ec6f5578d9f228c6c3582f1f5d` |
| `F_panel.png` | `3b0aae6e5c2e6dadc2d5d8e006dc1f4fb7bf564ec91ed239e5d7af508873e3fd` |
