"""merge_guard.py — o que conta como MERGE de PR ou push para branch protegida (R-24, 2026-11-28).

Merge é sempre do Felipe: em bypass, estes pedidos NÃO são aprovados sozinhos, vão para o cartão de permissão. A linha
de comando é TOKENIZADA (não uma regex solta), para pegar o binário por nome-base com qualquer caminho (com ou sem aspas),
flags em qualquer posição e vários comandos na mesma linha (`;`, `&&`, `||`, `|`, quebra de linha).

Conta como merge:
- `gh … pr … merge` (gh / gh.exe, qualquer caminho; `-R`/`--repo` em qualquer posição);
- `/pulls/<n>/merge` em QUALQUER cliente (gh api, curl, Invoke-RestMethod, iwr…);
- as mutations GraphQL `mergePullRequest`, `enablePullRequestAutoMerge` e `mergeBranch`;
- `git push` cujo destino seja main/master/develop (`main`, `:main`, `HEAD:main`, `x:refs/heads/main`, `+main`, com ou
  sem `--force`). Push para branch de feature e `git push` sem refspec seguem no bypass. `git merge` local não conta.
"""
from __future__ import annotations

import re
import shlex
from collections.abc import Iterable

PROTECTED = frozenset({"main", "master", "develop"})
REST_MERGE = re.compile(r"/pulls/\d+/merge(?![A-Za-z0-9_])")
GRAPHQL_MERGE = re.compile(r"(?<![A-Za-z0-9_])(mergePullRequest|enablePullRequestAutoMerge|mergeBranch)(?![A-Za-z0-9_])")
SEPARATORS = re.compile(r"\r?\n|;|&&|\|\||\|")
GH_VALUE_FLAGS = frozenset({"-R", "--repo", "--hostname"})
# subcomandos do gh que o guard conhece; qualquer outro pode ser um ALIAS do usuário (que o guard não enxerga): cartão
GH_KNOWN = frozenset({"pr", "issue", "repo", "api", "run", "workflow", "auth", "release", "gist", "search", "browse",
                      "project", "label", "secret", "variable", "cache", "codespace", "extension", "config", "ssh-key",
                      "gpg-key", "ruleset", "attestation", "org", "status", "completion", "help", "version", "alias"})
MAX_DEPTH = 3                                                                  # sh -c "powershell -Command '…'" etc.


RAW_DEPTH = 6
TOO_DEEP = "entrada aninhada além do limite: conferir à mão"
PROGRAM_KEYS = ("cmd", "command", "program", "executable", "exe")
ARGS_KEYS = ("args", "argv", "arguments", "argument_list")


class _TooDeep(Exception):
    pass


def _cmdline(parts: list[str]) -> str:
    """Lista de argumentos -> uma linha de comando (com aspas onde há espaço), para escanear inteira."""
    return " ".join(f'"{p}"' if (" " in p and not p.startswith(('"', "'"))) else p for p in parts)


def _strings(value, depth: int = 0) -> Iterable[str]:
    """Cada string do rawInput E as linhas de comando que ele descreve (revisão do #242 @ 99f58fb): toda lista de
    strings vira uma linha; cmd/command/program + args/argv/arguments viram uma linha. Além de RAW_DEPTH: _TooDeep
    (o chamador falha FECHADO)."""
    if depth > RAW_DEPTH:
        raise _TooDeep
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        if value and all(isinstance(v, str) for v in value):
            yield _cmdline(value)
        for v in value:
            yield from _strings(v, depth + 1)
    elif isinstance(value, dict):
        prog = next((value[k] for k in PROGRAM_KEYS if isinstance(value.get(k), str)), None)
        args = next((value[k] for k in ARGS_KEYS if isinstance(value.get(k), list)), None)
        if prog is not None and args is not None and all(isinstance(a, str) for a in args):
            yield _cmdline([prog, *args])
        for v in value.values():
            yield from _strings(v, depth + 1)


def _texts(tool_call: dict) -> list[str]:
    """Tudo o que descreve o comando: título, cada string do rawInput e o texto do conteúdo (sem o escape do JSON)."""
    out = [str(tool_call.get("title", ""))]
    raw = tool_call.get("rawInput")
    if isinstance(raw, str):
        out.append(raw)
    elif isinstance(raw, (dict, list)):
        try:
            out += list(_strings(raw))                                        # as strings, não o JSON (que poria aspas)
        except _TooDeep:
            out.append(TOO_DEEP)                                              # fail-CLOSED: vira o motivo do cartão
    for block in tool_call.get("content") or []:
        if isinstance(block, dict):
            inner = block.get("content") if block.get("type") == "content" else block
            if isinstance(inner, dict):
                out.append(str(inner.get("text", "")))
    return [t for t in out if t]


def _tokens(segment: str) -> list[str]:
    try:
        toks = shlex.split(segment, posix=False)                          # Windows: aspas e barras invertidas literais
    except ValueError:
        toks = segment.split()
    return [t.strip("'\"") for t in toks if t.strip("'\"")]


def _base(token: str) -> str:
    return re.split(r"[\\/]", token)[-1].lower()


def _positional(args: list[str], value_flags: Iterable[str] = ()) -> list[str]:
    out, skip = [], False
    flags = set(value_flags)
    for a in args:
        if skip:
            skip = False
            continue
        if a.startswith("-"):
            skip = a in flags
            continue
        out.append(a)
    return out


def _dest(refspec: str) -> str:
    dst = refspec.split(":", 1)[1] if ":" in refspec else refspec
    dst = dst.lstrip("+")
    return dst[len("refs/heads/"):] if dst.startswith("refs/heads/") else dst


def _segment(tokens: list[str]) -> str | None:
    for i, tok in enumerate(tokens):
        name = _base(tok)
        rest = tokens[i + 1:]
        if name in ("gh", "gh.exe"):
            pos = _positional(rest, GH_VALUE_FLAGS)
            if pos[:1] == ["pr"] and "merge" in pos[1:2]:
                return "gh pr merge"
            if pos[:1] == ["alias"] and pos[1:2] in (["set"], ["import"]):
                return "gh alias (pode virar um atalho de merge)"
            if pos and pos[0] not in GH_KNOWN:
                return f"gh {pos[0]} (comando ou alias desconhecido)"
            return None
        if name in ("git", "git.exe"):
            pos = _positional(rest, {"-C", "-c"})
            if pos[:1] == ["push"]:
                refspecs = _positional(rest[rest.index("push") + 1:], {"-o", "--push-option", "--repo"})[1:]
                hit = next((r for r in refspecs if _dest(r) in PROTECTED), None)
                if hit:
                    return f"git push para {_dest(hit)}"
                if not refspecs or all(r in ("HEAD", "@") for r in refspecs):     # o guard não sabe a branch atual
                    return "git push sem destino explícito (a branch atual pode ser main/master/develop)"
            return None
    return None


def _scan(text: str, depth: int = 0) -> str | None:
    """Cada comando da linha; e, recursivamente, todo token com espaço (o argumento de `sh -c '…'`,
    `powershell -Command "…"`, `bash -lc`, `cmd /c "…"`), já sem as aspas, até MAX_DEPTH níveis."""
    for seg in SEPARATORS.split(text):
        toks = _tokens(seg)
        hit = _segment(toks)
        if hit:
            return hit
        for t in toks:
            if " " in t:
                if depth >= MAX_DEPTH:                                         # fail-CLOSED: não deu para olhar dentro
                    return "aninhamento além do limite (comando dentro de comando): conferir à mão"
                hit = _scan(t, depth + 1)
                if hit:
                    return hit
    return None


def merge_request(tool_call: dict) -> str | None:
    """O que, neste pedido, é merge de PR ou push para branch protegida; None se nada for."""
    for text in _texts(tool_call or {}):
        if text == TOO_DEEP:
            return TOO_DEEP
        m = REST_MERGE.search(text)
        if m:
            return f"merge pela API ({m.group(0)})"
        m = GRAPHQL_MERGE.search(text)
        if m:
            return f"mutation GraphQL {m.group(1)}"
        hit = _scan(text)
        if hit:
            return hit
    return None


__all__ = ["PROTECTED", "merge_request"]
