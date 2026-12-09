"""drawing.py — as cores da FOLHA TÉCNICA (a vista "Medidas": planta com cotas).

De propósito, a folha não segue o tema: é um desenho em papel branco, como uma prancha impressa, e precisa ler igual em
qualquer tema. Por isso as cores ficam aqui, num lugar só, com o contraste conferido contra o papel
(tests/cockpit/test_plan_render.py), e não soltas no código da tela.
"""
from __future__ import annotations

PAPER = "#ffffff"
INK = "#222222"          # paredes, cotas totais, título
DIM = "#c0392b"          # cotas de parede a parede
DOOR = "#2471a3"         # portas
WINDOW = "#117a65"       # janela (escurecido do #17a589 para passar 4,5:1 no papel)
FLOOR = "#f3efe6"        # piso
FURN_EDGE = "#6e5a40"    # borda e rótulo dos móveis
FURN_FILL = (185, 165, 138, 110)   # preenchimento dos móveis (RGBA, translúcido)

TEXT_ON_PAPER = {"INK": INK, "DIM": DIM, "DOOR": DOOR, "WINDOW": WINDOW, "FURN_EDGE": FURN_EDGE}

__all__ = ["DIM", "DOOR", "FLOOR", "FURN_EDGE", "FURN_FILL", "INK", "PAPER", "TEXT_ON_PAPER", "WINDOW"]

# Cores FIXAS de marca dos logos desenhados (Ollama/Codex): identidade de produto, nao tema.
LOGO_OLLAMA_FACE = "#f2f2f2"
LOGO_OLLAMA_EAR = "#d8d8dc"
LOGO_CODEX_PLATE = "#e8e8ee"
LOGO_CODEX_INK = "#1c1c22"
