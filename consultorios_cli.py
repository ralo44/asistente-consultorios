"""CLI del Asistente de Cumplimiento Normativo para Consultorios Médicos.

Uso:
    uv run consultorios_cli.py "¿Qué recipiente pide la NOM-087 para punzocortantes?"
    uv run consultorios_cli.py --verbose "Arma y guarda un checklist básico de RPBI"
    uv run consultorios_cli.py --ejecucion c1 "¿Qué áreas mínimas pide la NOM-005?"
    uv run consultorios_cli.py --reanudar c1
"""

from __future__ import annotations

import argparse
import json
import operator
import sys
import time
import uuid
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from agents.budget import AgentBudget
from agents.checkpoint import dict_a_paso
from agents.grafo_react import abrir_checkpointer
from agents.react_agent import AgentStep, describe_tools, format_trace
from agents.trace import AgentResult
from contracts.consultorios_tools import CONSULTORIO_TOOLS
from contracts.structured_output import StructuredOutputError, generate_structured
from core.config import get_settings
from core.errors import AllProvidersFailedError
from core.llm_client import LLMClient
from prompting import PromptKit
from tools.consultorios_runner import ApprovalToolRunner

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
CHECKPOINTS_PATH = Path("var") / "consultorios_checkpoints.db"
TOOL_LOG_PATH = Path("logs") / "tool_calls.jsonl"


class EstadoConsultorio(TypedDict):
    pregunta: str
    historial: str
    request_id: str
    pasos: Annotated[list[dict], operator.add]
    pendiente: dict | None
    respuesta: str | None
    motivo: str | None


def _confirmar_en_consola(nombre: str, args: dict[str, Any]) -> bool:
    print(f"\n[APROBACIÓN HUMANA REQUERIDA] Herramienta: {nombre}")
    print(json.dumps(args, ensure_ascii=False, indent=2))
    resp = input("¿Aprobar ejecución? [s/N]: ").strip().lower()
    return resp in ("s", "si", "sí", "y", "yes")


class AgenteConsultorios:
    """Orquestador LangGraph para consultorios médicos con aprobación humana y checkpoints."""

    def __init__(
        self,
        client: LLMClient,
        runner: ApprovalToolRunner,
        *,
        budget: AgentBudget | None = None,
        checkpointer: Any = None,
    ) -> None:
        self.client = client
        self.runner = runner
        self.budget = budget or AgentBudget(max_pasos=6)
        self.prompt = PromptKit(PROMPTS_DIR).get("consultorios_agent")
        self.grafo = self._construir().compile(checkpointer=checkpointer or InMemorySaver())
        self.ejecucion = ""
        self._inicio = 0.0

    def _construir(self) -> StateGraph:
        grafo = StateGraph(EstadoConsultorio)
        grafo.add_node("decidir", self._decidir)
        grafo.add_node("actuar", self._actuar)
        grafo.add_edge(START, "decidir")
        grafo.add_conditional_edges(
            "decidir",
            lambda e: "actuar" if e["pendiente"] else END,
            ["actuar", END],
        )
        grafo.add_edge("actuar", "decidir")
        return grafo

    def _decidir(self, estado: EstadoConsultorio) -> dict:
        pasos = estado["pasos"]
        motivo = self.budget.exhausted_totals(
            len(pasos),
            sum(p["tokens"] for p in pasos),
            sum(p["cost_usd"] for p in pasos),
            time.monotonic() - self._inicio,
        )
        if motivo:
            return {"motivo": motivo}
        n = len(pasos) + 1
        mensajes = self.prompt.render(
            tools=describe_tools(CONSULTORIO_TOOLS),
            pregunta=estado["pregunta"],
            traza=format_trace([dict_a_paso(p) for p in pasos]),
            historial=estado["historial"],
        )
        log_extra = {
            "prompt_name": self.prompt.name,
            "prompt_version": self.prompt.version,
            "agent_kind": "consultorios_grafo",
            "agent_run_id": self.ejecucion,
            "agent_step": n,
        }
        with self.client.track() as uso:
            paso = generate_structured(
                self.client, mensajes, AgentStep, log_extra=log_extra, **self.prompt.model_params
            )
        if paso.accion == "responder":
            return {"respuesta": paso.respuesta, "motivo": "respuesta"}
        return {
            "pendiente": {
                "paso": paso.model_dump(),
                "tokens": uso.tokens,
                "cost_usd": uso.cost_usd,
                "latency_ms": uso.latency_ms,
            }
        }

    def _actuar(self, estado: EstadoConsultorio) -> dict:
        pendiente = estado["pendiente"]
        n = len(estado["pasos"]) + 1
        call = AgentStep.model_validate(pendiente["paso"]).as_tool_call(f"paso-{n}")
        self.runner.request_id = estado["request_id"]
        message = self.runner.execute(call)
        observacion = json.loads(message["content"])
        return {"pasos": [{**pendiente, "observacion": observacion}], "pendiente": None}

    def _config(self) -> dict:
        return {"configurable": {"thread_id": self.ejecucion}}

    def run(self, pregunta: str, *, ejecucion: str | None = None) -> AgentResult:
        self.ejecucion = ejecucion or uuid.uuid4().hex[:8]
        entrada: EstadoConsultorio = {
            "pregunta": pregunta,
            "historial": "",
            "request_id": uuid.uuid4().hex,
            "pasos": [],
            "pendiente": None,
            "respuesta": None,
            "motivo": None,
        }
        return self._invocar(entrada)

    def reanudar(self, ejecucion: str) -> AgentResult:
        self.ejecucion = ejecucion
        foto = self.grafo.get_state(self._config())
        if not foto.values:
            raise LookupError(f"No existe la ejecución '{ejecucion}' en el checkpointer.")
        if not foto.next:
            raise ValueError(f"La ejecución '{ejecucion}' ya terminó ({foto.values['motivo']}).")
        return self._invocar(None)

    def _invocar(self, entrada: EstadoConsultorio | None) -> AgentResult:
        self._inicio = time.monotonic()
        with self.client.track() as total:
            try:
                self.grafo.invoke(entrada, self._config(), durability="sync")
            except (StructuredOutputError, AllProvidersFailedError):
                pass
        valores = self.grafo.get_state(self._config()).values
        return AgentResult(
            respuesta=valores.get("respuesta"),
            traza=[dict_a_paso(p) for p in valores.get("pasos", [])],
            motivo=valores.get("motivo") or "error",
            llamadas=total.calls,
            tokens=total.tokens,
            cost_usd=total.cost_usd,
            latency_ms=total.latency_ms,
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Asistente de cumplimiento normativo.")
    parser.add_argument("pregunta", nargs="?", help="Pregunta o instrucción para el agente.")
    parser.add_argument("--ejecucion", help="ID de ejecución para guardar/reanudar.")
    parser.add_argument("--reanudar", help="Reanuda una ejecución interrumpida por su ID.")
    parser.add_argument("--verbose", action="store_true", help="Muestra la traza de pasos.")
    parser.add_argument(
        "--auto-approve", action="store_true", help="Aprueba escrituras sin prompt."
    )
    parser.add_argument("--reject", action="store_true", help="Rechaza escrituras sin prompt.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not args.reanudar and not args.pregunta:
        print("Error: indica una pregunta o --reanudar <id>.", file=sys.stderr)
        return 2

    client = LLMClient.from_settings(get_settings())
    approval_fn = (
        (lambda _n, _a: True)
        if args.auto_approve
        else ((lambda _n, _a: False) if args.reject else _confirmar_en_consola)
    )
    runner = ApprovalToolRunner(
        CONSULTORIO_TOOLS, approval_fn=approval_fn, log_path=TOOL_LOG_PATH
    )

    with abrir_checkpointer(CHECKPOINTS_PATH) as saver:
        agente = AgenteConsultorios(client, runner, checkpointer=saver)
        try:
            res = (
                agente.reanudar(args.reanudar)
                if args.reanudar
                else agente.run(args.pregunta, ejecucion=args.ejecucion)
            )
        except (LookupError, ValueError) as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1

    if args.verbose:
        for i, item in enumerate(res.traza, start=1):
            print(f"[{i}] {item.paso.herramienta or 'respuesta'} -> {item.paso.pensamiento}")
    print(res.respuesta or f"(Sin respuesta; motivo: {res.motivo})")
    print(
        f"motivo={res.motivo} · llamadas={res.llamadas} · "
        f"tokens={res.tokens} · costo=${res.cost_usd:.6f}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
