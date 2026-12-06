"""layout_prefs.py — modos e personalização da barra (MISSION-CONTROL-002 MC-R20). Sem Qt, sem I/O.

Compacto / Normal / Completo trazem padrões de visibilidade; Personalizado usa as chaves `show_*` do próprio settings.
Mexer em uma chave `show_*` à mão vira Personalizado (o modo nunca mente sobre o que está na tela).
"""
from __future__ import annotations

from dataclasses import dataclass

MODES = ("compact", "normal", "full", "custom")
MODE_LABEL = {"compact": "Compacto", "normal": "Normal", "full": "Completo", "custom": "Personalizado"}
SHOW_KEYS = ("agents", "sessions", "executors", "timers", "resources", "prs", "locks", "done")
SHOW_LABEL = {"agents": "Agentes", "sessions": "Sessões", "executors": "Executores", "timers": "Cronômetros",
              "resources": "Recursos", "prs": "PRs", "locks": "Locks", "done": "Concluídas"}
_DEFAULTS = {
    "compact": {"agents": True, "sessions": True, "executors": True, "timers": True, "resources": False, "prs": False,
                "locks": False, "done": False},
    "normal": {"agents": True, "sessions": True, "executors": True, "timers": True, "resources": True, "prs": True,
               "locks": True, "done": False},
    "full": {k: True for k in SHOW_KEYS},
}
ICON_MIN, ICON_MAX, ICON_DEFAULT = 14, 48, 30


@dataclass(frozen=True)
class Prefs:
    mode: str
    show: dict[str, bool]
    locked: bool
    icon_px: int
    opacity: float
    auto_collapse_s: int


def effective(settings) -> Prefs:
    """O que a tela deve mostrar agora. Modo desconhecido cai em Normal; ícone fora do intervalo é limitado."""
    mode = settings.bar_mode if settings.bar_mode in MODES else "normal"
    if mode == "custom":
        show = {k: bool(getattr(settings, f"show_{k}", True)) for k in SHOW_KEYS}
    else:
        show = dict(_DEFAULTS[mode])
    px = int(settings.icon_px) or ICON_DEFAULT
    return Prefs(mode, show, bool(settings.locked), min(ICON_MAX, max(ICON_MIN, px)), float(settings.opacity),
                 max(0, int(settings.auto_collapse_s)))


def set_mode(settings, mode: str, seed: bool = False) -> None:
    """`seed=True`: ao ir para Personalizado, parte do que o modo atual mostra (a tela não muda de repente)."""
    if mode not in MODES:
        return
    if mode == "custom" and seed and settings.bar_mode != "custom":
        cur = effective(settings).show
        for k in SHOW_KEYS:
            setattr(settings, f"show_{k}", cur[k])
    settings.bar_mode = mode


def toggle_show(settings, key: str, on: bool) -> None:
    """Parte dos padrões do modo atual e passa a Personalizado, para o menu refletir exatamente o que está na tela."""
    if key not in SHOW_KEYS:
        return
    cur = effective(settings).show
    for k in SHOW_KEYS:
        setattr(settings, f"show_{k}", cur[k])
    setattr(settings, f"show_{key}", bool(on))
    settings.bar_mode = "custom"
