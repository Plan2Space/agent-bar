"""agent_roles.py — papéis dos agentes DECLARADOS num arquivo versionado (não é telemetria).

`agent_roles.json` fica ao lado do settings.json (`settings_path().parent`). Papel é o que o Felipe declara que cada agente
faz; a barra nunca o infere nem o apresenta como leitura ao vivo. Arquivo ausente/ilegível = padrões do brief §7, marcados
"padrão"; o que vem do arquivo é marcado "declarado".
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from agent_bar.settings import settings_path

SCHEMA = "agent_roles/1.0"
FILE_NAME = "agent_roles.json"
MAX_ROLE = 80
DEFAULTS: dict[str, str] = {
    "Claude": "ranking e coordenação",
    "Ollama": "avaliação local / style reasoning",
    "GitHub": "sync de código e PRs",
    "SketchUp / V-Ray": "materialização e render",
}


@dataclass(frozen=True)
class Roles:
    roles: dict[str, str]
    source: str            # "declarado" (arquivo lido) | "padrão" (sem arquivo) | "ilegível" (arquivo com problema, padrões)
    path: Path
    problem: str = ""


def roles_path() -> Path:
    return settings_path().parent / FILE_NAME


def load_roles(path: Path | None = None) -> Roles:
    p = path or roles_path()
    if not p.is_file():
        return Roles(dict(DEFAULTS), "padrão", p)
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        return Roles(dict(DEFAULTS), "ilegível", p, f"{type(e).__name__}")
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or not isinstance(data.get("roles"), dict):
        return Roles(dict(DEFAULTS), "ilegível", p, f"schema diferente de {SCHEMA}")
    roles = {str(k)[:40]: str(v)[:MAX_ROLE] for k, v in data["roles"].items() if isinstance(v, str) and v.strip()}
    if not roles:
        return Roles(dict(DEFAULTS), "ilegível", p, "nenhum papel válido")
    return Roles(roles, "declarado", p)
