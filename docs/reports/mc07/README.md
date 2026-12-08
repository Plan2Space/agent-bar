# MC-07 — capturas dos cenários de demonstração A–F

Capturas dos seis cenários da MC-07 (SPEC `agent-bar/P2S-AGENT-BAR-MISSION-CONTROL-002.md` §5, engineering-specs @ `109d0118baf359b952de34aadb9c9a475320f30a`).

São **fixtures sintéticas**, não execução real: todo painel tem "DEMONSTRAÇÃO" no título e toda barra tem "DEMO" à direita. Os números de CPU, RAM, disco, filas e GPU são valores fixos dos cenários, não medidas desta máquina.

**Isto não é a certificação visual.** A comparação com `REFERENCE-UI.png`, as capturas reais do Windows e o veredito do Felipe são a MC-09 ([#305](https://github.com/Plan2Space/agent-bar/issues/305)).

## Como foram geradas

- Código: commit `4b5a9469f79987138bcc8e54c5845cd6a0916565` (PR [#302](https://github.com/Plan2Space/agent-bar/pull/302)).
- Comando, na raiz do repositório:

  ```powershell
  $env:QT_QPA_FONTDIR = 'C:/Windows/Fonts'; python -m agent_bar.demo_scenarios --out docs/reports/mc07
  ```

- A variável `QT_QPA_FONTDIR` só é necessária em máquina onde o Qt offscreen não encontra fontes (sem ela o texto sai como quadrados).
- Ambiente: Windows 11, Python 3.12, Qt offscreen, tela simulada de 2560×1440, configurações em pasta temporária (MC-R22).
- A saída é determinística: duas execuções no mesmo commit, com horas de intervalo, deram arquivos idênticos byte a byte.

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

Ficam registrados aqui como entrada para a MC-09; não foram corrigidos na MC-07.

- **E e F, card "Uso de recursos":** o valor do disco aparece cortado à esquerda ("00.4 / 976.6 GB" em vez de "400.4 / 976.6 GB") quando a coluna direita do painel fica estreita.
- **C, card "Recursos e locks":** o detalhe do lock do SketchUp é cortado na borda direita do card.

## Hashes (SHA-256)

| Arquivo | SHA-256 |
|---|---|
| `A.png` | `5c9e023762349f1d675ee8a6d18191587edbb6838c2faf04f8ee18fb67dbf1ce` |
| `A_panel.png` | `776c8edea9668842ddcb5f611658e42c31c25186aea9419ce928a4332cfe7d8b` |
| `B.png` | `c096ae98e3e4ef49d4001a8b6c9d4be049c025551ac638a36a563e0a69eeae17` |
| `B_panel.png` | `6788ab89675920ba7b350273ad65f0d47acaeed907064f7038e72fcd713a69e3` |
| `C.png` | `f991f02c5560b25a6ef10ba1003822268992a71a4ca06108ee3b4e1e82eed895` |
| `C_panel.png` | `556b72df0c8be2d721464221939af38d7aaa9e36ee818c19c56ec738ca768a44` |
| `D.png` | `ce527b299386ce45f55d348c2e3f08e6ec4de2a930ad425c12df1b4d583d9ddf` |
| `D_panel.png` | `d994eac7101066ff590c56855996d9674983342554e273dbe3acb4bd7ad17af9` |
| `E.png` | `c5e8826be26fdb1f787bd4b959fbc5dbfd5414a641318e4763fbe55a13ef8268` |
| `E_panel.png` | `d468577db0eacfe2617280b1b88d5f54462eed194fa6b0a1b5ed21380e0ae4c2` |
| `F.png` | `9ad6c336959f4f5caf52169825935c485e868a5dbe0820d8369b0fc73f25d740` |
| `F_panel.png` | `214c8d0ac495258c61878b7b986d8d61c5ee348a531b0cbbd9f540ecc5d2eb80` |
