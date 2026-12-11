"""prompt_helper.py — ajudante de prompts do Chat (Fase 1, Frente B, B-06). Sem Qt, sem LLM, sem GPU.

Modelos de pedido que servem igualmente ao Claude e aos modelos locais. O ajudante só PROPÕE texto: o Chat o coloca na
caixa (`ChatView.propose_text`) e o envio continua sendo um gesto do usuário. Nada aqui envia, chama modelo ou executa.

Cada modelo tem id estável (a lista é dado, não slot fixo da interface). `{fixture}` e afins não são inventados: o texto
cita só o que o executor publica (allowlist do `sketchup_sample`) e deixa o resto para o usuário completar.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PromptTemplate:
    id: str
    label: str
    text: str


def _fixtures() -> list[str]:
    try:
        from agent_bar.platform.sketchup_sample import ALLOWED_FIXTURES
    except ImportError:                                                     # executor ausente: o modelo cita "a amostra"
        return []
    return sorted(ALLOWED_FIXTURES)


def templates() -> list[PromptTemplate]:
    fixtures = _fixtures()
    which = f" ({', '.join(fixtures)})" if fixtures else ""
    return [
        PromptTemplate("build-sample", "Construir uma amostra de cômodo",
                       f"Construa a amostra de cômodo <escolha uma{which}> com o executor local e me mostre o "
                       "relatório de validação do arquivo reaberto (SKP, inspeção e veredito)."),
        PromptTemplate("explain-run", "Explicar uma execução",
                       "Explique o resultado da última execução: o que foi construído, o que a validação mediu e o que "
                       "falhou, citando os arquivos do relatório. Não invente medidas."),
        PromptTemplate("plan-change", "Planejar uma alteração",
                       "Quero alterar <o quê> em <qual ambiente>. Antes de executar, liste: o que muda, o que fica "
                       "igual, quais medidas eu informei e quais faltam, e como vamos validar."),
        PromptTemplate("review-diff", "Revisar mudanças",
                       "Revise as mudanças pendentes nesta pasta: correção primeiro, depois riscos e testes que "
                       "faltam. Aponte arquivo e linha."),
        PromptTemplate("investigate", "Investigar um erro",
                       "Investigue este erro: <cole a mensagem>. Diga a causa provável, como confirmar e a correção "
                       "mínima, sem alterar nada antes de eu concordar."),
    ]
