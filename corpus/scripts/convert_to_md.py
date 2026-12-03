"""Convierte los HTML oficiales descargados en corpus/raw/ a Markdown limpio en corpus/noms/.

Usa únicamente la librería estándar de Python (`html.parser`), detecta el encoding
(`UTF-8` o `ISO-8859-1`), recorta el marco del portal DOF si existe `#DivDetalleNota`,
conserva las tablas como tablas Markdown y promueve secciones/numerales a encabezados
para que `knowledge/chunking.py` pueda fragmentar y citar por sección.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from pathlib import Path

RAW_DIR = Path("corpus/raw")
OUT_DIR = Path("corpus/noms")

_META_CHARSET = re.compile(rb"charset=([A-Za-z0-9_-]+)", re.I)
_DIV_DETALLE = re.compile(r"<div\b[^>]*\bid=['\"]DivDetalleNota['\"][^>]*>", re.I)
_TITLE_NOM = re.compile(r"NORMA\s+Oficial\s+Mexicana\s+NOM-[^\n<]{10,220}", re.I)
_INTRO_RE = re.compile(r"^0\.?\s+Introducci[óo]n\.?$", re.I)
_TOP_SECTION_RE = re.compile(r"^(\d{1,2})\.?\s+([A-ZÁÉÍÓÚÑ].+)$")
_SUBSECTION_RE = re.compile(r"^(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)\.?\s+(.+)$")
_APENDICE_RE = re.compile(
    r"^(Ap[ée]ndices?(?:\s+[A-Z])?(?:\s*\([^)]+\)|\s+(?:Normativos?|Informativos?))?.*)$",
    re.I,
)
_DOF_NOISE_RE = re.compile(
    r"^(_+|.*DIARIO OFICIAL.*|En el documento que usted est[áa] visualizando.*)$",
    re.I,
)


def detect_encoding(raw: bytes) -> str:
    match = _META_CHARSET.search(raw[:4096])
    if match:
        charset = match.group(1).decode("ascii", errors="ignore").lower()
        if "iso-8859-1" in charset or "latin" in charset:
            return "latin-1"
    return "utf-8"


def extract_main_html(doc_html: str) -> str:
    """Si la página es del portal DOF (`nota_detalle.php`), extrae solo `#DivDetalleNota`."""
    match = _DIV_DETALLE.search(doc_html)
    if match:
        start = match.end()
        depth = 1
        for tag in re.finditer(r"<(/?)div\b[^>]*>", doc_html[start:], re.I):
            depth += -1 if tag.group(1) == "/" else 1
            if depth == 0:
                return doc_html[start : start + tag.start()]
        return doc_html[start:]

    body = re.search(r"<body\b[^>]*>(.*)</body>", doc_html, re.S | re.I)
    return body.group(1) if body else doc_html


class _NormaParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, object]] = []
        self._skip_depth = 0
        self._in_table = False
        self._table_rows: list[list[str]] = []
        self._current_row: list[str] = []
        self._in_cell = False
        self._cell_parts: list[str] = []
        self._block_tag: str | None = None
        self._block_parts: list[str] = []

    def _clean(self, parts: list[str]) -> str:
        text = html.unescape("".join(parts)).replace("\xa0", " ")
        return " ".join(text.split())

    def _flush_block(self) -> None:
        if self._block_tag and self._block_parts:
            text = self._clean(self._block_parts)
            if text:
                self.blocks.append((self._block_tag, text))
        self._block_tag = None
        self._block_parts = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in ("script", "style", "head"):
            self._skip_depth += 1
            return
        if self._skip_depth:
            return

        if tag == "table":
            self._flush_block()
            self._in_table = True
            self._table_rows = []
        elif tag == "tr" and self._in_table:
            self._current_row = []
        elif tag in ("td", "th") and self._in_table:
            self._in_cell = True
            self._cell_parts = []
        elif tag == "br":
            if self._in_cell:
                self._cell_parts.append(" ")
            elif self._block_tag:
                self._block_parts.append(" ")
        elif tag == "p" and self._in_cell and self._cell_parts:
            self._cell_parts.append("; ")
        elif tag in ("h1", "h2", "h3", "h4", "p", "li") and not self._in_table:
            self._flush_block()
            self._block_tag = tag
            self._block_parts = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("script", "style", "head"):
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth:
            return

        if tag in ("td", "th") and self._in_cell:
            self._current_row.append(self._clean(self._cell_parts))
            self._in_cell = False
            self._cell_parts = []
        elif tag == "tr" and self._in_table:
            if any(cell for cell in self._current_row):
                self._table_rows.append(self._current_row)
            self._current_row = []
        elif tag == "table" and self._in_table:
            if self._table_rows:
                self.blocks.append(("table", self._table_rows))
            self._in_table = False
            self._table_rows = []
        elif tag == self._block_tag:
            self._flush_block()

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_cell:
            self._cell_parts.append(data)
        elif self._block_tag:
            self._block_parts.append(data)


def _format_table(rows: list[list[str]]) -> str:
    cols = max(len(r) for r in rows)
    norm_rows = [[cell.replace("|", "\\|") for cell in (r + [""] * (cols - len(r)))] for r in rows]
    header = "| " + " | ".join(norm_rows[0]) + " |"
    sep = "| " + " | ".join("---" for _ in range(cols)) + " |"
    body = ["| " + " | ".join(r) + " |" for r in norm_rows[1:]]
    return "\n".join([header, sep, *body])


def _is_top_heading(text: str) -> bool:
    if len(text) > 180 or text.endswith((",", ";")):
        return False
    return bool(_TOP_SECTION_RE.match(text))


def _is_sub_heading(text: str) -> bool:
    if len(text) > 100 or text.endswith((".", ",", ";", "; y", "; o")) or ":" in text:
        return False
    return bool(_SUBSECTION_RE.match(text))


def _is_apendice_heading(text: str) -> bool:
    if len(text) > 110 or text.endswith((",", ";")) or ", de esta" in text.lower():
        return False
    return bool(_APENDICE_RE.match(text))


def convert_html_to_markdown(raw_bytes: bytes, fallback_title: str) -> str:
    encoding = detect_encoding(raw_bytes)
    doc_html = raw_bytes.decode(encoding, errors="replace")
    fragment = extract_main_html(doc_html)

    parser = _NormaParser()
    parser.feed(fragment)
    parser.close()

    blocks = parser.blocks

    # Título oficial de la NOM desde los primeros bloques.
    title = fallback_title
    for _kind, content in blocks[:15]:
        if isinstance(content, str) and _TITLE_NOM.search(content):
            title = content
            break

    # Saltar CONSIDERANDO, PREFACIO e ÍNDICE: arrancamos en la última ocurrencia de "0 Introducción"
    # para no duplicar encabezados vacíos del índice en el RAG.
    intro_indices = [
        i
        for i, (kind, content) in enumerate(blocks)
        if kind != "table" and isinstance(content, str) and _INTRO_RE.match(content)
    ]
    start_idx = intro_indices[-1] if intro_indices else 0

    lines: list[str] = [f"# {title}", ""]
    for kind, content in blocks[start_idx:]:
        if kind == "table":
            table_md = _format_table(content)  # type: ignore[arg-type]
            if "En el documento que usted" in table_md:
                continue
            lines.append(table_md)
            lines.append("")
            continue

        assert isinstance(content, str)
        if _DOF_NOISE_RE.match(content):
            continue
        if kind == "li":
            lines.append(f"- {content}")
            continue

        if _is_top_heading(content) or _is_apendice_heading(content):
            lines.append(f"## {content.rstrip('.')}")
        elif _is_sub_heading(content):
            lines.append(f"### {content}")
        else:
            lines.append(content)
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    html_files = sorted(RAW_DIR.glob("*.html"))
    if not html_files:
        print(f"No hay archivos .html en {RAW_DIR}")
        return

    for path in html_files:
        md = convert_html_to_markdown(path.read_bytes(), path.stem.upper())
        out_path = OUT_DIR / f"{path.stem}.md"
        out_path.write_text(md, encoding="utf-8")
        headings = sum(1 for line in md.splitlines() if line.startswith("#"))
        print(f"OK {out_path} ({len(md.splitlines())} líneas, {headings} encabezados)")


if __name__ == "__main__":
    main()
