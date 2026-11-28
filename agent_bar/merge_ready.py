"""merge_ready.py — F4: "Claude, mergeia os prontos" (pedido do Felipe, 2026-11-28; nota de desenho aprovada pelo
coordenador, decisões do Felipe: HIGH entra no lote listado; um falhar não para os outros; quem executa é o merge_gate
do runtime). Sem Qt.

Um clique, só sobre a lista que o Felipe confirmou:
- **LOW/MEDIUM prontos**: se o gate pode rodar, o clique fica registrado no PR ("APROVADO <RISCO> <sha40>", hora do
  comentário) e o `merge_gate` do runtime executa (`execute=True`; ele confere o HEAD de novo e mergeia com
  `--match-head-commit`). Se o gate não pode rodar, nada é postado.
- **HIGH prontos**: só a aprovação ("APROVADO HIGH <sha40>"). O runtime NUNCA mergeia HIGH: "aprovado por você; o
  coordenador faz o merge no HEAD".
Pronto = o ÚLTIMO veredito do revisor para este HEAD é "RECOMENDO APROVAR @ <sha40>" (em qualquer linha da review ou
do comentário; um "NÃO APROVAR @ <sha40>" mais recente barra), CI verde, 0 commits atrás da base, risco conhecido. No
clique, tudo é relido do GitHub (reviews inclusive); o que mudou fica fora, com o motivo. Nada fora da lista confirmada
é tocado e nada é contornado.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from agent_bar import approvals as ap

RISKS = ("LOW", "MEDIUM", "HIGH")
HIGH_NOTE = "aprovado por você; o coordenador faz o merge no HEAD"
VERDICT = re.compile(r"^\s*(RECOMENDO APROVAR|N[ÃA]O APROVAR)\s*@\s*([0-9a-f]{40})\b", re.IGNORECASE)
Gate = Callable[[str, int], str]                                             # (repo, número) -> status do runtime
GateReady = Callable[[], str | None]                                         # None = pode rodar; senão o motivo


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
        return f"{self.ref} @ {self.head_sha[:7]} · {self.risk or '?'} · {review} · CI {self.ci} · {behind} atrás"


@dataclass
class Outcome:
    repo: str
    number: int
    merged: bool
    text: str


def reviewer() -> str:
    return os.environ.get("AGENT_BAR_REVIEWER") or ap.DEFAULT_REVIEWER


def verdict_of(body: str, head: str) -> str | None:
    """O veredito de UM texto para este HEAD: a ÚLTIMA linha "RECOMENDO APROVAR @ <sha40>" / "NÃO APROVAR @ <sha40>"
    com o sha40 == HEAD (as reviews reais começam pelo título e terminam com o veredito). None = não fala deste HEAD."""
    found = None
    for line in (body or "").splitlines():
        m = VERDICT.match(line)
        if m and m.group(2).lower() == head.lower():
            found = "RECOMENDO" if m.group(1).upper().startswith("RECOMENDO") else "NAO"
    return found


def reviewer_recommends(items: Iterable[Mapping], head: str, login: str) -> bool:
    """O veredito MAIS RECENTE do revisor (reviews e comentários) para este HEAD é RECOMENDO APROVAR."""
    dated = []
    for it in items:
        if str((it.get("user") or {}).get("login", "")).lower() != login.lower():
            continue
        v = verdict_of(str(it.get("body") or ""), head)
        if v:
            dated.append((str(it.get("submitted_at") or it.get("created_at") or ""), v))
    return bool(dated) and sorted(dated)[-1][1] == "RECOMENDO"


def read_reviewer_ok(gh: ap.Gh, repo: str, number: int, head: str) -> bool:
    """Relê do GitHub as reviews e os comentários do PR (nunca o que a tela guardou)."""
    reviews = ap._lines(ap._rest(gh, f"repos/{repo}/pulls/{number}/reviews",
                                 ".[] | {user: {login: .user.login}, body, submitted_at}"))
    comments = ap._lines(ap._rest(gh, f"repos/{repo}/issues/{number}/comments",
                                  ".[] | {user: {login: .user.login}, body, created_at}"))
    return reviewer_recommends([*reviews, *comments], head, reviewer())


def behind_by(gh: ap.Gh, repo: str, number: int) -> int:
    """Quantos commits da base o PR não tem (compare base...head). Erro de leitura = exceção (não vira 0)."""
    pr = json.loads(ap._rest(gh, f"repos/{repo}/pulls/{number}"))
    base, head = pr["base"]["ref"], pr["head"]["ref"]
    cmp = json.loads(ap._rest(gh, f"repos/{repo}/compare/{base}...{head}"))
    return int(cmp["behind_by"])


def _reasons(risk: str, ci: str, reviewer_ok: bool, behind: int | None) -> list[str]:
    out = []
    if risk not in RISKS:
        out.append(f"risco desconhecido ({risk or 'sem leitura'})")
    if not reviewer_ok:
        out.append("sem RECOMENDO APROVAR @ <HEAD> do revisor (ou há NÃO APROVAR mais recente)")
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
            out.append(Candidate(r.repo, r.number, r.head_sha, r.risk, r.ci_state, False, None, r.title,
                                 [r.blocked_reason or "leitura do GitHub falhou"]))
            continue
        try:
            behind = behind_by(gh, r.repo, r.number)
        except (RuntimeError, ValueError, KeyError, TypeError):
            behind = None
        try:
            ok = read_reviewer_ok(gh, r.repo, r.number, r.head_sha)
        except (RuntimeError, ValueError, KeyError, TypeError):
            ok = False
        out.append(Candidate(r.repo, r.number, r.head_sha, r.risk, r.ci_state, ok, behind, r.title,
                             _reasons(r.risk, r.ci_state, ok, behind)))
    return out


def confirmation_text(cands: Sequence[Candidate]) -> str:
    ready = [c for c in cands if c.ready]
    out = [c for c in cands if not c.ready]
    lines = ["Prontos (só estes; cada um é conferido de novo no clique, reviews inclusive):"]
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


def execute(gh: ap.Gh, confirmed: Sequence[Candidate], gate: Gate,
            gate_ready: GateReady = lambda: None) -> list[Outcome]:
    """Executa SÓ a lista confirmada. Cada PR é conferido de novo NO GITHUB (HEAD, CI, base, reviews); um falhar não
    para os outros. LOW/MEDIUM só recebem o APROVADO se o gate vai rodar (`gate_ready`)."""
    results = []
    for c in confirmed:
        if not c.ready:
            results.append(Outcome(c.repo, c.number, False, "fora: " + "; ".join(c.reasons)))
            continue
        try:
            head, ci = ap.read_head(gh, c.repo, c.number)
            behind = behind_by(gh, c.repo, c.number)
            ok = read_reviewer_ok(gh, c.repo, c.number, head)
        except (RuntimeError, ValueError, KeyError, TypeError) as exc:
            results.append(Outcome(c.repo, c.number, False, f"não foi possível conferir de novo: {exc}"[:240]))
            continue
        if head != c.head_sha:
            results.append(Outcome(c.repo, c.number, False,
                                   f"não mergeado: o HEAD mudou de {c.head_sha[:7]} para {head[:7]} depois da tela"))
            continue
        again = _reasons(c.risk, ci, ok, behind)
        if again:
            results.append(Outcome(c.repo, c.number, False, "não mergeado: " + "; ".join(again)))
            continue
        if c.risk != "HIGH":
            why_not = gate_ready()
            if why_not:                                                      # não deixa APROVADO solto
                results.append(Outcome(c.repo, c.number, False, f"não mergeado e nada postado: {why_not}"))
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


def runtime_gate_ready(env: dict | None = None) -> str | None:
    e = os.environ if env is None else env
    if not (e.get("EVENT_STORE_DB_PATH") or "").strip():
        return "EVENT_STORE_DB_PATH não configurado: o runtime não tem onde registrar o merge"
    return None


def runtime_gate(repo: str, number: int, env: dict | None = None) -> str:
    """O merge de verdade, pelo `merge_gate` do runtime (uma regra só): `run_gate(execute=True)`, que confere o HEAD de
    novo, decide pelo risco e mergeia com `--match-head-commit`; ele grava a decisão no EventStore. Sem
    EVENT_STORE_DB_PATH, recusa (o runtime não teria onde registrar) e nada é mergeado."""
    from agent_runtime.event_store import EventStore
    from agent_runtime.merge_gate import GhCli, run_gate
    e = os.environ if env is None else env
    why = runtime_gate_ready(e)
    if why:
        raise RuntimeError(why + "; nada foi mergeado")
    res = run_gate(GhCli(), EventStore(e["EVENT_STORE_DB_PATH"].strip()), repo, number,
                   approvers=ap.approvers_from_env(e), execute=True)
    status = getattr(res.status, "value", str(res.status))
    detail = res.reason or "; ".join(res.reasons[:2])
    return status if str(status).upper().endswith("MERGED") else f"{status}: {detail}"[:240]


__all__ = ["Candidate", "HIGH_NOTE", "Outcome", "assess", "behind_by", "confirmation_text", "execute",
           "read_reviewer_ok", "reviewer_recommends", "runtime_gate", "runtime_gate_ready", "verdict_of"]
