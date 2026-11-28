"""F4 — "Claude, mergeia os prontos" (pedido do Felipe, 2026-11-28; decisões: nota F4 aprovada pelo coordenador).

Um clique: LOW/MEDIUM prontos -> merge_gate do runtime (execute=True, --match-head-commit); HIGH prontos -> posta
"APROVADO HIGH <sha40>" e o merge fica com o coordenador (o runtime nunca mergeia HIGH). Só o que está na lista
confirmada; HEAD mudado, sem RECOMENDO no HEAD, atrás da base ou CI não verde -> fica fora, com o motivo. Um falhar não
para os outros. GitHub falso; nada sai para a rede."""
from __future__ import annotations

import json

from agent_bar import approvals as ap
from agent_bar import merge_ready as MR

SHA = "a" * 40
NEW = "b" * 40


def row(n, risk="LOW", ci="success", note="RECOMENDO APROVAR: ok", verdict="COMMENTED", head=SHA, state="aguardando"):
    r = ap.PrApproval("o/r", n, head_sha=head, risk=risk, ci_state=ci, state=state)
    r.reviewer_verdict, r.reviewer_note = verdict, note
    return r


class FakeGh:
    """read_head (GraphQL), compare (behind_by) e pr comment. Registra tudo; nunca chama o gh de verdade."""

    def __init__(self, heads=None, behind=None, ci=None):
        self.heads, self.behind, self.ci = heads or {}, behind or {}, ci or {}
        self.comments: list[tuple[int, str]] = []

    def __call__(self, args):
        if args[:2] == ["api", "graphql"]:
            n = int(next(a.split("=", 1)[1] for a in args if a.startswith("number=")))
            node = {"headRefOid": self.heads.get(n, SHA),
                    "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": self.ci.get(n, "SUCCESS")}}}]}}
            return 0, json.dumps({"data": {"repository": {"pullRequest": node}}})
        if args[:1] == ["api"] and "/compare/" in args[1]:
            n = int(args[1].rsplit("pr-", 1)[-1]) if "pr-" in args[1] else 0
            return 0, json.dumps({"behind_by": self.behind.get(n, 0)})
        if args[:1] == ["api"] and "/pulls/" in args[1]:
            n = int(args[1].rsplit("/", 1)[-1])
            return 0, json.dumps({"base": {"ref": "main"}, "head": {"sha": self.heads.get(n, SHA), "ref": f"pr-{n}"}})
        if args[:2] == ["pr", "comment"]:
            self.comments.append((int(args[2]), args[args.index("--body") + 1]))
            return 0, f"https://github.com/o/r/pull/{args[2]}#issuecomment-1"
        raise AssertionError(f"chamada inesperada ao gh: {args}")


def test_the_list_shows_who_is_ready_and_why_the_others_are_not():
    gh = FakeGh(behind={4: 2})
    rows = [row(1), row(2, note="Precisa de ajuste"), row(3, ci="failure"), row(4), row(5, risk="HIGH")]
    cands = MR.assess(gh, rows)
    ready = {c.number: c.ready for c in cands}
    assert ready == {1: True, 2: False, 3: False, 4: False, 5: True}
    why = {c.number: c.reasons for c in cands}
    assert any("RECOMENDO APROVAR" in r for r in why[2])                        # sem RECOMENDO no HEAD: fora
    assert any("CI" in r for r in why[3])                                       # CI não verde: fora
    assert any("2 commit(s) atrás" in r for r in why[4])                        # atrás da base: fora
    text = MR.confirmation_text(cands)
    assert "o/r#1 @ aaaaaaa · LOW" in text and "o/r#5 @ aaaaaaa · HIGH" in text
    assert "aprovado por você; o coordenador faz o merge no HEAD" in text       # HIGH dito com todas as letras
    assert "Ficam de fora" in text and "o/r#2" in text


def test_low_and_medium_go_to_the_gate_and_high_only_gets_the_approval():
    gh, gated = FakeGh(), []
    cands = MR.assess(gh, [row(1), row(2, risk="MEDIUM"), row(3, risk="HIGH")])
    out = MR.execute(gh, cands, gate=lambda repo, n: gated.append(n) or "MERGED")
    assert gated == [1, 2]                                                      # HIGH nunca vai ao gate
    assert gh.comments == [(1, ap.approval_line("LOW", SHA)), (2, ap.approval_line("MEDIUM", SHA)),
                           (3, ap.approval_line("HIGH", SHA))]                  # o clique fica registrado por PR
    res = {o.number: o for o in out}
    assert res[1].merged and res[2].merged and not res[3].merged
    assert "o coordenador faz o merge no HEAD" in res[3].text


def test_a_head_that_moved_between_the_screen_and_the_click_is_not_merged():
    gh, gated = FakeGh(), []
    cands = MR.assess(gh, [row(1), row(2)])
    gh.heads[1] = NEW                                                           # commit novo depois da tela
    out = {o.number: o for o in MR.execute(gh, cands, gate=lambda repo, n: gated.append(n) or "MERGED")}
    assert gated == [2] and not out[1].merged and "HEAD mudou" in out[1].text
    assert all(n != 1 for n, _b in gh.comments)                                 # nem a aprovação é postada


def test_ci_or_base_that_changed_after_the_screen_also_keeps_it_out():
    gh, gated = FakeGh(), []
    cands = MR.assess(gh, [row(1), row(2)])
    gh.ci[1] = "PENDING"
    gh.behind[2] = 1
    out = {o.number: o for o in MR.execute(gh, cands, gate=lambda repo, n: gated.append(n) or "MERGED")}
    assert gated == [] and "CI" in out[1].text and "atrás" in out[2].text


def test_only_the_confirmed_list_is_touched_and_one_failure_does_not_stop_the_rest():
    gh, gated = FakeGh(), []
    cands = MR.assess(gh, [row(1), row(2), row(3)])
    confirmed = [c for c in cands if c.number != 2]                             # o Felipe tirou o #2 da lista

    def gate(repo, n):
        gated.append(n)
        if n == 1:
            raise RuntimeError("merge recusado pelo GitHub")
        return "MERGED"
    out = {o.number: o for o in MR.execute(gh, confirmed, gate=gate)}
    assert gated == [1, 3] and 2 not in out                                     # nada fora da lista
    assert not out[1].merged and "recusado" in out[1].text and out[3].merged    # o #3 seguiu


def test_a_not_ready_candidate_in_the_list_is_never_executed():
    gh, gated = FakeGh(), []
    cands = MR.assess(gh, [row(1, note="sem recomendação")])
    out = MR.execute(gh, cands, gate=lambda repo, n: gated.append(n) or "MERGED")
    assert gated == [] and gh.comments == [] and not out[0].merged


def test_without_the_runtime_event_store_the_real_gate_refuses_and_nothing_is_merged():
    import pytest
    with pytest.raises(RuntimeError, match="EVENT_STORE_DB_PATH"):
        MR.runtime_gate("o/r", 1, env={})


def test_the_real_gate_is_the_runtimes_run_gate_with_execute_true(monkeypatch, tmp_path):
    """Uma regra só: o merge passa pelo run_gate do runtime, com execute=True e os aprovadores por nível."""
    from agent_runtime import merge_gate as RG
    calls = {}

    class Res:
        status, reason, reasons = "MERGED", None, []

    def fake_run_gate(gh, store, repo, number, *, approvers, execute):
        calls.update(repo=repo, number=number, execute=execute, approvers=approvers)
        return Res()
    monkeypatch.setattr(RG, "run_gate", fake_run_gate)
    monkeypatch.setattr(RG, "GhCli", lambda: object())
    assert MR.runtime_gate("o/r", 7, env={"EVENT_STORE_DB_PATH": str(tmp_path / "es.sqlite")}) == "MERGED"
    assert calls["execute"] is True and calls["number"] == 7 and set(calls["approvers"]) >= {"MEDIUM", "HIGH"}


def test_nothing_else_in_the_app_can_merge_outside_this_flow():
    """Pedido do coordenador (incidente R-24): só o F4 (merge_ready) pode chamar o merge do runtime; nenhum outro
    módulo da barra roda `gh pr merge`, chama a API de merge ou o run_gate com execute=True; o cliente do GitHub do
    Cockpit continua recusando o verbo merge. (O Chat é coberto pelo merge_guard: merge pede o clique.)"""
    import re
    from pathlib import Path

    import pytest

    from agent_bar.cockpit import github as G
    root = Path(MR.__file__).resolve().parent
    pat = re.compile(r"run_gate\(|execute\s*=\s*True|[\"']merge[\"']\s*\]|pr\s*[\"'],\s*[\"']merge|/pulls/\{?[\w.]*\}?/merge")
    offenders = []
    for p in root.rglob("*.py"):
        if p.name in ("merge_ready.py", "merge_guard.py", "devmode.py", "permission_inbox.py"):
            continue                                                            # o F4 e os que DETECTAM merge
        text = p.read_text(encoding="utf-8")
        if pat.search(text):
            offenders.append(str(p.relative_to(root)))
    assert offenders == [], offenders
    with pytest.raises(G.GhError):
        G.read_only_argv(["pr", "merge"], "o/r")
