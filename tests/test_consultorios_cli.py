from __future__ import annotations

import json

from agents.budget import AgentBudget
from consultorios_cli import AgenteConsultorios
from contracts.consultorios_tools import CONSULTORIO_TOOLS
from core.llm_client import LLMClient
from tests.conftest import FakeProvider, make_response
from tools.consultorios_runner import ApprovalToolRunner


def _step(**payload) -> object:
    return make_response("gemini", json.dumps(payload, ensure_ascii=False))


def test_agente_consultorios_responde_con_motivo(logger, fake_sleep):
    provider = FakeProvider(
        "gemini",
        [
            _step(
                pensamiento="No necesito herramientas para saludar.",
                accion="responder",
                herramienta=None,
                argumentos_json=None,
                respuesta="Hola, te ayudo con normatividad de consultorios.",
            )
        ],
    )
    client = LLMClient([provider], logger, sleep=fake_sleep)
    runner = ApprovalToolRunner(CONSULTORIO_TOOLS)
    agente = AgenteConsultorios(client, runner)

    res = agente.run("Hola")
    assert res.motivo == "respuesta"
    assert "normatividad" in (res.respuesta or "")


def test_agente_consultorios_respeta_tope_de_pasos(logger, fake_sleep, tmp_path):
    tool_step = _step(
        pensamiento="Listo checklists.",
        accion="usar_herramienta",
        herramienta="listar_checklists",
        argumentos_json="{}",
        respuesta=None,
    )
    provider = FakeProvider("gemini", [tool_step, tool_step, tool_step])
    client = LLMClient([provider], logger, sleep=fake_sleep)
    runner = ApprovalToolRunner(CONSULTORIO_TOOLS)
    agente = AgenteConsultorios(client, runner, budget=AgentBudget(max_pasos=1))

    res = agente.run("Lista los checklists")
    assert res.motivo == "max_pasos"
    assert len(res.traza) == 1


def test_agente_consultorios_bloquea_escritura_sin_aprobacion(
    logger, fake_sleep, tmp_path, monkeypatch
):
    monkeypatch.setattr("tools.consultorios.CHECKLISTS_PATH", tmp_path / "checklists.json")
    write_args = {
        "consultorio": "Consultorio Demo",
        "titulo": "Checklist RPBI",
        "items": [
            {
                "requisito": "Recipiente rígido rojo para punzocortantes.",
                "norma_citada": "NOM-087-SEMARNAT-SSA1-2002 › 6.2.2",
                "categoria": "rpbi",
            }
        ],
    }
    provider = FakeProvider(
        "gemini",
        [
            _step(
                pensamiento="Intento guardar el checklist.",
                accion="usar_herramienta",
                herramienta="guardar_checklist",
                argumentos_json=json.dumps(write_args),
                respuesta=None,
            ),
            _step(
                pensamiento="Fue rechazado por falta de aprobación humana.",
                accion="responder",
                herramienta=None,
                argumentos_json=None,
                respuesta="No se guardó porque requiere aprobación humana.",
            ),
        ],
    )
    client = LLMClient([provider], logger, sleep=fake_sleep)
    runner = ApprovalToolRunner(CONSULTORIO_TOOLS, approval_fn=lambda _n, _a: False)
    agente = AgenteConsultorios(client, runner)

    res = agente.run("Guarda el checklist")
    assert res.motivo == "respuesta"
    assert not (tmp_path / "checklists.json").exists()
