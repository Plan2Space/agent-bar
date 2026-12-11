"""retired.py — provedores APOSENTADOS do P2S (ADR 0015).

Um provedor aposentado continua um nome conhecido: o que ele gravou antes (EventStore, governanca, heartbeats) segue
legivel. Mas ele sai da descoberta, do seletor do Chat, dos indicadores da barra, e lancar o executavel dele RECUSA
com o motivo (nunca some em silencio nem vira outro agente).

Generico: aposentar outro provedor e uma entrada em `RETIRED`; nenhum modulo tem `if codex`.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePath


@dataclass(frozen=True)
class Retirement:
    family: str                                                              # nome do agente nos fatos gravados ("codex")
    display_name: str
    since: str                                                               # data da decisao (ISO)
    reason: str
    provider_ids: frozenset[str]                                             # ids de `discovery.Candidate` que existiam
    executables: frozenset[str]                                              # nomes de executavel, sem extensao, minusculos


RETIRED: tuple[Retirement, ...] = (
    Retirement("codex", "Codex", "2026-12-11",
               "Codex aposentado do Plan2Space em 2026-12-11 (decisao do proprietario, Fase 1; ADR 0015). "
               "O historico continua legivel; novas sessoes nao sao iniciadas.",
               frozenset({"codex-cli", "codex-acp"}), frozenset({"codex", "codex-acp"})),
)


def retired_provider(provider_id: str) -> Retirement | None:
    return next((r for r in RETIRED if provider_id in r.provider_ids or provider_id == r.family), None)


def retired_executable(exe: str) -> Retirement | None:
    """`exe` como vem no argv: nome, shim (`codex.cmd`) ou caminho completo. Compara o nome sem extensao."""
    stem = PurePath(exe.replace("\\", "/")).name.lower()
    for ext in (".exe", ".cmd", ".bat", ".ps1"):
        if stem.endswith(ext):
            stem = stem[: -len(ext)]
            break
    return next((r for r in RETIRED if stem in r.executables), None)
