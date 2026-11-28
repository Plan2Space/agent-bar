"""latest_designs.py — F2 (Felipe, 2026-11-28): "o design, pra eu ver as últimas plantas, as últimas renderizações".

Somente leitura. Varre as pastas de saída do motor e da evidência e devolve as últimas plantas (.skp) e os últimos
renders, os mais recentes primeiro. Nada é escrito, copiado ou movido. Sem Qt.

Regras (no código, não no nome do arquivo):
- **Planta** = `*.skp`, fora das cópias de trabalho (`work/`, `render_copy.skp`), de backups do SketchUp (`*~.skp`) e
  de arquivo morto (`_archive`).
- **Render** = imagem (`.png`/`.jpg`) dentro de uma pasta `renders/` de uma execução. Texturas, comparações e capturas
  de debug ficam de fora.
- Data = mtime do arquivo (o que o Windows mostra). Raiz ausente não é erro: só não contribui, e o motivo fica em
  `missing`.

Raízes: `AGENT_BAR_DESIGN_ROOTS` (separadas por ';') ou o motor (`AGENT_BAR_ENGINE_DIR`/artifacts), a evidência
(`AGENT_BAR_EVIDENCE_DIR`) e os artifacts do sketchup-mcp.
"""
from __future__ import annotations

import os
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_SKETCHUP_ARTIFACTS = Path(r"E:\Claude\apps\sketchup-mcp\artifacts")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")
SKIP_DIRS = {"_archive", "work", ".git", "__pycache__", "node_modules", ".venv"}
LIMIT = 60
PATH_ROLE = 0x0100                                                           # Qt.ItemDataRole.UserRole: o caminho do item


@dataclass(frozen=True)
class DesignFile:
    kind: str                    # "planta" | "render"
    path: Path
    mtime: float
    root: Path
    size: int = 0

    @property
    def origin(self) -> str:
        """De onde vem, em palavras: o motor, a evidência (imutável) ou o sketchup-mcp."""
        parts = [x.lower() for x in self.root.parts]
        if "evidence" in parts:
            return "evidência"
        if "sketchup-mcp-next" in parts:
            return "motor"
        return self.root.name if self.root.name.lower() != "artifacts" else self.root.parent.name

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def run(self) -> str:
        """A pasta da execução: a do .skp, ou a de cima de `renders/`."""
        parent = self.path.parent
        return parent.parent.name if parent.name.lower() == "renders" else parent.name


@dataclass
class LatestDesigns:
    plants: list[DesignFile] = field(default_factory=list)
    renders: list[DesignFile] = field(default_factory=list)
    roots: list[Path] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def default_roots() -> list[Path]:
    env = os.environ.get("AGENT_BAR_DESIGN_ROOTS", "").strip()
    if env:
        return [Path(p.strip()) for p in env.split(";") if p.strip()]
    from agent_bar.cockpit.evidence import evidence_dir
    from agent_bar.cockpit.gallery import engine_dir
    return [engine_dir() / "artifacts", evidence_dir(), DEFAULT_SKETCHUP_ARTIFACTS]


def _walk(root: Path) -> Iterator[Path]:
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS]
        for f in filenames:
            yield Path(dirpath) / f


def is_plant(p: Path) -> bool:
    n = p.name.lower()
    return n.endswith(".skp") and not n.endswith("~.skp") and n != "render_copy.skp"


def is_render(p: Path) -> bool:
    return p.suffix.lower() in IMAGE_SUFFIXES and p.parent.name.lower() == "renders"


def scan(roots: Iterable[Path] | None = None, limit: int = LIMIT) -> LatestDesigns:
    out = LatestDesigns(roots=list(roots if roots is not None else default_roots()))
    seen: set[str] = set()
    for root in out.roots:
        if not root.is_dir():
            out.missing.append(f"{root}: pasta não encontrada")
            continue
        for p in _walk(root):
            kind = "planta" if is_plant(p) else ("render" if is_render(p) else "")
            if not kind:
                continue
            key = os.path.normcase(str(p.resolve()))
            if key in seen:
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            seen.add(key)
            (out.plants if kind == "planta" else out.renders).append(DesignFile(kind, p, st.st_mtime, root, st.st_size))
    out.plants, out.renders = (_unique(sorted(items, key=lambda d: (-d.mtime, str(d.path).lower())))[:limit]
                               for items in (out.plants, out.renders))
    return out


def _unique(items: list[DesignFile]) -> list[DesignFile]:
    """O mesmo arquivo do MESMO run copiado para duas pastas (motor e evidência) aparece uma vez só (revisão do #231):
    mesma pasta de run, mesmo nome e mesmo conteúdo (sha256, calculado só entre os de mesmo run, nome e tamanho). Runs
    diferentes nunca se fundem, mesmo com bytes iguais. Fica o primeiro da ordem (o mais recente)."""
    from agent_bar.cockpit.gallery import file_sha256

    def key(d: DesignFile) -> tuple[str, str, int]:
        return d.run.lower(), d.name.lower(), d.size
    groups: dict[tuple[str, str, int], int] = {}
    for d in items:
        groups[key(d)] = groups.get(key(d), 0) + 1
    out, hashes = [], set()
    for d in items:
        if groups[key(d)] > 1:
            ident = (*key(d), file_sha256(d.path) or str(d.path))
            if ident in hashes:
                continue
            hashes.add(ident)
        out.append(d)
    return out


def working_copy(path: Path, base: Path | None = None) -> Path:
    """Cópia para abrir no SketchUp (revisão do #231: o original, inclusive o da evidência, é imutável). Fica na pasta
    de dados do Cockpit; o original não é tocado. O nome leva o sha256 do original: o mesmo arquivo reabre a MESMA cópia
    (não se acumulam). Nada é apagado: a cópia pode ter alterações que o Felipe salvou nela."""
    import shutil

    from agent_bar.cockpit.gallery import file_sha256
    from agent_bar.cockpit.store import data_dir
    folder = base or (data_dir() / "abertos-no-sketchup")
    folder.mkdir(parents=True, exist_ok=True)
    digest = (file_sha256(path) or "sem-hash")[:12]
    dest = folder / f"{path.parent.name}-{digest}-{path.name}"
    if not dest.exists():
        shutil.copy2(path, dest)
    return dest


VIEW_PREFERENCE = ("frente", "perspectiva", "cama_3q", "iso", "topo")
SHEETS = ("contact_sheet", "functional_sheet")


def _images(folder: Path) -> list[Path]:
    try:
        return sorted(p for p in folder.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES and p.is_file())
    except OSError:
        return []


def _pick(images: list[Path]) -> Path | None:
    """A vista que mais diz sobre o cômodo: a preferida pelo nome, senão a primeira que não é folha de contato."""
    usable = [p for p in images if p.stem.lower() not in SHEETS]
    for want in VIEW_PREFERENCE:
        hit = next((p for p in usable if p.stem.lower() == want), None)
        if hit is not None:
            return hit
    return usable[0] if usable else None


def plant_preview(skp: Path) -> Path | None:
    """A imagem que distingue ESTE run (revisão do #231: a miniatura embutida no .skp é a mesma vista em todo run).
    Ordem: a prévia do run (`preview*.png`, `previews/`), uma vista do run (`views/`), um render do mesmo run
    (`<run>-render/renders/`). None = não há; a tela cai na miniatura do .skp."""
    run = skp.parent
    own = [p for p in _images(run) if p.stem.lower().startswith("preview")]
    if own:
        return own[0]
    for sub in ("previews", "views"):
        hit = _pick(_images(run / sub))
        if hit is not None:
            return hit
    return _pick(_images(run.parent / f"{run.name}-render" / "renders"))


_RUN = re.compile(r"^\d{8}-planta_\d+_(?P<room>[^-]+)-(?P<tag>[a-z]+\d*[a-z0-9]*(?:-[a-z0-9]+)*)$", re.IGNORECASE)
ROOM_WORDS = {"suite": "Suíte", "sala": "Sala", "cozinha": "Cozinha", "banheiro": "Banheiro", "quarto": "Quarto"}


def short_label(run: str) -> str:
    """"20261123-planta_74_suite_01-rc7b" -> "Suíte 01 · RC7b". Nome fora do padrão volta como está."""
    m = _RUN.match(run)
    if not m:
        return run
    words = m.group("room").split("_")
    room = " ".join([ROOM_WORDS.get(words[0].lower(), words[0].capitalize()), *words[1:]])
    head, *rest = m.group("tag").split("-")
    letters = re.match(r"[a-z]+", head, re.IGNORECASE)
    cut = letters.end() if letters else 0
    tag = " ".join([head[:cut].upper() + head[cut:], *rest])
    return f"{room} · {tag}"


SKP_THUMBNAILS = ("meta/preview_thumbnail.png", "meta/model_thumbnail.png")


def skp_thumbnail(path: Path) -> bytes | None:
    """A miniatura que o próprio SketchUp grava dentro do .skp (o arquivo é um zip com `meta/*_thumbnail.png`). Só
    leitura; arquivo antigo, corrompido ou sem miniatura = None (a tela mostra só o nome)."""
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            for name in SKP_THUMBNAILS:
                if name in names:
                    return z.read(name)
    except (OSError, zipfile.BadZipFile, KeyError):
        return None
    return None


__all__ = ["DesignFile", "LatestDesigns", "default_roots", "is_plant", "is_render", "plant_preview", "scan", "short_label", "working_copy",
           "skp_thumbnail"]
