"""B-06, trava estática: quem PROPÕE texto (ajudante de prompts, voz) não pode chamar nenhum caminho de envio.

O teste de comportamento (test_chat_proposed_text_and_drafts) prova que `propose_text` não envia. Este prova o outro
lado: o código do ajudante e de qualquer módulo de voz que surgir não referencia `send`, `submit`, `prompt`, a fila
nem o Enter. Um módulo novo com "voice"/"voz"/"speech"/"dictat"/"stt" no nome entra na varredura sozinho.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "agent_bar"
CHAT = ROOT / "cockpit" / "ui" / "chat.py"
SENDING = {"send", "submit", "prompt", "enqueue", "send_next_queued", "_submit_from_keyboard", "_send_next_if_running"}
VOICE_NAME = re.compile(r"(voice|voz|speech|dictat|stt)", re.IGNORECASE)


def _proposal_modules() -> list[Path]:
    found = [ROOT / "cockpit" / "prompt_helper.py"]
    found += [p for p in ROOT.rglob("*.py") if VOICE_NAME.search(p.stem)]
    return sorted(set(found))


def _sending_names(tree: ast.AST) -> list[str]:
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in SENDING:
            hits.append(f"linha {node.lineno}: .{node.attr}")
        elif isinstance(node, ast.Name) and node.id in SENDING:
            hits.append(f"linha {node.lineno}: {node.id}")
    return hits


def test_the_prompt_helper_module_exists():
    assert (ROOT / "cockpit" / "prompt_helper.py").is_file()


def test_proposal_modules_never_reference_a_sending_path():
    bad = {str(p.relative_to(ROOT)): _sending_names(ast.parse(p.read_text(encoding="utf-8")))
           for p in _proposal_modules()}
    assert {k: v for k, v in bad.items() if v} == {}


def test_chat_wires_every_proposal_only_to_propose_text():
    """Todo callback do ChatView que chama `propose_text` chama SÓ ele: nada de enviar na mesma linha de ação."""
    tree = ast.parse(CHAT.read_text(encoding="utf-8"))
    wired = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Lambda):
            continue
        calls = [n.func.attr for n in ast.walk(node.body) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
        if "propose_text" in calls:
            wired += 1
            assert calls == ["propose_text"], f"linha {node.lineno}: {calls}"
    assert wired >= 1, "o ajudante precisa estar ligado a propose_text"
