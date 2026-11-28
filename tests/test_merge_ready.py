"""F4 — "Claude, mergeia os prontos" (pedido do Felipe, 2026-11-28; decisões: nota F4 aprovada pelo coordenador).

Um clique: LOW/MEDIUM prontos -> merge_gate do runtime (execute=True, --match-head-commit); HIGH prontos -> posta
"APROVADO HIGH <sha40>" e o merge fica com o coordenador (o runtime nunca mergeia HIGH). Só o que está na lista
confirmada; HEAD mudado, sem RECOMENDO no HEAD (ou NÃO APROVAR mais recente), atrás da base ou CI não verde -> fica
fora, com o motivo. No clique, as reviews são RELIDAS do GitHub. Um falhar não para os outros. GitHub falso."""
from __future__ import annotations

import json

import pytest

from agent_bar import approvals as ap
from agent_bar import merge_ready as MR

SHA = "a" * 40
NEW = "b" * 40
REVIEWER = ap.DEFAULT_REVIEWER


def review(verdict="RECOMENDO APROVAR", sha=SHA, at="2026-11-28T18:00:00Z", login=REVIEWER):
    """No formato REAL das reviews do revisor (sintético, sem conteúdo privado): título na 1ª linha, achados no meio,
    o veredito na última linha não vazia."""
    body = (f"## Revisão independente — o/r#1 (\"mudança\") @ {sha}\n\n"
            "**Achados**\n- nenhum MUST\n\n"
            "Veredito visual é do Felipe.\n"
            f"{verdict} @ {sha} (merge com CI verde neste SHA)\n")
    return {"user": {"login": login}, "body": body, "submitted_at": at}


def row(n, risk="LOW", ci="success", head=SHA, state="aguardando"):
    return ap.PrApproval("o/r", n, head_sha=head, risk=risk, ci_state=ci, state=state)


class FakeGh:
    """read_head (GraphQL), pulls/compare (atrás), reviews/comments e pr comment. Nunca chama o gh de verdade."""

    def __init__(self, heads=None, behind=None, ci=None, reviews=None, comments=None):
        self.heads, self.behind, self.ci = heads or {}, behind or {}, ci or {}
        self.reviews = reviews if reviews is not None else {}
        self.comments_in = comments or {}
        self.comments: list[tuple[int, str]] = []

    def __call__(self, args):
        if args[:2] == ["api", "graphql"]:
            n = int(next(a.split("=", 1)[1] for a in args if a.startswith("number=")))
            node = {"headRefOid": self.heads.get(n, SHA),
                    "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": self.ci.get(n, "SUCCESS")}}}]}}
            return 0, json.dumps({"data": {"repository": {"pullRequest": node}}})
        if args[:1] == ["api"]:
            path = args[1]
            if "/compare/" in path:
                return 0, json.dumps({"behind_by": self.behind.get(int(path.rsplit("pr-", 1)[-1]), 0)})
            n = int(path.split("/")[4])
            if path.endswith("/reviews"):
                return 0, "\n".join(json.dumps(r) for r in self.reviews.get(n, [review()]))
            if path.endswith("/comments"):
                return 0, "\n".join(json.dumps(r) for r in self.comments_in.get(n, []))
            return 0, json.dumps({"base": {"ref": "main"}, "head": {"sha": self.heads.get(n, SHA), "ref": f"pr-{n}"}})
        if args[:2] == ["pr", "comment"]:
            self.comments.append((int(args[2]), args[args.index("--body") + 1]))
            return 0, f"https://github.com/o/r/pull/{args[2]}#issuecomment-1"
        raise AssertionError(f"chamada inesperada ao gh: {args}")


# ------------------------------------------------------------------------------------------------ o veredito
def test_the_verdict_is_read_from_any_line_of_a_real_review_not_the_first():
    """MUST 1 do revisor no #243: a 1ª linha é o título; o veredito vem no fim."""
    assert MR.verdict_of(review()["body"], SHA) == "RECOMENDO"
    assert MR.verdict_of(review(sha=NEW)["body"], SHA) is None                   # veredito de outro HEAD não vale
    assert MR.reviewer_recommends([review()], SHA, REVIEWER)


def test_a_later_do_not_approve_on_the_same_head_blocks():
    items = [review(at="2026-11-28T18:00:00Z"), review("NÃO APROVAR", at="2026-11-28T18:30:00Z")]
    assert not MR.reviewer_recommends(items, SHA, REVIEWER)
    items.append(review(at="2026-11-28T19:00:00Z"))                              # recomendou de novo depois
    assert MR.reviewer_recommends(items, SHA, REVIEWER)
    assert not MR.reviewer_recommends([review(login="outra-pessoa")], SHA, REVIEWER)   # só o revisor conta


# ------------------------------------------------------------------------------------------------ a lista
def test_the_list_shows_who_is_ready_and_why_the_others_are_not():
    gh = FakeGh(behind={4: 2}, reviews={2: [review(sha=NEW)]})
    cands = MR.assess(gh, [row(1), row(2), row(3, ci="failure"), row(4), row(5, risk="HIGH")])
    assert {c.number: c.ready for c in cands} == {1: True, 2: False, 3: False, 4: False, 5: True}
    why = {c.number: c.reasons for c in cands}
    assert any("RECOMENDO APROVAR" in r for r in why[2])                        # sem RECOMENDO no HEAD: fora
    assert any("CI" in r for r in why[3])                                       # CI não verde: fora
    assert any("2 commit(s) atrás" in r for r in why[4])                        # atrás da base: fora
    text = MR.confirmation_text(cands)
    assert "o/r#1 @ aaaaaaa · LOW" in text and "o/r#5 @ aaaaaaa · HIGH" in text
    assert MR.HIGH_NOTE in text and "Ficam de fora" in text and "o/r#2" in text


# ------------------------------------------------------------------------------------------------ o clique
def test_low_and_medium_go_to_the_gate_and_high_only_gets_the_approval():
    gh, gated = FakeGh(), []
    cands = MR.assess(gh, [row(1), row(2, risk="MEDIUM"), row(3, risk="HIGH")])
    out = MR.execute(gh, cands, gate=lambda repo, n: gated.append(n) or "MERGED")
    assert gated == [1, 2]                                                      # HIGH nunca vai ao gate
    assert gh.comments == [(1, ap.approval_line("LOW", SHA)), (2, ap.approval_line("MEDIUM", SHA)),
                           (3, ap.approval_line("HIGH", SHA))]                  # o clique fica registrado por PR
    res = {o.number: o for o in out}
    assert res[1].merged and res[2].merged and not res[3].merged and MR.HIGH_NOTE in res[3].text


def test_a_head_that_moved_between_the_screen_and_the_click_is_not_merged():
    gh, gated = FakeGh(), []
    cands = MR.assess(gh, [row(1), row(2)])
    gh.heads[1] = NEW
    out = {o.number: o for o in MR.execute(gh, cands, gate=lambda repo, n: gated.append(n) or "MERGED")}
    assert gated == [2] and not out[1].merged and "HEAD mudou" in out[1].text
    assert all(n != 1 for n, _b in gh.comments)                                 # nem a aprovação é postada


def test_a_do_not_approve_posted_after_the_screen_blocks_at_the_click():
    """MUST 2 do revisor no #243: no clique as reviews são relidas; um NÃO APROVAR postado depois da tela barra."""
    gh, gated = FakeGh(), []
    cands = MR.assess(gh, [row(1)])
    assert cands[0].ready
    gh.reviews[1] = [review(at="2026-11-28T18:00:00Z"), review("NÃO APROVAR", at="2026-11-28T18:40:00Z")]
    out = MR.execute(gh, cands, gate=lambda repo, n: gated.append(n) or "MERGED")
    assert gated == [] and gh.comments == [] and "RECOMENDO" in out[0].text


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
    confirmed = [c for c in cands if c.number != 2]

    def gate(repo, n):
        gated.append(n)
        if n == 1:
            raise RuntimeError("merge recusado pelo GitHub")
        return "MERGED"
    out = {o.number: o for o in MR.execute(gh, confirmed, gate=gate)}
    assert gated == [1, 3] and 2 not in out
    assert not out[1].merged and "recusado" in out[1].text and out[3].merged


def test_a_not_ready_candidate_in_the_list_is_never_executed():
    gh, gated = FakeGh(reviews={1: []}), []
    cands = MR.assess(gh, [row(1)])
    out = MR.execute(gh, cands, gate=lambda repo, n: gated.append(n) or "MERGED")
    assert gated == [] and gh.comments == [] and not out[0].merged


def test_no_loose_approval_when_the_gate_cannot_run():
    """SHOULD do revisor no #243: sem EventStore, o LOW/MEDIUM não recebe o APROVADO (o merge não vai acontecer).
    O HIGH recebe a aprovação (o merge dele é do coordenador, não do gate)."""
    gh, gated = FakeGh(), []
    cands = MR.assess(gh, [row(1), row(2, risk="HIGH")])
    out = {o.number: o for o in MR.execute(gh, cands, gate=lambda repo, n: gated.append(n) or "MERGED",
                                           gate_ready=lambda: "EVENT_STORE_DB_PATH não configurado")}
    assert gated == [] and gh.comments == [(2, ap.approval_line("HIGH", SHA))]
    assert "nada postado" in out[1].text and "EVENT_STORE_DB_PATH" in out[1].text


# ------------------------------------------------------------------------------------------------ o gate de verdade
def test_without_the_runtime_event_store_the_real_gate_refuses_and_nothing_is_merged():
    assert "EVENT_STORE_DB_PATH" in MR.runtime_gate_ready(env={})
    with pytest.raises(RuntimeError, match="EVENT_STORE_DB_PATH"):
        MR.runtime_gate("o/r", 1, env={})


def test_the_real_gate_is_the_runtimes_run_gate_with_execute_true(monkeypatch, tmp_path):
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

    from agent_bar.cockpit import github as G
    root = Path(MR.__file__).resolve().parent
    pat = re.compile(r"run_gate\(|execute\s*=\s*True|[\"']merge[\"']\s*\]|pr\s*[\"'],\s*[\"']merge|/pulls/\{?[\w.]*\}?/merge")
    offenders = []
    for p in root.rglob("*.py"):
        if p.name in ("merge_ready.py", "merge_guard.py", "devmode.py", "permission_inbox.py"):
            continue
        if pat.search(p.read_text(encoding="utf-8")):
            offenders.append(str(p.relative_to(root)))
    assert offenders == [], offenders
    with pytest.raises(G.GhError):
        G.read_only_argv(["pr", "merge"], "o/r")
