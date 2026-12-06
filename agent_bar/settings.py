"""settings.py — preferencias da barra (posicao, transparencia, intervalos). JSON em %APPDATA%\\agent_bar (fora do repo). Sem Qt."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class Settings:
    x: int | None = None
    y: int | None = None
    opacity: float = 0.88
    local_interval_s: int = 3          # coleta local (processos/logs)
    github_interval_s: int = 60        # TTL do cache do GitHub (PR/checks)
    backlog_interval_s: int = 300      # TTL do cache do Project #1 (mais caro)
    notifications: bool = False
    notify_human: bool = True          # aviso do Windows quando um PR passa a precisar do Felipe (uma vez por PR@HEAD)
    minimized: bool = False
    bar_enabled: bool = False          # D-UX-1: barra flutuante opcional e desligada; o atalho abre o Cockpit (janela principal)
    first_run_done: bool = False       # FR-01: a lista "Vamos preparar o P2S Studio" já foi concluída uma vez
    theme: str = "p2s-escuro"          # DS-01: chave do tema salvo (catálogo em cockpit/ui/theme)
    bar_mode: str = "normal"           # MC-R20: compact | normal | full | custom
    show_agents: bool = True           # chaves usadas só no modo custom
    show_sessions: bool = True
    show_executors: bool = True
    show_timers: bool = True
    show_resources: bool = True
    show_prs: bool = True
    show_locks: bool = True
    show_done: bool = False
    locked: bool = False               # trava posição e tamanho (não arrasta)
    icon_px: int = 0                   # 0 = padrão; senão 14..48
    auto_collapse_s: int = 0           # 0 = nunca; senão fecha o painel após N s sem uso
    bar_w: int = 0                     # MC-R19: largura escolhida pelas bordas (0 = segue o conteudo)
    screen_layouts: dict = field(default_factory=dict)   # MC-R19: chave do monitor -> {"x","y","w"}
    theme_favorites: list[str] = field(default_factory=list)   # TE-01: favoritos do modal de Temas


def settings_path() -> Path:
    base = os.environ.get("AGENT_BAR_SETTINGS") or os.path.join(os.environ.get("APPDATA") or str(Path.home()), "agent_bar", "settings.json")
    return Path(base)


def _int(v, default: int, fix) -> int:
    """Valor escrito à mão e ilegível volta ao padrão SÓ nesse campo; o resto do settings.json é preservado."""
    try:
        return fix(int(v))
    except (TypeError, ValueError):
        return default


def _layouts(v) -> dict:
    """So entradas bem formadas {x, y, w} inteiras; o resto some (arquivo editado a mao nao quebra a barra)."""
    out: dict = {}
    for k, e in (v.items() if isinstance(v, dict) else []):
        try:
            out[str(k)[:120]] = {"x": int(e["x"]), "y": int(e["y"]), "w": max(0, int(e.get("w", 0)))}
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return dict(list(out.items())[:16])


def clamp(s: Settings) -> Settings:
    s.opacity = min(1.0, max(0.3, float(s.opacity)))
    s.bar_mode = s.bar_mode if s.bar_mode in ("compact", "normal", "full", "custom") else "normal"
    s.icon_px = _int(s.icon_px, 0, lambda v: 0 if not v else min(48, max(14, v)))
    s.bar_w = _int(s.bar_w, 0, lambda v: 0 if v <= 0 else max(320, min(8000, v)))
    s.screen_layouts = _layouts(s.screen_layouts)
    s.auto_collapse_s = _int(s.auto_collapse_s, 0, lambda v: min(3600, max(0, v)))
    s.local_interval_s = min(30, max(2, int(s.local_interval_s)))
    s.github_interval_s = min(600, max(15, int(s.github_interval_s)))
    s.backlog_interval_s = min(3600, max(60, int(s.backlog_interval_s)))
    return s


def load(path: Path | None = None) -> Settings:
    p = path or settings_path()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        known = {k: v for k, v in raw.items() if k in Settings.__dataclass_fields__} if isinstance(raw, dict) else {}
        return clamp(Settings(**known))
    except (OSError, ValueError, TypeError):
        return Settings()


def save(s: Settings, path: Path | None = None) -> None:
    p = path or settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(clamp(s)), indent=1), encoding="utf-8")
    os.replace(tmp, p)
