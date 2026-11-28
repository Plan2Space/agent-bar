"""merge_ready.py — F4: "Claude, mergeia os prontos" (pedido do Felipe, 2026-11-28; nota de desenho aprovada pelo
coordenador, decisões do Felipe: HIGH entra no lote listado; um falhar não para os outros; quem executa é o merge_gate
do runtime). Sem Qt.

Um clique, só sobre a lista que o Felipe confirmou:
- **LOW/MEDIUM prontos**: o clique fica registrado no PR ("APROVADO <RISCO> <sha40>", hora do comentário) e o
  `merge_gate` do runtime executa (`execute=True`; ele confere o HEAD de novo e mergeia com `--match-head-commit`).
- **HIGH prontos**: só a aprovação ("APROVADO HIGH <sha40>"). O runtime NUNCA mergeia HIGH: "aprovado por você; o
  coordenador faz o merge no HEAD".
Pronto = RECOMENDO APROVAR do revisor no HEAD, CI verde, 0 commits atrás da base, risco conhecido. No clique, cada PR é
conferido DE NOVO (HEAD, CI, atrás); o que mudou fica fora, com o motivo, e nada é contornado (sem --admin, sem proteção
de branch mexida). Nada fora da lista confirmada é tocado.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

from agent_bar import approvals as ap

RISKS = ("LOW", "MEDIUM", "HIGH")
HIGH_NOTE = "aprovado por você; o coordenador faz o merge no HEAD"
Gate = Callable[[str, int], str]                                             # (repo, número) -> status do runtime


@dataclass
class Candidate:
    repo: str
    number: int
    head_sha: str
    risk: str
    ci: str
    reviewer_ok: bool
    behind: int | None
    title: str = ""
    reasons: list[str] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return not self.reasons

    @property
    def ref(self) -> str:
        return f"{self.repo}#{self.number}"

    def line(self) -> str:
        review = "RECOMENDO no HEAD" if self.reviewer_ok else "sem RECOMENDO no HEAD"
        behind = "?" if self.behind is None else str(self.behind)
        return (f"{self.ref} @ {self.head_sha[:7]} · {self.risk or '?'} · {review} · CI {self.ci} · {behind} atrás")


@dataclass
class Outcome:
    repo: str
    number: int
    merged: bool
    text: str


def behind_by(gh: ap.Gh, repo: str, number: int) -> int:
    """Quantos commits da base o PR não tem (compare base...head). Erro de leitura = exceção (não vira 0)."""
    pr = json.loads(ap._rest(gh, f"repos/{repo}/pulls/{number}"))
    base, head = pr["base"]["ref"], pr["head"]["ref"]
    cmp = json.loads(ap._rest(gh, f"repos/{repo}/compare/{base}...{head}"))
    return int(cmp["behind_by"])


def _reviewer_ok(row: ap.PrApproval) -> bool:
    """RECOMENDO APROVAR do revisor no HEAD: o board só guarda a opinião dele se ela é do HEAD atual."""
    return row.reviewer_verdict is not None and "RECOMENDO APROVAR" in (row.reviewer_note or "").upper()


def _reasons(risk: str, ci: str, reviewer_ok: bool, behind: int | None) -> list[str]:
    out = []
    if risk not in RISKS:
        out.append(f"risco desconhecido ({risk or 'sem leitura'})")
    if not reviewer_ok:
        out.append("sem RECOMENDO APROVAR do revisor neste HEAD")
    if ci != "success":
        out.append(f"CI não está verde ({ci})")
    if behind is None:
        out.append("não foi possível saber se está atrás da base")
    elif behind > 0:
        out.append(f"{behind} commit(s) atrás da base")
    return out


def assess(gh: ap.Gh, rows: Iterable[ap.PrApproval]) -> list[Candidate]:
    out = []
    for r in rows:
        if r.state == "erro" or not r.head_sha:
            c = Candidate(r.repo, r.number, r.head_sha, r.risk, r.ci_state, False, None, r.title,
                          [r.blocked_reason or "leitura do GitHub falhou"])
            out.append(c)
            continue
        try:
            behind = behind_by(gh, r.repo, r.number)
        except (RuntimeError, ValueError, KeyError, TypeError):
            behind = None
        ok = _reviewer_ok(r)
        out.append(Candidate(r.repo, r.number, r.head_sha, r.risk, r.ci_state, ok, behind, r.title,
                             _reasons(r.risk, r.ci_state, ok, behind)))
    return out


def confirmation_text(cands: Sequence[Candidate]) -> str:
    ready = [c for c in cands if c.ready]
    out = [c for c in cands if not c.ready]
    lines = ["Prontos (só estes; cada um é conferido de novo no clique):"]
    for c in ready:
        what = HIGH_NOTE if c.risk == "HIGH" else "aprovação registrada no PR e merge pelo merge_gate do runtime"
        lines.append(f"  {c.line()} → {what}")
    if not ready:
        lines.append("  nenhum")
    lines.append("")
    lines.append("Ficam de fora:")
    lines += [f"  {c.ref} @ {c.head_sha[:7] or '?'}: " + "; ".join(c.reasons) for c in out] or ["  nenhum"]
    lines.append("")
    lines.append("Nada é contornado: sem --admin, sem mexer em proteção de branch. HEAD diferente no clique = não mergeia.")
    return "\n".join(lines)


def execute(gh: ap.Gh, confirmed: Sequence[Candidate], gate: Gate) -> list[Outcome]:
    """Executa SÓ a lista confirmada. Cada PR é conferido de novo; um falhar não para os outros."""
    results = []
    for c in confirmed:
        if not c.ready:
            results.append(Outcome(c.repo, c.number, False, "fora: " + "; ".join(c.reasons)))
            continue
        try:
            head, ci = ap.read_head(gh, c.repo, c.number)
            behind = behind_by(gh, c.repo, c.number)
        except (RuntimeError, ValueError, KeyError, TypeError) as exc:
            results.append(Outcome(c.repo, c.number, False, f"não foi possível conferir de novo: {exc}"[:240]))
            continue
        if head != c.head_sha:
            results.append(Outcome(c.repo, c.number, False,
                                   f"não mergeado: o HEAD mudou de {c.head_sha[:7]} para {head[:7]} depois da tela"))
            continue
        again = _reasons(c.risk, ci, c.reviewer_ok, behind)
        if again:
            results.append(Outcome(c.repo, c.number, False, "não mergeado: " + "; ".join(again)))
            continue
        rc, out = gh(["pr", "comment", str(c.number), "--repo", c.repo, "--body", ap.approval_line(c.risk, head)])
        if rc != 0:
            results.append(Outcome(c.repo, c.number, False,
                                   f"aprovação não postada (gh rc={rc}): {(out.splitlines() or [''])[0][:160]}"))
            continue
        if c.risk == "HIGH":
            results.append(Outcome(c.repo, c.number, False, f"{HIGH_NOTE} ({head[:7]})"))
            continue
        try:
            status = str(gate(c.repo, c.number))
        except Exception as exc:                                             # noqa: BLE001 - um falhar não para os outros
            results.append(Outcome(c.repo, c.number, False, f"merge recusado: {exc}"[:240]))
            continue
        merged = status.upper().endswith("MERGED")
        results.append(Outcome(c.repo, c.number, merged,
                               f"mergeado pelo runtime no HEAD {head[:7]}" if merged else f"não mergeado: {status}"))
    return results


def runtime_gate(repo: str, number: int, env: dict | None = None) -> str:
    """O merge de verdade, pelo `merge_gate` do runtime (uma regra só): `run_gate(execute=True)`, que confere o HEAD de
    novo, decide pelo risco e mergeia com `--match-head-commit`; ele grava a decisão no EventStore. Sem
    EVENT_STORE_DB_PATH, recusa (o runtime não teria onde registrar) e nada é mergeado."""
    import os

    from agent_runtime.event_store import EventStore
    from agent_runtime.merge_gate import GhCli, run_gate
    e = os.environ if env is None else env
    path = (e.get("EVENT_STORE_DB_PATH") or "").strip()
    if not path:
        raise RuntimeError("EVENT_STORE_DB_PATH não configurado: o runtime não tem onde registrar; nada foi mergeado")
    res = run_gate(GhCli(), EventStore(path), repo, number, approvers=ap.approvers_from_env(e), execute=True)
    status = getattr(res.status, "value", str(res.status))
    detail = res.reason or "; ".join(res.reasons[:2])
    return status if str(status).upper().endswith("MERGED") else f"{status}: {detail}"[:240]


__all__ = ["Candidate", "HIGH_NOTE", "Outcome", "assess", "behind_by", "confirmation_text", "execute", "runtime_gate"]
