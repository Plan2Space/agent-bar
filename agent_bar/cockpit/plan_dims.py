"""plan_dims.py — a planta com cotas internas (pedido do Felipe, 2026-11-28): "uma linha de parede a parede com a medida
em metros e centímetros, para o usuário saber se um móvel cabe". Geometria pura, sem Qt; somente leitura.

Fonte: o `geometry_report.json` do run (o SketchUp reaberto mediu: `floors[0].polygon`, `area`, `openings`) e, se
houver, o `layout.json` (os móveis como o motor os colocou: `items[*].rect`). Nada é estimado: sem geometry_report, não
há planta com cotas (e a tela diz por quê).

- Uma cota por aresta de pelo menos 0,25 m, do lado de dentro do cômodo ("2.45 m (245 cm)").
- Largura e profundidade totais internas.
- Portas e janelas com a largura; móveis com o tamanho e a área.
- `spread` afasta os rótulos até nenhum se sobrepor (cada um anda para o lado de dentro da sua cota).
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

MIN_EDGE_M = 0.25
INSET_M = 0.22                                                               # a linha de cota fica a 22 cm da parede
FURNITURE = {"bed": "Cama", "wardrobe": "Guarda-roupa", "nightstand": "Criado-mudo", "bench": "Banco",
             "desk": "Escrivaninha", "sofa": "Sofá", "table": "Mesa"}
OPENING = {"door": "Porta", "window": "Janela"}


def br(v: float, digits: int = 2) -> str:
    """Número com vírgula decimal (pt-BR): 2.45 -> "2,45"."""
    return f"{v:.{digits}f}".replace(".", ",")


def label(meters: float) -> str:
    return f"{br(meters)} m ({meters * 100:.0f} cm)"


@dataclass(frozen=True)
class Dim:
    a: tuple[float, float]                                                   # a linha de cota (já recuada para dentro)
    b: tuple[float, float]
    length: float
    text: str
    normal: tuple[float, float]                                              # para onde o rótulo se afasta da parede


@dataclass(frozen=True)
class Opening:
    id: str
    kind: str
    a: tuple[float, float]
    b: tuple[float, float]
    width: float
    name: str = ""                                                           # "Porta 1", "Janela"… (nunca o id cru)

    @property
    def text(self) -> str:
        return f"{self.name or OPENING.get(self.kind, self.kind)} · {label(self.width)}"


@dataclass(frozen=True)
class Furniture:
    name: str
    x0: float
    y0: float
    w: float
    h: float

    @property
    def text(self) -> str:
        return f"{self.name} {br(self.w)} × {br(self.h)} m · {br(self.w * self.h)} m²"


@dataclass
class Plan:
    polygon: list[tuple[float, float]]
    area: float
    openings: list[Opening] = field(default_factory=list)
    furniture: list[Furniture] = field(default_factory=list)
    source: Path | None = None


def _centroid(poly: list[tuple[float, float]]) -> tuple[float, float]:
    return sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly)


def inside(poly: list[tuple[float, float]], pt: tuple[float, float]) -> bool:
    """Ponto dentro do polígono (paridade de cruzamentos)."""
    x, y = pt
    hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def edge_dims(poly: list[tuple[float, float]], min_len: float = MIN_EDGE_M, inset: float = INSET_M) -> list[Dim]:
    """Uma cota por aresta >= min_len, recuada `inset` para DENTRO (o lado em que o ponto médio recuado cai dentro do
    cômodo; num L o centróide pode estar fora, então não serve de referência)."""
    out = []
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        dx, dy = x2 - x1, y2 - y1
        length = (dx * dx + dy * dy) ** 0.5
        if length < min_len:
            continue
        nx, ny = -dy / length, dx / length
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        if not inside(poly, (mx + nx * inset, my + ny * inset)):
            nx, ny = -nx, -ny
        off = (nx * inset, ny * inset)
        out.append(Dim((x1 + off[0], y1 + off[1]), (x2 + off[0], y2 + off[1]), length, label(length), (nx, ny)))
    return out


def overall(poly: list[tuple[float, float]], gap: float = 0.55) -> tuple[Dim, Dim]:
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    top, right = max(ys) + gap, max(xs) + gap
    return (Dim((min(xs), top), (max(xs), top), w, f"Largura total interna {label(w)}", (0.0, 1.0)),
            Dim((right, min(ys)), (right, max(ys)), h, f"Profundidade total interna {label(h)}", (1.0, 0.0)))


@dataclass(frozen=True)
class Box:
    """Um rótulo na tela: canto, tamanho e a direção para onde ele pode andar sem sair da sua cota."""
    x: float
    y: float
    w: float
    h: float
    away: tuple[float, float]

    def intersects(self, o: Box) -> bool:
        return self.x < o.x + o.w and o.x < self.x + self.w and self.y < o.y + o.h and o.y < self.y + self.h


def spread(boxes: Iterable[Box], step: float = 4.0, tries: int = 60) -> list[Box]:
    """Coloca os rótulos em ordem; quem colide com um já colocado anda `step` na sua direção até não colidir."""
    placed: list[Box] = []
    for b in boxes:
        cur, n = b, 0
        while any(cur.intersects(p) for p in placed) and n < tries:
            n += 1
            cur = replace(b, x=b.x + b.away[0] * step * n, y=b.y + b.away[1] * step * n)
        placed.append(cur)
    return placed


def _read(p: Path) -> dict | None:
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def load_plan(dirs: Iterable[Path]) -> tuple[Plan | None, str]:
    dirs = list(dirs)
    geo_path = next((d / "geometry_report.json" for d in dirs if (d / "geometry_report.json").is_file()), None)
    geo = _read(geo_path) if geo_path is not None else None
    floors = (geo or {}).get("floors") or []
    if not floors or not floors[0].get("polygon"):
        return None, "o run não tem geometry_report.json com o piso medido: não há planta com cotas"
    poly = [(float(x), float(y)) for x, y in floors[0]["polygon"]]
    plan = Plan(poly, float(floors[0].get("area") or 0.0), source=geo_path)
    for o in geo.get("openings") or []:
        try:
            s0, s1 = (float(v) for v in o["span"])
            c = sum(float(v) for v in o["cross"]) / 2
        except (KeyError, TypeError, ValueError):
            continue
        a, b = ((s0, c), (s1, c)) if o.get("axis") == "x" else ((c, s0), (c, s1))
        plan.openings.append(Opening(str(o.get("id", "?")), str(o.get("kind", "")), a, b, float(o.get("width") or 0)))
    layout_path = next((d / "layout.json" for d in dirs if (d / "layout.json").is_file()), None)
    items = ((_read(layout_path) or {}).get("items") or {}) if layout_path is not None else {}
    for it in items.values():
        cls = str((it or {}).get("class", ""))
        name = FURNITURE.get(cls)
        rect = (it or {}).get("rect")
        if name is None or not rect or len(rect) != 4:
            continue
        x0, x1, y0, y1 = (float(v) for v in rect)
        plan.furniture.append(Furniture(name, x0, y0, x1 - x0, y1 - y0))
    number_openings(plan.openings)
    return plan, ""


def number_openings(openings: list[Opening], names: dict[str, str] | None = None,
                    widths: dict[str, tuple[str, float]] | None = None) -> None:
    """Dá nome às aberturas sem mostrar o id (o run não guarda "porta de entrada"/"porta do banho"). Com `names`
    (id do plano -> nome) e `widths` (id do plano -> (tipo, largura esperada)), cada abertura medida recebe o nome da
    abertura do plano de mesmo tipo e largura (±1 mm, a tolerância do validation_report); sem isso, numera na ordem."""
    used: set[str] = set()
    for i, o in enumerate(openings):
        hit = next((pid for pid, (kind, w) in (widths or {}).items()
                    if pid not in used and kind == o.kind and abs(w - o.width) <= 0.001), None)
        if hit is not None and names and hit in names:
            used.add(hit)
            openings[i] = replace(o, name=names[hit])
    rest = [i for i, o in enumerate(openings) if not o.name]
    for kind in {openings[i].kind for i in rest}:
        same = [i for i in rest if openings[i].kind == kind]
        word = OPENING.get(kind, kind)
        for n, i in enumerate(same, 1):
            openings[i] = replace(openings[i], name=word if len(same) == 1 else f"{word} {n}")


__all__ = ["Box", "Dim", "Furniture", "Opening", "Plan", "edge_dims", "inside", "label", "load_plan",
           "number_openings", "overall", "spread"]
