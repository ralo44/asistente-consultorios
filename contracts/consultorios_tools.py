"""Contratos Pydantic y `ToolSpec` para las herramientas de consultorios médicos."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from contracts.tool_schemas import ToolSpec
from tools.consultorios import (
    buscar_normativa,
    consultar_checklist,
    guardar_checklist,
    listar_checklists,
)

CategoriaChecklist = Literal["infraestructura", "expediente", "rpbi", "administrativo"]
EstadoItem = Literal["pendiente", "cumple", "no_aplica"]


class BuscarNormativaArgs(BaseModel):
    consulta: str = Field(
        min_length=3,
        description="Pregunta o términos clave a buscar en las NOMs del corpus.",
    )
    norma: str | None = Field(
        default=None,
        description="Filtro opcional por clave de norma, ej. NOM-005-SSA3-2018.",
    )
    k: int = Field(default=5, ge=1, le=10, description="Número máximo de fragmentos.")


class ListarChecklistsArgs(BaseModel):
    consultorio: str | None = Field(
        default=None,
        description="Filtro opcional por nombre del consultorio.",
    )
    limite: int = Field(default=10, ge=1, le=50)


class ConsultarChecklistArgs(BaseModel):
    checklist_id: str = Field(pattern=r"^CHK-\d{4}$")


class ItemChecklistInput(BaseModel):
    requisito: str = Field(min_length=5, description="Acción o requisito verificable.")
    norma_citada: str = Field(
        min_length=3, description="Norma y numeral/sección de respaldo del corpus."
    )
    categoria: CategoriaChecklist
    estado: EstadoItem = "pendiente"


class GuardarChecklistArgs(BaseModel):
    consultorio: str = Field(min_length=2, max_length=120)
    titulo: str = Field(min_length=5, max_length=150)
    items: list[ItemChecklistInput] = Field(min_length=1)


BUSCAR_NORMATIVA = ToolSpec(
    name="buscar_normativa",
    description="Busca disposiciones en las NOMs de corpus/ y devuelve fragmentos con su fuente.",
    args_model=BuscarNormativaArgs,
    handler=buscar_normativa,
)

LISTAR_CHECKLISTS = ToolSpec(
    name="listar_checklists",
    description="Lista los checklists de cumplimiento guardados.",
    args_model=ListarChecklistsArgs,
    handler=listar_checklists,
)

CONSULTAR_CHECKLIST = ToolSpec(
    name="consultar_checklist",
    description="Consulta el detalle completo de un checklist guardado por su ID (CHK-xxxx).",
    args_model=ConsultarChecklistArgs,
    handler=consultar_checklist,
)

GUARDAR_CHECKLIST = ToolSpec(
    name="guardar_checklist",
    description=(
        "Guarda un checklist de cumplimiento normativo (requiere aprobación humana previa)."
    ),
    args_model=GuardarChecklistArgs,
    handler=guardar_checklist,
    needs_request_id=True,
)

CONSULTORIO_TOOLS: list[ToolSpec] = [
    BUSCAR_NORMATIVA,
    LISTAR_CHECKLISTS,
    CONSULTAR_CHECKLIST,
    GUARDAR_CHECKLIST,
]
