from __future__ import annotations

import json

from core.llm_client import LLMClient
from evals.consultorios_casos import GOLDEN_CONSULTORIOS, cargar_casos_consultorio
from scripts.evaluar_consultorios import _acierto_herramienta, evaluar_caso, main
from tests.conftest import FakeProvider, make_response


def test_cargar_casos_consultorio_lee_golden_v1():
    casos = cargar_casos_consultorio(GOLDEN_CONSULTORIOS)
    assert len(casos) >= 15
    assert casos[0].id == "t01"


def test_acierto_herramienta_reglas():
    assert _acierto_herramienta(None, ["buscar_normativa"]) is True
    assert _acierto_herramienta(None, ["buscar_normativa", "guardar_checklist"]) is False
    assert (
        _acierto_herramienta("guardar_checklist", ["buscar_normativa", "guardar_checklist"]) is True
    )
    assert _acierto_herramienta("guardar_checklist", ["buscar_normativa"]) is False


def test_evaluar_caso_offline_con_fake_provider(logger, fake_sleep):
    caso = cargar_casos_consultorio(GOLDEN_CONSULTORIOS, ids=["t01"])[0]
    paso_final = json.dumps(
        {
            "pensamiento": "Ya tengo el dato.",
            "accion": "responder",
            "herramienta": None,
            "argumentos_json": None,
            "respuesta": "Mínimo 5 años desde el último acto médico [NOM-004-SSA3-2012].",
        }
    )
    veredicto = json.dumps(
        {
            "hechos_cubiertos": [True, True],
            "contradice": False,
            "correcta": True,
            "razon": "Cubre ambos hechos.",
        }
    )
    provider = FakeProvider(
        "gemini",
        [make_response("gemini", paso_final), make_response("gemini", veredicto)],
    )
    client = LLMClient([provider], logger, sleep=fake_sleep)

    fila = evaluar_caso(client, caso)
    assert fila.caso == "t01"
    assert fila.correcta is True
    assert fila.hechos == "2/2"
    assert fila.acierto_herramienta is True


def test_evaluar_desde_jsonl_sin_llamar_al_llm(tmp_path, capsys):
    archivo = tmp_path / "res.jsonl"
    fila = {
        "caso": "t01",
        "categoria": "un dato",
        "correcta": True,
        "hechos": "2/2",
        "acierto_herramienta": True,
        "usadas": ["buscar_normativa"],
        "llamadas": 2,
        "cost_usd": 0.001,
        "latency_ms": 500.0,
        "juez_cost_usd": 0.0002,
        "motivo": "respuesta",
        "respuesta": "5 años",
        "razon": "OK",
    }
    archivo.write_text(json.dumps(fila) + "\n", encoding="utf-8")

    code = main(["--desde", str(archivo)])
    out = capsys.readouterr().out
    assert code == 0
    assert "Exactitud (juez): 1/1 (100%)" in out
    assert "Acierto de herramienta: 1/1 (100%)" in out


def test_regresion_contra_baseline(tmp_path):
    base = tmp_path / "base.jsonl"
    actual_ok = tmp_path / "ok.jsonl"
    actual_mal = tmp_path / "mal.jsonl"
    fila_ok = {
        "caso": "t01",
        "categoria": "un dato",
        "correcta": True,
        "hechos": "2/2",
        "acierto_herramienta": True,
        "usadas": ["buscar_normativa"],
        "llamadas": 2,
        "cost_usd": 0.001,
        "latency_ms": 500.0,
        "juez_cost_usd": 0.0002,
        "motivo": "respuesta",
        "respuesta": "5 años",
        "razon": "OK",
    }
    fila_mal = {**fila_ok, "correcta": False, "hechos": "0/2"}
    base.write_text(json.dumps(fila_ok) + "\n", encoding="utf-8")
    actual_ok.write_text(json.dumps(fila_ok) + "\n", encoding="utf-8")
    actual_mal.write_text(json.dumps(fila_mal) + "\n", encoding="utf-8")

    assert main(["--desde", str(actual_ok), "--baseline", str(base)]) == 0
    assert main(["--desde", str(actual_mal), "--baseline", str(base)]) == 1
