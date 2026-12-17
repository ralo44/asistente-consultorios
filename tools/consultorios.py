"""Herramientas del dominio de cumplimiento normativo para consultorios médicos.

- `buscar_normativa`: consulta el índice vectorial de `corpus/` (solo lectura).
- `listar_checklists`: lista checklists guardados en `var/checklists/checklists.json`.
- `consultar_checklist`: obtiene el detalle de un checklist por su ID (`CHK-xxxx`).
- `guardar_checklist`: escritura idempotente con llave calculada en Python usando `request_id`.
"""

from __future__ import annotations

import hashlib
import json
import os
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from knowledge.embeddings import make_embedder
from knowledge.rag import etiqueta
from knowledge.retrieval import Retriever
from knowledge.store import COLLECTION, STORE_PATH, open_store

if TYPE_CHECKING:
    from contracts.consultorios_tools import (
        BuscarNormativaArgs,
        ConsultarChecklistArgs,
        GuardarChecklistArgs,
        ListarChecklistsArgs,
    )

CHECKLISTS_PATH = Path(__file__).resolve().parents[1] / "var" / "checklists" / "checklists.json"
PRIMER_ID_CHECKLIST = 1001


def _normalizar(texto: str) -> str:
    sin_acentos = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return " ".join(sin_acentos.lower().split())


def _cargar_checklists(path: Path = CHECKLISTS_PATH) -> dict:
    if not path.exists():
        return {"checklists": {}, "llaves": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def _guardar_checklists(data: dict, path: Path = CHECKLISTS_PATH) -> None:
    """Escritura atómica: archivo temporal y `os.replace`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def idempotency_key(
    request_id: str, consultorio: str, titulo: str, items: list[dict]
) -> str:
    """Llave estable calculada en código (nunca pedida al modelo)."""
    resumen_items = "|".join(
        f"{_normalizar(i['norma_citada'])}:{_normalizar(i['requisito'])}" for i in items
    )
    base = f"{request_id}|{_normalizar(consultorio)}|{_normalizar(titulo)}|{resumen_items}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:16]


def buscar_normativa(
    args: BuscarNormativaArgs,
    *,
    store_path: Path | str = STORE_PATH,
    embedder_kind: str = "gemini",
) -> dict:
    """Busca fragmentos relevantes en `corpus/` usando búsqueda híbrida (BM25 + vectores)."""
    where = {"norma": args.norma.upper()} if args.norma else None
    store = open_store(make_embedder(embedder_kind), path=store_path, name=COLLECTION)
    retriever = Retriever(store, modo="hibrida")
    hits = retriever.search(args.consulta, k=args.k, where=where)
    if not hits:
        return {
            "encontrado": False,
            "mensaje": "No se encontraron disposiciones relacionadas en corpus/.",
            "resultados": [],
        }
    return {
        "encontrado": True,
        "resultados": [
            {
                "fuente": etiqueta(h.metadatos),
                "norma": h.metadatos.get("norma", ""),
                "distancia": round(h.distancia, 4),
                "extracto": h.texto,
            }
            for h in hits
        ],
    }


def listar_checklists(
    args: ListarChecklistsArgs, *, db_path: Path | None = None
) -> dict:
    """Lista los checklists de cumplimiento guardados (opcionalmente filtrados por consultorio)."""
    data = _cargar_checklists(db_path or CHECKLISTS_PATH)
    items = list(data["checklists"].values())
    if args.consultorio:
        buscado = _normalizar(args.consultorio)
        items = [c for c in items if _normalizar(c["consultorio"]) == buscado]
    resumen = [
        {
            "id": c["id"],
            "consultorio": c["consultorio"],
            "titulo": c["titulo"],
            "total_items": len(c["items"]),
            "creado_en": c["creado_en"],
        }
        for c in items[: args.limite]
    ]
    return {"total": len(items), "checklists": resumen}


def consultar_checklist(
    args: ConsultarChecklistArgs, *, db_path: Path | None = None
) -> dict:
    """Consulta un checklist guardado por su ID (`CHK-xxxx`)."""
    from contracts.tool_schemas import tool_error

    data = _cargar_checklists(db_path or CHECKLISTS_PATH)
    checklist = data["checklists"].get(args.checklist_id)
    if checklist is None:
        return tool_error(
            "negocio",
            f"checklist {args.checklist_id} no existe",
            sugerencia="Usa listar_checklists para ver los IDs disponibles.",
        )
    return checklist


def guardar_checklist(
    args: GuardarChecklistArgs, *, request_id: str, db_path: Path | None = None
) -> dict:
    """Guarda un checklist de cumplimiento. Idempotente por `request_id` + contenido."""
    path = db_path or CHECKLISTS_PATH
    items_dict = [item.model_dump() for item in args.items]
    llave = idempotency_key(request_id, args.consultorio, args.titulo, items_dict)
    data = _cargar_checklists(path)

    previo_id = data["llaves"].get(llave)
    if previo_id and previo_id in data["checklists"]:
        return {**data["checklists"][previo_id], "duplicado": True}

    nuevo_id = f"CHK-{PRIMER_ID_CHECKLIST + len(data['checklists'])}"
    registro = {
        "id": nuevo_id,
        "consultorio": args.consultorio.strip(),
        "titulo": args.titulo.strip(),
        "items": items_dict,
        "creado_en": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    data["checklists"][nuevo_id] = registro
    data["llaves"][llave] = nuevo_id
    _guardar_checklists(data, path)
    return {**registro, "duplicado": False}
