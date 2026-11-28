"""icons.py — ícones do canto da janela em SVG, tingidos pelo tema (como o botão Temas).

Antes o sino era o emoji 🔔 e a engrenagem o símbolo ⚙: a Segoe UI não tem esses glifos e eles viravam "▯" quando o
Windows não achava outra fonte (achado nas capturas da F1, 2026-11-28). SVG não depende de fonte.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPixmap

from agent_bar.cockpit.ui.theme import qt as Q
from agent_bar.cockpit.ui.theme.tokens import Theme

_HEAD = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
         'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">')
BELL_SVG = (_HEAD + '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20a2 2 0 0 0 4 0"/></svg>')
GEAR_SVG = (_HEAD + '<circle cx="12" cy="12" r="3"/>'
            '<path d="M12 2.5v2.6M12 18.9v2.6M2.5 12h2.6M18.9 12h2.6M5.3 5.3l1.8 1.8M16.9 16.9l1.8 1.8'
            'M5.3 18.7l1.8-1.8M16.9 7.1l1.8-1.8"/><circle cx="12" cy="12" r="6.2"/></svg>')


def svg_icon(svg: str, theme: Theme, role: str = "text", size: int = 20) -> QIcon:
    pm = QPixmap()
    pm.loadFromData(Q.tint_svg(svg, theme, role).encode("utf-8"), "SVG")
    return QIcon(pm.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


__all__ = ["BELL_SVG", "GEAR_SVG", "svg_icon"]
