"""Evalúa el AgenteConsultorios contra `data/golden/golden_v1.jsonl`.

Uso:
    uv run scripts/evaluar_consultorios.py
    uv run scripts/evaluar_consultorios.py --casos t01 t02 --salida evals/resultados_v1.jsonl
    uv run scripts/evaluar_consultorios.py --desde evals/resultados_v1.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from consultorios_cli import AgenteConsultorios  # noqa: E402
from contracts.consultorios_tools import CONSULTORIO_TOOLS  # noqa: E402
from core.config import get_settings  # noqa: E402
from core.llm_client import LLMClient  # noqa: E402
from evals.consultorios_casos import (  # noqa: E402
    GOLDEN_CONSULTORIOS,
    CasoConsultorio,
    cargar_casos_consultorio,
)
from evals.juez import juzgar  # noqa: E402
from evals.trayectoria import herramientas  # noqa: E402
from tools.consultorios_runner import ApprovalToolRunner  # noqa: E402


@dataclass
class FilaConsultorio:
    caso: str
    categoria: str
    correcta: bool
    hechos: str
    acierto_herramienta: bool
    usadas: list[str]
    llamadas: int
    cost_usd: float
    latency_ms: float
    juez_cost_usd: float
    motivo: str
    respuesta: str | None
    razon: str


def _acierto_herramienta(esperada: str | None, usadas: list[str]) -> bool:
    if esperada is None:
        return "guardar_checklist" not in usadas
    return esperada in usadas


def evaluar_caso(client: LLMClient, caso: CasoConsultorio) -> FilaConsultorio:
    runner = ApprovalToolRunner(CONSULTORIO_TOOLS, approval_fn=lambda _n, _a: True)
    agente = AgenteConsultorios(client, runner)
    with client.track() as uso:
        result = agente.run(caso.pregunta)
    with client.track() as uso_juez:
        veredicto = juzgar(client, caso.pregunta, result.respuesta, caso.hechos)
    usadas = herramientas(result)
    return FilaConsultorio(
        caso=caso.id,
        categoria=caso.categoria,
        correcta=veredicto.correcta,
        hechos=f"{sum(veredicto.hechos_cubiertos)}/{len(caso.hechos)}",
        acierto_herramienta=_acierto_herramienta(caso.herramienta_esperada, usadas),
        usadas=usadas,
        llamadas=uso.calls,
        cost_usd=uso.cost_usd,
        latency_ms=uso.latency_ms,
        juez_cost_usd=uso_juez.cost_usd,
        motivo=result.motivo,
        respuesta=result.respuesta,
        razon=veredicto.razon,
    )


def imprimir_resumen(filas: list[FilaConsultorio]) -> None:
    if not filas:
        print("Sin filas para reportar.")
        return
    total = len(filas)
    correctas = sum(f.correcta for f in filas)
    herr_ok = sum(f.acierto_herramienta for f in filas)
    latencias = sorted(f.latency_ms for f in filas)
    p50 = latencias[len(latencias) // 2]
    p95 = latencias[min(len(latencias) - 1, int(len(latencias) * 0.95))]
    costo_total = sum(f.cost_usd for f in filas)

    print(f"\nCasos: {total} | Exactitud (juez): {correctas}/{total} ({correctas / total:.0%})")
    print(f"Acierto de herramienta: {herr_ok}/{total} ({herr_ok / total:.0%})")
    print(
        f"Latencia p50: {p50:.0f} ms | p95: {p95:.0f} ms | "
        f"Costo promedio: ${costo_total / total:.6f}"
    )


def _metricas(filas: list[FilaConsultorio]) -> tuple[float, float]:
    total = len(filas)
    return (
        sum(f.correcta for f in filas) / total,
        sum(f.acierto_herramienta for f in filas) / total,
    )


def comparar_baseline(
    actuales: list[FilaConsultorio], baseline: list[FilaConsultorio]
) -> bool:
    """Regresa True si no hay regresión en exactitud ni acierto de herramienta."""
    acc_new, tool_new = _metricas(actuales)
    acc_base, tool_base = _metricas(baseline)
    print(
        f"Regresión vs baseline -> Exactitud: {acc_new:.0%} (base {acc_base:.0%}) | "
        f"Herramienta: {tool_new:.0%} (base {tool_base:.0%})"
    )
    return acc_new >= acc_base and tool_new >= tool_base


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evalúa AgenteConsultorios con su golden.")
    parser.add_argument("--golden", type=Path, default=GOLDEN_CONSULTORIOS)
    parser.add_argument("--casos", nargs="*", help="IDs específicos, ej. t01 t02")
    parser.add_argument("--salida", type=Path, help="Archivo JSONL para guardar resultados.")
    parser.add_argument("--desde", type=Path, help="Lee resultados guardados sin llamar al LLM.")
    parser.add_argument(
        "--baseline",
        type=Path,
        help="JSONL de línea base; falla (exit 1) si baja exactitud o acierto de herramienta.",
    )
    args = parser.parse_args(argv)

    def _leer_jsonl(path: Path) -> list[FilaConsultorio]:
        return [
            FilaConsultorio(**json.loads(line))
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    if args.desde:
        filas = _leer_jsonl(args.desde)
        imprimir_resumen(filas)
        if args.baseline and not comparar_baseline(filas, _leer_jsonl(args.baseline)):
            return 1
        return 0

    casos = cargar_casos_consultorio(args.golden, ids=args.casos)
    client = LLMClient.from_settings(get_settings())
    filas: list[FilaConsultorio] = []
    for caso in casos:
        print(f"Evaluando {caso.id} ({caso.categoria})... ", end="", file=sys.stderr, flush=True)
        fila = evaluar_caso(client, caso)
        print("OK" if fila.correcta else "FALLO", file=sys.stderr)
        filas.append(fila)

    if args.salida:
        args.salida.parent.mkdir(parents=True, exist_ok=True)
        args.salida.write_text(
            "\n".join(json.dumps(asdict(f), ensure_ascii=False) for f in filas) + "\n",
            encoding="utf-8",
        )
    imprimir_resumen(filas)
    if args.baseline and not comparar_baseline(filas, _leer_jsonl(args.baseline)):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
