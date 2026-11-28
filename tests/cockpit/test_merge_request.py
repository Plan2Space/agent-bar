"""R-24: o que conta como MERGE (sempre pede o clique do Felipe, mesmo em bypass). Uma linha por variação da lista do
revisor no #241 @ 3c30140, e as que NÃO devem contar (para o bypass seguir valendo no resto)."""
from __future__ import annotations

import pytest

from agent_bar.cockpit import devmode as D


def req(command: str) -> dict:
    return {"title": "Run", "kind": "execute", "rawInput": {"command": command}}


MERGES = [
    "gh pr merge 7 --repo o/r --merge",
    r'"C:\Program Files\GitHub CLI\gh.exe" pr merge 7 --repo Plan2Space/agent-bar --merge',   # o formato das regras
    r"C:\Tools\gh.exe pr merge 7",
    "gh.exe pr merge 7 --squash",
    "gh pr -R o/r merge 7",
    "gh --repo o/r pr merge 7",
    "unset GH_TOKEN; gh pr merge 7 --repo o/r",
    "cd x && gh pr merge 7",
    "gh api -X PUT repos/o/r/pulls/7/merge",
    "gh api repos/o/r/pulls/7/merge --method PUT",
    "curl -X PUT -H 'Authorization: token x' https://api.github.com/repos/o/r/pulls/7/merge",
    "Invoke-RestMethod -Method Put -Uri https://api.github.com/repos/o/r/pulls/7/merge",
    "iwr -Method PUT https://api.github.com/repos/o/r/pulls/7/merge",
    "gh api graphql -f query='mutation { mergePullRequest(input:{pullRequestId:\"x\"}) { clientMutationId } }'",
    "gh api graphql -f query='mutation { enablePullRequestAutoMerge(input:{pullRequestId:\"x\"}) { clientMutationId } }'",
    "gh api graphql -f query='mutation { mergeBranch(input:{repositoryId:\"x\", base:\"main\", head:\"f\"}) { clientMutationId } }'",
    "git push origin HEAD:main",
    "git push origin :main",
    "git push origin feat/x:main",
    "git push origin main",
    "git push --force origin master",
    "git push -f origin develop",
    "git push origin +HEAD:refs/heads/main",
    r'"C:\Program Files\Git\cmd\git.exe" push origin HEAD:main',
    # revisão @ ef9739b: shells aninhados, aliases e push sem refspec
    "powershell -Command 'gh pr merge 1'",
    'powershell.exe -NoProfile -Command "gh pr merge 1 --repo o/r"',
    "sh -c 'gh pr merge 1'",
    "bash -lc \"cd x && gh pr merge 1\"",
    "cmd /c gh pr merge 1",
    "sh -c \"powershell -Command 'gh pr merge 1'\"",
    "gh alias set mm 'pr merge'",
    "gh alias import aliases.yml",
    "gh mm 1",
    "git push",
    "git push origin HEAD",
    "git push origin",
]

NOT_MERGES = [
    "gh pr view 7 --repo o/r",
    "gh pr list --repo o/r --json number",
    "git merge origin/main",                     # merge LOCAL de branch, não de PR
    "git push origin feat/x",                    # branch de feature segue no bypass
    "git push -u origin HEAD:feat/x",
    "gh api repos/o/r/pulls/7/files",
    "echo mergePullRequestStats",                # palavra parecida, não a mutation
    "gh auth status",
    "gh run list --repo o/r",
    "sh -c 'gh pr view 1'",
    "git push origin HEAD:feat/x",
]


@pytest.mark.parametrize("command", MERGES)
def test_every_merge_variation_is_caught(command):
    assert D.merge_request(req(command)), command


@pytest.mark.parametrize("command", NOT_MERGES)
def test_reads_local_merges_and_feature_pushes_are_not_merges(command):
    assert D.merge_request(req(command)) is None, command


def test_the_merge_can_come_in_the_title_or_the_content_too():
    assert D.merge_request({"title": "gh pr merge 7", "rawInput": {}})
    assert D.merge_request({"title": "Run", "content": [{"type": "content",
                                                          "content": {"text": "git push origin HEAD:main"}}]})


def test_nesting_beyond_the_limit_fails_closed(monkeypatch):
    """SHOULD do revisor no #241: além do MAX_DEPTH o _scan devolvia None (fail-OPEN). Agora vai para o cartão."""
    from agent_bar.cockpit import merge_guard as G
    monkeypatch.setattr(G, "MAX_DEPTH", 0)
    hit = D.merge_request(req("sh -c 'gh pr merge 1'"))
    assert hit and "aninhamento além do limite" in hit
    assert D.merge_request(req("git status")) is None                        # sem token com espaço: nada muda


@pytest.mark.parametrize("raw", [
    {"cmd": "gh", "args": ["pr", "merge", "5"]},
    {"command": "gh.exe", "arguments": ["pr", "merge", "5", "--repo", "o/r"]},
    {"program": r"C:\Program Files\GitHub CLI\gh.exe", "argv": ["pr", "merge", "5"]},
    {"argv": ["gh", "pr", "merge", "5"]},
    {"argv": ["gh.exe", "pr", "merge", "5"]},
    {"argv": ["git", "push", "origin", "HEAD:main"]},
    ["gh", "pr", "merge", "5"],
    {"steps": [{"run": {"argv": ["gh", "pr", "merge", "5"]}}]},
])
def test_structured_commands_in_raw_input_are_caught(raw):
    """MUST do revisor no #242 @ 99f58fb: listas de argumentos e cmd+args no rawInput passavam."""
    assert D.merge_request({"title": "Run", "rawInput": raw}), raw


def test_raw_input_nested_beyond_the_limit_fails_closed():
    deep: object = "inofensivo"
    for _ in range(9):
        deep = {"x": deep}
    hit = D.merge_request({"title": "Run", "rawInput": deep})
    assert hit and "entrada aninhada além do limite" in hit


def test_a_structured_harmless_command_still_passes():
    assert D.merge_request({"title": "Run", "rawInput": {"cmd": "gh", "args": ["pr", "view", "5"]}}) is None
    assert D.merge_request({"title": "Run", "rawInput": {"argv": ["git", "push", "origin", "feat/x"]}}) is None
