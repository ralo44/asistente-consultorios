"""Convierte tu golden (formato de los lineamientos) al formato que lee evals/casos.py.

Entrada:  data/golden/golden_v1.jsonl   (tu fuente de verdad, la que editas)
Salida:   data/golden/agente_v1.jsonl   (derivado: no lo edites a mano)

Uso:
    uv run scripts/golden_a_agente.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from evals.casos import cargar_casos  # noqa: E402

ENTRADA = ROOT / "data" / "golden" / "golden_v1.jsonl"
SALIDA = ROOT / "data" / "golden" / "agente_v1.jsonl"


def convertir(linea: dict) -> dict:
    """Un caso de tu golden -> un caso del evaluador (id, categoria, pregunta, hechos, herramientas, fuente)."""
    herramienta = linea.get("herramienta_esperada")
    fuentes = linea.get("fuentes_esperadas") or []
    return {
        "id": linea["id"],
        "categoria": linea["categoria"],
        "pregunta": linea["pregunta"],
        # lo que una respuesta correcta tiene que decir; si no hay lista, usa la respuesta completa
        "hechos": linea.get("hechos") or [linea["respuesta"]],
        # la trayectoria esperada: vacía si el caso no pide herramienta
        "herramientas": [herramienta] if herramienta else [],
        "fuente": "; ".join(fuentes) if fuentes else "fuera de alcance del corpus",
    }


def main() -> int:
    lineas = [json.loads(x) for x in ENTRADA.read_text(encoding="utf-8").splitlines() if x.strip()]
    casos = [convertir(linea) for linea in lineas]
    SALIDA.write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in casos), encoding="utf-8"
    )
    cargar_casos(SALIDA)  # falla si algún caso no cumple el contrato del evaluador
    print(f"{len(casos)} casos escritos en {SALIDA.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())