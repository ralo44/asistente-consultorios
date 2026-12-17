"""Cargador del golden de consultorios médicos (`data/golden/golden_v1.jsonl`)."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
GOLDEN_CONSULTORIOS = ROOT / "data" / "golden" / "golden_v1.jsonl"


class CasoConsultorio(BaseModel):
    id: str
    categoria: str
    pregunta: str
    respuesta: str
    hechos: list[str] = Field(min_length=1)
    fuentes_esperadas: list[str] = Field(default_factory=list)
    herramienta_esperada: str | None = None


def cargar_casos_consultorio(
    path: Path = GOLDEN_CONSULTORIOS, ids: list[str] | None = None
) -> list[CasoConsultorio]:
    """Lee el golden de consultorios, un caso JSON por línea."""
    lineas = path.read_text(encoding="utf-8").splitlines()
    casos = [CasoConsultorio.model_validate_json(linea) for linea in lineas if linea.strip()]
    vistos = [c.id for c in casos]
    repetidos = sorted({i for i in vistos if vistos.count(i) > 1})
    if repetidos:
        raise ValueError(f"ids repetidos en {path.name}: {', '.join(repetidos)}")
    if ids:
        faltan = sorted(set(ids) - set(vistos))
        if faltan:
            raise ValueError(f"no están en {path.name}: {', '.join(faltan)}")
        casos = [c for c in casos if c.id in ids]
    return casos
